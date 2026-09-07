# Delivery matrix

Research snapshot: 2026-09-04. The core contract is “publish an `Edition` as a valid local EPUB”; all transport/delivery is optional and post-MVP.

Scope clarification, 2026-09-06: Phase 2A is editorial personalization only.
This delivery research remains a later reference; no transport or device work
is part of Phase 2A or implicitly authorized for Phase 2B.

| Target | Method | Official | Unattended upload | Device action | Coverage | Recommendation |
|---|---|---:|---:|---:|---|---|
| Kindle | Send-to-Kindle email | Yes | Yes, best-effort SMTP | Usually sync/download | Supported Kindle library devices/apps | First automatic adapter |
| Kindle | Send-to-Kindle web/app | Yes | No supported API | None after upload | Broad | Manual fallback, up to 200 MB |
| Kindle | USB | Yes | Only while attached | Cable/import | Model/OS details vary | Offline fallback |
| Kobo | USB sideload | Yes | Only while attached | Cable/import | All models, non-DRM EPUB/PDF | Universal stock fallback |
| Kobo | Dropbox | Yes | Cloud upload yes | Kobo Wi-Fi sync | Forma, Sage, Elipsa, Elipsa 2E, Libra Colour; firmware 4.18+ | Best supported-model route |
| Kobo | Google Drive | Yes | Cloud upload yes | Kobo Wi-Fi sync | Same five models; firmware 4.37+ | Equivalent alternative |
| Kobo | Browser download | Normal feature | No | User opens URL/downloads | Model/browser dependent | Manual LAN fallback |
| Kobo | Instapaper | Yes | Article sync, not EPUB delivery | Sync | Current supported firmware/models vary | Future saved-article source/target |
| Kobo/others | KOReader + OPDS/Calibre/Wallabag | Community | Pull-based | Install modification, then download/sync | KOReader-supported devices | Enthusiast option |
| Kobo | NickelMenu/KoboCloud/WebDAV scripts | Community | Possible | Device modification | Firmware/tool dependent | Never default |

## Delivery classes

**Stock delivery** consists only of vendor-supported or normal-user paths: local/USB EPUB, Send-to-Kindle, supported-model Kobo Dropbox/Google Drive, and manual browser download. These remain the default and require no modified device.

**Enhanced delivery** targets an explicitly documented homebrew configuration: KOReader over OPDS on Kobo; KOReader over OPDS on an already-jailbroken Kindle; and, later, another client that can acquire the same publication. Enhanced support never changes the EPUB and never grants an automatic claim that a device can currently be modified.

## Kindle adapter contract

Input: final validated EPUB and destination settings. Send exactly one attachment from a configured, Amazon-approved sender to the user's Send-to-Kindle address. Enforce a conservative local maximum below both Amazon's 50 MB email limit and the mail provider's limit. Generate a stable Message-ID/run ID, record SMTP acceptance separately from Kindle delivery, and surface Amazon rejection mail when available.

Amazon documents no public Send-to-Kindle API or rate limit. Therefore do not market guaranteed delivery, do not retry rapidly, and do not automate private web endpoints. A reasonable personal policy is one issue per destination per schedule, bounded retry on SMTP transport failures only. Review [Amazon Send-to-Kindle help](https://digprjsurvey.amazon.com/csad/help/node/TCUBEdEkbIhK07ysFu) and [email limits](https://digprjsurvey.amazon.co.uk/csad/help/node/G7NECT4B4ZWHQ8WV) again at implementation time.

## Kobo adapter contract

Ask for model and firmware before exposing a cloud option. Upload the EPUB to the provider-authorized Kobo application folder, record the resulting provider object/revision, and tell the user that the e-reader still obtains it on sync. Never request a user's general cloud password; use the provider's supported OAuth flow/token storage if an adapter is built.

For unsupported stock models, save locally for USB or expose a simple authenticated download only if LAN access becomes a demonstrated need. A public server is not justified merely to avoid a cable.

## Generic fallback

Always retain the device-neutral `.epub`. This is the recovery path when email, cloud, firmware, account policy, or a provider changes. Keep delivery errors separate from successful generation so an issue is never lost because a gateway failed.

## Enhanced delivery contract

Publish an immutable EPUB and a newest-first **OPDS 1.2 acquisition feed** from the same issue metadata. KOReader can browse, download, and synchronize selected OPDS catalogs, so this is enough for the first enhanced path on both Kobo and jailbroken Kindle. OPDS 2.0 is the current living standard, but KOReader interoperability—not novelty—sets the initial format; add 2.0 only when tested clients need it.

Serving on a trusted LAN can be a static directory behind an ordinary HTTP server. Internet exposure requires HTTPS, authentication tested against KOReader, request limits, and timely security updates. Do not put reusable passwords in feed URLs. The Pi may host this later, but it is not required for generation.

The client owns `last_seen_issue_id`, downloads to a temporary file, verifies declared byte length and SHA-256 when it supports the optional manifest, atomically renames, and then asks its reader/library to rescan. OPDS itself handles acquisition but not portable automatic polling, hashing, local retention, or native-library refresh. Those are the only plausible reasons for a custom client.

### Supported-configuration policy

- Kobo: record model, firmware, NickelMenu/launcher version, KOReader version, installation method, and test date. Firmware 4.6+ is the established path; NickelMenu currently excludes 5.x.
- Kindle: record exact model/serial variant, firmware, jailbreak method, hotfix, runtime ABI, KPM/KUAL/MRPI/scriptlet components, KOReader/client version, OTA-block status, and test date.
- A currently jailbreakable Kindle, a previously jailbroken device held on supported firmware, and a stock device on unsupported firmware are distinct states. Only tested first/second-state rows receive enhanced support; the third uses stock delivery.
- Never advise a stock-device downgrade. Upgrade guidance must name an exact tested migration and warn that OTA can remove compatibility.

### Distribution and licensing

The OPDS feed and server-side publisher are independent of KOReader and can use the project's own licence. KOReader is AGPL-3.0; distributing a derivative/in-process KOReader plugin should be treated as AGPL-compatible with source, copyright, licence, modification, and installation notices. NickelMenu is MIT. Kindle KPM and hotfix components are GPL-3.0; package metadata may point to them, but this project should not bundle or relabel community jailbreak artifacts. A standalone client can remain separately licensed only after legal review confirms it is not a KOReader derivative and all linked/runtime components permit that choice.
