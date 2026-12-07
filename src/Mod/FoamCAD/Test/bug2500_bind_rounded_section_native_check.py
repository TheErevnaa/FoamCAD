# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: binding a parameter to one point of a loft section, at the value the point already holds,
leaves the loft as it is (BUG-2500).

A step list writes its numbers to 6 decimals. A loft section is a closed square polyline in the plane x = span - 1/3.
The section's four corners are stored at x = 99.666667, and the parameter `far_x` is that formula, 99.666666666...
PARAM.BIND.PROPERTY applies the bound value (BUG-2484), so binding `far_x` to Nodes[0].x used to move that one corner
by 3.3e-7 mm. The section is then no longer planar, the loft rebuilds invalid, and the bind is rolled back. A bind
writes nothing when the target holds the value to within the precision values are stored with (1e-6). The model
reaches the exact value at the PARAM.REGENERATE after all four corners are bound, which writes them together.

Checks:
- each of the four binds commits, and the loft stays valid with the same volume;
- PARAM.REGENERATE then commits, the four corners read exactly far_x, and the loft is valid;
- a bind to a value that really differs (span 120, then a new parameter bound at 110) is still written (BUG-2484).
"""

from __future__ import annotations

import sys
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
mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
SPAN = 100.0
FAR_X = SPAN - 1.0 / 3.0
SQUARE = ((-5.0, -2.0), (5.0, -2.0), (5.0, 2.0), (-5.0, 2.0))  # (y, z)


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

    def section(self, name, x):
        """A closed square in the plane at `x`, written to 6 decimals as a step list writes it."""
        return self.run("CAD.CURVE.CREATE", kind="polyline", name=name, closed=True,
                        points=[[mm(round(x, 6)), mm(y), mm(z)] for y, z in SQUARE])

    def loft(self):
        obj = self.doc.getObject("Blade")
        return obj.Shape.isValid(), obj.Shape.Volume


def main():
    m = Model("Bug2500")
    try:
        steps = [m.run("PARAM.REGISTER", name="span", value=mm(SPAN), minimum=mm(50), maximum=mm(150)),
                 m.run("PARAM.REGISTER", name="far_x", value=mm(round(FAR_X, 6)), formula="span - 1 mm / 3"),
                 m.section("Near", 0.0), m.section("Far", FAR_X),
                 m.run("CAD.LOFT", sections=["Near", "Far"], name="Blade", solid=True, ruled=False)]
        check("fixture: span, far_x = span - 1/3, two square sections and a solid loft commit ("
              + "; ".join(f"{r.status.value}" + ("" if r.succeeded else f" {r.message}") for r in steps) + ")",
              all(r.succeeded for r in steps))
        if not all(r.succeeded for r in steps):
            return 1
        valid0, volume0 = m.loft()
        check(f"fixture: the loft is valid (valid={valid0}, volume {volume0:.6f})", valid0)
        far = m.doc.getObject("Far")
        for i in range(4):
            head = m.graph.head
            bound = m.run("PARAM.BIND.PROPERTY", parameter="far_x", object="Far", property=f"Nodes[{i}].x")
            valid, volume = m.loft()
            check(f"bind far_x -> Far.Nodes[{i}].x at the value the corner holds: {bound.status.value} "
                  f"({bound.message}); loft valid={valid}, volume {volume:.6f} (was {volume0:.6f}); corner x "
                  f"{far.Nodes[i].x!r}; warnings {bound.warnings}",
                  bound.succeeded and m.graph.head != head and valid and abs(volume - volume0) <= 1e-9 * volume0)
        regen = m.run("PARAM.REGENERATE")
        valid, volume = m.loft()
        xs = [n.x for n in far.Nodes]
        check(f"PARAM.REGENERATE writes the exact value to all four corners together: {regen.status.value} "
              f"({regen.message}); corners {xs!r}; far_x {FAR_X!r}; loft valid={valid}, volume {volume:.6f}",
              regen.succeeded and valid and all(x == xs[0] for x in xs) and abs(xs[0] - FAR_X) <= 1e-12)
        # BUG-2484 still holds: a bound value that really differs is written at the bind.
        moved = [m.run("PARAM.REGISTER", name="near_z", value=mm(0.5)),
                 m.run("PARAM.BIND.PROPERTY", parameter="near_z", object="Blade", property="Placement.Base.z")]
        z = m.doc.getObject("Blade").Placement.Base.z
        check(f"a bind to a value 0.5 mm away is still applied: {[r.status.value for r in moved]}; "
              f"Blade.Placement.Base.z = {z!r}", all(r.succeeded for r in moved) and abs(z - 0.5) <= 1e-12)
    finally:
        FoamApp.closeDocument(m.doc.Name)
    print(f"bug2500_bind_rounded_section_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
