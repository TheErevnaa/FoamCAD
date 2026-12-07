# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the semantic-remap corpus (WP-I1; artifact 5 §4 / §20.3).

Certifies SEM.REMAP (12.13-12.15), the manual entry to RG2's reconciliation
engine. Two behavioural facts, fixed by construction:

  no_change: with the geometry unchanged, a named region reconciles to itself
             (an accepted_automatic outcome; the remap produces a report).
  force_refused: force= is refused -- 12.15's acceptance rule is a conjunction
             of invariants, and an "accept everything" flag would make the
             zero-incorrect-remap target unmeasurable.

Executed by Test/semantic_corpus_check.py. Pure Python spec. Deterministic.

Run:  python corpus/semantic/remap/authoring/author_cases.py
"""
from __future__ import annotations
import io, json, sys
from pathlib import Path
_ROOT = Path(__file__).resolve().parents[1]
def _write(p, t):
    p.parent.mkdir(parents=True, exist_ok=True)
    with io.open(p, "w", encoding="utf-8", newline="\n") as h: h.write(t)
CASES = [
    ("no_change_maps_identically", "remap_no_change",
     {"report_produced": True, "some_accepted_automatic": True},
     "unchanged geometry reconciles a named region to itself"),
    ("force_is_refused", "remap_force",
     {"force_refused": True},
     "force= is refused (12.15 acceptance is not overridable)"),
]
def main():
    failures, index = [], []
    print("Authoring corpus/semantic/remap")
    for name, scenario, expect, desc in CASES:
        cd = _ROOT / name
        ey = "".join(f"  {k}: {json.dumps(v)}\n" for k,v in expect.items())
        _write(cd/"case.yaml",
            "# FoamCAD-authored (artifact 5 §4). Behavioural truth by construction.\n"
            f"case_id: semantic.remap.{name}\noperation: SEM.REMAP\n"
            "geometry_class: any\nsource: native\n"
            f'description: "{desc}"\ninput:\n  fixture: box_100x60x40\n  scenario: {scenario}\nexpect:\n'+ey+
            "determinism:\n  repeat: 3\n  identical: true\n")
        _write(cd/"expected"/"truth.json", json.dumps(
            {"case_id":f"semantic.remap.{name}","operation":"SEM.REMAP","scenario":scenario,"expect":expect}, indent=2, sort_keys=True)+"\n")
        index.append({"case":name,"scenario":scenario}); print(f"  {name} -> {scenario}")
    _write(_ROOT/"INDEX.json", json.dumps(index, indent=2, sort_keys=True)+"\n")
    for name,*_ in CASES:
        for a in (_ROOT/name/"case.yaml", _ROOT/name/"expected"/"truth.json"):
            if not a.exists(): failures.append(name)
    print(f"AUTHORED {len(CASES)} remap cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0
if __name__=="__main__": sys.exit(main())
