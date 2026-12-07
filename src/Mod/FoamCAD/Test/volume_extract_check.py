# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q10-lite: internal manifold, reviewed caps, leak, seed and two-volume (G1, CF-4 / CR-12).

Drives the facade, headless, against closed-form volumes (`_volume_fixtures`):

  * MANIFOLD  a 120 mm block with a spherical plenum (R=15), three ports (r=4)
    out to the faces and one blind branch (r=4, 40 mm). CFD.DETECT_OPENINGS
    proposes exactly the three ports, with ids, areas and outward normals, and
    changes nothing. Accepting all three and seeding the plenum extracts one
    fluid whose volume is the closed form; the blind branch is part of it, not
    an opening; every accepted port id lands on a fluid face.
  * LEAK      accepting two of the three ports leaves the third open: the seed's
    fluid escapes, the extraction refuses, and the leak names the unaccepted
    opening, its centre and outline. A 0.2 mm joint between two half-blocks is
    located between the two solids at the plane of the joint.
  * TWO VOLUMES  two parallel bores in one block: both reported as components
    with their closed-form volumes and the 23 mm wall between them as
    adjacency; a seed picks one and the other is left alone.
  * OWNERSHIP  an opening covered by another body, and the rims two surface
    pipes share, come back needs_review and refuse to be accepted, with the
    reason; nothing is created.
  * SURFACE DUCT  free-edge loops of an open surface cylinder: proposals with
    outward normals, both accepted gives the closed-form cylinder, one
    accepted is refused as still open.

Run:  foamcadcmd Test/volume_extract_check.py   (or run_checks.py --filter volume_extract)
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

import _volume_fixtures as fx  # noqa: E402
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

R_PLENUM, R_PORT = 15.0, 4.0
HALF = 60.0


def check(name: str, ok: bool, detail: str = "") -> None:
    detail = detail if len(detail) <= 240 else detail[:240] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def mm(v: float) -> Quantity:
    return Quantity(float(v), "mm")


def point(xyz):
    return [mm(c) for c in xyz]


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"volx{_n[0]}")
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
            idempotency_key=f"volx-{_n[0]}", params=params))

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


def cyl(radius, length, base, direction):
    return Part.makeCylinder(radius, length, V(*base), V(*direction))


def manifold_shape():
    block = Part.makeBox(2 * HALF, 2 * HALF, 2 * HALF, V(-HALF, -HALF, -HALF))
    tools = [Part.makeSphere(R_PLENUM),
             cyl(R_PORT, HALF + 10, (0, 0, 0), (1, 0, 0)),
             cyl(R_PORT, HALF + 10, (0, 0, 0), (-1, 0, 0)),
             cyl(R_PORT, HALF + 10, (0, 0, 0), (0, 1, 0)),
             cyl(R_PORT, 40.0, (0, 0, 0), (0, 0, 1))]  # blind: stops inside the block
    return block.cut(tools)


MANIFOLD_VOLUME = fx.plenum_volume(R_PLENUM, R_PORT, [HALF, HALF, HALF, 40.0])
PORT_AREA = math.pi * R_PORT ** 2
#: Ids are numbered by position, so these are fixed by the fixture.
PORTS = {"Manifold:O1": (-HALF, 0, 0), "Manifold:O2": (0, HALF, 0), "Manifold:O3": (HALF, 0, 0)}


def manifold_detect_and_extract() -> None:
    print("\nMANIFOLD: plenum, three ports, one blind branch")
    doc, run = session()
    add(doc, "Manifold", manifold_shape())
    objects_before = len(doc.Objects)
    head_before = None
    r = run("CFD.DETECT_OPENINGS", walls=["Manifold"])
    check("CFD.DETECT_OPENINGS executed", r.succeeded, r.message)
    payload = artifact(r, "opening_proposals") or {"proposals": []}
    ps = payload["proposals"]
    check("three openings proposed (the blind branch is not one)", len(ps) == 3, str([p["id"] for p in ps]))
    check("ids are Manifold:O1..O3 by position",
          [p["id"] for p in ps] == sorted(PORTS), str([p["id"] for p in ps]))
    for p in ps:
        want = PORTS.get(p["id"])
        check(f"{p['id']} centre", want is not None and all(abs(a - b) < 1e-6 for a, b in zip(p["centre"], want)),
              str(p["centre"]))
        check(f"{p['id']} area is the port disc", rel(p["area_mm2"], PORT_AREA) < 1e-9, f"{p['area_mm2']:.9g}")
        outward = [c / HALF for c in p["centre"]]
        check(f"{p['id']} normal points outward",
              all(abs(a - b) < 1e-9 for a, b in zip(p["normal"], outward)), str(p["normal"]))
        check(f"{p['id']} proposed, not accepted or classified",
              p["status"] == "proposed" and "role" not in p and "boundary" not in p, p["status"])
        check(f"{p['id']} has an outline for highlighting", len(p["outline"]) >= 8)
    check("detection created nothing", len(doc.Objects) == objects_before)

    # Accept all three, seeded in the plenum.
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=sorted(PORTS), seed=point((0, 0, 0)))
    check("accepted caps + seed extracted", r.succeeded, r.message)
    ex = artifact(r, "internal_extraction") or {}
    cav = ex.get("cavities", [])
    check("one fluid volume", len(cav) == 1, str(len(cav)))
    if cav:
        check("fluid volume matches the closed form to 1e-6",
              rel(cav[0]["volume_mm3"], MANIFOLD_VOLUME) < 1e-6,
              f"{cav[0]['volume_mm3']:.6f} vs {MANIFOLD_VOLUME:.6f}")
    comps = ex.get("components", [])
    check("one connected component, holding the seed",
          len(comps) == 1 and comps[0]["contains_seed"], str(comps))
    ports = {p["id"]: p for p in ex.get("ports", [])}
    check("all three port ids retained on fluid faces",
          sorted(ports) == sorted(PORTS) and all(p["retained"] and p["fluid_face"] for p in ports.values()),
          str(ports))
    check("caps_applied counts the accepted ports", ex.get("caps_applied") == 3, str(ex.get("caps_applied")))
    check("no leak", not ex.get("leaks"), str(ex.get("leaks")))

    # Without a seed the same accepted caps give the same cavity (enclosed shell).
    # (A fresh document: the first fluid is awaiting review, which blocks revisions.)
    FoamApp.closeDocument(doc.Name)
    doc, run = session()
    add(doc, "Manifold", manifold_shape())
    r2 = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=sorted(PORTS), name="Fluid2")
    ex2 = artifact(r2, "internal_extraction") or {}
    cav2 = ex2.get("cavities", [])
    check("no-seed extraction agrees", r2.succeeded and len(cav2) == 1
          and rel(cav2[0]["volume_mm3"], MANIFOLD_VOLUME) < 1e-6, r2.message)
    FoamApp.closeDocument(doc.Name)


def leak_by_unaccepted_port() -> None:
    print("\nLEAK: one port left uncapped")
    doc, run = session()
    add(doc, "Manifold", manifold_shape())
    n_objects = len(doc.Objects)
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=["Manifold:O1", "Manifold:O2"],
            seed=point((0, 0, 0)))
    check("extraction is refused", not r.succeeded)
    check("nothing was created", len(doc.Objects) == n_objects)
    ex = artifact(r, "internal_extraction") or {}
    leaks = ex.get("leaks", [])
    check("one leak reported", len(leaks) == 1, str(leaks))
    if leaks:
        opens = leaks[0].get("openings", [])
        check("the leak names the unaccepted opening Manifold:O3",
              [o["id"] for o in opens] == ["Manifold:O3"], str(opens))
        if opens:
            check("its centre is the port centre",
                  all(abs(a - b) < 1e-6 for a, b in zip(opens[0]["centre"], PORTS["Manifold:O3"])),
                  str(opens[0]["centre"]))
            check("its loop outline is returned for highlighting", len(opens[0]["outline"]) >= 8)
        check("the leak has a location and a path", leaks[0].get("location") and leaks[0].get("path"))
    FoamApp.closeDocument(doc.Name)

    print("\nLEAK: 0.2 mm joint between two half-blocks")
    doc, run = session()
    full = Part.makeBox(2 * HALF, 40, 40, V(-HALF, -20, -20)).cut(
        [cyl(R_PORT, 2 * HALF + 10, (-HALF - 5, 0, 0), (1, 0, 0))])
    # The joint sits off-centre (x=7.2..7.4) so it does not coincide with a
    # cell centre of the leak search's grid.
    left = full.common(Part.makeBox(HALF + 7.2, 40, 40, V(-HALF, -20, -20)))
    right = full.common(Part.makeBox(HALF - 7.4, 40, 40, V(7.4, -20, -20)))
    add(doc, "Left", left)
    add(doc, "Right", right)
    r0 = run("CFD.DETECT_OPENINGS", walls=["Left", "Right"])
    ps = (artifact(r0, "opening_proposals") or {"proposals": []})["proposals"]
    outer = sorted(p["id"] for p in ps if abs(abs(p["centre"][0]) - HALF) < 1e-6)
    check("the two outer ports are among the proposals", len(outer) == 2, str([p["id"] for p in ps]))
    r = run("CFD.EXTRACT_INTERNAL", walls=["Left", "Right"], caps_accepted=outer,
            seed=point((-30, 0, 0)), leak_max_gap=mm(5))
    check("extraction is refused", not r.succeeded)
    leaks = (artifact(r, "internal_extraction") or {}).get("leaks", [])
    joint = [lk for lk in leaks if lk.get("gap_mm") is not None]
    check("a leak with a measured gap", len(joint) == 1, str(leaks))
    if joint:
        lk = joint[0]
        check("gap is 0.2 mm", abs(lk["gap_mm"] - 0.2) < 1e-6, str(lk["gap_mm"]))
        check("between the two solids", tuple(lk["between"]) == (0, 1), str(lk["between"]))
        check("located at the plane of the joint", 7.2 - 1e-6 <= lk["location"][0] <= 7.4 + 1e-6, str(lk["location"]))
    FoamApp.closeDocument(doc.Name)


def two_volumes() -> None:
    print("\nTWO VOLUMES: parallel bores r=4 and r=3 in one block")
    doc, run = session()
    block = Part.makeBox(120, 60, 60, V(0, -30, -30)).cut([
        cyl(4.0, 130, (-5, 0, 15), (1, 0, 0)), cyl(3.0, 130, (-5, 0, -15), (1, 0, 0))])
    add(doc, "Block", block)
    v1, v2 = math.pi * 16 * 120, math.pi * 9 * 120
    all_ports = None
    r = run("CFD.DETECT_OPENINGS", walls=["Block"])
    ps = (artifact(r, "opening_proposals") or {"proposals": []})["proposals"]
    all_ports = [p["id"] for p in ps]
    check("four ports proposed", len(ps) == 4, str(all_ports))

    r = run("CFD.EXTRACT_INTERNAL", walls=["Block"], caps_accepted=all_ports, leak_max_gap=mm(30))
    ex = artifact(r, "internal_extraction") or {}
    vols = sorted((c["volume_mm3"] for c in ex.get("cavities", [])), reverse=True)
    check("no seed: both volumes extracted", r.succeeded and len(vols) == 2, r.message)
    if len(vols) == 2:
        check("volumes match closed form to 1e-9", rel(vols[0], v1) < 1e-9 and rel(vols[1], v2) < 1e-9,
              f"{vols}")
    comps = ex.get("components", [])
    check("two components", len(comps) == 2, str(comps))
    adj = ex.get("adjacency", [])
    check("adjacency: one thin wall of 23 mm between C1 and C2",
          len(adj) == 1 and adj[0]["kind"] == "thin_wall" and abs(adj[0]["gap_mm"] - 23.0) < 1e-6
          and {adj[0]["a"], adj[0]["b"]} == {"C1", "C2"}, str(adj))

    n_before = len(doc.Objects)
    r = run("CFD.EXTRACT_INTERNAL", walls=["Block"], caps_accepted=all_ports, seed=point((60, 0, -15)),
            leak_max_gap=mm(30), name="Small")
    ex = artifact(r, "internal_extraction") or {}
    check("seed in the small bore extracts that volume only",
          r.succeeded and len(ex.get("cavities", [])) == 1
          and rel(ex["cavities"][0]["volume_mm3"], v2) < 1e-9 and len(doc.Objects) == n_before + 1,
          r.message)
    comps = ex.get("components", [])
    check("both components reported, the seed's marked",
          len(comps) == 2 and [c["contains_seed"] for c in comps] == [False, True], str(comps))
    ports = ex.get("ports", [])
    on_vol = sorted(p["id"] for p in ports if p["retained"])
    check("only the seed volume's two ports are retained on it", len(on_vol) == 2
          and all(abs(next(q for q in ps if q["id"] == i)["centre"][2] + 15) < 1e-6 for i in on_vol), str(ports))
    FoamApp.closeDocument(doc.Name)


def ownership_review() -> None:
    print("\nOWNERSHIP: an opening covered by another body")
    doc, run = session()
    duct = Part.makeBox(50, 30, 30, V(0, -15, -15)).cut([cyl(5.0, 60, (-5, 0, 0), (1, 0, 0))])
    add(doc, "Duct", duct)
    add(doc, "Plate", Part.makeBox(10, 60, 60, V(50, -30, -30)))  # sits against the +x end
    n_objects = len(doc.Objects)
    r = run("CFD.DETECT_OPENINGS", walls=["Duct", "Plate"])
    ps = (artifact(r, "opening_proposals") or {"proposals": []})["proposals"]
    by_x = {round(p["centre"][0]): p for p in ps if p["object"] == "Duct"}
    check("the free end is proposed", by_x.get(0, {}).get("status") == "proposed", str(by_x.get(0)))
    covered = by_x.get(50, {})
    check("the end covered by Plate needs review", covered.get("status") == "needs_review"
          and "Plate" in " ".join(covered.get("reasons", [])), str(covered.get("reasons")))
    r = run("CFD.EXTRACT_INTERNAL", walls=["Duct", "Plate"], caps_accepted=[covered.get("id", "none")])
    check("accepting it is refused with a review request",
          not r.succeeded and "review requested" in (r.message or ""), r.message)
    check("nothing was created", len(doc.Objects) == n_objects)
    FoamApp.closeDocument(doc.Name)

    print("\nOWNERSHIP: the rim two surface pipes share")
    doc, run = session()
    add(doc, "PipeA", Part.makeCylinder(5, 50, V(0, 0, 0), V(0, 0, 1)).Faces[0])
    add(doc, "PipeB", Part.makeCylinder(5, 50, V(0, 0, 50), V(0, 0, 1)).Faces[0])
    r = run("CFD.DETECT_OPENINGS", walls=["PipeA", "PipeB"])
    ps = (artifact(r, "opening_proposals") or {"proposals": []})["proposals"]
    shared = [p for p in ps if abs(p["centre"][2] - 50) < 1e-6]
    check("both rims at z=50 are marked as a joint",
          len(shared) == 2 and all(p["status"] == "needs_review" for p in shared), str(shared))
    check("the far ends stay proposed",
          sorted(p["status"] for p in ps if p not in shared) == ["proposed", "proposed"])
    FoamApp.closeDocument(doc.Name)


def surface_duct() -> None:
    print("\nSURFACE DUCT: open cylinder skin r=5, L=40")
    doc, run = session()
    add(doc, "Skin", Part.makeCylinder(5, 40, V(0, 0, 0), V(0, 0, 1)).Faces[0])
    r = run("CFD.DETECT_OPENINGS", walls=["Skin"])
    ps = (artifact(r, "opening_proposals") or {"proposals": []})["proposals"]
    check("two end loops proposed", len(ps) == 2 and all(p["status"] == "proposed" for p in ps), str(ps))
    for p in ps:
        z = p["centre"][2]
        check(f"{p['id']} normal is outward", abs(p["normal"][2] - (1.0 if z > 20 else -1.0)) < 1e-9,
              str(p["normal"]))
    ids = [p["id"] for p in ps]
    n_objects = len(doc.Objects)
    r = run("CFD.EXTRACT_INTERNAL", walls=["Skin"], caps_accepted=ids[:1])
    check("one cap accepted: refused as still open",
          not r.succeeded and "still open" in (r.message or ""), r.message)
    check("nothing was created", len(doc.Objects) == n_objects)
    r = run("CFD.EXTRACT_INTERNAL", walls=["Skin"], caps_accepted=ids)
    ex = artifact(r, "internal_extraction") or {}
    want = math.pi * 25 * 40
    check("both accepted: cylinder volume to 1e-9", r.succeeded and ex.get("cavities")
          and rel(ex["cavities"][0]["volume_mm3"], want) < 1e-9, r.message)
    check("both port ids retained", sorted(p["id"] for p in ex.get("ports", []) if p["retained"]) == sorted(ids),
          str(ex.get("ports")))
    FoamApp.closeDocument(doc.Name)


def main() -> None:
    manifold_detect_and_extract()
    leak_by_unaccepted_port()
    two_volumes()
    ownership_review()
    surface_duct()
    print("\n" + ("ALL PASS" if not _failures else f"{len(_failures)} FAILED: {_failures}"))
    sys.stdout.flush()
    if _failures:
        raise SystemExit(1)


main()
