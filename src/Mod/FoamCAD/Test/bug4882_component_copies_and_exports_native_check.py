# SPDX-License-Identifier: LGPL-2.1-or-later
"""Exports keep Redo (BUG-4882); Mirror with a pivot (BUG-4883) and Driven Pattern (BUG-4884) of an assembly component
put the copies in the assembly at the place a body's copies would take; PARAM.COMPARE names a revision of the model
(BUG-4885).

Run: Distribution/run_checks.py --filter bug4882_component_copies_and_exports_native_check
"""
import os
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import Part  # noqa: E402

import bug4748_pattern_and_reads_native_check as base  # noqa: E402
from bug4748_pattern_and_reads_native_check import Model, V, check, components, mm, top  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402


def shown(link):
    """The centre of the part as the link places (and mirrors) it, in the assembly."""
    return Part.getShape(link, "", transform=True).Solids[0].CenterOfMass


def copies():
    yz, xy = V(1, 0, 0), V(0, 0, 1)

    def moved(seed, *offsets):
        return [seed + V(*o) for o in offsets]

    for turned in (False, True):
        where = "a turned assembly" if turned else "an assembly"
        probe = Model()
        seed = probe.assembly(turned).Placement.multVec(shown(probe.doc.getObject("Comp")))
        probe.close()

        def mirrored(origin, normal):
            return [seed - normal * (2 * (seed - origin).dot(normal))]

        pivot = V(50, 20, 40)
        point = [mm(v) for v in pivot]
        cases = [
            ("4883 mirror YZ through a point", "CAD.MIRROR", {"plane": "YZ", "pivot": point},
             mirrored(pivot, yz)),
            ("4883 mirror XY through a point", "CAD.MIRROR", {"plane": "XY", "pivot": point},
             mirrored(pivot, xy)),
            ("4883 mirror YZ through the origin", "CAD.MIRROR", {"plane": "YZ", "pivot": [mm(0)] * 3},
             mirrored(V(), yz)),
            ("4883 mirror YZ, no point", "CAD.MIRROR", {"plane": "YZ"}, mirrored(V(), yz)),
            ("4884 table", "CAD.PATTERN.DRIVEN", {"driver": "table", "table": [
                [mm(0), mm(30), mm(0)], [mm(0), mm(0), mm(40), Quantity(45.0, "deg")]]},
             moved(seed, (0, 30, 0), (0, 0, 40))),
            ("4884 table without row 1", "CAD.PATTERN.DRIVEN", {"driver": "table", "skip": "1", "table": [
                [mm(0), mm(30), mm(0)], [mm(0), mm(0), mm(40)]]}, moved(seed, (0, 0, 40))),
            ("4884 points", "CAD.PATTERN.DRIVEN", {"driver": "points", "points": [
                [mm(200), mm(0), mm(5)], [mm(200), mm(50), mm(5)]]}, [V(200, 0, 5), V(200, 50, 5)]),
            ("4884 points of an object", "CAD.PATTERN.DRIVEN", {"driver": "points", "reference": "Line"},
             [V(0, -50, 0), V(0, -50, 60)]),
            ("4884 along a curve", "CAD.PATTERN.DRIVEN", {"driver": "curve", "reference": "Line.Edge1", "count": 3},
             moved(seed, (0, 0, 30), (0, 0, 60))),
            ("4884 fill a face", "CAD.PATTERN.DRIVEN", {"driver": "fill", "reference": "Plate.Face1",
                                                            "spacing": mm(30)},
             [V(300 + 30 * i, 30 * j, seed.z) for i in (-1, 0, 1) for j in (-1, 0, 1)]),
            ("4884 points of another component", "CAD.PATTERN.DRIVEN", {"driver": "points", "reference": "Post"},
             None),
        ]
        for label, op, params, expected in cases:
            model = Model()
            doc, asm = model.doc, model.assembly(turned)
            doc.addObject("Part::Feature", "Line").Shape = Part.makeLine(V(0, -50, 0), V(0, -50, 60))
            doc.addObject("Part::Feature", "Plate").Shape = Part.makePlane(80, 80, V(260, -40, 0))
            if expected is None:
                rod = doc.addObject("Part::Feature", "Rod")
                rod.Shape = Part.makeLine(V(0, 0, 0), V(0, 0, 70))
                post = asm.newObject("App::Link", "Post")
                post.LinkedObject = rod
                post.Placement.Base = V(20, 30, 0)
                expected = [asm.Placement.multVec(V(20, 30, z)) for z in (0, 70)]
            doc.recompute()
            loose, count = top(model), doc.UndoCount
            before = len(asm.Group)
            result = model.run(op, base="Comp", name="MyCopy", **params)
            links = [o for o in components(asm) if o.Name not in ("Comp", "Post")]
            got = sorted(tuple(round(v, 2) + 0.0 for v in asm.Placement.multVec(shown(o))) for o in links)
            want = sorted(tuple(round(v, 2) + 0.0 for v in p) for p in expected)
            check("%s in %s: the copies are in place in the assembly" % (label, where),
                  result.succeeded and got == want and top(model) == loose,
                  [str(result.message)[:200], got, want, top(model)])
            check("%s in %s: they show the same part under the typed name" % (label, where),
                  links and all(o.LinkedObject.Name == "Def" and o.Label.startswith("MyCopy") for o in links),
                  [o.Label for o in links])
            undone = model.run("DOC.HISTORY.UNDO")
            check("%s in %s: one Undo" % (label, where),
                  undone.succeeded and doc.UndoCount == count and len(asm.Group) == before, [doc.UndoCount, count])
            model.close()

    for op, params in (("CAD.PATTERN.DRIVEN", {"driver": "table", "table": [[mm(0), mm(30), mm(0)]]}),
                       ("CAD.PATTERN.LINEAR", {"axis": "Y", "count": 2, "spacing": mm(30)})):
        model = Model()
        asm = model.assembly()
        model.run("CAD.MIRROR", base="Comp", plane="YZ")
        mirrored = next(o for o in components(asm) if o.Name != "Comp")
        model.run(op, base=mirrored.Name, name="Again", **params)
        again = [o for o in components(asm) if o.Label == "Again"]
        check("4884 %s of a mirrored component keeps it mirrored" % op, len(again) == 1
              and tuple(again[0].ScaleVector) == tuple(mirrored.ScaleVector) != (1, 1, 1)
              and (shown(again[0]) - shown(mirrored) - V(0, 30, 0)).Length < 1e-6,
              [[tuple(o.ScaleVector), tuple(shown(o))] for o in [mirrored, *again]])
        model.close()

    model = Model()
    asm = model.assembly()
    for params in ({"faces": [1]}, {"faces": [1], "feature": "boss"}):
        result = model.run("CAD.PATTERN.DRIVEN", base="Comp", driver="table", table=[[mm(0), mm(30), mm(0)]], **params)
        check("4884 a pattern of faces is refused in words", not result.succeeded
              and "assembly component" in str(result.message) and len(asm.Group) == 1
              and "Pattern" not in " ".join(top(model)), result.message)
    model.close()


def exports():
    folder = tempfile.mkdtemp(prefix="a1exports-")
    for with_objects in (False, True):
        for op, end in (("STEP", "step"), ("IGES", "iges"), ("GLTF", "glb"), ("BREP", "brep"), ("STL", "stl"),
                        ("OBJ", "obj"), ("3MF", "3mf"), ("PLY", "ply")):
            label = "4882 undo, %s of %s, redo" % (op, "the picked assembly" if with_objects else "the document")
            model = Model()
            model.assembly()
            model.box("Tmp", 500)
            model.run("DOC.HISTORY.UNDO")
            head, undo = model.graph.head, model.doc.UndoCount
            path = os.path.join(folder, "%s%d.%s" % (op, with_objects, end))
            result = model.run("DOC.EXPORT." + op, path=path, **({"objects": ["Asm"]} if with_objects else {}))
            if not result.succeeded:
                check(label, False, result.message)
            else:
                same = model.graph.head == head and model.doc.UndoCount == undo
                redo = model.run("DOC.HISTORY.REDO")
                check(label, same and redo.succeeded and os.path.getsize(path) > 0
                      and model.doc.getObject("Tmp") is not None, [same, redo.message])
            model.close()


def compare():
    model = Model()
    model.box("A")
    first = model.run("PARAM.COMPARE")
    snap = next(a.payload for a in first.artifacts if a.kind == "geometry_snapshot")
    then = str(model.graph.head)
    check("4885 the snapshot names the revision it measured", snap["revision"] == then, [snap["revision"], then])
    model.box("B", 50)
    second = model.run("PARAM.COMPARE", baseline=snap)
    said = next(a.payload for a in second.artifacts if a.kind == "geometry_comparison")
    check("4885 the comparison names both revisions of the model",
          (said["baseline_revision"], said["current_revision"]) == (then, str(model.graph.head)),
          [said["baseline_revision"], said["current_revision"], then, str(model.graph.head)])
    model.close()


def main():
    for part in (copies, exports, compare):
        try:
            part()
        except Exception:  # noqa: BLE001 - reported, and the other parts still run
            check("%s ran to the end" % part.__name__, False, traceback.format_exc())
    print("BUG-4882/4883/4884/4885: %d pass, %d fail" % (base.passed, base.failed), flush=True)
    print("\n".join("failed: %s" % line for line in base.failures), flush=True)
    return 1 if base.failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
