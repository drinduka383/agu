"""Tests and round-trip invariants for the localhost agu setup & profile studio."""
from __future__ import annotations

import json
from pathlib import Path
import random
import threading
from urllib import error as urlerror
from urllib import request as urlrequest

import pytest

from ereader_digest.agu_cli import main as agu_main
from ereader_digest.setup_web import (
    blank_form_state,
    default_form_state,
    load_form_state,
    make_setup_server,
    render_agu_toml,
    save_agu_toml,
    validate_form_state,
)
from ereader_digest.unified import load_agu_config


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urlrequest.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urlrequest.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urlerror.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_starter_defaults_are_neutral_and_valid(tmp_path: Path) -> None:
    state = default_form_state()
    toml_text, cfg = validate_form_state(state, base_dir=tmp_path)
    lowered = toml_text.casefold()
    for personal_term in ("prishtina", "kosovo", "biorobotics", "prosthetics", "belgrade"):
        assert personal_term not in lowered
    assert cfg.edition.title == "agu"
    assert cfg.edition.languages == ("en",)
    assert len(cfg.feeds) >= 2


def test_save_creates_backup_and_preserves_roundtrip_state(tmp_path: Path) -> None:
    target = tmp_path / "agu.toml"
    first = default_form_state()
    first["edition"]["title"] = "Morning Paper"
    first["edition"]["timezone"] = "Europe/Berlin"
    first["edition"]["languages"] = ["en", "de", "ja"]
    first["edition"]["cover_style"] = "broadsheet"
    first["profile"]["city"] = "Kyoto"
    first["profile"]["country_region"] = "Japan"
    first["profile"]["nearby_regions"] = ["Kansai", "East Asia"]
    first["profile"]["exclusions"] = ["gossip", "betting"]
    first["profile"]["local_information"] = {
        "appetite": 2,
        "policy": "utility_only",
        "useful_categories": ["public_events", "civic_infrastructure"],
    }
    first["profile"]["specific_interests"] = {"open_source": 3, "typography": 2}
    first["kobo"] = {"enabled": True, "state_dir": "var/kobo", "keep_latest": 21}

    saved = save_agu_toml(target, first)
    assert saved["ok"] is True
    assert saved["backup"] is None
    assert target.is_file()

    hydrated, exists = load_form_state(target)
    assert exists is True
    assert hydrated["edition"]["title"] == "Morning Paper"
    assert hydrated["edition"]["timezone"] == "Europe/Berlin"
    assert hydrated["edition"]["languages"] == ["en", "de", "ja"]
    assert hydrated["edition"]["output_dir"] == "output"
    assert hydrated["edition"]["state_db"] == "var/agu.sqlite3"
    assert hydrated["profile"]["city"] == "Kyoto"
    assert hydrated["profile"]["local_information"]["policy"] == "utility_only"
    assert hydrated["kobo"] == {"enabled": True, "state_dir": "var/kobo", "keep_latest": 21}

    # Overwriting creates a .bak backup; invalid save never clobbers target!
    hydrated["edition"]["target_minutes"] = 12
    second = save_agu_toml(target, hydrated)
    assert second["backup"] == str(tmp_path / "agu.toml.bak")
    assert Path(second["backup"]).is_file()

    broken = dict(hydrated)
    broken["feeds"] = []
    broken["providers"] = {
        "kagi": {"enabled": False, "categories": ["world"], "language": "en"},
        "research": {"enabled": False, "sources": ["arxiv"], "window_days": 14},
    }
    with pytest.raises(ValueError, match="enable at least one source"):
        save_agu_toml(target, broken)
    # Existing valid file on disk remains untouched
    assert load_agu_config(target).edition.target_minutes == 12


def test_setup_server_security_opml_and_save_end_to_end(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="loopback"):
        make_setup_server(tmp_path / "agu.toml", host="0.0.0.0")

    target = tmp_path / "agu.toml"
    server, url, csrf = make_setup_server(target, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # GET / serves HTML with embedded bootstrap JSON and strict CSP; static assets resolve cleanly
        with urlrequest.urlopen(url, timeout=10) as resp:
            assert resp.status == 200
            html_page = resp.read().decode("utf-8")
            assert "agu-bootstrap" in html_page
            assert "/assets/setup.css" in html_page
            assert "/assets/setup.js" in html_page
            assert "default-src 'self'" in resp.headers.get("Content-Security-Policy", "")
        with urlrequest.urlopen(url + "assets/basecoat.min.css", timeout=10) as resp:
            assert resp.status == 200
            assert "text/css" in resp.headers.get("Content-Type", "")
            assert ".btn" in resp.read().decode("utf-8")
        with urlrequest.urlopen(url + "assets/setup.css", timeout=10) as resp:
            assert resp.status == 200
            assert "text/css" in resp.headers.get("Content-Type", "")
            assert "--background:" in resp.read().decode("utf-8")
        with urlrequest.urlopen(url + "assets/setup.js", timeout=10) as resp:
            assert resp.status == 200
            assert "javascript" in resp.headers.get("Content-Type", "")
            assert "agu-bootstrap" in resp.read().decode("utf-8")

        # GET /api/state returns schema + initial state
        status, api_state = _http_json(url + "api/state")
        assert status == 200
        assert api_state["ok"] is True
        assert api_state["exists"] is False

        # Missing CSRF token -> 403
        status, err = _http_json(url + "api/validate", method="POST", body=api_state["state"])
        assert status == 403
        assert err["ok"] is False

        # Cross-origin POST even with CSRF -> 403
        status, err = _http_json(
            url + "api/validate",
            method="POST",
            body=api_state["state"],
            headers={"X-Agu-Csrf": csrf, "Origin": "https://evil.example"},
        )
        assert status == 403

        # Valid CSRF + same origin -> /api/parse-opml parses public feeds & blocks SSRF
        opml_xml = """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Science">
      <outline type="rss" text="Quanta" xmlUrl="https://www.quantamagazine.org/feed/" />
      <outline type="rss" text="Loopback" xmlUrl="http://127.0.0.1/private.xml" />
      <outline type="rss" text="Tailscale" xmlUrl="http://100.64.0.1/internal.xml" />
    </outline>
  </body>
</opml>"""
        status, parsed = _http_json(
            url + "api/parse-opml",
            method="POST",
            body={"opml": opml_xml, "default_language": "en"},
            headers={"X-Agu-Csrf": csrf, "Origin": url.rstrip("/")},
        )
        assert status == 200
        assert parsed["ok"] is True
        assert [f["url"] for f in parsed["feeds"]] == ["https://www.quantamagazine.org/feed/"]

        # Merge feed & save via /api/save
        new_state = api_state["state"]
        new_state["feeds"].extend(parsed["feeds"])
        status, saved = _http_json(
            url + "api/save",
            method="POST",
            body=new_state,
            headers={"X-Agu-Csrf": csrf, "Origin": url.rstrip("/")},
        )
        assert status == 200
        assert saved["ok"] is True
        loaded = load_agu_config(target)
        assert any(f.url == "https://www.quantamagazine.org/feed/" for f in loaded.feeds)

        # /api/shutdown stops the server cleanly
        status, shut = _http_json(
            url + "api/shutdown",
            method="POST",
            body={},
            headers={"X-Agu-Csrf": csrf},
        )
        assert status == 200
        assert shut["ok"] is True
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_property_render_agu_toml_roundtrips_arbitrary_inputs(tmp_path: Path) -> None:
    """Property: arbitrary valid titles, Unicode, quotes, overlapping interests, and duplicate feed names round-trip."""
    rng = random.Random(20261208)
    tricky_strings = [
        'Quote "Test"',
        "Back\\slash",
        "日本語 & Shqipëri",
        "Café — Morning",
        "</script><img src=x>",
        "Line1\nLine2",
    ]
    tricky_topics = [
        "open_source", "machine learning", "AI & Ethics", "3d-printing",
        "rust_lang", "science", "Science", "world", "typography",
    ]
    timezones = ["UTC", "Europe/London", "America/New_York", "Asia/Tokyo", "Europe/Berlin"]

    for idx in range(40):
        min_m = rng.randint(4, 10)
        target_m = rng.randint(min_m, min_m + 5)
        max_m = rng.randint(target_m, target_m + 6)
        broad = {rng.choice(tricky_topics): rng.randint(0, 3) for _ in range(4)}
        specific = {rng.choice(tricky_topics): rng.randint(0, 3) for _ in range(4)}
        appetite = rng.randint(0, 3)
        policy = "none" if appetite == 0 else rng.choice(["ordinary", "utility_only", "exception_only"])

        payload = {
            "edition": {
                "title": rng.choice(tricky_strings).replace("\n", " "),
                "timezone": rng.choice(timezones),
                "language": "en",
                "languages": ["en", rng.choice(["de", "fr", "sq", "ja", "zh-Hans"])],
                "minimum_minutes": min_m,
                "target_minutes": target_m,
                "maximum_minutes": max_m,
                "lookback_hours": rng.randint(12, 72),
                "cover_style": rng.choice(["aperture", "broadsheet", "none"]),
                "fetch_images": rng.choice([True, False]),
                "grayscale_images": rng.choice([True, False]),
            },
            "profile": {
                "city": rng.choice(["", "Lisbon", "Prishtinë", 'St. "John"']),
                "country_region": rng.choice(["World", "Japan", "Kosovo", "Portugal"]),
                "nearby_regions": [rng.choice(["Europe", "Asia", "Balkans"])],
                "exclusions": [rng.choice(["gossip", "betting", 'bad "word"'])],
                "world_news_appetite": rng.randint(0, 3),
                "broad_interests": broad,
                "specific_interests": specific,
                "local_information": {
                    "appetite": appetite,
                    "policy": policy,
                    "useful_categories": ["education", "public_events"],
                },
            },
            "providers": {
                "kagi": {"enabled": rng.choice([True, False]), "categories": ["world", "tech"], "language": "en"},
                "research": {"enabled": rng.choice([True, False]), "sources": ["arxiv", "github"], "window_days": 14},
            },
            "kobo": {"enabled": rng.choice([True, False]), "state_dir": "var/kobo", "keep_latest": 14},
            "feeds": [
                {
                    "id": "",
                    "name": "Same Name",
                    "url": f"https://example.org/feed-{idx}-a.xml",
                    "language": "en",
                    "section": rng.choice(tricky_strings).replace("\n", " "),
                    "priority": rng.randint(0, 3),
                    "extract_linked_pages": rng.choice([True, False]),
                },
                {
                    "id": "",
                    "name": "Same Name",
                    "url": f"https://example.org/feed-{idx}-b.xml",
                    "language": "sq",
                    "section": "Local",
                    "priority": 2,
                    "extract_linked_pages": True,
                },
            ],
        }
        toml_text = render_agu_toml(payload)
        _, cfg = validate_form_state(payload, base_dir=tmp_path)
        assert cfg.edition.minimum_minutes == min_m
        assert cfg.edition.target_minutes == target_m
        assert cfg.edition.maximum_minutes == max_m
        assert len(cfg.feeds) == 2
        assert len({f.id for f in cfg.feeds}) == 2
        # Re-rendering from hydrated state stays valid TOML
        path = tmp_path / f"case-{idx}.toml"
        path.write_text(toml_text, encoding="utf-8")
        hydrated, exists = load_form_state(path)
        assert exists is True
        _, cfg2 = validate_form_state(hydrated, base_dir=tmp_path)
        assert cfg2.edition.title == cfg.edition.title
        assert cfg2.profile.interests == cfg.profile.interests


def test_fresh_mode_starts_from_zero(tmp_path: Path) -> None:
    blank = blank_form_state()
    assert blank["profile"]["broad_interests"] == {}
    assert blank["profile"]["specific_interests"] == {}
    assert blank["feeds"] == []
    assert blank["providers"]["kagi"]["enabled"] is False
    assert blank["providers"]["research"]["enabled"] is False

    # Even when a config already exists on disk, fresh=True starts from zero!
    existing = tmp_path / "agu.toml"
    save_agu_toml(existing, default_form_state())
    state, exists = load_form_state(existing, fresh=True)
    assert exists is False
    assert state["feeds"] == []
    assert state["profile"]["broad_interests"] == {}

    server, url, csrf = make_setup_server(existing, host="127.0.0.1", port=0, fresh=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, api_state = _http_json(url + "api/state")
        assert status == 200
        assert api_state["fresh"] is True
        assert api_state["state"]["feeds"] == []
        # Validating empty fresh state returns ok=False with rendered preview TOML
        status, val = _http_json(
            url + "api/validate",
            method="POST",
            body=api_state["state"],
            headers={"X-Agu-Csrf": csrf},
        )
        assert status == 200
        assert val["ok"] is False
        assert "[edition]" in val["toml"]
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_cli_setup_and_init_web_help(capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        agu_main(["setup", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out.lower()
    assert "local web studio" in out
    assert "--fresh" in out

    with pytest.raises(SystemExit) as exc2:
        agu_main(["init", "--help"])
    assert exc2.value.code == 0
    out2 = capsys.readouterr().out
    assert "--web" in out2
    assert "--fresh" in out2
