# agu

agu is a finite, personalized morning edition for your e-reader.

Morning-first, offline-first, and publication-first: enough information for now,
without an infinite feed or engagement optimization.

The live publication path retains the Phase 1.6 Kobo reading improvements. Phase 2A.1 refines the separate offline editorial experiment with story admission, reader utility, topic specificity, and marginal edition composition. It has no delivery service, scheduler, web UI, AI, or accounts.

## Requirements

- Python 3.11+
- Java plus [EPUBCheck](https://www.w3.org/publishing/epubcheck/) for development validation
- Calibre or another EPUB reader to inspect the result

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/agu --config config/example.toml
```

The example has three public feeds and disables linked-page extraction. Edit `config/example.toml`, especially the title and timezone, for personal use. Set `extract_linked_pages = true` only for sources whose linked pages you are permitted to retrieve; full feed content always takes precedence.

A run can also fetch one qualifying lead image per selected article, including
from full feed content. Only publisher-host HTTPS JPEG/PNG images are accepted;
they are decoded, resized, and embedded locally. Image failures omit the image
and caption. Use sources permitted for your intended publication.

Output is written under `output/`; operational identity and bounded feed-response cache state live under `var/`. Both are ignored by Git. Paths are resolved relative to the TOML file.

Override the time window or output directory without editing the profile:

```bash
.venv/bin/agu --config config/example.toml --hours 48 --output-dir /tmp/digests
```

Logs are newline-delimited JSON on stderr. A feed, entry, or linked-page failure is recorded and skipped; the command fails when every feed fails or the final EPUB cannot pass its built-in structural check and be written atomically.

## Run the editorial experiment (Phase 2A.1)

```bash
.venv/bin/python -m ereader_digest.editorial_demo \
  --profile config/editorial-example.toml \
  --fixture tests/fixtures/editorial-candidates.toml \
  --output docs/EDITORIAL_DEBUG.md
```

This uses 22 fictional source reports describing 20 candidate stories and the
example Kosovo reader's 12-minute budget. Edit interests using only importance
1, 2, or 3. Location and optional nearby-region labels influence relevance;
optional preferred sources add a small bonus and never guarantee inclusion.
There is no source-count limit. The full admission decisions, separate signals,
and assembly trace appear in [the development report](docs/EDITORIAL_DEBUG.md).
The same command also writes [the 8/12/20-minute comparison](docs/EDITORIAL_COMPARISON.md)
for this reader and two synthetic readers in `config/editorial-developer.toml`
and `config/editorial-regional.toml`. Optional declared tools establish practical
applicability; they are not detected from the machine or required profile fields.

Presentation costs and candidate annotations are authored test inputs. The
experiment allocates brief/standard/deep options but does not rewrite prose or
produce a personalized EPUB yet. The live build command above is unchanged.
See [the Phase 2A.1 policy, findings, and limitations](docs/PHASE_2A_1.md). The corrected real-source Phase 2B selection and development EPUB are documented in [the Step 5 publication report](docs/PHASE_2B_PUBLICATION.md). The unchanged-method Sep 9 replay is documented in [the control-edition report](docs/PHASE_2B_CONTROL_2026-09-09.md).

## Test and validate

```bash
EPUBCHECK_JAR=/path/to/epubcheck.jar make check
make handoff PHASE=2a.1
# Optional, explicitly selected current sample (never included automatically):
make handoff PHASE=2a.1 SAMPLES="output/agu-morning-edition-YYYY-MM-DD.epub"
java -jar /path/to/epubcheck.jar output/agu-morning-edition-YYYY-MM-DD.epub
```

`make check` runs the full suite, EPUBCheck, a wheel build and installed CLI smoke
tests; it fails if EPUBCheck is unavailable. Export `EPUBCHECK_JAR` once, or install
an `epubcheck` executable, to use plain `make check`. The build may download the
already-declared setuptools build dependency. `PYTHON=python3` overrides the default
`.venv/bin/python` when using another environment.

`make handoff` packages current contents of tracked project files (stage new files
first), plus any explicit sample EPUBs under `output/`. It writes a ZIP, contents
listing and SHA-256 sidecar under `review/`, with an internal SHA-256 manifest.
Ignored/private state and prior bundles are excluded; obvious secret patterns and
EPUB sample contents are scanned, without printing matched values. This lightweight
scan is not a complete secret detector. Run `make check` before handing off; bundling
does not implicitly rerun validation. CI runs validation only, never handoff uploads.

Open the issue from a file manager, or with Calibre:

```bash
ebook-viewer output/agu-morning-edition-YYYY-MM-DD.epub
```

## Workspaces

See [the workspace guide](docs/WORKSPACE.md) for the native agu and Ka’agu worktree layout, shared code, captured snapshots, offline replay, and generated-output policy.

The experimental provider-neutral, no-Kagi/no-LLM workflow is documented in [Autonomous curiosity edition](docs/AUTONOMOUS_CURIOSITY.md) and is available as `agu morning --profile <reader.toml>`.

## Architecture

The distribution and primary command are named `agu`. The Python package remains
`ereader_digest` to avoid import/packaging churn; `python -m ereader_digest` and
the `ereader-digest` command remain supported. Existing installations should use
a fresh virtual environment for the distribution-name transition rather than
keep two editable distributions pointing at the same package. No checkout
directory, database, or historical artifact is renamed. Edition titles remain
user-configurable; `agu morning edition` is only the example title.

`cli.py` parses configuration and calls `pipeline.run()`. The callable pipeline coordinates feed fetching, normalization, SQLite identity, deterministic selection, optional extraction, images, morning presentation, creation of an `Edition`, and EPUB packaging. It does not depend on argparse or terminal state. See [the architecture notes](docs/ARCHITECTURE.md).

The live pipeline still uses `max_items` as a safety ceiling. The separate
`editorial.select_edition()` function operates on `Story` objects and produces
ordered `EditionItem` plans with no required fill and up to 5% overrun (maximum
one minute) only for strong marginal contributions. Debug signals are separate
from those choices and have no path into the EPUB renderer.

The first real issue contained four articles and took approximately the same time
as a morning coffee (~7 estimated minutes). The reading-time algorithm and source
grouping are unchanged. Phase 1.6 normalizes dense emphasis, omits block code with
one neutral note, reduces prose links, and adds selected offline images. Extraction
and the renderer still support full code. The rebuilt sample estimates 6 minutes
from its new text. See the [Phase 1.6 report](docs/PHASE_1_6.md) and the historical
[first Kobo findings](docs/PHASE_1_5.md). Phase 2B has a frozen,
replay-verified [real morning snapshot](docs/PHASE_2B_SNAPSHOT.md) and a
[reviewed 48-Story candidate set](docs/PHASE_2B_PREPARATION.md). One bounded
[Phase 2A.2 policy calibration](docs/PHASE_2A_2.md) used the same exact 18-Story
ready pool, profiles, costs, and budgets. The updated
[deterministic 8/12/20-minute report](docs/PHASE_2B_SELECTION.md) passes the
policy-review gate. Publication resolution and EPUB generation have not begun.

Review bundles are named `review/phase-<PHASE>-review.zip`; the developer commands
above replace the former phase-specific packaging command.

Self-hosted Kobo delivery now has a saved per-reader setup CLI, `agu-delivery`, separate from editorial profiles and generation. See [self-hosted Kobo setup](docs/SELF_HOSTED_KOBO_SETUP.md) for library initialization, preflight, publication and the remaining physical-device gate.
