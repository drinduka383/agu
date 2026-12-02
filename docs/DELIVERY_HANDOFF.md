# Wireless delivery: start here on the next laptop

Handoff prepared 2026-12-02. Hardware observations below are from the November 5
session; the user subsequently reported that delivery still did not work.
This document supersedes older delivery documents' statements that no physical
Kobo test has occurred. Those documents retain useful implementation details and
historical software-test results, but are not the current hardware status.

## Outcome and guardrails

The reader should wake up, pick up their Kobo and read today's finite newspaper
in **stock My Books / Nickel**. One ordinary stock **Sync** is an acceptable
manual mode. Browser download is recovery, not the primary journey. No daily
computer use, USB, manual file copying, AI interaction or mandatory subscription.
Setup should eventually be a simple installer for nontechnical people, including
reader pairing and delivery. Headless hosting must be supported. Do not present
the current CLI/lab setup as that installer.

Keep three distinct preferences: manual `sync`; automatic `on-wake`; automatic
`before-morning` with ready-by time and IANA timezone. Intended UI: Manual /
Automatic, then an automatic-mode dropdown. Normal device sleep and battery life
must remain intact. **Only preference storage exists; neither automatic receiver
is implemented or verified.** Do not keep the reader awake all night.

Free, open source, local first; no central agu account, mandatory cloud, Calibre,
Kagi, LLM or paid feature. Optional user-chosen services and optional paid hosting
can be considered independently. Kagi commercial licensing was queried by the
user via email; no permission or response is recorded here. Self-hosted technical
work continues independently; do not assume personal use or hosting grants data
rights. Do not reopen editorial optimization as part of delivery.

Do not change editorial selection, sources, renderer, ReaderProfile or canonical
publication history. Preserve editions, receipts, snapshots and frozen controls.
Do not merge into main or publish a release. Native agu/main and its stash are
read-only for this assignment. **Never access, enumerate, stage or touch `cool`.**
Use tracked-only status and explicit staging; stop on unexpected tracked changes.
Real device settings/firmware changes need explicit approval and private backups.
Prior approvals concerned this particular lab setup, not blanket approval for a
new machine's endpoint/certificate changes. Never reset, sign out, downgrade,
update firmware, or edit the reader database to make a test pass.

## Repository and implementation

Remote: `git@github.com:drinduka383/agu.git`.
Branch: `delivery/wireless-foundation` (not main).
The old experimental checkout is a sibling named `e-reader_app-kaagu`; the native
checkout is `e-reader_app`. Choose an isolated delivery checkout on the new laptop.

Implementation commits before this documentation handoff:

- `fd85a91`: isolated stdlib HTTP / HTML / OPDS EPUB delivery foundation.
- `ff64053`: optional Calibre CLI import + actual Calibre-Web acquisition proof.
- `297b23d`: saved reader/delivery binding, non-consuming preflight, private Kobo
  settings fragment, idempotent publish of an existing EPUB.
- `05e17dc`: validated `sync`, `on-wake`, `before-morning` preferences.

Relevant files: `src/ereader_digest/delivery.py`, `calibre_delivery.py`,
`delivery_setup.py`; `scripts/verify_kobo_delivery.py`; their delivery tests.
See [setup](SELF_HOSTED_KOBO_SETUP.md), [foundation/matrix](WIRELESS_DELIVERY.md)
and [earlier Clara decision](CLARA_BW_DELIVERY.md).

The foundation binds loopback by default, requires credentials, explicitly gates
LAN HTTP, serves one profile/store, atomically publishes approved EPUB copies,
and provides `/`, `/latest.epub`, `/opds.xml`, and immutable
`/books/YYYY-MM-DD-SHA256.epub` links. OPDS does **not** make stock Sync work.
Calibre is optional except for the selected Calibre-Web destination. Publication
retries never rerun generation or create new editorial publication records.

## Confirmed device and chosen Sync mechanism

Kobo **Clara BW**, already modified through the web jailbreak; NickelMenu and
KOReader exist. User wants stock reading, not to switch to KOReader. Clara BW
supports both 2.4 and 5 GHz; earlier 2.4-only inference was wrong. The user's home
reader used the 2.4 GHz network, but that is not a hardware limitation.

Firmware began at **4.45.23697**. During the experiment the reader offered an
update; the user selected a rescan action and it updated to **4.46.23852**.
User reported mods remained, and physically confirmed NickelMenu after reboot.
Do not deliberately install another firmware update.

Calibre-Web implements the existing Kobo sync protocol. Kobo initiates an HTTPS
request on ordinary Sync; the server announces an available issue and the reader
pulls it. It is not a server push to a sleeping device. A future on-wake receiver
or pre-morning wake window remains a separate engineering task after manual Sync.
Do not invent a new Kobo protocol while the existing implementation is available.

Chosen upstream Calibre-Web source revision:
`6e840acbda8d62fdd159bf3855c01872d629a914`.
Headless Python server, dedicated library/user, anonymous access and registration
disabled, Kobo sync enabled. Base requirements needed the optional `jsonschema`
dependency for Kobo. Test runtime used Python 3.14; agu itself requires 3.11+.
Calibre CLI proof used version 9.17. No desktop Calibre UI is necessary.

Calibre-Web's **Proxy unknown requests to Kobo Store** was enabled for combined
agu + normal store operation. Upstream documents this route; purchased-book
forwarding was not physically verified because the user has no purchased books.
A server outage can affect routed operations. Keep original endpoint backups.

## Physical settings already changed, and rollback boundaries

Device files below are private, not files to commit. The old laptop has original,
post-update, pre-account-check and later backups under its private lab state.

- `.kobo/Kobo/Kobo eReader.conf`, `[OneStoreServices]`: `api_endpoint` points to
  the private Calibre-Web `/kobo/GENERATED_TOKEN` URL; `image_host` points to the
  HTTPS server origin. The endpoint is a bearer credential: never paste it in a
  report, command argument or log.
- `[ApplicationPreferences] SideloadedMode` changed `true` to `false` with user
  approval. The home UI became stock; NickelMenu survived. User signed into their
  original Kobo account again, and the sign-in prompt disappeared. Do not repeat
  sign-out/account manipulation; user was logged in at the last test.
- `[FeatureSettings] IgnoreCaptivePortal=true` was an approved diagnostic trial.
  It did not resolve Sync. Its exact effect on this firmware is unproven; avoid
  changing it alongside a certificate experiment.
- `.kobo/certificates/agu-delivery.cer`: approved custom public trust certificate,
  most recently a constrained private test CA in DER form, replacing a self-signed
  server leaf. Old certificate retained in private backup.
- Temporary diagnostic menu plus exporter installed at the exact paths below.
  Existing menu files were not edited. No network shell was enabled.

Native SSH remains disabled (`.kobo/ssh-disabled`); no Telnet, devmode, USBNet or
NickelDBus installed by us. No direct Kobo database edits. Back up/check hashes
before any new device change. Certificate replacement read-back succeeded while
configuration/database hashes stayed unchanged; safely unmounted afterward.
Rollback needs the matching privately saved config/certificate and an agreed
choice of state, not blind replacement of the entire current config. Preserve
new account state, reading progress, mods and files. Do not overwrite with a stale
full backup without reviewing the difference.

## Evidence: where ordinary Sync is blocked

Home testing moved to university Wi-Fi. Last university addresses were a host
at `10.10.6.144:8083` and Kobo at `10.10.6.66`; these are historical, not defaults
or addresses to reuse on a new laptop. No public hosting/router ports were opened.
Private wrapper allowed only the specific host, Kobo and loopback; it rejected
other source IPs even with forged forwarding headers. This is a temporary lab
boundary, not a complete Internet-facing security design.

Actual Kobo browser opened the server's HTTPS `/login` page. This established
reachability for the browser, not native Sync certificate trust. Ordinary Sync
repeatedly failed with a generic no-internet message despite full Wi-Fi bars.

Metadata-only packet capture of our two endpoints observed six distinct TCP
connections and six server replies during a Sync. Server TLS instrumentation
reported established handshakes, then **zero decrypted application bytes** on
all six. No HTTP route reached the WSGI application. A later test after the new
CA showed ten such connections, still zero application bytes and **zero book
announcement records**. A server-side completed handshake does not prove the
client accepted the server identity. The failure is before the Kobo sync API
request, not evidence that EPUB download or Calibre import failed.

Native log exporter produced counts (not raw log lines):

```
status=filtered
relevant_log_lines=559
web_request_error=10
tls_handshake_failed=45
certificate_issuer_missing=90
certificate_hostname_mismatch=90
```

These counts were from **before** the new CA was installed. They are cumulative
log categories, not exact counts from a single request. Last USB inspection found
that same old export, so it could not explain the new certificate test failure.
The smallest missing evidence is a **fresh export after that failed test**.
Do not claim that the new CA produced those same native errors.

The old campus certificate was a self-signed CA:false leaf with generic CN.
A leaf can legally be a trust anchor; CA:false alone does not prove invalidity.
The replacement server certificate is CA-signed, has the then-current host IP as
CN, and SANs covering both IP and DNS forms of that IP plus loopback/localhost.
Its private CA is constrained to those names/IPs, pathLen0; CA key was generated
in memory and discarded. Leaf key reused from private lab state. CA validity
one year; leaf validity **90 days**, backdated one day. On a new address this
certificate must be replaced, not reused blindly. Never copy a private key into
Git. Native firmware enforcement of name constraints was not verified.

OpenSSL verified both IP and hostname forms; wrong host was rejected. A real
host-side HTTPS initialization and EPUB download succeeded using this CA, with
matching SHA-256 and ZIP CRC. This proves host-side configuration only. Corrected
CA was installed/read back, and user was instructed to fully reboot, reconnect
Wi-Fi and press ordinary Sync. User later reported it still did not work.

**No edition has been proven to arrive and open through stock Kobo Sync.**
No zero-touch, on-wake, overnight, battery, Pi, Windows/macOS or consumer-installer
acceptance test passed. Do not substitute the browser result for this milestone.

## Diagnostic tools preserved with this handoff

[delivery-lab](delivery-lab/) contains copies of the exact exporter/filter/menu
and a sanitized archival server observer. These are troubleshooting artifacts,
not an installer or a new supported delivery adapter.

Installed device paths (do not enumerate unrelated NickelMenu files):

- `/mnt/onboard/.adds/agu-sync-diagnostics/export.sh`
- `/mnt/onboard/.adds/agu-sync-diagnostics/classify.awk`
- `/mnt/onboard/.adds/agu-sync-diagnostics/error-categories.txt` (generated)
- `/mnt/onboard/.adds/nm/agu-sync-diagnostics` (menu file)

Menu action is **Save agu diagnostics**, with visible `cmd_output`; user saw
`diagnostic_exit=0` after repair. Initial quiet version failed to produce output;
why is not proven. Exporter streams `logread` into AWK and writes only fixed error
labels/counts. Never export/publish raw logs: they may contain account tokens.
The result is `key=value`, **not JSON**. Check modification time and distinguish
old cumulative output from a new test. Reboot can clear native logs; do not reboot
between the failed Sync and export unless required for an agreed test.

The archived `campus_server.py.txt` wraps pinned upstream Calibre-Web with a
source allowlist, bearer redaction, fixed route labels, TLS handshake/byte counts
and HTTP parser-error categories. Host/Kobo address used for labels is replaced
with the documentation-only `192.0.2.66`; customize it privately. It expects its
old `runtime/calibre-web` and sibling `campus-test/network.json`, with an `allowed`
list, plus a private events file. It monkeypatches Tornado internals and is **not
production code**. HTTP source restrictions apply after TLS; they do not block
TLS resource use. Do not deploy it as a public edge service.

## Private state: stays off Git, must move separately if wanted

Old laptop private root: `$HOME/.local/share/agu/kobo-clara-bw-test/`.
Do not delete it after pulling the new branch. It contains:

- `app.db`, dedicated `library/metadata.db` and EPUB; reader/server credentials.
- `delivery.toml` and private `kobo-url*` files (bearer endpoints).
- `backup/` with original/config/account/reading-state backups and manifests.
- `tls/`, `tls-lan49/`, `campus-test/ca-chain/` including server private key,
  public certs and last CA device-install receipt.
- `native-diagnostic-export/`, sanitized diagnostic results and install receipts.
- `campus-test/` event metadata and prior capture/test receipts; raw server logs
  are private even with bearer-redaction safeguards.
- `runtime/calibre-web`, `runtime/campus_server.py`, Python venv.

Git intentionally does not transfer these. If migrating the working lab, transfer
needed private state directly over an authenticated encrypted channel or encrypted
removable storage. Restrict directory to its owner; do not put it in a public repo,
issue, chat or ordinary shared cloud folder. Treat the Calibre-Web database,
backups and URL files as secrets. Do not copy a Python venv across machines;
rebuild it and install the pinned dependencies. Preserve consistent database
backups; stop the old server before copying mutable live state. Keep original
backups on the old laptop until migration/rollback is verified.

Previous `/tmp` runtimes disappeared after a restart. Calibre-Web was restored
under private `runtime/`, but **Calibre CLI was not restored persistently** and
`delivery.toml` still referenced its old temporary executable. Serving the existing
book worked; importing a new book needs that path repaired on the new machine.
Transient systemd user unit `agu-kobo-campus-test` had a two-hour runtime, no boot
enablement. Do not assume it is running now, or that the old laptop network/IP is
still valid. No always-on installation was completed.

The known-good source EPUB is untracked/private:
`output/kaagu/2026-10-12/kaagu.epub` in the old experimental checkout, SHA-256
`3ede4c04cce2465ad01679b3d7529e68f54f352c10515959653806b3e0d35bbf`.
It will **not** appear just by cloning. Preserve/transfer it privately, or select
another existing approved EPUB. Do not generate another research edition.

## Resume on the new laptop

```
git clone --branch delivery/wireless-foundation git@github.com:drinduka383/agu.git agu-delivery
cd agu-delivery
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
agu-delivery --help
python -m pytest tests/test_delivery.py tests/test_calibre_delivery.py tests/test_delivery_setup.py
```

For an existing clone, fetch origin and switch to the delivery branch only after
checking tracked changes; do not reset or overwrite local work. Python 3.11+ is
required. Run the full test suite when dependencies are available. Optional real
Calibre tests may skip if its CLI/approved artifact is absent; report that honestly.
Use setup/publish/check examples in SELF_HOSTED_KOBO_SETUP.md after choosing new
private paths. Never paste bearer URLs into a command line.

**First diagnostic step, before more device changes:** collect the already
installed **Save agu diagnostics** output after a failed Sync. The last request
to the user was: unplug USB; run that action without another reboot/Sync; reconnect
USB and tap Connect. Mount read-only and inspect only its exact output path.
If the elapsed time/reboot means logs are gone, prepare one new bounded Sync test
with server running, then immediately export. A changed host/IP requires reviewed
certificate/endpoint setup and explicit approval first. Do not repeatedly run a
large troubleshooting loop without fresh discriminating evidence.

For a new host, reconstruct the dedicated headless server, validate trusted HTTPS
and the original EPUB checksum, verify the actual network addresses, then propose
only the necessary endpoint/certificate change with backup and rollback. Do not
weaken TLS or expose unauthenticated LAN HTTP to make this campus test pass.
Never invoke `/v1/library/sync` with the real reader token in a script before the
physical test: it consumes the first-sync announcement. `agu-delivery check`
uses non-consuming initialization. `scripts/verify_kobo_delivery.py` intentionally
consumes sync state and is for a separate disposable test user.

Physical acceptance remains: ordinary Sync -> edition in stock My Books -> opens
in stock reader -> repeat Sync without duplicates -> read offline. Server logs or
entitlement announcements alone do not prove this. Later verify normal purchases
with a user who owns some, then investigate automatic wake/scheduled modes as
separate tests with normal sleep, offline recovery and battery measurement.

## Verification record and next scope

Historical full suite after mode preferences: **456 passed, 3 skipped**, with two
existing feedparser warnings. Real optional Calibre import and headless native API
acquisition tests matched the known-good SHA/ZIP, restart/idempotence/denied/missing
routes were tested; **324 protected artifact hashes** matched then. These are
historical results, not a fresh run on the new laptop. The original preservation
manifest lived in `/tmp` and may no longer exist. No EPUBCheck result is claimed.
No editorial changes were made for the delivery implementation.

The smallest next step is the fresh native diagnostic export, then address the
specific remaining client trust/name failure if one is still reported. If native
Sync succeeds, stop expanding transport and make that one path installable and
repeatable. Fully automatic delivery and a polished installer remain future work.
