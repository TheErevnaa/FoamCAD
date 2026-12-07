# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the parameter-registry corpus (Master Plan WP-I1; artifact 5 §4).

Certifies the parameter machinery behind FC8:
  corpus/param          -> PARAM.REGISTER, PARAM.BIND.PROPERTY, PARAM.SET
  corpus/param/compare  -> PARAM.COMPARE  (a stateless geometry snapshot)
  corpus/param/contract -> PARAM.STUDY_CONTRACT (Gate G's parameter/impact doc)

Truth is behavioural and construction-derived: a length given as 0.06 m must be
stored as 60 mm; binding then setting a value moves the geometry; a snapshot
names the object it measured; the study contract lists every registered
parameter. Pure Python scenario specs, executed by Test/param_corpus_check.py.

Run:  python corpus/param/authoring/author_base.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


# (subdir, name, operation, scenario, expect, description)
CASES = [
    ("", "register_stores_mm", "PARAM.REGISTER", "register_metres",
     {"stored_value_mm": 60.0, "dimension": "length"},
     "0.06 m registers as 60 mm with an inferred length dimension"),
    ("", "bind_then_set_regenerates", "PARAM.SET", "bind_and_set",
     {"length_after": 150.0},
     "setting a bound parameter then regenerating moves the box to the new value"),
    ("", "register_and_bind", "PARAM.BIND.PROPERTY", "register_bind",
     {"bound": True},
     "a registered parameter binds to a document property"),
    ("compare", "snapshot_names_object", "PARAM.COMPARE", "snapshot",
     {"has_block": True},
     "a variant snapshot measures and names the geometry"),
    ("contract", "contract_lists_parameters", "PARAM.STUDY_CONTRACT", "contract",
     {"parameter_count": 3},
     "the study contract carries every registered parameter"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/param{,/compare,/contract}")
    print("=" * 72)

    for subdir, name, op, scenario, expect, description in CASES:
        base = _ROOT / subdir if subdir else _ROOT
        case_dir = base / name
        expect_yaml = "".join(f"  {k}: {json.dumps(v)}\n" for k, v in expect.items())
        cid_path = f"param.{subdir}.{name}" if subdir else f"param.{name}"
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Behavioural truth fixed by\n"
               "# construction, NOT read from the operation.\n"
               f"case_id: {cid_path}\n"
               f"operation: {op}\n"
               "geometry_class: any\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  fixture: box_100x60x40\n"
               f"  scenario: {scenario}\n"
               "expect:\n"
               + expect_yaml
               + "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": cid_path, "operation": op, "scenario": scenario, "expect": expect,
             "fixture": {"type": "box", "length": 100, "width": 60, "height": 40}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": cid_path, "operation": op})
        print(f"  {(subdir + '/' if subdir else '') + name:<34} {op}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for subdir, name, *_ in CASES:
        base = _ROOT / subdir if subdir else _ROOT
        for a in (base / name / "case.yaml", base / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{subdir}/{name}: {a.name}")
    print(f"AUTHORED {len(CASES)} param cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
