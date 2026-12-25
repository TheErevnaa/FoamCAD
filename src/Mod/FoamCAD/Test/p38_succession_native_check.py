# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-4, F-10-5: a result that replaces its source takes over what belongs to the part and what points at it.

The part keeps its identity when a feature is put on it: material, density, part number, revision, description, custom
properties, comment, colours (also of single faces and edges), protected faces, the folder and layer it is in. Its place
in an assembly goes along too: one body drawn, one row in the parts list, its mass, saved configurations, exploded
states, joints; and linked copies follow every command that replaces it. A copy (Mirror, Pattern, Scale with copy)
takes material, density and colours but not the part number. CAD.MEASURE weighs a part by its library material.

Run:  foamcadcmd Test/p38_succession_native_check.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import V, check, close, finish, mm  # noqa: E402
from p38_env import DRAFT, FILLET, HOLE, PULL, REPLACES, SCALE, Session, flat, hole, payload, section  # noqa: E402

import FoamApp  # noqa: E402

KEPT = {"FoamCADMaterial": "Aluminium 6061", "FoamCADMaterialId": "aluminium_6061_t6", "FoamCADDensity": 2700.0,
        "FoamCADDescription": "base plate", "FoamCADPartNumber": "PN-7", "FoamCADRevision": "C",
        "FoamCADCustomProperties": {"Supplier": "Acme"}, "Label2": "a remark", "FoamCADTransparency": 20,
        "FoamCADLineWidth": 3.0}
#: a copy is another part: it has no number, revision or remark of its own yet
IDENTITY = ("FoamCADPartNumber", "FoamCADRevision", "FoamCADDescription", "FoamCADCustomProperties", "Label2")
COPIED = {key: value for key, value in KEPT.items() if key not in IDENTITY}


COPIES = {
    "Mirror": ("CAD.MIRROR", lambda doc: dict(base="Plate", plane="YZ"), "Mirror"),
    "Pattern": ("CAD.PATTERN.LINEAR", lambda doc: dict(base="Plate", axis="X", count=3, spacing=mm(120)), "LinearPattern"),
    "Scale with copy": ("CAD.SCALE", lambda doc: dict(target="Plate", factor=2.0, copy=True), "Plate_Scaled"),
}


def plate(*others):
    env = Session("Succession")
    env.must("CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=mm(100), width=mm(50), height=mm(20))
    for name, size in others:
        env.must("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size[0]), width=mm(size[1]), height=mm(size[2]))
    return env


def dressed():
    """The plate with all that a user can give it, its folder and its layer."""
    import Draft

    env = plate(("Tool", (20, 20, 60)))
    doc = env.doc
    doc.Tool.Placement.Base = V(-5, -5, -5)
    doc.recompute()
    env.must("CAD.MATERIAL.SET", objects=["Plate"], material="Aluminium 6061")
    env.must("CAD.PART.PROPERTIES.SET", objects=["Plate"], description="base plate", part_number="PN-7", revision="C",
             custom={"Supplier": "Acme"})
    env.must("CAD.PART.PROPERTIES.SET", objects=["Tool"], part_number="TOOL-1")
    env.must("CAD.OBJECT.RENAME", object="Plate", comment="a remark")
    env.must("CAD.APPEARANCE.SET", objects=["Plate"], color="#00ff00", transparency=20)
    env.must("CAD.APPEARANCE.SET", objects=["Plate"], color="#ff0000", faces=[flat(doc.Plate, "z", 20)])
    env.must("CAD.APPEARANCE.SET", objects=["Plate"], edge_color="#0000ff", line_width=3)
    known = {o.Name for o in doc.Objects}
    env.must("CAD.GROUP.ASSIGN", group="Folder", objects=["Plate"])
    folder = next(o for o in doc.Objects if o.Name not in known and o.TypeId == "App::DocumentObjectGroup")
    env.must("PREP.PROTECT", target="Plate", faces=[flat(doc.Plate, "z", 0)], label="keep")
    layer = Draft.make_layer("Layer")
    layer.Group = [doc.Plate]
    doc.recompute()
    return env, folder, layer


def colours(obj):
    return tuple(getattr(obj, "FoamCADColor", ()))[:3], tuple(getattr(obj, "FoamCADEdgeColor", ()))[:3]


def red_faces(obj):
    """How high in the body the faces painted red lie: 0 the bottom, 1 the top."""
    box = obj.Shape.BoundBox
    out = []
    for entry in getattr(obj, "FoamCADFaceColors", None) or []:
        number, colour = str(entry).split(":", 1)
        if colour.upper().startswith("#FF0000"):
            out.append(round((obj.Shape.Faces[int(number) - 1].CenterOfMass.z - box.ZMin) / box.ZLength, 3))
    return out


def carries(title, obj, wanted):
    for key, value in wanted.items():
        now = getattr(obj, key, None)
        check(now == value or isinstance(value, float) and bool(now) and close(now, value, 1e-6),
              f"{title}: {key} is {value!r} ({now!r})")
    check(colours(obj) == ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), f"{title}: colour and edge colour ({colours(obj)})")


def weigh(env, name, **more):
    result = env.must("CAD.MEASURE", target=name, **more)
    return next((a.payload["mass_kg"] for a in result.artifacts if "mass_kg" in a.payload), None)


def replaced(title, command, params, name):
    env, folder, layer = dressed()
    doc = env.doc
    env.must(command, **params(doc))
    obj = doc.getObject(name)
    carries(title, obj, KEPT)
    check(red_faces(obj) == [1.0], f"{title}: the top is still the red face ({red_faces(obj)})")
    if title != "Scale":
        check("bbox" in str(getattr(obj, "FoamCADProtected", "")), f"{title}: the bottom is still protected")
    for label, group in (("folder", folder), ("layer", layer)):
        members = [o.Name for o in group.Group]
        check(name in members, f"{title}: the result is in the {label} ({members})")
    mass, meant = weigh(env, name), obj.Shape.Volume * 2700e-9
    check(mass is not None and close(mass, meant, 1e-6), f"{title}: mass {mass}, meant {meant:.5f} kg")
    doc.undo()
    doc.recompute()
    groups = [[o.Name for o in group.Group] for group in (folder, layer)]
    check(doc.getObject(name) is None and groups == [["Plate"], ["Plate"]],
          f"{title}: one Undo gives the part back to its folder and layer ({groups})")
    carries(f"{title}, undone", doc.Plate, KEPT)


def copied(title, command, params, name):
    env, _folder, _layer = dressed()
    env.must(command, **params(env.doc))
    obj = env.doc.getObject(name)
    carries(title, obj, COPIED)
    number = getattr(obj, "FoamCADPartNumber", "")
    check(not number, f"{title}: no part number ({number!r})")
    carries(f"{title}, its source", env.doc.Plate, KEPT)


def deleted():
    env, folder, layer = dressed()
    env.must(FILLET[0], **FILLET[1](env.doc))
    env.must("CAD.DELETE", objects=["Fillet"])
    carries("Fillet deleted", env.doc.Plate, KEPT)
    groups = [[o.Name for o in group.Group] for group in (folder, layer)]
    check(groups == [["Plate"], ["Plate"]], f"Fillet deleted: folder and layer have the part again ({groups})")


def density():
    env = Session("Density")
    for name in ("Library", "Typed"):
        env.must("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(100), width=mm(100), height=mm(100))
    env.must("CAD.MATERIAL.SET", objects=["Library"], material="Aluminium 6061")
    for name, more, meant in (("Library", {}, 2.7), ("Library", {"density": 1000.0}, 1.0), ("Typed", {"density": 2700.0}, 2.7)):
        mass = weigh(env, name, **more)
        check(mass is not None and close(mass, meant, 1e-9), f"Measure {name} {more}: {mass} kg, meant {meant}")
    check(weigh(env, "Typed") is None, "Measure: a body without a material has no mass")


def assembly(own):
    """Plate and a lid above it; the plate is a member itself or a linked copy."""
    env = plate(("Lid", (100, 50, 5)))
    env.must("CAD.MATERIAL.SET", objects=["Plate", "Lid"], material="Aluminium 6061")
    env.must("CAD.PART.METADATA.SET", objects=["Plate"], part_number="PN-7")
    env.must("CAD.ASSEMBLY.CREATE", name="Asm")
    env.must("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Lid", name="LidOcc", position=[mm(0), mm(0), mm(60)])
    if own:
        env.doc.Asm.addObject(env.doc.Plate)
    else:
        env.must("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Plate", name="PlateOcc")
    env.doc.recompute()
    return env, "Plate" if own else "PlateOcc"


def member(own, title, command, params, name):
    from foamcad.drawing import assembly_handlers as AH

    label = f"{title} on {'a member' if own else 'the source of a linked copy'}"
    env, part = assembly(own)
    doc = env.doc
    env.must("CAD.ASSEMBLY.CONFIG.SAVE", assembly="Asm", name="PlateOnly", visible=[part])
    env.must("CAD.ASSEMBLY.EXPLODE", assembly="Asm", name="Out", moves=[{"objects": [part], "offset": [mm(0), mm(0), mm(-70)]}])
    if command:
        env.must(command, **params(doc))
    volume = doc.getObject(name).Shape.Volume
    drawn = AH.drawn_members(doc.Asm)
    check(len(drawn) == 2 and any(close(o.Shape.Volume, volume, 1e-3) for o in drawn),
          f"{label}: the assembly draws the result and the lid ({[o.Name for o in drawn]})")
    rows = sorted((r.get("part_number") or "", r.get("quantity"), r.get("material")) for r in AH.bom_for(doc.Asm))
    check(rows == [("", 1, "Aluminium 6061"), ("PN-7", 1, "Aluminium 6061")],
          f"{label}: the parts list has the plate once, as PN-7 ({rows})")
    mass = payload(env.must("CAD.ASSEMBLY.MASS", assembly="Asm"), "assembly_mass").get("total_mass_kg")
    meant = (volume + 25000) * 2700e-9
    check(mass is not None and close(mass, meant, 1e-5), f"{label}: mass {mass}, meant {meant:.5f} kg")
    env.must("CAD.ASSEMBLY.CONFIG.APPLY", assembly="Asm", name="PlateOnly")
    drawn = AH.drawn_members(doc.Asm)
    check(len(drawn) == 1 and close(drawn[0].Shape.Volume, volume, 1e-3),
          f"{label}: the saved configuration shows the result only ({[o.Name for o in drawn]})")
    env.must("CAD.ASSEMBLY.CONFIG.APPLY", assembly="Asm", name="Out")
    drawn = [(o.Name, round(o.Shape.BoundBox.ZMin)) for o in AH.drawn_members(doc.Asm)]
    check(sorted(z for _name, z in drawn) == [-70, 60], f"{label}: the exploded state moves the result ({drawn})")


def joint(title, command, params, name):
    env, _part = assembly(True)
    doc = env.doc
    env.must("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Fixed", reference1="LidOcc.Face5", reference2="Plate.Face6")
    if command:
        env.must(command, **params(doc))
    doc.LidOcc.Placement.Base = V(0, 0, 200)
    doc.recompute()
    env.must("CAD.ASSEMBLY.SOLVE", assembly="Asm")
    height = doc.getObject(name).Shape.BoundBox.ZMax
    check(close(height, 200, 1e-6), f"joint, {title}: the visible body goes with the lid (top at {height:.3f}, meant 200)")


def follows(title, command, params, name, wanted=True):
    import Part

    env = plate(("Tool", (20, 20, 60)))
    doc = env.doc
    doc.Tool.Placement.Base = V(-5, -5, -5)
    doc.addObject("Part::Feature", "Sheet").Shape = Part.makeBox(1, 200, 200, V(40, -50, -50)).Faces[0]
    doc.recompute()
    env.must("CAD.ASSEMBLY.CREATE", name="Asm")
    env.must("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Plate", name="Occ")
    env.must(command, **params(doc))
    meant = doc.getObject(name).Shape if wanted else doc.Plate.Shape
    now = doc.Occ.Shape
    check(close(now.Volume, meant.Volume, 1e-3) and close(now.BoundBox.XMin, meant.BoundBox.XMin, 1e-6),
          f"linked copy, {title}: V {now.Volume:.1f} from x {now.BoundBox.XMin:.1f}, meant {meant.Volume:.1f} from {meant.BoundBox.XMin:.1f}")
    doc.undo()
    doc.recompute()
    check(doc.Occ.LinkedObject is doc.Plate and close(doc.Occ.Shape.Volume, 100000, 1e-3), f"linked copy, {title}: Undo")


def drilled(where, body):
    """F-6-17: a hole on a face of the part or of an occurrence that is moved and turned; every occurrence has it."""
    title = f"hole on the {where}, {'in a Body' if body else 'no Body'}"
    env = plate()
    doc = env.doc
    env.must("CAD.ASSEMBLY.CREATE", name="Asm")
    for name, z in (("Occ", 100), ("Second", 200)):
        env.must("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Plate", name=name, position=[mm(0), mm(0), mm(z)])
    doc.Occ.Placement = FoamApp.Placement(V(7, 5, 100), FoamApp.Rotation(V(0, 0, 1), 90))
    doc.recompute()
    obj = doc.Plate if where == "part" else doc.Occ
    at = obj.Placement.multVec(V(20, 15, 20))
    known = {o.Name for o in doc.Objects}
    env.must("CAD.HOLE", base=obj.Name, face="Face%d" % flat(obj, "z", obj.Shape.BoundBox.ZMax), body=body,
             position=[mm(at.x), mm(at.y), mm(at.z)], diameter=mm(10), end_condition="through_all")
    for occ in (doc.Occ, doc.Second):
        axis = [occ.Placement.inverse().multVec(f.Surface.Center) for f in occ.Shape.Faces if hasattr(f.Surface, "Radius")]
        check(len(axis) == 1 and close(axis[0].x, 20, 1e-6) and close(axis[0].y, 15, 1e-6) and occ.Visibility,
              f"{title}: {occ.Name} is drilled at 20, 15 of the part ({axis})")
    seen = [o.Name for o in doc.Objects if o.Name not in known and o.isDerivedFrom("Part::Feature") and o.Visibility
            and o.getParentGeoFeatureGroup() is None]
    check(not seen, f"{title}: no second solid is shown ({seen})")
    doc.undo()
    doc.recompute()
    check(all(close(o.Shape.Volume, 100000, 1e-3) for o in (doc.Occ, doc.Second)), f"{title}: Undo")


def refused(command, params):
    """A tool that cannot be picked on an occurrence says so and changes nothing."""
    env = plate(("Tool", (20, 20, 60)))
    doc = env.doc
    env.must("CAD.ASSEMBLY.CREATE", name="Asm")
    env.must("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Plate", name="Occ", position=[mm(0), mm(0), mm(10)])
    known = [o.Name for o in doc.Objects]
    result = env.run(command, quiet=True, **params)
    check(not result.succeeded and "is a component of Asm" in result.message and doc.Occ.Visibility
          and [o.Name for o in doc.Objects] == known, f"{command} on an occurrence is refused ({result.message[:160]})")


def height(obj):
    box = obj.Shape.optimalBoundingBox(False, False)
    return round(box.ZMin, 2) + 0.0, round(box.ZMax, 2) + 0.0


def hollow(obj):
    """The height of what was cut out of a box: its shell that is not the largest."""
    shells = sorted(obj.Shape.Shells, key=lambda shell: shell.BoundBox.DiagonalLength)
    return round(shells[0].BoundBox.ZMin, 2) + 0.0, round(shells[0].BoundBox.ZMax, 2) + 0.0


MARGIN = {side: mm(100) for side in ("-x", "+x", "-y", "+y", "-z", "+z")}
#: F-25-4, F-25-5. title: how it is made, the height of the part in it before and after Pull by 60
DERIVED = {
    "flow domain": (lambda env: (env.must("CFD.ENCLOSURE.BOX", around=["Wall"], padding=MARGIN),
                                 env.must("CFD.SUBTRACT_OBSTACLE", enclosure="Enclosure", obstacle="Wall")),
                    hollow, (0, 100), (0, 160)),
    "midsurface": (lambda env: env.must("CFD.MIDSURFACE", object="Wall"), height, (0, 100), (0, 160)),
    "refinement box": (lambda env: env.must("CFD.REFINEMENT_VOLUME", around=["Wall"], margin=mm(10)), height, (-10, 110), (-10, 170)),
}


def derived(title, make, measure, before, after):
    import Part
    from foamcad.cfd.handlers import stale_derived_objects

    env = Session("Derived")
    doc = env.doc
    doc.addObject("Part::Feature", "Wall").Shape = Part.makeBox(60, 2, 100)
    doc.recompute()
    make(env)
    name = next(o.Name for o in reversed(doc.Objects) if o.Name.startswith(("FluidDomain", "Midsurface", "Refinement")))

    def state():
        return measure(doc.getObject(name)), [row["object"] for row in stale_derived_objects(doc)]

    check(state() == (before, []), f"{title}: made {state()}")
    result = env.must("DIRECT.PULL.PLANAR", base="Wall", faces=[flat(doc.Wall, "z", 100)], distance=mm(60))
    said = [str(w) for w in result.warnings if "is made with" in str(w)]
    check(state() == (after, []) and len(said) == 1, f"{title}, after Pull: {state()}, meant {after}; {said}")
    pull = result.created[0].identifier
    doc.undo()
    doc.recompute()
    check(state() == (before, []), f"{title}, undone: {state()}")
    doc.redo()
    doc.recompute()
    check(state() == (after, []), f"{title}, redone: {state()}")
    saved = str(Path(tempfile.mkdtemp()) / "derived.foamcad")
    doc.saveAs(saved)
    env.must("CAD.DELETE", objects=[pull])
    check(state() == (before, []), f"{title}, the Pull deleted: {state()}")
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(saved)
    check(state() == (after, []), f"{title}, opened: {state()}")
    doc.getObject(pull).Distance = 40
    doc.recompute()
    meant = ((0, 140), []) if title == "flow domain" else (after, [name])  # the domain is a live cut
    check(state() == meant, f"{title}, opened, the Pull 20 shorter: {state()}, meant {meant}")


def from_another_part(edited):
    """F-21-1: a boolean holds an operand of another part through a hidden stand-in; it goes on to the result too."""
    from foamcad.cfd.handlers import stale_derived_objects

    env = plate(("Tool", (20, 20, 20)))
    doc = env.doc
    for name, body, x in (("PartA", doc.Plate, 0), ("PartB", doc.Tool, 300)):
        part = doc.addObject("App::Part", name)
        part.Placement.Base = V(x, 0, 0)
        part.Group = [body]
    doc.Tool.Placement.Base = V(-290, 10, -5)  # in the plate 15 deep: a blind hole from below
    doc.recompute()
    cut = env.must("CAD.BOOLEAN.CUT", base="Plate", tool="Tool").created[0].identifier

    def state():
        cut_now = doc.getObject(cut)
        stands = [o for o in doc.Objects if getattr(o, "BoundInput", None) is not None]
        return (round(cut_now.Shape.Volume), [row["object"] for row in stale_derived_objects(doc)],
                len(stands), sum(o.Visibility for o in doc.Objects if o.isDerivedFrom("Part::Feature")))

    before = (100 * 50 * 20 - 20 * 20 * 15, [], 1, 1)
    after = ({"Tool": 100 * 50 * 20 - 20 * 20 * 18, "Plate": 100 * 50 * 23 - 20 * 20 * 15}[edited], [], 1, 1)
    check(state() == before, f"made: {state()}, meant {before}")
    top = flat(doc.getObject(edited), "z", {"Tool": 15, "Plate": 20}[edited])
    result = env.must("DIRECT.PULL.PLANAR", base=edited, faces=[top], distance=mm(3))
    said = [str(w) for w in result.warnings if "is made with" in str(w)]
    check(state() == after and len(said) == 1, f"after Pull: {state()}, meant {after}; {result.warnings}")
    pull = result.created[0].identifier
    doc.undo()
    doc.recompute()
    check(state() == before, f"undone: {state()}")
    doc.redo()
    doc.recompute()
    check(state() == after, f"redone: {state()}")
    env.must("CAD.DELETE", objects=[pull])
    check(state() == before, f"the Pull deleted: {state()}")


def not_followed():
    """A wall that is no wall any more: the midsurface stays, the answer says so and it is out of date from then on. A
    boolean of a file from before is out of date and stays as it is."""
    import Part
    from foamcad.cfd.handlers import stale_derived_objects

    env = Session("NotFollowed")
    doc = env.doc
    doc.addObject("Part::Feature", "Wall").Shape = Part.makeBox(60, 2, 100)
    doc.recompute()
    env.must("CFD.MIDSURFACE", object="Wall")
    name = next(o.Name for o in doc.Objects if o.Name.startswith("Midsurface"))
    result = env.must("DIRECT.PULL.PLANAR", base="Wall", faces=[flat(doc.Wall, "y", 2)], distance=mm(80))
    rows = [(row["object"], row["because"]) for row in stale_derived_objects(doc)]
    check(height(doc.getObject(name)) == (0, 100) and any("could not be rebuilt" in str(w) for w in result.warnings)
          and [r[0] for r in rows] == [name], f"no wall any more: the midsurface stays and is out of date ({rows}, {result.warnings})")
    env = plate(("Tool", (20, 20, 60)))
    doc = env.doc
    env.must("DIRECT.PULL.PLANAR", base="Plate", faces=[flat(doc.Plate, "z", 20)], distance=mm(10))
    cut = doc.addObject("Part::Cut", "Old")
    cut.Base, cut.Tool = doc.Plate, doc.Tool
    doc.recompute()
    rows = [(row["object"], row["because"]) for row in stale_derived_objects(doc)]
    check([r[0] for r in rows] == ["Old"] and cut.Base is doc.Plate, f"a boolean of the body before the Pull is out of date ({rows})")


for case, args in REPLACES.items():
    section(case, replaced, case, *args)
for case, args in COPIES.items():
    section(case, copied, case, *args)
section("a result is deleted", deleted)
section("density", density)
for case, args in DERIVED.items():
    section(case, derived, case, *args)
for edited in ("Tool", "Plate"):
    section(f"a boolean over two parts, {edited} edited", from_another_part, edited)
section("not followed", not_followed)
CONTROL = (None, None, "Plate")
for case, args in (("control: no feature", CONTROL), ("Pull", PULL), ("Hole", HOLE)):
    for own_member in (True, False):
        section(f"assembly, {case}, {'member' if own_member else 'linked copy'}", member, own_member, case, *args)
for case, args in (("control: no feature", CONTROL), ("Pull", PULL), ("Fillet", FILLET), ("Hole", HOLE)):
    section("joint, " + case, joint, case, *args)
for case, args in {
        "control: Pull": PULL, "Hole": HOLE, "Hole without a Body": ("CAD.HOLE", lambda doc: hole(doc, body=False), "Hole"),
        "Draft": DRAFT, "Scale": SCALE,
        "Boolean cut": ("CAD.BOOLEAN.CUT", lambda doc: dict(base="Plate", tool="Tool"), "Cut"),
        "Boolean fuse": ("CAD.BOOLEAN.FUSE", lambda doc: dict(base="Plate", tool="Tool"), "Fusion"),
        "Shell": REPLACES["Shell"], "Fillet": FILLET, "Combine": REPLACES["Combine"],
        "Imprint": ("DIRECT.IMPRINT", lambda doc: dict(base="Plate", tool="Sheet"), "Imprint"),
        "Mirror with fuse": ("CAD.MIRROR", lambda doc: dict(base="Plate", plane="YZ", scope="bodies", fuse=True), "MirrorFusion"),
        "control: Mirror as a second body": (*COPIES["Mirror"], False),
        "control: Scale with copy": (*COPIES["Scale with copy"], False)}.items():
    section("linked copy, " + case, follows, case, *args)
for on, in_a_body in (("part", True), ("part", False), ("occurrence", True), ("occurrence", False)):
    section(f"hole on the {on}, {in_a_body}", drilled, on, in_a_body)
for operation, given in {"CAD.BOOLEAN.CUT": dict(base="Occ", tool="Tool"), "CAD.BODY.MERGE": dict(base="Occ", tools=["Tool"], type="fuse"),
                         "CAD.SCALE": dict(target="Occ", factor=2.0)}.items():
    section(operation + " on an occurrence", refused, operation, given)
for open_doc in list(FoamApp.listDocuments()):
    FoamApp.closeDocument(open_doc)
finish("p38_succession_native_check")
