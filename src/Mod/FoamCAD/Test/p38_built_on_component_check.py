# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-22-14: a shape built from a component is built from its part, never from its lightweight box.

The part is a cylinder r5 h10 at the lower corner of a 40 x 10 x 10 block, so a cut that uses it takes out a quarter
of it (196.35 mm3) and one that uses its box takes out 250. A tool given a lightweight component refuses with the word
"lightweight"; a component that something is built from does not become lightweight; a file of before with a result
made from a box is not exported. The lines named "control" are right without the cure. Headless (FoamCADCmd).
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

CUT, BOX_CUT = 3803.7, 3750.0
ONE = Quantity(1.0, "mm")
passed = failed = 0


def check(label, got, want):
    global passed, failed
    ok = got == want
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": got %s, want %s" % (got, want)), flush=True)


class Scene:
    """Block (40 x 10 x 10) beside an assembly Asm with K (a plate far away) and C, the cylinder at the origin; Top
    holds Asm as a rigid sub-assembly."""

    def __init__(self):
        self.doc = FoamApp.newDocument("Built")
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)
        self.count = 0
        for kind, name, sizes in (("Box", "Block", {"Length": 40, "Width": 10, "Height": 10}),
                                  ("Box", "K", {"Length": 5, "Width": 5, "Height": 5}),
                                  ("Cylinder", "C", {"Radius": 5, "Height": 10})):
            made = self.doc.addObject("Part::" + kind, name)
            for key, value in sizes.items():
                setattr(made, key, value)
        self.doc.recompute()
        for name in ("Asm", "Top"):
            self.run("CAD.ASSEMBLY.CREATE", must=True, name=name)
        self.insert("Asm", "K", "LK", 200)
        self.insert("Asm", "C", "LC", 0)

    def run(self, operation, must=False, **params):
        self.count += 1
        result = self.facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API, expected_revision=self.graph.head,
            idempotency_key="b-%d" % self.count, params=params))
        if must and not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, result.message))
        return result

    def insert(self, assembly, source, name, x):
        self.run("CAD.ASSEMBLY.INSERT", must=True, assembly=assembly, source=source, name=name,
                 position=[Quantity(float(v), "mm") for v in (x, 0, 0)])

    def light(self, on=True, targets=("LC",)):
        return self.run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly="Asm", targets=list(targets), enabled=on)

    def volume(self, name):
        return round(self.doc.getObject(name).Shape.Volume, 1)


def says(result):
    if result.succeeded:
        return "accepted"
    if "changes bodies, not components" in str(result.message):
        return "refused: a component"
    return "refused" if "lightweight" in str(result.message).lower() else "refused: %s" % str(result.message)[:200]


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


#: F-24-8: these would use the component up, so they refuse it exact as well
USES_UP = ("CAD.BOOLEAN.CUT", "CAD.BOOLEAN.FUSE", "CAD.BOOLEAN.COMMON", "CFD.SUBTRACT_OBSTACLE")
#: operation, parameters, whether it reads the shape
TOOLS = (
    ("CAD.BOOLEAN.CUT", {"base": "Block", "tool": "LC"}, True),
    ("CAD.BOOLEAN.FUSE", {"base": "Block", "tool": "LC"}, True),
    ("CAD.BOOLEAN.COMMON", {"base": "Block", "tool": "LC"}, True),
    ("CAD.BOOLEAN.CUT", {"base": "Block", "tool": "Asm"}, True),
    ("DIRECT.SPLIT.BODY", {"base": "Block", "tool": "LC"}, True),
    ("DIRECT.IMPRINT", {"base": "Block", "tool": "LC"}, True),
    ("CFD.SUBTRACT_OBSTACLE", {"enclosure": "Block", "obstacle": "LC"}, True),
    ("PREP.WRAP.ENVELOPE", {"targets": ["LC"], "resolution": Quantity(2.0, "mm")}, True),
    ("PREP.ANALYZE", {"target": "LC"}, True),
    ("CAD.WALL_THICKNESS", {"target": "LC"}, True),
    ("CAD.CHECK.GEOMETRY", {"target": "LC"}, True),
    ("CAD.ANALYZE.DRAFT", {"target": "LC"}, True),
    ("CAD.SURFACE.OFFSET", {"source": "LC.Face1", "distance": ONE}, True),
    ("CAD.SURFACE.THICKEN", {"source": "LC.Face1", "thickness": ONE}, True),
    ("CAD.SURFACE.TO_NURBS", {"source": "LC.Face1"}, True),
    ("CAD.SURFACE.ORIENT", {"source": "LC"}, True),
    ("CAD.CURVE.INTERSECT", {"a": "Block", "b": "LC"}, True),
    ("CAD.SPLIT_LINE", {"target": "Block", "tool": "LC"}, True),
    ("CAD.DATUM.CREATE", {"kind": "plane", "reference": "LC.Face2"}, True),
    ("CFD.ENCLOSURE.BOX", {"around": ["LC"]}, True),
    # on the component itself, which stays lightweight and is its part again with Exact
    ("CAD.MIRROR", {"base": "LC", "plane": "YZ"}, False),
    ("CAD.PATTERN.LINEAR", {"base": "LC", "axis": "X", "count": 2, "spacing": Quantity(300.0, "mm")}, False),
    ("CAD.VISIBILITY.SET", {"objects": ["LC"], "visible": False}, False),
    ("DIRECT.SELECT", {"target": "LC"}, False),
    ("CAD.CHAMFER", {"base": "Block", "edges": [1], "distance": ONE}, False),
)


def tools():
    """Every tool that reads a shape: refused on the box, as before on the part."""
    for operation, params, reads in TOOLS:
        for light in (False, True):
            s = Scene()
            if light:
                s.light()
            result = s.run(operation, **params)
            what = "%s %s" % (operation, params)
            if light and reads:
                check(what + ", lightweight", says(result), "refused")
            else:
                got = says(result)
                check("control: %s, %s" % (what, "lightweight" if light else "exact"), got,
                      "refused: a component" if operation in USES_UP and params.get("tool", params.get("obstacle")) == "LC"
                      else "accepted")
            close_all()


def native_cut(s):
    """As 1.1.6 made it: its Cut took a component as the tool."""
    cut = s.doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = s.doc.Block, s.doc.LC
    s.doc.recompute()
    return cut.Name


def later():
    """What is built from a component stays what it is when somebody asks for Lightweight afterwards."""
    for label, make in (
            ("a cut with the component", native_cut),
            ("a cut with its assembly", lambda s: s.run("CAD.BOOLEAN.CUT", must=True, base="Block", tool="Asm").created[0].identifier),
            ("a cut with the sub-assembly above", through_top)):
        for way in ("Lightweight", "Large mode"):
            s = Scene()
            name = make(s)
            check("control: %s" % label, s.volume(name), CUT)
            if way == "Lightweight":
                check("%s, then Lightweight" % label, says(s.light()), "refused")
            else:
                s.run("CAD.ASSEMBLY.LARGE_MODE", must=True, assembly="Asm", enabled=True, threshold=1)
            s.doc.Block.touch()
            s.doc.recompute(None, True)
            check("%s, then %s and a rebuild" % (label, way), s.volume(name), CUT)
            close_all()
    s = Scene()
    native_cut(s)
    check("control: a part that nothing is built from", says(s.light(targets=("LK",))), "accepted")
    close_all()


def through_top(s):
    s.insert("Top", "Asm", "Sub", 0)
    return s.run("CAD.BOOLEAN.CUT", must=True, base="Block", tool="Sub").created[0].identifier


def old_file():
    """A file of before: the cut was made from the box."""
    s = Scene()
    s.light()
    cut = s.doc.addObject("Part::Cut", "Old")
    cut.Base, cut.Tool = s.doc.Block, s.doc.LC
    s.doc.recompute()
    check("control: the old result", s.volume("Old"), BOX_CUT)
    chamfer = s.doc.addObject("Part::Chamfer", "After")
    chamfer.Base = cut
    chamfer.Edges = [(1, 1.0, 1.0)]
    s.doc.recompute()
    for name in ("Old", "After"):
        path = os.path.join(tempfile.mkdtemp(), "old.step")
        result = s.run("DOC.EXPORT.STEP", objects=[name], path=path)
        check("export of %s" % name, (says(result), os.path.exists(path)), ("refused", False))
        check("measuring %s" % name, says(s.run("CAD.MEASURE", target=name)), "refused")
    check("Exact", says(s.light(on=False)), "accepted")
    check("the old result, exact again", s.volume("Old"), CUT)
    path = os.path.join(tempfile.mkdtemp(), "old.step")
    check("its export", (says(s.run("DOC.EXPORT.STEP", objects=["Old"], path=path)), os.path.exists(path)), ("accepted", True))


def beside_a_failure():
    """BUG-5126: another component of the assembly is in error; a command on the sound one works and follows it."""
    s = Scene()
    broken = s.doc.addObject("Part::Extrusion", "Broken")
    asm = s.doc.getObject("Asm")
    asm.Group = asm.Group + [broken]
    line = s.doc.addObject("Part::Line", "Line")
    line.X1, line.Y1, line.Z1, line.X2, line.Y2, line.Z2 = -3, 0, 50, 3, 1, 50
    s.doc.recompute()
    check("control: a component is in error", "Invalid" in broken.State, True)
    top = next(i for i, f in enumerate(s.doc.LC.Shape.Faces, 1) if abs(f.CenterOfMass.z - 10) < 1e-6)
    result = s.run("CAD.CURVE.PROJECT", source="Line", targets=["LC.Face%d" % top], mode="direction",
                   direction=[0, 0, -1], name="Curve")
    check("a curve on the sound component", says(result), "accepted")
    curve = s.doc.getObject("Curve")
    check("it lies on the component and waits for nothing", (round(curve.Shape.BoundBox.ZMax, 6), curve.State), (10.0, ["Up-to-date"]))
    s.doc.LC.Placement.Base.z += 3
    s.doc.recompute()
    check("it follows the component", (round(curve.Shape.BoundBox.ZMax, 6), curve.State), (13.0, ["Up-to-date"]))


def main() -> int:
    global failed
    for scene in (tools, later, old_file, beside_a_failure):
        print("== %s" % scene.__name__, flush=True)
        try:
            scene()
        except Exception:  # noqa: BLE001 - the other scenes still run
            traceback.print_exc()
            failed += 1
            print("[FAIL] %s broke off" % scene.__name__, flush=True)
        close_all()
    print("P38 BUILT ON COMPONENT: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


raise SystemExit(main())
