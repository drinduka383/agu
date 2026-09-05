# E-reader Digest

A local-first tool for building a programmable personal morning edition: one finite, dated publication for an e-reader, with enough information for now.

Phase 1 uses RSS/Atom as its first source type and intentionally provides one command, one TOML profile, one SQLite database, and local EPUB output. It is not an RSS inbox and has no delivery service, scheduler, web UI, AI, or device integration.

## Requirements

- Python 3.11+
- Java plus [EPUBCheck](https://www.w3.org/publishing/epubcheck/) for development validation
- Calibre or another EPUB reader to inspect the result

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m ereader_digest --config config/example.toml
```

The example has three public feeds and disables linked-page extraction. Edit `config/example.toml`, especially the title and timezone, for personal use. Set `extract_linked_pages = true` only for sources whose linked pages you are permitted to retrieve; full feed content always takes precedence.

Output is written under `output/`; operational identity and bounded feed-response cache state live under `var/`. Both are ignored by Git. Paths are resolved relative to the TOML file.

Override the time window or output directory without editing the profile:

```bash
.venv/bin/ereader-digest --config config/example.toml --hours 48 --output-dir /tmp/digests
```

Logs are newline-delimited JSON on stderr. A feed, entry, or linked-page failure is recorded and skipped; the command fails when every feed fails or the final EPUB cannot pass its built-in structural check and be written atomically.

## Test and validate

```bash
.venv/bin/pytest
EPUBCHECK_JAR=/path/to/epubcheck.jar .venv/bin/pytest tests/test_epubcheck.py
java -jar /path/to/epubcheck.jar output/drin-s-morning-paper-YYYY-MM-DD.epub
```

The EPUBCheck test skips when neither `EPUBCHECK_JAR` nor an `epubcheck` executable is available.

Open the issue from a file manager, or with Calibre:

```bash
ebook-viewer output/drin-s-morning-paper-YYYY-MM-DD.epub
```

## Architecture

`cli.py` parses configuration and calls `pipeline.run()`. The callable pipeline coordinates feed fetching, normalization, SQLite identity, deterministic selection, creation of an `Edition`, optional extraction, and EPUB packaging. It does not depend on argparse or terminal state. See [the architecture notes](docs/ARCHITECTURE.md).

The MVP estimates reading time but still uses `max_items` as a safety ceiling. Time-budgeted Quick/Regular/Long composition and brief/standard/deep presentation are deliberately future editorial work.
