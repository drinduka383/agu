# Phase 2B Step 5 development publication

Recorded 2026-09-09 from the frozen snapshot at `var/phase-2b/snapshot-2026-09-08T071500Z/`. This is a publication-preparation correction and publication-resolution pass, not an editorial calibration. Sources, snapshot window, Story mappings, annotations, profiles, judgments, and selector policy are unchanged.

## Bounded KALLXO correction

Only the confirmed trailing `The post … appeared first on Raporto Korrupsionin! KALLXO.com.` syndication paragraph was removed from these publication documents:

| Document ID | Story | Words | Cost |
|---|---|---:|---:|
| `7f64fc5ad8829303e7028e2fa1956d38c5fbf68674d21a42b127c407f0dc7666` | Gaza stabilization force | 575 → 557 | 157s → 152s |
| `402bf2d86c3fa88d769a68c6e977d3d621ecc74a865c52903301e57233166646` | Kosovo weather | 101 → 89 | 28s → 25s |
| `82ba0409d209f591a782d2e09b99ea0490cfe25261388437595ff31eb10c21c2` | Planned power outages | 1,307 → 1,284 | 357s → 351s |
| `56377f8cc31dbcfa61024ef5adcf4a9534a08d3e191cc84bcfc9c330650ecde2` | AAK assembly session | 249 → 224 | 68s → 62s |
| `9d1d4b1c33c808145ed518941b31e6e91c1be187ee52ab9f4dfec6b1e9a976cb` | Istog social housing | 359 → 331 | 98s → 91s |
| `a0238c73680558e5d33a5590f821a74132e9c977abb89ef31d8ffea30d864117` | Prishtina Mall incident | 924 → 897 | 252s → 245s |

The weather representative now receives the existing `under_100_words` block. Selector-ready Stories therefore change from 18 to 17. Prepared-set SHA-256 is `97f5c2e6d4efe4e024affc6c2b6da13e6b2c1c4f450797ef40650d42654cbd2f`.

## Canonical primary 12-minute selection

The unchanged calibrated selector now chooses, in editorial order:

1. `kosovo-joins-international-stabilization-force-gaza` — 152s
2. `kosovo-planned-power-outages-september-8` — 351s
3. `prishtina-mall-besart-ahmeti-aliu-family-incident` — 245s

Total published reading time is **748 seconds (12:28)**, within the existing 12:36 bounded ceiling. The previous selection contained Gaza, weather, outages, AAK, and Istog at 11:48, so both the Story set and order after the first item differ.

## Publication resolution

Each selected `Story` is resolved through its explicit `representative_document_id`; `source_items[0]` is not assumed. The EPUB contains the exact costed representative text after bounded footer removal, XHTML normalization with unchanged words, one renderer-provided `Read original` link per story, and no internal editorial scores. All three representatives are KALLXO documents, so the single source section preserves selector order.

Development EPUB: `output/agu-phase-2b-development-edition-2026-09-08.epub`

Build command:

```bash
.venv/bin/python -m ereader_digest.phase2b_publish \
  var/phase-2b/snapshot-2026-09-08T071500Z
```

## Validation and stop

Validation completed cleanly: 171 tests passed; EPUBCheck 5.3.0 reported 0 fatals, 0 errors, 0 warnings, and 0 infos; wheel and installed CLI smoke tests passed. A second build was byte-identical. Archive inspection confirmed one KALLXO section, the three selected titles in selector order, exactly three renderer-provided `Read original` links, no syndication footer, and no editorial debug text. EPUB SHA-256 is `35e5543f56f59f103d66e46a763dfaf2480dc76c4cd8c6a2419ffc51c7b31429`. The next action is physical Kobo review.

**Stop:** Do not begin automation, deployment, delivery, scheduling, UI, accounts, or further policy calibration.
