"""Package only reviewed files; never archive the workspace wholesale."""
import hashlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    # An explicit inclusion list keeps real profiles, state, prior ZIPs, and
    # environments out. Revisit this list when adding a reviewable file type.
    files = {ROOT / name for name in (
        ".gitignore", "README.md", "pyproject.toml",
        "config/example.toml", "config/editorial-example.toml",
        "config/editorial-developer.toml", "config/editorial-regional.toml",
        "scripts/build_review_bundle.py",
    )}
    for pattern in (
        "src/ereader_digest/*.py", "tests/test_*.py", "tests/fixtures/*.html",
        "tests/fixtures/*.toml", "tests/fixtures/README.md", "docs/*.md",
    ):
        files.update(ROOT.glob(pattern))
    payloads = {}
    for path in sorted(files):
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"review member is not a regular project file: {path.name}")
        payloads[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    required = {"docs/PHASE_2A_1.md", "docs/EDITORIAL_DEBUG.md", "docs/EDITORIAL_COMPARISON.md", "tests/test_editorial.py"}
    if not required.issubset(payloads):
        raise ValueError("Phase 2A.1 findings, debug/comparison report, or tests missing")
    manifest = "".join(f"{hashlib.sha256(body).hexdigest()}  {name}\n"
                       for name, body in sorted(payloads.items()))
    payloads["MANIFEST.sha256"] = manifest.encode()
    output = ROOT / "review/phase-2a.1-review.zip"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".zip.tmp")
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            for name, body in sorted(payloads.items()):
                archive.writestr(name, body)
        with ZipFile(temporary) as archive:
            if archive.testzip() is not None or set(archive.namelist()) != set(payloads):
                raise ValueError("review ZIP integrity/membership check failed")
            for name, expected in payloads.items():
                if archive.read(name) != expected:
                    raise ValueError(f"review ZIP content mismatch: {name}")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    listing = "Phase 2A.1 review bundle contents (ZIP CRC and byte comparisons verified)\n\n"
    listing += "".join(f"{len(body):>8}  {name}\n" for name, body in sorted(payloads.items()))
    listing += f"\n{len(payloads)} files; {output.stat().st_size} ZIP bytes.\n"
    listing += f"ZIP SHA-256: {hashlib.sha256(output.read_bytes()).hexdigest()}\n"
    output.with_name("phase-2a.1-review-contents.txt").write_text(listing, encoding="utf-8")
    print(f"{output.relative_to(ROOT)}: {len(payloads)} files, {output.stat().st_size} bytes; integrity verified")


if __name__ == "__main__":
    main()
