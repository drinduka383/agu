# Saved self-hosted Kobo delivery setup

The goal is one-time setup followed by ordinary stock Kobo Sync. This checkpoint connects existing editorial reader profiles to a dedicated local delivery library. It does not depend on Kagi, an LLM or a commercial content agreement. It is backend setup tooling; a consumer installer and physical Clara BW validation remain outstanding.

## What is configured

A delivery TOML file references an existing ReaderProfile, a stable reader ID, a dedicated Calibre library, the optional Calibre executable and a private file containing Calibre-Web's generated Kobo URL. It does not contain the credential itself. ReaderProfile, interests, editorial selection, EPUB rendering and publication history are unchanged.

The library has a small `.agu-reader.json` ownership marker. Setup refuses an unrelated existing library and refuses binding it to a different reader/profile path. This prevents accidental local cross-profile imports. It is NOT server-side access control: configure a separate Calibre-Web instance/library per reader for this first version. A shared instance exposing all books to multiple users can still leak editions; a local ownership marker does not prevent that.

Profile paths are resolved at setup time. Editing the same profile in place remains supported through the existing profile loader. Moving/renaming that file requires a deliberate new delivery setup/library, not a silent ownership reassignment. No user profiles are created or overwritten by these commands.

## Delivery preferences: three distinct modes

The intended settings UI has a **Manual / Automatic** control. Manual means
**Receive by Sync** using Kobo's ordinary stock Sync button. Choosing Automatic
reveals a dropdown with **On wake** and **Before morning**. Before morning also
reveals a **Ready by** time and timezone. Keep normal device sleep enabled; none
of these choices should require an always-awake reader. Ordinary Sync remains
the recovery route for either automatic mode after its separate setup is verified.

The backend stores one `receive_mode` value (`sync`, `on-wake`, or
`before-morning`), avoiding contradictory toggle/dropdown values. The existing
ReaderProfile is unchanged. Settings without this field load as `sync`. New
setup also defaults to `sync` until an automatic receiver is installed and proven.

**Implemented now:** validated preference storage through the existing CLI.
**Not implemented:** the settings screen, wake-triggered receiver, scheduled wake,
or activation of either automatic mode. Saving a preference does not install,
enable or verify a device integration. The CLI says so explicitly; these options
must not be presented as working automation in an installer yet. The actual
device's ability to wake, connect and import while retaining normal battery life
requires a physical acceptance test.

Change a preference without regenerating an edition or contacting the device:

```bash
agu-delivery set-mode --config /private/agu/drin/delivery.toml --receive-mode sync
agu-delivery set-mode --config /private/agu/drin/delivery.toml --receive-mode on-wake
agu-delivery set-mode --config /private/agu/drin/delivery.toml \
  --receive-mode before-morning --ready-by 07:00 --timezone Europe/Brussels
```

The same three options are accepted by `setup`. Times use 24-hour `HH:MM`; the
timezone must be recognized by the host's IANA timezone database. A missing
timezone database causes validation to fail rather than silently using host time.
Time and timezone apply only to `before-morning`; switching modes removes those
fields. Updates replace the configuration atomically with POSIX mode 600 and
retain its reader/library binding and credential-file reference. They do not
alter the credential, library, edition, publication history or device settings.

The automatic modes describe the user's requested trigger, not a claim of
hardware support. On-wake delivery must enable/connect Wi-Fi without user taps,
retry after an offline wake, and import without disrupting the open book. The
scheduled mode additionally needs a tested wake trigger, a delivery window before
the ready-by time, timezone/DST handling, bounded retries and a return to sleep.
A missed overnight attempt should recover on the next wake. Never report receipt
solely because a transfer finished: verify the file checksum and confirm the
specific edition appears and opens in stock My Books. Neither changing delivery
mode nor pressing Sync is an editorial publication.

Preference validation: the full suite passed with 456 tests, 3 skips and the two
existing feedparser deprecation warnings. A separate real CLI run from outside
the checkout created an on-wake setup, imported the preserved Oct 12 EPUB using
Calibre, selected before-morning, rejected an invalid schedule without changing
the saved file, and returned to sync. Reimport retained one EPUB with matching
SHA-256 and ZIP integrity. All 324 preserved artifact hashes still matched.
This verifies configuration and idempotent local import, not automatic reception.

## One-time setup order

Run inside the installed project's Python environment; after installation `agu-delivery` is the equivalent entry point. Python dependencies currently come from the existing agu package. Calibre's CLI and Calibre-Web are optional dependencies for this particular destination. No Calibre desktop window or browser needs to remain open.

1. Install Calibre CLI and a private Calibre-Web instance using [upstream instructions](https://github.com/janeczku/calibre-web#installation). Include the [Kobo optional dependencies](https://github.com/janeczku/calibre-web/blob/master/optional-requirements.txt); base requirements alone do not provide Kobo sync (`jsonschema` was required in the real proof). Prefer a supported stable release for installation; the disposable proof used an explicitly recorded upstream source revision.
2. Create the dedicated library and saved delivery configuration. The URL file need not exist yet; this deliberately avoids requiring a server token before the library exists:

```
agu-delivery setup --output /private/agu/drin/delivery.toml \
  --reader-profile config/alpha-prishtina.toml --reader-id drin \
  --library /private/agu/drin/library \
  --kobo-url-file /private/agu/drin/kobo-url
```

Use your own writable paths. `--calibredb /path/to/calibredb` is available if it is not on PATH. No existing config is replaced. Newly created library directories use mode 700 on POSIX; review Windows ACLs separately. The library path must be new, or already have the matching agu ownership marker. A failed library initialization is not automatically deleted or adopted on retry: inspect it privately and choose a new path if necessary.

3. In Calibre-Web select that library, change default credentials, disable anonymous access/public registration, enable Kobo sync, and create a dedicated reader user with download permission. Use its generated Kobo endpoint URL. Keep secrets in a user-private file at the chosen `--kobo-url-file` location, not in a command argument, Git, screenshot, or shared log. On POSIX use a private directory and mode 600 for that file; on Windows restrict its ACL to the intended user. Do not use the disposable proof credentials.
4. The endpoint must have the upstream form `https://HOST[:PORT]/kobo/GENERATED_TOKEN`. For local testing HTTP loopback addresses work. Real private-LAN HTTP requires `--allow-lan-http` during setup and a literal private IP address; content, device identifiers and credentials are then unencrypted. Public HTTP is rejected. Use HTTPS for remote connections or host names. No router ports, DNS, certificates or firewall rules are changed automatically.
5. Run a non-consuming connectivity check:

```
agu-delivery check --config /private/agu/drin/delivery.toml
```

This authenticates against `/v1/initialization` and checks the advertised sync endpoint. It does NOT fetch `/v1/library/sync`, consume a book announcement, prove optional sync dependencies work, establish server/library pairing, test store forwarding, or prove the device can connect. An offline server fails cleanly and does not regenerate anything. HTTP/network exceptions are not printed because they may contain the bearer URL.

6. From the host's actual LAN address generate a PRIVATE settings fragment for review:

```
agu-delivery prepare-kobo --config /private/agu/drin/delivery.toml \
  --output /private/agu/drin/kobo-sync-settings.txt
```

The command verifies initialization, rejects localhost/loopback destinations, and creates the fragment with mode 600 on POSIX without replacing an existing file. It contains a bearer credential; never commit/share it. It is NOT a replacement for the complete Kobo config. It performs no writes to the reader. Back up the device configuration privately and obtain explicit approval before merging the fragment into its existing `[OneStoreServices]` section. It provides `api_endpoint` and `image_host` only. Firmware-specific generated image URL values may need upstream troubleshooting.

## Publish an existing issue, then retry safely

```
agu-delivery publish --config /private/agu/drin/delivery.toml \
  --epub /path/to/approved-edition.epub --date 2026-10-12
```

This imports the approved EPUB into the locally configured library through the existing Calibre bridge and reports its book ID. That is LOCAL IMPORT confirmation, not server delivery or device receipt. It does not contact Kagi, regenerate the issue, modify canonical history, or claim that the Calibre-Web instance serves this library. The same profile/date/bytes return the same book ID; another approved date creates a distinct issue. Calibre library EPUB bytes remain unchanged by agu's import. Existing canonical artifacts are read only.

After the physical gate, invoke this command as a post-success step from the existing generation scheduler. A retry takes the same EPUB; it is not a new editorial publication. No scheduler or editorial call site was changed here. The server can be offline during import; it advertises the edition once configured correctly and reachable.

## Preserve normal Kobo purchases

Use Calibre-Web's [Proxy unknown requests to Kobo Store](https://github.com/janeczku/calibre-web/wiki/Kobo-Integration#store-purchases) setting to request combined operation rather than an either/or experience. This is documented upstream capability, not verified by the isolated proof. It routes relevant device requests through the self-hosted service and may involve official Kobo endpoints and identifiers. Test new purchases and reading state along with agu before calling the setup usable. A server outage can affect these routed operations; keep a rollback copy of the original device endpoint.

Do not sign out, reset the Kobo account, replace firmware or directly edit its book database for this test. Restore the saved endpoint/configuration to roll back. Keep downloaded books and the original server/library backups.

## Headless operation and proof boundary

Keep the generation/delivery host awake and reachable when the Kobo Syncs. A user service or platform startup task may run the same headless server. Turning off a laptop before generation leaves the previous issue; an always-on Pi/NAS/home server avoids that dependency. No Pi model was examined or service installed in this checkpoint. A stable host address is needed; the installer still needs to automate discovery and service lifecycle. Scheduling and hosting remain separate from profile preferences.

Real verification used Calibre 9.17 and Calibre-Web `6e840acbda8d62fdd159bf3855c01872d629a914` under /tmp. Saved-profile setup → CLI publication of the preserved Oct 12 EPUB → two initialization preflights → native Kobo first-sync announcement → real acquisition download. SHA-256 matched:

`3ede4c04cce2465ad01679b3d7529e68f54f352c10515959653806b3e0d35bbf`

The two preflights left the acquisition available. Focused tests also exercise local profile mismatch rejection, no-overwrite behavior, missing CLI, missing initial URL file, malformed URL/HTTP policy, credential-redacted failures, loopback rejection and private fragment output. The fragment's successful remote-host case uses a simulated connectivity result, not real hardware. Source/ReaderProfile preservation is asserted in real import tests.

For physical acceptance record Clara BW firmware, enable the actual native sync route with approval, publish a copy of an existing approved issue, and press ordinary Sync. Verify stock My Books import, opening in the stock reader, repeat-sync duplicates, offline reading and normal purchased-book sync. Only after that should installer automation make this the default. No physical test or public deployment happened here.

Final validation: 443 tests passed, 3 skipped, 2 existing dependency warnings. The built wheel's installed CLI was exercised from outside the checkout. Its setup initialized a library before any URL credential existed; real headless-server preflight and checksum acquisition then succeeded. Reimporting the same issue did not produce another entitlement announcement. Invalid credentials and a stopped server failed with sanitized CLI output. All 324 preserved output/config/fixture checksums matched; git diff --check passed. The disposable server was stopped. These checks do not establish real-reader delivery or store-purchase forwarding.
