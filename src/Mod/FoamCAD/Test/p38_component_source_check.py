# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 22: what stands for a component is its part, never a stand-in and never the definition's copy.

F-6-1, 6-2, 6-4, 6-5, 6-6, 7-1, 7-2, 7-4, 7-8 and their neighbours. The real parts and their volumes: cylinder
r5 h10, pi*250 = 785.398 mm3 (its box 1000), cone r5/r2 h10, 408.407 (box 1000), boxes by their edges.
A lightweight component is either answered from its part or refused with the word "lightweight".
The lines named "control" are right without the cure. Headless; run through Distribution/run_checks.py (FoamCADCmd).
"""
from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path

for _folder in (Path(__file__).resolve().parents[1], Path.cwd()):
    if (_folder / "foamcad").is_dir():
        sys.path.insert(0, str(_folder))
        break

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import assembly_export, assembly_tools  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

CYLINDER, CONE, BLOCK = 785.4, 408.4, 8000.0
DENSITY = Quantity(1000.0, "kg/m^3")
passed = failed = 0


def check(label, got, want):
    global passed, failed
    ok = got == want
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": got %s, want %s" % (got, want)), flush=True)


def mm(*values):
    out = [Quantity(float(v), "mm") for v in values]
    return out[0] if len(out) == 1 else out


class Scene:
    """One document with a facade of its own."""

    def __init__(self, name="Scene", document=None):
        self.doc = document or FoamApp.newDocument(name)
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)
        self.count = 0

    def run(self, operation, must=False, **params):
        self.count += 1
        result = self.facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API, expected_revision=self.graph.head,
            idempotency_key="%s-%d" % (self.doc.Name, self.count), params=params))
        if must and not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, result.message))
        return result

    def part(self, kind, name, **size):
        made = self.doc.addObject("Part::" + kind, name)
        for key, value in size.items():
            setattr(made, key, value)
        self.doc.recompute()
        return made

    def assembly(self, name):
        return self.run("CAD.ASSEMBLY.CREATE", must=True, name=name).created[0].identifier

    def insert(self, assembly, source, name, at=(0, 0, 0), fix=False, **more):
        return self.run("CAD.ASSEMBLY.INSERT", must=True, assembly=assembly, source=source, name=name,
                        position=mm(*at), fix_first=fix, **more).created[0].identifier

    def light(self, assembly, names, on=True):
        return self.run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=assembly, targets=list(names), enabled=on)

    def links(self, assembly):
        return [o for o in self.doc.getObject(assembly).Group if o.TypeId in ("App::Link", "Assembly::AssemblyLink")]

    def volume(self, name):
        return round(Part.getShape(self.doc.getObject(name)).Volume, 1)

    def corners(self, name):
        """Low corner of every solid a component shows, in the world."""
        return sorted(tuple(round(v, 2) + 0.0 for v in (s.BoundBox.XMin, s.BoundBox.YMin, s.BoundBox.ZMin))
                      for s in Part.getShape(self.doc.getObject(name)).Solids)


def payload(result):
    return result.artifacts[-1].payload if result.artifacts else {}


def says(result, word):
    """'refused' when it refused and named *word*; else what it did."""
    if result.succeeded:
        return "accepted"
    return "refused" if word in str(result.message).lower() else "refused without a reason: %s" % str(result.message)[:160]


def new_file(name):
    return os.path.join(tempfile.mkdtemp(), name)


def solids(path):
    shape = Part.Shape()
    shape.read(path)
    return sorted(round(s.Volume, 1) for s in shape.Solids)


def close_all():
    for name in list(FoamApp.listDocuments()):
        try:
            FoamApp.closeDocument(name)
        except Exception:  # noqa: BLE001 - closed with another one
            pass


def light_scene(light=True):
    s = Scene("Light")
    s.part("Box", "K", Length=40, Width=40, Height=5)
    s.part("Cylinder", "C", Radius=5, Height=10)
    s.part("Cone", "R", Radius1=5, Radius2=2, Height=10)
    a = s.assembly("Asm")
    s.insert(a, "K", "LK", fix=True)
    s.insert(a, "C", "LC", at=(100, 0, 0))
    if light:
        s.light(a, ["LC"])
    return s, a


# ------------------------------------------------------------------------------------------ lightweight components

def exports():
    """F-6-1 / F-7-2"""
    s, a = light_scene(light=False)
    path = new_file("a.step")
    s.run("CAD.ASSEMBLY.EXPORT", must=True, assembly=a, path=path)
    check("control: assembly export of exact parts", solids(path), [CYLINDER, BLOCK])
    s.light(a, ["LC"])
    path = new_file("b.step")
    check("assembly export of a lightweight part", says(s.run("CAD.ASSEMBLY.EXPORT", assembly=a, path=path), "lightweight"), "refused")
    check("no file is left by the refused export", os.path.exists(path), False)
    for name, suffix in (("STEP", "step"), ("IGES", "igs"), ("STL", "stl"), ("BREP", "brep"), ("GLTF", "glb")):
        for label, chosen in (("nothing chosen", None), ("assembly", [a]), ("component", ["LC"])):
            more = {"objects": chosen} if chosen else {}
            result = s.run("DOC.EXPORT." + name, path=new_file("c." + suffix), **more)
            check("DOC.EXPORT.%s, %s, lightweight" % (name, label), says(result, "lightweight"), "refused")
    s.light(a, ["LC"], on=False)
    path = new_file("d.step")
    s.run("CAD.ASSEMBLY.EXPORT", assembly=a, path=path)
    check("control: exact again, export", solids(path), [CYLINDER, BLOCK])


def nested_export():
    s = Scene("Nested")
    s.part("Box", "K", Length=40, Width=40, Height=5)
    s.part("Cylinder", "C", Radius=5, Height=10)
    sub = s.assembly("Sub")
    s.insert(sub, "K", "SK", fix=True)
    s.insert(sub, "C", "SC", at=(60, 0, 0))
    top = s.assembly("Top")
    s.insert(top, sub, "I", at=(0, 100, 0))
    s.light(sub, ["SC"])
    s.doc.recompute()
    result = s.run("CAD.ASSEMBLY.EXPORT", assembly=top, path=new_file("n.step"))
    check("export with a lightweight part in a sub-assembly", says(result, "lightweight"), "refused")


def failed_part_export():
    """F-11-27: a part whose rebuild failed has its last good shape; the assembly file says so, as DOC.EXPORT.* does."""
    s = Scene("FailedPart")
    box = s.part("Box", "K", Length=40, Width=40, Height=5)
    fillet = s.doc.addObject("Part::Fillet", "Round")
    fillet.Base, fillet.Edges = box, [(1, 1.0, 1.0)]
    s.doc.recompute()
    a = s.assembly("A")
    s.insert(a, "Round", "LR", fix=True)
    for label, radius, said in (("control: a good part", 1.0, 0), ("a part in error", 50.0, 1)):
        fillet.Edges = [(1, radius, radius)]
        s.doc.recompute()
        path = new_file("f.step")
        result = s.run("CAD.ASSEMBLY.EXPORT", assembly=a, path=path)
        check(label + ": the file is written", os.path.exists(path), True)
        check(label + ": warnings about it", len([w for w in result.warnings if "could not be rebuilt" in w and "Round" in w]), said)


def suppressed_export():
    """A suppressed component is left out; that it is lightweight as well is no reason to refuse (with lane 27)."""
    s, a = light_scene()
    s.run("CAD.ASSEMBLY.SUPPRESS.COMPONENT", must=True, assembly=a, targets=["LC"])
    path = new_file("s.step")
    result = s.run("CAD.ASSEMBLY.EXPORT", assembly=a, path=path)
    check("export with a suppressed lightweight part", solids(path) if result.succeeded else str(result.message)[:160], [BLOCK])


def large_mode():
    s = Scene("Large")
    s.part("Cylinder", "C", Radius=5, Height=10)
    a = s.assembly("Asm")
    for k in range(3):
        s.insert(a, "C", "L%d" % k, at=(20 * k, 0, 0), fix=k == 0)
    s.run("CAD.ASSEMBLY.LARGE_MODE", must=True, assembly=a, enabled=True, threshold=2)
    check("control: large mode shows boxes", s.volume("L0"), 1000.0)
    check("export in large mode", says(s.run("CAD.ASSEMBLY.EXPORT", assembly=a, path=new_file("l.step")), "lightweight"), "refused")


def copies():
    """F-6-4 / F-7-1"""
    for label, operation, params in (
            ("Pattern, linear", "PATTERN", dict(kind="linear", count=2, spacing=mm(40))),
            ("Pattern, mirror", "PATTERN", dict(kind="mirror", plane="YZ")),
            ("Duplicate", "DUPLICATE", {}), ("Independent copy", "COPY.INDEPENDENT", {})):
        s, a = light_scene()
        s.run("CAD.ASSEMBLY." + operation, must=True, assembly=a, targets=["LC"], **params)
        s.light(a, [o.Name for o in s.links(a)], on=False)
        check("%s of a lightweight part, then Exact" % label, sorted(s.volume(o.Name) for o in s.links(a)),
              [CYLINDER, CYLINDER, BLOCK])
        close_all()


def ell_scene():
    s = Scene("Ell")
    s.part("Box", "K", Length=40, Width=40, Height=5)
    one, two = s.part("Box", "One", Length=30, Width=20, Height=8), s.part("Box", "Two", Length=8, Width=20, Height=30)
    ell = s.doc.addObject("Part::Fuse", "C")
    ell.Base, ell.Tool = one, two
    s.doc.recompute()
    a = s.assembly("Asm")
    s.insert(a, "K", "LK", fix=True)
    s.insert(a, "C", "LC", at=(100, 0, 0))
    return s, a


def top_face(shape):
    """The highest flat face that looks up."""
    faces = [(f.CenterOfMass.z, "Face%d" % n) for n, f in enumerate(shape.Faces, 1)
             if f.Surface.TypeId == "Part::GeomPlane" and f.normalAt(*f.Surface.parameter(f.CenterOfMass)).z > 0.9]
    return max(faces)[1]


def mates():
    """F-6-2"""
    for operation, kind in (("MATE.CREATE", {"mate_type": "Coincident"}), ("JOINT.CREATE", {"joint_type": "Fixed"})):
        s, a = ell_scene()
        s.run("CAD.ASSEMBLY." + operation, must=True, assembly=a, reference1="LK.Face6",
              reference2="LC." + top_face(s.doc.C.Shape), **kind)
        box = Part.getShape(s.doc.LC).BoundBox
        check("control: %s on the part itself touches the top of K" % operation, 5.0 in (round(box.ZMin, 3), round(box.ZMax, 3)), True)
        close_all()
        s, a = ell_scene()
        s.light(a, ["LC"])
        result = s.run("CAD.ASSEMBLY." + operation, assembly=a, reference1="LK.Face6",
                       reference2="LC." + top_face(s.doc.LC.LinkedObject.Shape), **kind)
        check("%s on a face of the box" % operation, says(result, "lightweight"), "refused")
        close_all()
    s, a = light_scene()
    s.insert(a, "R", "LR", at=(60, 0, 0))
    joint = s.run("CAD.ASSEMBLY.JOINT.CREATE", must=True, assembly=a, joint_type="Fixed", reference1="LK.Face6",
                  reference2="LR.Face2").created[0].identifier
    result = s.run("CAD.ASSEMBLY.JOINT.EDIT", assembly=a, joint=joint, reference1="LK.Face6", reference2="LC.Face5")
    check("joint edited onto a face of the box", says(result, "lightweight"), "refused")
    result = s.run("CAD.ASSEMBLY.PATTERN", assembly=a, targets=["LK"], kind="mirror", plane="LC.Face1")
    check("mirror about a face of the box", says(result, "lightweight"), "refused")
    close_all()
    s = Scene("Place")
    body = s.doc.addObject("PartDesign::Body", "Host")
    block = body.newObject("PartDesign::AdditiveBox", "Block")
    block.Length = block.Width = block.Height = 30
    s.part("Cylinder", "C", Radius=5, Height=10)
    a = s.assembly("Asm")
    s.insert(a, "Host", "LH", fix=True)
    s.insert(a, "C", "LC", at=(100, 0, 0))
    s.light(a, ["LC"])
    result = s.run("CAD.CONTEXT.REFERENCE", assembly=a, host="LH", sibling="LC", kind="face_plane", subelement="Face1")
    check("in-place reference to a face of the box", says(result, "lightweight"), "refused")


def replaced():
    """F-6-5"""
    s, a = light_scene()
    s.run("CAD.ASSEMBLY.REPLACE", must=True, assembly=a, target="LC", source="R")
    s.light(a, ["LC"], on=False)
    check("Replace of a lightweight part, then Exact", s.volume("LC"), CONE)
    close_all()
    for light in (False, True):
        s = Scene("Config")
        s.part("Cylinder", "C", Radius=5, Height=10)
        a = s.assembly("Asm")
        s.insert(a, "C", "LC", fix=True)
        s.run("PARAM.REGISTER", must=True, name="Tall", value=mm(10), minimum=mm(1))
        s.run("PARAM.BIND.PROPERTY", must=True, parameter="tall", object="C", property="Height")
        for name, height in (("low", 10), ("high", 40)):
            s.run("PARAM.CONFIG.ADD", must=True, name=name, values={"tall": mm(height)})
        s.run("PARAM.CONFIG.ACTIVATE", must=True, name="low")
        if light:
            s.light(a, ["LC"])
        s.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly=a, targets=["LC"], configuration="high")
        s.light(a, ["LC"], on=False)
        check("%s, configuration 'high', then Exact" % ("lightweight part" if light else "control: exact part"),
              s.volume("LC"), 3141.6)
        close_all()


def written_data():
    """Part numbers and mate references belong to the part."""
    for operation in ("CAD.PART.METADATA.SET", "CAD.PART.PROPERTIES.SET"):
        for light in (False, True):
            s, a = light_scene(light)
            s.run(operation, must=True, objects=["LC"], part_number="P-77")
            s.light(a, ["LC"], on=False)
            check("%s%s on %s part: number in the BOM" % ("" if light else "control: ", operation, "a lightweight" if light else "an exact"),
                  "P-77" in str(payload(s.run("CAD.ASSEMBLY.BOM", assembly=a))), True)
            close_all()
    s, a = light_scene()
    result = s.run("CAD.ASSEMBLY.MATEREF.SET", part="LC", name="seat", element="Face1")
    s.light(a, ["LC"], on=False)
    kept = "seat" in str(payload(s.run("CAD.ASSEMBLY.MATEREF.LIST", part="LC")))
    check("mate reference on a lightweight part is kept or refused", kept or says(result, "lightweight") == "refused", True)


def answers():
    """Block 20x20x10 and a ball r10 at (28,28,5): the boxes overlap, the parts are 1.314 mm apart."""
    s = Scene("Ball")
    s.part("Box", "Block", Length=20, Width=20, Height=10)
    s.part("Sphere", "Ball", Radius=10)
    a = s.assembly("Asm")
    s.insert(a, "Block", "LK", fix=True)
    s.insert(a, "Ball", "LB", at=(28, 28, 5))
    row = payload(s.run("CAD.CLEARANCE", must=True, targets=["LK", "LB"]))["pairs"][0]
    check("control: clearance of the parts", round(row["clearance_mm"], 3), 1.314)
    s.light(a, ["LB"])
    for operation, params in (("CAD.INTERFERENCE", {"targets": ["LK", "LB"]}), ("CAD.CLEARANCE", {"targets": ["LK", "LB"]}),
                              ("CAD.MEASURE", {"target": "LB"})):
        check("%s with a lightweight part" % operation, says(s.run(operation, **params), "lightweight"), "refused")
    sheet = s.run("DRAWING.NEW_SHEET", must=True).created[0].identifier
    check("drawing view of a lightweight part",
          says(s.run("DRAWING.VIEW.BASE", sheet=sheet, assembly=a, direction="top"), "lightweight"), "refused")


def solver_section():
    """The FoamMesh section with every face named: the volume the solver side is told, in m3."""
    for light in (False, True):
        s, _a = light_scene(light)
        faces = ["%s.Face%d" % (n, k) for n in ("LK", "LC") for k in range(1, len(Part.getShape(s.doc.getObject(n)).Faces) + 1)]
        s.run("SEM.SURFACE.CREATE", must=True, name="wall", role="wall", members=faces)
        s.run("SEM.VOLUME.CREATE", must=True, name="air", role="fluid_volume", members=["LK", "LC"])
        result = s.run("PUB.FOAMMESH_SECTION", dry_run=True)
        if light:
            blocking = [f["message"] for f in payload(result)["handoff"]["validation"]["findings"] if f["severity"] == "blocking"]
            check("FoamMesh section tried with a lightweight part: it blocks", any("lightweight" in m for m in blocking), True)
            result = s.run("PUB.FOAMMESH_SECTION", output_dir=tempfile.mkdtemp())
            check("FoamMesh section with a lightweight part", says(result, "lightweight"), "refused")
            s.doc.R.Placement.Base.y, s.doc.C.Placement.Base.y = 200, 300  # nothing else is wrong with the model
            s.doc.recompute()
            others = ["%s.Face%d" % (n, k) for n in ("R", "C") for k in range(1, len(s.doc.getObject(n).Shape.Faces) + 1)]
            s.run("SEM.SURFACE.CREATE", must=True, name="parts", role="wall", members=others)
            for operation in ("PUB.CFD_GEOMETRY", "PUB.GENERATE_EXACT"):
                result = s.run(operation, output_dir=tempfile.mkdtemp())
                check("%s with a lightweight part" % operation, says(result, "lightweight"), "refused")
        else:
            volume = payload(result)["handoff"]["bodies"][0]["volume"]
            check("control: volume in the FoamMesh section", round(volume * 1e9, 1), 8785.4)
        close_all()


def own_file():
    """The part in a file of its own: the box keeps hold of it over a save, and Pack and Go takes it along."""
    for light in (False, True):
        folder = tempfile.mkdtemp()
        part = FoamApp.newDocument("PartDoc")  # not the name of the file: the session's name is gone after reopening
        made = part.addObject("Part::Cylinder", "C")
        made.Radius, made.Height = 5, 10
        part.recompute()
        part.saveAs(os.path.join(folder, "bolt.foamcad"))
        s = Scene("Asm")
        s.doc.saveAs(os.path.join(folder, "asm.foamcad"))
        a = s.assembly("Top")
        s.insert(a, "C", "LC", source_document=part.Name)
        if light:
            s.light(a, ["LC"])
        s.doc.save()
        path, target = s.doc.FileName, tempfile.mkdtemp()
        s.run("DOC.PACK_AND_GO", must=True, target=target)
        label = "lightweight part of another file" if light else "control: exact part of another file"
        check("%s: Pack and Go" % label, sorted(p.name for p in Path(target).rglob("*.foamcad")), ["asm.foamcad", "bolt.foamcad"])
        close_all()
        s = Scene(document=FoamApp.openDocument(path))
        s.light(a, ["LC"], on=False)
        check("%s: reopened, Exact" % label, s.volume("LC"), CYLINDER)
        close_all()


# ------------------------------------------------------------------------------------------ parts whose file is gone

def only_part_missing():
    """An assembly that lost its only part, beside a body: the export of the model names it (it has no faces left)."""
    folder = tempfile.mkdtemp()
    part = FoamApp.newDocument("bolt")
    part.addObject("Part::Cylinder", "C")
    part.recompute()
    part.saveAs(os.path.join(folder, "bolt.foamcad"))
    s = Scene("lone")
    s.part("Box", "K", Length=40, Width=40, Height=5)
    s.doc.saveAs(os.path.join(folder, "lone.foamcad"))
    s.insert(s.assembly("Top"), "C", "LC", source_document=part.Name)
    s.doc.recompute()
    s.doc.save()
    path = s.doc.FileName
    close_all()
    os.rename(os.path.join(folder, "bolt.foamcad"), os.path.join(folder, "bolt.gone"))
    s = Scene(document=FoamApp.openDocument(path))
    for name, suffix in (("DOC.EXPORT.STEP", "step"), ("DOC.EXPORT.STL", "stl"), ("PUB.IFC_EXPORT", "ifc")):
        check("%s of the model, the only part of the assembly gone" % name,
              says(s.run(name, path=new_file("o." + suffix)), "file of its part is missing"), "refused")
    close_all()


def missing_file():
    """F-6-6"""
    for nested in (False, True):
        folder = tempfile.mkdtemp()
        part = FoamApp.newDocument("bolt")
        made = part.addObject("Part::Cylinder", "C")
        made.Radius, made.Height = 5, 10
        part.recompute()
        part.saveAs(os.path.join(folder, "bolt.foamcad"))
        s = Scene("asm")
        s.part("Box", "K", Length=40, Width=40, Height=5)
        s.doc.saveAs(os.path.join(folder, "asm.foamcad"))
        top = s.assembly("Top")
        holder = s.assembly("Sub") if nested else top
        s.insert(holder, "K", "LK", fix=True)
        s.insert(holder, "C", "LC", at=(20, 20, 0), source_document=part.Name)
        if nested:
            s.insert(top, holder, "I")
        s.doc.recompute()
        s.doc.save()
        where = "in a sub-assembly" if nested else "in the assembly"
        mass = payload(s.run("CAD.ASSEMBLY.MASS", must=True, assembly=top, density=DENSITY))
        check("control: mass with the file there, %s" % where, round(mass["total_volume_mm3"], 1), 8785.4)
        path = s.doc.FileName
        close_all()
        os.rename(os.path.join(folder, "bolt.foamcad"), os.path.join(folder, "bolt.gone"))
        s = Scene(document=FoamApp.openDocument(path))
        for operation, params in (
                ("CAD.ASSEMBLY.MASS", dict(assembly=top, density=DENSITY)),
                ("CAD.ASSEMBLY.INTERFERENCE", dict(assembly=top)), ("CAD.MEASURE", dict(target=top)),
                ("DOC.EXPORT.STEP", dict(path=new_file("m.step"), objects=[top])),
                ("DOC.EXPORT.STL", dict(path=new_file("m.stl"), objects=[top])),
                ("DOC.EXPORT.BREP", dict(path=new_file("m.brep"), objects=[top]))):
            check("%s, part file gone %s" % (operation, where), says(s.run(operation, **params), "file of its part is missing"), "refused")
        for name, suffix in (("STEP", "step"), ("STL", "stl")):  # nothing picked: the whole model
            check("DOC.EXPORT.%s of the model, part file gone %s" % (name, where),
                  says(s.run("DOC.EXPORT." + name, path=new_file("w." + suffix)), "file of its part is missing"), "refused")
        close_all()


# ------------------------------------------------------------------------------------------ flexible sub-assemblies

def flexible_scene(flexible=True, member=None):
    """Boxes of 10: K at (0,200,0); instance I of Sub (A at 0, B at x=30) at y=100. *member*: where B is moved to."""
    s = Scene("Flex")
    for name in ("A", "B", "K"):
        s.part("Box", name, Length=10, Width=10, Height=10)
    sub = s.assembly("Sub")
    s.insert(sub, "A", "SA", fix=True)
    s.insert(sub, "B", "SB", at=(30, 0, 0))
    top = s.assembly("Top")
    s.insert(top, "K", "LK", at=(0, 200, 0), fix=True)
    instance = s.insert(top, sub, "I", at=(0, 100, 0))
    if flexible:
        s.run("CAD.ASSEMBLY.FLEXIBLE", must=True, assembly=top, target=instance, flexible=True)
        if member:
            s.links(instance)[1].Placement = FoamApp.Placement(FoamApp.Vector(*member), FoamApp.Rotation())
            s.doc.recompute()
    return s, sub, top, instance


def flexible_answers():
    """F-7-4: B stands half inside K, or away from everything."""
    from foamcad.cad.assembly_export import assembly_manifest
    for member, clashes in (((0, 205, 0), 1), ((300, 0, 0), 0)):
        s, _sub, top, _instance = flexible_scene(member=member)
        label = "flexible, part at %s" % (member,)
        got = payload(s.run("CAD.ASSEMBLY.INTERFERENCE", must=True, assembly=top))
        check("%s: interferences" % label, got["interference_count"], clashes)
        mass = payload(s.run("CAD.ASSEMBLY.MASS", must=True, assembly=top, density=DENSITY))
        want = [round((member[i] + (300 if i == 1 else 0)) / 3 + 5, 2) for i in range(3)]
        check("%s: mass centre" % label, [round(v, 2) for v in mass["center_of_mass_mm"]], want)
        manifest = assembly_manifest(s.doc.getObject(top))
        check("%s: places written beside the STEP" % label,
              sorted(tuple(round(v, 2) for v in n["world_placement"]["position_mm"]) for n in manifest["nodes"] if n["leaf_part"]),
              sorted([(0.0, 200.0, 0.0), (0.0, 100.0, 0.0), tuple(float(v) for v in member)]))
        check("%s: BOM names the parts" % label, sorted((r["source_object"], r["quantity"]) for r in manifest["bom"]),
              [("A", 1), ("B", 1), ("K", 1)])
        close_all()
    for at, hits in (((2, 300, 0), 1), ((32, 0, 0), 0)):
        s, _sub, top, _instance = flexible_scene(member=(0, 300, 0))
        for joint in [o for o in s.doc.getObject(top).OutListRecursive
                      if getattr(getattr(o, "ObjectToGround", None), "Name", "") == "LK"]:
            s.doc.removeObject(joint.Name)
        s.doc.recompute()
        got = payload(s.run("CAD.ASSEMBLY.DRAG", must=True, assembly=top, target="LK", translation=mm(at[0], at[1] - 200, at[2])))
        check("drag to %s, the flexible part is at (0, 300, 0): collisions" % (at,), len(got["collisions"]), hits)
        close_all()


def flexible_copies():
    """F-7-8"""
    for flexible in (False, True):
        for label, operation, params, rise in (
                ("Pattern", "PATTERN", dict(kind="linear", count=2, direction="Z", spacing=mm(100)), 100),
                ("Duplicate", "DUPLICATE", {}, 0)):
            s, _sub, top, instance = flexible_scene(flexible, member=(30, 100, 25))
            before = {o.Name for o in s.links(top)}
            s.run("CAD.ASSEMBLY." + operation, must=True, assembly=top, targets=[instance], **params)
            made = [o for o in s.links(top) if o.Name not in before]
            want = sorted((x, y, z + rise) for x, y, z in s.corners(instance))
            name = "%s%s of a %s sub-assembly" % ("" if flexible else "control: ", label, "flexible" if flexible else "rigid")
            check(name, [s.corners(o.Name) for o in made], [want])
            s.run("CAD.ASSEMBLY.SOLVE", assembly=top)
            check(name + ", after a solve", [s.corners(o.Name) for o in made], [want])
            close_all()
    s, _sub, top, instance = flexible_scene(member=(30, 100, 25))
    check("mirror of a flexible sub-assembly",
          says(s.run("CAD.ASSEMBLY.PATTERN", assembly=top, targets=[instance], kind="mirror", plane="XY"), "flexible"), "refused")


def light_member():
    """Lightweight on a component of a sub-assembly's instance: the sub-assembly's component is shown as a box. The
    link of the instance used to be changed: it was made anew without a word, in a flexible instance at the origin."""
    for flexible in (False, True):
        for operation in ("LIGHTWEIGHT", "LARGE_MODE"):
            s = Scene("Member")
            s.part("Box", "K", Length=40, Width=40, Height=5)
            s.part("Cylinder", "C", Radius=5, Height=10)
            sub = s.assembly("Sub")
            s.insert(sub, "K", "SK", fix=True)
            s.insert(sub, "C", "SC", at=(60, 0, 0))
            s.run("CAD.ASSEMBLY.JOINT.CREATE", must=True, assembly=sub, joint_type="Fixed", reference1="SK.Face6", reference2="SC.Face3")
            top = s.assembly("Top")
            instance = s.insert(top, sub, "I", at=(0, 100, 0))
            if flexible:
                s.run("CAD.ASSEMBLY.FLEXIBLE", must=True, assembly=top, target=instance, flexible=True)
            s.doc.recompute()
            before, names = s.corners(instance), [o.Name for o in s.links(instance)]

            def switch(on):
                if operation == "LIGHTWEIGHT":
                    result = s.light(top, [names[1]], on)
                else:
                    result = s.run("CAD.ASSEMBLY.LARGE_MODE", assembly=top, enabled=on, threshold=1)
                s.doc.recompute()
                return (result.succeeded, [o.Name for o in s.links(instance)] == names, s.volume(names[1]), s.corners(instance),
                        [o.Name for o in s.doc.Objects if "Invalid" in o.State])

            label = "%s, component of a %s instance" % (operation, "flexible" if flexible else "rigid")
            check(label, switch(True), (True, True, 1000.0, before, []))
            check(label + ", Exact", switch(False), (True, True, CYLINDER, before, []))
            close_all()


def mirrored_subassembly():
    """F-22-16: the parts below a mirrored sub-assembly stand where they are shown. Sub holds the block K at 0 and the
    cylinder C at x = 60; it stands at x = 100, so its mirror image about YZ has C at x = -160. The post stands
    there, and a second one at x = -40, where C is without the mirroring."""
    for nested in (False, True):
        s = Scene("Mirrored")
        s.part("Box", "K", Length=40, Width=40, Height=5)
        s.part("Cylinder", "C", Radius=5, Height=10)
        s.part("Box", "Post", Length=4, Width=4, Height=4)
        sub = s.assembly("Sub")
        s.insert(sub, "K", "SK", fix=True)
        s.insert(sub, "C", "SC", at=(60, 0, 0))
        if nested:  # the mirrored one holds the sub-assembly that holds the parts
            outer = s.assembly("Outer")
            s.insert(outer, sub, "OI")
            sub = outer
        top = s.assembly("Top")
        s.insert(top, sub, "I", at=(100, 0, 0))
        made = s.run("CAD.ASSEMBLY.PATTERN", must=True, assembly=top, targets=["I"], kind="mirror", plane="YZ")
        image = made.created[0].identifier
        s.insert(top, "Post", "There", at=(-162, -2, 0))
        s.insert(top, "Post", "Wrong", at=(-42, -2, 0))
        s.doc.recompute()
        word = "nested, " if nested else ""

        def centres(shape):
            return sorted(tuple(round(v, 2) + 0.0 for v in x.CenterOfMass) for x in shape.Solids)

        truth = centres(Part.getShape(s.doc.getObject(top)))
        check(word + "control: the image shows C at -160", (-160.0, 0.0, 5.0) in truth, True)
        got = payload(s.run("CAD.ASSEMBLY.INTERFERENCE", must=True, assembly=top, hole_alignment=True))
        check(word + "clashes with the image", sorted(r["right"] for r in got["pairs"] if r["interferes"]), ["There"])
        leaves = assembly_tools.leaf_occurrences(s.doc.getObject(top))
        check(word + "the shapes of the parts", sorted(c for e in leaves for c in centres(e["shape"])), truth)
        check(word + "their faces keep their kind", sorted({type(f.Surface).__name__ for e in leaves for f in e["shape"].Faces}),
              ["Cylinder", "Plane"])
        check(word + "their solids are not inside out", all(e["shape"].Volume > 0 and e["shape"].isValid() for e in leaves), True)
        mass = payload(s.run("CAD.ASSEMBLY.MASS", must=True, assembly=top, density=DENSITY))
        whole = Part.getShape(s.doc.getObject(top))
        weight = sum(x.Volume for x in whole.Solids)
        middle = [round(sum(x.Volume * x.CenterOfMass[i] for x in whole.Solids) / weight, 2) + 0.0 for i in range(3)]
        found = mass.get("center_of_mass_mm") or mass.get("centre_of_mass_mm") or mass
        check(word + "centre of mass", [round(v, 2) + 0.0 for v in found] if isinstance(found, (list, tuple)) else str(found)[:300], middle)
        for operation, params in (("CAD.ASSEMBLY.EXPORT", {"assembly": top}), ("DOC.EXPORT.STEP", {"objects": [top]}),
                                  ("DOC.EXPORT.BREP", {"objects": [top]})):
            path = new_file("m.brep" if "BREP" in operation else "m.step")
            s.run(operation, must=True, path=path, **params)
            shape = Part.Shape()
            shape.read(path)
            check(word + operation, centres(shape), truth)
        rows = [r for r in assembly_export.assembly_manifest(s.doc.getObject(top))["nodes"]
                if r["path"].startswith("%s/%s/" % (top, image)) and r["path"].endswith("/SC")]
        place = rows[0]["world_placement"]
        check(word + "place of C in the export record", [round(v, 2) + 0.0 for v in place["position_mm"]], [-160.0, 0.0, 0.0])
        check(word + "the record says it is mirrored", rows[0].get("world_scale", [1, 1, 1]) != [1, 1, 1], True)
        s.run("CAD.ASSEMBLY.BOM", must=True, assembly=top)
        check(word + "control: quantity of C", [r["quantity"] for r in assembly_export.assembly_manifest(
            s.doc.getObject(top))["bom"] if r["source_object"] == "C"], [2])
        sheet = s.run("DRAWING.NEW_SHEET", must=True).created[0].identifier
        view = s.run("DRAWING.VIEW.BASE", must=True, sheet=sheet, assembly=top, direction="top").created[0].identifier
        s.doc.recompute()
        drawn = [round(v, 1) for v in (lambda x: (x.XMin, x.XMax))(Part.makeCompound([
            Part.getShape(o) for o in s.doc.getObject(view).Source]).BoundBox)]
        check(word + "drawing view", drawn, [round(whole.BoundBox.XMin, 1), round(whole.BoundBox.XMax, 1)])
        close_all()


def mirrored_twice():
    """F-22-16: a mirrored sub-assembly inside a mirrored one, and a link array whose elements are scaled."""
    def centres(shape):
        return sorted(tuple(round(v, 2) + 0.0 for v in x.CenterOfMass) for x in shape.Solids)

    for array in (False, True):
        s = Scene("Twice")
        s.part("Box", "K", Length=40, Width=30, Height=5)
        s.part("Cylinder", "C", Radius=5, Height=10)
        sub = s.assembly("Sub")
        s.insert(sub, "K", "SK", fix=True)
        s.insert(sub, "C", "SC", at=(60, 7, 0))
        outer = s.assembly("Outer")
        s.insert(outer, sub, "OI", at=(20, 0, 0))
        top = s.assembly("Top")
        if array:
            link = s.doc.addObject("App::Link", "Row")
            link.LinkedObject = s.doc.getObject(outer)
            link.ShowElement = False
            link.ElementCount = 2
            s.doc.getObject(top).addObject(link)
            s.doc.recompute()
            link.PlacementList = [FoamApp.Placement(), FoamApp.Placement(FoamApp.Vector(300, 0, 0), FoamApp.Rotation())]
            link.ScaleList = [FoamApp.Vector(1, 1, 1), FoamApp.Vector(2, 2, 2)]
        else:
            s.run("CAD.ASSEMBLY.PATTERN", must=True, assembly=outer, targets=["OI"], kind="mirror", plane="YZ")
            s.insert(top, outer, "I", at=(300, 0, 0))
            s.run("CAD.ASSEMBLY.PATTERN", must=True, assembly=top, targets=["I"], kind="mirror", plane="YZ")
        s.doc.recompute()
        word = "scaled array: " if array else "mirrored twice: "
        truth = centres(Part.getShape(s.doc.getObject(top)))
        check(word + "control: parts shown", len(truth), 4 if array else 8)
        check(word + "control: C is the farthest", truth[-1], (460.0, 14.0, 10.0) if array else (380.0, 7.0, 5.0))
        if not array:
            leaves = assembly_tools.leaf_occurrences(s.doc.getObject(top))
            check(word + "the shapes of the parts", sorted(c for e in leaves for c in centres(e["shape"])), truth)
        for operation, params in (("CAD.ASSEMBLY.EXPORT", {"assembly": top}), ("DOC.EXPORT.STEP", {"objects": [top]}),
                                  ("DOC.EXPORT.IGES", {"objects": [top]})):
            path = new_file("m.igs" if "IGES" in operation else "m.step")
            s.run(operation, must=True, path=path, **params)
            shape = Part.Shape()
            shape.read(path)
            if "IGES" in operation:  # faces only
                got, want = [[round(v, 1) + 0.0 for v in (x.XMin, x.YMin, x.ZMin, x.XMax, x.YMax, x.ZMax)]
                             for x in (shape.BoundBox, Part.getShape(s.doc.getObject(top)).BoundBox)]
            else:
                got, want = centres(shape), truth
            check(word + operation, got, want)
        close_all()


def updated_from_file():
    """F-22-17: DOC.REIMPORT.STEP on a part that a lightweight component shows. The bolt hangs with its top face on
    the block's top; the changed file has it 20 long instead of 10, without that face, or with that face as it was."""
    folder = tempfile.mkdtemp()
    files = {}
    for name, shape in (("ten", Part.makeCylinder(5, 10)), ("twenty", Part.makeCylinder(5, 20)),
                        ("ball", Part.makeSphere(5)),
                        ("collar", Part.makeCylinder(5, 10).fuse(Part.makeCylinder(8, 3)).removeSplitter())):
        files[name] = os.path.join(folder, name + ".step")
        shape.exportStep(files[name])
    for changed in ("twenty", "ball", "collar"):
        got = {}
        for light in (False, True):
            s = Scene("Update")
            s.part("Box", "K", Length=40, Width=40, Height=5)
            bolt = s.run("DOC.IMPORT.STEP", must=True, path=files["ten"]).created[0].identifier
            a = s.assembly("Asm")
            s.insert(a, "K", "LK", fix=True)
            s.insert(a, bolt, "LB", at=(100, 0, 0))
            s.run("CAD.ASSEMBLY.JOINT.CREATE", must=True, assembly=a, joint_type="Fixed", reference1="LK.Face6",
                  reference2="LB." + top_face(s.doc.getObject(bolt).Shape))
            joint = next(o for o in s.doc.Objects if hasattr(o, "Reference1"))
            if light:
                s.light(a, ["LB"])
            result = s.run("DOC.REIMPORT.STEP", target=bolt, path=files[changed])
            check("control: %s, the update is made" % changed, result.message if not result.succeeded else "", "")
            report = next((x.payload for x in result.artifacts if x.kind == "reimport_report"), {})
            box = Part.getShape(s.doc.LB).BoundBox
            row = {"box": [round(v, 2) + 0.0 for v in (box.XLength, box.YLength, box.ZLength)],
                   "at the update": round(box.ZMin, 2) + 0.0,
                   "mates in the report": [m["status"] for m in report.get("mates", ())], "suppressed": bool(joint.Suppressed)}
            if light:
                check("%s: the component stays lightweight" % changed, s.doc.LB.LinkedObject.Name != bolt, True)
                s.doc.undo()
                box = Part.getShape(s.doc.LB).BoundBox
                check("%s: the box after Undo" % changed, [round(v, 2) for v in (box.XLength, box.ZLength)], [10.0, 10.0])
                s.doc.redo()
                s.light(a, ["LB"], on=False)
            row["exact, volume"] = s.volume("LB")
            row["exact, place"] = [round(v, 2) + 0.0 for v in s.doc.LB.Placement.Base]
            row["held"] = [bool(joint.Detach1), bool(joint.Detach2)]
            got[light] = row
            close_all()
        for key, want in got[False].items():
            check("%s: %s as with the exact part" % (changed, key), got[True][key], want)


def lost_part():
    """F-6-3: a component whose part is gone gets a new one with Replace. N10: a box of an earlier version."""
    folder = tempfile.mkdtemp()
    part = FoamApp.newDocument("bolt")
    made = part.addObject("Part::Cylinder", "C")
    made.Radius, made.Height = 5, 10
    part.recompute()
    part.saveAs(os.path.join(folder, "bolt.foamcad"))
    for light in (False, True):
        s = Scene("asm")
        s.part("Cone", "R", Radius1=5, Radius2=2, Height=10)
        s.doc.saveAs(os.path.join(folder, "asm%d.foamcad" % light))
        a = s.assembly("Top")
        s.insert(a, "C", "LC", source_document="bolt")
        if light:
            s.light(a, ["LC"])
        s.doc.save()
        FoamApp.closeDocument(s.doc.Name)
    close_all()
    s = Scene(document=FoamApp.openDocument(os.path.join(folder, "asm1.foamcad")))
    s.part("Box", "K", Length=20, Width=20, Height=20)
    check("reopened: the box does not load the part's file", sorted(FoamApp.listDocuments()), [s.doc.Name])
    check("a lightweight part whose file is not open is still refused", says(s.run("CAD.MEASURE", target="LC"), "lightweight"), "refused")
    check("reopened, Exact, one undo step brings the box back",
          (s.light("Top", ["LC"], on=False).succeeded, s.volume("LC"), s.doc.undo(), s.volume("LC")), (True, CYLINDER, None, 1000.0))
    close_all()
    os.rename(os.path.join(folder, "bolt.foamcad"), os.path.join(folder, "bolt.gone"))
    for light in (False, True):
        s = Scene(document=FoamApp.openDocument(os.path.join(folder, "asm%d.foamcad" % light)))
        what = "lightweight part" if light else "part"
        if light:
            check("Exact without the part's file", says(s.light("Top", ["LC"], on=False), "file of its part is missing"), "refused")
        result = s.run("CAD.ASSEMBLY.REPLACE", assembly="Top", target="LC", source="R")
        check("Replace of a %s whose file is gone" % what, (str(result.message), s.volume("LC")), ("committed", CONE))
        check("and it is an exact part", says(s.run("CAD.MEASURE", target="LC"), "lightweight"), "accepted")
        close_all()


def volume_without_density():
    """F-6-23"""
    s, a = light_scene(light=False)
    for label, params, kilos in (("no density", {}, 0.0), ("a density for one part", {"densities": {"LC": DENSITY}}, 0.000785)):
        result = s.run("CAD.ASSEMBLY.MASS", must=True, assembly=a, **params)
        got = payload(result)
        check("mass, %s: volume of every part" % label, (round(got["total_volume_mm3"], 1), round(got["total_mass_kg"], 6)), (8785.4, kilos))
        check("mass, %s: the parts without one are named" % label, "LK" in str(result.warnings) and got["unweighted"][0] == "LK", True)


def flexible_growth():
    """A part added to the sub-assembly afterwards (C++: AssemblyLink::synchronizeComponents)."""
    for flexible in (False, True):
        s, sub, _top, instance = flexible_scene(flexible)
        s.insert(sub, "K", "SN", at=(60, 0, 0))
        s.doc.recompute()
        check("%spart added to the definition of a %s instance" % ("" if flexible else "control: ", "flexible" if flexible else "rigid"),
              s.corners(instance), [(0.0, 100.0, 0.0), (30.0, 100.0, 0.0), (60.0, 100.0, 0.0)])
        close_all()
    # one member stands elsewhere (dragged, or by a joint): the new one stands by the grounded one, wherever that is listed
    for grounded in ("SA", "SB"):
        s, sub, _top, instance = flexible_scene()
        if grounded == "SB":
            for joint in [o for o in s.doc.getObject(sub).OutListRecursive if getattr(o, "ObjectToGround", None)]:
                joint.ObjectToGround = s.doc.SB
        moved = s.links(instance)[1 if grounded == "SA" else 0]
        moved.Placement = FoamApp.Placement(FoamApp.Vector(500, 0, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 30))
        s.doc.recompute()
        s.insert(sub, "K", "SN", at=(60, 0, 0))
        s.doc.recompute()
        check("part added to the definition, %s is grounded, the other one was moved" % grounded,
              (60.0, 100.0, 0.0) in s.corners(instance), True)
        close_all()


def main() -> int:
    global failed
    for scene in (exports, nested_export, failed_part_export, suppressed_export, large_mode, copies, mates, replaced, written_data,
                  answers, solver_section, own_file, missing_file, only_part_missing, flexible_answers, flexible_copies,
                  flexible_growth, light_member, mirrored_subassembly, mirrored_twice, updated_from_file,
                  lost_part, volume_without_density):
        print("== %s" % scene.__name__, flush=True)
        try:
            scene()
        except Exception:  # noqa: BLE001 - the other scenes still run
            traceback.print_exc()
            failed += 1
            print("[FAIL] %s broke off" % scene.__name__, flush=True)
        close_all()
    print("P38 COMPONENT SOURCE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


raise SystemExit(main())
