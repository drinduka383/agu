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

## Editorial correctness boundaries

The autonomous corpus keeps assessment-only feed/API evidence separately from its renderable `Story` objects. The existing public discovery adapters supply metadata for local assessment; linked-page enrichment and unknown providers do not qualify. Adapter metadata can deny assessment (`assessment_permission = "denied"`) or leave it unestablished. This is a discovery-interface permission boundary, not a copyright license or a claim that every future feed permits analysis. Do not add an interface whose terms prohibit acquisition or analysis. RSS availability alone is not a republication permission.

Relevance and the existing information-value assessor can inspect this private evidence. Rendering, visible costs, continuity fingerprints, and publication history use only the permitted story content. Assessment-only prose stays out of EPUBs and exported reports: its diagnostic strings are replaced by hashes and lengths, while evidence dimensions and numerical scores remain inspectable. Raw captures stay local and must never be committed or included in public diagnostic bundles.

Diagnostics report source information value and `renderable_information_value` separately, along with `publication_eligible`. A strong private abstract does not create a publishable reading: when the permitted content fails the existing information floor, the item remains excluded. No metadata pointer competition, generated summaries, or excerpt publication has been introduced.

The compositor checks this eligibility before the hard budget. A candidate with inadequate permitted reading content is reported as below the information floor even if no time remains. A qualified reading that cannot fit still receives `over_maximum`.

A whole story can cross the profile's soft target only with **substantial permitted visible evidence** under the existing assessor. This applies to initial selection, substitution, and refill. Crossing does not guarantee selection; the hard maximum, continuity, and other eligibility rules still apply. Profile durations are unchanged and underfill remains valid.

### Outstanding issues

- The existing 70-word profile-detail threshold and shallow numerical/method cues can reward padding. These three correctness repairs do not recalibrate or fix that weakness.
- The native renderer truncates article identifiers to 16 characters. Multiple `agu:openalex:` stories can collide. This independent navigation defect needs a narrow unique-anchor fix before publishing such a lineup; it is not repaired here.
- Separating assessment evidence from reader text does not solve publication permissions or source breadth. Valuable source records can remain unsuitable for a standalone EPUB reading.
- Review replay is not publication and never registers its stories in canonical history.
