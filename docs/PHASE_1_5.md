# Phase 1.5 — Kobo publication quality

Recorded 2026-09-05. Scope ends before Phase 2.

## Reading evidence

The technical MVP worked on a real Kobo and the reader positively validated the
product concept. The four-article issue (~7 estimated minutes) and a morning
coffee finished almost exactly together, even during a slightly rushed morning.
This supports the finite edition and attention-budget direction. It is one
successful session, not yet evidence of a sustained daily habit.

The reader found the issue interesting despite weak personalization, reported no
obvious filler or skipping, and found the Raspberry Pi article most interesting.
The NASA fire-drill story was somewhat interesting but geographically irrelevant
to a reader in Kosovo. Record this for future editorial ranking; no geographic
filter or personalization has been added. Reaching for the Kobo instead of the
phone felt plausible. Two people reading their own morning papers over coffee
and discussing the stories is another possible use, not a new feature commitment.

The existing estimate remains 220 words/minute, rounded up per article with a
one-minute minimum. The rebuilt issue still estimates **7 minutes**. The earlier
theoretical 8–20-minute range is not a reason to change that algorithm or pad the
issue. Adjustable Quick (~8 min), Regular (~12–15 min), and Long (~20 min) budgets
remain future work, as do editorial omission/abridgement and presentation depth.

## Extraction diagnosis

The original run's cached RSS responses are available locally. All four selected
articles have full feed content, so the linked-page/Trafilatura path was bypassed.
The feed already carried the structure; our `_TextExtractor` stripped the tags
and `text_to_xhtml` turned every nonempty line into a paragraph.

- The three Raspberry Pi lines beginning “A pre-production…”, “The ST7789…” and
  “The least messy…” are actual `figcaption` elements inside image `figure`
  elements. Their images have empty `alt` attributes. They are neither ordinary
  source paragraphs nor text invented by Trafilatura.
- A fourth Raspberry Pi caption describes an embedded receipt-printer video.
  Feedparser leaves an empty embed wrapper and the caption. Omitting only `img`
  would therefore have left another orphan.
- The Raspberry Pi sample is already `pre > code`: **22 lines, 19 nonempty**.
  Those 19 nonempty lines became 19 paragraphs. The feed also has two headings,
  three inline code elements, emphasis, and links that were flattened.
- NASA's webinar and lunar articles have `figcaption` **siblings** of `figure`,
  with nested caption text and photo credits. The webinar's caption repeats the
  image's alt description, but the old extractor emitted the caption text; it
  did not read the `alt` attribute. The captions and credits explain the detached
  image descriptions in those articles too.
- NASA's webinar feed directly contains the nested Share/Details/Last Updated/
  Location/Related Terms widget and its date, location, General, and Events
  values. The fire-drill feed includes an explicit `-end-` marker, a contact
  paragraph with `br` separators, and subscribe/unsubscribe instructions.

Reduced, attributed reproductions are in [the fixture notes](../tests/fixtures/README.md).

## Implementation

`clean_to_xhtml` now uses a small HTML tag/attribute allowlist, preserving
paragraphs, relative heading levels beneath the article heading, ordered and
unordered lists, blockquotes, preformatted code, inline code, emphasis, citations,
and safe links. Ordered-list start/value/reversed attributes survive. Scripts,
forms, frames, remote styling, event attributes, controls, hidden content, and
unsupported embedded media are removed. Relative and fragment links point back
to the source article, avoiding broken EPUB-local anchors; rejected link targets
leave their readable labels. XML-invalid characters are filtered.

Media-only figures and their captions are omitted together. Detached semantic
captions and explicit caption classes are omitted too. Text/code/quotation figures
can retain their captions. We do not guess that an ordinary paragraph is a caption
because it mentions a desk, photograph, or screen.

Linked-page extraction now requests Trafilatura's structured XML with formatting
and links, then maps it through the same sanitizer. Inspection of installed
Trafilatura 2.2.0 found that its HTML output maps inline and block code to `pre`,
sometimes nesting `pre` inside `pre` or paragraphs. XML retains the context needed
for the tested distinction. Media is pruned before extraction can detach captions.
Full feed content still takes precedence; failed linked extraction still falls
back to the feed. Trafilatura remains a precision-oriented extractor and may omit
source elements; this change does not promise lossless extraction from every site.
See [Trafilatura's extraction options](https://trafilatura.readthedocs.io/en/latest/corefunctions.html).

Footer cleanup has narrow, source-independent rules:

- Remove a trailing short-label cluster beginning with Share/Details only when at
  least three distinct UI/metadata labels corroborate it. Include the associated
  short values; stop at prose, quotations, figures, or code. Isolated “Location”,
  “General”, or “Events” remain untouched.
- Remove a recognizable trailing newsletter invitation or the observed explicit
  email subscribe/unsubscribe instructions. Keep sentences discussing those words.
- Remove a press-contact suffix only after an explicit end/contact marker and
  with both email and phone evidence in a short, contact-shaped suffix. Keep the
  useful research-center link and substantive event/RSVP contact information.
- Remove the standard trailing two-link “The post … appeared first on …” feed
  attribution; the article still has its source header and original-source link.

These English suffix heuristics deliberately leave ambiguous boilerplate in
place. They use no NASA hostnames, IDs, or publisher-specific layout selectors.
Fixtures cover both removal and legitimate prose that must remain.

Code uses monospace, `white-space: pre-wrap`, a compact 1.2 line height, modest
font sizing/margins, and long-line wrapping. There is no horizontal scrolling,
syntax highlighting, fixed height, or forced keep-together rule for an entire
code sample. Source code is retained in full; editorial abridgement is deferred.

The visible contents page still doubles as EPUB navigation, with source sections
and clickable article entries. It drops the repeated issue date and uses compact
list spacing. TOC titles longer than 72 characters are shortened at word boundaries;
article headings retain full titles. All four real titles fit unchanged. No
author/date/reading-time metadata is repeated in the TOC.

Approximately 3–4 top-level sections remains a practical future composition aim,
not a new grouping rule or forced minimum. This issue keeps its **two** populated
source sections. The design aims for roughly one comfortable reader screen of
contents for a short edition; screen size, font, margins, line spacing, and reader
settings determine pagination. No page-count guarantee or CSS clipping is used.

## Useful images later

Basic image inclusion is not a sufficiently small, robust, rights-verified change
for this pass. No downloader, selection policy, image files, or image manifest
entries were added. Existing original-source links remain available.

A later proposal should cover:

1. Explicit selection of a diagram, chart, or photograph that materially explains
   the story; omit decoration, trackers, logos, and redundant images. Selection
   must precede downloading, with a small count/size budget.
2. Per-source/per-asset permission and attribution review, including third-party
   credits and intended personal versus redistributed use. Do not infer image
   rights from an accessible URL, an RSS feed, or the extractor's software licence.
3. One association between image, alt text, caption, credit, and provenance. Repair
   sibling captions into the figure when the association is explicit. Use a
   `figure` with `img` and an optional first/last `figcaption`; alt text describes
   the image while the caption remains visible accompanying context. This follows
   the [HTML figure/caption model](https://html.spec.whatwg.org/multipage/grouping-content.html#the-figure-element).
4. Bounded, permitted HTTP retrieval with URL/redirect validation, timeouts, MIME
   and decoded-format checks, byte/dimension/pixel caps, and supported JPEG/PNG
   handling. Skip image and caption together on failure.
5. Local resources in the EPUB manifest, relative XHTML references, no remote
   image dependencies, useful alt text, and simple responsive sizing. Validate
   against [EPUB 3.3](https://www.w3.org/TR/epub-33/) and EPUBCheck, then reread on
   the actual Kobo at normal and enlarged text settings.

## Validation and exact real-issue comparison

The full pipeline rebuilt the **same cached real feeds, configuration, and original
clock**, using an isolated SQLite copy. This avoids feed churn obscuring publication
changes. It is real article content, not the reduced regression fixtures. The
original EPUB and operational database were preserved; no live article or image
requests were made for this comparison.

- Original: `output/drin-s-morning-paper-2026-09-05.epub`
- New sample: `output/phase-1.5/drin-s-morning-paper-2026-09-05.epub`
- Machine-readable comparison: `output/phase-1.5/comparison.json`

| Article body (header metadata excluded) | Previous issue | Phase 1.5 |
|---|---|---|
| Raspberry Pi splash screens | 34 paragraphs | 8 paragraphs, 2 subheadings, 1 complete code block, 3 inline code spans, 4 links, emphasis |
| NASA fire training | 10 paragraphs | 4 paragraphs and 1 link; end marker, contact block, subscription suffix omitted |
| NASA accessible webinar | 22 paragraphs | 6 paragraphs, one 5-item list, 3 links, emphasis; image caption/credit and 9 widget labels/values omitted |
| Lunar occultation | 4 paragraphs | 2 paragraphs and 1 link; image caption/credit omitted |

Article selection, ordering, article IDs, source section paths, full article titles,
author/date metadata, and per-article estimates are identical. Both editions have
four articles, two source sections, and a 7-minute estimate. No media is packaged.
The EPUB changed from 7,192 to 6,890 bytes; smaller size is incidental, not a goal.

Validation commands (set `EPUBCHECK_JAR` to the installed checker):

```bash
export EPUBCHECK_JAR=/path/to/epubcheck.jar
.venv/bin/pytest
java -jar "$EPUBCHECK_JAR" output/phase-1.5/drin-s-morning-paper-2026-09-05.epub
```

The full test suite, including EPUBCheck on basic and rich fixture publications,
passed: **33 tests, no skips**. EPUBCheck **5.3.0**, applying EPUB 3.3 rules,
reported **0 fatals, 0 errors, 0 warnings, 0 infos** for the rebuilt real sample.
Retained real-article paragraphs and the complete code sample were compared with
the cached source content; the prose and code text match. Dependency checks and
`git diff --check` also passed.
The new sample has not yet been reread on the physical Kobo; code density and TOC
fit still need that device observation. Phase 2 has not started.
