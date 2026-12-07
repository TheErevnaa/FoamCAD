# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared fixture of the 2026-11-09 FoamScan bug checks (BUG-2294..2309): a facade on a real document.

Run the checks with:  FoamCADCmd Test/<check>.py   (the [PASS]/[FAIL] lines are the result).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

failures: list = []


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        failures.append(description)
    return bool(condition)


def mm(value):
    return Quantity(float(value), "mm")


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
        register_naming(self.facade)
        self.count = 0

    def run(self, command_id, quiet=False, **params):
        self.count += 1
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI, expected_revision=self.graph.head,
            idempotency_key=f"bugfix-{self.count}", params=params))
        if not result.succeeded and not quiet:
            print(f"    -> {command_id}: {result.message}", flush=True)
        return result

    def obj(self, name):
        return self.doc.getObject(name)


def rounded_rectangle(doc, name, width, height, radius, plane_xz=False):
    """A rounded-rectangle sketch whose four edge offsets and corner radius are named datum constraints:
    `w` and `h` (DistanceX / DistanceY between opposite edge lines), `rad` (corner radius)."""
    import Part
    import Sketcher
    V = FoamApp.Vector
    sk = doc.addObject("Sketcher::SketchObject", name)
    pts = [V(0, 0, 0), V(width, 0, 0), V(width, height, 0), V(0, height, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]), False)
    for i in range(4):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 2))
    sk.addConstraint(Sketcher.Constraint("Vertical", 1))
    sk.addConstraint(Sketcher.Constraint("Vertical", 3))
    sk.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
    for corner in range(4):
        sk.fillet(corner, 2, radius, True, False)
    arcs = [i for i in range(sk.GeometryCount) if type(sk.Geometry[i]).__name__ == "ArcOfCircle"]
    for other in arcs[1:]:
        sk.addConstraint(Sketcher.Constraint("Equal", arcs[0], other))
    index = sk.addConstraint(Sketcher.Constraint("Radius", arcs[0], radius))
    sk.renameConstraint(index, "rad")
    index = sk.addConstraint(Sketcher.Constraint("DistanceX", 3, 1, 1, 1, width))
    sk.renameConstraint(index, "w")
    index = sk.addConstraint(Sketcher.Constraint("DistanceY", 0, 1, 2, 1, height))
    sk.renameConstraint(index, "h")
    doc.recompute()
    return sk


def finish(label):
    print(f"{label} {'FAIL' if failures else 'PASS'}", flush=True)
    sys.exit(1 if failures else 0)
