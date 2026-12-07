# SPDX-License-Identifier: LGPL-2.1-or-later
"""Residual CAD/CFD-prep defects closed by fix-A (BUG-451, 452, 460, 461, 462, 550-553).

Headless, through the facade. Each section reproduces one register row on a
closed-form fixture and asserts the repaired behaviour.

Run:  foamcadcmd Test/cfd_prep_residuals_check.py
"""

from __future__ import annotations

import math
import sys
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
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    detail = detail if len(detail) <= 260 else detail[:260] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def mm(v: float) -> Quantity:
    return Quantity(float(v), "mm")


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"fixa{_n[0]}")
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
            idempotency_key=f"fixa-{_n[0]}", params=params))

    return doc, run


def add(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def rel(a, b):
    return abs(a - b) / max(abs(b), 1e-12)


# ---------------------------------------------------------------- BUG-451

def bug451_loose_face() -> None:
    print("\nBUG-451: PREP.DEFEATURE.HOLE on a compound holding a loose duplicate face")
    body = Part.makeBox(40, 40, 20).cut(Part.makeCylinder(4, 20, V(20, 20, 0), V(0, 0, 1)))
    loose = body.Faces[0].copy()
    for label, shape in (("loose face", Part.makeCompound([body, loose])),
                         ("duplicate solid + loose face",
                          Part.makeCompound([body, body.copy(), loose]))):
        doc, run = session()
        obj = add(doc, "Part", shape)
        cyl = [i for i, f in enumerate(obj.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"][:1]
        r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=cyl, name="Filled")
        check(f"{label}: hole filled", r.succeeded, r.message)
        if r.succeeded:
            out = doc.getObject(r.created[0].identifier).Shape
            left = sum(type(f.Surface).__name__ == "Cylinder" for s in out.Solids for f in s.Faces)
            was = sum(type(f.Surface).__name__ == "Cylinder" for s in shape.Solids for f in s.Faces)
            # The plug goes into the solid that owns the named face (BUG-610 keeps bodies apart)
            # and into any identical duplicate solid with the same hole (BUG-781).
            dup = sum(1 for s in shape.Solids
                      if any(type(f.Surface).__name__ == "Cylinder" for f in s.Faces))
            check(f"{label}: the named hole is filled in every identical solid", left == was - dup,
                  f"{was} -> {left} cylindrical faces")
            check(f"{label}: solid count unchanged", len(out.Solids) == len(shape.Solids),
                  f"{len(out.Solids)} vs {len(shape.Solids)}")
        FoamApp.closeDocument(doc.Name)


# ---------------------------------------------------------------- BUG-452

def bug452_thin_step() -> None:
    print("\nBUG-452: PREP.REMOVE_SMALL on a thin step (ledge), deviation measured")
    h = 0.05
    body = Part.makeBox(40, 40, 20).fuse(Part.makeBox(40, 10, h, V(0, 0, 20))).removeSplitter()
    ledge_volume = 40 * 10 * h
    doc, run = session()
    obj = add(doc, "Ledge", body)
    r = run("PREP.REMOVE_SMALL", target=obj.Name, min_area=Quantity(5.0, ""),
            max_deviation=mm(0.1), name="Flat")
    check("thin step removed within a 0.1 mm budget", r.succeeded, r.message)
    if r.succeeded:
        out = doc.getObject(r.created[0].identifier).Shape
        check("no face under 5 mm^2 remains", min(f.Area for f in out.Faces) >= 5.0,
              f"smallest {min(f.Area for f in out.Faces):.4f}")
        check("one valid solid", out.isValid() and len(out.Solids) == 1)
        dv = abs(out.Volume - body.Volume)
        check("only the step's volume moved", abs(dv - ledge_volume) < 1e-6, f"moved {dv:.6f} vs {ledge_volume}")
        rec = artifact(r, "operation_record") or {}
        dev = rec.get("max_deviation_mm")
        check("reported deviation is the step height (0.05), not a cube root",
              dev is not None and abs(dev - h) < 1e-3, str(dev))
    FoamApp.closeDocument(doc.Name)


# ---------------------------------------------------------------- BUG-460

def saddle_duct():
    """A surface cylinder (r=10, z -30..30) with a r=4 branch hole at +x: a non-planar free loop."""
    side = next(f for f in Part.makeCylinder(10, 60, V(0, 0, -30)).Faces
                if type(f.Surface).__name__ == "Cylinder")
    branch = Part.makeCylinder(4, 20, V(0, 0, 0), V(1, 0, 0))
    return Part.Shell(side.cut(branch).Faces)


def bug460_nonplanar_loop() -> None:
    print("\nBUG-460: a closed non-planar opening loop is proposed with a filled cap")
    doc, run = session()
    add(doc, "Duct", saddle_duct())
    r = run("CFD.DETECT_OPENINGS", walls=["Duct"])
    ps = (artifact(r, "opening_proposals") or {"proposals": []})["proposals"]
    check("three openings detected (two ends and the saddle)", len(ps) == 3, str([p["id"] for p in ps]))
    saddle = [p for p in ps if not p["planar"]]
    check("one loop is non-planar", len(saddle) == 1)
    if saddle:
        s = saddle[0]
        check("the non-planar loop is proposed, not left for review",
              s["status"] == "proposed" and s.get("cap_kind") == "filled", f"{s['status']} {s.get('cap_kind')}")
        check("its area is the filled surface's", s["area_mm2"] > math.pi * 16 * 0.99, str(s["area_mm2"]))
    ids = [p["id"] for p in ps]
    r = run("CFD.EXTRACT_INTERNAL", walls=["Duct"], caps_accepted=ids)
    check("all three accepted: extraction succeeds", r.succeeded, r.message)
    ex = artifact(r, "internal_extraction") or {}
    want = math.pi * 100 * 60
    if ex.get("cavities"):
        v = ex["cavities"][0]["volume_mm3"]
        check("fluid volume within 1% of the plain cylinder (the branch hole is a small dome)",
              0.99 * want < v < want * 1.001, f"{v:.3f} vs {want:.3f}")
    FoamApp.closeDocument(doc.Name)


# ---------------------------------------------------------------- BUG-461

def bug461_cap_objects() -> None:
    print("\nBUG-461: accepted caps on a surface wall are kept as document objects")
    doc, run = session()
    add(doc, "Skin", Part.makeCylinder(5, 40, V(0, 0, 0), V(0, 0, 1)).Faces[0])
    r = run("CFD.DETECT_OPENINGS", walls=["Skin"])
    ids = [p["id"] for p in (artifact(r, "opening_proposals") or {"proposals": []})["proposals"]]
    before = {o.Name for o in doc.Objects}
    r = run("CFD.EXTRACT_INTERNAL", walls=["Skin"], caps_accepted=ids)
    check("extraction succeeded", r.succeeded, r.message)
    new = [o for o in doc.Objects if o.Name not in before]
    caps = [o for o in new if o.Name.startswith("Cap_")]
    check("one cap object per accepted opening", len(caps) == len(ids) == 2, str([o.Name for o in new]))
    for o in caps:
        check(f"{o.Name}: a face of the cap's area", len(o.Shape.Faces) == 1
              and abs(o.Shape.Area - math.pi * 25) < 1e-6, str(o.Shape.Area))
    ex = artifact(r, "extracted_cavities") or {}
    check("the artifact lists the cap objects", sorted(c["id"] for c in ex.get("cap_objects", [])) == sorted(ids),
          str(ex.get("cap_objects")))
    FoamApp.closeDocument(doc.Name)


# ---------------------------------------------------------------- BUG-462

def holed_box(centres, radius):
    """A hollow 40x40x20 box (2 mm walls) with round holes through the top at `centres`."""
    box = Part.makeBox(40, 40, 20, V(-20, -20, -10))
    cavity = Part.makeBox(36, 36, 16, V(-18, -18, -8))
    tools = [Part.makeCylinder(radius, 15, V(x, y, 0)) for x, y in centres]
    return box.cut([cavity] + tools)


def bug462_close_openings() -> None:
    print("\nBUG-462: a leak through one of two close holes names that hole's openings only")
    doc, run = session()
    add(doc, "Box", holed_box([(-5.5, 0), (5.5, 0)], 5.0))
    r = run("CFD.DETECT_OPENINGS", walls=["Box"])
    ps = (artifact(r, "opening_proposals") or {"proposals": []})["proposals"]
    check("four openings proposed (two holes, each on the top and the cavity ceiling)", len(ps) == 4,
          str([(p["id"], p["centre"]) for p in ps]))
    r = run("CFD.EXTRACT_INTERNAL", walls=["Box"], seed=[mm(3.0), mm(0.0), mm(5.0)])
    check("extraction refused: the box is open", not r.succeeded)
    leaks = (artifact(r, "internal_extraction") or {}).get("leaks", [])
    check("one leak", len(leaks) == 1, str(leaks)[:200])
    if leaks:
        opens = leaks[0].get("openings", [])
        check("only the hole the path runs through is named (x = -5.5, not +5.5; 1 mm of wall between them)",
              bool(opens) and all(abs(o["centre"][0] + 5.5) < 1e-6 for o in opens),
              str([(o["id"], o["centre"], o.get("how")) for o in opens]))
        check("each is named because the path crosses it", bool(opens) and all(o.get("how") == "crosses" for o in opens),
              str([o.get("how") for o in opens]))
    FoamApp.closeDocument(doc.Name)


# ---------------------------------------------------------------- BUG-463 (kernel half)

def bug463_thin_wall_seed() -> None:
    print("\nBUG-463: the seed shrinks until it clears a thin wall")
    from foamcad.cfd import volume_review as vr

    wall = Part.makeBox(0.5, 40, 40, V(2.0, -20, -20))  # a 0.5 mm plate 2 mm in front of the origin
    got = vr.seed_near([wall], (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 8.0)
    check("a seed was found", got is not None)
    if got:
        point, depth = got
        check("it is in front of the plate (a fixed 4 mm offset lands behind it)", point[0] < 2.0, f"x={point[0]}")
    walled_in = Part.makeBox(40, 40, 40, V(-20, -20, -20)).cut(Part.makeBox(30, 30, 30, V(-15, -15, -15)))
    got = vr.seed_near([walled_in], (-15.0, 0.0, 0.0), (-1.0, 0.0, 0.0), 8.0, sides=(1, -1))
    check("a pick on a wall whose normal points into the material takes the other side",
          got is not None and got[0][0] > -15.0, str(got))


# ---------------------------------------------------------------- BUG-550 / 551

def bug550_551_interface() -> None:
    print("\nBUG-550 / BUG-551: curved contact the kernel cannot intersect; progress")
    from foamcad.cfd import interface_report as ir

    block = Part.makeBox(60, 60, 60, V(-30, -30, 0)).cut(Part.makeCylinder(8, 60, V(0, 0, 0), V(0, 0, 1)))
    plug = Part.makeCylinder(8, 60, V(0, 0, 0), V(0, 0, 1))
    named = [("Block", block), ("Plug", plug)]
    rows = ir.measure(named, tol=1e-3, max_gap=5.0)
    check("native: conformal", rows[0]["kind"] == "conformal", rows[0]["kind"])
    real = ir._kernel_common

    def refuses(fa, fb, tol):
        raise RuntimeError("cannot intersect these surfaces")

    ir._kernel_common = refuses
    try:
        rows = ir.measure(named, tol=1e-3, max_gap=5.0)
    finally:
        ir._kernel_common = real
    row = rows[0]
    check("kernel refuses every pair: the fit is still conformal", row["kind"] == "conformal", row["kind"])
    check("one paired face pair, no unpaired faces", len(row["paired"]) == 1 and not row["unpaired"],
          str(row["paired"]) + str(row["unpaired"]))
    if row["paired"]:
        want = 2 * math.pi * 8 * 60
        check("the paired area is the bore's area", rel(row["paired"][0]["area_mm2"], want) < 1e-6,
              str(row["paired"][0]["area_mm2"]))
    half = Part.makeCylinder(8, 30, V(0, 0, 0), V(0, 0, 1))
    ir._kernel_common = refuses
    try:
        rows = ir.measure([("Block", block), ("Half", half)], tol=1e-3, max_gap=5.0)
    finally:
        ir._kernel_common = real
    check("a plug half the bore's length is non-conformal", rows[0]["kind"] == "non_conformal", rows[0]["kind"])
    check("its bore face is unpaired with a covered fraction below 1",
          any(u["covered_fraction"] < 1.0 for u in rows[0]["unpaired"]), str(rows[0]["unpaired"]))

    seen = []
    far = Part.makeBox(5, 5, 5, V(500, 0, 0))
    ir.measure([("Block", block), ("Plug", plug), ("Far", far)], tol=1e-3, max_gap=5.0,
               progress=lambda done, total, a, b: seen.append((done, total, a, b)))
    check("progress is reported once per pair", [s[:2] for s in seen] == [(1, 3), (2, 3), (3, 3)], str(seen))


# ---------------------------------------------------------------- BUG-552

def bug552_leak_point() -> None:
    print("\nBUG-552: a seed-path leak point lies on the walls' envelope, not a grid step beyond it")
    from foamcad.cfd import internal

    shell = Part.makeBox(100, 100, 100, V(-50, -50, -50)).cut(
        [Part.makeBox(80, 80, 80, V(-40, -40, -40)), Part.makeCylinder(20, 30, V(0, 0, 30))])
    probe = internal.seed_leak([shell], (0.0, 0.0, 0.0))
    check("the seed leaks", not probe.sealed and probe.leak is not None)
    if probe.leak and probe.leak.location:
        z = probe.leak.location[2]
        check("the point is on the top of the envelope (z = 50)", abs(z - 50.0) < 1e-6,
              f"z={z:.6f}; grid step about {probe.resolution_mm:.3f}")
        check("it is within the opening's footprint",
              math.hypot(*probe.leak.location[:2]) <= 20.0 + probe.resolution_mm, str(probe.leak.location))


# ---------------------------------------------------------------- BUG-450, BUG-1860

def bug450_1860_loose_face_volume() -> None:
    print("\nBUG-450/BUG-1860: a loose face in a compound does not enter the reported volume")
    body = Part.makeBox(40, 40, 20).cut(Part.makeCylinder(4, 20, V(20, 20, 0), V(0, 0, 1)))
    # A face whose plane is off the origin: OCCT's compound Volume adds a spurious term for it.
    loose = max(body.Faces, key=lambda f: abs(f.CenterOfMass.x) + abs(f.CenterOfMass.z)).copy()
    shape = Part.makeCompound([body, loose])
    check("fixture: the compound's own Volume is not the solid's (so the check can fail)",
          abs(shape.Volume - body.Volume) > 1.0, f"compound {shape.Volume:.3f} vs solid {body.Volume:.3f}")
    doc, run = session()
    obj = add(doc, "Loose", shape)
    diag = artifact(run("PREP.ANALYZE", target=obj.Name), "diagnosis")
    got = diag.get("volume_mm3") if diag else None
    check("BUG-1860: PREP.ANALYZE reports the sum of the solids, not the compound Volume",
          got is not None and rel(got, body.Volume) < 1e-9, f"{got} vs {body.Volume:.6f}")

    def volume_in(tree, name):
        """The volume_mm3 of the entry for `name`, wherever the payload nests it."""
        if isinstance(tree, dict):
            if name in (tree.get("name"), tree.get("object"), tree.get("id")) and tree.get("volume_mm3") is not None:
                return tree["volume_mm3"]
            tree = list(tree.values())
        if isinstance(tree, (list, tuple)):
            for item in tree:
                found = volume_in(item, name)
                if found is not None:
                    return found
        return None

    from foamcad.agent.inspection import inspect_document
    from foamcad.query.read_models import ReadModels
    inspected = volume_in(inspect_document(doc), obj.Name)
    inventory = volume_in(ReadModels(document=doc, graph=RevisionGraph(root_actor="user")).document_inventory(),
                          obj.Name)
    check("BUG-1860: document_inspect and QUERY.DOCUMENT_INVENTORY report PREP.ANALYZE's volume",
          got is not None and None not in (inspected, inventory)
          and rel(inspected, got) < 1e-6 and rel(inventory, got) < 1e-6,
          f"inspect {inspected}, inventory {inventory}, analyze {got}")
    cyl = [i for i, f in enumerate(obj.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"][:1]
    r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=cyl, name="Filled")
    review = artifact(r, "prep_review")
    plug = math.pi * 4 * 4 * 20
    dv = review.get("volume_change_mm3") if review else None
    check("BUG-450: the repair review's volume change is the plug alone",
          dv is not None and abs(dv - plug) < 1e-3 * plug, f"{dv} vs {plug:.3f} ({r.message[:80]})")
    FoamApp.closeDocument(doc.Name)


def main() -> None:
    bug450_1860_loose_face_volume()
    bug451_loose_face()
    bug452_thin_step()
    bug460_nonplanar_loop()
    bug461_cap_objects()
    bug462_close_openings()
    bug463_thin_wall_seed()
    bug550_551_interface()
    bug552_leak_point()
    print()
    if _failures:
        print(f"RESULT: FAIL ({len(_failures)}): {_failures}")
    else:
        print("RESULT: PASS")


main()
