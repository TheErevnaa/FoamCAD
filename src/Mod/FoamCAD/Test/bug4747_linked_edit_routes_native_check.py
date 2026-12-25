# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4747 and guard G1 (PLAN-037): one edit gives one model, as a single command, a batch step or a history insert.

Every operation with linked-copy rules (`foamcad.cad.linked_edit`) runs on a body with a mirror copy, on that copy
and on an assembly component, by each route; what is shown, the copy and the assembly tree must be the same. An operation added to the rules without a case here fails the first check. A batch also covers
several members of one linked set (the pick of an edge and its mirror image).

Run: Distribution/run_checks.py --filter bug4747_linked_edit_routes_native_check
"""
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import linked_edit  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.batch import admitted  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
passed = failed = 0
failures = []


def mm(v):
    return Quantity(float(v), "mm")


def deg(v):
    return Quantity(float(v), "deg")


def check(label, condition, detail=""):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    if not condition:
        failures.append("%s: %s" % (label, detail))
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, "" if condition or not detail else ": %s" % (detail,)),
          flush=True)


class Model:
    """S (a box with a hole and one rounded edge) with a mirror copy, or shown by component Comp of Asm; T is loose."""

    count = 0

    def __init__(self, linked, freeform=False):
        Model.count += 1
        self.doc = FoamApp.newDocument("G%d" % Model.count)
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)
        self.n = 0
        box = Part.makeBox(20, 20, 20, V(10, 0, 0)).cut(Part.makeCylinder(3, 20, V(20, 12, 0)))
        corner = next(e for e in box.Edges if all(abs(v.X - 30) < 1e-6 and abs(v.Y) < 1e-6 for v in e.Vertexes))
        self.add("S", Part.makeBox(20, 20, 20, V(10, 0, 0)).toNurbs() if freeform else box.makeFillet(2, [corner]))
        self.add("T", Part.makeBox(20, 20, 20, V(10, 100, 0)))
        self.add("Knife", Part.makeBox(4, 4, 40, V(11, 1, -10)))
        self.add("Wall", Part.makeBox(20, 20, 5, V(10, 0, 30)))
        self.add("Plane", Part.makePlane(200, 200, V(-100, -100, 8)))
        self.add("Path", Part.makeLine(V(20, 20, 10), V(20, 30, 10)))
        curved = Part.makePlane(20, 20, V(10, 0, 20)).toNurbs().Faces[0].Surface
        curved.increaseDegree(2, 2)
        curved.setPole(2, 2, curved.getPole(2, 2) + V(0, 0, 0.5))
        self.add("Curved", curved.toShape())
        self.doc.recompute()
        if linked == "mirror":
            self.run("CAD.MIRROR", base="S", plane="YZ", name="Mir")
        else:
            asm = self.doc.addObject("Assembly::AssemblyObject", "Asm")
            for number, name in enumerate(("Comp", "Comp2")):
                link = asm.newObject("App::Link", name)
                link.LinkedObject = self.doc.getObject("S")
                link.Placement.Base = V(100 + 100 * number, 0, 0)
            self.doc.recompute()

    def add(self, name, shape):
        self.doc.addObject("Part::Feature", name).Shape = shape

    def run(self, op, /, **params):
        self.n += 1
        return self.facade.execute(Command(
            command_id=op, actor=Actor.USER, source=Source.API, expected_revision=self.graph.head,
            idempotency_key="g1-%s-%d" % (self.doc.Name, self.n), params=params))

    def picks(self, name):
        """The element numbers of one body: top, back and front face, hole wall, round, a plain upright edge."""
        shape = self.doc.getObject(name).Shape
        faces = list(enumerate(shape.Faces, 1))
        box = shape.BoundBox

        def radius(face):
            return round(getattr(face.Surface, "Radius", 0.0), 3)

        top = max(((f.Area, i) for i, f in faces if f.BoundBox.ZMin > box.ZMax - 0.01))[1]
        edge = next(i for i, e in enumerate(shape.Edges, 1) if len(e.Vertexes) == 2 and abs(e.Length - 20) < 1e-6
                    and all(abs(abs(v.Y) - 20) < 1e-6 for v in e.Vertexes) and e.BoundBox.ZLength > 19)
        return {"top": top, "back": next(i for i, f in faces if f.BoundBox.YMin > 19.99),
                "front": next(i for i, f in faces if f.BoundBox.YMax < 0.01),
                "hole": next((i for i, f in faces if radius(f) == 3.0), None),
                "round": next((i for i, f in faces if radius(f) == 2.0), None), "edge": edge,
                "place": [mm(box.Center.x), mm(box.YMin + 4), mm(box.ZMax)]}

    def picture(self):
        """What the person sees: each object's kind, tree place, visibility and solid."""
        rows = []
        for obj in self.doc.Objects:
            shape = getattr(obj, "Shape", None)
            solid = None
            if shape is not None and not shape.isNull() and shape.Solids:
                c = shape.CenterOfGravity
                solid = (round(shape.Volume, 2), round(c.x, 2), round(c.y, 2), round(c.z, 2))
            parents = sorted(p.TypeId for p in obj.InList if obj in (getattr(p, "Group", None) or ()))
            rows.append((obj.TypeId, tuple(parents), bool(getattr(obj, "Visibility", True)), solid))
        return sorted(rows, key=repr)

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


#: operation -> its parameters for a body, given the numbers of `Model.picks`
CASES = {
    "CAD.FILLET": lambda p: {"edges": [p["edge"]], "radius": mm(2)},
    "CAD.CHAMFER": lambda p: {"edges": [p["edge"]], "distance": mm(2)},
    "CAD.FILLET.VARIABLE": lambda p: {"edges": [p["edge"]], "radius_start": mm(1), "radius_end": mm(3)},
    "CAD.SHELL": lambda p: {"faces": [p["top"]], "thickness": mm(1)},
    "CAD.HOLE": lambda p: {"face": "Face%d" % p["top"], "diameter": mm(3), "end_condition": "through_all",
                           "position": p["place"]},
    "CAD.DRAFT": lambda p: {"faces": [p["back"]], "neutral_face": p["top"], "angle": deg(3)},
    "DIRECT.SHELL": lambda p: {"faces": [p["top"]], "thickness": mm(1)},
    "DIRECT.FILL.FACE_SET": lambda p: {"faces": [p["hole"]]},
    "DIRECT.FILL.HOLE": lambda p: {"faces": [p["hole"]]},
    "DIRECT.FILL.ROUND": lambda p: {"faces": [p["round"]]},
    "DIRECT.IMPRINT": lambda p: {"tool": "Knife"},
    "DIRECT.MOVE.FACE": lambda p: {"faces": [p["top"]], "distance": mm(3)},
    "DIRECT.OFFSET.FACE": lambda p: {"faces": [p["top"]], "distance": mm(3)},
    "DIRECT.PULL.CONICAL": lambda p: {"faces": [p["back"]], "distance": mm(3), "taper": deg(5)},
    "DIRECT.PULL.CYLINDRICAL": lambda p: {"faces": [p["hole"]], "distance": mm(1)},
    "DIRECT.PULL.EDGE_ROUND": lambda p: {"edges": [p["edge"]], "radius": mm(2)},
    "DIRECT.PULL.PLANAR": lambda p: {"faces": [p["top"]], "distance": mm(3)},
    "DIRECT.PULL.REVOLVE": lambda p: {"faces": [p["front"]], "angle": deg(30), "axis": "X"},
    "DIRECT.PULL.SWEEP": lambda p: {"faces": [p["back"]], "path": "Path"},
    "DIRECT.PULL.UP_TO": lambda p: {"faces": [p["top"]], "target": "Wall", "target_face": 5},
    "DIRECT.REPLACE_FACE.ANALYTIC": lambda p: {"faces": [p["top"]], "target": "Wall", "target_face": 5},
    "DIRECT.REPLACE_FACE.NURBS": lambda p: {"face": p["top"], "replacement": "Curved"},
    "DIRECT.SECTION_EDIT": lambda p: {"axis": "Z", "offset": mm(12)},
    "DIRECT.SPLIT.FACE": lambda p: {"tool": "Plane"},
}
#: under the rules by their name only: they take no body to edit in `base`
NO_BODY = {"DIRECT.PULL.SKETCH_REGION": "its base is a sketch", "DIRECT.FILL.LOOP_PATCH": "makes a surface",
           "DIRECT.STACK.SUPPRESS": "takes a stack node as target"}
#: Combine takes several bodies and refuses a component; it is compared below, on a component
COMBINE = {"DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.SUBTRACT", "DIRECT.COMBINE.INTERSECT"}


#: a batch does not take an operation whose result a person must review
REVIEWED = {"DIRECT.SECTION_EDIT"}
#: makes a plain body, not a feature on its input, so there is nothing to insert before later features
NO_INSERT = {"DIRECT.IMPRINT", "DIRECT.SPLIT.FACE"}


def one_route(route, linked, target, operation, params):
    model = Model(linked, freeform=operation == "DIRECT.REPLACE_FACE.NURBS")
    try:
        if callable(params):
            params = params(model.picks(target)) if target in ("S", "Mir", "Comp") else {}
        params = dict(params)
        if route == "insert":
            result = model.run("CAD.HISTORY.INSERT", operation=operation, after=target, params=params)
        else:
            key = "target" if operation in ("CAD.SCALE", "DIRECT.MOVE.BODY") else "base"
            params[key] = target
            result = (model.run(operation, **params) if route == "single" else
                      model.run("CAD.BATCH", steps=[{"id": "s1", "operation": operation, "params": params}]))
        model.doc.recompute()
        if not result.succeeded and not result.status.name == "REQUIRES_REVIEW":
            return "refused", str(result.message)
        return "done", model.picture()
    finally:
        model.close()


def differences(a, b):
    if a[0] != b[0]:
        return "%s / %s: %s" % (a[0], b[0], (a[1] if a[0] == "refused" else b[1]))
    if a[0] == "refused":
        return ""  # the wording names the route; both leave the model alone
    gone, new = [r for r in a[1] if r not in b[1]], [r for r in b[1] if r not in a[1]]
    return "" if a[1] == b[1] else "only alone %s; only here %s" % (gone, new)


def guard():
    probe = Model("mirror")
    ruled = {op for op in probe.facade._handlers if linked_edit.is_edit(op)}
    outside = sorted(ruled - admitted())
    probe.close()
    missing = sorted(ruled - set(CASES) - set(NO_BODY) - COMBINE)
    check("every operation with linked-copy rules has a case here", not missing, missing)
    print("not admitted to a batch: %s; no body to edit: %s; needs review: %s; cannot be inserted: %s"
          % (outside, sorted(NO_BODY), sorted(REVIEWED), sorted(NO_INSERT)), flush=True)
    for operation, params in sorted(CASES.items()):
        if operation not in ruled:
            check("%s is under the rules" % operation, False)
            continue
        wrong = []
        for linked, target in (("mirror", "S"), ("mirror", "Mir"), ("component", "Comp")):
            alone = one_route("single", linked, target, operation, params)
            if alone[0] == "refused":
                wrong.append("%s refused alone: %s" % (target, alone[1][:200]))
                continue
            for route in ("batch", "insert"):
                if operation in (REVIEWED if route == "batch" else NO_INSERT):
                    continue
                found = differences(alone, one_route(route, linked, target, operation, params))
                if found:
                    wrong.append("%s by %s: %s" % (target, route, found[:500]))
        check("%s: batch and insert as alone, on the source, a mirror copy and a component" % operation, not wrong, wrong)
    for linked, target, operation, params in (
            ("component", "Comp", "CAD.SCALE", {"factor": 2.0}), ("mirror", "Mir", "CAD.SCALE", {"factor": 2.0}),
            ("mirror", "Mir", "DIRECT.MOVE.BODY", {"position": [mm(-5), mm(0), mm(0)]}),
            ("component", "Comp", "DIRECT.COMBINE.MERGE", {"tool": "Knife"}),
            ("component", "Comp", "DIRECT.COMBINE.SUBTRACT", {"tool": "Knife"}),
            ("component", "Comp", "DIRECT.COMBINE.INTERSECT", {"tool": "Knife"})):
        alone = one_route("single", linked, target, operation, params)
        found = differences(alone, one_route("batch", linked, target, operation, params))
        check("%s on %s: batch as alone (%s)" % (operation, target, alone[0]), not found, found[:700])


def fillet(name, *edges, radius=2):
    return {"operation": "CAD.FILLET", "params": {"base": name, "edges": list(edges), "radius": mm(radius)}}


def several():
    """A batch over several members of one linked set, as the window sends for picks on several bodies."""
    def batch(model, *steps):
        result = model.run("CAD.BATCH", steps=[dict(step, id="s%d" % n) for n, step in enumerate(steps, 1)])
        model.doc.recompute()
        return result

    def other_edge(model, name):
        shape = model.doc.getObject(name).Shape
        inner = min(abs(v.X) for v in shape.Vertexes)
        return next(i for i, e in enumerate(shape.Edges, 1) if len(e.Vertexes) == 2 and e.BoundBox.ZLength > 19
                    and all(abs(v.Y) < 1e-6 and abs(abs(v.X) - inner) < 1e-6 for v in e.Vertexes))

    def outer(model, name):
        shape = model.doc.getObject(name).Shape
        far = max(abs(v.X) for v in shape.Vertexes)
        return next(i for i, e in enumerate(shape.Edges, 1) if len(e.Vertexes) == 2 and e.BoundBox.ZLength > 19
                    and all(abs(v.Y - 20) < 1e-6 and abs(abs(v.X) - far) < 1e-6 for v in e.Vertexes))

    cut = 20 * 4 * (1 - 3.14159265358979 / 4)  # what rounding one 20 mm edge by 2 mm takes away

    def lost(model, name, before):
        return round(before - model.doc.getObject(name).Shape.Volume, 2)

    model = Model("mirror")
    start = model.doc.getObject("S").Shape.Volume
    undo = model.doc.UndoCount
    result = batch(model, fillet("S", outer(model, "S")), fillet("T", 1))
    check("two boxes, one mirrored: the batch succeeds", result.succeeded, result.message)
    check("two boxes, one mirrored: the mirror is rounded too", abs(lost(model, "Mir", start) - cut) < 0.05,
          lost(model, "Mir", start))
    check("one undo step", model.doc.UndoCount == undo + 1, [undo, model.doc.UndoCount])
    model.run("DOC.HISTORY.UNDO")
    check("one undo gives both back", abs(lost(model, "Mir", start)) < 0.01 and model.doc.getObject("Mir").Source.Name == "S",
          [lost(model, "Mir", start), lost(model, "S", start), model.doc.getObject("Mir").Source.Name, model.doc.getObject("Mir").State])
    model.close()

    model = Model("mirror")
    result = batch(model, fillet("S", outer(model, "S")), fillet("Mir", outer(model, "Mir")))
    check("an edge and its mirror image are one edit", result.succeeded and abs(lost(model, "Mir", start) - cut) < 0.05,
          [result.message, lost(model, "Mir", start)])
    model.close()

    model = Model("mirror")
    result = batch(model, fillet("S", outer(model, "S")), fillet("Mir", other_edge(model, "Mir")))
    check("two different edges, one picked on the copy, are both rounded on both",
          result.succeeded and abs(lost(model, "Mir", start) - 2 * cut) < 0.1, [result.message, lost(model, "Mir", start)])
    model.close()

    model = Model("component")
    result = batch(model, fillet("Comp", outer(model, "Comp")), fillet("Comp2", other_edge(model, "Comp2")))
    check("two components of one part: both edges on both",
          result.succeeded and abs(lost(model, "Comp", start) - 2 * cut) < 0.1 and abs(lost(model, "Comp2", start) - 2 * cut) < 0.1,
          [result.message, lost(model, "Comp", start), lost(model, "Comp2", start)])
    top = [o.Name for o in model.doc.Objects if o.TypeId == "Part::Fillet" and o.Visibility and o.InList == []]
    check("nothing new at the top level", not top, top)
    model.close()

    model = Model("mirror")
    before = model.picture()
    faces = {name: model.picks(name) for name in ("S", "Mir")}
    result = batch(model, {"operation": "DIRECT.PULL.PLANAR", "params": {"base": "S", "faces": [faces["S"]["top"]], "distance": mm(3)}},
                   {"operation": "DIRECT.PULL.CYLINDRICAL", "params": {"base": "Mir", "faces": [faces["Mir"]["hole"]], "distance": mm(3)}})
    check("different edits picked on two members of one set are refused in words, not made on a wrong face",
          not result.succeeded and "linked" in result.message and model.picture() == before, result.message)
    print("  says: %s" % result.message, flush=True)
    model.close()


def main():
    for part in (several, guard):
        try:
            part()
        except Exception:  # noqa: BLE001 - reported, and the other part still runs
            traceback.print_exc()
            check("%s ran to the end" % part.__name__, False)
    print("BUG-4747 / G1: %d pass, %d fail" % (passed, failed), flush=True)
    print("\n".join("failed: %s" % line for line in failures), flush=True)  # the runner keeps the end of the output
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
