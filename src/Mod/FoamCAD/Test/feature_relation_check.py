# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: BUG-2498 lasting relations between features (CAD.RELATION.CREATE / LIST / DELETE).

Expected values are closed-form:

- concentric: revolve B (axis Z through (3, 4)) made concentric with revolve A (axis Z through the origin) has its
  axis through (0, 0); A's axis moved to (2, 1) moves B's there (its circular edges' centres are at x 2, y 1); an
  extrude of a circle sketched at (7, 8) follows the same axis; one undo step; LIST says it holds; it survives save
  and reopen (A moved again to (-1, 5) after reopening moves B); DELETE frees B (its Base keeps (-1, 5) and has no
  expression) and removes the record;
- equal: PadB.LengthFwd follows PadA.LengthFwd (12 -> 17); a length and an angle are refused;
- symmetric: a circle extrude sketched at z 5 along Z is made symmetric about XY (profile at z 0, Symmetric, its
  mirror image about XY coincides: z range -L/2..L/2); a revolve about Z through (2, 1) symmetric about XZ has its
  axis at y 0; a 180 deg revolve is refused;
- tangent: an interpolating spline through (0,0,0) (10,5,0) (20,0,0) whose end is made tangent to +X ends along +X;
- refusals: a box has no axis; an input already driven is refused; a circle off its sketch origin is refused.

Run (FoamCADCmd does not fire __main__): FoamCADCmd -c "import runpy; runpy.run_path(r'<this file>')", or against
src through Plan/artifacts/plan-021-20261111/1CD/src_wrapper.py with FOAMCAD_SRC_CHECK=<this file>.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import register_all as register_params  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def new_facade(doc):
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)
    register_params(facade)
    return facade


doc = FoamApp.newDocument("FeatureRelations")
doc.UndoMode = 1
facade = new_facade(doc)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def payload(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def near(a, b, tol=1e-6):
    return a is not None and abs(a - b) <= tol


def refused(label, result, *words):
    text = (getattr(result, "message", "") or "").lower()
    check(label, not result.succeeded and all(w.lower() in text for w in words), text[:200])


def face(points):
    return Part.Face(Part.makePolygon([V(*p) for p in points] + [V(*points[0])]))


def revolve(name, profile_pts, base, angle=360.0):
    profile = doc.addObject("Part::Feature", name + "Profile")
    profile.Shape = face(profile_pts)
    obj = doc.addObject("Part::Revolution", name)
    obj.Source, obj.Axis, obj.Base, obj.Angle, obj.Solid = profile, V(0, 0, 1), V(*base), angle, True
    return obj


def circle_sketch(name, at, radius, centre=(0, 0)):
    sketch = doc.addObject("Sketcher::SketchObject", name)
    sketch.Placement = FoamApp.Placement(V(*at), FoamApp.Rotation())
    sketch.addGeometry(Part.Circle(V(centre[0], centre[1], 0), V(0, 0, 1), radius), False)
    return sketch


def extrude(name, sketch, length):
    obj = doc.addObject("Part::Extrusion", name)
    obj.Base, obj.DirMode, obj.LengthFwd, obj.Solid = sketch, "Normal", length, True
    return obj


def circle_centres(obj):
    return [e.Curve.Center for e in obj.Shape.Edges if type(e.Curve).__name__ == "Circle"]


def axis_through(obj, x, y):
    centres = circle_centres(obj)
    return bool(centres) and all(near(c.x, x, 1e-6) and near(c.y, y, 1e-6) for c in centres)


def engine(obj):
    return {p.lstrip("."): e for p, e in (obj.ExpressionEngine or ())}


# ------------------------------------------------------------------ fixture
rev_a = revolve("RevA", [(20, 0, 0), (30, 0, 0), (30, 0, 10), (20, 0, 10)], (0, 0, 0))
rev_b = revolve("RevB", [(40, 0, 20), (50, 0, 20), (50, 0, 30), (40, 0, 30)], (3, 4, 0))
sk_e = circle_sketch("SkE", (7, 8, 40), 2)
pad_e = extrude("PadE", sk_e, 5)
box = doc.addObject("Part::Box", "Box")
doc.recompute()

# ------------------------------------------------------------------ concentric
before = len(doc.UndoNames)
r = run("CAD.RELATION.CREATE", kind="concentric", features=["RevA", "RevB", "PadE"], name="Coaxial")
info = payload(r, "feature_relation") if r.succeeded else None
check("concentric created", info is not None and info["kind"] == "concentric", getattr(r, "message", ""))
check("one undo step", r.succeeded and len(doc.UndoNames) - before == 1, str(doc.UndoNames[before:]))
check("RevB's axis now through (0, 0)", axis_through(rev_b, 0, 0), str([tuple(c) for c in circle_centres(rev_b)]))
check("PadE's circle now on the axis (0, 0)", axis_through(pad_e, 0, 0), str([tuple(c) for c in circle_centres(pad_e)]))
check("RevB.Base.x / .y are expressions of RevA's",
      engine(rev_b).get("Base.x") == "RevA.Base.x" and engine(rev_b).get("Base.y") == "RevA.Base.y", str(engine(rev_b)))
r = run("CAD.FEATURE.SET", object="RevA", property="Base", value=[Quantity(2.0, "mm"), Quantity(1.0, "mm"),
                                                                   Quantity(0.0, "mm")])
check("moving the master's axis commits", r.succeeded, getattr(r, "message", ""))
check("RevB follows RevA's axis to (2, 1)", axis_through(rev_b, 2, 1), str([tuple(c) for c in circle_centres(rev_b)]))
check("PadE follows RevA's axis to (2, 1)", axis_through(pad_e, 2, 1), str([tuple(c) for c in circle_centres(pad_e)]))
r = run("CAD.RELATION.LIST")
rows = (payload(r, "feature_relations") or {}).get("relations", []) if r.succeeded else []
check("LIST shows it, holding", any(row["relation"] == "Coaxial" and row["holds"] for row in rows), str(rows))
refused("an input already driven is refused",
        run("CAD.RELATION.CREATE", kind="concentric", features=["PadE", "RevB"]), "already driven")
refused("a box has no axis", run("CAD.RELATION.CREATE", kind="concentric", features=["Box", "RevB"]), "no axis")
sk_off = circle_sketch("SkOff", (0, 0, 60), 2, centre=(5, 0))
extrude("PadOff", sk_off, 5)
doc.recompute()
refused("a circle off its sketch origin is refused",
        run("CAD.RELATION.CREATE", kind="concentric", features=["RevA", "PadOff"]), "not centred")

# ------------------------------------------------------------------ equal
pad_a = extrude("PadA", circle_sketch("SkA", (100, 0, 0), 3), 12)
pad_b = extrude("PadB", circle_sketch("SkB", (120, 0, 0), 3), 4)
doc.recompute()
r = run("CAD.RELATION.CREATE", kind="equal", sizes=["PadA.LengthFwd", "PadB.LengthFwd"], name="SameLength")
check("equal created; PadB is 12 long", r.succeeded and near(float(pad_b.LengthFwd), 12.0), getattr(r, "message", ""))
pad_a.LengthFwd = 17
doc.recompute()
check("PadB follows PadA to 17", near(float(pad_b.LengthFwd), 17.0), str(pad_b.LengthFwd))
refused("a length and an angle are refused",
        run("CAD.RELATION.CREATE", kind="equal", sizes=["PadA.LengthFwd", "RevA.Angle"]), "one dimension")

# ------------------------------------------------------------------ symmetric
sk_s = circle_sketch("SkS", (200, 0, 5), 2)
pad_s = extrude("PadS", sk_s, 8)
rev_s = revolve("RevS", [(210, 1, 0), (215, 1, 0), (215, 1, 5), (210, 1, 5)], (2, 1, 0))
rev_half = revolve("RevHalf", [(230, 0, 0), (235, 0, 0), (235, 0, 5), (230, 0, 5)], (0, 0, 0), angle=180.0)
doc.recompute()
r = run("CAD.RELATION.CREATE", kind="symmetric", feature="PadS", plane="XY")
bb = pad_s.Shape.BoundBox
check("symmetric extrude about XY: z -4..4", r.succeeded and near(bb.ZMin, -4.0) and near(bb.ZMax, 4.0),
      getattr(r, "message", "") or str((bb.ZMin, bb.ZMax)))
r = run("CAD.RELATION.CREATE", kind="symmetric", feature="RevS", plane="XZ")
check("symmetric revolve about XZ: axis at y 0", r.succeeded and near(rev_s.Base.y, 0.0), getattr(r, "message", ""))
refused("a half revolve is refused", run("CAD.RELATION.CREATE", kind="symmetric", feature="RevHalf", plane="XZ"),
        "full revolution")

# ------------------------------------------------------------------ tangent
r = run("CAD.CURVE.CREATE", kind="spline", name="Path",
        points=[[Quantity(float(c), "mm") for c in p] for p in ((0, 0, 0), (10, 5, 0), (20, 0, 0))])
check("path spline created", r.succeeded, getattr(r, "message", ""))
r = run("CAD.RELATION.CREATE", kind="tangent", curve="Path", end="end", direction="+x")
path = doc.getObject("Path")
tangent = path.Shape.Edges[-1].tangentAt(path.Shape.Edges[-1].LastParameter) if path is not None else None
check("the path's end runs along +X", r.succeeded and tangent is not None and near(tangent.normalize().x, 1.0, 1e-9),
      getattr(r, "message", "") or str(tangent))

check("the spline made without a tangent got EndTangent", path is not None and "EndTangent" in path.PropertiesList)
r = run("CAD.RELATION.CREATE", kind="tangent", curve="Path", end="start", along="RevA")
start = path.Shape.Edges[0].tangentAt(path.Shape.Edges[0].FirstParameter) if path is not None else None
check("the path's start runs along RevA's axis (+Z)", r.succeeded and start is not None
      and near(start.normalize().z, 1.0, 1e-9), getattr(r, "message", "") or str(start))

# ------------------------------------------------------------------ oblique master (amendment 2)
rev_o = revolve("RevO", [(300, 0, 0), (305, 0, 0), (305, 0, 5), (300, 0, 5)], (0, 0, 0))
rev_o.Axis = V(1, 0, 1)
rev_p = revolve("RevP", [(330, 0, 0), (335, 0, 0), (335, 0, 5), (330, 0, 5)], (3, 3, 0))
doc.recompute()
r = run("CAD.RELATION.CREATE", kind="concentric", features=["RevO", "RevP"])
check("a revolve takes an oblique master's whole axis", r.succeeded and (rev_p.Axis - rev_o.Axis).Length < 1e-9
      and (rev_p.Base - rev_o.Base).Length < 1e-9, getattr(r, "message", "") or str((rev_p.Base, rev_p.Axis)))
sk_q = circle_sketch("SkQ", (0, 0, 400), 2)
extrude("PadQ", sk_q, 5)
doc.recompute()
refused("an extrude on an oblique master's axis is refused",
        run("CAD.RELATION.CREATE", kind="concentric", features=["RevO", "PadQ"]), "not along x, y or z")

# ------------------------------------------------------------------ parameters and inspection
r = run("PARAM.REGISTER", name="len_b", value=Quantity(9.0, "mm"))
refused("PARAM.BIND onto an input a relation drives is refused",
        run("PARAM.BIND.PROPERTY", parameter="len_b", object="PadB", property="LengthFwd"), "driven by the relation")
from foamcad.agent.inspection import inspect_document  # noqa: E402

found = next((o for o in inspect_document(doc)["objects"] if o["id"] == "SameLength"), {})
check("document_inspect says what the relation is", found.get("relation", {}).get("kind") == "equal",
      str(found.get("relation")))

# ------------------------------------------------------------------ save / reopen, then delete
target = os.path.join(tempfile.mkdtemp(prefix="foamcad_rel_"), "relations.FCStd")
doc.saveAs(target)
FoamApp.closeDocument(doc.Name)
doc = FoamApp.openDocument(target)
facade = new_facade(doc)
rev_a, rev_b = doc.getObject("RevA"), doc.getObject("RevB")
check("the relation record survives reopening", doc.getObject("Coaxial") is not None)
rev_a.Base = V(-1, 5, 0)
doc.recompute()
check("after reopening RevB still follows RevA (-1, 5)", axis_through(rev_b, -1, 5),
      str([tuple(c) for c in circle_centres(rev_b)]))
r = run("CAD.RELATION.DELETE", relation="Coaxial")
check("delete commits", r.succeeded, getattr(r, "message", ""))
check("the record is gone", doc.getObject("Coaxial") is None)
check("RevB keeps (-1, 5) and is free", near(rev_b.Base.x, -1.0) and near(rev_b.Base.y, 5.0)
      and "Base.x" not in engine(rev_b), str((tuple(rev_b.Base), engine(rev_b))))
rev_a.Base = V(9, 9, 0)
doc.recompute()
check("RevB no longer follows RevA", near(rev_b.Base.x, -1.0), str(tuple(rev_b.Base)))

print("feature_relation_check: %d passed, %d failed" % (passed, failed), flush=True)
