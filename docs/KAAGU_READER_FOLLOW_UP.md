# Ka’agu reader follow-up

## Research links

- **Read original** should open the source record: PubMed’s citation/abstract page or an arXiv abstract page.
- **Read full paper** should appear only when a legitimate full-text destination is known: the arXiv PDF, or a PMC article whose access terms allow the intended use. A DOI may link to a publisher page, but does not imply free access. Do not package publisher PDFs or restricted full text.
- The Sept. 26 snapshot has PubMed records **42795962** (DOI `10.3390/jcm15187190`) and **42796132** (DOI `10.3390/mi17091013`). Their captured EFetch records expose PMID, DOI, and PubMed URLs, but no PMCID or PMC full-text link. A PMC association is therefore unconfirmed from this snapshot. PubMed indexing alone is not full-text access.
- Selected arXiv records **2609.28427**, **2609.28027**, and **2609.26872** have canonical abstract pages at `https://arxiv.org/abs/<id>` and PDF destinations at `https://arxiv.org/pdf/<id>`. Keep the PDF authoritative; do not use experimental HTML or convert papers to EPUB without a separate decision.
- PMC’s official OAI-PMH service provides metadata for PMC records and full-text XML only when the article’s license or usage rights permit reuse. The article’s own terms govern. See [PMC OAI-PMH](https://pmc.ncbi.nlm.nih.gov/tools/oai/).

## Kobo read-later path

Kobo’s current Instapaper integration syncs articles saved to the Instapaper main list; after Wi-Fi sync they are available to read offline. Folders and PDFs do not sync through My Articles. Instapaper Premium’s separate PDF reader does not change that Kobo limitation. See [Kobo’s Instapaper instructions](https://help.kobo.com/hc/en-us/articles/33359968957463-Use-Instapaper-with-your-Kobo-eReader) and [Instapaper Premium](https://www.instapaper.com/docs/premium/overview).

An accessible PMC HTML page may work as an ordinary saved web article, but extraction quality is not guaranteed. Tables, figures, and equations need a representative-device check before relying on this path.

Future affordances: **Read original** opens the source record; **Read full paper** opens a verified legal full-text destination; **Save for later** hands an ordinary article link to Instapaper when supported. No account integration is implemented.

## Backlog

- Add a story share/handoff path. Sept. 26 Kobo feedback noted the reader wanted to share the orbital AI-infrastructure story. Consider a QR code, short link, or phone handoff/companion page; do not add sharing chrome to the current EPUB until designed.
