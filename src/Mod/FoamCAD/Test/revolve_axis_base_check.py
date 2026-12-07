# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.REVOLVE about an axis off the origin (BUG-2480).

- A 10 x 10 profile at x 40..50 revolved about an axis parallel to Z through (30, 0, 0) (`axis_base`) is
  one valid solid of the analytic volume 2 pi 15 100, as a Part revolution and in a Body (a datum line).
- A direction [1, 0, 1] through (25, 0, 0) gives its Pappus volume.
- Base.x bound with PARAM.BIND.PROPERTY: PARAM.SET + PARAM.REGENERATE moves the axis (the volume follows);
  a value that puts the axis inside the profile is refused, naming the axis and where it crosses.
- A profile that crosses its axis at creation is refused in plain words, not a kernel error.
- CAD.FEATURE.SET edits Base and Axis, and refuses a crossing in plain words.
- In a Body that is moved and turned, the datum line is the axis `partdesign.body_frame` (what the Revolve form
  draws) maps to the world, and the solid turns about it.
- A typed datum line, a straight edge of another object and a sketch line (the references the Revolve form's
  Axis edge pick gives) build about that line, as a Part-path and a Body-path request.
- A binding is applied when it is made (BUG-2484): binding axle_x = 20 to Base.x moves the axis at once (volume
  2 pi 25 100), binding box_len = 25 to a box's Length gives 2500; each bind is one undo step and a following
  PARAM.REGENERATE changes nothing.
- Save / reopen: revolves with axis_base and with a direction, bound and unbound, in a Body and outside, keep
  their BREP digest after reopen and recompute, and a bound parameter still drives its revolve.
- BUG-2485: in that moved, turned Body, a vertex picked at a world point W (taken into the Body's coordinates
  as the Revolve form does, `partdesign.into_body_frame`) gives an axis through W in the world; a picked edge's
  direction gives an axis along it; a picked edge of an object outside the Body (axis "Peg.Edge1") is bound
  into the Body and the solid turns about that edge where it is, following it when it moves.
- Calls without axis_base give the shape they gave before (the BREP digest printed here matches the one the
  build's own foamcad prints: run this file once with FOAMCAD_FROM_BUILD=1 and compare the "digest" lines).

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/revolve_axis_base_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import hashlib
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
if not os.environ.get("FOAMCAD_FROM_BUILD"):
    sys.path.insert(0, str(_HERE))
    for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
        del sys.modules[_name]  # test-hygiene-ok: a development run swaps in this tree's foamcad

import FoamApp  # noqa: E402

from foamcad.agent import persistence as history  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.cad.partdesign import body_frame, into_body_frame  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import load_from_document, save_to_document  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

TORUS = 2 * math.pi * 15.0 * 100.0  # the 10 x 10 section at mean radius 15
passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    return bool(condition)


def mm(v):
    return Quantity(float(v), "mm")


def point(x, y=0.0, z=0.0):
    return [mm(x), mm(y), mm(z)]


class Session:
    def __init__(self, name, doc=None, regions=None, graph=None, journal=None):
        self.doc = doc if doc is not None else FoamApp.newDocument(name)
        self.doc.UndoMode = 1
        self.regions = regions if regions is not None else RegionTable()
        self.facade = Facade(document=self.doc, graph=graph or RevisionGraph(root_actor="user"),
                             regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=journal if journal is not None else OperationJournal())
        register_all(self.facade)
        register_param(self.facade)

    def run(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head,
                                           uuid4().hex, params))

    def rect(self, name, x0, x1, z0=0.0, z1=10.0):
        """A closed rectangle in the XZ plane: sketch x is world X, sketch y is world Z."""
        self.run("CAD.SKETCH.CREATE", name=name, plane="XZ", position=point(0))
        corners = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            self.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=(mm(a[0]), mm(a[1])),
                     end=(mm(b[0]), mm(b[1])))
        return name

    def solid(self, name):
        obj = self.doc.getObject(name)
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            return None
        return shape

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def committed(result):
    return getattr(result, "succeeded", False)


def volume_ok(shape, expected, label):
    good = shape is not None and shape.isValid() and len(shape.Solids) == 1
    volume = shape.Volume if good else float("nan")
    return check("%s: one valid solid, volume %.4f (analytic %.4f)" % (label, volume, expected),
                 good and abs(volume - expected) <= 1e-6 * expected)


def digest(shape):
    return hashlib.sha1(shape.exportBrepToString().encode()).hexdigest()[:16] if shape is not None else None


def plain_crossing(message, axis_words):
    text = str(message or "")
    return "crosses its revolve axis" in text and axis_words in text and "BRep_API" not in text


def unchanged_calls():
    se = Session("RevolveUnchanged")
    try:
        se.rect("P", 40, 50)
        se.run("CAD.REVOLVE", profile="P", axis="Z", name="Plain")
        se.rect("Q", 0, 10)
        se.run("CAD.REVOLVE", profile="Q", axis="Z", angle=Quantity(90.0, "deg"), name="Quarter")
        for name in ("Plain", "Quarter"):
            shape = se.solid(name)
            print("digest %s %s volume %.9f" % (name, digest(shape), shape.Volume if shape else float("nan")),
                  flush=True)
        check("an old call (axis Z, no axis_base) is a Part revolution with Base at the origin",
              se.doc.getObject("Plain").TypeId == "Part::Revolution"
              and se.doc.getObject("Plain").Base.Length == 0.0)
        volume_ok(se.solid("Plain"), 2 * math.pi * 45.0 * 100.0, "axis Z through the origin")
    finally:
        se.close()


def off_origin():
    se = Session("RevolveOffOrigin")
    try:
        se.rect("P", 40, 50)
        r = se.run("CAD.REVOLVE", profile="P", axis="Z", axis_base=point(30), name="Wheel")
        obj = se.doc.getObject("Wheel")
        check("axis Z through (30, 0, 0) commits (%s)" % (r.message or "ok"), committed(r))
        check("Base is (30, 0, 0) on the Part revolution", obj is not None and obj.Base == FoamApp.Vector(30, 0, 0))
        volume_ok(se.solid("Wheel"), TORUS, "Z through (30, 0, 0)")

        se.rect("T", 40, 50)
        r = se.run("CAD.REVOLVE", profile="T", axis=[1, 0, 1], axis_base=point(25), name="Tilted")
        distance = abs((20.0 * 1 - 5.0 * 1)) / math.sqrt(2.0)  # centroid (45, 0, 5) from the line (25 + t, 0, t)
        check("a direction [1, 0, 1] commits (%s)" % (r.message or "ok"), committed(r))
        volume_ok(se.solid("Tilted"), 2 * math.pi * distance * 100.0, "direction [1, 0, 1] through (25, 0, 0)")

        se.rect("B", 40, 50)
        r = se.run("CAD.REVOLVE", profile="B", axis="Z", axis_base=point(30), body=True, name="InBody")
        line = se.doc.getObject("InBodyAxis")
        check("in a Body the axis is a datum line InBodyAxis through (30, 0, 0) (%s)" % (r.message or "ok"),
              committed(r) and line is not None and line.Placement.Base == FoamApp.Vector(30, 0, 0))
        feature = se.doc.getObject("InBody")
        volume_ok(getattr(feature, "AddSubShape", None) if feature is not None else None, TORUS,
                  "PartDesign revolution about the datum line")
    finally:
        se.close()


def bound_base():
    se = Session("RevolveBound")
    try:
        se.rect("P", 40, 50)
        se.run("CAD.REVOLVE", profile="P", axis="Z", axis_base=point(30), name="Wheel")
        r1 = se.run("PARAM.REGISTER", name="axle_x", dimension="length", unit="mm", value=mm(30))
        r2 = se.run("PARAM.BIND.PROPERTY", parameter="axle_x", object="Wheel", property="Base.x")
        check("PARAM.BIND.PROPERTY Base.x (%s; %s)" % (r1.message or "ok", r2.message or "ok"),
              committed(r1) and committed(r2))
        r3 = se.run("PARAM.SET", parameter="axle_x", value=mm(20))
        r4 = se.run("PARAM.REGENERATE")
        obj = se.doc.getObject("Wheel")
        x = obj.Base.x if obj is not None else None
        check("PARAM.SET 20 + PARAM.REGENERATE moves the axis to x = 20 (%s; %s; Base.x %s)"
              % (r3.message or "ok", r4.message or "ok", x), committed(r4) and x is not None and abs(x - 20) < 1e-12)
        volume_ok(se.solid("Wheel"), 2 * math.pi * 25.0 * 100.0, "after the axis moved to x = 20")
        se.run("PARAM.SET", parameter="axle_x", value=mm(45))
        r5 = se.run("PARAM.REGENERATE")
        print("  regenerate into the profile: %s" % r5.message, flush=True)
        check("an axis moved inside the profile (x = 45) is refused, naming the axis and where",
              not committed(r5) and plain_crossing(r5.message, "the Z axis through (45, 0, 0) mm"))
        se.run("PARAM.SET", parameter="axle_x", value=mm(30))
        r6 = se.run("PARAM.REGENERATE")
        volume_ok(se.solid("Wheel"), TORUS, "set back to x = 30 (%s)" % (r6.message or "ok"))
    finally:
        se.close()


def refusals():
    se = Session("RevolveCrossing")
    try:
        se.rect("C", -10, 10)
        r = se.run("CAD.REVOLVE", profile="C", axis="Z", name="Crossed")
        print("  crossing at creation: %s" % r.message, flush=True)
        check("a profile across the Z axis is refused in plain words (axis, from, to)",
              not committed(r) and plain_crossing(r.message, "the Z axis through (0, 0, 0) mm")
              and "from (0, 0, 0) to (0, 0, 10) mm" in str(r.message))
        se.rect("D", 40, 50)
        r = se.run("CAD.REVOLVE", profile="D", axis="Z", axis_base=point(45), name="Crossed2")
        check("axis_base inside the profile is refused in plain words (%s)" % r.message,
              not committed(r) and plain_crossing(r.message, "the Z axis through (45, 0, 0) mm"))
        r = se.run("CAD.REVOLVE", profile="D", axis="Z", axis_base=point(45), body=True, name="Crossed3")
        check("... and in a Body too (%s)" % r.message,
              not committed(r) and plain_crossing(r.message, "crosses its revolve axis"))
        se.rect("E", 0, 10)
        r = se.run("CAD.REVOLVE", profile="E", axis="Z", name="Touching")
        volume_ok(se.solid("Touching"), math.pi * 100.0 * 10.0, "a profile touching its axis (not crossing) builds")
        r = se.run("CAD.REVOLVE", profile="D", axis="V_Axis", axis_base=point(30), name="Refused")
        check("axis_base with a sketch axis is refused (%s)" % r.message,
              not committed(r) and "axis_base goes with axis X, Y, Z or a direction" in str(r.message))
        r = se.run("CAD.REVOLVE", profile="D", axis=[0, 0, 0], name="Zero")
        check("a zero direction is refused (%s)" % r.message, not committed(r) and "not all zero" in str(r.message))
    finally:
        se.close()


def feature_set():
    se = Session("RevolveFeatureSet")
    try:
        se.rect("P", 40, 50)
        se.run("CAD.REVOLVE", profile="P", axis="Z", axis_base=point(30), name="Wheel")
        r = se.run("CAD.FEATURE.SET", object="Wheel", property="Base", value=point(20))
        check("CAD.FEATURE.SET Base [20, 0, 0] (%s)" % (r.message or "ok"), committed(r))
        volume_ok(se.solid("Wheel"), 2 * math.pi * 25.0 * 100.0, "after FEATURE.SET Base x = 20")
        r = se.run("CAD.FEATURE.SET", object="Wheel", property="Base", value=point(45))
        check("FEATURE.SET Base into the profile is refused in plain words (%s)" % r.message,
              not committed(r) and plain_crossing(r.message, "the Z axis through (45, 0, 0) mm")
              and se.doc.getObject("Wheel") is not None and abs(se.doc.getObject("Wheel").Base.x - 20) < 1e-12)
        r = se.run("CAD.FEATURE.SET", object="Wheel", property="Axis", value=[1, 0, 1])
        distance = abs(25.0 * 1 - 5.0 * 1) / math.sqrt(2.0)  # centroid (45, 0, 5) from the line (20 + t, 0, t)
        check("CAD.FEATURE.SET Axis [1, 0, 1] (%s)" % (r.message or "ok"), committed(r))
        volume_ok(se.solid("Wheel"), 2 * math.pi * distance * 100.0, "after FEATURE.SET Axis [1, 0, 1]")
    finally:
        se.close()


def on_line(p, base, direction):
    """The distance of point `p` from the line through `base` along unit `direction`."""
    offset = p - base
    return (offset - direction * offset.dot(direction)).Length


def moved_body():
    se = Session("RevolveMovedBody")
    try:
        frame = FoamApp.Placement(FoamApp.Vector(100, 50, 20), FoamApp.Rotation(FoamApp.Vector(1, 1, 0), 35))
        body = se.doc.addObject("PartDesign::Body", "Moved")
        body.Placement = frame
        body.addObject(se.doc.getObject(se.rect("P", 40, 50)))
        se.doc.recompute()
        r = se.run("CAD.REVOLVE", profile="P", axis="Z", axis_base=point(30), body=True, name="Turned")
        line = se.doc.getObject("TurnedAxis")
        expected = body_frame(se.doc.getObject("P"))
        drawn_base = expected.multVec(FoamApp.Vector(30, 0, 0))
        drawn_dir = expected.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        world = line.getGlobalPlacement() if line is not None else None
        line_base = world.Base if world is not None else None
        line_dir = world.Rotation.multVec(FoamApp.Vector(0, 0, 1)) if world is not None else None
        check("in a moved, turned Body the datum line is the axis body_frame maps to the world (%s; %s vs %s)"
              % (r.message or "ok", line_base, drawn_base),
              committed(r) and world is not None and (line_base - drawn_base).Length < 1e-9
              and (line_dir - drawn_dir).Length < 1e-12 and body_frame(None, body) == frame)
        shape = body.Shape
        volume_ok(shape, TORUS, "the moved Body's solid")
        centre = shape.Solids[0].CenterOfMass if shape is not None and shape.Solids else None
        gap = on_line(centre, drawn_base, drawn_dir) if centre is not None else float("nan")
        check("the solid turns about that world line (centre of mass %.2e mm off it)" % gap, gap < 1e-6)
    finally:
        se.close()


def bug2485():
    frame = FoamApp.Placement(FoamApp.Vector(100, 50, 20), FoamApp.Rotation(FoamApp.Vector(1, 1, 0), 35))
    z = FoamApp.Vector(0, 0, 1)
    for case in ("vertex", "direction", "edge"):
        se = Session("Revolve2485" + case)
        try:
            body = se.doc.addObject("PartDesign::Body", "Moved")
            body.Placement = frame
            body.addObject(se.doc.getObject(se.rect("P", 40, 50)))
            peg = se.doc.addObject("Part::Box", "Peg")  # outside the Body; its Edge1 is on the Body's x = 30 line
            peg.Length = peg.Width = peg.Height = 5
            peg.Placement = frame.multiply(FoamApp.Placement(FoamApp.Vector(30, 0, -20), FoamApp.Rotation()))
            se.doc.recompute()
            edge = peg.Shape.Edge1
            w = peg.Shape.Vertex1.Point  # the world point a vertex pick gives (Peg is top level)
            along = (edge.Vertexes[1].Point - edge.Vertexes[0].Point).normalize()
            profile = se.doc.getObject("P")
            if case == "edge":
                r = se.run("CAD.REVOLVE", profile="P", axis="Peg.Edge1", body=True, name="ByEdge")
                link = se.doc.getObject("ByEdge").ReferenceAxis if committed(r) else None
                check("a picked edge outside the moved Body is bound into it (%s; ReferenceAxis %s)"
                      % (r.message or "ok", (link[0].Name, link[0].TypeId, link[1]) if link else None),
                      link is not None and link[0].TypeId == "PartDesign::SubShapeBinder"
                      and link[0].Support[0][0] == peg and link[1] == ["Edge1"])
                shape = body.Shape
                volume_ok(shape, TORUS, "about the picked edge in the moved Body")
                gap = on_line(shape.Solids[0].CenterOfMass, w, along) if shape.Solids else float("nan")
                check("the solid turns about that edge where it is in the world (centre %.2e mm off it)" % gap,
                      gap < 1e-6)
                peg.Placement = frame.multiply(FoamApp.Placement(FoamApp.Vector(25, 0, -20), FoamApp.Rotation()))
                se.doc.recompute()
                volume_ok(body.Shape, 2 * math.pi * 20.0 * 100.0, "the edge moved to the Body's x = 25: the axis follows")
                continue
            local, turned = into_body_frame(profile, None, (w.x, w.y, w.z),
                                            (along.x, along.y, along.z) if case == "direction" else None)
            axis = [round(c, 12) for c in turned] if case == "direction" else "Z"
            name = "By" + case.capitalize()
            r = se.run("CAD.REVOLVE", profile="P", axis=axis, axis_base=point(*local), body=True, name=name)
            line = se.doc.getObject(name + "Axis")
            world = line.getGlobalPlacement() if line is not None else None
            gap = on_line(w, world.Base, world.Rotation.multVec(z)) if world is not None else float("nan")
            parallel = abs(abs(world.Rotation.multVec(z).dot(along)) - 1.0) if world is not None else float("nan")
            check("BUG-2485: the axis built from a %s picked at W = %s passes through W in the world "
                  "(%.3e mm off; along the pick %.1e; axis_base %s; %s)"
                  % (case, w, gap, parallel, tuple(round(c, 6) for c in local), r.message or "ok"),
                  committed(r) and gap < 1e-6 and (case != "direction" or parallel < 1e-12))
            volume_ok(body.Shape, TORUS, "about the %s pick in the moved Body" % case)
        finally:
            se.close()


def axis_binder_life():
    """BUG-2487 item 2: the life cycle of the hidden `<name>AxisBinder` a picked edge outside the Body makes."""
    from types import SimpleNamespace

    from foamcad.agent.macro import replay
    from foamcad.publish.handlers import _export_objects
    from foamcad.query.read_models import ReadModels

    frame = FoamApp.Placement(FoamApp.Vector(100, 50, 20), FoamApp.Rotation(FoamApp.Vector(1, 1, 0), 35))
    steps = [{"op": "CAD.REVOLVE", "params": {"profile": "P", "axis": "Peg.Edge1", "body": True, "name": "ByEdge"}}]

    def setup(se):
        body = se.doc.addObject("PartDesign::Body", "Moved")
        body.Placement = frame
        body.addObject(se.doc.getObject(se.rect("P", 40, 50)))
        for name, x in (("Peg", 30), ("Peg2", 25)):  # Edge1 on the Body's x = 30 / x = 25 line
            peg = se.doc.addObject("Part::Box", name)
            peg.Length = peg.Width = peg.Height = 5
            peg.Placement = frame.multiply(FoamApp.Placement(FoamApp.Vector(x, 0, -20), FoamApp.Rotation()))
        se.doc.recompute()
        undo0 = se.doc.UndoCount
        report = replay(steps, se.run)
        return report, se.doc.UndoCount - undo0

    def binders(se):
        return sorted(o.Name for o in se.doc.Objects if o.TypeId == "PartDesign::SubShapeBinder")

    def axis(se):
        link = se.doc.getObject("ByEdge").ReferenceAxis
        return (link[0].Name, list(link[1])) if link else None

    names = []
    for run in range(2):
        se = Session("RevolveBinderLife%d" % run)
        try:
            report, steps_taken = setup(se)
            names.append(sorted(o.Name for o in se.doc.Objects))
            if run == 1:
                check("(e) a replay of the same steps gives the same object names (%s)" % report.message,
                      report.ok and names[0] == names[1])
                continue
            check("(a) the revolve and its binder are one undo step (%d; %s)" % (steps_taken, binders(se)),
                  report.ok and steps_taken == 1 and binders(se) == ["ByEdgeAxisBinder"])
            se.doc.undo()
            se.doc.recompute()
            check("(a) undo removes both (%s, ByEdge %s)" % (binders(se), se.doc.getObject("ByEdge")),
                  not binders(se) and se.doc.getObject("ByEdge") is None)
            se.doc.redo()
            se.doc.recompute()
            check("(a) redo restores both (%s, axis %s)" % (binders(se), axis(se)),
                  binders(se) == ["ByEdgeAxisBinder"] and axis(se) == ("ByEdgeAxisBinder", ["Edge1"]))
            volume_ok(se.doc.getObject("Moved").Shape, TORUS, "(a) after redo, about Peg's edge")
            binder = se.doc.getObject("ByEdgeAxisBinder")
            rows = ReadModels(document=se.doc, graph=se.facade._graph, regions=se.regions).document_inventory()
            rows = {row["name"]: row for row in (rows.get("payload") or rows)["objects"]}
            exported = [o.Name for o in _export_objects(SimpleNamespace(
                document=se.doc, command=SimpleNamespace(params={}, command_id="PUBLISH.STEP")))]
            row, peg = rows["ByEdgeAxisBinder"], rows["Peg"]
            check("(d) the binder is hidden, inside Moved, no solid and not top level in document_inspect (%s: "
                  "is_top_level %s, solid_count %s, used_by %s); Peg stays a top-level body (%s); the STEP export "
                  "bodies are %s" % (binder.TypeId, row["is_top_level"], row["solid_count"], row["used_by"],
                                     peg["is_top_level"], exported),
                  binder.Visibility is False and binder.getParentGeoFeatureGroup().Name == "Moved"
                  and row["is_top_level"] is False and not row["solid_count"] and peg["is_top_level"] is True
                  and "ByEdgeAxisBinder" not in exported and sorted(exported) == ["Moved", "Peg", "Peg2"])
            r = se.run("CAD.FEATURE.EDIT", object="ByEdge", reattach_property="ReferenceAxis", reattach_to="Peg2")
            check("(c) a re-pick to Peg2 retargets the one binder (%s; %s, its support %s)"
                  % (r.message, binders(se), [(o.Name, list(s)) for o, s in binder.Support]),
                  committed(r) and binders(se) == ["ByEdgeAxisBinder"] and binder.Support[0][0].Name == "Peg2"
                  and axis(se) == ("ByEdgeAxisBinder", ["Edge1"]))
            volume_ok(se.doc.getObject("Moved").Shape, 2 * math.pi * 20.0 * 100.0, "(c) about Peg2's edge (x = 25)")
            z = next(f for f in se.doc.getObject("Moved").Origin.OriginFeatures if f.Role == "Z_Axis")
            r = se.run("CAD.FEATURE.EDIT", object="ByEdge", reattach_property="ReferenceAxis", reattach_to=z.Name)
            check("(c) a re-pick to the Body's Z axis removes the binder (%s; %s, axis %s)"
                  % (r.message, binders(se), axis(se)), committed(r) and not binders(se) and axis(se)[0] == z.Name)
            volume_ok(se.doc.getObject("Moved").Shape, math.pi * (50 ** 2 - 40 ** 2) * 10, "(c) about the Body's Z")
            se.doc.undo()
            se.doc.undo()
            se.doc.recompute()
            check("(c) undoing both re-picks brings the binder back on Peg (%s)" % binders(se),
                  binders(se) == ["ByEdgeAxisBinder"]
                  and se.doc.getObject("ByEdgeAxisBinder").Support[0][0].Name == "Peg")
            r = se.run("CAD.DELETE", objects=["Peg"])
            check("(f) deleting Peg, which the axis is bound to, is refused in plain words naming the revolve (%s)"
                  % r.message, not committed(r) and "ByEdge (its revolve axis)" in str(r.message)
                  and se.doc.getObject("Peg") is not None)
            r = se.run("CAD.DELETE", objects=["ByEdge"])
            check("(b) deleting the revolve takes its binder along (%s; binders %s, Moved holds %s)"
                  % (r.message, binders(se), [o.Name for o in se.doc.getObject("Moved").Group]),
                  committed(r) and not binders(se) and se.doc.getObject("ByEdge") is None
                  and [o.Name for o in se.doc.getObject("Moved").Group] == ["P"])
            se.doc.undo()
            se.doc.recompute()
            check("(b) undo brings both back (%s)" % binders(se),
                  binders(se) == ["ByEdgeAxisBinder"] and se.doc.getObject("ByEdge") is not None)
            r = se.run("CAD.DELETE", objects=["Moved"], operands=True)
            left = sorted(o.Name for o in se.doc.Objects)
            check("(b) deleting the Body with operands takes its features and binder, and keeps Peg and Peg2, which "
                  "the binder only read (%s; left %s)" % (r.message, left),
                  committed(r) and left == ["Peg", "Peg2"])
        finally:
            se.close()


def suffixed_axis_binder():
    """BUG-2548: a revolve the document renamed on creation (Revolution -> Revolution001) still takes its axis
    binder along when deleted; the binder is tied by its FoamCADAxisHelper tag, not by the requested name."""
    se = Session("RevolveSuffixedBinder")
    try:
        body = se.doc.addObject("PartDesign::Body", "Body")
        body.addObject(se.doc.getObject(se.rect("P", 40, 50)))
        peg = se.doc.addObject("Part::Box", "Peg")
        peg.Length = peg.Width = peg.Height = 5
        peg.Placement = FoamApp.Placement(FoamApp.Vector(30, 0, -20), FoamApp.Rotation())
        se.doc.addObject("App::FeaturePython", "Revolution")  # takes the requested name first
        se.doc.recompute()
        r = se.run("CAD.REVOLVE", profile="P", axis="Peg.Edge1", body=True, name="Revolution")
        revolves = [o for o in se.doc.Objects if o.TypeId == "PartDesign::Revolution"]
        binders = [o.Name for o in se.doc.Objects if o.TypeId == "PartDesign::SubShapeBinder"]
        name = revolves[0].Name if revolves else None
        check("BUG-2548: the revolve is renamed by the document and makes one axis binder (%s; %s, binders %s)"
              % (r.message or "ok", name, binders),
              committed(r) and name not in (None, "Revolution") and len(binders) == 1)
        r = se.run("CAD.DELETE", objects=[name])
        left = [o.Name for o in se.doc.Objects if o.TypeId == "PartDesign::SubShapeBinder"]
        check("BUG-2548: deleting the renamed revolve removes it and its binder in one step (%s; binders left %s)"
              % (r.message or "ok", left), committed(r) and se.doc.getObject(name) is None and not left)
    finally:
        se.close()


def picked_axes():
    """The references the Axis edge box gives (`Gui.commands.axis_edge_ref`: a datum line pick 'DL.Line' is
    'DL.Edge1'; an edge or a sketch line pick is itself), typed, on the Part and the Body path."""
    for body in (False, True):
        se = Session("RevolvePicks%d" % body)
        extra = {"body": True} if body else {}
        where = "in a Body" if body else "outside a Body"
        try:
            se.run("CAD.DATUM.CREATE", kind="axis", position=point(30), name="DL", **extra)
            se.run("CAD.PRIMITIVE.CREATE", kind="box", name="Other", length=mm(5), width=mm(5), height=mm(5))
            se.run("CAD.SKETCH.CREATE", name="AxSk", plane="XZ", position=point(0))
            se.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="AxSk", geometry="line", start=(mm(30), mm(0)),
                   end=(mm(30), mm(10)))
            for ref, radius, label in (("DL.Edge1", 15.0, "a datum line"),
                                       ("Other.Edge1", 45.0, "a straight edge of another object (the Z axis)"),
                                       ("AxSk.Edge1", 15.0, "a sketch line")):
                name = "About" + ref.partition(".")[0]
                profile = se.rect("P" + name, 40, 50)
                r = se.run("CAD.REVOLVE", profile=profile, axis=ref, name=name, **extra)
                feature = se.doc.getObject(name)
                volume_ok(getattr(feature, "AddSubShape", None) if committed(r) else None,
                          2 * math.pi * radius * 100.0, "about %s %s (%s; %s)" % (label, where, ref, r.message or "ok"))
        finally:
            se.close()


def bind_on_creation():
    """BUG-2484: PARAM.BIND.PROPERTY writes the parameter's value to the target and rebuilds, in one undo step."""
    se = Session("RevolveBindApply")
    try:
        se.rect("P", 40, 50)
        se.run("CAD.REVOLVE", profile="P", axis="Z", axis_base=point(30), name="Wheel")
        se.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(10), height=mm(10))
        se.run("PARAM.REGISTER", name="axle_x", dimension="length", unit="mm", value=mm(20))
        se.run("PARAM.REGISTER", name="box_len", dimension="length", unit="mm", value=mm(25))
        cases = (("axle_x", "Wheel", "Base.x", 20.0, 2 * math.pi * 25.0 * 100.0),
                 ("box_len", "Box", "Length", 25.0, 25.0 * 10.0 * 10.0))
        for parameter, obj, prop, value, volume in cases:
            undo0 = se.doc.UndoCount
            r = se.run("PARAM.BIND.PROPERTY", parameter=parameter, object=obj, property=prop)
            target = se.doc.getObject(obj)
            got = target.Base.x if prop == "Base.x" else float(target.Length)
            check("bind %s -> %s.%s commits (%s) and the target reads %g (got %g), one undo step (%d)"
                  % (parameter, obj, prop, r.message or "ok", value, got, se.doc.UndoCount - undo0),
                  committed(r) and abs(got - value) < 1e-9 and se.doc.UndoCount - undo0 == 1)
            volume_ok(se.solid(obj), volume, "%s after binding %s = %g" % (obj, parameter, value))
        before = {n: digest(se.solid(n)) for n in ("Wheel", "Box")}
        r = se.run("PARAM.REGENERATE")
        check("a PARAM.REGENERATE after the binds changes nothing (%s): Wheel.Base.x = %g, Box.Length = %g, "
              "digests kept" % (r.message or "ok", se.doc.getObject("Wheel").Base.x,
                                float(se.doc.getObject("Box").Length)),
              {n: digest(se.solid(n)) for n in ("Wheel", "Box")} == before
              and se.doc.getObject("Wheel").Base.x == 20.0 and float(se.doc.getObject("Box").Length) == 25.0)
    finally:
        se.close()


def save_reopen():
    se = Session("RevolveSaveReopen")
    try:
        se.rect("A", 40, 50)
        se.run("CAD.REVOLVE", profile="A", axis="Z", axis_base=point(30), name="PartBase")
        se.rect("B", 40, 50)
        se.run("CAD.REVOLVE", profile="B", axis=[1, 0, 1], axis_base=point(25), name="PartDirBound")
        se.rect("C", 40, 50)
        se.run("CAD.REVOLVE", profile="C", axis="Z", axis_base=point(30), body=True, name="BodyBase")
        se.rect("D", 40, 50)
        se.run("CAD.REVOLVE", profile="D", axis=[0, 0, 1], axis_base=point(30), body=True, name="BodyBound")
        se.run("PARAM.REGISTER", name="dir_x", dimension="length", unit="mm", value=mm(25))
        se.run("PARAM.BIND.PROPERTY", parameter="dir_x", object="PartDirBound", property="Base.x")
        se.run("PARAM.REGISTER", name="body_x", dimension="length", unit="mm", value=mm(30))
        se.run("PARAM.BIND.PROPERTY", parameter="body_x", object="BodyBoundAxis", property="Placement.Base.x")
        names = ("PartBase", "PartDirBound", "BodyBase", "BodyBound")
        before = {n: digest(se.solid(n)) for n in names}
        check("four revolves built (axis_base / a direction, bound / unbound, Part / Body): %s" % before,
              all(before.values()))
        save_to_document(se.doc, se.regions)
        history.save_to_document(se.facade)
        path = str(Path(tempfile.mkdtemp(prefix="bug2480_")) / "revolve2480.FCStd")
        se.doc.saveAs(path)
        se.close()
        doc2 = FoamApp.openDocument(path)
        graph, journal = history.load_from_document(doc2)
        se = Session("", doc=doc2, regions=load_from_document(doc2), graph=graph, journal=journal)
        for obj in doc2.Objects:
            obj.touch()
        doc2.recompute()
        for n in names:
            check("%s keeps its digest after save, reopen and recompute (%s)" % (n, digest(se.solid(n))),
                  digest(se.solid(n)) == before[n])
        r = se.run("PARAM.SET", parameter="dir_x", value=mm(20), rebuild=True)
        distance = abs(25.0 - 5.0) / math.sqrt(2.0)  # centroid (45, 0, 5) from the line (20 + t, 0, t)
        volume_ok(se.solid("PartDirBound"), 2 * math.pi * distance * 100.0,
                  "after reopen dir_x = 20 still drives the direction revolve's Base.x (%s)" % (r.message or "ok"))
        r = se.run("PARAM.SET", parameter="body_x", value=mm(20), rebuild=True)
        feature = doc2.getObject("BodyBound")
        volume_ok(getattr(feature, "AddSubShape", None), 2 * math.pi * 25.0 * 100.0,
                  "after reopen body_x = 20 still drives the Body revolve's datum line (%s)" % (r.message or "ok"))
    finally:
        se.close()


started = time.time()
for step in (unchanged_calls, off_origin, bound_base, refusals, feature_set, moved_body, bug2485, axis_binder_life,
             suffixed_axis_binder, picked_axes,
             bind_on_creation, save_reopen):
    try:
        step()
    except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
        import traceback

        traceback.print_exc()
        check("%s ran without an exception (%s)" % (step.__name__, exc), False)
print("revolve_axis_base_check: %d pass / %d fail (%.1f s)" % (passed, failed, time.time() - started), flush=True)
