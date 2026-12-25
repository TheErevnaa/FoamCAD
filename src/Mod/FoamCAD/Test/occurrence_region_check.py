# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-24-8: a sketch region drawn on a moved component of an assembly and pulled.

The pull found the component as its body, built a solid of its own from it outside the assembly and hid the component;
the part did not change. It is refused by name with the way to edit the part, and nothing changes. Controls: the same
region as a new body, and the region on the part itself.

Run:  foamcadcmd Test/occurrence_region_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import V, check, close, finish, mm  # noqa: E402
from p38_env import Session, section  # noqa: E402

import FoamApp  # noqa: E402

PLACES = {"moved": FoamApp.Placement(V(150, 30, 40), FoamApp.Rotation()),
          "moved and turned": FoamApp.Placement(V(150, 30, 40), FoamApp.Rotation(V(1, 2, 0), 35))}


def scene(place, attached, in_assembly=False):
    """The part, a component of it at `place`, and a sketch of a 20 x 10 rectangle on the component's top face."""
    import Part

    env = Session("Region")
    env.must("CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=mm(100), width=mm(50), height=mm(20))
    env.must("CAD.ASSEMBLY.CREATE", name="Asm")
    env.must("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Plate", name="Occ")
    doc = env.doc
    doc.Occ.Placement = place
    doc.recompute()
    sketch = doc.addObject("Sketcher::SketchObject", "Region")
    corners = [V(10, 10, 0), V(30, 10, 0), V(30, 20, 0), V(10, 20, 0)]
    for start, end in zip(corners, corners[1:] + corners[:1]):
        sketch.addGeometry(Part.LineSegment(start, end))
    if in_assembly:
        doc.Asm.addObject(sketch)
    if attached:
        top = max(range(6), key=lambda i: doc.Plate.Shape.Faces[i].CenterOfMass.z)
        sketch.AttachmentSupport = [(doc.Occ, (f"Face{top + 1}",))]
        sketch.MapMode = "ObjectXY"
        sketch.AttachmentOffset.Base = V(0, 0, 20)
    else:
        sketch.Placement = place.multiply(FoamApp.Placement(V(0, 0, 20), FoamApp.Rotation()))
    doc.recompute()
    return env


def solids(doc):
    return sorted(o.Name for o in doc.Objects if o.isDerivedFrom("Part::Feature") and o.Shape.Solids)


def refused(title, place, attached, in_assembly, params):
    env = scene(place, attached, in_assembly)
    doc = env.doc
    known, volume = solids(doc), doc.Occ.Shape.Volume
    result = env.run("DIRECT.PULL.SKETCH_REGION", quiet=True, base="Region", **params)
    check(not result.succeeded and "Occ is a component of Asm" in result.message and "Double-click" in result.message,
          f"{title}: refused with the way to edit the part ({result.message[:200]})")
    check(solids(doc) == known, f"{title}: no solid is added ({solids(doc)})")
    check(doc.Occ.Visibility and doc.Region.Visibility and close(doc.Occ.Shape.Volume, volume, 1e-6),
          f"{title}: the component and the sketch are as they were")


def new_body(place, in_assembly):
    env = scene(place, False, in_assembly)
    doc = env.doc
    env.must("DIRECT.PULL.SKETCH_REGION", base="Region", distance=mm(15), result_policy="new_body", name="Boss",
             target_body="Occ")  # the panel may still name it
    check(close(doc.Boss.Shape.Volume, 3000, 1e-6) and doc.Occ.Visibility,
          f"control, new body: volume {doc.Boss.Shape.Volume:.3f}, the component is still shown")


def on_the_part(given, volume):
    env = scene(PLACES["moved"], False)
    doc = env.doc
    doc.Plate.Visibility = True  # Insert hides it
    doc.Region.Placement = FoamApp.Placement(V(0, 0, 20), FoamApp.Rotation())
    doc.recompute()
    env.must("DIRECT.PULL.SKETCH_REGION", base="Region", **given)
    check(close(doc.Occ.Shape.Volume, volume, 1e-3) and not doc.Plate.Visibility,
          f"control, on the part {given}: the component follows ({doc.Occ.Shape.Volume:.1f}, meant {volume})")


def hidden_part():
    env = scene(PLACES["moved"], False)
    doc = env.doc
    doc.Region.Placement = FoamApp.Placement(V(0, 0, 20), FoamApp.Rotation())
    doc.Plate.Visibility = False
    doc.recompute()
    env.must("DIRECT.PULL.SKETCH_REGION", base="Region", distance=mm(15), result_policy="modify", name="Boss")
    check(close(doc.Boss.Shape.Volume, 3000, 1e-6) and close(doc.Occ.Shape.Volume, 100000, 1e-3),
          f"control, where the hidden part stands: a new body ({doc.Boss.Shape.Volume:.1f})")


def other_part(surface, homes, pull):
    """A sketch, or the surface made of it, joined to or cut from a body; `homes`: which of the two are held in a moved
    and turned part (the others are at the top level). Sizes and places are the model's."""
    import Part
    from foamcad.cad.partdesign import world_shape

    env = Session("Parts")
    doc = env.doc
    place = PLACES["moved and turned"]
    part = doc.addObject("App::Part", "Holder")
    part.Placement = place
    box, sketch = doc.addObject("Part::Feature", "Box"), doc.addObject("Sketcher::SketchObject", "Region")
    box.Shape = Part.makeBox(100, 50, 20)
    corners = [V(10, 10, 0), V(30, 10, 0), V(30, 20, 0), V(10, 20, 0)]
    for start, end in zip(corners, corners[1:] + corners[:1]):
        sketch.addGeometry(Part.LineSegment(start, end))
    sketch.Placement.Base = V(0, 0, 20)
    for obj, name in ((box, "body"), (sketch, "sketch")):
        if name in homes:
            part.addObject(obj)
        else:
            obj.Placement = place.multiply(obj.Placement)
    doc.recompute()
    base = "Region"
    if surface:
        env.must("CAD.SKETCH.REGION.SYNC", source="Region")
        base = next(o.Name for o in doc.Objects if getattr(o, "SourceSketch", None) is sketch)
    title = f"{'surface' if surface else 'sketch'}, {' and '.join(homes)} in a part, {pull}"
    given = dict(distance=mm(15), result_policy="join") if pull == "Join" else dict(distance=mm(-5), result_policy="cut")
    if surface:
        given["faces"] = [1]
    env.must("DIRECT.PULL.SKETCH_REGION", base=base, target_body="Box", name="Done", **given)
    tool = Part.makeBox(20, 10, 15, V(10, 10, 20)) if pull == "Join" else Part.makeBox(20, 10, 5, V(10, 10, 15))
    want = Part.makeBox(100, 50, 20)
    want = want.fuse(tool) if pull == "Join" else want.cut(tool)
    want.transformShape(place.toMatrix(), True)
    seen = world_shape(doc.Done)
    same = seen.common(want).Volume
    check(close(seen.Volume, want.Volume, 1e-3) and close(same, want.Volume, 1e-2),
          f"{title}: volume {seen.Volume:.2f}, in place {same:.2f}, meant {want.Volume:.2f}")
    check(not doc.Box.Visibility and not doc.getObject(base).Visibility, f"{title}: body and source are used up")


PULLS = {"through all": dict(distance=mm(0), through_all=True), "out": dict(distance=mm(15), result_policy="modify"), "in": dict(distance=mm(-5), result_policy="modify"),
         "Join": dict(distance=mm(15), result_policy="join", target_body="Occ"),
         "Cut": dict(distance=mm(-5), result_policy="cut", target_body="Occ")}
for where, at in PLACES.items():
    for inside in (False, True):
        for pull, given in PULLS.items():
            name = f"{where}, sketch {'in the assembly' if inside else 'outside'}, {pull}"
            section(name, refused, name, at, False, inside, given)
        section(f"{where}, new body", new_body, at, inside)
    section(f"{where}, attached sketch, as a Pad", refused, f"{where}, attached sketch, as a Pad", at, True, False,
            dict(distance=mm(15)))
for given, volume in ((dict(distance=mm(15), result_policy="join", target_body="Plate"), 103000),
                      (PULLS["out"], 103000), (PULLS["in"], 99000)):
    section("on the part", on_the_part, given, volume)
section("the part is hidden", hidden_part)
for from_surface in (False, True):
    for held in (("body",), ("sketch",), ("body", "sketch")):
        for way in ("Join", "Cut"):
            section(f"parts {held} {way}", other_part, from_surface, held, way)
for open_doc in list(FoamApp.listDocuments()):
    FoamApp.closeDocument(open_doc)
finish("occurrence_region_check")
