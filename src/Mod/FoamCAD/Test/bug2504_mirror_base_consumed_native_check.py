# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: a body a feature replaces is hidden and is not a leaf; a body a feature only copies stays a
shown leaf, and document_inspect reports what is shown (BUG-2504).

One rule: a feature consumes its base when its result takes the base's place (a Boolean, a pattern, a scale without
copy); the base is then hidden and the default STEP export leaves it out. A copy (CAD.MIRROR, which adds the mirror
image beside its source, BUG-042; any operation run with copy=true) consumes nothing: the source stays a shown body.
The recipe of the report (Extrusion A, MIRROR A -> M1, MIRROR M1 -> M2, M2 fused into Body) therefore has three bodies
(A, M1, Body); a recipe that only wants Body exports objects=[Body] (BUG-2479) or hides A and M1 with
CAD.VISIBILITY.SET, which document_inspect then reports, also headless, and which save/reopen and undo keep.

Checks:
- recipe: default export = A, M1, Body (3 solids); objects=[Body] = 1 solid; inspect: Hub (a Boolean tool) and M2
  (fused into Body) are hidden, A and M1 shown; CAD.VISIBILITY.SET hides A and M1 and inspect says so; the hide
  survives save/reopen; one undo of the last mirror removes it and leaves its base a shown leaf;
- CAD.PATTERN.LINEAR / CIRCULAR: the base is hidden and not a leaf; one undo shows it again;
- CAD.SCALE copy=true: the base stays a shown leaf; copy=false: hidden and not a leaf;
- a lone mirror (BUG-042): source and mirror are both shown leaves.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.agent.handoff import export_document_step  # noqa: E402
from foamcad.agent.inspection import inspect_document  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.dispatch import top_level_objects  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
mm = lambda v: Quantity(float(v), "mm")  # noqa: E731


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


class Model:
    def __init__(self, tag):
        self.doc = FoamApp.newDocument(tag)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        self.tag, self.count = tag, 0

    def run(self, operation, **params):
        self.count += 1
        result = self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                             expected_revision=self.graph.head,
                                             idempotency_key=f"{self.tag}-{self.count}", params=params))
        if not result.succeeded:
            print(f"  {operation}: {result.status.value} {result.message}", flush=True)
        return result

    def box(self, name, x=0.0, y=0.0):
        return self.run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(5), width=mm(5), height=mm(5),
                        position=[mm(x), mm(y), mm(0)])

    def leaves(self):
        # ADR-DM-001 (PLAN-027 BUG-3625): a Symmetry / Pattern group is a tree folder whose Shape is its members'
        # compound; like the STEP export (BUG-2477) it is not a body
        return sorted(o.Name for o in top_level_objects(self.doc) if getattr(getattr(o, "Shape", None), "Solids", None)
                      and not o.isDerivedFrom("App::DocumentObjectGroup"))

    def shown(self):
        return {o["id"]: o["visible"] for o in inspect_document(self.doc)["objects"]}


def step_solids(doc, names=None):
    import Part  # noqa: PLC0415

    out = tempfile.mkdtemp(prefix="bug2504_")
    path = export_document_step(doc, out, names=names)["step_file"]
    shape = Part.Shape()
    shape.read(path)
    return len(shape.Solids)


def recipe():
    m = Model("Bug2504Recipe")
    steps = [m.run("CAD.CURVE.CREATE", kind="polyline", name="Prof", closed=True,
                   points=[[mm(0), mm(0), mm(0)], [mm(20), mm(0), mm(0)], [mm(20), mm(10), mm(0)],
                           [mm(0), mm(10), mm(0)]]),
             m.run("CAD.PAD", profile="Prof", length=mm(5), name="A"),
             m.run("CAD.MIRROR", base="A", plane="YZ", name="M1"),
             m.run("CAD.MIRROR", base="M1", plane="XZ", name="M2"),
             m.box("Hub", -10.0, -5.0),  # overlaps M2 (x -20..0, y -10..0)
             m.run("CAD.BOOLEAN.FUSE", base="M2", tools=["Hub"], name="Body")]
    check("recipe: Extrusion A, MIRROR A -> M1, MIRROR M1 -> M2, M2 fused into Body commit "
          f"({[r.status.value for r in steps]}; A is {m.doc.getObject('A').TypeId})", all(r.succeeded for r in steps))
    if not all(r.succeeded for r in steps):
        FoamApp.closeDocument(m.doc.Name)
        return
    doc = m.doc
    try:
        leaves = m.leaves()
        count = step_solids(doc)
        check(f"default export: the mirror copies A and M1 stay bodies beside Body (BUG-042): leaves {leaves}, "
              f"{count} solids in the STEP", leaves == ["A", "Body", "M1"] and count == 3)
        count = step_solids(doc, ["Body"])
        check(f"export objects=[Body]: {count} solid", count == 1)
        shown = m.shown()
        check(f"inspect: the Boolean's operands Hub and M2 are hidden, A and M1 shown, Body shown: "
              f"{ {k: shown[k] for k in ('A', 'M1', 'M2', 'Hub', 'Body')} }",
              shown["Hub"] is False and shown["M2"] is False and shown["A"] is True and shown["M1"] is True
              and shown["Body"] is True)
        hide = m.run("CAD.VISIBILITY.SET", objects=["A", "M1"], visible=False)
        shown = m.shown()
        check(f"CAD.VISIBILITY.SET hides the construction bodies A and M1 and inspect reports it: {hide.status.value}; "
              f"A {shown['A']}, M1 {shown['M1']}, Body {shown['Body']}",
              hide.succeeded and shown["A"] is False and shown["M1"] is False and shown["Body"] is True)
        path = os.path.join(tempfile.mkdtemp(prefix="bug2504_"), "recipe.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        shown = {o["id"]: o["visible"] for o in inspect_document(doc)["objects"]}
        check(f"save/reopen keeps the state: A {shown['A']}, M1 {shown['M1']}, Hub {shown['Hub']}, Body {shown['Body']}",
              shown["A"] is False and shown["M1"] is False and shown["Hub"] is False and shown["Body"] is True)
    finally:
        FoamApp.closeDocument(doc.Name)


def mirror_undo():
    m = Model("Bug2504MirrorUndo")
    try:
        ok = [m.box("W"), m.run("CAD.MIRROR", base="W", plane="YZ", name="W1"),
              m.run("CAD.MIRROR", base="W1", plane="XZ", name="W2")]
        check(f"fixture: box W, MIRROR W -> W1, MIRROR W1 -> W2 ({[r.status.value for r in ok]})",
              all(r.succeeded for r in ok))
        m.doc.undo()
        shown = m.shown()
        check(f"one undo of the last mirror removes W2 and leaves W1 a shown leaf: objects "
              f"{sorted(o.Name for o in m.doc.Objects)}, leaves {m.leaves()}, W1 shown {shown.get('W1')}",
              m.doc.getObject("W2") is None and m.leaves() == ["W", "W1"] and shown.get("W1") is True)
    finally:
        FoamApp.closeDocument(m.doc.Name)


def pattern():
    m = Model("Bug2504Pattern")
    try:
        ok = [m.box("P"), m.run("CAD.PATTERN.LINEAR", base="P", count=3, spacing=mm(10), name="PL")]
        check(f"fixture: box P, CAD.PATTERN.LINEAR -> PL ({[r.status.value for r in ok]}; "
              f"{m.doc.getObject('PL').TypeId if m.doc.getObject('PL') else None})", all(r.succeeded for r in ok))
        shown = m.shown()
        check(f"CAD.PATTERN.LINEAR replaces its base: leaves {m.leaves()}, P shown {shown['P']}",
              m.leaves() == ["PL"] and shown["P"] is False)
        m.doc.undo()
        shown = m.shown()
        check(f"one undo removes PL and shows P again: leaves {m.leaves()}, P shown {shown['P']}",
              m.doc.getObject("PL") is None and m.leaves() == ["P"] and shown["P"] is True)
        ok = [m.box("Q", 20.0), m.run("CAD.PATTERN.CIRCULAR", base="Q", count=4, angle=Quantity(360.0, "deg"),
                                      name="PC")]
        shown = m.shown()
        check(f"CAD.PATTERN.CIRCULAR replaces its base: {[r.status.value for r in ok]}; leaves {m.leaves()}, "
              f"Q shown {shown.get('Q')}", all(r.succeeded for r in ok) and "Q" not in m.leaves()
              and shown.get("Q") is False)
    finally:
        FoamApp.closeDocument(m.doc.Name)


def scale():
    m = Model("Bug2504Scale")
    try:
        ok = [m.box("S"), m.run("CAD.SCALE", target=["S"], factor=2, copy=True, name="S2"),
              m.box("T", 40.0), m.run("CAD.SCALE", target=["T"], factor=2, name="T2")]
        check(f"fixture: CAD.SCALE S copy=true -> S2, CAD.SCALE T -> T2 ({[r.status.value for r in ok]})",
              all(r.succeeded for r in ok))
        shown, leaves = m.shown(), m.leaves()
        check(f"CAD.SCALE copy=true keeps S a shown leaf: leaves {leaves}, S shown {shown['S']}",
              "S" in leaves and "S2" in leaves and shown["S"] is True)
        check(f"CAD.SCALE without copy replaces T: leaves {leaves}, T shown {shown['T']}",
              "T" not in leaves and "T2" in leaves and shown["T"] is False)
    finally:
        FoamApp.closeDocument(m.doc.Name)


def lone_mirror():
    m = Model("Bug2504LoneMirror")
    try:
        ok = [m.box("Wing", 10.0), m.run("CAD.MIRROR", base="Wing", plane="YZ", name="WingPort")]
        shown = m.shown()
        check(f"BUG-042: a lone mirror keeps its source: {[r.status.value for r in ok]}; leaves {m.leaves()}, "
              f"Wing shown {shown.get('Wing')}, WingPort shown {shown.get('WingPort')}",
              all(r.succeeded for r in ok) and m.leaves() == ["Wing", "WingPort"]
              and shown.get("Wing") is True and shown.get("WingPort") is True)
    finally:
        FoamApp.closeDocument(m.doc.Name)


def main():
    for part in (recipe, mirror_undo, pattern, scale, lone_mirror):
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - one broken part must not hide the others' verdicts
            check(f"{part.__name__} raised {type(exc).__name__}: {exc}", False)
    print(f"bug2504_mirror_base_consumed_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
