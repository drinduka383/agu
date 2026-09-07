# Phase 1.6 — publication-first proofreading

Recorded 2026-09-05. Scope: a second Kobo-driven quality pass. Phase 2 remains stopped.

## Image dependency decision (recorded before adding it)

Use Pillow for bounded JPEG/PNG decoding, orientation correction, resizing, and
re-encoding. A hand-written image header parser cannot establish that the full
image decodes; copying arbitrary source files also retains unnecessary metadata
and oversized images. This one image library avoids custom codecs or external
ImageMagick/Calibre processing. No WebP, GIF, SVG, AVIF, or animation conversion
is added: unsupported formats are omitted.

Pillow uses the [MIT-CMU licence](https://pillow.readthedocs.io/en/stable/about.html).
Retain its copyright/permission notices when redistributing it; binary wheels
also include codec libraries with their own notices. The review bundle contains
source and dependency metadata, not Pillow binaries. This software licence does
not establish rights to publisher images. Preserve source captions/credits and
use only sources permitted for the intended publication; redistribution still
requires the applicable publisher/asset permissions.

The [Pillow image API](https://pillow.readthedocs.io/en/stable/reference/Image.html)
supports restricted decoder formats, verification, and thumbnail sizing. The
first version will accept at most one captioned article figure, limit download
and decoded pixel counts, resize to at most 1200 pixels on the longest side,
strip ancillary metadata, and skip unsuccessful images with their captions.
JPEG/PNG are [EPUB core media types](https://www.w3.org/TR/epub-33/#sec-core-media-types).

Selection is deliberately conservative: explicit source figure/caption evidence,
publisher-host image URLs, no redirects, no decorative/control containers, and
minimum useful dimensions. It does not claim to understand an image's subject.

## What changed

The second physical Kobo proof established that semantic cleanup alone still
looked too much like a webpage: dense bold/italic prose, technically correct but
disproportionate code, and too many exits from the reading flow. This pass changes
the default morning presentation without adding edition/profile controls.

`presentation.morning_item()` works on copies of the extracted items. Extraction
and direct EPUB rendering retain full code and link semantics, so a later technical
edition does not require rebuilding the extraction path. The default pipeline
applies the morning policy after linked extraction and image preparation.

- **Emphasis:** in paragraphs/list items of at least 24 words, normalize emphasis
  when it covers more than 60% of the text; also unwrap individual body emphasis
  runs of 24 words or more. Short emphasis and heading hierarchy remain. The real
  Raspberry Pi introduction becomes ordinary prose; `config.txt` stays emphasized.
  These are conservative visual-density rules, not a classifier for author intent.
- **Code:** omit block code (`pre`) from the morning presentation, with at most one
  neutral note: “This article includes a code example in the original source.”
  Remove an unmistakable “The following code…” introduction and code-only figure
  captions when their example is omitted. Preserve surrounding explanatory prose
  in mixed figures. The three short inline commands in the real article remain.
  No code summary or interpretation is generated.
- **Links:** turn ordinary reference links and linked headings into plain text.
  Keep explicit email-address links and registration/RSVP links in relevant prose.
  Remove standalone navigation labels/permalink marks; retain words such as
  “previous” when they are part of a sentence. Replace deictic link text such as
  “here” with the neutral location “in the original source.” Remove a redundant
  trailing publisher-information invitation and bare URL while retaining any
  preceding substantive sentence. Each article ends with one discreet **Read
  original** provenance link. The sample retains two functional body links (the
  NASA RSVP form and event email), plus four provenance links.

The source markup for the ambiguous Raspberry Pi phrase is:

```html
<h2 class="wp-block-heading">The little language</h2>
```

It is a genuine **unlinked section heading**, followed by paragraphs explaining
the command language and its inspiration. It is not a navigation fragment or a
Trafilatura invention: the article came from full RSS content. It remains an
unlinked subheading, below the article title, rather than being blindly removed
or relabelled. The source/extraction evidence is the same cached feed used in
[Phase 1.5](PHASE_1_5.md).

## Image behavior and limits

The selector uses the first qualifying explicit `figure` near the article lead:
at most three preceding substantive paragraphs, exactly one image in the figure,
and at least four words of source caption or alt text. It excludes navigation,
sidebar/footer/header/control/hidden containers and recognizable decorative asset
names, including logos, avatars, icons, banners, advertisements, and trackers.
Ambiguous galleries and later figures are skipped. A sibling `figcaption` is
associated only when it immediately follows its figure, as in the NASA feeds.

Images must use HTTPS on the configured feed publisher's hostname (ignoring a
leading `www.`) or its subdomains, with no credentials or nonstandard port.
Redirects and unrelated CDN hosts are skipped. This intentionally narrow policy
does not expand retrieval to arbitrary image hosts. URLs and processed-content
hashes are deduplicated within an edition; an omitted candidate does not trigger
a search for more downloads.

| Limit | Phase 1.6 value |
|---|---|
| Candidates fetched | At most 1 per selected article |
| Accepted formats | Static JPEG and PNG; MIME and decoded format must agree |
| Download cap | 2,000,000 bytes, or the smaller configured response cap |
| Decoded pixel cap | 8,000,000 pixels, checked before full decoding |
| Minimum useful size | Both dimensions at least 240 pixels |
| Shape | Long/short dimension ratio at most 3.5 |
| Output dimensions | At most 1200 pixels on the longest side; never upscale |
| Packaged file cap | 512,000 bytes per image |
| Processing | Serial; verify and decode fully, orient, resize, re-encode |

Pillow 12.3.0 was installed for validation (the wheel download was 6.9 MB). JPEG
uses quality 80; PNG retains transparency. Ancillary metadata, including EXIF, is
removed. Decoder errors, timeouts, unsuitable dimensions, animations, mismatched
MIME types, redirects, and size-limit failures leave the article readable without
an image or caption. No new image cache/database or retry machinery is added to
the application; the validation replay used a bounded temporary cache only.

Successful images appear once below the article header, with local `images/...`
references and manifest MIME entries. Useful source alt text is retained; if it
is absent, the source caption description supplies the alt text without inventing
visual details. Separate caption/credit blocks retain a line break, and credits
are not folded into fallback alt text. Images are not wrapped in clickable links.
The EPUB needs no network to render them.

Selection by explicit figure metadata is a deliberately limited heuristic: it
cannot prove material relevance for every source. The three actual chosen photos
were visually inspected and depict the story subjects. No AI ranking, image
classifier, broad image discovery, interactive gallery, or device variant was added.

## Real sample comparison

The pipeline rebuilt the same four real articles, source grouping, original clock,
and configuration as Phase 1.5. Cached feed bytes isolate the presentation changes;
the selected publisher images were newly downloaded. The original issue and
operational database were preserved, using an isolated SQLite copy for the replay.

| Measure | Phase 1.5 | Phase 1.6 |
|---|---:|---:|
| Articles / populated source sections | 4 / 2 | 4 / 2 |
| EPUB bytes | 6,890 | 324,945 |
| Embedded images | 0 | 3 local JPEGs |
| Block code examples | 1 | 0 (one neutral note) |
| Short inline code fragments | 3 | 3 |
| Links inside article bodies | 9 | 2 functional links |
| Provenance links | 4 | 4, labelled “Read original” |
| Estimated reading minutes | 7 | 6 |

The file grew by **318,055 bytes**, from about 6.7 KiB to 317.3 KiB. The three
processed images total 319,565 bytes before ZIP compression:

| Article | Image | Dimensions | Bytes |
|---|---|---:|---:|
| Raspberry Pi splash screens | Cardputer showing its boot splash | 1024 × 768 | 81,077 |
| Accessible Artemis webinar | Technicians with an RS-25 engine | 1200 × 800 | 187,253 |
| Lunar occultation | Moon and Venus | 1200 × 800 | 51,235 |

The fire-training article has no qualifying source image and remains text-only.
The participant list, article identities/order, source section paths, author/date
metadata, and concise contents page remain intact. No date/time metadata was
added to the TOC. Its physical pagination is still reader-setting dependent.

The reading-time **algorithm is unchanged**: 220 words/minute, rounded up per
article with a one-minute minimum. This sample's Raspberry Pi estimate falls
from three to two minutes after code omission; visible image captions are counted.
Image-viewing time is not estimated. The successful seven-minute coffee result
remains useful evidence; no minimum length, padding, or budget profiles were added.

## Validation and review artifacts

- Full suite: **63 tests passed, no skips**, with EPUBCheck enabled.
- Regression coverage: long/dense emphasis, retained short emphasis/headings,
  code omission/one-note behavior and full-code extraction, mixed-figure prose,
  quiet links and useful event links, image selection/exclusions, duplicate images,
  decoder/MIME/byte/pixel/dimension limits, transparency, orientation, metadata
  removal, image failures, and deterministic local JPEG/PNG EPUB packaging.
- EPUBCheck **5.3.0**, applying EPUB 3.3 rules: **0 fatals, errors, warnings, or
  infos** for the final real sample. Rich fixtures also validate both image types.
- Inspected the archive/manifest/local image references, decoded the images, and
  visually inspected all three chosen photographs. No remote render resources.
- The new artifact has not yet been physically proofread on Kobo. Page-turn speed,
  image contrast, and actual reading duration remain device observations to make.

Artifacts (generated output and the review ZIP are not committed):

- `output/phase-1.6/drin-s-morning-paper-2026-09-05.epub`
- `output/phase-1.6/comparison.json` and `archive-inspection.json`
- `output/phase-1.6/tests.txt`, `epubcheck.txt`, and `run.log`
- `review/phase-1.6-review.zip`, with a contents/checksum manifest and dependency
  snapshot; ZIP integrity, included resources, and obvious-secret checks verified.

Re-run the checks with the installed EPUBCheck JAR:

```bash
export EPUBCHECK_JAR=/path/to/epubcheck.jar
.venv/bin/pytest
java -jar "$EPUBCHECK_JAR" output/phase-1.6/drin-s-morning-paper-2026-09-05.epub
```

**Stopped before Phase 2.** No delivery, OPDS, personalization, scheduling,
accounts, web UI, AI, configurable edition profiles, or device-specific variants.
