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
