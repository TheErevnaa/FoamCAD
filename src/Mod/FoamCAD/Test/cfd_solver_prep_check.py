# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave D2 headless check: the CFD domain / regions / export-chain tools, through the facade.

Each section builds a closed-form fixture, runs the operation and asserts the geometry or the
semantic record it must leave (and that a refusal leaves nothing behind). Mesh generation stays out
of scope: sizes and levels are intent only.

Run:  foamcadcmd Test/cfd_solver_prep_check.py
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.region import SemanticRole  # noqa: E402

_failures: list[str] = []
_n = [0]
_tally = [0, 0]


def check(name: str, ok: bool, detail: str = "") -> None:
    detail = detail if len(detail) <= 260 else detail[:260] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    _tally[0 if ok else 1] += 1
    if not ok:
        _failures.append(name)


def mm(v: float) -> Quantity:
    return Quantity(float(v), "mm")


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"d2_{_n[0]}")
    graph = RevisionGraph(root_actor="user")
    regions = RegionTable()
    f = Facade(graph=graph, regions=regions, capabilities=CapabilityRegistry.from_csv(),
               journal=OperationJournal(), document=doc)
    register_cad(f)
    register_prep(f)
    register_cfd(f)
    register_naming(f)
    register_publish(f)

    def run(command_id, **params):
        _n[0] += 1
        mode = params.pop("_mode", ExecutionMode.EXECUTE)
        return f.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=graph.head, mode=mode,
            idempotency_key=f"d2-{_n[0]}", params=params))

    run.facade = f
    run.regions = regions
    return doc, run


def add(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def region(run, name):
    return next((x for x in run.regions.regions.values() if x.display_name == name), None)


# ------------------------------------------------------------ refinement presets (R4-B16)

def refinement_presets() -> None:
    print("\nR4-B16: refinement presets (body of influence / wake) are one choice")
    doc, run = session()
    body = add(doc, "Body", Part.makeBox(100, 40, 40))
    r = run("CFD.REFINEMENT_VOLUME", around=[body.Name], preset="body_of_influence", name="BOI")
    check("body_of_influence preset succeeds", r.succeeded, r.message or "")
    out = doc.getObject("BOI")
    if out is not None:
        bb = out.Shape.BoundBox
        check("box is the body grown by 0.15 L (L = 100) on every side",
              abs(bb.XLength - 130) < 1e-6 and abs(bb.YLength - 70) < 1e-6 and abs(bb.ZLength - 70) < 1e-6,
              f"{bb.XLength:.3f} x {bb.YLength:.3f} x {bb.ZLength:.3f}")
    payload = artifact(r, "refinement_volume") or {}
    check("level 3 from the preset is recorded as intent and the preset named",
          payload.get("level") == 3 and payload.get("preset") == "body_of_influence", str(payload)[:200])

    r = run("CFD.REFINEMENT_VOLUME", around=[body.Name], preset="wake", flow_axis="+x", name="Wake")
    check("wake preset with a flow axis succeeds", r.succeeded, r.message or "")
    out = doc.getObject("Wake")
    if out is not None:
        bb = out.Shape.BoundBox
        # body x 0..100: -0.1L-0.25L upstream = -35, +0.1L+3L downstream = 410
        check("wake runs 0.35 L ahead and 3.1 L behind the body",
              abs(bb.XMin - (-35)) < 1e-6 and abs(bb.XMax - 410) < 1e-6, f"x {bb.XMin:.3f}..{bb.XMax:.3f}")
    r = run("CFD.REFINEMENT_VOLUME", around=[body.Name], preset="wake", name="WakeNoFlow")
    check("wake with no flow direction is refused with a message naming the flow",
          not r.succeeded and "flow" in (r.message or "").lower(), (r.message or "")[:200])
    r = run("CFD.REFINEMENT_VOLUME", around=[body.Name], preset="body_of_influence", margin=mm(5), name="X")
    check("an explicit margin overrides the preset's", r.succeeded and abs(doc.getObject("X").Shape.BoundBox.XLength - 110) < 1e-6,
          r.message or "")
    r = run("CFD.REFINEMENT_VOLUME", around=[body.Name], preset="body_of_influence", level=7, name="Y")
    check("an explicit level overrides the preset's", (artifact(r, "refinement_volume") or {}).get("level") == 7)
    r = run("CFD.REFINEMENT_VOLUME", around=[body.Name], preset="giant")
    check("an unknown preset is refused naming the choices", not r.succeeded and "body_of_influence" in (r.message or ""),
          (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ baffle sides / thickness (R4-B15)

def baffle_options() -> None:
    print("\nR4-B15: baffle one-/two-sided and thickness (CHT baffle)")
    doc, run = session()
    sheet = add(doc, "Sheet", Part.makePlane(20, 20))
    r = run("CFD.BAFFLE_DEFINE", object=sheet.Name, name="Two")
    reg = region(run, "Two")
    check("default stays a two-sided baffle pair", r.succeeded and reg is not None
          and reg.downstream_interpretation == "baffle_pair", r.message or "")
    sheet1 = add(doc, "Sheet1", Part.makePlane(20, 20, V(0, 0, 50)))
    r = run("CFD.BAFFLE_DEFINE", object=sheet1.Name, name="One", sides="one")
    reg = region(run, "One")
    check("one-sided baffle is an internal wall", r.succeeded and reg is not None
          and reg.downstream_interpretation == "internal_wall", r.message or "")
    sheet2 = add(doc, "Sheet2", Part.makePlane(20, 20, V(0, 0, 100)))
    r = run("CFD.BAFFLE_DEFINE", object=sheet2.Name, name="Thick", thickness=mm(0.5))
    reg = region(run, "Thick")
    check("thickness makes a thickened_solid CHT baffle", r.succeeded and reg is not None
          and reg.downstream_interpretation == "thickened_solid", r.message or "")
    payload = artifact(r, "baffle") or {}
    check("the artifact records sides and thickness", payload.get("sides") == "two"
          and abs(payload.get("thickness_mm", 0) - 0.5) < 1e-9, str(payload)[:200])
    r = run("CFD.BAFFLE_DEFINE", object=sheet.Name, name="Bad", sides="one", thickness=mm(0.5))
    check("a one-sided baffle with a thickness is refused", not r.succeeded and region(run, "Bad") is None,
          (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ fan / porous jump creators (R4-m49)

def fan_and_jump() -> None:
    print("\nR4-m49: fan surface and porous-jump creators")
    doc, run = session()
    disk = add(doc, "Disk", Part.Face(Part.Wire(Part.makeCircle(10, V(0, 0, 0), V(0, 0, 1)))))
    r = run("CFD.FAN_SURFACE", object=disk.Name, name="Fan1", direction="reverse", pressure_rise_pa=Quantity(120.0, "ratio"))
    reg = region(run, "Fan1")
    check("fan surface creates a fan_disk region", r.succeeded and reg is not None
          and reg.role is SemanticRole.FAN_DISK, r.message or "")
    check("its interpretation is fan and the intent text carries the direction and rise",
          reg is not None and reg.downstream_interpretation == "fan"
          and "against" in reg.description and "120" in reg.description, getattr(reg, "description", ""))
    sheet = add(doc, "Screen", Part.makePlane(20, 20, V(0, 0, 50)))
    r = run("CFD.POROUS_JUMP", object=sheet.Name, name="Screen1", loss_coefficient=Quantity(2.5, "ratio"))
    reg = region(run, "Screen1")
    check("porous jump creates a porous_jump region", r.succeeded and reg is not None
          and reg.role is SemanticRole.POROUS_JUMP and reg.downstream_interpretation == "porous_jump",
          r.message or "")
    check("the loss coefficient is intent text", reg is not None and "2.5" in reg.description,
          getattr(reg, "description", ""))
    solid = add(doc, "Block", Part.makeBox(5, 5, 5))
    r = run("CFD.FAN_SURFACE", object=solid.Name, name="Nope")
    check("a solid is refused (a fan is a surface)", not r.succeeded and region(run, "Nope") is None,
          (r.message or "")[:200])
    r = run("CFD.POROUS_JUMP", object=sheet.Name, name="Neg", loss_coefficient=Quantity(-1.0, "ratio"))
    check("a negative loss coefficient is refused", not r.succeeded and region(run, "Neg") is None,
          (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ enclosure tags (R4-m31, R4-B10)

def enclosure_tagging() -> None:
    print("\nR4-m31 / R4-B10: enclosure faces tagged ground / symmetry / inlet / outlet / far-field")
    from foamcad.cfd import solver_hints as sh

    doc, run = session()
    body = add(doc, "Car", Part.makeBox(40, 20, 10))
    tags = sh.enclosure_tags("+x", ground="-z", symmetry="-y")
    r = run("CFD.ENCLOSURE.BOX", around=[body.Name], template="ground", flow_axis="+x",
            tag_faces=tags, name="Tunnel")
    check("enclosure with tag_faces succeeds", r.succeeded, r.message or "")
    enc = doc.getObject("Tunnel")
    roles = {}
    for reg in run.regions.regions.values():
        roles.setdefault(reg.role.value, []).append(reg)
    check("regions of the right roles exist (1 ground, 1 symmetry, 1 inlet, 1 outlet, 1 far-field over +y and +z)",
          {k: len(v) for k, v in roles.items()} == {"ground": 1, "symmetry": 1, "inlet": 1, "outlet": 1, "farfield": 1},
          str({k: len(v) for k, v in roles.items()}))
    if enc is not None and "ground" in roles:
        ground = roles["ground"][0]
        members = [m for (sid, _rev), mem in run.regions.memberships.items() if sid == ground.sem_id
                   for m in mem.members]
        face = enc.Shape.getElement(members[0].subelement) if members else None
        n = face.normalAt(0, 0) if face is not None else None
        check("the ground region is the box's -Z face", face is not None and abs(n.z + 1) < 1e-9
              and abs(face.CenterOfMass.z - enc.Shape.BoundBox.ZMin) < 1e-9,
              f"{members[0].subelement if members else None} normal {n}")
    payload = artifact(r, "enclosure") or {}
    check("the artifact lists the tags it applied", payload.get("tag_faces", {}).get("-z") == "ground",
          str(payload.get("tag_faces")))

    # with the obstacle subtracted in the same command, the tags land on the fluid domain faces
    doc2, run2 = session()
    b2 = add(doc2, "Car", Part.makeBox(40, 20, 10))
    r2 = run2("CFD.ENCLOSURE.BOX", around=[b2.Name], margins={"upstream": mm(20), "downstream": mm(40),
                                                             "side": mm(20), "top": mm(20), "bottom": mm(20)},
              tag_faces={"-z": "ground", "+x": "outlet"}, subtract_obstacles=True, name="Tun2")
    check("tagging with subtract_obstacles succeeds", r2.succeeded, r2.message or "")
    ground2 = [x for x in run2.regions.regions.values() if x.role is SemanticRole.GROUND]
    mem2 = [m for (sid, _rev), mem in run2.regions.memberships.items()
            if ground2 and sid == ground2[0].sem_id for m in mem.members]
    fluid = doc2.getObject("FluidDomain")
    check("the ground region sits on the fluid domain (the cut result), not the vanished box",
          bool(mem2) and fluid is not None and mem2[0].object_name == fluid.Name,
          str([(m.object_name, m.subelement) for m in mem2]))
    r3 = run("CFD.ENCLOSURE.BOX", around=[body.Name], tag_faces={"-z": "floor"}, name="BadTag")
    check("an unknown role is refused and creates nothing", not r3.succeeded and doc.getObject("BadTag") is None,
          (r3.message or "")[:200])
    FoamApp.closeDocument(doc.Name)
    FoamApp.closeDocument(doc2.Name)


# ------------------------------------------------------------ rotating / porous zone from an axis face (R4-B12 narrowed)

def axis_zone() -> None:
    print("\nR4-B12: rotating / porous zone sized from a cylindrical face")
    doc, run = session()
    add(doc, "Shaft", Part.makeCylinder(10, 30, V(5, 5, 0), V(0, 1, 0)))
    add(doc, "Air", Part.makeBox(100, 100, 100, V(-50, -50, -50)))
    r = run("CFD.ROTATING_REGION", fluid="Air", axis_from="Shaft.Face1", zone_margin=mm(2), name="Rotor")
    check("rotating zone from the shaft face succeeds", r.succeeded, r.message or "")
    zone = doc.getObject("Rotor")
    bb = zone.Shape.BoundBox if zone is not None else None
    check("the zone cylinder follows the face's Y axis, radius 10+2 and length 30+4 from y 5-2",
          bb is not None and abs(bb.YLength - 34) < 1e-6 and abs(bb.XLength - 24) < 1e-6
          and abs(bb.ZLength - 24) < 1e-6 and abs(bb.YMin - 3) < 1e-6,
          "" if bb is None else f"{bb.XLength:.3f} x {bb.YLength:.3f} x {bb.ZLength:.3f}, y0 {bb.YMin:.3f}")
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    add(doc, "Shaft", Part.makeCylinder(10, 30, V(5, 5, 0), V(0, 1, 0)))
    add(doc, "Air", Part.makeBox(100, 100, 100, V(-50, -50, -50)))
    r = run("CFD.POROUS_REGION", fluid="Air", axis_from="Shaft.Face1", name="Filter")
    check("porous zone from the same face succeeds", r.succeeded, r.message or "")
    add(doc, "Pl", Part.makePlane(10, 10))
    r = run("CFD.ROTATING_REGION", fluid="Air", axis_from="Pl.Face1", name="Bad")
    check("a planar face is refused naming a cylindrical face", not r.succeeded and "cylindrical" in (r.message or ""),
          (r.message or "")[:200])
    r = run("CFD.ROTATING_REGION", fluid="Air", axis_from="Shaft.Face1", radius=mm(5), name="Bad2")
    check("axis_from together with an explicit radius is refused", not r.succeeded, (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ CHT gap close (R4-B13)

def cht_gap() -> None:
    print("\nR4-B13: CHT split closes a small gap")
    doc, run = session()
    add(doc, "Fluid", Part.makeBox(20, 20, 10))
    add(doc, "Chip", Part.makeBox(10, 10, 5, V(5, 5, 10.3)))
    r = run("CFD.CHT_SPLIT", fluid="Fluid", solid="Chip", tolerance=mm(0.001))
    check("without close_gap the 0.3 mm gap is refused", not r.succeeded, (r.message or "")[:200])
    r = run("CFD.CHT_SPLIT", fluid="Fluid", solid="Chip", tolerance=mm(0.001), close_gap=mm(0.5))
    contact = artifact(r, "cht_contact") or {}
    check("with close_gap 0.5 mm it pairs and discloses the closed gap",
          r.succeeded and abs((contact.get("closed_gap_mm") or 0) - 0.3) < 1e-6,
          (r.message or "") + str({k: contact.get(k) for k in ("closed_gap_mm", "measured_gap_mm")}))
    check("the closed gap is a warning", any("0.3" in w and "closed" in w for w in r.warnings), str(r.warnings)[:200])
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    add(doc, "Fluid", Part.makeBox(20, 20, 10))
    add(doc, "Chip", Part.makeBox(10, 10, 5, V(5, 5, 12)))
    r = run("CFD.CHT_SPLIT", fluid="Fluid", solid="Chip", tolerance=mm(0.001), close_gap=mm(0.5))
    check("a 2 mm gap beyond close_gap is still refused", not r.succeeded, (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ share topology automation (R4-B14)

def share_auto() -> None:
    print("\nR4-B14: share topology picks bodies, estimates tolerance, assigns overlap ownership")
    doc, run = session()
    add(doc, "A", Part.makeBox(10, 10, 10))
    add(doc, "B", Part.makeBox(10, 10, 10, V(10, 0, 0)))
    add(doc, "Far", Part.makeBox(10, 10, 10, V(100, 0, 0)))
    r = run("PREP.SHARE_TOPOLOGY")
    art = artifact(r, "shared_topology") or {}
    check("no bodies: the two touching bodies are found, the far one left out",
          r.succeeded and art.get("auto_bodies") is True, (r.message or "") + str(art)[:200])
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    add(doc, "A", Part.makeBox(10, 10, 10))
    add(doc, "B", Part.makeBox(10, 10, 10, V(10.02, 0, 0)))
    r = run("PREP.SHARE_TOPOLOGY", bodies=["A", "B"], auto_tolerance=True)
    check("auto_tolerance closes a 0.02 mm joint gap and says what it estimated",
          r.succeeded and any("tolerance estimated" in w for w in r.warnings),
          (r.message or "") + str(r.warnings)[:200])
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    add(doc, "A", Part.makeBox(10, 10, 10))
    add(doc, "B", Part.makeBox(10, 10, 10, V(8, 0, 0)))
    r = run("PREP.SHARE_TOPOLOGY", bodies=["A", "B"])
    check("an overlap is refused by default", not r.succeeded, (r.message or "")[:200])
    r = run("PREP.SHARE_TOPOLOGY", bodies=["A", "B"], overlap_owner="first")
    va, vb = doc.getObject("A").Shape.Volume, doc.getObject("B").Shape.Volume
    check("overlap_owner=first keeps the overlap in A and trims B",
          r.succeeded and abs(vb - 800) < 1e-3 and abs(va - 1000) < 1e-3,
          (r.message or "") + f" A {va:.1f} B {vb:.1f}")
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ subtract obstacle naming (R4-B11)

def subtract_naming() -> None:
    print("\nR4-B11: subtract obstacle names the walls in the same step")
    doc, run = session()
    add(doc, "Domain", Part.makeBox(100, 50, 50))
    add(doc, "Ob1", Part.makeBox(10, 10, 10, V(20, 20, 20)))
    add(doc, "Ob2", Part.makeCylinder(5, 20, V(70, 25, 15)))
    r = run("CFD.SUBTRACT_OBSTACLE", enclosure="Domain", obstacles=["Ob1", "Ob2"], name_walls="per_obstacle",
            wall_prefix="Wall")
    walls = [x for x in run.regions.regions.values() if x.role is SemanticRole.WALL]
    check("subtract succeeded and made one wall region per obstacle", r.succeeded and len(walls) == 2,
          (r.message or "") + str([w.display_name for w in walls]))
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    add(doc, "Domain", Part.makeBox(100, 50, 50))
    add(doc, "Ob1", Part.makeBox(10, 10, 10, V(20, 20, 20)))
    add(doc, "Ob2", Part.makeBox(10, 10, 10, V(60, 20, 20)))
    r = run("CFD.SUBTRACT_OBSTACLE", enclosure="Domain", obstacles=["Ob1", "Ob2"], name_walls="combined")
    walls = [x for x in run.regions.regions.values() if x.role is SemanticRole.WALL]
    check("combined makes one wall region", r.succeeded and len(walls) == 1, (r.message or "") + str(len(walls)))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ cap all openings (R4-B8 / R4-m26)

def cap_all() -> None:
    print("\nR4-B8 / R4-m26: cap every opening of a duct in one command, optional extension")
    doc, run = session()
    add(doc, "Skin", Part.makeCylinder(5, 40, V(0, 0, 0), V(0, 0, 1)).Faces[0])
    r = run("CFD.CAP_ALL_OPENINGS", walls=["Skin"], name="Air")
    art = artifact(r, "cap_all_openings") or {}
    air = doc.getObject("Air")
    want = math.pi * 25 * 40
    check("cap all succeeds and extracts one fluid solid of the duct volume",
          r.succeeded and air is not None and abs(air.Shape.Volume - want) < 1e-3 * want,
          (r.message or "") + ("" if air is None else f" vol {air.Shape.Volume:.2f}"))
    check("both ends were named as regions", len(art.get("ends", [])) == 2, str(art)[:200])
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    add(doc, "Skin", Part.makeCylinder(5, 40, V(0, 0, 0), V(0, 0, 1)).Faces[0])
    r = run("CFD.CAP_ALL_OPENINGS", walls=["Skin"], name="Air", extension=mm(10))
    air = doc.getObject("Air")
    check("an extension of 10 mm per end lengthens the fluid to 60 mm",
          r.succeeded and air is not None and abs(air.Shape.BoundBox.ZLength - 60) < 1e-6,
          (r.message or "") + ("" if air is None else f" z {air.Shape.BoundBox.ZLength:.3f}"))
    r = run("CFD.CAP_ALL_OPENINGS", walls=["Skin"], extension=mm(-1))
    check("a negative extension is refused", not r.succeeded, (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ adjacency selection (R4-B19)

def adjacency() -> None:
    print("\nR4-B19: select the faces touching a region")
    doc, run = session()
    add(doc, "Box", Part.makeBox(10, 10, 10))
    r = run("SEM.SELECT_ADJACENT", seed_faces=["Box.Face1"])
    art = artifact(r, "adjacent_faces") or {}
    check("a box face touches four faces (not itself, not the opposite)",
          r.succeeded and art.get("count") == 4 and "Box.Face1" not in art.get("faces", [])
          and "Box.Face2" not in art.get("faces", []), (r.message or "") + str(art.get("faces")))
    r = run("SEM.SELECT_ADJACENT", seed_faces=["Box.Face1"], rings=2)
    art = artifact(r, "adjacent_faces") or {}
    check("ring 2 reaches the opposite face", r.succeeded and art.get("count") == 5, str(art.get("by_ring")))
    r = run("SEM.SELECT_ADJACENT", seed_faces=["Box.Face1"], save_as="Around")
    check("save_as stores a named selection", r.succeeded, (r.message or "")[:200])
    r = run("SEM.SELECT_ADJACENT")
    check("no seed is refused", not r.succeeded, (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ size and proximity hints (R4-m55..m57)

def size_hints() -> None:
    print("\nR4-m55..m57: per-region size / curvature hints and proximity hints")
    doc, run = session()
    add(doc, "Box", Part.makeBox(10, 10, 10))
    run("SEM.SURFACE.CREATE", name="Top", role="wall", members=["Box.Face6"])
    reg = region(run, "Top")
    r = run("CFD.SIZE_HINT", regions=[str(reg.sem_id)], target_size=mm(0.5), curvature_points=24)
    reg = region(run, "Top")
    check("size and curvature hints are written to the region tags",
          r.succeeded and any(t.startswith("size_hint_mm:") for t in reg.tags)
          and any(t.startswith("curvature_points:") for t in reg.tags),
          (r.message or "") + str(sorted(reg.tags)))
    r = run("CFD.SIZE_HINT", regions=[str(reg.sem_id)], clear=True)
    reg = region(run, "Top")
    check("clear removes them",
          r.succeeded and not any(t.startswith(("size_hint_mm:", "curvature_points:")) for t in reg.tags),
          str(sorted(reg.tags)))
    r = run("CFD.SIZE_HINT", regions=[str(reg.sem_id)])
    check("no value is refused", not r.succeeded, (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    add(doc, "P", Part.makeBox(10, 10, 10))
    add(doc, "Q", Part.makeBox(10, 10, 10, V(10.6, 0, 0)))
    run("SEM.SURFACE.CREATE", name="PFace", role="wall", members=["P.Face6"])
    r = run("CFD.PROXIMITY_HINTS", bodies=["P", "Q"], max_gap=mm(2), cells_across=3)
    art = artifact(r, "proximity_hints") or {}
    reg = region(run, "PFace")
    hint = [t for t in (reg.tags if reg else ()) if t.startswith("size_hint_mm:")]
    check("a 0.6 mm gap at 3 cells gives 0.2 mm on the named face",
          r.succeeded and len(art.get("pairs", [])) >= 1 and bool(hint)
          and abs(float(hint[0].split(":")[1]) - 0.2) < 1e-6,
          (r.message or "") + str(hint) + str(art.get("pairs"))[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ export for solver (R4-B21)

def export_solver() -> None:
    print("\nR4-B21: one-step export for a solver")
    doc, run = session()
    add(doc, "Duct", Part.makeBox(40, 10, 10))
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=["Duct.Face1"])
    run("SEM.SURFACE.CREATE", name="Outlet", role="outlet", members=["Duct.Face2"])
    run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=[f"Duct.Face{i}" for i in (3, 4, 5, 6)])
    run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Duct"])
    run("CFD.SIZE_HINT", regions=[str(region(run, "Inlet").sem_id)], target_size=mm(0.5))
    out = tempfile.mkdtemp(prefix="d2_export_")
    r = run("PUB.EXPORT_FOR_SOLVER", output_dir=out, require_fluid_volume=False, package=False)
    art = artifact(r, "export_for_solver") or {}
    stls = []
    for _root, _d, files in os.walk(out):
        stls += [f for f in files if f.endswith(".stl")]
    check("the geometry set and a summary were written",
          r.succeeded and os.path.isfile(os.path.join(out, "export_for_solver.json")) and len(stls) >= 2,
          (r.message or "") + str(stls) + str(art)[:100])
    import json
    with open(os.path.join(out, "cfd_geometry.json"), encoding="utf-8") as handle:
        manifest = json.load(handle)
    rows = manifest["regions"]
    check("the manifest carries the size hint of Inlet and none for the others",
          rows.get("inlet", {}).get("size_hint_mm") == 0.5 and "size_hint_mm" not in rows.get("outlet", {}),
          str({k: v.get("size_hint_mm") for k, v in rows.items()}))
    # D-B036-8: the summary lists the set's files; package.json lists only files in its own folder
    full = os.path.join(out, "full")
    r = run("PUB.EXPORT_FOR_SOLVER", output_dir=full, require_fluid_volume=False)
    with open(os.path.join(full, "export_for_solver.json"), encoding="utf-8") as handle:
        files = json.load(handle)["geometry_set"]["files"]
    check("the summary lists every file of the geometry set, relative to it",
          r.succeeded and bool(files) and all(os.path.isfile(os.path.join(full, f)) for f in files), str(files))
    with open(os.path.join(full, "foamcad_package", "package.json"), encoding="utf-8") as handle:
        listed = json.load(handle)["files"]
    check("package.json lists only files that sit beside it",
          "cfd_geometry" not in listed
          and all(os.path.isfile(os.path.join(full, "foamcad_package", f)) for f in listed.values()), str(listed))
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    add(doc, "Duct", Part.makeBox(40, 10, 10))
    r = run("PUB.EXPORT_FOR_SOLVER", output_dir=os.path.join(out, "x"))
    check("an unpublishable model is refused and no summary claims success",
          not r.succeeded and not os.path.exists(os.path.join(out, "x", "export_for_solver.json")),
          (r.message or "")[:200])
    FoamApp.closeDocument(doc.Name)


SECTIONS = [refinement_presets, baffle_options, fan_and_jump, enclosure_tagging, axis_zone, cht_gap,
            share_auto, subtract_naming, cap_all, adjacency, size_hints, export_solver]


def main() -> None:
    for section in SECTIONS:
        section()
    print()
    print(f"CHECKS: {_tally[0]} passed, {_tally[1]} failed")
    if _failures:
        print(f"RESULT: FAIL ({len(_failures)}): {_failures}")
    else:
        print("RESULT: PASS")


main()
