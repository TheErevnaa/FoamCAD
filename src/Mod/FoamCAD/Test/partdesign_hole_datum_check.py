# SPDX-License-Identifier: LGPL-2.1-or-later
"""IA-A-14 / IA-A-10 / IA-A-04: standard holes, datums and Body merge, headless.

- CAD.HOLE with a standard size builds a PartDesign Hole in a Body: ISO
  tapped (tap drill), clearance fit, screw counterbore, countersink, and a
  modelled thread; the legacy hole path still answers a body=False request;
- CAD.DATUM.CREATE makes datum planes, axes, points and coordinate systems:
  PartDesign datums inside a Body, Part datums elsewhere, attached or placed;
- CAD.BODY.MERGE combines Bodies with a PartDesign Boolean.

Run:  foamcadcmd Test/partdesign_hole_datum_check.py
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
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
_failures: list[str] = []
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


class _Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)

    def run(self, command_id, **params):
        _counter[0] += 1
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head,
            idempotency_key=f"hd-{_counter[0]}", params=params))
        if not result.succeeded:
            print(f"    -> {command_id}: {result.message}")
        return result

    def get(self, result, type_id):
        return next((self.doc.getObject(r.identifier) for r in result.created
                     if self.doc.getObject(r.identifier).TypeId == type_id), None)

    def box(self, name, l, w, h, at=(0, 0, 0)):
        r = self.run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(l), width=mm(w),
                     height=mm(h), position=tuple(mm(c) for c in at))
        return r.created[0].identifier


def _top(obj, z):
    return next(f"Face{i}" for i, f in enumerate(obj.Shape.Faces, 1)
                if abs(f.CenterOfMass.z - z) < 1e-6 and abs(f.normalAt(0, 0).z - 1) < 1e-9)


def certify_holes(env: _Env) -> None:
    print("[1] Standard holes as PartDesign Holes (IA-A-14)")
    doc = env.doc
    box = env.box("HoleBlock", 40, 30, 20, at=(100, 0, 0))
    solid = 40 * 30 * 20
    r = env.run("CAD.HOLE", base=box, face=_top(doc.getObject(box), 20), size="M8", hole_type="tapped")
    hole = env.get(r, "PartDesign::Hole")
    if check(r.succeeded and hole is not None, "an M8 tapped hole builds a PartDesign::Hole"):
        body = env.get(r, "PartDesign::Body")
        check(hole.ThreadSize == "M8x1.25" and hole.Threaded and not hole.ModelThread,
              f"bare 'M8' resolves to {hole.ThreadSize}, cosmetic thread")
        check(close(hole.Diameter.Value, 6.8, 1e-9), f"cut at the tap drill {hole.Diameter.Value} == 6.8 mm")
        removed = solid - body.Shape.Volume
        check(close(removed, math.pi * 3.4 ** 2 * 20, 1e-6), f"through all removes {removed:.3f} mm3")
        check(any("cosmetic" in w for w in r.warnings), "the cosmetic thread is reported")
        check(abs(body.Shape.BoundBox.XMin - 100) < 1e-6, "the Body stays where the box was")

        before = body.Shape.Volume
        r = env.run("CAD.HOLE", base=body.Name, face=_top(body, 20), size="M6", hole_type="counterbore",
                    cut_type="ISO 4762", fit="fine", position=(mm(110), mm(8), mm(20)))
        h2 = env.get(r, "PartDesign::Hole")
        if check(r.succeeded and h2 is not None and h2.getParentGeoFeatureGroup() == body,
                 "an ISO 4762 counterbore goes into the same Body"):
            check(h2.HoleCutType == "ISO 4762" and not h2.Threaded and h2.ThreadFit == "Fine",
                  f"cut {h2.HoleCutType}, fit {h2.ThreadFit}, clearance {h2.Diameter.Value} mm")
            check(h2.HoleCutDiameter.Value > h2.Diameter.Value > 6.0,
                  f"counterbore {h2.HoleCutDiameter.Value} > clearance {h2.Diameter.Value} > M6")
            check(body.Shape.Volume < before, "the counterbore removes material")
            placed = [f for f in body.Shape.Faces if f.Surface.TypeId == "Part::GeomCylinder"
                      and abs(f.Surface.Radius - h2.Diameter.Value / 2) < 1e-6]
            check(placed and abs(placed[0].Surface.Center.x - 110) < 1e-6
                  and abs(placed[0].Surface.Center.y - 8) < 1e-6, "the hole sits at position=")

    box = env.box("SinkBlock", 40, 30, 20, at=(0, 100, 0))
    r = env.run("CAD.HOLE", base=box, face=_top(doc.getObject(box), 20), body=True, diameter=mm(5),
                hole_type="countersink", csink_diameter=mm(10), csink_angle=Quantity(90, "deg"),
                end_condition="blind", depth=mm(12), tip_angle=Quantity(118, "deg"))
    h3 = env.get(r, "PartDesign::Hole")
    if check(r.succeeded and h3 is not None, "a plain-diameter countersink with body=True is a PartDesign Hole"):
        check(h3.HoleCutType == "Countersink" and close(h3.HoleCutDiameter.Value, 10)
              and h3.DepthType == "Dimension" and close(h3.Depth.Value, 12) and h3.DrillPoint == "Angled",
              "countersink 10 mm x 90 deg, blind 12 mm, angled drill point")

    box = env.box("ThreadBlock", 30, 30, 20, at=(0, -100, 0))
    plain = doc.getObject(box).Shape.Volume
    r = env.run("CAD.HOLE", base=box, face=_top(doc.getObject(box), 20), size="M10", modelled_thread=True)
    h4 = env.get(r, "PartDesign::Hole")
    if check(r.succeeded and h4 is not None and h4.ModelThread, "modelled_thread=True cuts a real thread"):
        body = env.get(r, "PartDesign::Body")
        drill = plain - math.pi * (h4.Diameter.Value / 2) ** 2 * 20
        check(body.Shape.isValid() and body.Shape.Volume < plain and not close(body.Shape.Volume, drill, 1e-6),
              f"threaded volume {body.Shape.Volume:.2f} differs from a plain drill {drill:.2f}")

    box = env.box("LegacyHole", 20, 20, 10, at=(0, 200, 0))
    r = env.run("CAD.HOLE", base=box, face=_top(doc.getObject(box), 10), diameter=mm(4), body=False)  # BUG-3023
    check(r.succeeded and env.get(r, "Part::Cut") is not None,
          "a diameter hole with body=False keeps the legacy Part::Cut path")
    r = env.run("CAD.HOLE", base=box, face=_top(doc.getObject(box), 10), size="M7.3")
    check(not r.succeeded and "size" in r.message, "an unknown size is refused and lists the sizes")
    r = env.run("CAD.HOLE", base=box, size="M8")
    check(not r.succeeded and "face" in r.message, "a standard hole without face= is refused")


def certify_datums(env: _Env) -> None:
    print("[2] Datum planes, axes, points and coordinate systems (IA-A-10)")
    doc = env.doc
    box = env.box("DatumBlock", 10, 20, 30, at=(0, 0, 500))
    obj = doc.getObject(box)

    r = env.run("CAD.DATUM.CREATE", kind="plane", plane="XY")
    # Datum-tool audit D1: this used to assert the Part::Plane path, which pinned the bug where a
    # World datum plane became a BRep surface that every face-picking tool could select.
    check(r.succeeded and env.get(r, "Part::DatumPlane") is not None
          and env.get(r, "Part::Plane") is None, "a plain datum plane is a Part::DatumPlane, not a Part::Plane surface")

    r = env.run("CAD.DATUM.CREATE", kind="axis", reference=f"{box}.Edge1")
    line = env.get(r, "Part::DatumLine")
    if check(r.succeeded and line is not None, "an axis on an edge outside a Body is a Part::DatumLine"):
        edge = obj.Shape.Edge1
        direction = line.Placement.Rotation.multVec(V(0, 0, 1))
        tangent = edge.tangentAt(edge.FirstParameter)
        check(abs(abs(direction.dot(tangent)) - 1) < 1e-9, f"the axis follows Edge1 ({line.MapMode})")

    r = env.run("CAD.DATUM.CREATE", kind="point", position=(mm(1), mm(2), mm(3)))
    point = env.get(r, "Part::DatumPoint")
    check(r.succeeded and point is not None and (point.Placement.Base - V(1, 2, 3)).Length < 1e-9,
          "a placed point is a Part::DatumPoint at position=")

    r = env.run("CAD.DATUM.CREATE", kind="axis", axis="X", position=(mm(0), mm(5), mm(0)))
    line = env.get(r, "Part::DatumLine")
    check(r.succeeded and line is not None
          and (line.Placement.Rotation.multVec(V(0, 0, 1)) - V(1, 0, 0)).Length < 1e-9,
          "a placed axis points along axis=X")

    r = env.run("CAD.DATUM.CREATE", kind="plane", reference=f"{box}.Face6", offset=mm(5), body=True)
    plane = env.get(r, "PartDesign::Plane")
    if check(r.succeeded and plane is not None, "a plane with body=True is a PartDesign::Plane in a Body"):
        body = plane.getParentGeoFeatureGroup()
        check(body is not None and body.TypeId == "PartDesign::Body" and body.BaseFeature == obj,
              "the box was adopted as the Body's base feature")
        check(abs(plane.getGlobalPlacement().Base.z - 535) < 1e-6,
              f"offset 5 mm above the top face: z {plane.getGlobalPlacement().Base.z:.3f} == 535")
        r = env.run("CAD.DATUM.CREATE", kind="point", reference=f"{box}.Vertex8")
        pd_point = env.get(r, "PartDesign::Point")
        check(r.succeeded and pd_point is not None and pd_point.getParentGeoFeatureGroup() == body,
              "a point on the adopted box goes into its Body as a PartDesign::Point")
        r = env.run("CAD.DATUM.CREATE", kind="lcs", body=body.Name, position=(mm(1), mm(0), mm(0)))
        check(r.succeeded and env.get(r, "PartDesign::CoordinateSystem") is not None,
              "a coordinate system in a named Body")
        other = env.box("Outside", 5, 5, 5, at=(0, 0, -100))
        r = env.run("CAD.DATUM.CREATE", kind="axis", body=body.Name, reference=f"{other}.Edge1")
        check(not r.succeeded and "outside" in r.message, "a PartDesign datum refuses a reference outside its Body")

    r = env.run("CAD.DATUM.CREATE", kind="plane", reference=f"{box}.Face99")
    check(not r.succeeded and "Face99" in r.message, "a missing reference is refused")
    r = env.run("CAD.DATUM.CREATE", kind="sphere")
    check(not r.succeeded and "lcs" in r.message, "an unknown datum kind lists the supported kinds")


def certify_merge(env: _Env) -> None:
    print("[3] Body merge (IA-A-04)")
    doc = env.doc
    a = env.box("MergeA", 20, 20, 20, at=(0, 0, 1000))
    b = env.box("MergeB", 20, 20, 20, at=(10, 0, 1000))
    r = env.run("CAD.BODY.MERGE", base=a, tools=[b])
    merge = env.get(r, "PartDesign::Boolean")
    if check(r.succeeded and merge is not None, "two solids merge into a Body with a PartDesign::Boolean"):
        body = merge.getParentGeoFeatureGroup()
        check(close(body.Shape.Volume, 30 * 20 * 20) and len(body.Shape.Solids) == 1,
              f"fused volume {body.Shape.Volume:.3f} == 12000, one solid")
        check(body.Tip == merge, "the Boolean is the Body's tip")
        tool_body = merge.Group[0].LinkedObject if merge.Group else None
        check(tool_body is not None and tool_body.TypeId == "PartDesign::Body" and not tool_body.Visibility,
              "the tool solid was adopted into its own hidden Body")
        doc.getObject(b).Length = 30
        doc.recompute()
        check(close(body.Shape.Volume, 40 * 20 * 20), "the merge follows an edit of the tool solid")
        # ISSUE-25: moving the base Body after the merge carries the tools along.
        r = env.run("CAD.ASSEMBLY.PLACE", target=body.Name, frame="World", position=(mm(50), mm(0), mm(1000)))
        box = body.Shape.BoundBox
        check(r.succeeded and close(body.Shape.Volume, 40 * 20 * 20) and close(box.XMin, 50) and close(box.XMax, 90),
              f"moving the base Body moves the merged result as one: x {box.XMin:.3f}..{box.XMax:.3f} == 50..90")
        tool_box = tool_body.Shape.BoundBox if tool_body is not None else None
        check(tool_box is not None and close(tool_box.XMin, 60) and close(tool_box.XMax, 90),
              "the hidden tool Body moved with it, onto its part of the result")
        doc.getObject(b).Length = 35
        doc.recompute()
        box = body.Shape.BoundBox
        check(close(body.Shape.Volume, 45 * 20 * 20) and close(box.XMax, 95),
              f"a tool edit after the move lands in place: x max {box.XMax:.3f} == 95")
        r = env.run("CAD.ASSEMBLY.PLACE", target=tool_body.Name, frame="World",
                    position=(mm(tool_body.Placement.Base.x + 5), mm(tool_body.Placement.Base.y),
                              mm(tool_body.Placement.Base.z)))
        box = body.Shape.BoundBox
        check(r.succeeded and close(box.XMax, 100) and close(box.XMin, 50),
              f"a tool move after the base move still follows: x {box.XMin:.3f}..{box.XMax:.3f} == 50..100")

    c = env.box("CutA", 20, 20, 20, at=(0, 100, 1000))
    d = env.box("CutB", 5, 5, 40, at=(5, 105, 990))
    r = env.run("CAD.BODY.MERGE", base=c, tools=[d], type="cut")
    merge = env.get(r, "PartDesign::Boolean")
    check(r.succeeded and merge is not None
          and close(merge.getParentGeoFeatureGroup().Shape.Volume, 8000 - 500), "type=cut subtracts a Body")
    e = env.box("FarA", 5, 5, 5, at=(0, 300, 1000))
    f = env.box("FarB", 5, 5, 5, at=(50, 300, 1000))
    r = env.run("CAD.BODY.MERGE", base=e, tools=[f], type="common")
    check(not r.succeeded, "a common of disjoint Bodies is refused")
    r = env.run("CAD.BODY.MERGE", base=e, tools=[e])
    check(not r.succeeded and "same object" in r.message, "a self-merge is refused")


def main() -> int:
    env = _Env("pd_hole_datum")
    certify_holes(env)
    certify_datums(env)
    certify_merge(env)
    FoamApp.closeDocument(env.doc.Name)

    print("")
    print("PARTDESIGN HOLE/DATUM CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else
                                                "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    return 0 if not _failures else 1


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
