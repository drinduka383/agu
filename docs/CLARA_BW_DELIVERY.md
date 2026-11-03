# Clara BW stock-library delivery checkpoint

## Outcome and decision

User action: setup once, then pick up the Clara BW and read the issue in its stock library. Ordinary Sync is the second choice; browser download is recovery only. A passing HTTP test cannot prove this experience.

Decision: implement an OPTIONAL Calibre-Web handoff using the existing Calibre CLI and prove acquisition through the maintained server's native Kobo sync endpoint. No new Kobo protocol, no editorial changes, no device settings changed. Calibre is required only for this optional destination.

Why: ordinary Kobo Sync has an existing supported-by-project integration; it preserves stock reading; a private LAN server needs no vendor cloud or central agu account. The strongest risk is that scheduled sync may not wake/download on this exact firmware even when manual Sync works. Existing modifications do not establish an automatic receiver.

Alternatives: native Dropbox/Drive revealed by NickelMenu could be simpler if already functional, but Clara BW is not on the official supported list. Test existing cloud entries before installing another stack if the user already linked them. KoboCloud is not selected: upstream [Clara BW report #200](https://github.com/fsantini/KoboCloud/issues/200) describes instability on 4.41.23145/4.42.23296; its [connection script](https://github.com/fsantini/KoboCloud/blob/master/src/usr/local/kobocloud/get.sh) has external connectivity/dependency and logging concerns. These are evidence against choosing it first, not proof of universal failure.

The user confirms Clara BW with a web-installed modification. If this refers to [KoboPatch WebUI](https://github.com/nicoverbruggen/kobopatch-webui), that installer offers separately selected NickelMenu, reader apps and patches. It does not establish which were selected. Model determines official feature gates and patch builds; firmware determines installed-hook compatibility. Do not ask the user to jailbreak again. Firmware and installed components remain unverified.

## Implemented optional handoff

Use the existing project Python environment (the package currently imports generation dependencies during initialization). Install Calibre separately for this destination; a GUI need not run. Delivery's existing HTTP service remains separate.

Create a NEW dedicated library once, not the user's existing library:

```
calibredb list --with-library /path/to/agu-library
python -m ereader_digest.calibre_delivery --epub /path/to/approved.epub --library /path/to/agu-library --profile reader --date 2026-10-12
```

The command validates/copies the existing approved EPUB through agu's publisher into temporary staging, then calls calibre's CLI. It supplies a stable agu identifier from profile, date and SHA-256. Repeated imports return the same book ID; another day/profile gets a separate book. No canonical publication record changes. After the initial hardware gate, schedule this command AFTER successful generation; retry against the existing file on delivery failure. No generation/scheduler change is part of this checkpoint.

An exclusive `.agu-import.lock` serializes agu imports. A crash can leave the lock: first verify no import is running, then remove only that lock manually. No automatic stale-lock guessing. Other writers are not serialized by this lock: use a dedicated library and let Calibre manage database concurrency. CLI failure is surfaced, never treated as delivery. No automatic overwrite/delete of books. One destination library/user per reader is the simplest isolation; profile-specific identifiers do NOT enforce Calibre-Web access control.

## Real proof and limits

Tested locally with official isolated Calibre 9.17 binaries and Calibre-Web source revision `6e840acbda8d62fdd159bf3855c01872d629a914`, installed under /tmp. No system installation, public bind or real reader change. A private temporary server/database used one test user. Kobo sync requires optional `jsonschema`; base requirements alone returned HTTP 500 because SyncToken was unavailable. No upstream application code was patched.

Actual flow: preserved `output/kaagu/2026-10-12/kaagu.epub` → real calibredb import → real loopback Calibre-Web → `/kobo/<private-token>/v1/library/sync` → advertised EPUB acquisition URL → downloaded ZIP integrity and SHA-256 comparison. Matched original:

`3ede4c04cce2465ad01679b3d7529e68f54f352c10515959653806b3e0d35bbf`

Real CLI tests repeat import without duplicates, import a second date/another profile, compare all destination EPUB hashes, preserve source bytes, and reject an occupied lock. Portable tests also check missing optional executable. Real-tool tests require `AGU_TEST_CALIBREDB`; they skip when the optional binary/preserved artifact is unavailable.

Server proof (fresh dedicated TEST user before its FIRST sync only; sync updates its sync state): put its generated complete Kobo base URL in a private file, never Git or command-line text, then run:

```
python scripts/verify_kobo_delivery.py --url-file /private/kobo-url --epub /path/to/approved.epub --allow-http
```

Without --allow-http, HTTPS is required. The checker rejects redirects and different-origin acquisition URLs; prints only the resulting checksum. It does not implement the Kobo protocol or a full device handshake. It does not prove Kobo conversion, firmware interoperability, library import, sleep wakeup, or next-morning arrival.

## One-time setup and remaining physical gate

Use upstream [Calibre-Web setup](https://github.com/janeczku/calibre-web#installation) and [Kobo integration](https://github.com/janeczku/calibre-web/wiki/Kobo-Integration). This stack is optional and heavier than browser recovery; do not claim nontechnical setup is finished. Configure the dedicated library; replace default admin credentials; create a dedicated download-only reader user (no upload/admin permissions); disable public registration/anonymous access. Enable Kobo sync with its optional dependencies, initially disable Kobo-store proxying, generate the reader's private sync URL from the host's LAN address, not localhost. Keep request logging off/redacted: the URL contains a bearer credential. LAN HTTP leaks this and device identifiers to network observers; prefer tested HTTPS/private VPN where feasible, never public unauthenticated exposure.

The existing agu HTTP port 8787 does NOT implement native Kobo sync. The separate Calibre-Web instance normally uses 8083. Its host must remain awake/reachable, with a stable DHCP reservation. No router port forwarding. Keep library/config backups. Firmware updates may break unofficial endpoint compatibility. Loss of server/Wi-Fi leaves downloaded books readable; it prevents new delivery, and the existing dated edition remains the last successful issue.

Before changing the real device, obtain explicit approval under the original assignment. Record firmware, existing API endpoint and installed mods. Back up only the relevant configuration privately. Then follow upstream to replace `[OneStoreServices] api_endpoint` with the per-reader Calibre-Web URL. Restart; tap ordinary stock Sync; verify the issue appears in My Books, opens in the stock reader, survives offline, and repeating Sync does not duplicate it. Check normal Kobo operations as endpoint replacement changes their route. Roll back by restoring the original endpoint/config and restart, without deleting books.

Next test zero-touch: inspect the device's actual Automatic Sync setting and schedule. Kobo documents [scheduled sync while asleep](https://help.kobo.com/hc/en-us/articles/11763453972119-Backup-your-notebooks-with-Kobo) for notebook devices; this is only evidence of a possible trigger, not proof for Clara BW. Generate/import before that window, leave device normally asleep, inspect next morning without tapping Sync/browser, repeat three mornings and an offline recovery. Do not install a wake daemon or write to the device database to force a result.

Stop condition: server bridge proven locally; real ordinary Sync and automatic arrival BLOCKED on authorized access to the actual Clara BW and its firmware/settings. Next owner action is a supervised one-time physical setup/test, not further browser work or editorial optimization.

The checker consumes first-sync entitlements: re-running with the same user may return only reading-state changes and correctly fail to find an acquisition. Use a fresh disposable test user for a new proof; never reset a real reader user merely to make a test pass. This behavior was observed in the real integration, not mocked.

Regression: 432 passed, 3 skipped with real Calibre enabled. All 324 preserved output/config/fixture hashes remained unchanged; git diff --check passed.
