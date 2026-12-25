# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 30, runtime: what the facade must refuse, or say plainly (F-16-3 to 6, 9 to 11, 18 to 20)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from p38_l30_support import Rig, mm  # noqa: E402

PYTHON = re.compile(r"Error:|object is not|invalid literal|enumeration in|internal error|has no attribute|Quantity\(")


def rig():
    made = Rig()
    made.box()
    made.box("Far", 60)
    made.sketch("Sk")
    made.run("CAD.SKETCH.RECTANGLE", sketch="Sk", points=[[mm(30), mm(30)], [mm(38), mm(36)]])
    made.run("CAD.ASSEMBLY.CREATE", name="Asm")
    result = made.run("CAD.ASSEMBLY.INSERT", assembly="Asm", sources=[{"object": "Far", "name": "LFar"}])
    assert result.succeeded, result.message
    return made


def good(what, operation, **params):
    result = rig().run(operation, **params)
    check(result.succeeded, "control: %s %s" % (what, result.message[:100]))


def refused(what, operation, names="", **params):
    made = rig()
    before, undo = [o.Name for o in made.doc.Objects], made.doc.UndoCount
    result = made.run(operation, **params)
    check(not result.succeeded and names in result.message and not PYTHON.search(result.message)
          and [o.Name for o in made.doc.Objects] == before and made.doc.UndoCount == undo,
          "%s: %s: %s" % (what, "refused" if not result.succeeded else "COMMITTED", result.message[:170]))


# F-16-3 / F-16-4 / F-16-6
good("merge a solid", "CAD.BODY.MERGE", base="Box", tool="Far")
refused("F-16-3 merge an assembly", "CAD.BODY.MERGE", "Asm", base="Box", tool="Asm")
CONE = dict(kind="cone", height=mm(5))
good("a cone with a point", "CAD.PRIMITIVE.CREATE", radius1=mm(0), radius2=mm(2), **CONE)
refused("F-16-4 radius1 -3", "CAD.PRIMITIVE.CREATE", "radius1", radius1=mm(-3), radius2=mm(2), **CONE)
refused("F-16-4 radius2 -2", "CAD.PRIMITIVE.CREATE", "radius2", radius1=mm(3), radius2=mm(-2), **CONE)
good("edit a length", "CAD.FEATURE.EDIT", object="Box", property="Length", value=mm(25))
refused("F-16-4 edit a length to -5", "CAD.FEATURE.EDIT", "Length", object="Box", property="Length", value=mm(-5))
ROW = dict(base="Box", axis="X", count=3)
good("pattern the other way", "CAD.PATTERN.LINEAR", spacing=mm(-25), **ROW)
made = rig()
result = made.run("CAD.PATTERN.LINEAR", spacing=mm(-25), axis2="Y", count2=2, spacing2=mm(-30), **ROW)
box = made.doc.getObject(result.created[0].identifier).Shape.BoundBox if result.succeeded else None
check(box is not None and abs(box.XMin + 50) < 1e-6 and abs(box.YMin + 30) < 1e-6,
      "F-16-6 a grid the other way stands there: %s %s" % (box, result.message[:100]))
refused("F-16-6 spacing 0", "CAD.PATTERN.LINEAR", "spacing", spacing=mm(0), **ROW)
refused("F-16-6 spacing2 0", "CAD.PATTERN.LINEAR", "spacing2", spacing=mm(25), axis2="Y", count2=2, spacing2=mm(0), **ROW)
refused("F-16-6 link spacing 0", "CAD.PATTERN.LINK_LINEAR", "spacing", spacing=mm(0), **ROW)
refused("F-16-6 angle 0", "CAD.PATTERN.CIRCULAR", "angle", base="Box", axis="Z", count=3, angle=Quantity(0.0, "deg"))

# F-16-5: one check for every key that names an object
LAYER = dict(name="L1")
good("a layer over the box", "DRAFT.LAYER", objects=["Box"])
for operation, params in (
        ("DRAFT.LAYER", dict(objects=["Nope"])), ("DRAFT.LAYER", dict(layer="Nope")),
        ("CAD.PAD", dict(profile="Sk", length=mm(5), up_to_body="Nope")),
        ("CAD.SKETCH.CREATE", dict(plane="XY", assembly="Nope")),
        ("CAD.SKETCH.CONSTRAIN", dict(width=mm(5), height=mm(5), assembly="Nope")),
        ("CAD.FEATURE.EDIT", dict(object="Box", reattach_to="Nope")),
        ("CAD.FEATURE.EDIT", dict(object="Box", reattach_replace="Nope")),
        ("PREP.ANALYZE", dict(target="Box", reference="Nope")), ("SEM.INTERFACE.FIND", dict(bodies=["Nope"])),
        ("SEM.SELECTION.SAVE", dict(name="s1", members=["Nope"]))):
    refused("F-16-5 %s %s" % (operation, next(k for k, v in params.items() if v in ("Nope", ["Nope"]))), operation,
            "Nope", **params)

# F-20-6: the picks of a rotating zone
made = rig()
made.run("SEM.VOLUME.CREATE", name="Rotor", members=["Box"], role="rotating_volume")
zone = next(str(i) for i, r in made.regions.regions.items() if r.display_name == "Rotor")
for picks, bad in (({"rotor_bodies": ["Nope"]}, "Nope"), ({"axis_source": "Ghost.Face1"}, "Ghost"),
                   ({"axis_source": "Ghost"}, "Ghost"), ({"axis_source": "Box.Face99"}, "Face99")):
    result = made.run("SEM.VOLUME.SET_CAD_PICKS", region=zone, **picks)
    check(not result.succeeded and bad in result.message, "F-20-6 picks %s: %s" % (picks, result.message[:150]))
result = made.run("SEM.VOLUME.SET_CAD_PICKS", region=zone, rotor_bodies=["Far"], axis_source="Far.Face1")
check(result.succeeded, "control: picks that exist %s" % result.message[:100])

# F-16-9 / F-16-10
good("constrain a new sketch", "CAD.SKETCH.CONSTRAIN", width=mm(9), height=mm(7))
refused("F-16-9 constrain an assembly", "CAD.SKETCH.CONSTRAIN", "Asm", sketch="Asm", width=mm(9), height=mm(7))
refused("F-16-9 constrain a box", "CAD.SKETCH.CONSTRAIN", "Box", sketch="Box", width=mm(9), height=mm(7))
refused("F-16-9 a door in a sketch", "CAD.BIM.OPENING", "Sk", wall="Sk", kind="door")
refused("F-16-9 a door in an assembly", "CAD.BIM.OPENING", "Asm", wall="Asm", kind="door")
WALL = dict(start=[mm(0)] * 3, end=[mm(3000), mm(0), mm(0)])
good("a wall", "CAD.BIM.WALL", **WALL)
refused("F-16-10 ifc_type", "CAD.BIM.WALL", "Nonsense", ifc_type="Nonsense", **WALL)
refused("F-16-10 skip text", "CAD.PATTERN.LINEAR", "abc", spacing=mm(25), skip="abc", **ROW)
refused("F-16-10 no targets", "CAD.DATUM.BBOX", "targets", targets=[])
refused("F-16-10 empty parameter name", "PARAM.REGISTER", "name", name="")

# F-16-11
for name in ("Box", "Sk"):
    made = rig()
    item = made.doc.getObject(name)
    shown = item.Visibility
    made.run("CAD.FEATURE.SUPPRESS", object=name)
    made.doc.undo()
    check(shown and item.Visibility, "%s: %s is shown again after suppress and Undo" % ("F-16-11" if name == "Sk" else "control", name))

# F-16-4: Edit follows the rules Set has for the size of a BIM element
made = rig()
slab = made.doc.getObject(made.run("CAD.BIM.STRUCTURE", kind="slab", position=[mm(0)] * 3).artifacts[-1].payload["object"])
for size, right in ((0.0001, False), (700, True)):
    result = made.run("CAD.FEATURE.EDIT", object=slab.Name, property="Height", value=mm(size))
    top, height = slab.Shape.BoundBox.ZMax, slab.Height.Value
    check(result.succeeded == right and abs(top) < 1e-6 and height == (size if right else 200),
          "F-16-4 a slab edited to %s mm: %s, %s mm, top at %.4f" % (size, result.message[:90], height, top))

# F-16-18
for operation, params in (("CAD.SKETCH.ATTACH", {"sketch": "Sk"}), ("CAD.SKETCH.REORIENT", {"sketch": "Sk"}),
                          ("CAD.ASSEMBLY.SOLVE", {"assembly": "Asm"}), ("CAD.FEATURE.EDIT", {"object": "Box"}),
                          ("SEM.REVIEW.ACCEPT_ALL", {}), ("PARAM.REGENERATE", {})):
    made = rig()
    undo = made.doc.UndoCount
    result = made.run(operation, **params)
    check(made.doc.UndoCount == undo and result.message != "committed",
          "F-16-18 %s with nothing to do says so: %s, %d undo step(s)" % (operation, result.message[:110], made.doc.UndoCount - undo))

# F-16-19 / F-16-20
ANGLE = Quantity(30.0, "deg")
EDGE = dict(base="Box", edges=[1], distance=mm(2))
good("chamfer by distance and angle", "CAD.CHAMFER", mode="distance_angle", angle=ANGLE, **EDGE)
refused("F-16-19 angle without its mode", "CAD.CHAMFER", "distance_angle", angle=ANGLE, **EDGE)
steps = [{"id": "s%d" % i, "operation": "CAD.PRIMITIVE.CREATE", "params": {"kind": "box", "length": mm(5)}} for i in range(6)]
steps[3]["params"]["length"] = Quantity(float("nan"), "mm")
result = rig().run("CAD.BATCH", steps=steps)
check(not result.succeeded and "length" in result.message and len(result.message) < 250,
      "F-16-20: a batch with NaN is refused in %d characters: %s" % (len(result.message), result.message[:120]))
control = rig().run("CAD.BATCH", steps=steps[:2])
check(control.succeeded, "control: the batch without NaN %s" % control.message[:100])
finish("p38_l30_refusals_check")
