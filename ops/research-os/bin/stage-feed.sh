#!/bin/bash
# Research OS Phase A: stage the FP DEMO EA exports for the unprivileged scanner.
# Runs as root (ExecStartPre=+). READ-ONLY on the source: copies 3 files, blanking
# header lines 3-5 (account identity) so the scanner never sees them. Refuses non-DEMO.
set -euo pipefail
SRC="${ROS_FP_FILES:?ROS_FP_FILES not set}"
DST=/run/abutron-research-os/fp
install -d -m 0750 -o researchos -g researchos "$DST"
for pat in ABUTRON_FP_QUOTES_V305_ ABUTRON_FP_BARS_V305_ ABUTRON_FP_BARSX_V307_; do
  f=$(ls -t "$SRC"/${pat}*.txt 2>/dev/null | head -1 || true)
  [ -n "$f" ] || { echo "missing ${pat}"; continue; }
  envline=$(sed -n 6p "$f" | tr -d '\0\r'); srvline=$(sed -n 4p "$f" | tr -d '\0\r')
  if [ "$envline" != "DEMO" ] || [[ "$srvline" != *-Demo ]]; then echo "REFUSE: ${pat} is not an FP DEMO export"; exit 3; fi
  out="$DST/$(basename "$f")"
  tr -d '\0' < "$f" | awk 'NR>=3 && NR<=5 {print "-"; next} {print}' > "$out.tmp"
  touch -r "$f" "$out.tmp"; chown researchos:researchos "$out.tmp"; chmod 0640 "$out.tmp"; mv -f "$out.tmp" "$out"
done

# --- IC Markets DEMO feed (optional). Tolerant: missing/foreign files never fail the FP stage.
# Only the read-only IC feed EA writes ABUTRON_IC_*_V1.txt (no account identity in it; lines 3-5
# are blanked anyway). Header line 4 must be the public demo server name.
ICDST=/run/abutron-research-os/ic
install -d -m 0750 -o researchos -g researchos "$ICDST"
for pat in ABUTRON_IC_QUOTES_V1 ABUTRON_IC_BARS_V1; do
  f=$(ls -t /var/lib/private/abutron-client-mt5-*/terminal/MQL5/Files/${pat}.txt 2>/dev/null | head -1 || true)
  [ -n "$f" ] || { echo "IC: ${pat} not present yet (pending)"; continue; }
  envline=$(sed -n 6p "$f" | tr -d '\0\r'); srvline=$(sed -n 4p "$f" | tr -d '\0\r')
  if [ "$envline" != "DEMO" ] || [ "$srvline" != "ICMarketsSC-Demo" ]; then echo "IC: skip ${pat} (not an IC DEMO export)"; continue; fi
  out="$ICDST/$(basename "$f")"
  tr -d '\0' < "$f" | awk 'NR>=3 && NR<=5 {print "-"; next} {print}' > "$out.tmp"
  touch -r "$f" "$out.tmp"; chown researchos:researchos "$out.tmp"; chmod 0640 "$out.tmp"; mv -f "$out.tmp" "$out"
done

# --- context for plans/comparison (specs, runner decisions, equity). Read-only, never fails the stage.
install -d -m 0750 -o researchos -g researchos /run/abutron-research-os/ctx
/usr/bin/python3 /opt/abutron-research-os/bin/stage_ctx.py || true
exit 0
