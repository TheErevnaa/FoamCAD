# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless check (wave E / E7): CFD cuts, ports and prep residuals, against closed-form numbers.

  * BUG-970  CFD.SYMMETRY_CUT plane=Custom: a 100x100x40 box minus a sphere r=8 centred on the
             diagonal plane x=y, cut with normal (1, -1, 0) at offset 0. Kept volume
             (V_box - V_sphere)/2, cut face area 100*sqrt(2)*40 - pi*8^2, tagged symmetry. An
             asymmetric diagonal (x+y=120) is refused and changes nothing.
  * BUG-971  CFD.MIDSURFACE closes junctions: an L bracket (plates 40x20x2 and 40x2x20) gives
             two patches of 40 x 19 meeting on the line y=1, z=1; a T section gives 40 x 40 plus
             40 x 21. A flat plate gets no strip.
  * BUG-553  a port whose cap has a wall standing on it (a vane flush with the outlet, off its
             centre) is kept and names every fluid face inside the cap (before: refused, as no one
             face had the cap's area).
  * BUG-1022 PREP.FIX_TOPOLOGY mode gap with anchor: the anchored body stays, the others snap.
  * BUG-1021 PREP.DEFEATURE.HOLE similar_by=pattern: only the holes of the picked hole's pattern.

Run: FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
Set E7_SRC to a FoamCAD module root to run against another copy of the tree (red-before runs).
"""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path

ROOT = os.environ.get("E7_SRC") or str(Path(__file__).resolve().parents[1])
for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
    del sys.modules[_name]  # develop against this tree, not the build copy FoamCAD preloaded
sys.path.insert(0, ROOT)

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

print(f"[INFO] foamcad from {sys.modules['foamcad'].__file__}", flush=True)
_failures: list[str] = []
_passes = [0]
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    detail = detail if len(detail) <= 300 else detail[:300] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)
    if ok:
        _passes[0] += 1
    else:
        _failures.append(name)


def mm(v: float) -> Quantity:
    return Quantity(float(v), "mm")


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"e7_{_n[0]}")
    graph = RevisionGraph(root_actor="user")
    f = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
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
            idempotency_key=f"e7-{_n[0]}", params=params))

    return doc, run, graph


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def made(doc, result):
    return doc.getObject(result.created[-1].identifier) if result.created else None


# ------------------------------------------------------------------ BUG-970

def symmetry_custom() -> None:
    print("\nBUG-970: CFD.SYMMETRY_CUT about a diagonal plane (plane=Custom, normal (1,-1,0))")
    doc, run, graph = session()
    r_s = 8.0
    body = Part.makeBox(100, 100, 40).cut(Part.makeSphere(r_s, V(50, 50, 20)))
    feature(doc, "Fluid", body)
    v_full = 100 * 100 * 40 - 4.0 / 3.0 * math.pi * r_s ** 3
    head = graph.head
    r = run("CFD.SYMMETRY_CUT", object="Fluid", plane="Custom", normal=[1, 1, 0], offset=mm(120.0 / math.sqrt(2)))
    check("an asymmetric diagonal (x+y=120) is refused", not r.succeeded and "not symmetric" in (r.message or ""),
          (r.message or "")[:160])
    check("the refusal changed nothing", graph.head == head)
    r = run("CFD.SYMMETRY_CUT", object="Fluid", plane="Custom", normal=[1, -1, 0], offset=mm(0), keep="positive")
    check("CFD.SYMMETRY_CUT plane=Custom executed", r.succeeded, (r.message or "")[:200])
    if not r.succeeded:
        return
    p = artifact(r, "symmetry_cut") or {}
    out = made(doc, r)
    kept = out.Shape.Volume if out is not None else 0.0
    check("kept volume is half the domain (closed form)", abs(kept - v_full / 2) < 1e-6 * v_full,
          f"{kept:.6f} vs {v_full / 2:.6f}")
    want = 100 * math.sqrt(2) * 40 - math.pi * r_s ** 2
    check("cut face area is the diagonal section minus the sphere's disc",
          abs(p.get("cut_area_mm2", 0) - want) < 1e-4 * want, f"{p.get('cut_area_mm2')} vs {want:.6f}")
    check("the kept side is the +normal side (x > y)", out is not None and
          out.Shape.BoundBox.XMax > 99.9 and out.Shape.BoundBox.YMin < 0.1 and
          all(v.Point.x - v.Point.y > -1e-6 for v in out.Shape.Vertexes), str(out.Shape.BoundBox if out else None))
    check("the payload records the unit normal and a symmetry region",
          p.get("plane") == "Custom" and abs(p["normal"][0] - math.sqrt(0.5)) < 1e-9 and bool(p.get("region")),
          str({k: p.get(k) for k in ("plane", "normal", "region")}))
    r = run("CFD.SYMMETRY_CUT", object="Fluid", plane="Custom", offset=mm(0))
    check("plane=Custom without a normal is refused", not r.succeeded and "normal" in (r.message or ""),
          (r.message or "")[:140])


# ------------------------------------------------------------------ BUG-971

def _distance(a, b) -> float:
    return a.distToShape(b)[0]


def midsurface_junctions() -> None:
    print("\nBUG-971: CFD.MIDSURFACE closes L and T junctions on the mid-plane line")
    doc, run, _graph = session()
    feature(doc, "Bracket", Part.makeBox(40, 20, 2).fuse(Part.makeBox(40, 2, 20)).removeSplitter())
    r = run("CFD.MIDSURFACE", object="Bracket")
    check("L bracket: executed", r.succeeded, (r.message or "")[:200])
    if r.succeeded:
        p = artifact(r, "midsurface") or {}
        mid = made(doc, r).Shape
        check("L bracket: two strips close the junction, no gap note",
              p.get("junctions_closed") == 2 and not p.get("junction_note"), str(p.get("junctions_closed")))
        check("L bracket: patch area 2 x 40 x 19 = 1520 (was 2 x 40 x 18)", abs(mid.Area - 1520) < 1e-6,
              f"{mid.Area:.6f}")
        horiz = [f for f in mid.Faces if abs(f.BoundBox.ZMax - f.BoundBox.ZMin) < 1e-9]
        vert = [f for f in mid.Faces if abs(f.BoundBox.YMax - f.BoundBox.YMin) < 1e-9]
        check("L bracket: horizontal patch on z=1 spans y 1..20, vertical on y=1 spans z 1..20",
              len(horiz) == 1 and len(vert) == 1 and abs(horiz[0].BoundBox.YMin - 1) < 1e-9
              and abs(horiz[0].BoundBox.ZMin - 1) < 1e-9 and abs(vert[0].BoundBox.ZMin - 1) < 1e-9
              and abs(vert[0].BoundBox.YMin - 1) < 1e-9,
              str([(f.BoundBox.YMin, f.BoundBox.ZMin) for f in mid.Faces]))
        if horiz and vert:
            line = Part.LineSegment(V(0, 1, 1), V(40, 1, 1)).toShape()
            check("L bracket: the patches meet (touch each other and the line y=1, z=1)",
                  _distance(horiz[0], vert[0]) < 1e-9 and _distance(horiz[0], line) < 1e-9
                  and _distance(vert[0], line) < 1e-9)
    tee = Part.makeBox(40, 40, 2).fuse(Part.makeBox(40, 2, 20, V(0, 19, 2))).removeSplitter()
    feature(doc, "Tee", tee)
    r = run("CFD.MIDSURFACE", object="Tee", name="TeeMid", region_name="TeeMid")
    check("T section: executed", r.succeeded, (r.message or "")[:200])
    if r.succeeded:
        p = artifact(r, "midsurface") or {}
        mid = made(doc, r).Shape
        check("T section: three strips (stem down, both flange halves across)", p.get("junctions_closed") == 3,
              str(p.get("junctions_closed")))
        check("T section: area 40 x 40 + 40 x 21 = 2440 (was 2 x 40 x 19 + 40 x 20)", abs(mid.Area - 2440) < 1e-6,
              f"{mid.Area:.6f}")
    feature(doc, "Plate", Part.makeBox(60, 40, 2))
    r = run("CFD.MIDSURFACE", object="Plate", name="PlateMid", region_name="PlateMid")
    check("flat plate: no strip, area unchanged 60 x 40",
          r.succeeded and (artifact(r, "midsurface") or {}).get("junctions_closed") == 0
          and abs(made(doc, r).Shape.Area - 2400) < 1e-6, (r.message or "")[:160])


# ------------------------------------------------------------------ BUG-553

def split_port() -> None:
    print("\nBUG-553: a port with a vane standing on the outlet names both fluid faces in it")
    doc, run, _graph = session()
    feature(doc, "Duct", Part.makeCylinder(11, 60).cut(Part.makeCylinder(10, 60)))  # pipe, bore r=10
    # a vane across the bore, flush with the outlet at z=60: the outlet's fluid face is cut in two
    feature(doc, "Vane", Part.makeBox(21, 0.5, 30, V(-10.5, 3.0, 30)))
    r = run("CFD.DETECT_OPENINGS", walls=["Duct", "Vane"])
    ps = (artifact(r, "opening_proposals") or {"proposals": []})["proposals"]
    duct = [p for p in ps if p["object"] == "Duct"]
    outlet = next((p for p in duct if p["centre"][2] > 59), None)
    inlet = next((p for p in duct if p["centre"][2] < 1), None)
    check("two openings of the duct proposed", outlet is not None and inlet is not None,
          str([(p["id"], p["status"], p["reasons"]) for p in ps]))
    if outlet is None or inlet is None:
        return
    r = run("CFD.EXTRACT_INTERNAL", walls=["Duct", "Vane"], caps_accepted=[inlet["id"], outlet["id"]],
            port_names={inlet["id"]: "Inlet", outlet["id"]: "Outlet"})
    check("extraction with both ports named succeeds", r.succeeded, (r.message or "")[:300])
    if not r.succeeded:
        return
    named = {p["name"]: p for p in (artifact(r, "extracted_cavities") or {}).get("named_ports", [])}
    out = named.get("Outlet", {})
    check("the outlet port is kept and names both fluid faces", len(out.get("fluid_faces", [])) == 2, str(out))
    check("the inlet names its one face", len(named.get("Inlet", {}).get("fluid_faces", [])) == 1,
          str(named.get("Inlet")))
    fluid = doc.getObject(out.get("object", "")) if out else None
    if fluid is not None and out.get("fluid_faces"):
        area = sum(fluid.Shape.getElement(f).Area for f in out["fluid_faces"])
        chord = lambda y: y * math.sqrt(100 - y * y) + 100 * math.asin(y / 10)  # integral of the chord  # noqa: E731
        want = math.pi * 100 - (chord(3.5) - chord(3.0))  # disc minus the vane inside the bore
        check("the outlet faces add up to the disc minus the vane", abs(area - want) < 1e-3, f"{area:.6f} vs {want:.6f}")
        check("the outlet's surface region was created", bool(out.get("region")), str(out.get("region")))


# ------------------------------------------------------------------ BUG-1022

def gap_anchor() -> None:
    print("\nBUG-1022: PREP.FIX_TOPOLOGY mode gap keeps the anchored body and snaps the others")
    doc, run, _graph = session()
    a = Part.makeBox(10, 10, 10)
    b = Part.makeBox(10, 10, 10, V(10.3, 0, 0))
    c = Part.makeBox(10, 10, 10, V(20.5, 0, 0))
    obj = feature(doc, "Row", Part.makeCompound([a, b, c]))
    r = run("PREP.FIX_TOPOLOGY", target=obj.Name, mode="gap", close_gaps=mm(0.5), anchor=2)
    ok = r.succeeded or r.needs_review
    check("anchor=2 executes", ok, (r.message or "")[:200])
    if ok:
        out = made(doc, r).Shape
        xs = sorted(round(s.BoundBox.XMin, 6) for s in out.Solids)
        check("the middle body stayed at x=10.3; the first moved up to it and the third down to it",
              xs == [0.3, 10.3, 20.3], str(xs))
        rep = artifact(r, "topology_fix_report") or {}
        check("the report names the anchor and the moved bodies",
              rep.get("anchor") == 2 and sorted(m["solid"] for m in rep.get("moved", [])) == [1, 3], str(rep))
    r = run("PREP.FIX_TOPOLOGY", target=obj.Name, mode="gap", close_gaps=mm(0.5), anchor=5)
    check("an anchor that is not a solid of the body is refused", not r.succeeded and "anchor" in (r.message or ""),
          (r.message or "")[:160])
    r = run("PREP.FIX_TOPOLOGY", target=obj.Name, mode="gap", close_gaps=mm(0.5))
    ok = r.succeeded or r.needs_review
    if ok:
        xs = sorted(round(s.BoundBox.XMin, 6) for s in made(doc, r).Shape.Solids)
        check("without an anchor the first body stays (unchanged default)", xs == [0.0, 10.0, 20.0], str(xs))


# ------------------------------------------------------------------ BUG-1021

def hole_pattern() -> None:
    print("\nBUG-1021: similar holes by pattern: the picked hole's bolt circle / row, not every like hole")
    doc, run, _graph = session()
    plate = Part.makeBox(200, 100, 10)
    tools = []
    for k in range(6):  # bolt circle r=25 about (50, 50)
        t = 2 * math.pi * k / 6
        tools.append(Part.makeCylinder(3, 10, V(50 + 25 * math.cos(t), 50 + 25 * math.sin(t), 0)))
    for k in range(4):  # a row at y=80, pitch 15, same diameter
        tools.append(Part.makeCylinder(3, 10, V(120 + 15 * k, 80, 0)))
    tools.append(Part.makeCylinder(3, 10, V(180, 20, 0)))  # a lone hole of the same size
    for t in tools:
        plate = plate.cut(t)
    obj = feature(doc, "Plate", plate.removeSplitter())

    def hole_at(x, y):
        for i, f in enumerate(obj.Shape.Faces, start=1):
            s = f.Surface
            if type(s).__name__ == "Cylinder" and abs(s.Center.x - x) < 1e-6 and abs(s.Center.y - y) < 1e-6:
                return i
        raise AssertionError((x, y))

    def holes_left(shape):
        return sum(1 for f in shape.Faces if type(f.Surface).__name__ == "Cylinder")

    r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=[hole_at(75, 50)], similar=True, similar_by="pattern",
            name="NoCircle")
    ok = r.succeeded or r.needs_review
    check("similar_by=pattern on a bolt-circle hole executes", ok, (r.message or "")[:200])
    if ok:
        check("the six bolt-circle holes are filled, the row and the lone hole stay (11 -> 5)",
              holes_left(made(doc, r).Shape) == 5, str(holes_left(made(doc, r).Shape)))
    r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=[hole_at(135, 80)], similar=True, similar_by="pattern",
            name="NoRow")
    ok = r.succeeded or r.needs_review
    if ok:
        check("on a row hole: the four row holes are filled (11 -> 7)", holes_left(made(doc, r).Shape) == 7,
              str(holes_left(made(doc, r).Shape)))
    else:
        check("similar_by=pattern on a row hole executes", ok, (r.message or "")[:200])
    r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=[hole_at(75, 50)], similar=True, name="AllLike")
    ok = r.succeeded or r.needs_review
    if ok:
        check("similar without similar_by keeps the size rule: every like hole (11 -> 0)",
              holes_left(made(doc, r).Shape) == 0, str(holes_left(made(doc, r).Shape)))


# ------------------------------------------------------------------ BUG-154

def shell_guard() -> None:
    print("\nBUG-154: a ShellThickness edit whose wall comes out missing is rebuilt, then refused")
    from foamcad.cad import closed_shell  # noqa: PLC0415

    doc, run, graph = session()
    feature(doc, "Body", Part.makeBox(40, 30, 20))
    r = run("CAD.SHELL", base="Body", thickness=mm(2.0), name="Skin")
    check("closed CAD.SHELL of a box committed", r.succeeded, r.message)
    if not r.succeeded:
        return
    skin = made(doc, r)
    real = closed_shell.edit_probes
    bad, total = real(skin)
    check("the real wall probes find the 2 mm wall", total > 0 and bad * 10 <= total, f"{bad}/{total}")
    calls = []

    def lost_once(result):
        calls.append(1)
        return (10, 10) if len(calls) == 1 else real(result)

    closed_shell.edit_probes = lost_once
    try:
        r = run("CAD.FEATURE.SET", object=skin.Name, property="ShellThickness", value=mm(3.0))
    finally:
        closed_shell.edit_probes = real
    check("a wall lost once is rebuilt and the edit commits (probed twice)",
          r.succeeded and len(calls) == 2 and abs(skin.ShellThickness.Value - 3.0) < 1e-9,
          f"{r.message[:80]} calls={len(calls)}")
    calls.clear()
    closed_shell.edit_probes = lambda result: (calls.append(1), (10, 10))[1]
    try:
        r = run("CAD.FEATURE.SET", object=skin.Name, property="ShellThickness", value=mm(4.0))
    finally:
        closed_shell.edit_probes = real
    check("a wall missing after three rebuilds refuses the edit",
          not r.succeeded and "came out missing" in (r.message or "") and len(calls) == 3,
          f"{r.message[:120]} calls={len(calls)}")
    check("the refused edit is undone (ShellThickness stays 3 mm)", abs(skin.ShellThickness.Value - 3.0) < 1e-9,
          str(skin.ShellThickness.Value))


# ------------------------------------------------------------------ BUG-252

def refine_recheck() -> None:
    print("\nBUG-252: a BUG-219 refine merge in a stored model is found by Check and re-guarded on edit")
    doc, run, graph = session()
    wires = [Part.Wire(Part.Ellipse(V(0, 0, 0), 40, 20).toShape()),
             Part.Wire(Part.Ellipse(V(0, 0, 100), 50, 25).toShape()),
             Part.Wire(Part.Ellipse(V(10, 0, 200), 30, 15).toShape())]
    feature(doc, "Loft", Part.makeLoft(wires, True, False))  # U-closed, non-periodic, seam at +X
    feature(doc, "HalfX", Part.makeBox(200, 200, 400, V(0, -100, -100)))
    raw = doc.Loft.Shape.common(doc.HalfX.Shape)
    v_raw = raw.Volume
    # a feature saved before the commit-time guard: a refined Part::Common made outside the facade
    old = doc.addObject("Part::Common", "Stored")
    old.Base, old.Tool, old.Refine = doc.Loft, doc.HalfX, True
    doc.recompute()
    drift = abs(old.Shape.Volume - v_raw) / v_raw
    check("fixture: the stored refined common carries the seam merge (volume off)", drift > 1e-5, f"{drift:.3e}")
    r = run("PREP.ANALYZE", target="Stored", interference=False)
    diag = artifact(r, "diagnosis") or {}
    check("PREP.ANALYZE names the off-surface face of the stored model",
          r.succeeded and len(diag.get("refine_off_surface") or []) == 1,
          str(diag.get("refine_off_surface")))
    check("... with a GEOM.REFINE_OFF_SURFACE warning and the remedy",
          any(w.startswith("GEOM.REFINE_OFF_SURFACE") and "Refine to false" in w for w in r.warnings),
          "; ".join(r.warnings)[:200])
    r = run("CAD.FEATURE.SET", object="Stored", property="Refine", value=False)
    check("the remedy commits and restores the volume",
          r.succeeded and abs(old.Shape.Volume - v_raw) / v_raw < 1e-9, f"{old.Shape.Volume:.6f} vs {v_raw:.6f}")
    r = run("PREP.ANALYZE", target="Stored", interference=False)
    check("Check is then clean", "refine_off_surface" not in (artifact(r, "diagnosis") or {}))
    # a later edit that turns refining back on re-runs the boolean: the guard now runs there too
    r = run("CAD.FEATURE.SET", object="Stored", property="Refine", value=True)
    check("an edit that recomputes the refine merge commits with a warning",
          r.succeeded and any("Refine was turned off" in w for w in r.warnings), "; ".join(r.warnings)[:200])
    check("... and the feature keeps the right volume, Refine off",
          not old.Refine and abs(old.Shape.Volume - v_raw) / v_raw < 1e-9, f"Refine={old.Refine} {old.Shape.Volume:.6f}")
    # an ordinary refined boolean with no merge is left alone
    feature(doc, "Cube", Part.makeBox(10, 10, 10))
    feature(doc, "Cube2", Part.makeBox(10, 10, 10, V(5, 0, 0)))
    plain = doc.addObject("Part::Common", "Plain")
    plain.Base, plain.Tool, plain.Refine = doc.Cube, doc.Cube2, True
    doc.recompute()
    r = run("PREP.ANALYZE", target="Plain", interference=False)
    check("a clean refined boolean gets no refine finding",
          r.succeeded and "refine_off_surface" not in (artifact(r, "diagnosis") or {}))


# ------------------------------------------------------------------ BUG-298

def offset_copies() -> None:
    print("\nBUG-298: product offsets no longer corrupt the face they offset (cone, folded -5 mm offset first)")
    from foamcad.cad import closed_shell, shell_ext  # noqa: PLC0415

    def cone_face():
        solid = Part.makeCone(10, 4, 15, V(0, 0, 0), V(0, 0, 1), 120)
        face = [f for f in solid.Faces if f.Surface.TypeId == "Part::GeomCone"][0]
        u0, u1, v0, v1 = face.ParameterRange
        p = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
        if face.normalAt((u0 + u1) / 2, (v0 + v1) / 2).dot(V(p.x, p.y, 0)) < 0:
            face = face.reversed()
        return face

    def band(face):  # the +-0.5 mm slabs of `face`, fused: 236.852 mm3 on a clean face (cone_dbg5)
        slabs = [closed_shell.thick_face(face, d) for d in (0.5, -0.5)]
        return slabs[0].multiFuse(slabs[1:]).removeSplitter().Volume

    reference = band(cone_face())
    face = cone_face()
    try:
        closed_shell.thick_face(face, -5.0)  # folds: ShellOpening tries the depths in turn on one face
    except ValueError:
        pass
    after = band(face)
    check("closed_shell.thick_face: a folded offset leaves the face intact (band volume unchanged)",
          abs(after - reference) <= 1e-6 * reference, f"{after:.6f} vs {reference:.6f}")
    face = cone_face()
    try:
        shell_ext._slab(face, 1, 5.0)  # per-face shell: the body is cut with these faces' slabs afterwards
    except shell_ext.PerFaceShellError:
        pass
    after = band(face)
    check("shell_ext._slab: a folded offset leaves the body's face intact",
          abs(after - reference) <= 1e-6 * reference, f"{after:.6f} vs {reference:.6f}")


SECTIONS = (symmetry_custom, midsurface_junctions, split_port, gap_anchor, hole_pattern, shell_guard,
            refine_recheck, offset_copies)


def main():
    only = os.environ.get("E7_ONLY")
    for section in SECTIONS:
        if only and only not in section.__name__:
            continue
        try:
            section()
        except Exception as exc:  # noqa: BLE001 - a crash is a failure of that section, not the run
            import traceback
            traceback.print_exc()
            check(f"{section.__name__} ran without an exception", False, repr(exc))
    print(f"\nE7 CFD/PREP: {_passes[0]} passed, {len(_failures)} failed")
    if _failures:
        print("FAILED: " + "; ".join(_failures), flush=True)
        raise SystemExit(1)


if __name__ in ("__main__", "e7_cfd_prep_check"):  # foamcadcmd / run_checks run it under its module name
    main()
