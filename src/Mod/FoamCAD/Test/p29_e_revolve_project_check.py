# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 P29-175 (upstream 03cc6671e3): CAD.REVOLVE project_axis, the Revolution / Groove ProjectAxis option.

A 10 x 10 profile in the XZ plane (x 40..50, z 0..10) in a Body, revolved about a line outside its plane:
- offset: the line x = 30, y = 5 along Z. Without the option the Revolution turns about the line where it is
  (Base.y 5, the solid reaching y = 5 + sqrt 425); with project_axis the axis is moved onto the profile plane
  (Base.y 0) and the result is the torus 2 pi 15 100;
- tilted: a line through (30, 0, 0) along (0, 1, 1). With project_axis it is projected to the Z direction through
  (30, 0, 0): the same torus;
- normal: a line along Y (the profile normal) with project_axis is refused in plain words (the projection is empty);
- groove: a Groove of a 100 mm block with the offset line and project_axis removes the torus' volume;
- R7: no project_axis key gives ProjectAxis False.
On a build without the ProjectAxis property the request is refused naming the missing property; the cases that
need it print [NOT RUN] with that reason, and the RESULT line says so.

Run:  FoamCADCmd Test/p29_e_revolve_project_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402

from foamcad.facade import param_spec, params as facade_params  # noqa: E402
from foamcad.facade.param_spec_p29e import SPEC_P29E  # noqa: E402

if "project_axis" not in param_spec.SPEC["CAD.REVOLVE"]:
    print("  [INFO] param_spec_p29e not merged yet (lead hunk); merged here for this run", flush=True)
    for _op, _keys in SPEC_P29E.items():
        param_spec.SPEC[_op].update(_keys)
        facade_params.DECLARED[_op] = frozenset(param_spec.SPEC[_op])

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

TORUS = 2 * math.pi * 15.0 * 100.0
_failures: list[str] = []
_not_run: list[str] = []


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def mm(v):
    return Quantity(float(v), "mm")


class Session:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.facade = Facade(document=self.doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
        register_all(self.facade)

    def run(self, operation, **params):
        r = self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head, uuid4().hex, params))
        if not r.succeeded:
            print(f"    -> {operation}: {r.message}", flush=True)
        return r

    def profile(self):
        self.run("CAD.SKETCH.CREATE", name="P", plane="XZ", position=[mm(0), mm(0), mm(0)])
        corners = [(40, 0), (50, 0), (50, 10), (40, 10)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            self.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="P", geometry="line", start=(mm(a[0]), mm(a[1])),
                     end=(mm(b[0]), mm(b[1])))
        body = self.doc.addObject("PartDesign::Body", "Body")
        body.addObject(self.doc.getObject("P"))
        return body

    def line(self, name, a, b):
        obj = self.doc.addObject("Part::Line", name)
        obj.X1, obj.Y1, obj.Z1 = a
        obj.X2, obj.Y2, obj.Z2 = b
        self.doc.recompute()
        return obj

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def has_property():
    doc = FoamApp.newDocument("P29E_ProbeProjectAxis")
    try:
        return "ProjectAxis" in doc.addObject("PartDesign::Revolution", "R").PropertiesList
    finally:
        FoamApp.closeDocument(doc.Name)


def one_solid(shape, expected, label):
    good = shape is not None and shape.isValid() and len(shape.Solids) == 1
    volume = shape.Volume if good else float("nan")
    return check(good and abs(volume - expected) <= 1e-6 * expected,
                 f"{label}: one valid solid, volume {volume:.4f} (torus {expected:.4f})")


def revolve(label, a, b, project, expect=None):
    se = Session("P29E_Rev" + label)
    try:
        body = se.profile()
        se.line("AxL", a, b)
        params = dict(profile="P", axis="AxL.Edge1", body=True, name="Rev")
        if project is not None:
            params["project_axis"] = project
        r = se.run("CAD.REVOLVE", **params)
        feature = se.doc.getObject("Rev")
        return se, body, r, feature
    except Exception:
        se.close()
        raise


def main():
    print("[P29-175] CAD.REVOLVE project_axis")
    built = has_property()
    print(f"  [INFO] PartDesign::Revolution has ProjectAxis: {built}", flush=True)

    se, body, r, feature = revolve("Off", (30, 5, -20), (30, 5, 20), None)
    try:
        check(r.succeeded and feature is not None and abs(feature.Base.y - 5.0) < 1e-6
              and not getattr(feature, "ProjectAxis", False),
              f"offset axis, no project_axis (R7 unchanged): Base.y {getattr(feature, 'Base', None)}, "
              f"ProjectAxis {getattr(feature, 'ProjectAxis', 'absent')}")
        ymax = body.Shape.BoundBox.YMax if body.Shape.Solids else float("nan")
        check(abs(ymax - (5.0 + math.sqrt(425.0))) < 1e-3,
              f"offset axis, no project_axis: the solid turns about y = 5 (YMax {ymax:.4f}, not the torus' 20)")
    finally:
        se.close()

    if not built:
        se, body, r, feature = revolve("OffP0", (30, 5, -20), (30, 5, 20), True)
        try:
            check(not r.succeeded and "ProjectAxis" in (r.message or ""),
                  f"this build: project_axis is refused naming the missing property ({r.message})")
        finally:
            se.close()
        for case in ("offset axis projected", "tilted axis projected", "normal axis refused", "groove projected"):
            print(f"  [NOT RUN] {case}: the build has no ProjectAxis property (C++ of P29-175 not built)", flush=True)
            _not_run.append(case)
        return

    se, body, r, feature = revolve("OffP", (30, 5, -20), (30, 5, 20), True)
    try:
        check(r.succeeded and feature.ProjectAxis and abs(feature.Base.y) < 1e-6,
              f"offset axis projected: ProjectAxis True, Base {feature.Base if feature else None}")
        one_solid(body.Shape, TORUS, "offset axis projected")
        check(abs(body.Shape.BoundBox.YMax - 20.0) < 1e-3, f"offset axis projected: YMax {body.Shape.BoundBox.YMax:.4f}")
    finally:
        se.close()

    se, body, r, feature = revolve("Tilt", (30, 0, 0), (30, 20, 20), True)
    try:
        axis = feature.Axis if feature is not None else None
        check(r.succeeded and axis is not None and abs(axis.y) < 1e-9 and abs(abs(axis.z) - 1) < 1e-9,
              f"tilted axis projected onto the profile plane: Axis {axis}")
        one_solid(body.Shape, TORUS, "tilted axis projected")
    finally:
        se.close()

    se, body, r, feature = revolve("Norm", (30, 0, 0), (30, 20, 0), True)
    try:
        check(not r.succeeded and "perpendicular" in (r.message or "").lower(),
              f"an axis along the profile normal is refused in plain words ({r.message})")
    finally:
        se.close()

    se = Session("P29E_GrooveP")
    try:
        se.run("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=mm(100), width=mm(100), height=mm(20),
               position=[mm(-50), mm(-50), mm(-5)])
        se.run("CAD.SKETCH.CREATE", name="P", plane="XZ", position=[mm(0), mm(0), mm(0)])
        corners = [(40, 0), (50, 0), (50, 10), (40, 10)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            se.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="P", geometry="line", start=(mm(a[0]), mm(a[1])),
                   end=(mm(b[0]), mm(b[1])))
        se.line("AxL", (30, 5, -20), (30, 5, 20))
        r = se.run("CAD.REVOLVE", profile="P", base="Blk", groove=True, axis="AxL.Edge1", project_axis=True,
                   body=True, name="Grv")
        groove = se.doc.getObject("Grv")
        result = groove.getParentGeoFeatureGroup().Shape if groove is not None else None
        # the 10 x 10 section at x 40..50 turns about x = 30: the ring x 10..20 from it, inside the block at
        # z 0..10 except where it leaves the 100 mm square (radius 20 reaches x 50 on the axis line: inside)
        removed = 200000.0 - result.Volume if result is not None else float("nan")
        check(r.succeeded and groove.ProjectAxis and abs(removed - TORUS) <= 1e-6 * TORUS,
              f"groove with project_axis removes the torus ({removed:.4f} vs {TORUS:.4f})")
    finally:
        se.close()


main()
if _failures:
    print("RESULT: FAIL (%d failed)" % len(_failures), flush=True)
elif _not_run:
    print("RESULT: PARTIAL (0 failed, %d not run: no ProjectAxis in this build)" % len(_not_run), flush=True)
else:
    print("RESULT: PASS (0 failed)", flush=True)
