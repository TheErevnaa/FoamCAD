# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-7: symmetry-plane cut, periodic sector cut, midsurface extraction (wave B / B7).

Drives the facade, headless, against closed-form volumes and areas. Every fixture is
a box, cylinder or sphere, so each expected number is arithmetic.

  * SYMMETRY      box 100x40x40 minus a sphere r=8 centred on the plane y=20. Named
                  inlet (x=0) and outlet (x=100) faces. CFD.SYMMETRY_CUT keeps half:
                  volume (V_box - V_sphere)/2, the cut face tagged `symmetry` with the
                  exact area 100*40 - pi*8^2 (the plane section minus the disc),
                  inlet/outlet follow their faces (identity), one revision per op.
                  A second cut on z=20 makes a quarter and a second symmetry patch.
                  An asymmetric domain (sphere off the plane) is refused and nothing
                  changes. A plane missing the body is refused.
  * PERIODIC      annulus R 10..50, h 20, three posts r=3 at 0/120/240 deg on R=30.
                  CFD.PERIODIC_SECTOR 120 deg: volume V/3, two periodic_side regions
                  paired as a `periodic` interface, the recovered transform is a
                  rotation of 120 deg about Z, deviation under 1e-6 mm. Not-periodic
                  geometry (one post) and a non-dividing angle (100) are refused.
                  A post-free ring with a 180 deg sector is the half-turn case.
  * MIDSURFACE    plate 60x40x2 with a 10 mm hole: one patch at z=1, area equal to the
                  plate face, thickness 2. Two stacked plates give two patches with
                  their own thicknesses. A tube (curved walls) and an L bracket (a
                  junction): the tube is refused with the reason (declared limit); the
                  bracket's patches are extended to meet at the junction (BUG-971).

Run:  foamcadcmd Test/cfd_cuts_check.py   (or run_checks.py --filter cfd_cuts)
"""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path

if os.environ.get("B7_USE_SRC") == "1":  # develop against src/ instead of the build copy
    for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
        del sys.modules[_name]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    ExecutionMode,
    Facade,
    Quantity,
    Source,
)
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    detail = detail if len(detail) <= 300 else detail[:300] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)
    if not ok:
        _failures.append(name)


def mm(v: float) -> Quantity:
    return Quantity(float(v), "mm")


def deg(v: float) -> Quantity:
    return Quantity(float(v), "deg")


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"cuts_{_n[0]}")
    graph = RevisionGraph(root_actor="user")
    regions = RegionTable()
    f = Facade(graph=graph, regions=regions, capabilities=CapabilityRegistry.from_csv(os.environ.get("B7_MATRIX") or None),
               journal=OperationJournal(), document=doc)
    register_cad(f)
    register_prep(f)
    register_cfd(f)
    register_naming(f)

    def run(command_id, **params):
        _n[0] += 1
        return f.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
            idempotency_key=f"cuts-{_n[0]}", params=params))

    _GRAPHS[id(f)] = (graph, regions)
    return doc, run, f, graph


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def rel(a, b):
    return abs(a - b) / max(abs(b), 1e-12)


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


_GRAPHS = {}


def graph_of(f):
    return _GRAPHS[id(f)][0]


def region_faces(f, doc, sem_id):
    """The faces the region names at the head revision, as shapes."""
    from foamcad.semantic.ids import SemanticId  # noqa: PLC0415
    membership = _GRAPHS[id(f)][1].memberships.get((SemanticId.parse(str(sem_id)), graph_of(f).head))
    out = []
    for ref in (membership.members if membership else ()):
        obj = doc.getObject(ref.object_name)
        out.append(obj.Shape.getElement(ref.subelement))
    return out


def named_region(run, f, role, name, members):
    r = run("SEM.SURFACE.CREATE", name=name, role=role, members=members)
    payload = artifact(r, "semantic_region")
    return r, (payload or {}).get("sem_id")


def face_at(shape, axis, value, tol=1e-6):
    """1-based index of the planar face lying on the plane axis=value."""
    for i, face in enumerate(shape.Faces, start=1):
        box = face.BoundBox
        lo, hi = getattr(box, axis + "Min"), getattr(box, axis + "Max")
        if abs(lo - value) < tol and abs(hi - value) < tol:
            return i
    return None


V_BOX = 100.0 * 40.0 * 40.0
V_SPHERE = 4.0 / 3.0 * math.pi * 8.0 ** 3


def fluid_box_sphere(run, doc, sphere_y=20.0):
    feature(doc, "Enclosure", Part.makeBox(100, 40, 40))
    feature(doc, "Ball", Part.makeSphere(8.0, V(50, sphere_y, 20)))
    r = run("CFD.SUBTRACT_OBSTACLE", enclosure="Enclosure", obstacle="Ball", name="Fluid")
    assert r.succeeded, r.message
    return doc.getObject("Fluid")


def symmetry():
    print("\nSYMMETRY: half and quarter of a box minus a sphere")
    doc, run, f, graph = session()
    fluid = fluid_box_sphere(run, doc)
    inlet_i = face_at(fluid.Shape, "X", 0.0)
    outlet_i = face_at(fluid.Shape, "X", 100.0)
    _, inlet = named_region(run, f, "inlet", "Inlet", [f"Fluid.Face{inlet_i}"])
    _, outlet = named_region(run, f, "outlet", "Outlet", [f"Fluid.Face{outlet_i}"])
    check("fixture: inlet and outlet named", bool(inlet) and bool(outlet))
    head0 = graph.head

    r = run("CFD.SYMMETRY_CUT", object="Fluid", plane="XZ", offset=mm(20), keep="positive")
    check("CFD.SYMMETRY_CUT executed", r.succeeded, r.message)
    if not r.succeeded:
        return
    payload = artifact(r, "symmetry_cut") or {}
    fluid = doc.getObject(payload.get("result"))
    shape = fluid.Shape
    want = (V_BOX - V_SPHERE) / 2.0
    check("kept volume is half the domain", rel(shape.Volume, want) < 1e-6,
          f"{shape.Volume:.6f} vs {want:.6f}")
    check("result is one closed solid", len(shape.Solids) == 1 and shape.isClosed())
    bb = shape.BoundBox
    check("kept the positive side (y 20..40)", abs(bb.YMin - 20.0) < 1e-6 and abs(bb.YMax - 40.0) < 1e-6,
          f"y {bb.YMin}..{bb.YMax}")
    sym_id = payload.get("region")
    faces = region_faces(f, doc, sym_id) if sym_id else []
    # The cut face: the 100x40 plane section at y=20 is 100x40; the sphere removes a disc of
    # radius 8 centred on it.
    area_want = 100.0 * 40.0 - math.pi * 64.0
    got = sum(face.Area for face in faces)
    check("symmetry patch exists on the cut plane", len(faces) >= 1, f"{len(faces)} face(s)")
    check("symmetry patch area is 100*40 - pi*8^2", rel(got, area_want) < 1e-6, f"{got:.6f} vs {area_want:.6f}")
    check("symmetry patch lies on y=20",
          all(abs(x.BoundBox.YMin - 20.0) < 1e-6 and abs(x.BoundBox.YMax - 20.0) < 1e-6 for x in faces))
    from foamcad.semantic.ids import SemanticId  # noqa: PLC0415
    role = _GRAPHS[id(f)][1].get_region(SemanticId.parse(sym_id)).role.value
    check("patch role is symmetry", role == "symmetry", role)

    def follows(sem_id, axis, value, area):
        fs = region_faces(f, doc, sem_id)
        ok = bool(fs) and all(
            abs(getattr(x.BoundBox, axis + "Min") - value) < 1e-6
            and abs(getattr(x.BoundBox, axis + "Max") - value) < 1e-6 for x in fs)
        return ok and rel(sum(x.Area for x in fs), area) < 1e-6, sum(x.Area for x in fs)

    ok, a = follows(inlet, "X", 0.0, 40.0 * 20.0)
    check("inlet region still names the x=0 face (now 40x20)", ok, f"area {a}")
    ok, a = follows(outlet, "X", 100.0, 40.0 * 20.0)
    check("outlet region still names the x=100 face (now 40x20)", ok, f"area {a}")
    check("exactly one revision for the cut", graph.head != head0)
    volume_owners = [ref.object_name for (sid, rev), m in _GRAPHS[id(f)][1].memberships.items()
                     if rev == graph.head and _GRAPHS[id(f)][1].regions[sid].role.value == "fluid_volume"
                     for ref in m.members if not ref.subelement]
    check("the fluid volume region follows to the half-domain object", volume_owners == [fluid.Name],
          str(volume_owners))

    r2 = run("CFD.SYMMETRY_CUT", object=fluid.Name, plane="XY", offset=mm(20), keep="positive",
             name="Symmetry Z")
    check("second cut (quarter) executed", r2.succeeded, r2.message)
    if r2.succeeded:
        fluid = doc.getObject(artifact(r2, "symmetry_cut")["result"])
        check("quarter volume", rel(fluid.Shape.Volume, want / 2.0) < 1e-6,
              f"{fluid.Shape.Volume:.6f} vs {want / 2.0:.6f}")
        first = region_faces(f, doc, sym_id)
        check("first symmetry patch still on y=20 after the second cut",
              bool(first) and all(abs(x.BoundBox.YMin - 20.0) < 1e-6 for x in first))
        check("inlet still follows (now 20x20)", follows(inlet, "X", 0.0, 400.0)[0])

    # Refusals leave the model alone.
    doc2, run2, f2, graph2 = session()
    fluid2 = fluid_box_sphere(run2, doc2, sphere_y=25.0)  # sphere off the plane: not symmetric
    vol, head = fluid2.Shape.Volume, graph2.head
    r = run2("CFD.SYMMETRY_CUT", object="Fluid", plane="XZ", offset=mm(20), keep="positive")
    check("asymmetric domain refused", not r.succeeded, r.message)
    check("refusal names the asymmetry and the way out",
          "symmetr" in (r.message or "").lower() and "verify_symmetry" in (r.message or ""), r.message)
    check("refusal changed nothing", abs(fluid2.Shape.Volume - vol) < 1e-9 and graph2.head == head)
    r = run2("CFD.SYMMETRY_CUT", object="Fluid", plane="XZ", offset=mm(20), keep="positive",
             verify_symmetry=False)
    check("verify_symmetry=False cuts the asymmetric domain anyway", r.succeeded, r.message)
    r = run2("CFD.SYMMETRY_CUT", object="Fluid", plane="XZ", offset=mm(500), keep="positive",
             verify_symmetry=False)
    check("plane missing the body refused", not r.succeeded and "does not" in (r.message or ""), r.message)
    r = run2("CFD.SYMMETRY_CUT", object="Fluid", plane="AB", offset=mm(0))
    check("unknown plane refused", not r.succeeded, r.message)


def rotated_posts(doc, name_cut, count_posts=3, step=120.0):
    ring = Part.makeCylinder(50.0, 20.0).cut(Part.makeCylinder(10.0, 20.0))
    feature(doc, "Ring", ring)
    posts = []
    for k in range(count_posts):
        a = math.radians(step * k)
        posts.append(Part.makeCylinder(3.0, 20.0, V(30 * math.cos(a), 30 * math.sin(a), 0)))
    feature(doc, "Posts", Part.Compound(posts))


def periodic():
    print("\nPERIODIC: 120 degree sector of a three-post annulus")
    doc, run, f, graph = session()
    rotated_posts(doc, "Fluid")
    r = run("CFD.SUBTRACT_OBSTACLE", enclosure="Ring", obstacle="Posts", name="Fluid")
    check("fixture: annulus minus posts", r.succeeded, r.message)
    fluid = doc.getObject("Fluid")
    total = fluid.Shape.Volume
    outer = next(i for i, x in enumerate(fluid.Shape.Faces, 1)
                 if isinstance(x.Surface, Part.Cylinder) and abs(x.Surface.Radius - 50.0) < 1e-9)
    _, wall = named_region(run, f, "wall", "Outer wall", [f"Fluid.Face{outer}"])
    head0 = graph.head
    r = run("CFD.PERIODIC_SECTOR", object="Fluid", axis=[0, 0, 1], angle=deg(120), start=deg(60))
    check("CFD.PERIODIC_SECTOR executed", r.succeeded, r.message)
    if not r.succeeded:
        return
    p = artifact(r, "periodic_sector") or {}
    fluid = doc.getObject(p.get("result"))
    shape = fluid.Shape
    check("sector volume is a third", rel(shape.Volume, total / 3.0) < 1e-6,
          f"{shape.Volume:.6f} vs {total / 3.0:.6f}")
    check("one closed solid", len(shape.Solids) == 1 and shape.isClosed())
    a_faces = region_faces(f, doc, p.get("side_a"))
    b_faces = region_faces(f, doc, p.get("side_b"))
    area_want = 40.0 * 20.0 - 0.0  # radial section 10..50 x height 20; posts avoid the cut planes
    check("side A is the 800 mm2 radial section", rel(sum(x.Area for x in a_faces), area_want) < 1e-6,
          str(sum(x.Area for x in a_faces)))
    check("side B is the 800 mm2 radial section", rel(sum(x.Area for x in b_faces), area_want) < 1e-6,
          str(sum(x.Area for x in b_faces)))
    t = p.get("transform") or {}
    check("transform is a rotation", t.get("type") == "rotation", str(t))
    check("rotation angle is 120 deg", abs(abs(t.get("angle_deg", 0.0)) - 120.0) < 1e-6, str(t.get("angle_deg")))
    check("rotation axis is Z", abs(abs(t.get("axis_direction", [0, 0, 0])[2]) - 1.0) < 1e-9, str(t))
    check("pairing deviation under 1e-6 mm", t.get("max_deviation", 1.0) < 1e-6, str(t.get("max_deviation")))
    check("periodic interface recorded", bool(p.get("interface")))
    from foamcad.semantic.validate import check_pairs_geometrically_plausible  # noqa: PLC0415
    findings = check_pairs_geometrically_plausible(_GRAPHS[id(f)][1], graph.head)
    ids = sorted(x.finding_id for x in findings)
    check("publish gate finds the transform, no blocking pair finding",
          "INTERFACE.PERIODIC_TRANSFORM" in ids and not any(
              x.severity.name == "BLOCKING" for x in findings), str(ids))
    check("one revision for the cut", graph.head != head0)
    wall_faces = region_faces(f, doc, wall)
    wall_area = sum(x.Area for x in wall_faces)
    check("outer wall region follows onto the sector (a third of 2*pi*50*20)",
          bool(wall_faces) and rel(wall_area, 2 * math.pi * 50.0 * 20.0 / 3.0) < 1e-6
          and all(abs(x.Surface.Radius - 50.0) < 1e-9 for x in wall_faces), f"{wall_area:.6f}")
    n = p.get("sectors")
    check("reports 3 sectors make the full turn", n == 3, str(n))

    # Posts centred ON the cut planes: each cut face is split by the post into two faces.
    doc4, run4, f4, graph4 = session()
    rotated_posts(doc4, "Fluid", count_posts=4, step=90.0)
    run4("CFD.SUBTRACT_OBSTACLE", enclosure="Ring", obstacle="Posts", name="Fluid")
    total4 = doc4.getObject("Fluid").Shape.Volume
    r = run4("CFD.PERIODIC_SECTOR", object="Fluid", axis=[0, 0, 1], angle=deg(90))
    check("90 deg sector with posts on both cut planes executed", r.succeeded, r.message)
    if r.succeeded:
        p4 = artifact(r, "periodic_sector")
        sector = doc4.getObject(p4["result"])
        check("quarter volume", rel(sector.Shape.Volume, total4 / 4.0) < 1e-6,
              f"{sector.Shape.Volume:.6f} vs {total4 / 4.0:.6f}")
        fa, fb = region_faces(f4, doc4, p4["side_a"]), region_faces(f4, doc4, p4["side_b"])
        check("each side is two faces (the post splits the cut)", len(fa) == 2 and len(fb) == 2,
              f"{len(fa)} / {len(fb)}")
        check("rotation of 90 deg recovered over the split faces",
              abs(abs(p4["transform"]["angle_deg"]) - 90.0) < 1e-6 and p4["transform"]["max_deviation"] < 1e-6,
              str(p4["transform"]))

    # Refusals.
    doc2, run2, f2, graph2 = session()
    rotated_posts(doc2, "Fluid", count_posts=1)
    run2("CFD.SUBTRACT_OBSTACLE", enclosure="Ring", obstacle="Posts", name="Fluid")
    fl2 = doc2.getObject("Fluid")
    vol, head = fl2.Shape.Volume, graph2.head
    r = run2("CFD.PERIODIC_SECTOR", object="Fluid", axis=[0, 0, 1], angle=deg(120))
    check("not rotationally periodic refused", not r.succeeded and "period" in (r.message or "").lower(),
          r.message)
    check("refusal changed nothing", abs(fl2.Shape.Volume - vol) < 1e-9 and graph2.head == head
          and doc2.getObject("PeriodicSector") is None)
    doc3, run3, f3, graph3 = session()
    feature(doc3, "Ring", Part.makeCylinder(50.0, 20.0).cut(Part.makeCylinder(10.0, 20.0)))
    r = run3("CFD.PERIODIC_SECTOR", object="Ring", axis=[0, 0, 1], angle=deg(100))
    check("an angle that does not divide 360 refused", not r.succeeded and "360" in (r.message or ""),
          r.message)
    r = run3("CFD.PERIODIC_SECTOR", object="Ring", axis=[0, 0, 1], angle=deg(180))
    check("half-turn (180 deg) sector executed", r.succeeded, r.message)
    if r.succeeded:
        ring = doc3.getObject(artifact(r, "periodic_sector")["result"])
        want = math.pi * (50.0 ** 2 - 10.0 ** 2) * 20.0 / 2.0
        check("half ring volume", rel(ring.Shape.Volume, want) < 1e-6, f"{ring.Shape.Volume:.6f} vs {want:.6f}")
        t = (artifact(r, "periodic_sector") or {}).get("transform") or {}
        check("half-turn transform recovered", t.get("type") == "rotation"
              and abs(abs(t.get("angle_deg", 0)) - 180.0) < 1e-6, str(t))


def midsurface():
    print("\nMIDSURFACE: plates (supported), tube and bracket (declared limits)")
    doc, run, f, graph = session()
    plate = Part.makeBox(60, 40, 2).cut(Part.makeCylinder(5.0, 2.0, V(30, 20, 0)))
    feature(doc, "Plate", plate)
    r = run("CFD.MIDSURFACE", object="Plate")
    check("CFD.MIDSURFACE on a plate executed", r.succeeded, r.message)
    if r.succeeded:
        p = artifact(r, "midsurface") or {}
        out = doc.getObject(p.get("result", "Midsurface"))
        face_area = 60.0 * 40.0 - math.pi * 25.0
        check("one patch", len(out.Shape.Faces) == 1, str(len(out.Shape.Faces)))
        check("patch area equals the plate face", rel(out.Shape.Area, face_area) < 1e-6,
              f"{out.Shape.Area:.6f} vs {face_area:.6f}")
        bb = out.Shape.BoundBox
        check("patch is at mid-thickness z=1", abs(bb.ZMin - 1.0) < 1e-9 and abs(bb.ZMax - 1.0) < 1e-9,
              f"z {bb.ZMin}..{bb.ZMax}")
        check("thickness reported 2 mm", abs((p.get("pairs") or [{}])[0].get("thickness_mm", 0) - 2.0) < 1e-9,
              str(p.get("pairs")))
        check("source body is unchanged", rel(plate.Volume, doc.getObject("Plate").Shape.Volume) < 1e-12)
        check("region tagged thin_wall (review required)", bool(p.get("region")))
        check("uncovered skin area reported", "uncovered_area_mm2" in p, str(sorted(p)))

    doc2, run2, f2, g2 = session()
    feature(doc2, "Two", Part.Compound([Part.makeBox(30, 30, 2),
                                         Part.makeBox(30, 30, 4, V(60, 0, 0))]))
    r = run2("CFD.MIDSURFACE", object="Two")
    check("two plates give two patches", r.succeeded and len(
        (artifact(r, "midsurface") or {}).get("pairs", [])) == 2, r.message)
    if r.succeeded:
        th = sorted(x["thickness_mm"] for x in artifact(r, "midsurface")["pairs"])
        check("each patch has its own thickness (2, 4)", abs(th[0] - 2) < 1e-9 and abs(th[1] - 4) < 1e-9, str(th))

    doc3, run3, f3, g3 = session()
    feature(doc3, "Tube", Part.makeCylinder(10.0, 40.0).cut(Part.makeCylinder(9.0, 40.0)))
    head = g3.head
    r = run3("CFD.MIDSURFACE", object="Tube")
    check("tube refused with the limit named", not r.succeeded and "planar" in (r.message or "").lower(),
          r.message)
    check("tube refusal changed nothing", g3.head == head)

    doc4, run4, f4, g4 = session()
    l_shape = Part.makeBox(40, 20, 2).fuse(Part.makeBox(40, 2, 20))
    feature(doc4, "Bracket", l_shape.removeSplitter())
    r = run4("CFD.MIDSURFACE", object="Bracket")
    check("L bracket executed with patches", r.succeeded, r.message)
    if r.succeeded:
        p = artifact(r, "midsurface") or {}
        check("L bracket junction closed (BUG-971): strips added, no gap note",
              (p.get("junctions_closed") or 0) >= 2 and not p.get("junction_note"),
              f"{p.get('junctions_closed')} / {p.get('junction_note')}")


def main():
    symmetry()
    periodic()
    midsurface()
    print()
    if _failures:
        print(f"FAILED ({len(_failures)}): " + "; ".join(_failures))
        raise SystemExit(1)
    print("ALL PASS")


main()
