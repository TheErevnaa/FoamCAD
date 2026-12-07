# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q04 (plan III.7, PM-1/2/3): failed fillet, rollback / insert-before, parent suppression and repair.

sketch plate -> pad -> through hole -> corner fillet, all through facade ops, then:

  1. a fillet created too big is refused with a located reason and leaves the tree unchanged;
  2. editing the fillet radius too big (CAD.FEATURE.EDIT) keeps the fillet in the tree as an ERROR state that
     names the failing edges and the upstream edit (no invalid shape);
  3. the rollback bar goes after the hole: features behind it are not computed; a chamfer is inserted at the bar
     (the fillet is spliced onto it); roll forward;
  4. the repair (re-pick the edges, then fix the radius) rebuilds the fillet and the tree is green again;
  5. suppressing the plate sketch reports and suppresses every dependent; unsuppress restores them;
  6. every step undoes and redoes as one entry, to its closed-form volume.

Closed forms (mm^3), plate 40 x 30 x 20, through hole d 6, corner fillet r 4, hole-rim chamfer 1:
  hole body  = 40*30*20 - pi*3^2*20                  = 23434.513
  fillet     = hole body - 4*(1-pi/4)*4^2*20
  chamfer    = hole body - pi*10/3
  chamfer+fillet = hole body - pi*10/3 - 4*(1-pi/4)*4^2*20

Judged by [PASS]/[FAIL] lines.  Run:  FoamCADCmd Test/q04_rollback_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import history  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list = []
_counter = [0]

W, H, T, HOLE_D, FILLET_R, CHAMFER = 40.0, 30.0, 20.0, 6.0, 4.0, 1.0
V_PLATE = W * H * T
V_HOLE = V_PLATE - math.pi * (HOLE_D / 2) ** 2 * T
V_FILLET = V_HOLE - 4 * (1 - math.pi / 4) * FILLET_R ** 2 * T
V_CHAMFER = V_HOLE - math.pi * (HOLE_D / 2 + CHAMFER / 3) * CHAMFER ** 2
V_BOTH = V_CHAMFER - 4 * (1 - math.pi / 4) * FILLET_R ** 2 * T


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def close(a: float, b: float, rel: float = 1e-5) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(b))


def mm(v):
    return Quantity(float(v), "mm")


class Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)

    def run(self, command_id, quiet=False, **params):
        _counter[0] += 1
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI, expected_revision=self.graph.head,
            idempotency_key=f"q04-{_counter[0]}", params=params))
        if not result.succeeded and not quiet:
            print(f"    -> {command_id}: {result.message}")
        return result

    def undo(self):
        result = self.run("DOC.HISTORY.UNDO", quiet=True)
        if not result.succeeded:
            print(f"    -> UNDO refused: {result.message}")
        return result

    def redo(self):
        result = self.run("DOC.HISTORY.REDO", quiet=True)
        if not result.succeeded:
            print(f"    -> REDO refused: {result.message}")
        return result

    def obj(self, name):
        return self.doc.getObject(name)

    def volume(self, name):
        shape = self.obj(name).Shape
        return 0.0 if shape.isNull() else shape.Volume

    def state(self, name):
        return history.state_of(self.obj(name))["kind"]


def vertical_edges(shape):
    """1-based indices of the four vertical plate-corner edges."""
    out = []
    for i, e in enumerate(shape.Edges, 1):
        bb = e.BoundBox
        if (abs(bb.XLength) < 1e-6 and abs(bb.YLength) < 1e-6 and abs(bb.ZLength - T) < 1e-6
                and abs(abs(bb.XMin) - W / 2) < 1e-6 and abs(abs(bb.YMin) - H / 2) < 1e-6):
            out.append(i)
    return out


def hole_rim_edge(shape):
    """1-based index of the circular hole edge on the top face."""
    for i, e in enumerate(shape.Edges, 1):
        bb = e.BoundBox
        if abs(bb.ZMin - T) < 1e-6 and abs(bb.ZMax - T) < 1e-6 and abs(bb.XLength - HOLE_D) < 1e-6:
            return i
    return None


def finish() -> int:
    print("")
    print("Q04 ROLLBACK CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    return 0 if not _failures else 1


def main() -> int:
    env = Env("q04_rollback")
    print("[1] plate -> pad -> hole -> fillet; a too-big fillet is refused with a located reason")
    sk = env.run("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(W), height=mm(H), plane="XY").created[0].identifier
    r = env.run("CAD.PAD", profile=sk, length=mm(T), name="Pad", body=False)  # BUG-3023: the Part chain
    check(r.succeeded and close(env.volume("Pad"), V_PLATE), f"pad volume {env.volume('Pad'):.6f} = {V_PLATE:g}")
    r = env.run("CAD.HOLE", base="Pad", diameter=mm(HOLE_D), position=(mm(0), mm(0), mm(0)), name="Hole")
    check(r.succeeded and close(env.volume("Hole"), V_HOLE), f"hole volume {env.volume('Hole'):.6f} = {V_HOLE:.6f}")
    edges = vertical_edges(env.obj("Hole").Shape)
    check(len(edges) == 4, f"four vertical corner edges found ({edges})")
    before = [o.Name for o in env.doc.Objects]
    r = env.run("CAD.FILLET", base="Hole", edges=edges, radius=mm(16), name="Fillet", quiet=True)
    check(not r.succeeded and "blends at radius 8 mm" in r.message,
          f"fillet r=16 refused with a located reason: {r.message[-220:]!r}")
    check([o.Name for o in env.doc.Objects] == before, "the refused fillet left the tree unchanged")
    r = env.run("CAD.FILLET", base="Hole", edges=edges, radius=mm(FILLET_R), name="Fillet")
    check(r.succeeded and close(env.volume("Fillet"), V_FILLET), f"fillet volume {env.volume('Fillet'):.6f} = {V_FILLET:.6f}")

    print("[2] editing the radius too big keeps the fillet in the tree as an error state")
    r = env.run("CAD.FEATURE.EDIT", object="Fillet", property="Radius", value=mm(16))
    check(r.succeeded and bool(r.warnings), f"the edit commits and warns: {r.warnings[:1]}")
    st = history.state_of(env.obj("Fillet"))
    check(st["kind"] == "error", f"Fillet is in the error state ({st['kind']})")
    check(all(f"Edge{i}" in st["reason"] for i in edges) and "Hole" in st["reason"] and "radius 16" in st["reason"],
          f"the error names the failing edges and base: {st['reason'][:200]!r}")
    check("Fillet.Radius 4 -> 16" in st["cause"], f"the error names the upstream edit: {st['cause']!r}")
    check(env.obj("Fillet").Shape.isNull(), "the failed fillet holds no (invalid or stale) shape")
    check(close(env.volume("Hole"), V_HOLE), "the features before it are untouched")
    node = env.facade.feature_tree().get("Fillet")
    check(node is not None and not node.is_valid and node.state == "error" and "Hole" in node.children,
          f"the tree node carries the error state and its input ({node.state if node else None}, {node.children if node else None})")
    check(env.undo().succeeded and history.state_of(env.obj("Fillet"))["kind"] == "ok"
          and close(env.volume("Fillet"), V_FILLET) and env.obj("Fillet").Base.Name == "Hole",
          "undo restores the green fillet with its volume and reference")
    check(env.redo().succeeded and env.state("Fillet") == "error" and env.obj("Fillet").Shape.isNull(),
          "redo restores the error state")

    print("[3] rollback bar after the hole; insert a chamfer at the bar; roll forward")
    r = env.run("CAD.HISTORY.ROLLBACK", to="Hole")
    check(r.succeeded, f"roll back to Hole: {r.message}")
    check(history.bar(env.doc) == {"root": "Hole", "position": "after"}, f"the bar is after Hole ({history.bar(env.doc)})")
    kinds = sorted(x["kind"] for x in history.reasons(env.obj("Fillet")))
    check(kinds == ["error", "rollback"], f"the fillet is behind the bar and keeps its error ({kinds})")
    check(close(env.volume("Hole"), V_HOLE) and env.obj("Hole").Visibility, "the model on screen is the hole body")
    check(env.undo().succeeded and history.bar(env.doc) is None and env.state("Fillet") == "error",
          "undo removes the bar")
    check(env.redo().succeeded and history.bar(env.doc) is not None, "redo puts it back")
    rim = hole_rim_edge(env.obj("Hole").Shape)
    check(rim is not None, f"hole rim edge found (Edge{rim})")
    r = env.run("CAD.HISTORY.INSERT", operation="CAD.CHAMFER",
                params={"edges": [rim], "distance": mm(CHAMFER), "name": "Chamfer"})
    check(r.succeeded, f"insert a chamfer at the bar: {r.message}")
    check(close(env.volume("Chamfer"), V_CHAMFER),
          f"chamfer volume {env.volume('Chamfer'):.6f} = {V_CHAMFER:.6f}")
    check(history.inputs_of(env.obj("Fillet")) == ["Chamfer"], f"the fillet was spliced onto the chamfer ({history.inputs_of(env.obj('Fillet'))})")
    check(history.bar(env.doc) == {"root": "Chamfer", "position": "after"}, "the bar moved to the new feature")
    check(env.undo().succeeded and "Chamfer" not in [o.Name for o in env.doc.Objects]
          and history.inputs_of(env.obj("Fillet")) == ["Hole"], "undo removes the insert in one step")
    check(env.redo().succeeded and env.obj("Chamfer") is not None and history.inputs_of(env.obj("Fillet")) == ["Chamfer"],
          "redo restores the insert")
    r = env.run("CAD.HISTORY.ROLLBACK", roll_forward=True)
    check(r.succeeded and history.bar(env.doc) is None, f"roll forward: {r.message}")
    check(env.state("Fillet") == "error", "the fillet is still an error state after rolling forward (r 16)")
    check(env.undo().succeeded and history.bar(env.doc) is not None, "undo of the roll forward restores the bar")
    check(env.redo().succeeded and history.bar(env.doc) is None, "redo rolls forward again")

    print("[4] repair: re-pick the edges, fix the radius; the tree recomputes green")
    new_edges = vertical_edges(env.obj("Chamfer").Shape)
    check(len(new_edges) == 4, f"four vertical edges on the chamfered body ({new_edges})")
    r = env.run("CAD.FEATURE.EDIT", object="Fillet", property="Edges", value=new_edges)
    check(r.succeeded and env.state("Fillet") == "error", "re-picking the edges alone still fails at r 16 (stays an error state)")
    r = env.run("CAD.FEATURE.EDIT", object="Fillet", property="Radius", value=mm(FILLET_R))
    check(r.succeeded and env.state("Fillet") == "ok", f"radius 4 repairs the fillet: {r.message}")
    check(close(env.volume("Fillet"), V_BOTH), f"repaired volume {env.volume('Fillet'):.6f} = {V_BOTH:.6f}")
    check(all(env.state(o.Name) == "ok" for o in env.doc.Objects if o.TypeId.startswith(("Part::", "Sketcher::"))),
          "every feature is green")
    check(env.undo().succeeded and env.state("Fillet") == "error" and env.obj("Fillet").Shape.isNull(),
          "undo of the repair returns to the error state")
    check(env.redo().succeeded and close(env.volume("Fillet"), V_BOTH), "redo repairs again")

    print("[5] suppress the sketch parent: dependents are reported and suppressed; unsuppress restores")
    r = env.run("CAD.FEATURE.SUPPRESS", object="PlateSk", dependents="refuse", quiet=True)
    check(not r.succeeded and "Pad" in r.message, "dependents='refuse' names the dependents and changes nothing")
    r = env.run("CAD.FEATURE.SUPPRESS", object="PlateSk")
    report = next((a.payload for a in r.artifacts if a.kind == "feature_suppress"), {})
    check(r.succeeded and report.get("dependents") == ["Pad", "Hole", "Chamfer", "Fillet"],
          f"suppress reports the dependents {report.get('dependents')}")
    check(all(env.state(n) == "suppress" for n in ("PlateSk", "Pad", "Hole", "Chamfer", "Fillet")),
          "the sketch and every dependent are suppressed")
    check(env.volume("Fillet") == 0.0 and env.volume("Pad") == 0.0, "no suppressed feature holds a shape")
    check(env.undo().succeeded and close(env.volume("Fillet"), V_BOTH) and env.state("Pad") == "ok",
          "undo restores all of them in one step")
    check(env.redo().succeeded and env.state("Pad") == "suppress", "redo suppresses them again")
    r = env.run("CAD.FEATURE.SUPPRESS", object="Pad", suppressed=False, quiet=True)
    check(not r.succeeded and "PlateSk" in r.message, "a child suppressed with its parent cannot be restored alone")
    r = env.run("CAD.FEATURE.SUPPRESS", object="PlateSk", suppressed=False)
    check(r.succeeded and close(env.volume("Fillet"), V_BOTH) and env.state("PlateSk") == "ok",
          f"unsuppress rebuilds the chain to {env.volume('Fillet'):.6f}")
    r = env.run("CAD.FEATURE.SUPPRESS", object="Fillet")
    check(r.succeeded and env.state("Fillet") == "suppress" and close(env.volume("Chamfer"), V_CHAMFER),
          "suppressing the last feature leaves the chamfered body")
    check(env.run("CAD.FEATURE.SUPPRESS", object="Fillet", suppressed=False).succeeded
          and close(env.volume("Fillet"), V_BOTH), "unsuppress the fillet")

    print("[6] an upstream failure blocks what follows it; repairing the cause recomputes the rest")
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", property="Size", value=mm(50))
    check(r.succeeded and env.state("Chamfer") == "error", f"a 50 mm chamfer fails into an error state: {r.message}")
    check(env.state("Fillet") == "blocked" and history.state_of(env.obj("Fillet"))["root"] == "Chamfer",
          "the fillet behind it is blocked, naming the chamfer")
    check(env.volume("Fillet") == 0.0 and close(env.volume("Hole"), V_HOLE), "no shape past the failure; the hole body is intact")
    tree = env.facade.feature_tree()
    check([n.name for n in tree.in_error] == ["Chamfer"] and tree.get("Fillet").state == "blocked",
          "the tree lists one error and one blocked feature")
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", property="Size", value=mm(CHAMFER))
    check(r.succeeded and env.state("Chamfer") == "ok" and env.state("Fillet") == "ok"
          and close(env.volume("Fillet"), V_BOTH), f"size 1 repairs both: {env.volume('Fillet'):.6f} = {V_BOTH:.6f}")
    check(env.undo().succeeded and env.state("Fillet") == "blocked" and env.redo().succeeded
          and close(env.volume("Fillet"), V_BOTH), "undo/redo of the repair")

    print("[7] bar before a feature; the bar and an error state survive save / reopen")
    r = env.run("CAD.HISTORY.ROLLBACK", to="Fillet", position="before")
    check(r.succeeded and history.bar(env.doc) == {"root": "Fillet", "position": "before"}
          and env.state("Fillet") == "rollback" and close(env.volume("Chamfer"), V_CHAMFER),
          "bar before the fillet holds the fillet only; the chamfered body is the tip")
    r = env.run("CAD.HISTORY.ROLLBACK", to="Hole")
    check(r.succeeded and env.state("Chamfer") == "rollback" and env.state("Fillet") == "rollback",
          "moving the bar to the hole holds both later features")
    r = env.run("CAD.FEATURE.EDIT", object="Fillet", property="Radius", value=mm(16))
    check(r.succeeded, "editing a held fillet changes its stored definition without recomputing it")
    import tempfile
    path = str(Path(tempfile.mkdtemp()) / "q04.FCStd")
    env.doc.saveAs(path)
    FoamApp.closeDocument(env.doc.Name)
    reopened = FoamApp.openDocument(path)
    check(history.bar(reopened) == {"root": "Hole", "position": "after"}, f"the bar survives reopen ({history.bar(reopened)})")
    check(history.state_of(reopened.getObject("Fillet"))["kind"] == "rollback"
          and reopened.getObject("Fillet").Shape.isNull(), "the held fillet stays held and shapeless")
    check(close(reopened.getObject("Hole").Shape.Volume, V_HOLE), "the computed part recomputes to its volume")
    from foamcad.cad.browser import build
    node = build(reopened).get("Fillet")
    check(node.state == "rollback" and node.children == ["Chamfer"], "the reopened tree shows the held fillet on its chamfer")

    print("[8] a tool run from the GUI with the bar set (no CAD.HISTORY.INSERT) lands at the bar")
    env = Env("q04_gui_path")
    sk = env.run("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(W), height=mm(H), plane="XY").created[0].identifier
    env.run("CAD.PAD", profile=sk, length=mm(T), name="Pad", body=False)  # BUG-3023: the Part chain
    env.run("CAD.HOLE", base="Pad", diameter=mm(HOLE_D), position=(mm(0), mm(0), mm(0)), name="Hole")
    edges = vertical_edges(env.obj("Hole").Shape)
    check(env.run("CAD.FILLET", base="Hole", edges=edges, radius=mm(FILLET_R), name="Fillet").succeeded
          and close(env.volume("Fillet"), V_FILLET), f"fillet r=4 volume {env.volume('Fillet'):.6f} = {V_FILLET:.6f}")
    check(env.run("CAD.HISTORY.ROLLBACK", to="Hole").succeeded, "bar after the hole")
    rim = hole_rim_edge(env.obj("Hole").Shape)
    r = env.run("CAD.CHAMFER", base="Hole", edges=[rim], distance=mm(CHAMFER), name="Chamfer")
    check(r.succeeded and close(env.volume("Chamfer"), V_CHAMFER),
          f"chamfer created on the hole body: {env.volume('Chamfer'):.6f} = {V_CHAMFER:.6f}")
    check(history.inputs_of(env.obj("Fillet")) == ["Chamfer"],
          f"the held fillet now builds on the chamfer ({history.inputs_of(env.obj('Fillet'))})")
    check(history.bar(env.doc) == {"root": "Chamfer", "position": "after"}, "the bar moved to the new feature")
    check(env.undo().succeeded and env.obj("Chamfer") is None and history.inputs_of(env.obj("Fillet")) == ["Hole"],
          "undo of the tool removes it and rewires the fillet in one step")
    check(env.redo().succeeded and history.inputs_of(env.obj("Fillet")) == ["Chamfer"], "redo puts it back")
    held_edges = [int(e[0]) for e in env.obj("Fillet").Edges]
    check(sorted(held_edges) == sorted(vertical_edges(env.obj("Chamfer").Shape)),
          f"BUG-631: the held fillet's stored edges were renumbered to the chamfered body's corners ({held_edges})")
    r = env.run("CAD.HISTORY.ROLLBACK", roll_forward=True)
    check(r.succeeded and env.state("Fillet") == "ok" and close(env.volume("Fillet"), V_BOTH),
          f"BUG-631: roll forward rebuilds the fillet with no re-pick: {env.volume('Fillet'):.6f} = {V_BOTH:.6f}")
    check(all(env.state(o.Name) == "ok" for o in env.doc.Objects if o.TypeId.startswith(("Part::", "Sketcher::"))),
          "every feature is green")
    return finish()


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    try:
        _code = main()
    except Exception:  # noqa: BLE001 - a crash is a failed check, with its traceback
        import traceback
        traceback.print_exc()
        check(False, "q04 ran to the end")
        _code = finish()
    sys.stdout.flush()
    sys.exit(_code)
