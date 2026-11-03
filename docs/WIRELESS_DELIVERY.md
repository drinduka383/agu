# Wireless delivery foundation

This assignment supersedes the earlier delivery deferral, only on the delivery branch. Editorial code, profiles and canonical publication history are unchanged. Daily zero-touch delivery after simple setup is the product requirement. The HTTP/browser route below is recovery and transport groundwork, not completion of that requirement.

## Evidence and recommendation

Checked 2026-11-03. A = tested here; B = upstream technical/official documentation, no physical test; C = community claim, no physical test; D = proposed integration. No e-reader was physically available. Never infer firmware compatibility from this matrix.

| Ecosystem / method | Daily action / stock library | Setup / modification / cloud | Risk, security, maintenance | Evidence |
|---|---|---|---|---|
| Kobo official Drive | Ordinary Sync downloads new books into My Books; automatic scheduled retrieval not verified | Moderate; link accounts; no modification; Google/Kobo accounts | Low protocol burden; provider sees files; only listed models, firmware 4.37+ | B |
| Kobo official Dropbox | Ordinary Sync downloads new books into My Books; automatic scheduled retrieval not verified | Moderate; link accounts; no modification; Dropbox/Kobo accounts | Low protocol burden; provider sees files; listed models, firmware 4.18+ | B |
| Kobo Calibre-Web native sync | Stock Sync into stock library; unattended sync conditional on device wake/network behavior | Higher; Calibre library database/server; change api_endpoint; local-only possible | Unofficial API can break; per-user sync URL is a credential; protect TLS and backups; server must remain reachable | B/C |
| KoboCloud | Downloads on Internet connection for sync, then library import; no guaranteed wake schedule | Higher; installs privileged scripts; cloud/shared-folder URL | Firmware drift, URL disclosure, import delay and duplicate-library issues; do not enable REMOVE_DELETED | C |
| Kobo browser + agu | Bookmark, Download, import into stock library must be hardware-tested | Low; no installed device software/cloud | Basic-auth dialog support unverified; LAN HTTP exposes content/credentials to network observers | A server, C device |
| KOReader OPDS | Browse/download or Sync all configured catalogs; not stock Sync | Moderate; KOReader installation; local server sufficient | Catalog credentials stored locally; built-in username/password and download directory; no demonstrated background operation while Nickel runs | B |
| Kindle email | Amazon conversion/library delivery; device must connect; arrival timing not guaranteed | Low/moderate; Amazon and mail accounts, approved sender; stock software | SMTP acceptance is not device receipt; provider rejection/conversion; cloud sees text | B |
| PocketBook email | Vendor documents automatic download; model settings/network dependent | Low/moderate; register Send-to-PocketBook and whitelist sender | Cloud sees files; test automatic download on exact firmware | B |
| PocketBook Cloud/Dropbox | Supported models synchronize; timing/settings require model test | Moderate; external accounts | Provider dependencies; not implemented | B |
| Android folder sync | Automatic folder arrival when app can run; reader scan must be tested | Moderate; installed sync client; local-only possible | Battery optimization/Doze may suspend sync; select maintained client, scoped folder permissions | B/D |
| General WebDAV | Client-dependent download/folder sync, no stock Kobo receiver | Moderate; existing WebDAV client/server | TLS and credentials; no reason to add server protocol now | D |
| Calibre content server / CLI | OPDS/browser or optional library import, no universal push | Moderate; optional Calibre | Additional service/dependency; reuse rather than reproduce | B/D |
| USB | Manual stock import | Low, cable | Reliable recovery, fails daily product requirement | B |

Rank for this user's stock Kobo: (1) official cloud if exact model supports it, then validate scheduled zero-touch; (2) Calibre-Web native sync proof on exact model if official cloud unavailable; (3) browser recovery. KoboCloud is a possible connection-triggered alternative, but higher device-script risk. None establishes zero-touch on an unknown monochrome Kobo. Clara/Libra names alone are insufficient. Do not buy hardware or modify settings based on this table.

Sources:
- [Kobo Drive](https://help.kobo.com/hc/en-us/articles/15335985512983-Add-books-to-your-eReader-using-Google-Drive): Forma, Sage, Elipsa, Elipsa 2E, Libra Colour. Sync now downloads new books into My Books; manual folder download also documented.
- [Kobo Dropbox](https://help.kobo.com/hc/en-us/articles/360033830114-Add-books-to-your-eReader-using-Dropbox): model gate and Sync behavior. Recheck exact firmware before setup.
- [Calibre-Web integration](https://github.com/janeczku/calibre-web/wiki/Kobo-Integration), [releases](https://github.com/janeczku/calibre-web/releases), [issues](https://github.com/janeczku/calibre-web/issues): maintained upstream, compatibility failures still occur. Automated/NextGen forks add ingestion convenience but add components; no fork was installed or tested.
- [KoboCloud installation, usage and uninstall](https://github.com/fsantini/KoboCloud): connection-triggered sync, delayed import, duplicate-library caveat. A README is not a tested device matrix.
- [KOReader OPDS implementation](https://github.com/koreader/koreader/tree/master/plugins/opds.koplugin): catalog sync flag, download directory, username/password, Sync all action. Document progress synchronization is not book acquisition. No always-running background receiver is established.
- [Amazon transfer formats](https://digprjsurvey.amazon.com/csad/help/node/TCUBEdEkbIhK07ysFu), [approved senders](https://digprjsurvey.amazon.com/csad/help/node/GX9XLEVV8G4DB28H): EPUB accepted for conversion; web route 200 MB, do not apply that limit to email. Before SMTP implementation recheck current email/provider limits, include MIME overhead and use a conservative bound; no private upload API.
- [PocketBook FAQ](https://pocketbook.ch/en-ch/faq), [vendor cloud/email overview](https://pocketbook.ch/en-ch/news/unlock-the-full-potential-of-your-pocketbook-ch): whitelist and automatic email download; cloud and Dropbox are alternatives.
- [Syncthing Android discontinuation](https://github.com/syncthing/syncthing-android), [current alternative](https://github.com/Martchus/syncthingtray/blob/master/docs/android.md): original Android wrapper discontinued; do not prescribe its obsolete build. Android background limits and BOOX freeze settings require exact-device testing.
- [Calibre server](https://manual.calibre-ebook.com/server.html), [calibredb](https://manual.calibre-ebook.com/generated/en/calibredb.html): optional downstream consumers.

## Run and publish

Python 3.11+, standard library only for delivery. From repository root (or installed package), create a permission-restricted password file once; minimum 16 characters, no colon. Never put it into Git or a URL. Username is `agu`. Each process serves ONE profile; use distinct stores/credentials/ports for different readers. Do not expose the store through another unrestricted file server.

```
PYTHONPATH=src python3 -m ereader_digest.delivery publish --store "$HOME/.local/share/agu/delivery" --profile reader --date 2026-10-12 --epub output/kaagu/2026-10-12/kaagu.epub
PYTHONPATH=src python3 -m ereader_digest.delivery serve --store "$HOME/.local/share/agu/delivery" --profile reader --password-file "$HOME/.config/agu/delivery-password"
```

Default: http://127.0.0.1:8787/ . For a trusted private LAN explicitly add `--host 0.0.0.0 --allow-lan-http`. This permits unencrypted HTTP: passwords and personalized articles can be observed on that network. Do not forward router ports. For remote use keep loopback binding behind an authenticated HTTPS reverse proxy/VPN; configure/test TLS on the actual reader. This server is a small private-home service, not an Internet edge server.

Routes: `/` plain HTML; `/latest.epub` latest successful copy; `/opds.xml` OPDS 1.2 acquisition feed; `/books/YYYY-MM-DD-SHA256.epub` immutable acquisition. All routes require Basic authentication; no credential logging, directory listing or source path exposure. Browser auth support must be tested on this Kobo; KOReader has documented credential fields. No insecure credential-in-URL fallback is supplied.

Publication validates ZIP CRC, EPUB mimetype and container presence (not full EPUB conformance), bounds file/uncompressed bytes and entry count, copies to a temporary file, fsyncs, then atomically links into place without replacement. Duplicate date+bytes is idempotent. Same date with changed bytes produces a distinct revision; same-day order is hash order, so publish one approved artifact per date. Newest date sorts first. At most 100 editions are exposed; more than 1000 store entries returns 503 for operator maintenance. Older files are never automatically removed. Store must be on a filesystem supporting hard links; FAT/network shares without them fail safely. A store is trusted operator-owned state, not a shared writable upload directory.

Call `publish` only after successful generation; retries use the existing artifact. This command does not rerun generation, append publication history, or send anything to a device. Hook it as a post-success step in the existing scheduler after the physical acceptance gate. No scheduler changes were made here.

## Operation and physical acceptance

The host must be awake and on the same reachable network. Prefer a DHCP reservation and bookmark `http://HOST-LAN-IP:8787/`; no automatic discovery is implemented. Guest Wi-Fi isolation may block access. Stop with Ctrl-C. Persistent store survives process restart/reboot. Configure an ordinary user service with absolute interpreter/store/password paths, WorkingDirectory and Restart=on-failure; enable via systemctl --user enable --now, disable via systemctl --user disable --now. Boot without login may require administrator-enabled user lingering. Windows Task Scheduler and macOS LaunchAgent can run the same command. No privileged ports/root needed. Pi/NAS suitability requires OS/Python/filesystem and memory check on actual hardware; no Pi model was inspected. Scheduling generation stays separate. Missed generation leaves the previous dated issue available; offline readers retain already-downloaded editions and retry after connectivity returns.

First Kobo test, no settings modification beyond normal browser use:
1. Record exact model and firmware in Settings / Device information. Confirm trusted home Wi-Fi.
2. Start the LAN command above on an awake host. From a phone on the same Wi-Fi open `http://HOST-LAN-IP:8787/`, authenticate and download. Record host address privately.
3. On stock Kobo open its web browser (typically More / Beta Features / Web Browser), enter the same URL, authenticate as agu and bookmark once. If browser/auth unavailable, record failure; do not weaken authentication or install modifications automatically.
4. Tap Download latest, accept download, inspect My Books, open and turn pages. Confirm title/date, compare known source content. Reopen offline. Repeat download and record duplicate behavior (device import may duplicate; server identity alone cannot prevent it).
5. This proves wireless manual recovery only. Zero-touch gate: with chosen sync route configured once, publish a fresh approved edition before sleep; leave stock Kobo normally asleep with Wi-Fi configured; inspect My Books next morning WITHOUT opening browser or tapping Sync. Repeat three mornings and one missed/offline morning. Record arrival times, battery impact, duplicates and firmware. Failure means zero-touch remains unresolved.

Calibre-Web route, only after explicit approval for real device settings: back up `.kobo/Kobo/Kobo eReader.conf`; prepare a private Calibre-Web library/user and generated per-user sync URL; enable Kobo sync in server; change only `[OneStoreServices] api_endpoint` to that URL following upstream guide; restart and test stock Sync with one copied EPUB. Local-only server is enough when reachable on home Wi-Fi. Roll back by restoring the saved endpoint/config and restart; keep library backups and downloaded files. Store/account passthrough behavior and reading metadata must be tested; endpoint replacement can disrupt ordinary Kobo store operations when unavailable. No universal firmware compatibility is claimed. Uninstall server only after restoring device endpoint.

KoboCloud alternative requires a KoboRoot.tgz script installation and configured shared service links per upstream; this is a privileged unofficial device modification, not our recommended first test. Rollback uses UNINSTALL in kobocloudrc, restart/connect, then preserve Library files before removing residual directory. Exact model/firmware support and recovery plan must be confirmed before approval; no installation performed.

Next adapters: bounded SMTP attachment send with stable issue/destination receipt for Kindle/PocketBook (transport acceptance separate from delivery); folder-copy publication to an existing Android sync folder; optional calibredb import into an existing Calibre-Web library. None requires changing the editorial engine. None implemented in this foundation.

## Verification record

Real preserved source: `output/kaagu/2026-10-12/kaagu.epub`, SHA-256 `3ede4c04cce2465ad01679b3d7529e68f54f352c10515959653806b3e0d35bbf`. HTTP integration uses real sockets, parses Atom entries and follows acquisition links, checks MIME/CRC/checksum, repeat acquisition, persistent restart, missing/traversal/denied routes, second dated publication and unchanged first copy. Second date deliberately reuses the same source bytes as a transport test; it is not a new editorial publication. Separate policy tests cover LAN refusal and empty stores. Preserved output/config/fixture checksums are compared across full-suite execution. No physical Kobo, phone, Pi, Windows/macOS, TLS proxy, overnight synchronization or formal OPDS schema/client interoperability test was performed. Atom parsing and required acquisition fields do not prove client compatibility.
