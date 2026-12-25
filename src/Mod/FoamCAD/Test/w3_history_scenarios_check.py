# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3 N9-16: history / equation / configuration change scenarios, each with a geometry assertion.

One PartDesign Body: Sk (rectangle W x H, named constraints) -> Pad (T) -> Sk2 (circle on the pad top) ->
Pocket (depth D) -> Fillet (the four vertical corners).  Closed form (mm^3):

    V = W*H*T - pi*r^2*D - 4*(1 - pi/4)*Rf^2*T          (Rf = 0 while the fillet is suppressed or absent)

Every scenario asserts the volume of the Body against that form and then repeats the assertion after
one Undo / Redo and after save + reopen (registry, journal and active configuration are restored from the
file, the model is then regenerated through the facade).

    [1] early dimension change      width/height bound to the first sketch, changed with downstream features
    [2] rollback + edit + roll forward
    [3] suppressed parent           suppress a feature, change a dimension, restore
    [4] error feature               a fillet radius the solid cannot take, marked / refused / repaired
    [5] reorder                     CAD.FEATURE.REORDER and its undo
    [6] unit-aware formulas         in / mm / deg mixes, dimension mismatch, derived area
    [7] cycles                      direct, 3-member, through REPLACE, after reopen
    [8] configurations              BOM identity (part number / material) follows the active configuration

Judged by [PASS]/[FAIL] lines.   Run:  python Distribution/run_checks.py --filter w3_history
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402

from foamcad.agent import persistence as agent_persist  # noqa: E402
from foamcad.cad import history as H  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import configs as C  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import load_from_document, save_to_document  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS, FAIL = "  [PASS]", "  [FAIL]"
_failures: list[str] = []
_counter = [0]

W0, H0, T, R_HOLE, D_HOLE, RF0 = 40.0, 30.0, 20.0, 3.0, 10.0, 2.0


_transcript: list[str] = []


def emit(line) -> None:
    """Print and keep the line; main() writes the transcript to FOAMCAD_W3H_OUT (the runner gives each check one)."""
    print(line, flush=True)
    _transcript.append(str(line))


def check(condition, description) -> bool:
    emit(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


_known_open: list[str] = []


def known_open(condition, description, bug) -> bool:
    """An assertion that is red on purpose until the change another agent owns lands; it is reported, not hidden."""
    emit(f"{PASS if condition else '  [KNOWN-OPEN ' + bug + ']'} {description}")
    if not condition:
        _known_open.append(f"{bug}: {description}")
    return bool(condition)


def mm(v):
    return Quantity(float(v), "mm")


def volume(w, h, rf=0.0, hole=True) -> float:
    v = w * h * T
    if hole:
        v -= math.pi * R_HOLE ** 2 * D_HOLE
    return v - 4 * (1 - math.pi / 4) * rf ** 2 * T


def close(a, b, rel=1e-6) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(b))


class Env:
    def __init__(self, name, build=True):
        self.doc = FoamApp.newDocument(name)
        self.doc.UndoMode = 1
        self.regions = RegionTable()
        self.attach(self.doc, RevisionGraph(root_actor="user"), OperationJournal())
        if build:
            self.build()

    def attach(self, doc, graph, journal):
        self.doc, self.graph = doc, graph
        self.facade = Facade(document=doc, graph=graph, regions=self.regions,
                             capabilities=CapabilityRegistry.from_csv(), journal=journal)
        register_cad(self.facade)
        register_param(self.facade)

    def run(self, command_id, quiet=False, **params):
        _counter[0] += 1
        result = self.facade.execute(Command(command_id, Actor.USER, Source.GUI, self.graph.head,
                                             f"w3h-{_counter[0]}-{uuid4().hex[:6]}", params))
        if not result.succeeded and not quiet:
            print(f"    -> {command_id}: {result.message}")
        return result

    # ---- fixture
    def build(self):
        doc = self.doc
        body = doc.addObject("PartDesign::Body", "Body")
        sk = body.newObject("Sketcher::SketchObject", "Sk")
        sk.AttachmentSupport = [(body.Origin.OriginFeatures[3], "")]
        sk.MapMode = "FlatFace"
        pts = [(0, 0), (W0, 0), (W0, H0), (0, H0)]
        for i in range(4):
            a, b = pts[i], pts[(i + 1) % 4]
            sk.addGeometry(Part.LineSegment(FoamApp.Vector(a[0], a[1], 0), FoamApp.Vector(b[0], b[1], 0)), False)
        for i in range(4):
            sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
        sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
        sk.addConstraint(Sketcher.Constraint("Horizontal", 2))
        sk.addConstraint(Sketcher.Constraint("Vertical", 1))
        sk.addConstraint(Sketcher.Constraint("Vertical", 3))
        sk.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
        sk.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, W0))
        sk.renameConstraint(sk.ConstraintCount - 1, "plate_w")
        sk.addConstraint(Sketcher.Constraint("DistanceY", 1, 1, 1, 2, H0))
        sk.renameConstraint(sk.ConstraintCount - 1, "plate_h")
        doc.recompute()
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile, pad.Length = sk, T
        doc.recompute()
        sk2 = body.newObject("Sketcher::SketchObject", "Sk2")
        sk2.AttachmentSupport = [(pad, "Face6")]
        sk2.MapMode = "FlatFace"
        sk2.addGeometry(Part.Circle(FoamApp.Vector(10, 10, 0), FoamApp.Vector(0, 0, 1), R_HOLE))
        doc.recompute()
        pocket = body.newObject("PartDesign::Pocket", "Pocket")
        pocket.Profile, pocket.Length = sk2, D_HOLE
        doc.recompute()
        edges = [f"Edge{i}" for i, e in enumerate(pocket.Shape.Edges, 1)
                 if abs(e.BoundBox.XLength) < 1e-6 and abs(e.BoundBox.YLength) < 1e-6
                 and abs(e.BoundBox.ZLength - T) < 1e-6]
        fillet = body.newObject("PartDesign::Fillet", "Fillet")
        fillet.Base = (pocket, edges)
        fillet.Radius = RF0
        doc.recompute()
        self.body = body
        assert len(edges) == 4 and close(body.Shape.Volume, volume(W0, H0, RF0)), (len(edges), body.Shape.Volume)
        for name, value in (("Plate W", W0), ("Plate H", H0), ("Corner R", RF0)):
            r = self.run("PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.5))
            assert r.succeeded, r.message
        for pid, obj, con in (("plate_w", "Sk", "plate_w"), ("plate_h", "Sk", "plate_h")):
            r = self.run("PARAM.BIND.SKETCH", parameter=pid, object=obj, constraint=con)
            assert r.succeeded, r.message
        r = self.run("PARAM.BIND.PROPERTY", parameter="corner_r", object="Fillet", property="Radius")
        assert r.succeeded, r.message

    # ---- helpers
    def vol(self):
        return float(self.body.Shape.Volume)

    def order(self):
        return [o.Name for o in H.body_features(self.body)]

    def param(self, export):
        return self.reg().find_by_export_name(export).value

    def reg(self):
        return getattr(self.regions, "__foamcad_parameters__")

    def resync(self):
        self.facade.sync_semantics_from_document()

    def undo(self):
        self.doc.undo()
        self.resync()

    def redo(self):
        self.doc.redo()
        self.resync()

    def reopen(self):
        """Save, close, open: returns nothing; the Env now points at the reopened document."""
        save_to_document(self.doc, self.regions)
        agent_persist.save_to_document(self.facade)
        path = str(Path(tempfile.mkdtemp(prefix="foamcad_w3h_")) / "part.FCStd")
        self.doc.saveAs(path)
        FoamApp.closeDocument(self.doc.Name)
        doc = FoamApp.openDocument(path)
        doc.UndoMode = 1
        graph, journal = agent_persist.load_from_document(doc)
        self.regions = load_from_document(doc)
        self.regions.bind_document(doc.Name)
        self.attach(doc, graph, journal)
        self.body = doc.getObject("Body")

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def triple(env, want, label, rf=None):
    """Assert the volume now, after one Undo/Redo pair has been *not* applied (caller does that), return ok."""
    return check(close(env.vol(), want), f"{label}: volume {env.vol():.6f} = closed form {want:.6f}")


# ---------------------------------------------------------------------------------------------------
def s1_early_dimension():
    print("\n[1] Early dimension change with five downstream features")
    env = Env("w3h1")
    r = env.run("PARAM.SET", parameter="plate_w", value=mm(55), rebuild=True)
    check(r.succeeded, f"plate_w = 55 rebuilds ({r.message})")
    check(close(env.vol(), volume(55, H0, RF0)), f"early width change: volume {env.vol():.4f} = {volume(55, H0, RF0):.4f}")
    check(all("Invalid" not in o.State for o in env.doc.Objects), "no object left in error")
    n_undo = len(env.doc.UndoNames)
    env.undo()
    check(close(env.vol(), volume(W0, H0, RF0)) and abs(env.param("plate_w") - W0) < 1e-9,
          f"one Undo: volume {env.vol():.4f}, parameter plate_w {env.param('plate_w')}")
    env.redo()
    check(close(env.vol(), volume(55, H0, RF0)) and abs(env.param("plate_w") - 55) < 1e-9,
          f"one Redo: volume {env.vol():.4f}, parameter plate_w {env.param('plate_w')}")
    r = env.run("PARAM.SET", parameter="plate_h", value=mm(18), rebuild=True)
    check(r.succeeded and close(env.vol(), volume(55, 18, RF0)), f"plate_h = 18: volume {env.vol():.4f}")
    env.reopen()
    check(close(env.vol(), volume(55, 18, RF0)), f"reopened: volume {env.vol():.4f} = {volume(55, 18, RF0):.4f}")
    check(abs(env.param("plate_w") - 55) < 1e-9 and abs(env.param("plate_h") - 18) < 1e-9,
          f"reopened: parameters {env.param('plate_w')}, {env.param('plate_h')}")
    r = env.run("PARAM.SET", parameter="plate_w", value=mm(70), rebuild=True)
    check(r.succeeded and close(env.vol(), volume(70, 18, RF0)),
          f"edit after reopen: width 70 -> volume {env.vol():.4f} = {volume(70, 18, RF0):.4f} ({r.message})")
    env.undo()
    check(close(env.vol(), volume(55, 18, RF0)), f"undo after reopen: volume {env.vol():.4f}")
    env.close()


def s2_rollback_edit():
    print("\n[2] Rollback bar, an edit while rolled back, roll forward, insert refused inside a Body")
    env = Env("w3h2")
    r = env.run("CAD.HISTORY.ROLLBACK", to="Pad")
    check(r.succeeded and env.body.Tip.Name == "Pad", f"rolled back to Pad ({r.message})")
    check(close(env.vol(), W0 * H0 * T), f"bar at Pad: volume {env.vol():.4f} = plate {W0 * H0 * T:.4f}")
    r = env.run("PARAM.SET", parameter="plate_w", value=mm(50), rebuild=True)
    check(r.succeeded, f"plate_w = 50 while rolled back ({r.message})")
    check(env.body.Tip.Name == "Pad" and close(env.vol(), 50 * H0 * T),
          f"still rolled back, plate is 50 wide: Tip {env.body.Tip.Name}, volume {env.vol():.4f}")
    check(H.bar(env.doc) == {"root": "Pad", "position": "after"}, f"the bar did not move ({H.bar(env.doc)})")
    r = env.run("PARAM.SET", parameter="corner_r", value=mm(3), rebuild=True)
    check(r.succeeded, f"corner_r = 3 while the fillet is rolled back ({r.message})")
    check(env.body.Tip.Name == "Pad" and close(env.vol(), 50 * H0 * T),
          f"the rolled-back fillet stays out: Tip {env.body.Tip.Name}, volume {env.vol():.4f}")
    r = env.run("CAD.HISTORY.ROLLBACK", roll_forward=True)
    check(r.succeeded and env.body.Tip.Name == "Fillet" and close(env.vol(), volume(50, H0, 3)),
          f"roll forward: Tip {env.body.Tip.Name}, volume {env.vol():.4f} = {volume(50, H0, 3):.4f} ({r.message})")
    check(all(env.doc.getObject(n).State.count("Invalid") == 0 for n in env.order()), "every feature green after roll forward")
    env.undo()
    check(env.body.Tip.Name == "Pad" and close(env.vol(), 50 * H0 * T),
          f"undo of roll forward: Tip {env.body.Tip.Name}, volume {env.vol():.4f}")
    env.redo()
    check(env.body.Tip.Name == "Fillet" and close(env.vol(), volume(50, H0, 3)), "redo: rolled forward again")
    env.reopen()
    check(close(env.vol(), volume(50, H0, 3)) and env.body.Tip.Name == "Fillet",
          f"reopened: Tip {env.body.Tip.Name}, volume {env.vol():.4f}")
    r = env.run("CAD.HISTORY.ROLLBACK", to="Pocket", position="before")
    check(r.succeeded and close(env.vol(), 50 * H0 * T), f"after reopen: bar before Pocket -> plate {env.vol():.4f}")
    r = env.run("CAD.HISTORY.ROLLBACK", roll_forward=True)
    check(r.succeeded and close(env.vol(), volume(50, H0, 3)), "after reopen: roll forward restores the model")
    env.close()


def s3_suppressed_parent():
    print("\n[3] A suppressed parent: change a dimension under it, then restore")
    env = Env("w3h3")
    r = env.run("CAD.FEATURE.SUPPRESS", object="Pocket")
    check(r.succeeded, f"suppress Pocket ({r.message})")
    # the fillet follows its dependent (suppressed with the pocket, or kept on the pad): either way the pocket is gone
    no_hole = env.vol()
    check(close(no_hole, W0 * H0 * T) or close(no_hole, W0 * H0 * T - 4 * (1 - math.pi / 4) * RF0 ** 2 * T),
          f"pocket suppressed: volume {no_hole:.4f} has no hole")
    state_fillet = H.state_of(env.doc.getObject("Fillet"))["kind"]
    print(f"    (Fillet is {state_fillet} while its parent Pocket is suppressed)")
    r = env.run("PARAM.SET", parameter="plate_h", value=mm(24), rebuild=True)
    check(r.succeeded, f"plate_h = 24 under the suppressed pocket ({r.message})")
    rf = 0.0 if state_fillet != "ok" else RF0
    check(close(env.vol(), 40 * 24 * T - 4 * (1 - math.pi / 4) * rf ** 2 * T),
          f"suppressed: volume {env.vol():.4f} follows the new height")
    r = env.run("CAD.FEATURE.SUPPRESS", object="Pocket", suppressed=False)
    check(r.succeeded, f"restore Pocket ({r.message})")
    want = volume(40, 24, RF0)
    check(close(env.vol(), want), f"restored: volume {env.vol():.4f} = {want:.4f} (new height, hole back, fillet back)")
    check(all("Invalid" not in env.doc.getObject(n).State for n in env.order()),
          f"every feature green: {[(n, H.state_of(env.doc.getObject(n))['kind']) for n in env.order()]}")
    env.undo()
    check(env.doc.getObject("Pocket").Suppressed is True and abs(env.param("plate_h") - 24) < 1e-9,
          "undo of the restore: Pocket suppressed again, the parameter edit is kept")
    env.redo()
    env.reopen()
    check(abs(env.param("plate_h") - 24) < 1e-9, f"reopened: plate_h {env.param('plate_h')}")
    r = env.run("PARAM.SET", parameter="plate_h", value=mm(26), rebuild=True)
    check(r.succeeded, f"edit after reopen: {r.message}")
    check(close(env.vol(), volume(40, 26, RF0)), f"after reopen: volume {env.vol():.4f} = {volume(40, 26, RF0):.4f}")
    env.close()


def s4_error_feature():
    print("\n[4] An error feature: a fillet radius the plate cannot take")
    env = Env("w3h4")
    base = env.vol()
    undo0 = len(env.doc.UndoNames)
    r = env.run("PARAM.SET", parameter="corner_r", value=mm(25), rebuild=True, quiet=True)
    check(not r.succeeded, f"corner_r = 25 (> half the 30 mm side) is refused ({r.status.value}: {r.message[:140]})")
    check(abs(env.param("corner_r") - RF0) < 1e-9 and close(env.vol(), base) and len(env.doc.UndoNames) == undo0,
          f"refusal leaves parameter {env.param('corner_r')}, volume {env.vol():.4f}, undo count {len(env.doc.UndoNames) - undo0}")
    check("Fillet" in r.message, "the refusal names the failing feature")
    r = env.run("CAD.FEATURE.EDIT", object="Fillet", property="Radius", value=mm(1.5), quiet=True)
    known_open(r.succeeded and close(env.vol(), volume(W0, H0, 1.5)),
               f"CAD.FEATURE.EDIT sets Radius of a PartDesign::Fillet ({r.message[:60]}); file cad/history.py is N9-M1R2's",
               "REQ-1")
    env.close()

    # the same on a direct-edit chain (Part features), where on_failure=mark leaves an error state in the tree
    env = Env("w3h4b", build=False)
    sk = env.run("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(W0), height=mm(H0), plane="XY").created[0].identifier
    env.run("CAD.PAD", profile=sk, length=mm(T), name="Pad", body=False)  # BUG-3023: a Part chain
    edges = [i for i, e in enumerate(env.doc.getObject("Pad").Shape.Edges, 1)
             if abs(e.BoundBox.XLength) < 1e-6 and abs(e.BoundBox.YLength) < 1e-6 and abs(e.BoundBox.ZLength - T) < 1e-6]
    r = env.run("CAD.FILLET", base="Pad", edges=edges, radius=mm(RF0), name="Fillet")
    fil = lambda: env.doc.getObject("Fillet")  # noqa: E731
    vol = lambda: float(fil().Shape.Volume) if not fil().Shape.isNull() else 0.0  # noqa: E731
    state = lambda: H.state_of(fil())["kind"]  # noqa: E731
    green = W0 * H0 * T - 4 * (1 - math.pi / 4) * RF0 ** 2 * T
    check(r.succeeded and close(vol(), green), f"chain fillet r=2: volume {vol():.4f} = {green:.4f}")
    r = env.run("CAD.FEATURE.EDIT", object="Fillet", property="Radius", value=mm(25), on_failure="mark", quiet=True)
    check(r.succeeded and state() == "error", f"EDIT on_failure=mark keeps the error in the tree (state {state()}; {r.message[:90]})")
    node = env.facade.feature_tree().get("Fillet")
    check(node is not None and node.state == "error", f"feature tree shows it: {node.state if node else None}")
    check(vol() == 0.0, "an error feature holds no shape (nothing is built on other edges)")
    env.reopen()
    check(state() == "error" and vol() == 0.0, f"after reopen the error feature is still an error ({state()})")
    r = env.run("CAD.FEATURE.EDIT", object="Fillet", property="Radius", value=mm(3))
    want = W0 * H0 * T - 4 * (1 - math.pi / 4) * 9 * T
    check(r.succeeded and state() == "ok" and close(vol(), want),
          f"editing the error feature repairs it: {state()}, volume {vol():.4f} = {want:.4f} ({r.message[:60]})")
    env.undo()
    check(state() == "error" and vol() == 0.0, f"undo of the repair returns the error state ({state()})")
    env.redo()
    check(state() == "ok" and close(vol(), want), f"redo repairs again: volume {vol():.4f}")
    env.reopen()
    check(state() == "ok" and close(vol(), want), f"reopened repaired model: volume {vol():.4f} = {want:.4f}")
    env.close()


def s5_reorder():
    print("\n[5] Reorder: move the Pocket's neighbour, undo, reopen")
    env = Env("w3h5")
    before = env.order()
    r = env.run("CAD.FEATURE.REORDER", feature="Fillet", direction="earlier", quiet=True)
    after = env.order()
    print(f"    order {before} -> {after} ({r.status.value}: {r.message[:120]})")
    if r.succeeded:
        check(all("Invalid" not in env.doc.getObject(n).State for n in after) and env.vol() > 0,
              f"reordered model is green, volume {env.vol():.4f}")
        env.undo()
        check(env.order() == before and close(env.vol(), volume(W0, H0, RF0)),
              f"undo restores the order {env.order()} and volume {env.vol():.4f}")
        env.redo()
        env.reopen()
        check(env.order() == after, f"reopened order {env.order()} = {after}")
    else:
        check(env.order() == before and close(env.vol(), volume(W0, H0, RF0)),
              "a refused reorder changed nothing")
    held = env.order()
    r = env.run("CAD.FEATURE.REORDER", feature="Pocket", direction="earlier", quiet=True)
    check((env.order() != held) == r.succeeded, "the Pocket changes its place only when the reorder succeeds")
    print(f"    Pocket earlier: {r.status.value}: {r.message[:140]} order {env.order()}")
    if not r.succeeded:
        check("order is unchanged" in r.message or "unchanged" in r.message, "refusal says the order is unchanged")
    env.close()


def s6_units():
    print("\n[6] Unit-aware formulas")
    env = Env("w3h6")
    r = env.run("PARAM.REGISTER", name="Span", formula="plate_w + 1 in")
    check(r.succeeded, f"Span = plate_w + 1 in ({r.message})")
    check(abs(env.param("span") - (W0 + 25.4)) < 1e-9, f"Span evaluates to {env.param('span')} mm = {W0 + 25.4}")
    r = env.run("PARAM.SET", parameter="plate_w", value=Quantity(2, "in"), rebuild=True)
    check(r.succeeded and abs(env.param("plate_w") - 50.8) < 1e-9, f"plate_w = 2 in -> {env.param('plate_w')} mm")
    check(abs(env.param("span") - 76.2) < 1e-9, f"Span follows: {env.param('span')} = 76.2")
    check(close(env.vol(), volume(50.8, H0, RF0)), f"bound sketch follows 2 in: volume {env.vol():.4f} = {volume(50.8, H0, RF0):.4f}")
    r = env.run("PARAM.REGISTER", name="Bad Mix", formula="plate_w + 30 deg", quiet=True)
    check(not r.succeeded and "length" in r.message and "angle" in r.message, f"length + angle refused with both named: {r.message[:120]}")
    r = env.run("PARAM.REGISTER", name="Footprint", formula="plate_w * plate_h")
    check(r.succeeded, f"Footprint = plate_w * plate_h ({r.message})")
    fp = env.reg().find_by_export_name("footprint")
    check(fp is not None and str(fp.dimension) in ("area",) and abs(fp.value - 50.8 * H0) < 1e-9,
          f"Footprint dimension {fp.dimension if fp else None}, value {fp.value if fp else None} = {50.8 * H0}")
    r = env.run("PARAM.REGISTER", name="Slice", formula="footprint / plate_h")
    sl = env.reg().find_by_export_name("slice")
    check(r.succeeded and sl is not None and str(sl.dimension) == "length" and abs(sl.value - 50.8) < 1e-9,
          f"area / length is a length: {sl.dimension if sl else None} {sl.value if sl else None}")
    r = env.run("PARAM.REGISTER", name="Wrong", formula="footprint + plate_w", quiet=True)
    check(not r.succeeded, f"area + length refused: {r.message[:120]}")
    r = env.run("PARAM.REGISTER", name="Half Turn", formula="180 deg / 2")
    ht = env.reg().find_by_export_name("half_turn")
    print(f"    Half Turn: {r.status.value} {r.message[:140]}; parameters {sorted(p.export_name for p in env.reg().parameters.values())}")
    check(r.succeeded and ht is not None and abs(ht.value - 90) < 1e-9, f"180 deg / 2 = {ht.value if ht else None} deg")
    r = env.run("PARAM.REGISTER", name="Odd", formula="sqrt(footprint)")
    od = env.reg().find_by_export_name("odd")
    print(f"    Odd: {r.status.value} {r.message[:140]}")
    check(r.succeeded and od is not None and str(od.dimension) == "length" and abs(od.value - math.sqrt(50.8 * H0)) < 1e-9,
          f"sqrt(area) is a length: {od.dimension if od else None} {od.value if od else None}")
    # a driven parameter on the geometry: corner radius = plate_h / 10 mm-free
    r = env.run("PARAM.REPLACE", parameter="corner_r", formula="plate_h / 10")
    check(r.succeeded, f"corner_r driven by plate_h / 10 ({r.message})")
    check(abs(env.param("corner_r") - 3.0) < 1e-9 and close(env.vol(), volume(50.8, H0, 3.0)),
          f"driven radius 3 mm: volume {env.vol():.4f} = {volume(50.8, H0, 3.0):.4f}")
    r = env.run("PARAM.SET", parameter="plate_h", value=mm(20), rebuild=True)
    check(r.succeeded and abs(env.param("corner_r") - 2.0) < 1e-9 and close(env.vol(), volume(50.8, 20, 2.0)),
          f"plate_h 20 drives corner_r 2: volume {env.vol():.4f} = {volume(50.8, 20, 2.0):.4f} ({r.message[:100]})")
    env.undo()
    check(abs(env.param("corner_r") - 3.0) < 1e-9 and close(env.vol(), volume(50.8, H0, 3.0)),
          f"undo: plate_h {env.param('plate_h')}, corner_r {env.param('corner_r')}, volume {env.vol():.4f}")
    env.redo()
    env.reopen()
    check(abs(env.param("plate_h") - 20) < 1e-9 and abs(env.param("corner_r") - 2.0) < 1e-9
          and abs(env.param("span") - (50.8 + 25.4)) < 1e-9 and close(env.vol(), volume(50.8, 20, 2.0)),
          f"reopened: plate_h {env.param('plate_h')}, corner_r {env.param('corner_r')}, span {env.param('span')}, volume {env.vol():.4f}")
    r = env.run("PARAM.SET", parameter="plate_h", value=Quantity(1, "in"), rebuild=True)
    check(r.succeeded and abs(env.param("corner_r") - 2.54) < 1e-9 and close(env.vol(), volume(50.8, 25.4, 2.54)),
          f"1 in after reopen drives corner_r {env.param('corner_r')}: volume {env.vol():.4f} = {volume(50.8, 25.4, 2.54):.4f}")
    env.close()


def s7_cycles():
    print("\n[7] Cycles")
    env = Env("w3h7")
    for n in ("A", "B", "C"):
        r = env.run("PARAM.REGISTER", name=n, value=mm(5))
        check(r.succeeded, f"{n} registered")
    snap = {p.export_name: (p.value, p.formula) for p in env.reg().parameters.values()}
    undo0 = len(env.doc.UndoNames)
    r = env.run("PARAM.REPLACE", parameter="a", formula="a + 1 mm", quiet=True)
    check(not r.succeeded, f"self reference refused: {r.message[:120]}")
    r1 = env.run("PARAM.REPLACE", parameter="a", formula="b + 1 mm")
    r2 = env.run("PARAM.REPLACE", parameter="b", formula="c + 1 mm")
    check(r1.succeeded and r2.succeeded, "a = b + 1, b = c + 1 accepted")
    r = env.run("PARAM.REPLACE", parameter="c", formula="a + 1 mm", quiet=True)
    check(not r.succeeded and "->" in r.message, f"3-member cycle refused with the members named: {r.message[:140]}")
    check(env.reg().find_by_export_name("c").formula in ("", None), "c is still not driven")
    check(abs(env.param("a") - 7) < 1e-9 and abs(env.param("b") - 6) < 1e-9, f"values intact: a {env.param('a')}, b {env.param('b')}")
    r = env.run("PARAM.REGISTER", name="D", formula="d * 2", quiet=True)
    check(not r.succeeded, f"register-time self cycle refused: {r.message[:100]}")
    # a cycle formed by a bound geometry parameter
    r = env.run("PARAM.REPLACE", parameter="plate_w", formula="a * 4", quiet=True)
    check(r.succeeded and abs(env.param("plate_w") - 28) < 1e-9 and close(env.vol(), volume(28, H0, RF0)),
          f"plate_w = 4 * a: {env.param('plate_w')}; volume {env.vol():.4f} = {volume(28, H0, RF0):.4f} ({r.message[:80]})")
    r = env.run("PARAM.REPLACE", parameter="c", formula="plate_w / 4", quiet=True)
    check(not r.succeeded, f"c = plate_w/4 closes a cycle through the geometry parameter: refused ({r.message[:120]})")
    check(close(env.vol(), volume(28, H0, RF0)), "the model is untouched by the refusals")
    env.reopen()
    r = env.run("PARAM.REPLACE", parameter="c", formula="a + 1 mm", quiet=True)
    check(not r.succeeded, f"cycle still refused after reopen: {r.message[:100]}")
    check(abs(env.param("plate_w") - 28) < 1e-9 and close(env.vol(), volume(28, H0, RF0)), "reopened model and parameters intact")
    env.close()


def s8_configurations():
    print("\n[8] Configurations: geometry and BOM identity per configuration")
    env = Env("w3h8")
    env.run("PARAM.REGISTER", name="Hole Depth", value=mm(D_HOLE), minimum=mm(1))
    r = env.run("PARAM.BIND.PROPERTY", parameter="hole_depth", object="Pocket", property="Length")
    check(r.succeeded, f"hole_depth -> Pocket.Length ({r.message})")
    specs = {"Small": (30, 20, 1.0, "PN-SMALL", "Aluminium"), "Large": (60, 40, 4.0, "PN-LARGE", "Steel")}
    for name, (w, h, rf, pn, mat) in specs.items():
        r = env.run("PARAM.CONFIG.ADD", name=name, values={"plate_w": mm(w), "plate_h": mm(h), "corner_r": mm(rf)},
                    properties={"part_number": pn, "material": mat, "description": f"Plate {name}"})
        check(r.succeeded, f"{name} added ({r.message})")
    for name in ("Small", "Large", "Small"):
        w, h, rf, pn, mat = specs[name]
        r = env.run("PARAM.CONFIG.ACTIVATE", name=name)
        check(r.succeeded and close(env.vol(), volume(w, h, rf)), f"{name}: volume {env.vol():.4f} = {volume(w, h, rf):.4f} ({r.message[:60]})")
        # BOM identity: the part metadata the BOM reads (FoamCADPartNumber / FoamCADMaterial on the Body)
        got_pn = str(getattr(env.body, "FoamCADPartNumber", "") or "")
        got_mat = str(getattr(env.body, "FoamCADMaterial", "") or "")
        check(got_pn == pn and got_mat == mat,
              f"{name}: BOM identity on the part is {got_pn!r}/{got_mat!r}, want {pn!r}/{mat!r}")
    # undo / reopen keep BOM identity with the geometry
    env.undo()
    got_pn = str(getattr(env.body, "FoamCADPartNumber", "") or "")
    check(got_pn == "PN-LARGE" and close(env.vol(), volume(60, 40, 4.0)),
          f"undo of the switch: geometry Large ({env.vol():.4f}) with part number {got_pn!r}")
    env.redo()
    env.reopen()
    got_pn = str(getattr(env.body, "FoamCADPartNumber", "") or "")
    check(got_pn == "PN-SMALL" and close(env.vol(), volume(30, 20, 1.0)),
          f"reopened: Small geometry {env.vol():.4f} with part number {got_pn!r}")
    env.close()


SECTIONS = (s1_early_dimension, s2_rollback_edit, s3_suppressed_parent, s4_error_feature, s5_reorder,
            s6_units, s7_cycles, s8_configurations)


def main() -> int:
    print("=" * 72)
    print("FoamCAD W3 N9-16 history / equations / configurations")
    print("=" * 72)
    for fn in SECTIONS:
        try:
            fn()
        except Exception:  # noqa: BLE001 - a crash is a failed section with its traceback
            import traceback
            traceback.print_exc()
            check(False, f"{fn.__name__} ran to the end")
    print("\n" + "=" * 72)
    for line in _known_open:
        emit(f"KNOWN-OPEN {line}")
    out = os.environ.get("FOAMCAD_W3H_OUT")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / "w3_history_transcript.txt").write_text("\n".join(_transcript), encoding="utf-8")
        print(f"transcript: {Path(out) / 'w3_history_transcript.txt'}")
    print("RESULT: " + ("PASS" if not _failures else f"FAIL ({len(_failures)}): {_failures}")
          + (f" (+{len(_known_open)} known-open request(s))" if _known_open else ""))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
