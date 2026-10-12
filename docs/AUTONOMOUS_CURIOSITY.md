# Autonomous curiosity edition

The `agu morning` command is the strict no-Kagi, no-LLM route. It runs deterministic acquisition, shared `Story` normalization, Ka’agu's source-neutral relevance/evidence/continuity/composition path, and the existing EPUB renderer. It does not call an AI service, require a Kagi account, or fetch publisher article pages for enrichment. The earlier `agu --config ...` command still dispatches to the original local-feed pipeline.

## Run and replay

Install the project in the Python environment you use for agu, then run:

```sh
agu morning --profile config/alpha-prishtina.toml
```

The default edition is written under `output/agu/<profile>/<local-date>/agu.epub`; the profile has a separate history file under `output/agu/profiles/<profile>/history.json`. History is advanced only after the EPUB has been built and validated. A profile can set `enabled_providers` to a subset of `openalex`, `arxiv`, `github`, `rss`, `pubmed`, `eric`, `mit_news`, and `plos`; when omitted, all supported no-Kagi sources are enabled. `contextual_interests` provides per-interest phrases which must appear in the article evidence before that interest is counted.

To create a clearly marked review without advancing history, pass `--review`. To replay an existing immutable snapshot without network access, pass `--replay --snapshot <snapshot-directory>`. Use a new `--output` path for each replay. Reviews/replays use an isolated history input by default; pass `--history <reader-history.json>` to evaluate continuity against an existing reader's state. In review/replay mode the history path is read only.

Example retrospective review, with an explicit local issue date and isolated output:

```sh
agu morning --profile config/alpha-prishtina.toml --review \
  --as-of 2026-10-12 \
  --output output/agu/reviews/drin/2026-10-12/agu.epub \
  --snapshot output/agu/reviews/drin/2026-10-12/snapshot \
  --history output/kaagu/history.json
```

The command writes `diagnostics.json`, `selection.json`, and `run-manifest.json` beside the EPUB. The snapshot records bounded provider responses and checksums. Existing snapshot and EPUB destinations are not overwritten.

## Source and reuse policy

The default discovery path reuses the deterministic native `DiscoveryPlan` adapters for OpenAlex, arXiv, RSS/Atom, and GitHub releases, then reuses Ka’agu's direct-source adapters for PubMed, ERIC, MIT Robotics, and PLOS feeds. No Kagi News request is made. Discovery reads feed/API records only: it does not crawl linked publisher pages or acquire images.

Story bodies are included only when the record has a reuse basis the adapter recognizes:

- arXiv API metadata (including title/abstract/author metadata) is treated as CC0; this does not grant rights to redistribute the paper or PDF. See [arXiv API terms](https://info.arxiv.org/help/api/tou.html) and [arXiv licensing](https://info.arxiv.org/help/license/index.html).
- OpenAlex metadata is treated as CC0 under the [OpenAlex data license documentation](https://help.openalex.org/data/how-its-built/). OpenAlex aggregates third-party scholarly metadata, so public redistribution still needs a legal review of the relevant records and provider terms.
- PLOS abstract text is included only when the individual feed record supplies CC BY 4.0 licensing evidence. The publisher's general [terms](https://plos.org/terms-of-use/) and [content-license page](https://journals.plos.org/plosone/s/content-license) explain the default and record exceptions; the default alone is not accepted by the adapter. Third-party figures/images are not included.
- Other RSS descriptions, GitHub release notes, PubMed abstracts, ERIC abstracts, and MIT RSS prose remain metadata-only unless that exact record supplies a recognized license. Their titles, dates, authors, identifiers and original links may be shown as discovery metadata; full articles and images are not copied.

The editor can reject metadata-only items when a headline/link does not provide enough evidence for a useful story. This is intentional: thin source material produces an underfilled edition instead of invented prose. No source text is rewritten or supplemented from model knowledge.

## Limits of this milestone

This is an automatic, inspectable rules-based editor, not proof of human-quality editorial judgment. Relevance depends on explicit aliases and source-query coverage; whole-edition overlap checks are conservative; RSS metadata can be thin; public-source reuse rights remain record- and jurisdiction-dependent. The reading-time cost uses rendered article text and the actual representative source label, but excludes the shared title page and table of contents as the existing Ka’agu composer does. No topic/provider quotas or learned diversity mechanism are used.
