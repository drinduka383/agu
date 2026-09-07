"""Tracked-file handoff with explicit sample opt-in; never archive the workspace."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
SECRET = re.compile(
    rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"
    rb"|\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|AKIA[0-9A-Z]{16}|sk-(?:proj-)?[A-Za-z0-9_-]{32,})"
    rb"|(?i:\b(?:password|passwd|api_key|access_token|client_secret)\s*[:=]\s*[\x22\x27][^\x22\x27\n]{8,}[\x22\x27])"
)
URL_CREDENTIALS = re.compile(rb"https?://[^\s/:<>\x22\x27]+:[^\s/@<>\x22\x27]+@[^\s<>\x22\x27]+")


def scan(name: str, body: bytes) -> None:
    """Obvious patterns only, not a complete secret detector; never print matches."""
    if SECRET.search(body):
        raise ValueError(f"possible secret in {name}; inspect locally")
    for match in URL_CREDENTIALS.finditer(body):
        url = urlsplit(match.group().decode("utf-8", errors="replace"))
        # Exact, known security-test placeholders; not a blanket tests/ exemption.
        if not (name in {"tests/test_extract.py", "tests/test_images.py"}
                and url.hostname == "example.test" and url.username == "user" and url.password == "pass"):
            raise ValueError(f"credential-bearing URL in {name}; inspect locally")


def ignored(root: Path, name: str) -> bool:
    result = subprocess.run(["git", "check-ignore", "--no-index", "-q", "--", name], cwd=root)
    if result.returncode not in (0, 1):
        raise ValueError("git ignore check failed")
    return result.returncode == 0


def build(root: Path, phase: str, samples: list[str]) -> Path:
    if not re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", phase):
        raise ValueError("PHASE is required: use lowercase letters/digits separated by dots or hyphens")
    output = root / f"review/phase-{phase}-review.zip"
    if not ignored(root, output.relative_to(root).as_posix()):
        raise ValueError("review ZIP must be Git-ignored")
    if (root / "review").is_symlink():
        raise ValueError("review directory must not be a symlink")
    names = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode().split("\0")
    payloads = {}
    for name in sorted(filter(None, names)):
        path = root / name
        if not (name in {".gitignore", "README.md", "Makefile", "pyproject.toml", "LICENSE", "uv.lock"}
                or name.startswith(("src/", "tests/", "config/", "docs/", "scripts/", ".github/workflows/"))):
            continue
        if ignored(root, name):
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():
            raise ValueError(f"not a regular project file: {name}")
        body = path.read_bytes()
        scan(name, body)
        payloads[name] = body
    if not {"README.md", "pyproject.toml"} <= payloads.keys():
        raise ValueError("tracked README/project metadata missing")
    for name in samples:
        path = root / name
        if (Path(name).is_absolute() or ".." in Path(name).parts or not name.startswith("output/")
                or path.suffix != ".epub" or path.is_symlink() or not path.is_file()
                or not path.resolve().is_relative_to(root / "output")):
            raise ValueError("samples must be explicitly named regular EPUB files under output/")
        with ZipFile(path) as sample:
            if sum(item.file_size for item in sample.infolist()) > 100_000_000:
                raise ValueError("sample EPUB exceeds 100 MB uncompressed review limit")
            if sample.read("mimetype") != b"application/epub+zip" or sample.testzip() is not None:
                raise ValueError("invalid sample EPUB")
            for member in sample.namelist():
                scan(name, sample.read(member))
        payloads[name] = path.read_bytes()
    manifest = "".join(f"{hashlib.sha256(body).hexdigest()}  {name}\n" for name, body in sorted(payloads.items()))
    payloads["MANIFEST.sha256"] = manifest.encode()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".zip.tmp")
    if temporary.is_symlink():
        raise ValueError("temporary review path must not be a symlink")
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            for name, body in sorted(payloads.items()):
                archive.writestr(name, body)
        with ZipFile(temporary) as archive:
            if archive.testzip() is not None or len(archive.namelist()) != len(payloads):
                raise ValueError("ZIP integrity/membership check failed")
            for name, body in payloads.items():
                if archive.read(name) != body:
                    raise ValueError(f"ZIP byte comparison failed: {name}")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    listing = "".join(f"{len(body):>8}  {name}\n" for name, body in sorted(payloads.items()))
    # Atomic replacement also avoids following a pre-existing sidecar symlink.
    for suffix, body in {
        "-contents.txt": listing,
        ".zip.sha256": f"{hashlib.sha256(output.read_bytes()).hexdigest()}  {output.name}\n",
    }.items():
        target = output.with_name(output.stem + suffix)
        temp = target.with_suffix(target.suffix + ".tmp")
        if temp.is_symlink():
            raise ValueError("temporary sidecar must not be a symlink")
        temp.write_text(body, encoding="utf-8")
        temp.replace(target)
    print(f"handoff PASS: {output.relative_to(root)} ({len(payloads)} files, {output.stat().st_size} bytes); "
          "secret scan, CRC, bytes and SHA-256 manifest verified")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", default=os.environ.get("PHASE", ""))
    parser.add_argument("--sample", action="append", default=[])
    args = parser.parse_args()
    try:
        build(ROOT, args.phase, args.sample)
    except (OSError, ValueError, KeyError, BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f"handoff FAILED: {error}\n")


if __name__ == "__main__":
    main()
