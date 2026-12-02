#!/bin/sh
# Temporary setup diagnostics: stream native logs through a fixed-category filter.
set -u
umask 077
folder=/mnt/onboard/.adds/agu-sync-diagnostics
read_log() {
    if command -v logread >/dev/null 2>&1; then
        logread
    elif [ -x /bin/busybox ]; then
        /bin/busybox logread
    else
        return 1
    fi
}
status=0
{ read_log || printf '%s\n' AGU_LOGREAD_FAILED; } 2>/dev/null |
    awk -f "$folder/classify.awk" > "$folder/error-categories.tmp" || status=$?
mv -f "$folder/error-categories.tmp" "$folder/error-categories.txt" || exit 1
exit "$status"
