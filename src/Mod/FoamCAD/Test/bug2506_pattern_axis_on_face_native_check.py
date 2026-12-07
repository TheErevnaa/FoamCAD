# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: a circular pattern whose base holds the pattern axis on a flat face builds (BUG-2506).

The base is a loft of three circles in YZ planes along +X (r 18 at x = 0, z 112; r 13.5 at x 150.6, z 100; r 10.5
at x 301.2, z 90), so its flat end face holds the Z axis. Five copies about Z all pass through the axis on that face;
OCCT's one-shot multi-fuse failed on them ("Bnd_Box is void"). FoamCAD now fuses the copies one at a time with a
1e-3 mm fuzzy value when the one-shot fuse fails. Expected volume: 5 x 183408.7 = 917043.6 minus the overlap near the
axis; the one-at-a-time fuse gives 866364 mm3, and a Monte Carlo estimate of the union (2500 points near the axis)
gave 866860 +- ~1400 mm3.

Checks: the pattern commits as one valid solid of 866364 mm3 (to 0.2 %); it rebuilds after save/reopen; the same
recipe with the first circle at x = 6 still builds; count 6 builds with a small tolerance; the live ShapePattern path
(count 6, skip 4, where OCCT leaves even the one-at-a-time fuse invalid) builds or refuses naming the cause; a linear
pattern of boxes that touch face to face is one solid of 3 x the box.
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
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
EXPECTED = 866364.0
SECTIONS = ((150.622079, 100.0, 13.5), (301.244157, 90.0, 10.5))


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
        self.tag, self.count = tag, 0

    def run(self, operation, **params):
        self.count += 1
        result = self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                             expected_revision=self.graph.head,
                                             idempotency_key=f"{self.tag}-{self.count}", params=params))
        if not result.succeeded:
            print(f"  {operation}: {result.status.value} {result.message}", flush=True)
        return result

    def spoke(self, x0):
        steps = []
        for i, (x, z, r) in enumerate(((x0, 112.0, 18.0), *SECTIONS)):
            steps.append(self.run("CAD.SKETCH.CREATE", name=f"s{i}", plane="YZ", position=[mm(x), mm(0), mm(z)]))
            steps.append(self.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=f"s{i}", geometry="circle",
                                  center=[mm(0), mm(0)], radius=mm(r)))
        steps.append(self.run("CAD.LOFT", name="Seed", sections=["s0", "s1", "s2"], solid=True, ruled=False,
                              max_degree=2))
        return all(r.succeeded for r in steps)


def solid(obj):
    shape = obj.Shape if obj is not None else None
    if shape is None or shape.isNull():
        return "no shape", False, 0, 0.0
    return f"valid={shape.isValid()} solids={len(shape.Solids)} volume={shape.Volume:.1f}", \
        shape.isValid(), len(shape.Solids), shape.Volume


def on_axis():
    m = Model("Bug2506Axis")
    doc = m.doc
    try:
        check("fixture: loft of three circles, the first one on the Z axis at x = 0", m.spoke(0.0))
        seed = doc.getObject("Seed").Shape.Volume
        r = m.run("CAD.PATTERN.CIRCULAR", base="Seed", axis="Z", count=5, centre=[mm(0), mm(0), mm(0)], name="Spoke")
        text, valid, n, volume = solid(doc.getObject("Spoke"))
        check(f"CAD.PATTERN.CIRCULAR axis Z count 5 on the face holding the axis: {r.status.value}; {text}; "
              f"seed {seed:.1f}, 5 x seed {5 * seed:.1f}, expected {EXPECTED:.0f}",
              r.succeeded and valid and n == 1 and abs(volume - EXPECTED) <= 2e-3 * EXPECTED)
        if not r.succeeded:
            return
        path = os.path.join(tempfile.mkdtemp(prefix="bug2506_"), "spoke.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        spoke = doc.getObject("Spoke")
        spoke.touch()
        doc.recompute()
        text, valid, n, volume = solid(spoke)
        check(f"after save/reopen the pattern rebuilds: proxy {type(spoke.Proxy).__name__}; state {spoke.State}; "
              f"{text}", valid and n == 1 and abs(volume - EXPECTED) <= 2e-3 * EXPECTED
              and "Invalid" not in spoke.State)
    finally:
        FoamApp.closeDocument(doc.Name)


def off_axis():
    m = Model("Bug2506Off")
    try:
        ok = m.spoke(6.0)
        r = m.run("CAD.PATTERN.CIRCULAR", base="Seed", axis="Z", count=5, centre=[mm(0), mm(0), mm(0)], name="Spoke")
        text, valid, n, _ = solid(m.doc.getObject("Spoke"))
        check(f"control: the first circle at x = 6 still builds: {r.status.value}; {text}",
              ok and r.succeeded and valid and n == 1)
    finally:
        FoamApp.closeDocument(m.doc.Name)


def six():
    m = Model("Bug2506Six")
    try:
        ok = m.spoke(0.0)
        r = m.run("CAD.PATTERN.CIRCULAR", base="Seed", axis="Z", count=6, centre=[mm(0), mm(0), mm(0)], name="Spoke")
        obj = m.doc.getObject("Spoke")
        text, valid, n, _ = solid(obj)
        tol = obj.Shape.getTolerance(1) if obj is not None else None
        check(f"count 6 on the same base (the one-shot fuse returns nothing there): {r.status.value}; {text}; "
              f"max tolerance {tol}", ok and r.succeeded and valid and n == 1 and tol < 1e-2)
    finally:
        FoamApp.closeDocument(m.doc.Name)


def live_pattern():
    m = Model("Bug2506Live")
    try:
        ok = m.spoke(0.0)
        r = m.run("CAD.PATTERN.CIRCULAR", base="Seed", axis="Z", count=6, centre=[mm(0), mm(0), mm(0)], skip=[4],
                  name="Spoke")
        obj = m.doc.getObject("Spoke")
        text, valid, n, _ = solid(obj)
        plain = "flat face of the base holds the pattern axis" in (r.message or "")
        check(f"the live ShapePattern path (count 6, skip 4) builds or refuses in plain words: {r.status.value}; "
              f"{text}; message {r.message[:300] if not r.succeeded else ''}",
              ok and ((r.succeeded and valid and n == 1) or (not r.succeeded and plain)))
    finally:
        FoamApp.closeDocument(m.doc.Name)


def linear_touching():
    m = Model("Bug2506Linear")
    try:
        ok = [m.run("CAD.PRIMITIVE.CREATE", kind="box", name="B", length=mm(10), width=mm(10), height=mm(10)),
              m.run("CAD.PATTERN.LINEAR", base="B", count=3, spacing=mm(10), name="Row")]
        text, valid, n, volume = solid(m.doc.getObject("Row"))
        check(f"CAD.PATTERN.LINEAR of boxes touching face to face: {[r.status.value for r in ok]}; {text}",
              all(r.succeeded for r in ok) and valid and n == 1 and abs(volume - 3000.0) <= 1e-6 * 3000.0)
    finally:
        FoamApp.closeDocument(m.doc.Name)


def main():
    for part in (on_axis, off_axis, six, live_pattern, linear_touching):
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - one broken part must not hide the others' verdicts
            check(f"{part.__name__} raised {type(exc).__name__}: {exc}", False)
    print(f"bug2506_pattern_axis_on_face_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
