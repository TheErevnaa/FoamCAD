# SPDX-License-Identifier: LGPL-2.1-or-later
"""Repeat one live-GUI check N times (one fresh session each) and tally the outcomes.

Reproduction harness for single-occurrence rows (BUG-1562: focus after Esc ends the arc tool, run it on
Test/w2_family_sketch_gui_check.py; BUG-1412 uses critical_campaign.py --only FILLET_EDGES instead).  The
session record is the result, never the exit code, so each round reads the ``--json`` evidence file that
``gui_evidence.py`` writes.

    python Distribution/repro_loop.py --script Test/w2_family_sketch_gui_check.py --rounds 12 --out <dir>
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def summarise(documents: list) -> dict:
    """Round outcomes from the evidence documents; a missing or unreadable document is a failed round."""
    rounds = []
    for index, document in enumerate(documents):
        records = (document or {}).get("records") or []
        ok = bool(records) and all(entry.get("ok") for entry in records)
        rounds.append({"round": index + 1, "ok": ok, "recorded": bool(records)})
    return {"rounds": rounds, "passed": sum(r["ok"] for r in rounds), "failed": sum(not r["ok"] for r in rounds)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--script", required=True)
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    here = Path(__file__).resolve().parent
    documents = []
    for n in range(args.rounds):
        target = args.out / f"round{n + 1:02d}.json"
        subprocess.run([sys.executable, str(here / "gui_evidence.py"), "--script", args.script,
                        "--timeout", str(args.timeout), "--skip-build-check", "--json", str(target)], check=False)
        try:
            documents.append(json.loads(target.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            documents.append(None)
    result = summarise(documents)
    (args.out / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"REPRO LOOP: {result['passed']} pass, {result['failed']} fail of {args.rounds}")
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
