# SPDX-License-Identifier: LGPL-2.1-or-later
"""L5-016 (ISSUE-26): the import record survives save and reopen as FCStd.

1. DOC.IMPORT.STEP writes one hidden import record on the first imported body.
2. Saved as FCStd, closed and reopened, the record reads back unchanged.
3. A dry run and an Undo leave no record (it lives inside the transaction).
4. A native model has no record, so Import Report says it was not imported.
5. An STL or OBJ record keeps the format's "tessellated, not exact" warning
   through save and reopen (it was appended after the record was written).

Run:  foamcadcmd Test/import_record_roundtrip_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.prep import import_record  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

STEP = _HERE.parents[2] / "corpus" / "import" / "assembly" / "asm_pair_flat" / "input" / "assembly.step"
MESHES = (
    ("DOC.IMPORT.STL", _HERE.parents[2] / "corpus" / "import" / "stl" / "box_60x50x40" / "input" / "box.stl",
     "STL is tessellated, not exact"),
    ("DOC.IMPORT.OBJ", _HERE.parents[2] / "corpus" / "import" / "obj" / "box_60x50x40" / "input" / "box.obj",
     "OBJ is tessellated, not exact"),
)

_failures: list[str] = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def _facade(name):
    doc = FoamApp.newDocument(name)
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_prep(facade)

    def run(cid, mode=ExecutionMode.EXECUTE, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, mode=mode,
                                      idempotency_key=f"record-{_counter[0]}", params=params))
    return doc, run


def main() -> int:
    check(STEP.exists(), f"corpus STEP present ({STEP})")

    doc, run = _facade("ImportRecordSave")
    result = run("DOC.IMPORT.STEP", path=str(STEP))
    check(result.succeeded or result.needs_review, f"import ran ({result.status.value}: {result.message})")
    report = next(a.payload for a in result.artifacts if a.kind == "import_report")
    found = import_record.records(doc)
    check(len(found) == 1, f"one record in the document ({len(found)})")
    carriers = [o.Name for o in doc.Objects if import_record.PROPERTY in o.PropertiesList]
    check(carriers == [report["objects"][0]], f"record on the first imported body ({carriers})")
    check(doc.getObject(carriers[0]).getPropertyStatus(import_record.PROPERTY).count("Hidden") == 1,
          "record property is hidden")

    path = Path(tempfile.mkdtemp(prefix="foamcad_import_record_")) / "imported.FCStd"
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)
    reopened = FoamApp.openDocument(str(path))
    back = import_record.records(reopened)
    check(len(back) == 1, f"reopened FCStd keeps one record ({len(back)})")
    if back:
        check(back[0]["operation_id"] == "DOC.IMPORT.STEP", f"operation id ({back[0]['operation_id']})")
        check(back[0]["path"] == str(STEP), "source path kept")
        check(back[0]["import_report"]["objects"] == report["objects"],
              f"report objects kept ({back[0]['import_report']['objects']})")
        check(len(back[0]["import_report"]["inventory"]) == len(report["inventory"]),
              f"inventory kept ({len(back[0]['import_report']['inventory'])} entries)")
    FoamApp.closeDocument(reopened.Name)

    doc, run = _facade("ImportRecordDryRun")
    run("DOC.IMPORT.STEP", mode=ExecutionMode.DRY_RUN, path=str(STEP))
    check(import_record.records(doc) == [], "dry run leaves no record")
    FoamApp.closeDocument(doc.Name)

    doc, run = _facade("ImportRecordUndo")
    run("DOC.IMPORT.STEP", path=str(STEP))
    had = len(import_record.records(doc))
    doc.undo()
    check(had == 1 and import_record.records(doc) == [],
          f"Undo removes the record with the geometry ({had} -> {len(import_record.records(doc))})")
    FoamApp.closeDocument(doc.Name)

    for cid, source, expected in MESHES:
        doc, run = _facade("ImportRecordMesh")
        result = run(cid, path=str(source))
        check(any(expected in w for w in result.warnings), f"{cid}: result carries the format warning")
        mpath = path.with_name(f"{source.suffix[1:]}.FCStd")
        doc.saveAs(str(mpath))
        FoamApp.closeDocument(doc.Name)
        reopened = FoamApp.openDocument(str(mpath))
        back = import_record.records(reopened)
        stored = back[0].get("warnings", []) if back else []
        check(any(expected in w for w in stored),
              f"{cid}: reopened record keeps the format warning ({len(stored)} stored)")
        FoamApp.closeDocument(reopened.Name)

    native = FoamApp.newDocument("ImportRecordNative")
    native.addObject("Part::Box", "Box")
    native.recompute()
    npath = path.with_name("native.FCStd")
    native.saveAs(str(npath))
    FoamApp.closeDocument(native.Name)
    native = FoamApp.openDocument(str(npath))
    check(import_record.records(native) == [], "native model has no import record")
    FoamApp.closeDocument(native.Name)

    print("\n" + "=" * 72)
    if _failures:
        print(f"FAILED: {len(_failures)}")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("PASSED")
    return 0


# foamcadcmd runs this file as a module named after it, not __main__.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
