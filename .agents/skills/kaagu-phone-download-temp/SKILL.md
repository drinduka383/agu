---
name: kaagu-phone-download-temp
description: Use when the reader asks to download an existing Ka’agu EPUB on their Android phone through a private Tailscale link, especially when Taildrop stalls.
---

# Temporary Ka’agu phone download

Removable operational skill. Use the existing EPUB; do not build or alter an edition merely to deliver it. Work from the Ka’agu worktree on `experiment/kaagu`. Never access `cool` or the native agu stash.

## Private download workflow

1. Resolve the exact requested edition from its EPUB and matching reports. Confirm issue date, byte size, and SHA256; copy rather than move it. Preserve the canonical file, snapshot and history.
2. Inspect `tailscale serve status --json` and local `tailscale serve --help`. Reuse a verified edition-only route where possible. Never reset or overwrite an unrelated Serve handler. If access is denied by the sandbox, use the approved escalation mechanism; do not conclude that the daemon is down.
3. Prefer native Tailscale Serve file hosting: stage only the requested EPUB under an ignored `output/kaagu/delivery/` directory with an unambiguous date-bearing basename. Verify copied bytes match. Use an unused explicit path, for example `tailscale serve --bg --set-path /kaagu/2026-10-10.epub /ABSOLUTE/STAGED/FILE`. Substitute the actual issue date and absolute path; verify flags against local help. Only change Serve when the current user request authorizes delivery. If setup requires authentication, certificate enablement, or a conflicting route change, report the blocker.
4. Derive the HTTPS hostname and exact route from actual Serve status. Never guess the hostname or send the root URL when the file is hosted under a subpath. Test the exact URL with an HTTP GET into a temporary file and compare its SHA256 with the EPUB. A 200 response alone is insufficient: it may be an HTML page. Report failures honestly.
5. Give the reader the clickable direct link, issue date, file size, and instruction to keep Tailscale connected on the phone. Leave the background route available while downloading. Server verification proves availability, not that the phone received the file; await reader confirmation.

Serve is private to authorized tailnet peers; never enable public Funnel. Never serve the repository, source snapshots, diagnostics, feedback logs, or a parent directory. Do not retry hung Taildrop sends indefinitely or introduce command timeouts as proof of transfer failure.

If native file hosting is unavailable, use a dedicated loopback HTTP server serving only the staged delivery directory, with an index linking to the EPUB, then proxy it through an unused Serve route. Track its PID/log under ignored output, poll in the background, and validate both the root page and exact download. Do not expose the server on all interfaces. Stop only processes/routes created for this delivery when requested, using local help for route-specific removal; preserve other services.

No publication-history mutation is implied by downloading. For an actually delivered review that needs registration, follow `docs/KAAGU_PUBLICATION_HISTORY.md` with an explicit operator action.

Remove this skill directory when the temporary workflow is replaced. Removing it does not stop an active Serve route; record the exact route and any process separately.
