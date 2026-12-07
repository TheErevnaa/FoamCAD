# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.SWEEP refuses a sweep that folds through itself (BUG-2522, the cause of BUG-2503).

The skin of the BUG-2503 fixture (CXX/p2503_curv.py): a pentagon profile at (A + u, 0, z) swept round the ellipse
A = 10000, B in the XY plane. Its inward reach towards the ellipse's centre of curvature is 3100 mm. With B = 5000 the
path's smallest radius of curvature is B^2/A = 2500 mm, so the skin folds through itself (OCCT builds it with a
7977 mm vertex tolerance and a later Cut fails); with B = 6000 it is 3600 mm and the sweep is sound.

Checks: B = 5000 is refused before anything is built, naming the reach, the radius and the fold; B = 6000 commits one
valid solid; a polyline path with a right corner and a small profile still commits (a corner is not a bend radius);
the SM-23 example spine with its round profile still commits.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
A = 10000.0
OUTER = [(-2700, -500), (2700, -500), (3100, 2200), (0, 3900), (-3100, 2200)]
passed = failed = 0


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

    def feature(self, name, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        self.doc.recompute()
        return obj

    def sweep(self, **params):
        self.count += 1
        result = self.facade.execute(Command(command_id="CAD.SWEEP", actor=Actor.USER, source=Source.API,
                                             expected_revision=self.graph.head,
                                             idempotency_key=f"{self.tag}-{self.count}", params=params))
        print("  CAD.SWEEP %s: %s %s" % (params.get("name"), result.status.value, result.message), flush=True)
        return result

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def ellipse_case(b):
    model = Model("Fold%d" % b)
    try:
        model.feature("Path", Part.Wire([Part.Ellipse(V(0, 0, 0), A, b).toShape()]))
        model.feature("Profile", Part.makePolygon([V(A + u, 0, z) for u, z in OUTER] + [V(A + OUTER[0][0], 0, OUTER[0][1])]))
        result = model.sweep(name="Skin", profile="Profile", path="Path", solid=True)
        obj = model.doc.getObject("Skin")
        return result, (obj.Shape if obj is not None else None)
    finally:
        model.close()


def main():
    result, _ = ellipse_case(5000.0)
    message = result.message or ""
    check("B = 5000 (radius 2500 mm < reach 3100 mm) is refused (%s)" % result.status.value, not result.succeeded)
    check("the refusal names the fold, the reach and the radius (%s)" % message[:240],
          "fold" in message and "3100" in message and "2500" in message)

    result, shape = ellipse_case(6000.0)
    check("B = 6000 (radius 3600 mm > reach 3100 mm) commits (%s)" % result.status.value, result.succeeded)
    check("and is one valid solid", shape is not None and shape.isValid() and len(shape.Solids) == 1)

    model = Model("FoldCorner")
    try:
        model.feature("Path", Part.makePolygon([V(0, 0, 0), V(100, 0, 0), V(100, 100, 0)]))
        model.feature("Profile", Part.Wire([Part.makeCircle(5, V(0, 0, 0), V(1, 0, 0))]))
        result = model.sweep(name="Bent", profile="Profile", path="Path", solid=True)
        check("a right-corner polyline path with a 5 mm profile commits (%s)" % result.status.value, result.succeeded)
    finally:
        model.close()

    model = Model("FoldSpine")
    try:
        model.feature("Path", Part.BSplineCurve([V(0, 0, 0), V(30, 0, 0), V(60, 0, 10), V(100, 0, 30)]).toShape())
        model.feature("Profile", Part.makePolygon([V(0, 5 * math.cos(a), 5 * math.sin(a))
                                                  for a in (2 * math.pi * k / 12 for k in range(13))]))
        result = model.sweep(name="Tube", profile="Profile", path="Path", solid=True)
        check("the SM-23 example spine with a 5 mm round profile commits (%s)" % result.status.value, result.succeeded)
    finally:
        model.close()

    print("bug2522_sweep_fold_native_check: %d failure(s)" % failed, flush=True)
    print("SUMMARY: %d passed, %d failed" % (passed, failed), flush=True)


main()
