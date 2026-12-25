# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-6-21: a drawing never shows the box of a lightweight component.

A cylinder r5 h10 seen from the front of its axis has a circle; its box has none, so the circles of a view tell the
part from the box. Headless; run through Distribution/run_checks.py (FoamCADCmd).
"""
from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path

for _folder in (Path(__file__).resolve().parents[1], Path.cwd()):
    if (_folder / "foamcad").is_dir():
        sys.path.insert(0, str(_folder))
        break

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, got, want):
    global passed, failed
    ok = got == want
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": got %s, want %s" % (got, want)), flush=True)


class Scene:
    def __init__(self, document=None):
        self.doc = document or FoamApp.newDocument("Sheet")
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)
        self.count = 0

    def run(self, operation, must=True, **params):
        self.count += 1
        result = self.facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API, expected_revision=self.graph.head,
            idempotency_key="%s-%d" % (self.doc.Name, self.count), params=params))
        if must and not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, result.message))
        return result

    def light(self, assembly, name, on=True):
        return self.run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=assembly, targets=[name], enabled=on)


def at(x):
    return [Quantity(float(v), "mm") for v in (x, 0, 0)]


def circles(view):
    return sum(1 for e in view.getVisibleEdges() if "Circle" in e.Curve.TypeId)


def says(result):
    if result.succeeded:
        return "accepted"
    return "refused" if "lightweight" in str(result.message) and "Exact" in str(result.message) else str(result.message)[:160]


def stale(scene):
    from foamcad.drawing.assembly_handlers import stale_views

    return [name for page in scene.doc.Objects if page.TypeId == "TechDraw::DrawPage" for name in stale_views(scene.doc, page)]


def main() -> int:
    s = Scene()
    for kind, name, size in (("Box", "K", dict(Length=40, Width=40, Height=5)), ("Cylinder", "C", dict(Radius=5, Height=10))):
        made = s.doc.addObject("Part::" + kind, name)
        for key, value in size.items():
            setattr(made, key, value)
    s.doc.recompute()
    asm = s.run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
    s.run("CAD.ASSEMBLY.INSERT", assembly=asm, source="K", name="LK", position=at(0), fix_first=True)
    s.run("CAD.ASSEMBLY.INSERT", assembly=asm, source="C", name="LC", position=at(100))
    sheet = s.run("DRAWING.NEW_SHEET").created[0].identifier
    whole = s.run("DRAWING.VIEW.BASE", sheet=sheet, assembly=asm, direction="top")
    names = [r.identifier for r in whole.created if s.doc.getObject(r.identifier).isDerivedFrom("TechDraw::DrawViewPart")]
    view = s.doc.getObject(names[0])
    before = [o.Name for o in view.Source]
    edges = len(view.getVisibleEdges())
    check("control: the view shows the cylinder", circles(view) > 0, True)

    result = s.light(asm, "LC")
    check("the drawn view keeps its lines", (circles(view) > 0, len(view.getVisibleEdges())), (True, edges))
    check("and says so", any("out of date" in w for w in result.warnings), True)
    s.doc.recompute(None, True)
    check("also after a full rebuild", (circles(view) > 0, len(view.getVisibleEdges())), (True, edges))
    check("it is out of date", view.Name in stale(s), True)
    check("refresh is refused", says(s.run("DRAWING.REFRESH", must=False, sheet=sheet)), "refused")
    for operation, params in (
            ("DRAWING.VIEW.BASE", dict(sheet=sheet, assembly=asm, direction="top")),
            ("DRAWING.VIEW.BASE", dict(sheet=sheet, source=["LC"], direction="top")),
            ("DRAWING.VIEW.PROJECTED", dict(base=view.Name, direction="right")),
            ("DRAWING.VIEW.DETAIL", dict(base=view.Name, at=at(100), radius=at(5)[0]))):
        check("%s of a lightweight part %s" % (operation, sorted(params)), says(s.run(operation, must=False, **params)), "refused")
    from foamcad.drawing.sheet_refs import SheetRefError, resolve

    try:
        picked = resolve(view, "Edge", 0)
    except SheetRefError as exc:
        picked = "refused" if "lightweight" in str(exc) else str(exc)
    check("a line picked in the kept view", picked, "refused")
    check("only one view is on the sheet", sum(1 for o in s.doc.Objects if o.isDerivedFrom("TechDraw::DrawViewPart")), len(names))

    s.doc.undo()
    check("undo: the view follows the assembly again", ([o.Name for o in view.Source], circles(view) > 0), (before, True))
    s.doc.redo()
    check("redo: the lines are kept again", ([o.Name for o in view.Source] != before, circles(view) > 0), (True, True))

    path = os.path.join(tempfile.mkdtemp(), "sheet.foamcad")
    s.doc.saveAs(path)
    FoamApp.closeDocument(s.doc.Name)
    s = Scene(FoamApp.openDocument(path))
    s.doc.recompute(None, True)
    view = s.doc.getObject(names[0])
    check("reopened: the lines are there", circles(view) > 0, True)
    s.light(asm, "LC", on=False)
    s.doc.recompute()
    check("Exact: the view follows the assembly again", ([o.Name for o in view.Source], circles(view) > 0), (before, True))
    check("nothing is left over", [o.Name for o in s.doc.Objects if hasattr(o, "FoamCADKeptLinesOf")], [])
    check("and it is up to date after a refresh", (s.run("DRAWING.REFRESH", must=False, sheet=sheet).succeeded, stale(s)), (True, []))
    s.run("CAD.ASSEMBLY.INSERT", assembly=asm, source="C", name="LD", position=at(200))
    both = s.run("DRAWING.VIEW.BASE", sheet=sheet, source=["LC", "LD"], direction="top")
    pair = next(o for o in map(s.doc.getObject, [r.identifier for r in both.created]) if o.isDerivedFrom("TechDraw::DrawViewPart"))
    s.light(asm, "LC")
    deleted = s.run("CAD.DELETE", must=False, objects=["LD"], remove_from_drawings=True)
    s.doc.recompute()
    check("one of two parts deleted: the lightweight one is not drawn as a box", (str(deleted.message), circles(pair) > 0), ("committed", True))
    s.light(asm, "LC", on=False)
    s.doc.recompute()
    check("Exact: the view draws the part that is left", ([o.Name for o in pair.Source], circles(pair) > 0), (["LC"], True))
    FoamApp.closeDocument(s.doc.Name)
    print("P38 DRAWING LIGHTWEIGHT: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


try:
    code = main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    code = 1
raise SystemExit(code)
