# SPDX-License-Identifier: LGPL-2.1-or-later
"""ISSUE-22 carry-over: what an import keeps, and where a Body edit goes.

1. A flat STEP import (structure off) keeps the AP242 face names.
2. STEP per-edge colours are read (structured and flat) as `FileEdgeColours`.
3. Nested IGES groups keep their names by content, not by position, with an
   empty group in the file that the reader drops.
4. A direct edit, or a Pull joined into a feature of a PartDesign Body, goes
   into that Body as its next PartDesign feature; the Body stays a valid solid.
5. Merge with "Keep assembly structure" says the structure was ignored.

`Test/import_edge_colours_step.py` holds an AP242 file (written with OCCT XCAF):
Rig{Plate: blue, top face named "Top", its 4 top edges red; Pin: green edges}.

Run:  foamcadcmd Test/import_carryover_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "Test"))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from import_edge_colours_step import write as write_fixture  # noqa: E402

FIXTURE = write_fixture(tempfile.mkdtemp(prefix="foamcad_carry_fixture_"))
RED, GREEN = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)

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
    register_cad(facade)
    register_direct(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"carry-{_counter[0]}", params=params))
    return doc, run


def _report(result):
    return next(a.payload for a in result.artifacts if a.kind == "import_report")


def _rgb(colour):
    return tuple(round(v, 3) for v in tuple(colour)[:3])


def _edge_colours_ok(doc, report, label):
    """Plate: 4 red edges; Pin: all edges green; one colour per edge."""
    found = {}
    for name, colours in report.get("edge_colours", {}).items():
        obj = doc.getObject(name)
        check(len(colours) == len(obj.Shape.Edges),
              f"{label}: {obj.Label} has one edge colour per edge ({len(colours)})")
        found[len(obj.Shape.Edges)] = [_rgb(c) for c in colours]
    # A flat read labels both by the file name; the Plate has 12 edges, the Pin 3.
    plate, pin = found.get(12, []), found.get(3, [])
    check(plate.count(RED) == 4, f"{label}: Plate has 4 red edges ({plate.count(RED)})")
    check(pin and all(c == GREEN for c in pin), f"{label}: every Pin edge is green ({pin})")


# ------------------------------------------------------------------ IGES nest
def _p_line(body, de, seq):
    return body.ljust(64) + str(de).rjust(8) + "P" + str(seq).rjust(7, "0")


def _d_lines(kind, p, de, label):
    return ["%8s%8d" % (kind, p) + "       0" * 6 + "00020000" + "D" + str(de).rjust(7, "0"),
            "%8s       0       0       1       1" % kind + " " * 16 + label.upper()[:8].rjust(8)
            + " " * 8 + "D" + str(de + 1).rjust(7, "0")]


def nest_iges(text, top, names, wrap, wrap_name, empty_name):
    """Nest OCCT's flat group: label it and its members, put the members at
    *wrap* in a sub-group, and add an empty group first (which OCCT drops)."""
    lines = text.splitlines()
    sec = {k: [line for line in lines if line[72:73] == k] for k in "SGDP"}
    d, p = sec["D"], sec["P"]
    group = next(i for i in range(0, len(d), 2) if d[i][:8].strip() == "402") + 1
    record = [line for line in p if int(line[64:72]) == group]
    members = [int(x) for x in record[0][:64].split(";")[0].split(",")[2:]]

    def label(de, name):
        d[de] = d[de][:56] + name.upper()[:8].rjust(8) + d[de][64:]
    label(group, top)
    for de, name in zip(members, names):
        label(de, name)
    wrapped = [members[i] for i in wrap]
    new = []
    for body, name in (("402,%d,%s;" % (len(wrapped), ",".join(map(str, wrapped))), wrap_name),
                       ("402,0;", empty_name)):
        de = len(d) + 1
        p.append(_p_line(body, de, len(p) + 1))
        d.extend(_d_lines("402", len(p), de, name))
        new.append(de)
    order = [new[1], new[0]] + [m for m in members if m not in wrapped]
    body = "402,%d,%s;" % (len(order), ",".join(map(str, order)))
    p[p.index(record[0])] = body.ljust(64) + record[0][64:]
    tail = "S%7dG%7dD%7dP%7d" % (len(sec["S"]), len(sec["G"]), len(d), len(p))
    return "\n".join(sec["S"] + sec["G"] + d + p + [tail.ljust(72) + "T0000001"]) + "\n"


def _tree(doc, name):
    obj = doc.getObject(name)
    kids = [o for o in getattr(obj, "Group", []) or []]
    return (obj.Label, [_tree(doc, o.Name) for o in kids if getattr(o, "Group", None)])


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="foamcad_carry_"))
    print("=" * 72)
    print("FoamCAD ISSUE-22 import carry-over check")
    print("=" * 72)

    # -------------------------------------------------- 1 + 2: flat STEP
    print("\n[1] Flat STEP keeps face names; [2] and edge colours")
    doc, run = _facade("carry_flat")
    r = run("DOC.IMPORT.STEP", path=str(FIXTURE))
    if check(r.succeeded, f"flat DOC.IMPORT.STEP executed ({r.message})"):
        report = _report(r)
        names = report.get("face_names", {})
        top = [n for v in names.values() for n in v if n]
        check(top == ["Top"], f"flat import reports the face name Top ({top})")
        plate = [doc.getObject(n) for n in names]
        check(any("FileFaceNames" in o.PropertiesList and "Top" in o.FileFaceNames for o in plate),
              "the flat Plate object carries FileFaceNames")
        _edge_colours_ok(doc, report, "flat")
    FoamApp.closeDocument(doc.Name)

    print("\n[2] Structured STEP edge colours")
    doc, run = _facade("carry_struct")
    r = run("DOC.IMPORT.STEP", path=str(FIXTURE), structure=True)
    if check(r.succeeded, f"structured DOC.IMPORT.STEP executed ({r.message})"):
        report = _report(r)
        _edge_colours_ok(doc, report, "structured")
        objs = [doc.getObject(n) for n in report.get("edge_colours", {})]
        check(all("FileEdgeColours" in o.PropertiesList for o in objs) and objs,
              "structured bodies carry FileEdgeColours")
    FoamApp.closeDocument(doc.Name)

    # -------------------------------------------------- 3: nested IGES
    print("\n[3] Nested IGES group names")
    flat = work / "flat.igs"

    def box(x, size=10.0):
        return Part.makeBox(size, size, size, FoamApp.Vector(x, 0, 0))
    Part.makeCompound([box(0), box(20), box(50)]).exportIges(str(flat))
    nested = work / "nested.igs"
    nested.write_text(nest_iges(flat.read_text(), "Frame", ["Rib", "Spar", "Hub"],
                                [0, 1], "Wing", "Empty"))
    doc, run = _facade("carry_iges")
    r = run("DOC.IMPORT.IGES", path=str(nested), structure=True)
    if check(r.succeeded, f"nested DOC.IMPORT.IGES executed ({r.message})"):
        roots = [n["name"] for n in _report(r).get("structure", [])]
        trees = [_tree(doc, n) for n in roots]
        print(f"  [INFO] tree: {trees}")
        labels = []

        def walk(item):
            labels.append(item[0])
            for child in item[1]:
                walk(child)
        for t in trees:
            walk(t)
        check(labels[:2] == ["FRAME", "WING"] and "HUB" not in labels[:2],
              f"groups keep the file names FRAME > WING ({labels})")
        bodies = sorted(o.Label for o in doc.Objects
                        if o.TypeId == "Part::Feature" and o.Shape.Solids)
        check(bodies == ["HUB", "RIB", "SPAR"], f"bodies are named RIB, SPAR, HUB ({bodies})")
        wing = next((o for o in doc.Objects if o.Label == "WING"), None)
        check(wing is not None and sorted(o.Label for o in wing.Group) == ["RIB", "SPAR"],
              "WING holds RIB and SPAR")
        check(not any(o.Label == "EMPTY" for o in doc.Objects),
              "the empty group made no object and shifted no name")
    FoamApp.closeDocument(doc.Name)

    # -------------------------------------------------- 5: merge + structure
    print("\n[5] Merge with Keep assembly structure")
    doc, run = _facade("carry_merge")
    r = run("DOC.IMPORT.STEP", path=str(FIXTURE), structure=True, merge=True)
    if check(r.succeeded, f"merged DOC.IMPORT.STEP executed ({r.message})"):
        options = _report(r).get("import_options", {})
        check(options.get("structure_ignored") == "merge",
              f"the report says structure was ignored for merge ({options})")
        check(any("Keep assembly structure was ignored" in w for w in r.warnings),
              f"the result warns ({r.warnings})")
    FoamApp.closeDocument(doc.Name)

    # -------------------------------------------------- 4: Body placement
    print("\n[4] Direct edit and Pull join inside a PartDesign Body")
    for label, params in (
        ("Pull (direct edit)", {}),
        ("Pull join", {"result_policy": "join", "target_body": "Box"}),
    ):
        doc, run = _facade("carry_body")
        body = doc.addObject("PartDesign::Body", "Body")
        box = doc.addObject("PartDesign::AdditiveBox", "Box")
        body.addObject(box)
        body.Placement = FoamApp.Placement(FoamApp.Vector(100, 0, 0), FoamApp.Rotation())
        doc.recompute()
        top = 1 + max(range(len(box.Shape.Faces)),
                      key=lambda i: box.Shape.Faces[i].CenterOfMass.z)
        before = body.Shape.BoundBox
        r = run("DIRECT.PULL.PLANAR", base="Box", faces=[top], distance=Quantity(5.0, "mm"), **params)
        if not check(r.succeeded, f"{label}: DIRECT.PULL.PLANAR executed ({r.message})"):
            FoamApp.closeDocument(doc.Name)
            continue
        edit = doc.getObject(r.created[0].identifier) if r.created else None
        if not params:
            # BUG-3680/3919 (d7cba55d8c): a face edit on a Body's tip is made on the Body, in its placement: a
            # Direct Edit node on the Body (outside it); the Body keeps its features and Tip.
            check(edit is not None and edit.TypeId == "Part::FeaturePython" and getattr(edit, "Base", None) == body,
                  f"{label}: the result is a Direct Edit node on the Body ({edit and edit.TypeId}, "
                  f"base {getattr(getattr(edit, 'Base', None), 'Name', None)})")
            check(edit not in body.Group and body.Tip == box,
                  f"{label}: the Body keeps its features and Tip ({[o.Name for o in body.Group]}, {body.Tip.Name})")
            shape = edit.Shape if edit is not None else body.Shape
        else:
            check(edit is not None and edit.TypeId == "PartDesign::FeaturePython",
                  f"{label}: the result is a PartDesign feature ({edit and edit.TypeId})")
            check(edit in body.Group, f"{label}: the result is in the Body "
                  f"({[o.Name for o in body.Group]})")
            check(body.Tip == edit, f"{label}: the result is the Body Tip ({body.Tip.Name})")
            check(getattr(edit, "BaseFeature", None) == box, f"{label}: its BaseFeature is the box")
            shape = body.Shape
        check(shape.isValid() and len(shape.Solids) == 1,
              f"{label}: the Body is one valid solid ({len(shape.Solids)})")
        bb = shape.BoundBox
        check(abs(bb.ZMax - before.ZMax - 5.0) < 1e-6 and abs(bb.XMin - before.XMin) < 1e-6,
              f"{label}: the Body grew 5 mm up in place (z {before.ZMax}->{bb.ZMax}, "
              f"x {before.XMin}->{bb.XMin})")
        check(abs(shape.Volume - 10 * 10 * 15) < 1e-6, f"{label}: volume {shape.Volume:.3f}")
        FoamApp.closeDocument(doc.Name)

    # A failed edit inside a Body is discarded and gives the Tip back.
    from foamcad.cad.handlers import GeometryError
    from foamcad.direct import handlers as direct_handlers
    doc, run = _facade("carry_body_fail")
    body = doc.addObject("PartDesign::Body", "Body")
    box = doc.addObject("PartDesign::AdditiveBox", "Box")
    body.addObject(box)
    doc.recompute()
    top = 1 + max(range(len(box.Shape.Faces)), key=lambda i: box.Shape.Faces[i].CenterOfMass.z)

    def _fail(ctx, obj):
        raise GeometryError("forced failure")
    real = direct_handlers._recompute
    direct_handlers._recompute = _fail
    try:
        r = run("DIRECT.PULL.PLANAR", base="Box", faces=[top], distance=Quantity(5.0, "mm"))
    finally:
        direct_handlers._recompute = real
    check(not r.succeeded, f"failed edit: refused ({r.message})")
    check(body.Tip == box, f"failed edit: the Tip is the box again ({body.Tip and body.Tip.Name})")
    check([o.Name for o in body.Group] == ["Box"], f"failed edit: no node left ({[o.Name for o in body.Group]})")
    doc.recompute()
    check(not body.Shape.isNull() and abs(body.Shape.Volume - 1000) < 1e-6,
          f"failed edit: the Body keeps its solid ({body.Shape.isNull() or body.Shape.Volume})")
    FoamApp.closeDocument(doc.Name)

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
