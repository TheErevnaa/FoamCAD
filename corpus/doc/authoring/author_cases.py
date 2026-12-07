# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the document/revision corpus (WP-I1; artifact 5 §4).

Certifies DOC.CREATE (corpus/doc) and DOC.REVISION.CREATE / DOC.REVISION.COMPARE
(corpus/revision). Behavioural truth: creating a document yields a named,
empty-of-FoamCAD-objects project; a revision can be labelled and created; a
revision comparison is read-only and reports a diff. Pure Python scenario specs,
executed by Test/doc_corpus_check.py.

Writes into corpus/doc and corpus/revision.

Run:  python corpus/doc/authoring/author_cases.py
"""
from __future__ import annotations
import io, json, sys
from pathlib import Path
# corpus root is two up from authoring/, i.e. corpus/doc -> corpus
_CORPUS = Path(__file__).resolve().parents[2]

def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as h: h.write(text)

# (path, name, op, scenario, expect, description)
CASES = [
    ("doc", "create_named_document", "DOC.CREATE", "create_doc",
     {"created": True}, "creating a project yields a named document"),
    ("revision", "labelled_revision_created", "DOC.REVISION.CREATE", "create_revision",
     {"created": True}, "a labelled revision is created on the graph"),
    ("revision", "compare_is_readonly", "DOC.REVISION.COMPARE", "compare_revisions",
     {"read_only": True, "compared": True}, "comparing revisions is read-only and reports a diff"),
]

def main():
    failures, index = [], []
    print("Authoring corpus/doc + corpus/revision")
    for path, name, op, scenario, expect, desc in CASES:
        case_dir = _CORPUS / path / name
        ey = "".join(f"  {k}: {json.dumps(v)}\n" for k, v in expect.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4).\n"
               f"case_id: {path}.{name}\noperation: {op}\ngeometry_class: any\nsource: native\n"
               f'description: "{desc}"\ninput:\n  scenario: {scenario}\nexpect:\n' + ey +
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"{path}.{name}", "operation": op, "scenario": scenario, "expect": expect},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": f"{path}/{name}", "operation": op})
        print(f"  {path}/{name} -> {op}")
    _write(_CORPUS / "doc" / "INDEX.json", json.dumps([i for i in index if i["case"].startswith("doc")], indent=2, sort_keys=True) + "\n")
    _write(_CORPUS / "revision" / "INDEX.json", json.dumps([i for i in index if i["case"].startswith("revision")], indent=2, sort_keys=True) + "\n")
    for path, name, *_ in CASES:
        for a in (_CORPUS / path / name / "case.yaml", _CORPUS / path / name / "expected" / "truth.json"):
            if not a.exists(): failures.append(f"{path}/{name}")
    print(f"AUTHORED {len(CASES)} doc/revision cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0

if __name__ == "__main__":
    sys.exit(main())
