# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q02 (plan III.7): a native bracket, edited through its earliest dimension.

sketch plate -> pad -> pocket slot -> two through holes -> corner fillet, all
through facade ops; then the plate-width sketch dimension (a named constraint
bound to a registered parameter) is edited and every later feature must still
apply with the closed-form volume, or the edit must refuse / warn visibly.

Closed form (mm^3): W*40*6 - 20*10*6 - 2*pi*3^2*6 - 4*(1-pi/4)*4^2*6
  W=60 -> 12778.301    W=80 -> 17578.301

Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd Test/q02_bracket_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list = []
_counter = [0]


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def close(a: float, b: float, rel: float = 1e-6) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(b))


def mm(v):
    return Quantity(float(v), "mm")


class Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        register_param(self.facade)

    def run(self, command_id, quiet=False, **params):
        _counter[0] += 1
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head,
            idempotency_key=f"q02-{_counter[0]}", params=params))
        if not result.succeeded and not quiet:
            print(f"    -> {command_id}: {result.message}")
        return result

    def rect(self, name, width, height, **where):
        return self.run("CAD.SKETCH.CONSTRAIN", name=name, width=mm(width), height=mm(height),
                        **where).created[0].identifier

    def body_of(self, result):
        return next(self.doc.getObject(r.identifier) for r in result.created + result.modified
                    if self.doc.getObject(r.identifier) is not None
                    and self.doc.getObject(r.identifier).TypeId == "PartDesign::Body")


PLATE_W, PLATE_H, PLATE_T = 60.0, 40.0, 6.0
SLOT_W, SLOT_H = 20.0, 10.0
HOLE_D, HOLE_X = 6.0, 22.0
FILLET_R = 4.0


def expected(width: float) -> float:
    """Closed-form bracket volume for a plate of `width` (mm^3)."""
    plate = width * PLATE_H * PLATE_T
    slot = SLOT_W * SLOT_H * PLATE_T
    holes = 2 * math.pi * (HOLE_D / 2) ** 2 * PLATE_T
    corners = 4 * (1 - math.pi / 4) * FILLET_R ** 2 * PLATE_T
    return plate - slot - holes - corners


def top_face(shape, z):
    """1-based index of the planar face at height z with the largest area."""
    best = None
    for i, f in enumerate(shape.Faces, 1):
        if abs(f.BoundBox.ZMin - z) < 1e-6 and abs(f.BoundBox.ZMax - z) < 1e-6:
            if best is None or f.Area > best[1]:
                best = (i, f.Area)
    return best[0]


def corner_edges(shape, width):
    """1-based indices of the four vertical corner edges of the plate."""
    out = []
    for i, e in enumerate(shape.Edges, 1):
        bb = e.BoundBox
        if (abs(bb.XLength) < 1e-6 and abs(bb.YLength) < 1e-6 and abs(bb.ZLength - PLATE_T) < 1e-6
                and abs(abs(bb.XMin) - width / 2) < 1e-6 and abs(abs(bb.YMin) - PLATE_H / 2) < 1e-6):
            out.append(i)
    return out


def hole_features(doc):
    return [o for o in doc.Objects if o.TypeId == "PartDesign::Hole"]


def hole_faces(shape):
    return sum(1 for f in shape.Faces if f.Surface.__class__.__name__ == "Cylinder"
               and abs(f.Surface.Radius - HOLE_D / 2) < 1e-6)


def finish() -> int:
    print("")
    print("Q02 BRACKET CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    return 0 if not _failures else 1


def main() -> int:
    env = Env("q02_bracket")
    print("[1] Native bracket: sketch -> pad -> pocket -> holes -> fillet")
    plate_sk = env.rect("PlateSk", PLATE_W, PLATE_H, plane="XY")
    sk = env.doc.getObject(plate_sk)
    # name the width dimension so a parameter can drive it (named, never indexed)
    r = env.run("CAD.SKETCH.CONSTRAINT.REMOVE", sketch=plate_sk, constraint_index=8, quiet=True)
    check(r.succeeded, "the unnamed width dimension is removed from the plate sketch")
    r = env.run("CAD.SKETCH.CONSTRAINT.ADD", sketch=plate_sk, constraint="distance_x", geometry=0, point=1, other_geometry=0,
                other_point=2, value=mm(PLATE_W), name="Width", quiet=True)
    check(r.succeeded and "Width" in [c.Name for c in sk.Constraints] and sk.FullyConstrained,
          "a named Width dimension drives the sketch, still fully constrained")
    r = env.run("CAD.PAD", profile=plate_sk, length=mm(PLATE_T), name="PlatePad", body=True)
    if not check(r.succeeded, "pad the plate"):
        return finish()
    body = env.body_of(r)
    check(close(body.Shape.Volume, PLATE_W * PLATE_H * PLATE_T),
          f"plate volume {body.Shape.Volume:.6f} = {PLATE_W * PLATE_H * PLATE_T:g}")

    slot_sk = env.rect("SlotSk", SLOT_W, SLOT_H, plane="XY", offset=mm(PLATE_T))
    r = env.run("CAD.POCKET", base=body.Name, profile=slot_sk, depth=mm(PLATE_T), body=body.Name)
    if not check(r.succeeded, "pocket the slot through the plate"):
        return finish()
    check(close(body.Shape.Volume, 14400 - SLOT_W * SLOT_H * PLATE_T),
          f"after the slot {body.Shape.Volume:.6f} = 13200")

    face = f"Face{top_face(body.Shape, PLATE_T)}"
    for sign in (1, -1):
        r = env.run("CAD.HOLE", base=body.Name, face=face, diameter=mm(HOLE_D), end_condition="through_all",
                    position=(mm(sign * HOLE_X), mm(0), mm(PLATE_T)), body=body.Name,
                    name="Hole%s" % ("L" if sign < 0 else "R"))
        check(r.succeeded, f"hole at x={sign * HOLE_X:+g} commits")
    check(len(hole_features(env.doc)) == 2, f"two Hole features in the Body ({len(hole_features(env.doc))})")
    check(close(body.Shape.Volume, 13200 - 2 * math.pi * 9 * PLATE_T),
          f"after the holes {body.Shape.Volume:.6f} = {13200 - 2 * math.pi * 9 * PLATE_T:.6f}")

    edges = corner_edges(body.Shape, PLATE_W)
    check(len(edges) == 4, f"four vertical corner edges found ({edges})")
    r = env.run("CAD.FILLET", base=body.Name, edges=edges, radius=mm(FILLET_R), name="CornerFillet")
    if not check(r.succeeded, "fillet the four corners"):
        return finish()
    fillet = env.doc.getObject("CornerFillet")
    v = fillet.Shape.Volume
    check(close(v, expected(PLATE_W), 1e-5), f"bracket volume {v:.6f} = closed form {expected(PLATE_W):.6f}")
    check(fillet.Shape.isValid() and len(fillet.Shape.Solids) == 1, "the bracket is one valid solid")
    check(hole_faces(fillet.Shape) == 2, f"two {HOLE_D:g} mm cylindrical hole faces ({hole_faces(fillet.Shape)})")

    print("[2] Edit the early dimension (plate width) and re-check every later feature")
    env.run("PARAM.REGISTER", name="Plate width", value=mm(PLATE_W))
    r = env.run("PARAM.BIND.SKETCH", parameter="plate_width", object=plate_sk, constraint="Width", quiet=True)
    if not check(r.succeeded, f"the parameter is bound to the named Width constraint: {r.message}"):
        return finish()
    r = env.run("PARAM.REGENERATE", values={"plate_width": mm(80)}, quiet=True)
    check(r.succeeded, f"plate width set to 80 mm: {r.message}")
    check(close(sk.Shape.BoundBox.XLength, 80), f"the sketch is 80 mm wide ({sk.Shape.BoundBox.XLength:g})")
    check(len(hole_features(env.doc)) == 2, "both Hole features are still in the Body")
    body = env.doc.getObject(body.Name)
    stale = env.doc.getObject("CornerFillet")
    followed = close(stale.Shape.Volume, expected(80.0), 1e-5)
    # BUG-1611: the dependent fillet re-attaches its edges, so the Body tip is the filleted bracket
    body_expect = expected(80.0) if followed else 80 * 40 * 6 - 1200 - 2 * math.pi * 9 * 6
    check(close(body.Shape.Volume, body_expect),
          f"pad, pocket and both holes follow the edit: {body.Shape.Volume:.6f} = {body_expect:.6f}")
    check(hole_faces(body.Shape) == 2, f"both holes survive the edit ({hole_faces(body.Shape)})")
    flagged = (not r.succeeded) or bool(r.warnings) or "Error" in stale.State or "Invalid" in stale.State
    if followed:
        check(True, "the dependent fillet followed the edit")
    elif flagged:
        located = any("CornerFillet" in w for w in r.warnings) or ("CornerFillet" in r.message)
        check(located, "the dependent fillet is flagged and the warning names it: "
                       f"{[w[:120] for w in r.warnings]}")
    else:
        check(False, "BUG-521: PARAM.REGENERATE committed with CornerFillet stale at "
                     f"{stale.Shape.Volume:.3f} mm^3 (state {list(stale.State)}) and no warning")
    # The repair a user makes: re-apply the fillet on the edited Body (new corner edges).
    # Not needed once the fillet follows the edit (BUG-1611); the repair path stays for a topology change.
    if followed:
        edges, r2, fixed = None, None, stale
    else:
        edges = corner_edges(body.Shape, 80.0)
        check(len(edges) == 4, f"four corner edges of the 80 mm plate ({edges})")
        r2 = env.run("CAD.FILLET", base=body.Name, edges=edges, radius=mm(FILLET_R), name="CornerFillet80")
        fixed = env.doc.getObject("CornerFillet80") if check(r2.succeeded, "the fillet re-applies to the edited Body") else None
    if fixed is not None:
        check(close(fixed.Shape.Volume, expected(80.0), 1e-5),
              f"edited bracket volume {fixed.Shape.Volume:.6f} = closed form {expected(80.0):.6f}")
        check(fixed.Shape.isValid() and len(fixed.Shape.Solids) == 1, "the edited bracket is one valid solid")
        check(close(fixed.Shape.BoundBox.XLength, 80), f"overall width {fixed.Shape.BoundBox.XLength:g} = 80")
        check(hole_faces(fixed.Shape) == 2, f"two hole faces in the edited bracket ({hole_faces(fixed.Shape)})")

    print("[3] An edit that would orphan later features is refused or flagged, never silent")
    before = env.doc.getObject(body.Name).Shape.Volume
    r = env.run("PARAM.REGENERATE", values={"plate_width": mm(30)}, quiet=True)
    body = env.doc.getObject(body.Name)
    holes_after = hole_faces(body.Shape)
    print(f"    result: succeeded={r.succeeded} warnings={r.warnings} holes={holes_after} message={r.message[:200]}")
    if r.succeeded:
        states = {h.Name: list(h.State) for h in hole_features(env.doc)}
        if r.warnings or holes_after == 2 or any(("Error" in st or "Invalid" in st) for st in states.values()):
            check(any("Hole" in w for w in r.warnings) or holes_after == 2
                  or any(("Error" in st or "Invalid" in st) for st in states.values()),
                  "the 30 mm plate (holes outside it) is accepted only with a located warning or error state: "
                  f"{[w[:100] for w in r.warnings]}")
        else:
            check(False, f"BUG-522: 30 mm plate committed; both holes cut nothing "
                         f"(hole faces {holes_after}, states {states}) and no warning was raised")
    else:
        check(close(body.Shape.Volume, before, 1e-9) and close(sk.Shape.BoundBox.XLength, 80),
              "the refused edit left the previous 80 mm revision intact")
        check(bool(r.message), "the refusal says why")
    return finish()


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    try:
        _code = main()
    except Exception:  # noqa: BLE001 - a crash is a failed check, with its traceback
        import traceback
        traceback.print_exc()
        check(False, 'q02 ran to the end')
        _code = finish()
    sys.stdout.flush()
    sys.exit(_code)
