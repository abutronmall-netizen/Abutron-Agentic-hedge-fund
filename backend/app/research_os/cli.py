"""CLI: ``python -m app.research_os.cli --fp-dir DIR [--ic-dir DIR] --out FILE [--public-out FILE]``.

Reads broker export files read-only and writes JSON atomically. No network,
no database, no order path.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

from ..data.broker_files import BrokerFileError, MissingExport, read_fp_exports, read_ic_exports
from ..data.symbol_map import FP_MARKETS, IC_MARKETS, enabled_brokers
from .scanner import build_report, public_view, scan_snapshot


def _atomic_write(path: str, payload: dict) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".research-os-", dir=directory)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=1, sort_keys=False)
        fh.write("\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fp-dir", required=True, help="directory with ABUTRON_FP_* exports (read-only)")
    ap.add_argument("--ic-dir", default="", help="directory with ABUTRON_IC_* exports (default: ../ic next to --fp-dir). Optional: a missing dir or files keep IC pending")
    ap.add_argument("--out", required=True)
    ap.add_argument("--public-out", default="")
    args = ap.parse_args(argv)
    scans = []
    try:
        scans.append(scan_snapshot(read_fp_exports(args.fp_dir, FP_MARKETS)))
    except (BrokerFileError, OSError) as exc:
        scans.append({"broker": FP_MARKETS, "status": "NO_DATA", "error": str(exc)[:200], "symbols": []})
    pending: list[str] = []
    ic_status = "PENDING"
    if IC_MARKETS in enabled_brokers():  # IC slot is enabled only once the EA confirmed the IC names
        ic_dir = args.ic_dir or os.path.join(os.path.dirname(os.path.abspath(args.fp_dir)), "ic")
        try:
            scans.append(scan_snapshot(read_ic_exports(ic_dir, IC_MARKETS)))
            ic_status = scans[-1].get("status", "OK")
        except MissingExport:
            pending.append(IC_MARKETS)  # files not there yet: tolerated, FP scan unaffected
        except (BrokerFileError, OSError) as exc:
            scans.append({"broker": IC_MARKETS, "status": "NO_DATA", "error": str(exc)[:200], "symbols": []})
            ic_status = "NO_DATA"
    else:
        pending.append(IC_MARKETS)  # IC slot disabled: waiting for confirmed ICMarketsSC-Demo names
    report = build_report(scans, pending_brokers=pending)
    _atomic_write(args.out, report)
    if args.public_out:
        _atomic_write(args.public_out, public_view(report))
    fp = scans[0]
    print(json.dumps({"generated_at": report["generated_at"], "fp_status": fp.get("status"), "symbols": len(fp.get("symbols", [])), "ic_status": ic_status}))
    return 0 if fp.get("status") != "NO_DATA" else 2


if __name__ == "__main__":
    sys.exit(main())
