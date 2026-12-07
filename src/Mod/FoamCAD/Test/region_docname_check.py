# SPDX-License-Identifier: LGPL-2.1-or-later
"""Region members survive a document opening under another name (TD-L3-001).

A FoamCAD document opened from a file is named after the file stem, so the
same bytes reopened as a copy, or after Save As, carry a different
`doc.Name`. Members were keyed by that name, and a copy of a publishable model
validated as 6 unassigned faces and 6 missing members. This check builds one
model, saves it, reopens the same bytes under two names and requires the same
verdict from both -- then applies the same edit to both copies and requires the
same members and findings. It also evaluates every registered rule template against
real geometry (TD-L6-005).

Run:  foamcadcmd Test/region_docname_check.py [output_dir]
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.agent.persistence import load_from_document, save_to_document  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import load_from_document as load_regions  # noqa: E402
from foamcad.semantic import RegionTable, rules  # noqa: E402

_failures: list[str] = []
_keys = [0]


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def make(doc, graph=None, journal=None, regions=None):
    facade = Facade(graph=graph or RevisionGraph(root_actor="user"), regions=regions or RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), journal=journal or OperationJournal(),
                    document=doc)
    register_families(facade)
    return facade


def run(facade, command_id, **params):
    _keys[0] += 1
    return facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                  expected_revision=facade._graph.head,
                                  idempotency_key=f"rdn-{_keys[0]}", params=params))


def reopen(path):
    doc = FoamApp.openDocument(str(path))
    graph, journal = load_from_document(doc)
    return doc, make(doc, graph, journal, load_regions(doc))


def verdict(facade):
    result = run(facade, "SEM.VALIDATE")
    report = next(a.payload for a in result.artifacts if a.kind == "validation_report")
    blocking = sorted({f["id"] for f in report["findings"] if f["severity"] == "blocking"})
    return report["publishable"], blocking, sorted(facade.unassigned_faces())


def members(facade):
    head = facade._graph.head
    return {r.display_name: sorted(f"{m.object_name}.{m.subelement}" for m in
                                   facade._regions.memberships[(r.sem_id, head)].members)
            for r in facade._regions.regions.values()
            if (r.sem_id, head) in facade._regions.memberships}


def main() -> int:
    from _native import check_output_root  # BUG-3289
    out = check_output_root()
    work = out / "region_docname"
    shutil.rmtree(work, ignore_errors=True)
    (work / "same").mkdir(parents=True)

    print("[1] build and save under the default name")
    doc = FoamApp.newDocument("Unnamed")
    facade = make(doc)
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    block = run(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Block",
                length=mm(100), width=mm(60), height=mm(40)).created[0].identifier
    faces = doc.getObject(block).Shape.Faces
    inlet = [f"Face{i}" for i, f in enumerate(faces, 1) if abs(f.CenterOfMass.x) < 1e-6]
    outlet = [f"Face{i}" for i, f in enumerate(faces, 1) if abs(f.CenterOfMass.x - 100) < 1e-6]
    walls = [f"Face{i}" for i in range(1, 7) if f"Face{i}" not in inlet + outlet]
    for name, role, refs in (("Inlet", "inlet", inlet), ("Outlet", "outlet", outlet), ("Walls", "wall", walls)):
        run(facade, "SEM.SURFACE.CREATE", name=name, role=role, members=[f"{block}.{r}" for r in refs])
    run(facade, "SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=[block])
    original = verdict(facade)
    check(original[0], f"publishable in the session that built it: {original}")
    save_to_document(facade)
    saved = work / "Renamed.FCStd"
    doc.saveAs(str(saved))
    FoamApp.closeDocument(doc.Name)
    shutil.copy(saved, work / "same" / "Unnamed.FCStd")

    print("[2] the same bytes under both names")
    results = {}
    for path in (work / "same" / "Unnamed.FCStd", saved):
        d, f = reopen(path)
        results[d.Name] = verdict(f)
        print(f"    {d.Name}: {results[d.Name]}")
        FoamApp.closeDocument(d.Name)
    check(set(results) == {"Unnamed", "Renamed"}, f"opened as {sorted(results)}")
    check(results.get("Unnamed") == results.get("Renamed"),
          "both names give the same verdict")
    check(bool(results.get("Renamed", (False,))[0]), "the renamed copy is publishable")
    check(results.get("Renamed", (0, 0, [1]))[2] == [], "the renamed copy has no unassigned faces")

    print("[3] the same edit on both copies: same members, same findings")
    edited = {}
    for path in (work / "same" / "Unnamed.FCStd", saved):
        d, f = reopen(path)
        top = max(range(1, 7), key=lambda i: d.getObject("Block").Shape.Faces[i - 1].CenterOfMass.z)
        pulled = run(f, "DIRECT.PULL.PLANAR", base="Block", faces=[top], distance=mm(10), name="Pulled")
        findings = sorted(str(x) for x in pulled.findings)
        edited[d.Name] = (pulled.status.value, members(f), findings)
        print(f"    {d.Name}: {pulled.status.value} {members(f)} {len(findings)} finding(s)")
        FoamApp.closeDocument(d.Name)
    renamed = edited.get("Renamed", ("", {}, []))
    check(edited.get("Unnamed") == edited.get("Renamed"), "both names give the same result after the pull")
    check(bool(renamed[1]) and all(renamed[1].values()), f"no region emptied: {renamed[1]}")

    print("[4] every rule template evaluates against real geometry")
    d, f = reopen(saved)
    kinds = rules.registered_predicates()
    failed = {}
    for kind in kinds:
        body = rules.predicate_template(kind)
        sent = {k: v for k, v in body.items() if v is not None or k == "predicate"}
        result = run(f, "SEM.RULE.EVALUATE", target=d.getObject("Block").Name,
                     rule={"predicate": sent, "entity_kind": "face", "name": kind})
        if not result.succeeded:
            failed[kind] = (result.message or "")[:160]
    check(len(kinds) == 39 and not failed, f"{len(kinds) - len(failed)}/{len(kinds)} evaluate; failed: {failed}")
    FoamApp.closeDocument(d.Name)

    print("")
    print("REGION DOCNAME CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else
                                       "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    return 0 if not _failures else 1


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
