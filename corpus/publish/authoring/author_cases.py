# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the publish corpus (WP-I1; artifact 5 §4).

Certifies the publication gate operations (FC7/FC9):
  PUB.VALIDATE_PACKAGE   - a fully-named model is publishable; an under-named
                           one is blocked with a named finding.
  PUB.PUBLISH_PACKAGE   - publishing a valid model writes a package; publishing
                           an invalid one is refused and writes nothing.

Truth is behavioural and construction-derived (six box faces: name all -> ok;
leave some unnamed -> blocked). Pure Python scenario specs, executed by
Test/publish_corpus_check.py.

Run:  python corpus/publish/authoring/author_cases.py
"""
from __future__ import annotations
import io, json, sys
from pathlib import Path
_ROOT = Path(__file__).resolve().parents[1]

def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as h: h.write(text)

# (name, op, scenario, expect, description)
CASES = [
    ("fully_named_is_publishable", "PUB.VALIDATE_PACKAGE", "named_publishable",
     {"publishable": True}, "a box with every face and its volume named validates"),
    ("undernamed_is_blocked", "PUB.VALIDATE_PACKAGE", "undernamed_blocked",
     {"publishable": False, "blocking_has_unassigned": True},
     "leaving faces unnamed blocks the package with a named finding"),
    ("publish_writes_package", "PUB.PUBLISH_PACKAGE", "publish_valid",
     {"published": True, "wrote_files": True}, "publishing a valid model writes a package"),
    ("publish_refused_when_invalid", "PUB.PUBLISH_PACKAGE", "publish_invalid",
     {"published": False, "wrote_files": False}, "publishing an under-named model is refused"),
]

def main():
    failures, index = [], []
    print("Authoring corpus/publish")
    for name, op, scenario, expect, desc in CASES:
        case_dir = _ROOT / name
        ey = "".join(f"  {k}: {json.dumps(v)}\n" for k, v in expect.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4).\n"
               f"case_id: publish.{name}\noperation: {op}\ngeometry_class: any\nsource: native\n"
               f'description: "{desc}"\ninput:\n  fixture: box_100x60x40\n  scenario: {scenario}\nexpect:\n' + ey +
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"publish.{name}", "operation": op, "scenario": scenario, "expect": expect,
             "fixture": {"type": "box", "length": 100, "width": 60, "height": 40}}, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": op}); print(f"  {name} -> {op}")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists(): failures.append(name)
    print(f"AUTHORED {len(CASES)} publish cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0

if __name__ == "__main__":
    sys.exit(main())
