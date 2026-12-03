#!/bin/bash
# Research OS Phase A: publish scanner output (root, ExecStartPost=+). No portal DB writes.
set -euo pipefail
S=/var/lib/abutron-research-os
[ -s $S/research-os.json ] && install -m 0640 -o root -g apexagent $S/research-os.json /var/lib/apex/operator-live/research-os.json
[ -s $S/market-trend.json ] && install -D -m 0644 -o root -g root $S/market-trend.json /var/www/apex-landing/research-os/market-trend.json
exit 0
