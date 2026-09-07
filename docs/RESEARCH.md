# Feasibility research

Research snapshot: 2026-09-04. Limits and device support can change; re-check linked primary sources before implementing a delivery adapter.

Phase 2A (2026-09-06) is a controlled editorial-selection experiment; see
[its findings](PHASE_2A.md). Candidate events and labels are explicitly fictional.
No new device research or compatibility claim is made in that phase, and delivery
is not part of its scope.

## Kindle

Amazon's official **Send to Kindle** service accepts EPUB and converts it to Kindle's internal format; Kindle does not natively consume the uploaded EPUB as-is. The web/app route accepts files up to 200 MB and supports EPUB, PDF, DOC/DOCX, TXT, RTF, HTML and common images ([Amazon device help](https://digprjsurvey.amazon.com/csad/help/node/TCUBEdEkbIhK07ysFu)). Kindle Previewer is the official way to inspect conversion behavior ([Amazon publishing guidance](https://kdp.amazon.com/en_US/help/topic/G79CTKR8BX79E96L)). MOBI is obsolete for this project.

Email-to-Kindle is also official and is the practical unattended route. Amazon documents these constraints: sender must be on the Approved Personal Document Email List; at most 25 attachments, 15 recipients, and 50 MB total per message; each attachment must not exceed 50 MB before compression ([Amazon email help](https://digprjsurvey.amazon.co.uk/csad/help/node/G7NECT4B4ZWHQ8WV), [error reference](https://digprjsurvey.amazon.co.uk/csad/help/node/T48rsVm3gY7KeGkKUk)). A daily text digest should remain far below these limits.

No public, supported Send-to-Kindle upload API was found. Browser automation, reverse-engineered endpoints, and device jailbreaks are therefore unofficial and unsuitable for the normal-user path. KDP APIs are publishing APIs, not personal-document delivery.

**Recommendation:** first save EPUB locally. Post-MVP, add SMTP email as an opt-in, best-effort adapter with one message per issue, an approved fixed From address, delivery logs, and no promise of immediate arrival. Validate representative issues with EPUBCheck and Kindle Previewer before enabling it. Do not automate the Send-to-Kindle website.

## Kobo

All Kobo e-readers can receive non-DRM EPUB/PDF by USB. Kobo states that sideloaded content remains on that device and does not sync to other Kobo apps/devices ([Kobo USB instructions](https://help.kobo.com/hc/en-us/articles/360024775093-Add-non-protected-PDF-and-ePub-files-to-your-Kobo-eReader-using-your-computer)). This is the universal official fallback.

Official cloud import works without modifying the device, but only on **Kobo Forma, Sage, Elipsa, Elipsa 2E, and Libra Colour**. Dropbox requires firmware 4.18+, while Google Drive requires 4.37+; the user links an account, places a non-DRM EPUB/PDF in the designated cloud folder, then syncs the e-reader ([Kobo Dropbox help](https://help.kobo.com/hc/en-us/articles/360033830114), [Kobo Google Drive help](https://help.kobo.com/hc/en-us/articles/15335985512983-Add-books-to-your-eReader-using-Google-Drive)). Upload can be automated through the cloud provider, but download is tied to Kobo sync and is not a guaranteed push.

Pocket is no longer an option: it shut down on 2025-07-08. Kobo replaced it with Instapaper for saved web articles ([Kobo notice](https://help.kobo.com/hc/en-us/articles/360017763753-Use-the-Pocket-App-with-your-Kobo-eReader)). Instapaper syncs articles, not generated newspaper EPUBs, so it is a separate future integration rather than the primary delivery path. Kobo's browser can download a hosted EPUB manually, but this is not automatic.

Enthusiast options include KOReader (AGPL-3.0), which supports EPUB, OPDS, Calibre, Wallabag, FTP and other network integrations ([KOReader repository](https://github.com/koreader/koreader)); NickelMenu (MIT) to launch device-side actions; and KoboCloud, which installs device scripts for Dropbox/Drive/Nextcloud and other providers ([KoboCloud](https://github.com/fsantini/KoboCloud)). These modify the device, may break across firmware, and are not the default product path. Native Nickel has no general WebDAV client.

**Recommendation:** local EPUB plus USB for every Kobo; optional Dropbox/Google Drive adapter only after the user supplies a supported model. Treat KOReader/OPDS as an enthusiast integration, not a requirement.

## Generic EPUB

Target **reflowable EPUB 3.3**, the current W3C Recommendation dated 2026-01-13 ([EPUB 3.3](https://www.w3.org/TR/epub-33/)). For conservative reader compatibility, use its simple EPUB 3 subset: XHTML chapters, one basic CSS file, JPEG/PNG images, no script, no remote resources, no embedded fonts, and an optional EPUB 2-compatible NCX only if device testing proves it useful.

Required/important structure:

- uncompressed `mimetype` first in the ZIP; `META-INF/container.xml` points to the package document;
- package metadata including stable unique identifier, title, language, and `dcterms:modified`; optional creator and date;
- manifest, ordered spine, and EPUB navigation document with a `toc` nav;
- semantic headings, meaningful link text, image alt text, and valid UTF-8 XHTML;
- a raster cover declared with the `cover-image` property, plus a title page in the spine;
- relative internal links and restrained CSS that permits reader font, color, margin, and line-height overrides.

Validate every generated issue with EPUBCheck during development/CI. EPUBCheck 5.3.0 is the current production release, validates EPUB 3.3, and is BSD-3-Clause ([W3C EPUBCheck](https://github.com/w3c/epubcheck)). Also smoke-test in Calibre, one stock Kobo, KOReader, and Amazon conversion; conformance does not guarantee identical rendering.

## Enhanced device integration

“Enhanced” means a user knowingly installs community software. It is an optional compatibility tier, not a dependency of the core or a promise that every device can be modified.

### Kobo homebrew

Kobo's Linux firmware has a conventional community homebrew path: copy a `KoboRoot.tgz` package into the visible `.kobo` directory and reboot/eject; the boot process installs it. Kobo itself uses a closely related archive during manual firmware updates ([Kobo firmware instructions](https://help.kobo.com/hc/en-us/articles/35059171032727-Manually-Updating-your-Kobo-eReader-device-Firmware)). Community software may run with system privileges, so packages must be trusted even though installation is easy.

**NickelMenu** adds entries to Kobo's stock “Nickel” UI and can launch commands or external applications. Version 0.6.0 (2025-12-06) is MIT-licensed, requires firmware 4.6+, persists across ordinary 4.x upgrades, and has failsafe handling; its maintainer explicitly says it is **not compatible with firmware 5.x** ([NickelMenu](https://pgaskin.net/NickelMenu/)). It is a launcher, not a downloader.

**KOReader** is an AGPL-3.0 alternative reader with active 2026 releases. On Kobo, the standard manual path is NickelMenu plus KOReader files under `.adds`; the documented path requires firmware 4.6+ ([KOReader Kobo installation](https://github-wiki-see.page/m/koreader/koreader/wiki/Installation-on-Kobo-devices)). Other launchers/install bundles exist, but they add another firmware-sensitive component. Firmware 5.x is presently a meaningful compatibility boundary, especially on newer colour devices; support claims must name exact model, firmware, KOReader release, and launcher.

Calling Kobo modification a “jailbreak” is imprecise. It is better described as **homebrew/device modification**: the user uses Kobo's update/package mechanism to install code and may gain root-level execution, but normally does not first exploit a locked application sandbox in the Kindle/iOS sense. It is still unofficial, potentially warranty-affecting, and capable of damaging the device.

KOReader already provides nearly all useful interactive networking:

- OPDS catalogs can be browsed and publications downloaded. Current documentation also exposes catalog sync, newest-first selection, file-type filters, a destination folder, and “Sync all” ([KOReader OPDS support](https://github-wiki-see.page/m/koreader/koreader/wiki/OPDS-support)).
- Built-in cloud storage supports Dropbox, FTP, and WebDAV; it can also expose SSH/SFTP on supported devices ([KOReader guide](https://koreader.rocks/user_guide/)).
- Its News Downloader can fetch RSS/Atom to HTML, but this bypasses this project's curated EPUB and is not a replacement for the publication engine.

Therefore a custom Kobo application is unnecessary for browse/pull/sync. A tiny shell/Lua downloader could run on Kobo and compare a manifest ID/hash before placing an EPUB under `/mnt/onboard`, but it would only add value for unattended sync-on-wake. That feature must manage Wi-Fi wake/sleep, atomic downloads, TLS certificates, credentials, battery use, Nickel library rescans, and firmware changes. Defer it. An emerging community WebDAV-inbox plugin demonstrates unattended downloads but is not a stable platform contract ([plugin](https://github.com/rubyxs/koreader-webdav-inbox)).

### Kindle jailbreak/homebrew

Unlike Kobo homebrew, **jailbreak** is the correct term for Kindle: it enables external code that Amazon firmware otherwise rejects. Current community guidance routes users through a serial/model/firmware wizard because support is a moving target ([KindleModding wizard](https://kindlemodding.org/kindle-models)).

As of this research snapshot:

- WinterBreak/WinterBreak2 remain relevant for many older firmware/model combinations. WinterBreak2 is browser-based; its guide sends devices below 5.16.4 that fail back to original WinterBreak ([WinterBreak2](https://kindlemodding.org/jailbreaking/WinterBreak2/)). Firmware 5.16.2.1.1 is an important legacy ceiling, not a universal rule.
- Sanctuary, released 2026-06-30, covers additional later supported model/firmware combinations through a browser-based route ([Sanctuary](https://kindlemodding.org/jailbreaking/Sanctuary/)). AdBreak and legacy methods cover narrower cases. Their existence must not be generalized to all devices or current firmware.
- Already-jailbroken devices intentionally held on a known-good firmware are a legitimate supported enthusiast configuration. Automatic updates are normally blocked and a hotfix/persistence layer is installed. An OTA update can patch the entry point, remove/break the jailbreak environment, or cross the soft-float/hard-float boundary introduced at firmware 5.16.3; extensions must explicitly support the chosen runtime ([Kindle jailbreak FAQ](https://kindlemodding.org/jailbreaking/jailbreak-faq.html)).
- A stock Kindle on unsupported/newer firmware is **unsupported**, not a downgrade candidate. Community guidance says stock firmware cannot downgrade; some jailbroken devices can, with model/bootloader restrictions and real recovery risk ([downgrade guidance](https://kindlemodding.org/firmware-and-flashing/downgrading/)). This project will not recommend downgrading.

Post-jailbreak launch/distribution is also evolving. KUAL plus MRPI remains common on older/soft-float configurations; KPM is the recommended newer homebrew package distribution mechanism and can install KOReader from a static repository ([KPM documentation](https://kindlemodding.org/kindle-dev/kpm/), [KPM repository](https://repo.kindlemodding.org/)). KOReader installation now varies among KPM, scriptlets/booklet launchers, and older KUAL/MRPI. A compatibility entry must record the exact path rather than saying merely “jailbroken Kindle.”

KOReader gives Kindle essentially the same OPDS/cloud capabilities as Kobo and reads this project's DRM-free EPUB directly. It does not read Amazon KFX and has platform details such as exiting KOReader for USB mass-storage mode. A lightweight downloader is technically reasonable: these devices run Linux, and Kindle homebrew supports shell/scriptlet/native applications. But a custom client duplicates KOReader for interactive/synchronized OPDS use and multiplies packaging across generations and soft-/hard-float runtimes. Only unattended stock-library placement would justify it; even that has indexing/rescan and OTA-maintenance costs.

### Compatibility policy

Enhanced Kindle support should use a versioned, tested matrix with these fields:

| State | Project treatment |
|---|---|
| Currently jailbreakable | Link to the current community wizard; claim support only after exact model + serial variant + firmware + method is tested |
| Already jailbroken, held on known-good firmware | Preferred stable enthusiast target; document hotfix, OTA-block status, runtime ABI, launcher/package manager, KOReader/client version, and recovery notes |
| Unsupported/newer firmware | Stock delivery only; do not suggest a downgrade or promise future support |

Each known-good row must include device marketing name/generation and nickname, serial variant where relevant, exact firmware/range, jailbreak used, hotfix/persistence version, soft- or hard-float runtime, KPM/KUAL/MRPI/scriptlet requirement, KOReader version, OTA policy, test date, and migration result. The matrix belongs in release documentation and must be revalidated, not inferred from a broad jailbreak claim.

### OPDS versus a new sync protocol

[OPDS](https://specs.opds.io/) already standardizes discovery and acquisition of publications. KOReader's deployed client support makes an **OPDS 1.2 acquisition feed sorted newest-first** the best vendor-neutral enhanced interface. It covers issue metadata, stable IDs, update timestamps, covers, and EPUB download links. Start with a static feed plus immutable EPUB files; a Pi can serve both with any ordinary HTTP server on the LAN. Use HTTPS and supported authentication before Internet exposure—KOReader warns that basic authentication without TLS exposes credentials.

Do not invent a separate sync protocol now. If a future minimal client cannot parse OPDS, it may consume one tiny read-only JSON manifest containing schema version, issue ID, publication timestamp, SHA-256, byte length, and EPUB URL. That manifest is a derived convenience view of the same publication record, not a second source of truth. Custom code is justified only for automatic polling/on-wake download, atomic replacement, verification, retention, and triggering the native library rescan.

### Enhanced-delivery decision

Support enhanced delivery at the **server/output boundary**, because static OPDS costs little and benefits Kobo, Kindle, PocketBook, Android, and desktop KOReader. Do not own device clients during the MVP. After local use is proven, test KOReader's built-in OPDS sync on one Kobo 4.x configuration and one known-good jailbroken Kindle. Build a device plugin only if that test shows manual “Sync all” is insufficient often enough to justify permanent device/firmware support.

## Key feasibility conclusion

Generation is straightforward and portable. Delivery is not universal: Kindle is an email gateway with no public upload API, while stock Kobo automation is model-specific cloud import. This supports an architecture centered on a standards-compliant artifact and intentionally thin, fallible delivery adapters.
