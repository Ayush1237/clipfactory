#!/bin/sh
# Exit 1 if the daemon hasn't completed a run in 20 minutes (used by Docker / systemd).
HB="${CF_DATA_DIR:-$(dirname "$0")/../data}/heartbeat"
[ -f "$HB" ] || exit 1
age=$(( $(date +%s) - $(date -r "$HB" +%s) ))
[ "$age" -lt 1200 ] || exit 1
