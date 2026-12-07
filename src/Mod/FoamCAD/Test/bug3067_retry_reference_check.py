# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3067 (FoamCADCmd): a Fix Feature retry never blends an edge the feature did not pick.

The 1-G2 "upstream" fixture: a 20 mm box minus a through cylinder r3 (z -5..25), a 1 mm chamfer on the hole's top
rim (z 20). Shortening the cylinder to 10 mm (z -5..5) removes that rim: the chamfer fails ("Missing edge link ...
Edge10"). While the cylinder is still short, Edge10 of the cut is some other edge. A retry (CAD.FEATURE.EDIT with
no change) must then either refuse with the reason (the picked rim is gone) or blend the rim itself -- never
chamfer whatever edge now carries index 10. After the cylinder is restored, the retry must chamfer the top rim.
Run: python Distribution/run_checks.py --filter bug3067_retry_reference_check
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import history  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list = []
_counter = [0]


def check(condition, description, detail=""):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}" + (f" -- {detail}" if detail else ""), flush=True)
    if not condition:
        _failures.append(description)
    return condition


def mm(v):
    return Quantity(float(v), "mm")


class Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)

    def run(self, command_id, **params):
        _counter[0] += 1
        before = self.doc.UndoCount
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI, expected_revision=self.graph.head,
            idempotency_key=f"b3067-{_counter[0]}", params=params))
        print(f"    {command_id} {sorted(params)} -> {result.status.value}, undo +{self.doc.UndoCount - before}: "
              f"{result.message[:300]} {list(result.warnings)}", flush=True)
        return result

    def state(self, name):
        return history.state_of(self.doc.getObject(name))


def blended(env):
    """Where the chamfer cut material: the bounding boxes of the chamfer's faces that the base does not have."""
    base, cham = env.doc.getObject("Holed").Shape, env.doc.getObject("Chamfer").Shape
    if cham.isNull():
        return None
    old = [(round(f.Area, 6), tuple(round(c, 4) for c in f.CenterOfMass)) for f in base.Faces]
    new = [f for f in cham.Faces if (round(f.Area, 6), tuple(round(c, 4) for c in f.CenterOfMass)) not in old]
    return [(round(f.Area, 3), tuple(round(c, 2) for c in f.CenterOfMass)) for f in new]


def on_top_rim(faces):
    """The new faces are a cone around the hole's axis (10, 10) at the top (z between 19 and 20)."""
    return bool(faces) and all(abs(c[0] - 10) < 1.5 and abs(c[1] - 10) < 1.5 and 18.9 < c[2] < 20.01
                               for _a, c in faces[:1])


def fixture(name):
    env = Env(name)
    env.run("CAD.PRIMITIVE.CREATE", kind="box", name="FBox", length=mm(20), width=mm(20), height=mm(20))
    env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(3), height=mm(30),
            position=[mm(10), mm(10), mm(-5)])
    env.run("CAD.BOOLEAN.CUT", base="FBox", tool="Cyl", name="Holed")
    shape = env.doc.getObject("Holed").Shape
    rim = [i for i, e in enumerate(shape.Edges, 1) if type(e.Curve).__name__ == "Circle" and e.BoundBox.ZMin > 19.9]
    made = env.run("CAD.CHAMFER", base="Holed", edges=rim, distance=mm(1), name="Chamfer")
    faces = blended(env)
    check(made.succeeded and on_top_rim(faces), f"{name}: fixture chamfer on the hole's top rim (Edge{rim})", faces)
    return env, rim


def retry_while_short():
    print("[1] retry while the cylinder is still short (the picked rim does not exist)")
    env, rim = fixture("B3067Short")
    env.run("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(10), on_failure="mark")
    check(env.state("Chamfer")["kind"] == "error", "shortening the cylinder fails the chamfer",
          env.state("Chamfer")["reason"][:200])
    holed = env.doc.getObject("Holed").Shape
    edge = holed.Edges[rim[0] - 1] if len(holed.Edges) >= rim[0] else None
    print(f"    Edge{rim[0]} of the short cut: "
          f"{None if edge is None else (type(edge.Curve).__name__, [round(v, 2) for v in edge.BoundBox.Center])}")
    u0 = env.doc.UndoCount
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", on_failure="mark")
    faces = blended(env)
    state = env.state("Chamfer")
    print(f"    after the retry: state {state['kind']}, new faces {faces}")
    wrong = r.succeeded and state["kind"] == "ok" and not on_top_rim(faces)
    check(not wrong, "the retry does not chamfer an edge the feature did not pick", faces)
    check((not r.succeeded and env.doc.UndoCount == u0 and state["kind"] == "error") or on_top_rim(faces),
          "the retry is refused with the reason (or blends the picked rim)", r.message[:300])
    return env


def retry_after_restore():
    print("[2] retry after the cylinder is restored")
    env, _rim = fixture("B3067Back")
    env.run("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(10), on_failure="mark")
    env.run("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(30), on_failure="mark")
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", on_failure="mark")
    faces = blended(env)
    check(r.succeeded and env.state("Chamfer")["kind"] == "ok" and on_top_rim(faces),
          "the retry chamfers the hole's top rim", faces)


def size_edit_while_short():
    print("[3] a size edit while the picked rim is gone (the value path of Fix Feature)")
    env, _rim = fixture("B3067Size")
    env.run("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(10), on_failure="mark")
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", property="Size", value=mm(0.5), on_failure="mark")
    faces = blended(env)
    check(not (env.state("Chamfer")["kind"] == "ok" and not on_top_rim(faces)),
          "the edit does not chamfer an edge the feature did not pick", faces)
    check(env.state("Chamfer")["kind"] == "error" and "Missing edge link" in env.state("Chamfer")["reason"],
          "the chamfer stays an error state that names the lost edge", r.warnings)
    env.run("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(30), on_failure="mark")
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", on_failure="mark")
    check(r.succeeded and env.state("Chamfer")["kind"] == "ok" and on_top_rim(blended(env)),
          "with the rim back, the retry chamfers it at the edited size", blended(env))


def main() -> int:
    for case in (retry_while_short, retry_after_restore, size_edit_while_short):
        try:
            case()
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure
            import traceback
            traceback.print_exc()
            check(False, f"{case.__name__} ran to its end", repr(exc))
    print("bug3067_retry_reference_check: %s" % ("ALL CHECKS PASSED" if not _failures else
                                                 "%d failure(s)" % len(_failures)))
    for f in _failures:
        print("  - " + f)
    return 1 if _failures else 0


_code = main()
sys.stdout.flush()
sys.exit(_code)
