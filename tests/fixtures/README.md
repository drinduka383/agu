# Publication quality fixtures

`editorial-candidates.toml` is the separate Phase 2A experiment: 20 entirely
fictional events represented by 22 source reports at a fixed UTC clock. It is
authored test material, not a reproduction of publisher prose. All `.example`
URLs and publisher IDs are synthetic. Importance, confidence, topics, geography,
and brief/standard/deep durations are annotations supplied by the fixture author;
the short synopses are not the texts used to estimate those illustrative costs.
Phase 2A.1 keeps the same events, prose, clock, reports, and treatment costs. It
adds explicit utility/consequence annotations and refines two topic labels
(`software_security` and `transportation`). These are reviewed test assumptions,
not automatically verified consequences. Two synthetic profiles reuse this pool.
See [the policy report](../../docs/PHASE_2A_1.md) for label definitions and limits.

The remaining fixtures below predate Phase 2A:

Reduced reproductions of the real feed markup cached for the 2026-09-05 Kobo
issue. Surrounding prose is abbreviated; public contact details and image URLs
are replaced with examples. These fixtures require no network or image downloads.

- `raspberry-pi.html`: actual figure captions and complete code sample from
  [the boot splash article](https://www.raspberrypi.com/news/configure-early-boot-splash-screens-for-spi-and-i2c-based-displays/).
  Includes its empty video embed/caption, inline code, headings, and feed attribution suffix.
- `nasa-details.html`: nested share/details/taxonomy widgets, sibling figure and
  caption, and participant list from
  [the accessible webinar article](https://www.nasa.gov/general/nasa-hosts-virtual-artemis-webinar-for-blind-low-vision-community/).
  The sibling caption/credit pattern also occurs in
  [Lunar Occultation of Venus](https://www.nasa.gov/image-article/lunar-occultation-of-venus/).
- `nasa-press-footer.html`: explicit end marker, one contact paragraph containing
  line breaks, and subscription instructions from
  [the aircraft firefighting release](https://www.nasa.gov/news-release/nasa-ames-fire-department-aircraft-firefighting-training/).
- `structured-article.html`: synthetic linked page exercising the same semantic
  preservation requirements through real Trafilatura extraction.
