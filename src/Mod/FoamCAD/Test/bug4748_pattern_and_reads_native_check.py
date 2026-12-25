# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane a1: component patterns, pattern results, and reports after an undo.

- BUG-4748: a grid pattern of an assembly component stays under the assembly; the options a component pattern
  has no meaning for are refused in words.
- BUG-4763: a component pattern or mirror takes the typed name, and says that Fuse and scope do not apply.
- BUG-4765: a pattern of picked pocket walls reports the pattern it made, linear and circular.
- BUG-4764: a report after an undo leaves the head where it was, and Redo still works.
- BUG-4822: a gap (Sew, Merge gap) accepted alone is accepted as a step of a batch.

Run: Distribution/run_checks.py --filter bug4748_pattern_and_reads_native_check
"""
import os
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.agent.codec import OutputRef  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
passed = failed = 0
failures = []


def mm(v):
    return Quantity(float(v), "mm")


def check(label, condition, detail=""):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    if not condition:
        failures.append("%s: %s" % (label, detail))
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, "" if condition or not detail else ": %s" % (detail,)),
          flush=True)


class Model:
    count = 0

    def __init__(self):
        Model.count += 1
        self.doc = FoamApp.newDocument("A1x%d" % Model.count)
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)
        self.n = 0

    def run(self, op, /, **params):
        self.n += 1
        return self.facade.execute(Command(
            command_id=op, actor=Actor.USER, source=Source.API, expected_revision=self.graph.head,
            idempotency_key="a1-%s-%d" % (self.doc.Name, self.n), params=params))

    def box(self, name, x=0.0, y=0.0):
        return self.run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(10), width=mm(10), height=mm(10),
                        position=[mm(x), mm(y), mm(0)])

    def assembly(self, turned=False):
        """Comp of part Def at (100, 0, 0) of Asm, which can itself be moved and turned a quarter about Z."""
        self.box("Def")
        asm = self.doc.addObject("Assembly::AssemblyObject", "Asm")
        link = asm.newObject("App::Link", "Comp")
        link.LinkedObject = self.doc.getObject("Def")
        link.Placement.Base = V(100, 0, 0)
        if turned:
            asm.Placement = FoamApp.Placement(V(0, 50, 0), FoamApp.Rotation(V(0, 0, 1), 90))
        self.doc.recompute()
        return asm

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def world(asm, link):
    p = asm.Placement.multVec(link.Placement.Base)
    return (round(p.x, 3), round(p.y, 3), round(p.z, 3))


def components(asm):
    return [o for o in asm.Group if o.TypeId == "App::Link"]


def top(model):
    return sorted(o.Name for o in model.doc.Objects if not o.InList)


def grid():
    for turned in (False, True):
        model = Model()
        asm = model.assembly(turned)
        roots = top(model)
        x0, y0, _ = world(asm, model.doc.getObject("Comp"))
        result = model.run("CAD.PATTERN.LINEAR", base="Comp", axis="X", count=2, spacing=mm(20), axis2="Y", count2=2,
                           spacing2=mm(30), name="LinearPattern")
        where = sorted(world(asm, o) for o in components(asm))
        wanted = sorted((round(x0 + a, 3), round(y0 + b, 3), 0.0) for a in (0, 20) for b in (0, 30))
        name = "a turned assembly" if turned else "an assembly"
        check("4748 2 x 2 in %s: four components at the grid places" % name, result.succeeded and where == wanted,
              [result.message, where, wanted])
        check("4748 2 x 2 in %s: nothing new at the top level" % name, top(model) == roots, [top(model), roots])
        check("4748 the receipt names the three copies", len([r for r in result.created if r.kind == "object"]) == 3,
              [r.identifier for r in result.created])
        model.run("DOC.HISTORY.UNDO")
        check("4748 one undo takes them all back", len(components(asm)) == 1, len(components(asm)))
        model.close()

    model = Model()
    asm = model.assembly()
    model.box("Rail", 0, 200)
    along_y = next(i for i, e in enumerate(model.doc.getObject("Rail").Shape.Edges, 1) if e.BoundBox.YLength > 9)
    roots = top(model)
    result = model.run("CAD.PATTERN.LINEAR", base="Comp", axis="Rail.Edge%d" % along_y, count=2, spacing=mm(20))
    places = sorted(world(asm, o) for o in components(asm))
    check("4748 along a picked edge: the copy is in the assembly", result.succeeded and top(model) == roots
          and len(places) == 2 and abs(abs(places[1][1] - places[0][1]) - 20) < 1e-6, [result.message, places, top(model)])
    result = model.run("CAD.PATTERN.LINEAR", base="Comp", axis="X", count=1, spacing=mm(20), count2=3, spacing2=mm(40))
    check("4748 one along X and three along the default Y", result.succeeded and top(model) == roots
          and len(components(asm)) == 4, [result.message, len(components(asm)), top(model)])
    faces = {"faces": [1]}, {"skip": "1"}, {"up_to": "Rail"}, {"spacings": [mm(5), mm(9)]}, {"spacings2": [mm(5), mm(9)]}
    for extra in faces:
        head = model.graph.head
        result = model.run("CAD.PATTERN.LINEAR", base="Comp", axis="X", spacing=mm(20),
                           **dict({} if "spacings" in extra else {"count": 2}, **extra))
        check("4748 %s is refused in words" % next(iter(extra)), not result.succeeded and "component" in result.message
              and next(iter(extra)) in result.message and model.graph.head == head and top(model) == roots, result.message)
    result = model.run("CAD.PATTERN.LINEAR", base="Comp", axis="X", count=2, spacing=mm(20), axis2="X", count2=2,
                       spacing2=mm(20))
    check("4748 a second direction parallel to the first is refused", not result.succeeded and "parallel" in result.message,
          result.message)
    model.close()


def names():
    def label(result, model):
        return [model.doc.getObject(r.identifier).Label for r in result.created if r.kind == "object"]

    model = Model()
    model.assembly()
    check("4763 the typed name is the copy's name in the tree", label(model.run(
        "CAD.PATTERN.LINEAR", base="Comp", axis="X", count=2, spacing=mm(20), name="MyPattern"), model) == ["MyPattern"])
    found = label(model.run("CAD.PATTERN.LINEAR", base="Comp", axis="Y", count=3, spacing=mm(20), name="Row"), model)
    check("4763 several copies are numbered", found == ["Row 1", "Row 2"], found)
    found = label(model.run("CAD.PATTERN.CIRCULAR", base="Comp", axis="Z", count=2, name="Ring"), model)
    check("4763 circular too", found == ["Ring"], found)
    found = label(model.run("CAD.PATTERN.LINEAR", base="Comp", axis="X", count=2, spacing=mm(50), name="LinearPattern"), model)
    check("4763 the panel's untouched name keeps the component's own", found == ["Comp linear 1"], found)
    result = model.run("CAD.MIRROR", base="Comp", plane="YZ", name="MyMirror", fuse=True, scope="bodies")
    found = label(result, model)
    check("4763 a mirrored component takes the typed name", found == ["MyMirror"], found)
    text = " ".join(str(w) for w in result.warnings)
    check("4763 it says Fuse and scope do not apply", "Fuse" in text and "scope" in text, text)
    quiet = model.run("CAD.MIRROR", base="Comp", plane="XZ", fuse=False, scope="auto")
    check("4763 no such warning when neither is set", not any("Fuse" in str(w) for w in quiet.warnings), quiet.warnings)
    model.close()


def pocket():
    def body(model):
        doc = model.doc
        found = doc.addObject("PartDesign::Body", "Body")

        def rect(name, x0, y0, x1, y1, z):
            sketch = doc.addObject("Sketcher::SketchObject", name)
            found.addObject(sketch)
            sketch.Placement.Base = V(0, 0, z)
            p = [V(x0, y0, 0), V(x1, y0, 0), V(x1, y1, 0), V(x0, y1, 0)]
            for i in range(4):
                sketch.addGeometry(Part.LineSegment(p[i], p[(i + 1) % 4]), False)
            return sketch

        pad = found.newObject("PartDesign::Pad", "Pad")
        pad.Profile, pad.Length = rect("S1", 0, 0, 60, 60, 0), 10
        cut = rect("S2", 5, 5, 10, 10, 10)
        doc.recompute()
        hole = found.newObject("PartDesign::Pocket", "Pocket")
        hole.Profile, hole.Length = cut, 4
        doc.recompute()
        return [i for i, f in enumerate(found.Shape.Faces, 1)
                if 4 < f.CenterOfMass.x < 11 and f.CenterOfMass.y < 11 and f.Area < 30]

    for op, extra in (("CAD.PATTERN.LINEAR", {"axis": "X", "count": 3, "spacing": mm(12)}),
                      ("CAD.PATTERN.CIRCULAR", {"axis": "Z", "centre": [mm(30), mm(30), mm(0)], "count": 4})):
        model = Model()
        walls = body(model)
        before = {o.Name for o in model.doc.Objects}
        result = model.run(op, base="Body", faces=walls, **extra)
        new = {o.Name for o in model.doc.Objects if o.TypeId.startswith("PartDesign::") and "Pattern" in o.TypeId} - before
        named = [r.identifier for r in result.created]
        check("4765 %s of pocket walls names the new pattern" % op, result.succeeded and new and new <= set(named),
              [result.message, sorted(new), named])
        check("4765 %s says what the faces belong to" % op, any("belong to Pocket" in str(w) for w in result.warnings),
              result.warnings)
        model.close()
    model = Model()
    walls = body(model)
    result = model.run("CAD.BATCH", steps=[
        {"id": "p", "operation": "CAD.PATTERN.LINEAR",
         "params": {"base": "Body", "faces": walls, "axis": "X", "count": 3, "spacing": mm(12)}},
        {"id": "n", "operation": "CAD.OBJECT.RENAME", "params": {"object": OutputRef("p"), "label": "Slots"}}])
    check("4765 a later batch step can refer to it", result.succeeded
          and any(o.Label == "Slots" and "Pattern" in o.TypeId for o in model.doc.Objects), result.message)
    model.close()


def reads():
    folder = tempfile.mkdtemp(prefix="a1reads-")
    model = Model()
    model.assembly()
    model.box("A", 0, 300)
    model.box("B", 10, 300)
    doc = model.doc
    sketch = doc.addObject("Sketcher::SketchObject", "Sk")
    sketch.addGeometry(Part.LineSegment(V(0, 0, 0), V(10, 0, 0)), False)
    sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
    sheet.set("A1", "1")
    page = doc.addObject("TechDraw::DrawPage", "Page")
    template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    template.Template = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Templates", "Default_Template_A4_Landscape.svg")
    page.Template = template
    doc.recompute()
    doc.saveAs(os.path.join(folder, "reads.foamcad"))

    def path(name):
        return os.path.join(folder, name)

    rule = {"predicate": {"predicate": "surface_type", "surface_type": "plane"}}
    cases = [
        ("CAD.ASSEMBLY.MASS", {"assembly": "Asm", "density": 1000.0}), ("CAD.ASSEMBLY.BOM", {"assembly": "Asm"}),
        ("CAD.ASSEMBLY.BOM", {"assembly": "Asm", "path": path("bom.csv")}),
        ("CAD.ASSEMBLY.INTERFERENCE", {"assembly": "Asm"}), ("SEM.FIND_UNASSIGNED", {}), ("SEM.DETECT_OVERLAP", {}),
        ("SEM.SELECT_ADJACENT", {"seed_faces": ["A.Face1"]}), ("SEM.REGIONS.EXPORT_CSV", {}),
        ("CFD.INTERFACE_REPORT", {"bodies": ["A", "B"]}), ("PARAM.STUDY_CONTRACT", {"output_dir": path("study")}),
        ("PUB.FOAMMESH_MEASURE", {}),
        # suspected by the audit, checked one by one here
        ("CAD.ASSEMBLY.MATE.INFER", {"assembly": "Asm", "reference1": "Comp.Face1", "reference2": "Comp.Face2"}),
        ("DIRECT.SELECT", {"target": "A", "seed": 1}), ("DOC.REFERENCES.QUERY", {}),
        ("SEM.RULE.EVALUATE", {"rule": rule, "target": "A"}),
        ("CAD.ASSEMBLY.EXPORT", {"assembly": "Asm", "path": path("asm.step")}),
        ("CAD.SPREADSHEET.EXPORT", {"sheet": "Sheet", "path": path("sheet.csv")}),
        ("SKETCH.EXPORT.DXF", {"sketch": "Sk", "file": path("sk.dxf")}),
        ("DOC.PACK_AND_GO", {"target": path("pack")}),
        ("DRAWING.PRINT", {"sheet": "Page", "path": path("print.pdf")}),
    ]
    for op, params in cases:
        model.box("Tmp", 500)
        model.run("DOC.HISTORY.UNDO")
        head, undo = model.graph.head, doc.UndoCount
        result = model.run(op, **params)
        if not result.succeeded:
            check("4764 %s runs" % op, False, result.message)
        else:
            moved = model.graph.head != head
            redo = model.run("DOC.HISTORY.REDO")
            check("4764 undo, %s, redo" % op, not moved and redo.succeeded and doc.getObject("Tmp") is not None
                  and undo + 1 == doc.UndoCount, ["head moved" if moved else "head same", redo.message, undo, doc.UndoCount])
        if op == "PARAM.STUDY_CONTRACT" and result.succeeded:
            said = next(a.payload for a in result.artifacts if a.kind == "study_contract")["revision"]
            check("4764 the study contract names a revision of the model", any(str(r) == said for r in model.graph.ancestry(model.graph.head)),
                  [said, str(head)])
        if doc.getObject("Tmp") is not None:
            model.run("DOC.HISTORY.UNDO")
    head = model.graph.head
    result = model.run("SEM.SELECT_ADJACENT", seed_faces=["A.Face1"], save_as="Around")
    check("4764 a selection saved on the way is a change and commits", result.succeeded and model.graph.head != head, result.message)
    listed = model.run("SEM.SELECTION.SAVE", name="Other", members=["A.Face2"])
    library = getattr(model.facade._regions, "selections", None)
    check("4764 the saved selection is kept", listed.succeeded and library is not None and "Around" in library.selections)
    model.close()


def tolerance():
    """A gap given to a step counts as it does for the step alone: a Sew across 0.02 mm, and a Combine with a Merge
    gap whose result carries more tolerance than its size allows (a round boss 0.15 mm inside the edges of a box)."""
    cases = (
        ("CAD.SURFACE.SEW", {"sources": ["C", "D"], "tolerance": mm(0.1), "solid": False, "heal": False},
         {"C": Part.makePlane(10, 10), "D": Part.makePlane(10, 10, V(10.02, 0, 0))}),
        ("DIRECT.COMBINE.MERGE", {"base": "C", "tool": "D", "merge_gap": mm(0.3)},
         {"C": Part.makeBox(10, 10, 10), "D": Part.makeCylinder(4.85, 10, V(5, 5, 10))}))
    for op, given, shapes in cases:
        said = {}
        for route in ("alone", "batch"):
            model = Model()
            for name, shape in shapes.items():
                model.doc.addObject("Part::Feature", name).Shape = shape
            model.doc.recompute()
            result = (model.run(op, **given) if route == "alone" else model.run("CAD.BATCH", steps=[
                {"id": "s", "operation": op, "params": given}, {"id": "b", "operation": "CAD.PRIMITIVE.CREATE",
                 "params": {"kind": "box", "length": mm(1), "width": mm(1), "height": mm(1)}}]))
            said[route] = (result.succeeded, str(result.message))
            model.close()
        check("4822 %s with a gap is accepted alone and in a batch" % op, said["alone"][0] and said["batch"][0], said)


def main():
    for part in (grid, names, pocket, reads, tolerance):
        try:
            part()
        except Exception:  # noqa: BLE001 - reported, and the other parts still run
            check("%s ran to the end" % part.__name__, False, traceback.format_exc())
    print("BUG-4748/4763/4764/4765/4822: %d pass, %d fail" % (passed, failed), flush=True)
    print("\n".join("failed: %s" % line for line in failures), flush=True)  # the runner keeps the end of the output
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
