# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q10: internal manifold with several ports, blind cavity, leak, multi-volume alternatives
(G1 wave 2, CF-4 / CR-12).

Builds on the g1-volume fixture (`_volume_fixtures`): a 120 mm block with a spherical
plenum (R=15), three ports (r=4) out to the faces, one blind branch (r=4, 40 mm). Added
here: a sealed spherical void (R=8) in the same block, so the block holds two connected
fluid volumes, and the questions a person has about them:

  * COMPONENTS  with the three ports accepted the report lists both connected volumes
                with closed-form volumes, the seed's marked, and the 13.4 mm wall
                between them.
  * SEED KEEP   seed in the plenum keeps the plenum only; seed in the void keeps the void
                only; seed in the blind branch keeps the plenum; seeds=[both] keeps both
                (two fluid objects); two seeds in one volume keep it once.
  * PORT NAMES  names given to accepted openings stay on the extracted fluid as surface
                regions on the face in that opening (area pi*r^2, outward normal); an
                unknown id, a duplicate name and an unaccepted port are refused and
                leave the document as it was.
  * LEAK        one port left unaccepted: the extraction refuses, the leak names that
                opening, and gives a point plus the nearest wall face (the port's bore).
  * REFUSALS    a seed inside the wall or outside the model says so.

Run:  foamcadcmd Test/q10_manifold_check.py   (or run_checks.py --filter q10_manifold)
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

R_PLENUM, R_PORT, R_VOID, HALF = 15.0, 4.0, 8.0, 60.0
VOID_CENTRE = (0.0, -35.0, -10.0)
PORT_IDS = ["Manifold:O1", "Manifold:O2", "Manifold:O3"]
PORT_NAMES = {"Manifold:O1": "Supply West", "Manifold:O2": "Return North", "Manifold:O3": "Supply East"}

PLENUM_VOLUME = fx.plenum_volume(R_PLENUM, R_PORT, [HALF, HALF, HALF, 40.0])
VOID_VOLUME = fx.sphere_volume(R_VOID)
WALL_GAP = math.dist(VOID_CENTRE, (0, 0, 0)) - R_PLENUM - R_VOID  # sphere to sphere, 13.4005...
PORT_AREA = math.pi * R_PORT ** 2


def check(name: str, ok: bool, detail: str = "") -> None:
    detail = detail if len(detail) <= 240 else detail[:240] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)
    if not ok:
        _failures.append(name)


def mm(v: float) -> Quantity:
    return Quantity(float(v), "mm")


def point(xyz):
    return [mm(c) for c in xyz]


def rel(a, b):
    return abs(a - b) / max(abs(b), 1e-12)


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"q10_{_n[0]}")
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
            idempotency_key=f"q10-{_n[0]}", params=params))

    return doc, run


def cyl(radius, length, direction):
    return Part.makeCylinder(radius, length, V(0, 0, 0), V(*direction))


def manifold_with_void():
    block = Part.makeBox(2 * HALF, 2 * HALF, 2 * HALF, V(-HALF, -HALF, -HALF))
    return block.cut([
        Part.makeSphere(R_PLENUM),
        cyl(R_PORT, HALF + 10, (1, 0, 0)), cyl(R_PORT, HALF + 10, (-1, 0, 0)),
        cyl(R_PORT, HALF + 10, (0, 1, 0)), cyl(R_PORT, 40.0, (0, 0, 1)),  # blind branch
        Part.makeSphere(R_VOID, V(*VOID_CENTRE)),
    ])


def fresh():
    doc, run = session()
    obj = doc.addObject("Part::Feature", "Manifold")
    obj.Shape = manifold_with_void()
    doc.recompute()
    return doc, run


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def fluids(doc):
    return sorted((o for o in doc.Objects if o.Name.startswith("Fluid") and hasattr(o, "Shape")),
                  key=lambda o: o.Name)


def components_and_seeds():
    print("\nCOMPONENTS and SEED KEEP: plenum + sealed void in one block")
    doc, run = fresh()
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS,
            seed=point((0, 0, 0)), leak_max_gap=mm(20.0))
    check("seed in the plenum extracts", r.succeeded, r.message)
    ex = artifact(r, "internal_extraction") or {}
    comps = ex.get("components", [])
    check("two connected volumes reported", len(comps) == 2, str([c["id"] for c in comps]))
    if len(comps) == 2:
        check("C1 is the plenum network, closed form to 1e-6, holds the seed",
              rel(comps[0]["volume_mm3"], PLENUM_VOLUME) < 1e-6 and comps[0]["contains_seed"],
              f"{comps[0]['volume_mm3']:.6f} vs {PLENUM_VOLUME:.6f}")
        check("C2 is the void, 4/3 pi R^3 to 1e-6, not kept",
              rel(comps[1]["volume_mm3"], VOID_VOLUME) < 1e-6 and not comps[1]["contains_seed"],
              f"{comps[1]['volume_mm3']:.6f} vs {VOID_VOLUME:.6f}")
    adj = ex.get("adjacency", [])
    check("the wall between them is reported as the closed-form gap",
          len(adj) == 1 and abs(adj[0]["gap_mm"] - WALL_GAP) < 1e-6 and adj[0]["kind"] == "thin_wall",
          str(adj))
    check("only the seed's volume was extracted", len(ex.get("cavities", [])) == 1 and len(fluids(doc)) == 1)

    # seed in the void
    doc, run = fresh()
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS, seed=point(VOID_CENTRE))
    ex = artifact(r, "internal_extraction") or {}
    cav = ex.get("cavities", [])
    check("seed in the void keeps only the void",
          r.succeeded and len(cav) == 1 and rel(cav[0]["volume_mm3"], VOID_VOLUME) < 1e-6,
          r.message or str(cav))

    # seed in the blind branch end
    doc, run = fresh()
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS, seed=point((0, 0, 35)))
    cav = (artifact(r, "internal_extraction") or {}).get("cavities", [])
    check("seed deep in the blind branch keeps the whole plenum network",
          r.succeeded and len(cav) == 1 and rel(cav[0]["volume_mm3"], PLENUM_VOLUME) < 1e-6,
          r.message or str(cav))

    # both seeds
    doc, run = fresh()
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS,
            seeds=[point((0, 0, 0)), point(VOID_CENTRE)])
    cav = (artifact(r, "internal_extraction") or {}).get("cavities", [])
    check("seeds in both volumes keep both", r.succeeded and len(cav) == 2, r.message or str(len(cav)))
    if len(cav) == 2:
        check("kept volumes are the closed forms, largest first",
              rel(cav[0]["volume_mm3"], PLENUM_VOLUME) < 1e-6 and rel(cav[1]["volume_mm3"], VOID_VOLUME) < 1e-6)
    check("two fluid objects were created", len(fluids(doc)) == 2, str([o.Name for o in fluids(doc)]))
    comps = (artifact(r, "internal_extraction") or {}).get("components", [])
    check("both components report as holding a seed", len(comps) == 2 and all(c["contains_seed"] for c in comps))

    # two seeds, one volume
    doc, run = fresh()
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS,
            seeds=[point((0, 0, 0)), point((0, 0, 35))])
    ex = artifact(r, "internal_extraction") or {}
    check("two seeds in one volume keep it once, with a note",
          r.succeeded and len(ex.get("cavities", [])) == 1 and any("seeds fall in" in n for n in ex.get("notes", [])),
          r.message or str(ex.get("notes")))

    # no seed: every enclosed volume
    doc, run = fresh()
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS)
    cav = (artifact(r, "internal_extraction") or {}).get("cavities", [])
    check("without a seed both enclosed volumes are extracted (stated alternative)",
          r.succeeded and len(cav) == 2, r.message or str(len(cav)))


def port_names():
    print("\nPORT NAMES retained on the extracted domain")
    doc, run = fresh()
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS,
            seed=point((0, 0, 0)), port_names=PORT_NAMES)
    check("extraction with port_names committed", r.succeeded, r.message)
    named = (artifact(r, "extracted_cavities") or {}).get("named_ports", [])
    check("all three ports named", sorted(p["id"] for p in named) == PORT_IDS, str(named))
    fluid = fluids(doc)[0] if fluids(doc) else None
    expected = {"Manifold:O1": (-HALF, 0, 0), "Manifold:O2": (0, HALF, 0), "Manifold:O3": (HALF, 0, 0)}
    for p in named:
        face = fluid.Shape.getElement(p["fluid_face"]) if fluid else None
        c = face.CenterOfMass
        check(f"{p['id']} '{p['name']}' sits on the fluid face in its opening",
              face is not None and rel(face.Area, PORT_AREA) < 1e-9
              and math.dist((c.x, c.y, c.z), expected[p["id"]]) < 1e-6,
              f"{p['fluid_face']} area {face.Area:.9f} at ({c.x:.3f}, {c.y:.3f}, {c.z:.3f})")
        check(f"{p['id']} has a semantic region", bool(p.get("region")), str(p.get("region")))
    check("names are the user's, nothing classified as inlet or outlet",
          sorted(p["name"] for p in named) == sorted(PORT_NAMES.values()))

    # refusals leave nothing behind
    for label, kw, needle in (
        ("an unknown port id", {"port_names": {"Manifold:O9": "x"}}, "not an accepted opening"),
        ("a duplicate name", {"port_names": {"Manifold:O1": "A", "Manifold:O2": "a"}}, "both be named"),
        ("a blank name", {"port_names": {"Manifold:O1": " "}}, "blank"),
    ):
        doc, run = fresh()
        count = len(doc.Objects)
        r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS,
                seed=point((0, 0, 0)), **kw)
        check(f"{label} is refused, naming the problem",
              not r.succeeded and needle in (r.message or ""), r.message or "")
        check(f"{label}: no fluid created", len(doc.Objects) == count)
    doc, run = fresh()
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=["Manifold:O1", "Manifold:O2"],
            seed=point((0, 0, 0)), port_names={"Manifold:O3": "East"})
    check("naming a port that was not accepted is refused", not r.succeeded, r.message or "")


def leak_and_refusals():
    print("\nLEAK: one port left open")
    doc, run = fresh()
    count = len(doc.Objects)
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=["Manifold:O1", "Manifold:O2"],
            seed=point((0, 0, 0)))
    check("extraction refuses while a port is open", not r.succeeded, r.message or "")
    check("nothing was created", len(doc.Objects) == count)
    ex = artifact(r, "internal_extraction") or {}
    leaks = ex.get("leaks", [])
    check("one leak", len(leaks) == 1, str(len(leaks)))
    if leaks:
        leak = leaks[0]
        check("the leak names the unaccepted opening Manifold:O3",
              [o["id"] for o in leak.get("openings", [])] == ["Manifold:O3"], str(leak.get("openings")))
        loc = leak.get("location")
        margin = 0.05 * 2 * HALF * math.sqrt(3.0)  # the far-field box margin of the grid search
        check("the leak point is in the open port's bore, at its mouth (|y|,|z| inside r, x at the face)",
              loc is not None and math.hypot(loc[1], loc[2]) <= R_PORT + 1e-6
              and HALF - 1e-6 <= loc[0] <= HALF + margin, str(loc))
        nf = leak.get("nearest_face") or {}
        face = doc.getObject(nf.get("object", "Manifold")).Shape.getElement(nf["face"]) if nf else None
        check("nearest wall face is the block face the open port comes out of (plane x = 60)",
              face is not None and abs(face.BoundBox.XMin - HALF) < 1e-6 and abs(face.BoundBox.XMax - HALF) < 1e-6
              and 0.0 <= nf["distance_mm"] <= margin, str(nf))
        check("the leak note says where, not just that", "reaches the outside" in " ".join(ex.get("notes", [])))
    print("\nREFUSALS")
    doc, run = fresh()
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS, seed=point((0, 55, 55)))
    check("a seed inside the wall is refused", not r.succeeded and "inside a wall" in (r.message or ""),
          r.message or "")
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS, seed=point((500, 0, 0)))
    check("a seed outside the model is refused", not r.succeeded and "outside the model" in (r.message or ""),
          r.message or "")
    r = run("CFD.EXTRACT_INTERNAL", walls=["Manifold"], caps_accepted=PORT_IDS,
            seeds=[point((0, 0, 0)), [mm(1), mm(2)]])
    check("a malformed seeds entry is refused with its index", not r.succeeded and "seeds" in (r.message or "") and "[1]" in (r.message or ""),
          r.message or "")


def main():
    components_and_seeds()
    port_names()
    leak_and_refusals()
    print()
    if _failures:
        print(f"FAILED ({len(_failures)}): " + "; ".join(_failures))
        raise SystemExit(1)
    print("ALL PASS")


main()
