# Ka’agu positive reference: October 9, 2026

This is the eight-story edition the reader rated especially highly on the Kobo. Its local replay artifacts and identity lock are preserved under `output/kaagu/2026-10-09/editorial-review/`; the original snapshot, history input, image cache, and manifests remain under `output/kaagu/2026-10-09/snapshot/`.

The captured Kagi batch is `c3620dcd-7d9e-4cb1-a5ed-3f9e33978a01`, created `2026-10-08T12:00:08.961Z`. Supplemental sources were captured `2026-10-09T08:54:20.231006Z`. The issue date is October 9 based on that supplemental capture; the Kagi material itself is from the prior day's batch.

Reference checksums:

- EPUB: `9596e9eb41e12bc7aa87dc828eda69f234da440a1218cd419d7a1a01cc204651`
- presentation report: `01815e3496d4379f83240b781e408e9d3c2f8dbb950686d3dcbbf1cb86861f0e`
- diagnostics: `8c2bb47dd946d4901c845b4d3c4fc5f909170f6dcd993ccc2ec8ec40a6bbb008`
- Kagi manifest: `22794905ba6ead0a53f192aaf6a296e382ac29f744e70ac23dd545a629a4348a`
- combined manifest: `72a8a98ac52f455b2893b82c5ad2f4badde1b94e6c1cdc1d808b62864cd5f205`
- supplemental manifest: `1e740ba61ef1a5305b72e8cf10ad1f0265510f0d3d28ab2a65e74b71cda50746`
- captured continuity input: `6f2f15b845d81fb69938d51b5f7a8b4819958998b015ee2e0391ad598d9bdbd7`
- image-cache manifest: `bca97141675f4386d97bb96eb548de1dda360ba6ad51db1f840d270db12f8934`
- canonical ReaderProfile file: `0aedc044596d053ad8915ad86a258e570d8ffe47cab55b6b2f5a0848c4e6fbfd`
- supplemental query configuration: `89201f508701fcd5d119f66211d3e41598a5706176e91a1b1dec687bf3822aac`

The ignored local `reference-lock.json` records the ordered selected story IDs/headlines, provider record IDs, original destinations, representative sources, costs, continuity decisions, and embedded-image provenance/hash. It contains no article body or abstract. Full Kagi text, raw responses, and publisher image bytes are not copied into tracked tests or documentation.

The edition has eight stories and costs 667 seconds against a 660-second soft target and 720-second hard maximum. The lock and preserved reports identify the original selection/ranks, profile hash, continuity decisions, sources, and image. Recreate a presentation-only replay with:

```bash
PYTHONPATH=src .venv/bin/kaagu replay \
  --snapshot output/kaagu/2026-10-09/snapshot \
  --history-input output/kaagu/2026-10-09/snapshot/history-input.json \
  --profile config/alpha-prishtina.toml \
  --output output/kaagu/2026-10-09/replay/kaagu.epub
```

This replay reads the immutable captures and does not advance continuity history.
