"""Strict local/CI validation; no review uploads or live-source builds."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    jar = os.environ.get("EPUBCHECK_JAR")
    if jar:
        if not Path(jar).is_file() or not shutil.which("java"):
            raise ValueError("EPUBCHECK_JAR must name an existing JAR and Java must be installed")
    elif not shutil.which("epubcheck"):
        raise ValueError("set EPUBCHECK_JAR or install epubcheck; check does not silently skip EPUB validation")
    subprocess.run([sys.executable, "-m", "pytest"], cwd=ROOT, check=True)
    with tempfile.TemporaryDirectory(prefix="agu-check-") as temporary:
        directory = Path(temporary)
        subprocess.run([sys.executable, "-m", "pip", "wheel", ".", "--no-deps",
                        "--disable-pip-version-check", "--wheel-dir", temporary], cwd=ROOT, check=True)
        wheels = list(directory.glob("agu-*.whl"))
        if len(wheels) != 1:
            raise ValueError("expected exactly one agu wheel")
        installed = directory / "installed"
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
                        "--disable-pip-version-check", "--target", str(installed), str(wheels[0])], check=True)
        env = {**os.environ, "PYTHONPATH": str(installed)}
        # Load the built package, not the editable checkout; dependencies use this interpreter.
        subprocess.run([sys.executable, "-c",
                        "import ereader_digest; from pathlib import Path; "
                        "assert Path(ereader_digest.__file__).resolve().is_relative_to(Path('installed').resolve())"],
                       cwd=directory, env=env, check=True)
        for command, expected in (
            ("agu", "agu: finite, multilingual, self-hosted morning edition"),
            ("ereader-digest", "agu: build a local morning edition EPUB"),
            ("agu-kobo", "Self-hosted native Kobo Sync server"),
        ):
            script = next(
                (
                    candidate
                    for folder in ("bin", "Scripts")
                    for suffix in (".exe", "")
                    if (candidate := installed / folder / f"{command}{suffix}").is_file()
                ),
                None,
            )
            if script is None:
                raise ValueError(f"{command} console script missing from wheel install")
            argv = [str(script), "--help"] if script.suffix.lower() == ".exe" else [sys.executable, str(script), "--help"]
            result = subprocess.run(argv, cwd=directory, env=env, check=True, capture_output=True, text=True)
            if expected not in result.stdout:
                raise ValueError(f"{command} help smoke test failed")
    print("check PASS: pytest + EPUBCheck, wheel build, agu and compatibility CLI smoke tests")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"check FAILED: {error}")
