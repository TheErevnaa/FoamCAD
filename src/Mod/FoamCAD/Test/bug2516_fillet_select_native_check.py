# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.FILLET / CAD.CHAMFER pick edges by rules that survive a rebuild (BUG-2516).

FoamScan's L bracket: a foot plate and a leg plate fused (unrefined), holes through the foot (a linear pattern whose
count is an integer parameter), then the inner bend rounded.  CAD.FILLET took edges only as numbers of the drilled
solid: an automated client cannot know the number of the inner bend before the model exists, and the number moves
when the hole count changes (Edge29 / 30 / 31 for one / two / three holes on the build of 2026-11-12); a client
had nothing that names the edge and stays true through an edit.

`select` names the edges by what they are ({curve: line, direction: Y, convexity: concave} is the inner bend); the
rules are kept on the feature and applied again whenever the base is rebuilt.  Checked here:
- the fixture's inner bend changes number with the hole count;
- the select fillet follows the bend through PARAM.SET (thickness and hole count) with the volume of a fresh
  fillet of the rebuilt solid, one undo step per PARAM.SET, and through CAD.FEATURE.SET;
- a rule that matches another number of edges after a rebuild refuses the PARAM.SET and leaves the model as it was;
- refusals at creation: select with edges, a count that does not match, an unknown key;
- CAD.CHAMFER takes select too (the outer bend corner: convex, extreme toward -x -z);
- the rules survive save and reopen;
- a base inside a PartDesign Body gets a PartDesign::Fillet whose rules follow the rebuilt tip.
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

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.param.handlers import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
L, W, H, R, T0, N0 = 80.0, 40.0, 60.0, 8.0, 4.0, 2
INNER = {"curve": "line", "direction": "Y", "convexity": "concave"}


def mm(v):
    return Quantity(float(v), "mm")


def pt(x, y, z):
    return [mm(x), mm(y), mm(z)]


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
        register_param(self.facade)
        self.tag, self.count = tag, 0

    def run(self, operation, **params):
        self.count += 1
        return self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                           expected_revision=self.graph.head,
                                           idempotency_key=f"{self.tag}-{self.count}", params=params))

    def must(self, operation, **params):
        result = self.run(operation, **params)
        if not result.succeeded:
            raise RuntimeError(f"fixture step {operation} failed: {result.status.value} {result.message}")
        return result

    def build(self):
        must = self.must
        must("PARAM.REGISTER", name="thickness", dimension="length", value=mm(T0), unit="mm")
        must("PARAM.REGISTER", name="holes", type="integer", value=N0)
        must("CAD.PRIMITIVE.CREATE", kind="box", name="Foot", length=mm(L), width=mm(W), height=mm(T0),
             position=pt(0, 0, 0))
        must("CAD.PRIMITIVE.CREATE", kind="box", name="Leg", length=mm(T0), width=mm(W), height=mm(H),
             position=pt(0, 0, 0))
        must("CAD.BOOLEAN.FUSE", base="Foot", tools=["Leg"], name="Plates", refine=False)
        must("CAD.PRIMITIVE.CREATE", kind="cylinder", name="FootHole", radius=mm(3), height=mm(30),
             position=pt(L - 14, 8, -10))
        must("CAD.PATTERN.LINEAR", base="FootHole", axis="Y", count=N0, spacing=mm(10), name="FootHoles")
        must("CAD.BOOLEAN.CUT", base="Plates", tool="FootHoles", name="Drilled", refine=False)
        for obj, prop in (("Foot", "Height"), ("Leg", "Length")):
            must("PARAM.BIND.PROPERTY", parameter="thickness", object=obj, property=prop)
        must("PARAM.BIND.PROPERTY", parameter="holes", object="FootHoles", property="NumberX")

    def set(self, name, value):
        return self.run("PARAM.SET", parameter=name, value=mm(value) if name == "thickness" else int(value),
                        rebuild=True)


def inner_number(shape, x, z=None):
    """The number of the inner bend edge (the full-width line at the leg's inner face x and the foot's top z)."""
    z = x if z is None else z
    for number, edge in enumerate(shape.Edges, 1):
        b = edge.BoundBox
        if max(abs(b.XMin - x), abs(b.XMax - x), abs(b.ZMin - z), abs(b.ZMax - z)) < 1e-6 and b.YLength > W - 1e-6:
            return number
    return None


def on_bend(obj, x, z=None):
    """True when *obj* holds the radius-R round of the inner bend (its axis at x + R, z + R)."""
    z = x if z is None else z
    for face in obj.Shape.Faces:
        surface = face.Surface
        if type(surface).__name__ == "Cylinder" and abs(surface.Radius - R) < 1e-6:
            if abs(surface.Center.x - (x + R)) < 1e-6 and abs(surface.Center.z - (z + R)) < 1e-6:
                return True
    return False


def fresh_volume(doc, t):
    drilled = doc.getObject("Drilled").Shape
    return drilled.makeFillet(R, [drilled.Edges[inner_number(drilled, t) - 1]]).Volume


def fixture():
    """The inner bend's number moves with the hole count, and a fillet by number goes off the bend."""
    model = Model("Bug2516Fixture")
    try:
        model.build()
        doc = model.doc
        numbers = {}
        for holes in (1, 2, 3):
            model.set("holes", holes)
            numbers[holes] = inner_number(doc.getObject("Drilled").Shape, T0)
        check(f"fixture: the inner bend's edge number moves with the hole count (holes 1, 2, 3 -> {numbers})",
              len(set(numbers.values())) == 3 and None not in numbers.values())
        model.set("holes", N0)
        model.must("CAD.FILLET", base="Drilled", radius=mm(R), edges=[numbers[N0]], name="ByNumber")
        model.set("holes", 3)
        by_number = doc.getObject("ByNumber")
        # Not a check: the element map (Part::FilletBase EdgeLinks) may carry a number-made fillet along here; the
        # fault is that a client has no number to give before the model exists, and no rule to keep.
        print(f"[INFO] a fillet made by number (Edge{numbers[N0]}) after PARAM.SET holes=3: Edges "
              f"{[e[0] for e in by_number.Edges]}, on the bend {on_bend(by_number, T0)}", flush=True)
    finally:
        FoamApp.closeDocument(model.doc.Name)


def follows():
    model = Model("Bug2516Select")
    name = model.doc.Name
    try:
        model.build()
        doc = model.doc
        made = model.run("CAD.FILLET", base="Drilled", radius=mm(R), select=INNER, name="Bend")
        bend = doc.getObject("Bend")
        start = inner_number(doc.getObject("Drilled").Shape, T0)
        check(f"CAD.FILLET select={INNER} commits ({made.status.value}: {made.message}) and rounds the inner bend "
              f"(Edges {[e[0] for e in bend.Edges] if bend else None}, inner bend is Edge{start})",
              made.succeeded and bend is not None and [e[0] for e in bend.Edges] == [start] and on_bend(bend, T0))
        for name, value in (("holes", 3), ("thickness", 6), ("holes", 1), ("thickness", 3), ("holes", 2)):
            t = doc.getObject("Foot").Height.Value
            undo_before = doc.UndoCount
            result = model.set(name, value)
            t = doc.getObject("Foot").Height.Value
            bend = doc.getObject("Bend")
            volume, expected = bend.Shape.Volume, fresh_volume(doc, t)
            number = inner_number(doc.getObject("Drilled").Shape, t)
            check(f"PARAM.SET {name}={value} ({result.status.value}): Bend on Edge{[e[0] for e in bend.Edges]}, "
                  f"inner bend is Edge{number}; round at x = z = t + R ({on_bend(bend, t)}); valid "
                  f"{bend.Shape.isValid()}; volume {volume:.6f} vs fresh fillet {expected:.6f}; undo steps "
                  f"+{doc.UndoCount - undo_before}",
                  result.succeeded and [e[0] for e in bend.Edges] == [number] and on_bend(bend, t)
                  and bend.Shape.isValid() and abs(volume - expected) <= 1e-9 * expected
                  and doc.UndoCount - undo_before == 1)
        # CAD.FEATURE.SET on an operand: the select fillet follows through the CAD recompute path too.
        model.must("PARAM.SET", parameter="holes", value=3, rebuild=True)
        x = doc.getObject("Leg").Length.Value
        edited = model.run("CAD.FEATURE.SET", object="Foot", property="Height", value=mm(5))
        bend = doc.getObject("Bend")
        number = inner_number(doc.getObject("Drilled").Shape, x, 5.0)
        check(f"CAD.FEATURE.SET Foot.Height=5 ({edited.status.value}: {edited.message[:160]}): Bend on "
              f"Edge{[e[0] for e in bend.Edges]}, inner bend Edge{number}, round on the bend {on_bend(bend, x, 5.0)}",
              edited.succeeded and number is not None and [e[0] for e in bend.Edges] == [number]
              and on_bend(bend, x, 5.0))
        model.must("CAD.FEATURE.SET", object="Foot", property="Height", value=mm(3))

        # A rule that no longer matches its number of edges refuses the rebuild.
        holes_now = doc.getObject("FootHoles").NumberX
        tops = {"curve": "circle", "normals": ["+z"], "radius": mm(3)}
        made = model.run("CAD.CHAMFER", base="Drilled", distance=mm(0.5), select=tops, name="HoleChamfer")
        chamfer = doc.getObject("HoleChamfer")
        check(f"CAD.CHAMFER select={{circle, normals +z, radius 3}} commits ({made.status.value}: {made.message}) "
              f"on the {holes_now} foot hole top edges (Edges {[e[0] for e in chamfer.Edges] if chamfer else None})",
              made.succeeded and chamfer is not None and len(chamfer.Edges) == holes_now)
        head, volume = model.graph.head, doc.getObject("HoleChamfer").Shape.Volume
        refused = model.set("holes", 1)
        check(f"PARAM.SET holes=1 with a rule that matched {holes_now} edges is refused ({refused.status.value}: "
              f"{refused.message[:260]}) and the model is unchanged (holes {doc.getObject('FootHoles').NumberX}, "
              f"head kept {model.graph.head == head})",
              not refused.succeeded and "matches 1 edges" in (refused.message or "")
              and doc.getObject("FootHoles").NumberX == holes_now and model.graph.head == head
              and abs(doc.getObject("HoleChamfer").Shape.Volume - volume) <= 1e-9 * volume)

        # Save and reopen keep the rules.
        path = os.path.join(tempfile.mkdtemp(prefix="bug2516_"), "bracket.FCStd")
        doc.saveAs(path)
        from foamcad.cad import edge_select

        rules = edge_select.stored(doc.getObject("Bend"))
        FoamApp.closeDocument(doc.Name)
        reopened = FoamApp.openDocument(path)
        try:
            kept = edge_select.stored(reopened.getObject("Bend"))
            changed, problems = edge_select.follow(reopened, edge_select.selected(reopened))
            check(f"save / reopen keeps the rules of Bend ({kept == rules}) and they resolve to the same edges "
                  f"(changed {changed}, problems {problems})", kept == rules and not changed and not problems)
        finally:
            FoamApp.closeDocument(reopened.Name)
    finally:
        if name in FoamApp.listDocuments():
            FoamApp.closeDocument(name)


def refusals_and_chamfer():
    model = Model("Bug2516Refuse")
    try:
        model.build()
        doc = model.doc
        both = model.run("CAD.FILLET", base="Drilled", radius=mm(R), select=INNER, edges=[1], name="Both")
        check(f"select with edges is refused ({both.status.value}: {both.message[:140]})",
              not both.succeeded and "not both" in (both.message or ""))
        wrong = model.run("CAD.FILLET", base="Drilled", radius=mm(1), name="Wrong",
                          select={"curve": "line", "direction": "Y", "count": 1})
        check(f"a rule with count 1 that matches several edges is refused ({wrong.status.value}: "
              f"{wrong.message[:200]})", not wrong.succeeded and "where 1 is expected" in (wrong.message or ""))
        unknown = model.run("CAD.FILLET", base="Drilled", radius=mm(1), name="Unknown", select={"colour": "red"})
        check(f"an unknown rule key is refused ({unknown.status.value}: {unknown.message[:160]})",
              not unknown.succeeded)
        check("no object was left by the refusals", all(doc.getObject(n) is None for n in ("Both", "Wrong", "Unknown")))
        count = model.run("PARAM.BIND.PROPERTY", parameter="thickness", object="FootHoles", property="NumberX")
        check(f"a length parameter bound to the pattern count is refused in words ({count.status.value}: "
              f"{count.message[:160]}); NumberX stays {doc.getObject('FootHoles').NumberX}",
              not count.succeeded and "type 'integer'" in (count.message or "")
              and doc.getObject("FootHoles").NumberX == N0)
        outer = {"curve": "line", "direction": "Y", "convexity": "convex", "extreme": [-1, 0, -1]}
        made = model.run("CAD.CHAMFER", base="Drilled", distance=mm(2), select=outer, name="Corner")
        corner = doc.getObject("Corner")
        number = corner.Edges[0][0] if corner is not None and corner.Edges else None
        box = doc.getObject("Drilled").Shape.Edges[number - 1].BoundBox if number else None
        check(f"CAD.CHAMFER select (convex Y line farthest toward -x -z) commits ({made.status.value}) on the outer "
              f"bend corner (Edge{number} at x {box.XMin if box else None}, z {box.ZMin if box else None})",
              made.succeeded and box is not None and abs(box.XMax) < 1e-6 and abs(box.ZMax) < 1e-6)
        model.set("thickness", 6)
        corner = doc.getObject("Corner")
        box = doc.getObject("Drilled").Shape.Edges[corner.Edges[0][0] - 1].BoundBox
        check(f"after PARAM.SET thickness=6 the chamfer is still on the outer corner (x {box.XMax:.3f}, z "
              f"{box.ZMax:.3f}; valid {corner.Shape.isValid()})",
              abs(box.XMax) < 1e-6 and abs(box.ZMax) < 1e-6 and corner.Shape.isValid())
    finally:
        FoamApp.closeDocument(model.doc.Name)


def partdesign_dressup():
    """A base inside a PartDesign Body gets a PartDesign::Fillet; its rules follow the Body's rebuilt tip."""
    model = Model("Bug2516Body")
    try:
        doc = model.doc
        body = doc.addObject("PartDesign::Body", "Body")
        long_box = body.newObject("PartDesign::AdditiveBox", "LongBox")
        long_box.Length, long_box.Width, long_box.Height = 40, 30, 10
        step_box = body.newObject("PartDesign::AdditiveBox", "StepBox")
        step_box.Length, step_box.Width, step_box.Height = 30, 30, 5
        step_box.Placement = FoamApp.Placement(FoamApp.Vector(20, 0, 0), FoamApp.Rotation())
        doc.recompute()
        check(f"fixture: the step box reaches x = 50 (body x max {body.Shape.BoundBox.XMax:.3f})",
              abs(body.Shape.BoundBox.XMax - 50) < 1e-6)
        model.must("PARAM.REGISTER", name="reach", dimension="length", value=mm(40), unit="mm")
        model.must("PARAM.BIND.PROPERTY", parameter="reach", object="LongBox", property="Length")
        corner = {"curve": "line", "direction": "Z", "extreme": [1, 1, 0]}

        def picked():
            fillet = doc.getObject("BodyRound")
            base, subs = fillet.Base
            edge = base.Shape.getElement(subs[0])
            return fillet, len(subs), edge.BoundBox

        made = model.run("CAD.FILLET", base="Body", radius=mm(1), select=corner, name="BodyRound")
        fillet, count, box = picked()
        check(f"CAD.FILLET select on a Body tip makes a {fillet.TypeId} ({made.status.value}) on the far corner "
              f"(x {box.XMax:.3f}, y {box.YMax:.3f}, {count} edge)",
              made.succeeded and fillet.TypeId == "PartDesign::Fillet" and count == 1
              and abs(box.XMax - 50) < 1e-6 and abs(box.YMax - 30) < 1e-6)
        result = model.run("PARAM.SET", parameter="reach", value=mm(60), rebuild=True)
        fillet, count, box = picked()
        check(f"PARAM.SET reach=60 ({result.status.value}): the rule now picks the long box's corner "
              f"(x {box.XMax:.3f}, y {box.YMax:.3f}; body valid {body.Shape.isValid()}, tip {body.Tip.Name})",
              result.succeeded and count == 1 and abs(box.XMax - 60) < 1e-6 and abs(box.YMax - 30) < 1e-6
              and body.Shape.isValid() and body.Tip is fillet)
    finally:
        FoamApp.closeDocument(model.doc.Name)


for step in (fixture, follows, refusals_and_chamfer, partdesign_dressup):
    try:
        step()
    except Exception as exc:  # noqa: BLE001 - a crashed step is a failure, never a skip
        check(f"{step.__name__} raised {type(exc).__name__}: {exc}", False)
print(f"bug2516_fillet_select_native_check: {passed} passed, {failed} failed", flush=True)
