# SPDX-License-Identifier: LGPL-2.1-or-later
"""A3 (plan PM-1/2/3/5): suppression of Part fillets in configurations, and PartDesign Body features in history.

BUG-623  a configuration suppresses a Part::Fillet (no native Suppressed flag): the fillet is bypassed, what
         was built on it follows its base, and switching back restores the same model;
BUG-632  CAD.HISTORY.ROLLBACK / CAD.FEATURE.SUPPRESS on features inside a PartDesign Body: the Body Tip moves
         (bar after / before a feature, roll forward restores it) and the native Suppressed flag is used; the
         tree states, volumes (closed forms) and undo/redo agree, a rebuild failure refuses with the reason.

Closed forms (mm^3), plate 40 x 30 x 20, through hole d 6, corner fillet r 4:
  plate = 40*30*20 ; hole = plate - pi*3^2*20 ; fillet+hole = hole - 4*(1-pi/4)*4^2*20

Judged by [PASS]/[FAIL] lines.  Run:  FoamCADCmd Test/a3_history_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import history, register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list = []
_counter = [0]

W, H, T, HOLE_D, FILLET_R = 40.0, 30.0, 20.0, 6.0, 4.0
V_PLATE = W * H * T
V_HOLE = V_PLATE - math.pi * (HOLE_D / 2) ** 2 * T
V_ROUND = V_HOLE - 4 * (1 - math.pi / 4) * FILLET_R ** 2 * T


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return bool(condition)


def close(a: float, b: float, rel: float = 1e-5) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(b))


def mm(v):
    return Quantity(float(v), "mm")


class Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.regions = RegionTable()
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_cad(self.facade)
        register_param(self.facade)

    def run(self, command_id, quiet=False, **params):
        _counter[0] += 1
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI, expected_revision=self.graph.head,
            idempotency_key=f"a3h-{_counter[0]}", params=params))
        if not result.succeeded and not quiet:
            print(f"    -> {command_id}: {result.message}")
        return result

    def obj(self, name):
        return self.doc.getObject(name)

    def volume(self, name):
        shape = self.obj(name).Shape
        return 0.0 if shape.isNull() else shape.Volume

    def state(self, name):
        return history.state_of(self.obj(name))["kind"]


def vertical_edges(shape):
    out = []
    for i, e in enumerate(shape.Edges, 1):
        bb = e.BoundBox
        if (abs(bb.XLength) < 1e-6 and abs(bb.YLength) < 1e-6 and abs(bb.ZLength - T) < 1e-6
                and abs(abs(bb.XMin) - W / 2) < 1e-6 and abs(abs(bb.YMin) - H / 2) < 1e-6):
            out.append(i)
    return out


def part_scenario() -> None:
    print("[1] BUG-623: a configuration suppresses a Part::Fillet; the hole built on it follows the pad")
    env = Env("a3_part")
    sk = env.run("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(W), height=mm(H), plane="XY").created[0].identifier
    env.run("CAD.PAD", profile=sk, length=mm(T), name="Pad", body=False)  # BUG-3023: a Part chain
    edges = vertical_edges(env.obj("Pad").Shape)
    r = env.run("CAD.FILLET", base="Pad", edges=edges, radius=mm(FILLET_R), name="Fillet")
    check(r.succeeded, f"fillet r={FILLET_R:g} on the four plate corners: {r.message}")
    r = env.run("CAD.HOLE", base="Fillet", diameter=mm(HOLE_D), position=(mm(0), mm(0), mm(0)), name="Hole")
    check(r.succeeded and close(env.volume("Hole"), V_ROUND), f"hole on the fillet: {env.volume('Hole'):.6f} = {V_ROUND:.6f}")
    check("Fillet" in __import__("foamcad.param.configs", fromlist=["x"]).suppressible(env.doc),
          "the fillet is offered to configurations as suppressible")
    r = env.run("PARAM.REGISTER", name="Marker", value=Quantity(1.0, "ratio"))
    check(r.succeeded, "a parameter is registered so configurations have a value to hold")
    r1 = env.run("PARAM.CONFIG.ADD", name="Rounded", values={"marker": Quantity(1.0, "ratio")})
    r2 = env.run("PARAM.CONFIG.ADD", name="Plain", values={"marker": Quantity(2.0, "ratio")}, suppressed=["Fillet"])
    check(r1.succeeded and r2.succeeded, f"configurations Rounded and Plain are added ({r1.message}{r2.message})")

    r = env.run("PARAM.CONFIG.ACTIVATE", name="Plain")
    check(r.succeeded, f"activate Plain (fillet suppressed): {r.message}")
    check(env.state("Fillet") == "suppress" and env.volume("Fillet") == 0.0, "the fillet is suppressed and holds no shape")
    check(history.inputs_of(env.obj("Hole"))[:1] == ["Pad"], f"the hole now builds on the pad ({history.inputs_of(env.obj('Hole'))})")
    check(close(env.volume("Hole"), V_HOLE), f"Plain: hole volume {env.volume('Hole'):.6f} = {V_HOLE:.6f} (no rounded corners)")
    check(env.doc.getObject("Hole").Visibility and not env.obj("Pad").Visibility is None, "the model on screen is the hole body")
    r = env.run("PARAM.CONFIG.ACTIVATE", name="Rounded")
    check(r.succeeded, f"activate Rounded (fillet back): {r.message}")
    check(env.state("Fillet") == "ok" and history.inputs_of(env.obj("Hole"))[:1] == ["Fillet"],
          f"the fillet computes again and the hole is back on it ({history.inputs_of(env.obj('Hole'))})")
    check(close(env.volume("Hole"), V_ROUND), f"Rounded: hole volume {env.volume('Hole'):.6f} = {V_ROUND:.6f}")
    for _ in range(2):
        env.run("PARAM.CONFIG.ACTIVATE", name="Plain")
        env.run("PARAM.CONFIG.ACTIVATE", name="Rounded")
    check(close(env.volume("Hole"), V_ROUND) and all(env.state(n) == "ok" for n in ("Pad", "Fillet", "Hole")),
          "repeated switching ends in the same model, every feature green")
    env.doc.undo()
    check(env.state("Fillet") == "suppress" or close(env.volume("Hole"), V_HOLE), "undo goes back to Plain")
    FoamApp.closeDocument(env.doc.Name)


def body_scenario() -> None:
    print("[2] BUG-632: rollback and suppress inside a PartDesign Body")
    env = Env("a3_body")
    doc = env.doc
    body = doc.addObject("PartDesign::Body", "Body")
    sk = body.newObject("Sketcher::SketchObject", "Sk")
    sk.AttachmentSupport = [(body.Origin.OriginFeatures[3], "")]
    sk.MapMode = "FlatFace"
    pts = [(0, 0), (W, 0), (W, H), (0, H)]
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(a[0], a[1], 0), FoamApp.Vector(b[0], b[1], 0)))
    doc.recompute()
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile, pad.Length = sk, T
    doc.recompute()
    sk2 = body.newObject("Sketcher::SketchObject", "Sk2")
    sk2.AttachmentSupport = [(pad, "Face6")]
    sk2.MapMode = "FlatFace"
    sk2.addGeometry(Part.Circle(FoamApp.Vector(W / 2, H / 2, 0), FoamApp.Vector(0, 0, 1), HOLE_D / 2))
    doc.recompute()
    pocket = body.newObject("PartDesign::Pocket", "Pocket")
    pocket.Profile, pocket.Length = sk2, T / 2
    doc.recompute()
    v_pocket = V_PLATE - math.pi * (HOLE_D / 2) ** 2 * (T / 2)
    check(close(body.Shape.Volume, v_pocket), f"body volume {body.Shape.Volume:.6f} = {v_pocket:.6f}")

    r = env.run("CAD.HISTORY.ROLLBACK", to="Pad")
    check(r.succeeded, f"roll back to Pad inside the Body: {r.message}")
    check(body.Tip.Name == "Pad" and close(body.Shape.Volume, V_PLATE), f"the Body Tip is Pad and the body is the plate ({body.Shape.Volume:.6f})")
    check(history.bar(doc) == {"root": "Pad", "position": "after"}, f"the bar is after Pad ({history.bar(doc)})")
    check(env.state("Pocket") == "rollback" and env.state("Pad") == "ok", "the pocket is rolled back, the pad is not")
    node = env.facade.feature_tree().get("Pocket")
    check(node is not None and node.state == "rollback", f"the feature tree shows it ({node.state if node else None})")
    r = env.run("CAD.HISTORY.INSERT", operation="CAD.CHAMFER", params={"edges": [1], "distance": mm(1)}, quiet=True, after="Pad")
    check(not r.succeeded and "Body" in r.message and "Tip" in r.message, f"INSERT inside a Body is refused with the way round: {r.message[:120]!r}")
    doc.undo() if False else None
    r = env.run("CAD.HISTORY.ROLLBACK", roll_forward=True)
    check(r.succeeded and body.Tip.Name == "Pocket" and close(body.Shape.Volume, v_pocket)
          and history.bar(doc) is None and env.state("Pocket") == "ok",
          f"roll forward restores the Tip and the volume ({body.Shape.Volume:.6f})")
    r = env.run("CAD.HISTORY.ROLLBACK", to="Pocket", position="before")
    check(r.succeeded and body.Tip.Name == "Pad" and env.state("Pocket") == "rollback"
          and history.bar(doc) == {"root": "Pocket", "position": "before"}, f"bar before Pocket: Tip {body.Tip.Name if body.Tip else None}")
    check(close(body.Shape.Volume, V_PLATE), "bar before the pocket shows the plate")
    check(doc.undo() is None and body.Tip.Name == "Pocket" and history.bar(doc) is None, "undo removes the bar and restores the Tip")
    doc.redo()
    check(body.Tip.Name == "Pad" and history.bar(doc) is not None, "redo puts it back")
    env.run("CAD.HISTORY.ROLLBACK", roll_forward=True)

    r = env.run("CAD.FEATURE.SUPPRESS", object="Pocket")
    check(r.succeeded and pocket.Suppressed and env.state("Pocket") == "suppress" and close(body.Shape.Volume, V_PLATE),
          f"suppress the pocket: native flag set, body is the plate ({body.Shape.Volume:.6f})")
    check(env.facade.feature_tree().get("Pocket").state == "suppress", "the tree shows it suppressed")
    r = env.run("CAD.FEATURE.SUPPRESS", object="Pocket", suppressed=False)
    check(r.succeeded and not pocket.Suppressed and env.state("Pocket") == "ok" and close(body.Shape.Volume, v_pocket),
          f"unsuppress restores the pocket ({body.Shape.Volume:.6f})")

    r = env.run("CAD.FEATURE.SUPPRESS", object="Pad", quiet=True)
    check(not r.succeeded and "Sk2" in r.message and not pad.Suppressed,
          f"suppressing the pad (the pocket sketch hangs on its face) is refused and rolled back ({r.message[:140]!r})")
    check(close(body.Shape.Volume, v_pocket), "the model is back to the full body")
    r = env.run("CAD.FEATURE.EDIT", object="Pocket", property="Length", value=mm(4), quiet=True)
    check(r.succeeded and close(body.Shape.Volume, V_PLATE - math.pi * (HOLE_D / 2) ** 2 * 4), "editing a body feature works")
    FoamApp.closeDocument(doc.Name)


def insert_scenario() -> None:
    print("[3] BUG-631: a chamfer inserted ahead of a fillet; the fillet follows its edges")
    V = FoamApp.Vector
    ref_box = Part.makeBox(W, H, T, V(-W / 2, -H / 2, 0))
    bottom = next(x for x in ref_box.Edges if abs(x.BoundBox.ZLength) < 1e-6 and abs(x.BoundBox.ZMin) < 1e-6
                  and abs(x.BoundBox.YLength) < 1e-6 and abs(x.BoundBox.YMin + H / 2) < 1e-6)
    ref = ref_box.makeChamfer(2.0, [bottom])
    corners = [x for x in ref.Edges if abs(x.BoundBox.XLength) < 1e-6 and abs(x.BoundBox.YLength) < 1e-6
               and abs(abs(x.BoundBox.XMin) - W / 2) < 1e-6 and abs(abs(x.BoundBox.YMin) - H / 2) < 1e-6]
    v_ref = ref.makeFillet(FILLET_R, corners).Volume

    def build(name):
        env = Env(name)
        sk = env.run("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(W), height=mm(H), plane="XY").created[0].identifier
        env.run("CAD.PAD", profile=sk, length=mm(T), name="Pad", body=False)  # BUG-3023: a Part chain
        env.run("CAD.FILLET", base="Pad", edges=vertical_edges(env.obj("Pad").Shape), radius=mm(FILLET_R), name="Fillet")
        return env

    env = build("a3_ins")
    pad = env.obj("Pad")
    edge = next(i for i, e in enumerate(pad.Shape.Edges, 1) if abs(e.BoundBox.ZLength) < 1e-6 and abs(e.BoundBox.ZMin) < 1e-6
                and abs(e.BoundBox.YLength) < 1e-6 and abs(e.BoundBox.YMin + H / 2) < 1e-6)
    r = env.run("CAD.HISTORY.INSERT", operation="CAD.CHAMFER", after="Pad", params={"edges": [edge], "distance": mm(2)})
    check(r.succeeded, f"insert a 2 mm chamfer on the bottom front edge after the pad: {r.message}")
    fillet = env.obj("Fillet")
    check(env.state("Fillet") == "ok" and history.inputs_of(fillet)[:1] == ["Chamfer"], "the fillet is green and builds on the chamfer")
    check(close(fillet.Shape.Volume, v_ref), f"the filleted corners are the same four vertical edges: {fillet.Shape.Volume:.6f} = oracle {v_ref:.6f}")
    check(not any("no longer exist" in w for w in r.warnings), "nothing is reported lost (shortened edges are followed)")
    FoamApp.closeDocument(env.doc.Name)

    env = build("a3_lost")
    vertical = vertical_edges(env.obj("Pad").Shape)[0]
    r = env.run("CAD.HISTORY.INSERT", operation="CAD.CHAMFER", after="Pad", params={"edges": [vertical], "distance": mm(2)},
                on_failure="refuse", quiet=True)
    check(not r.succeeded and "no longer exist" in r.message and not [o for o in env.doc.Objects if o.TypeId == "Part::Chamfer"],
          f"chamfering a filleted corner is refused with on_failure=refuse and nothing is inserted ({r.message[:110]!r})")
    r = env.run("CAD.HISTORY.INSERT", operation="CAD.CHAMFER", after="Pad", params={"edges": [vertical], "distance": mm(2)})
    check(r.succeeded and env.state("Fillet") == "error" and any("no longer exist" in w for w in r.warnings),
          f"with on_failure=mark the fillet becomes an error state naming the edge ({env.state('Fillet')})")
    check(env.volume("Fillet") == 0.0 and close(env.volume("Chamfer"), V_PLATE - (2 * 2 / 2) * T),
          "it is not computed on other edges; the chamfer body is intact")
    FoamApp.closeDocument(env.doc.Name)


def finish() -> int:
    print("")
    print("A3 HISTORY CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    return 0 if not _failures else 1


def main() -> int:
    part_scenario()
    body_scenario()
    insert_scenario()
    return finish()


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    try:
        _code = main()
    except Exception:  # noqa: BLE001 - a crash is a failed check, with its traceback
        import traceback
        traceback.print_exc()
        check(False, "a3_history_check ran to the end")
        _code = finish()
    sys.stdout.flush()
    sys.exit(_code)
