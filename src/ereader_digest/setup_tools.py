"""Offline diagnostics (`agu doctor`) and Raspberry Pi / Linux deployment generator."""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .kobo_sync import KoboSyncStore, _normalize_public_url
from .state import AguState
from .unified import load_agu_config

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_CORE_DEPS = ("feedparser", "httpx", "trafilatura", "lxml", "PIL")


def _systemd_quote(value: str) -> str:
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        raise ValueError("deployment paths and arguments must not contain newlines")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"' if any(ch in value for ch in (" ", "\t", "$", "%", '"')) else value


def run_doctor(config_path: str | Path | None = None) -> dict[str, Any]:
    """Run offline self-hoster health checks on environment, config, SQLite state, and Kobo store."""
    checks: list[dict[str, Any]] = []

    py_ok = sys.version_info >= (3, 11)
    checks.append({
        "name": "python",
        "status": "ok" if py_ok else "fail",
        "detail": f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    })

    missing_deps = []
    for mod in _CORE_DEPS:
        try:
            importlib.import_module(mod)
        except Exception:
            missing_deps.append(mod)
    checks.append({
        "name": "dependencies",
        "status": "ok" if not missing_deps else "fail",
        "detail": "all core dependencies installed" if not missing_deps else f"missing: {', '.join(missing_deps)}",
    })

    cfg = None
    if config_path is not None:
        target = Path(config_path)
        if not target.is_file():
            checks.append({
                "name": "config",
                "status": "fail",
                "detail": f"config file not found: {target} (run `agu init --output {target}`)",
            })
        else:
            try:
                cfg = load_agu_config(target)
                ZoneInfo(cfg.edition.timezone)
                providers = [
                    name
                    for name, enabled in (
                        ("feeds", bool(cfg.feeds)),
                        ("kagi", cfg.kagi.enabled),
                        ("research", cfg.research.enabled),
                    )
                    if enabled
                ]
                checks.append({
                    "name": "config",
                    "status": "ok",
                    "detail": (
                        f"{len(cfg.feeds)} direct feed(s), providers={','.join(providers)}, "
                        f"languages={','.join(cfg.edition.languages)}, tz={cfg.edition.timezone}"
                    ),
                })
            except Exception as error:
                checks.append({
                    "name": "config",
                    "status": "fail",
                    "detail": str(error),
                })

    if cfg is not None:
        db_path = cfg.edition.state_db
        try:
            if db_path.exists():
                with AguState(db_path) as state:
                    summary = state.status_summary(limit=1)
                failing = [f["feed_id"] for f in summary["feeds"] if f.get("last_error")]
                detail = (
                    f"{summary['edition_count']} edition(s), "
                    f"{summary['published_story_count']} continuity record(s)"
                )
                if failing:
                    detail += f"; last-run feed errors: {', '.join(failing)}"
                checks.append({
                    "name": "state_db",
                    "status": "warn" if failing else "ok",
                    "detail": detail,
                })
            else:
                checks.append({
                    "name": "state_db",
                    "status": "ok",
                    "detail": f"not yet initialized (will be created at {db_path} on first build)",
                })
        except Exception as error:
            checks.append({
                "name": "state_db",
                "status": "fail",
                "detail": str(error),
            })

        if cfg.kobo_state_dir is not None:
            kobo_dir = cfg.kobo_state_dir
            try:
                if (kobo_dir / "kobo-sync.sqlite3").is_file():
                    store = KoboSyncStore(kobo_dir)
                    token_ok = store.token_path.is_file()
                    if token_ok:
                        store.read_token()
                    count = len(store.list_editions())
                    checks.append({
                        "name": "kobo_store",
                        "status": "ok" if token_ok else "warn",
                        "detail": (
                            f"{count} active edition(s) at {kobo_dir}"
                            + ("" if token_ok else " (run `agu kobo init` to generate token)")
                        ),
                    })
                else:
                    checks.append({
                        "name": "kobo_store",
                        "status": "warn",
                        "detail": f"configured at {kobo_dir} but not initialized (run `agu kobo init --store {kobo_dir}`)",
                    })
            except Exception as error:
                checks.append({
                    "name": "kobo_store",
                    "status": "fail",
                    "detail": str(error),
                })

    jar = os.environ.get("EPUBCHECK_JAR")
    has_epubcheck = bool(
        (jar and Path(jar).is_file() and shutil.which("java"))
        or shutil.which("epubcheck")
    )
    checks.append({
        "name": "epubcheck",
        "status": "ok" if has_epubcheck else "warn",
        "detail": (
            "external EPUBCheck available"
            if has_epubcheck
            else "optional EPUBCheck not configured (built-in structural EPUB validator is still active)"
        ),
    })

    return {
        "ok": all(item["status"] != "fail" for item in checks),
        "checks": checks,
    }


def generate_pi_deploy(
    output_dir: str | Path,
    *,
    config_path: str,
    kobo_store: str,
    public_url: str,
    agu_bin: str = "%h/agu/.venv/bin/agu",
    morning_time: str = "06:30",
    port: int = 8787,
) -> dict[str, Any]:
    """Generate clean Linux/Raspberry Pi systemd units and Caddy/Tailscale setup files."""
    origin = _normalize_public_url(public_url)
    parsed = urlsplit(origin)
    if parsed.scheme != "https":
        raise ValueError("public_url must use https:// so stock Kobo firmware trusts it cleanly")
    if parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("public_url cannot be localhost; use your Tailscale Funnel or Pi domain")
    if not _TIME_RE.fullmatch(morning_time):
        raise ValueError("morning_time must use 24-hour HH:MM format, e.g. 06:30")
    if type(port) is not int or not (1024 <= port <= 65535):
        raise ValueError("port must be an integer between 1024 and 65535")

    q_bin = _systemd_quote(agu_bin)
    q_cfg = _systemd_quote(config_path)
    q_store = _systemd_quote(kobo_store)
    q_url = _systemd_quote(origin)
    host = parsed.hostname or "example.com"

    kobo_service = f"""[Unit]
Description=agu self-hosted Kobo Sync server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart={q_bin} kobo serve --store {q_store} --host 127.0.0.1 --port {port} --public-url {q_url}
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
"""

    morning_service = f"""[Unit]
Description=Build and publish daily agu morning edition
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart={q_bin} build --config {q_cfg} --publish-kobo {q_store}
NoNewPrivileges=true
PrivateTmp=true
"""

    morning_timer = f"""[Unit]
Description=Daily agu morning edition timer

[Timer]
OnCalendar=*-*-* {morning_time}:00
RandomizedDelaySec=2min
Persistent=true

[Install]
WantedBy=timers.target
"""

    caddy_snippet = f"""# Include or paste into your Raspberry Pi Caddyfile if using your own domain
# instead of `tailscale funnel --bg {port}`:
{host} {{
    handle /kobo/* {{
        reverse_proxy 127.0.0.1:{port}
    }}
    handle /ping {{
        reverse_proxy 127.0.0.1:{port}
    }}
}}
"""

    install_md = f"""# Raspberry Pi / Linux Setup for agu

Generated for `{origin}` (loopback port `{port}`, daily build at `{morning_time}`).

## 1. Initialize your Kobo Sync store (once)

```bash
{agu_bin} kobo init --store {kobo_store}
```

## 2. Install and enable the user systemd units

```bash
mkdir -p ~/.config/systemd/user
cp agu-kobo.service agu-morning.service agu-morning.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now agu-kobo.service agu-morning.timer
loginctl enable-linger "$USER"
```

## 3. Expose `127.0.0.1:{port}` over trusted HTTPS

Pick **one**:

- **Option A — Tailscale Funnel (easiest, works on any Wi-Fi):**
  ```bash
  tailscale funnel --bg {port}
  ```
- **Option B — Caddy on your own domain:**
  Add `Caddyfile.snippet` to `/etc/caddy/Caddyfile` and reload Caddy.

## 4. Pair your Kobo (one-time)

```bash
{agu_bin} kobo kobo-config --store {kobo_store} --public-url {origin} --output kobo-snippet.conf
```

Back up `.kobo/Kobo/Kobo eReader.conf` privately, merge only `api_endpoint` and `image_host`
into `[OneStoreServices]`, safely eject, and tap ordinary **Sync**.
Never commit or share `kobo-snippet.conf` — the `/kobo/<token>` URL is a bearer credential.
"""

    target_dir = Path(output_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "agu-kobo.service": kobo_service,
        "agu-morning.service": morning_service,
        "agu-morning.timer": morning_timer,
        "Caddyfile.snippet": caddy_snippet,
        "INSTALL.md": install_md,
    }
    written: list[str] = []
    for name, content in files.items():
        path = target_dir / name
        path.write_text(content, encoding="utf-8", newline="\n")
        written.append(str(path))

    return {
        "output_dir": str(target_dir),
        "public_url": origin,
        "port": port,
        "morning_time": morning_time,
        "files": written,
    }
