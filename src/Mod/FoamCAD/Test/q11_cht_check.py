# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q11: CHT solids and fluid with touching, overlapping, non-conformal and gapped interfaces
(G1 wave 2, CF-6 / CR-12).

Drives the facade, headless, against closed-form areas and volumes. Boxes only, so
every expected number is arithmetic:

  * CONFORMAL      fluid 40x20x10 on a 40x20x5 plate: one shared face, 800 mm2, paired.
  * NON-CONFORMAL  a 20x10x10 block on the fluid's top: contact 200 mm2; the fluid's
                   top face is 25% covered, so it and the block face are unpaired.
                   PREP.SHARE_TOPOLOGY then imprints it and the same report says
                   conformal with 200 mm2 paired (the report acts on nothing itself).
  * OVERLAPPING    two plates overlapping 10x20x3 = 600 mm3 at a known centroid; the
                   report names it, PREP.SHARE_TOPOLOGY and CFD.CHT_SPLIT both
                   refuse, and neither body changes (no unintended solid merge).
  * GAPPED         0.5 mm gap: reported as 0.5 mm with the nearest faces; a larger
                   touching tolerance (1 mm) calls it touching, 800 mm2.
  * EDGE / APART   a shared edge has no area; a body farther than max_gap is separate.
  * ASSEMBLY       one fluid and four solids, all 15 pairs: the adjacency, the
                   ownership questions (overlap) and the unpaired faces a CHT model
                   needs reviewed, and nothing in the document changed.

Run:  foamcadcmd Test/q11_cht_check.py   (or run_checks.py --filter q11_cht)
"""

from __future__ import annotations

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
    detail = detail if len(detail) <= 240 else detail[:240] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)
    if not ok:
        _failures.append(name)


def mm(v: float) -> Quantity:
    return Quantity(float(v), "mm")


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"q11_{_n[0]}")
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
            idempotency_key=f"q11-{_n[0]}", params=params))

    return doc, run


def box(doc, name, lo, size):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.makeBox(size[0], size[1], size[2], V(*lo))
    doc.recompute()
    return obj


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def report(run, bodies, **kw):
    r = run("CFD.INTERFACE_REPORT", bodies=bodies, **kw)
    payload = artifact(r, "interface_report")
    return r, payload, ({(p["a"], p["b"]): p for p in payload["pairs"]} if payload else {})


def rel(a, b):
    return abs(a - b) / max(abs(b), 1e-12)


def conformal():
    print("\nCONFORMAL: fluid on a plate")
    doc, run = session()
    box(doc, "Fluid", (0, 0, 0), (40, 20, 10))
    box(doc, "Plate", (0, 0, -5), (40, 20, 5))
    r, payload, pairs = report(run, ["Fluid", "Plate"])
    check("CFD.INTERFACE_REPORT executed", r.succeeded, r.message)
    p = pairs.get(("Fluid", "Plate"), {})
    check("pair is conformal", p.get("kind") == "conformal", str(p.get("kind")))
    check("contact area is 40*20 = 800 mm2", rel(p.get("contact_area_mm2", 0), 800.0) < 1e-9,
          str(p.get("contact_area_mm2")))
    check("one paired face, none unpaired", len(p.get("paired", [])) == 1 and not p.get("unpaired"),
          str(p.get("paired")))
    check("no overlap", p.get("overlap_mm3") == 0.0, str(p.get("overlap_mm3")))
    check("summary clean", payload["summary"]["clean"], str(payload["summary"]))


def non_conformal():
    print("\nNON-CONFORMAL: a block on part of the fluid's top")
    doc, run = session()
    fluid = box(doc, "Fluid", (0, 0, 0), (40, 20, 10))
    block = box(doc, "Block", (10, 5, 10), (20, 10, 10))
    r, payload, pairs = report(run, ["Fluid", "Block"])
    p = pairs.get(("Fluid", "Block"), {})
    check("pair is non_conformal", p.get("kind") == "non_conformal", str(p.get("kind")))
    check("contact area is 20*10 = 200 mm2", rel(p.get("contact_area_mm2", 0), 200.0) < 1e-9,
          str(p.get("contact_area_mm2")))
    un = {(u["side"], u["face"]): u for u in p.get("unpaired", [])}
    check("two unpaired faces, one per side", len(un) == 2 and {k[0] for k in un} == {"a", "b"}, str(sorted(un)))
    fl = [u for u in un.values() if u["side"] == "a"]
    check("fluid top face is 800 mm2, 25% covered",
          bool(fl) and rel(fl[0]["area_mm2"], 800.0) < 1e-9 and abs(fl[0]["covered_fraction"] - 0.25) < 1e-9,
          str(fl))
    check("report changed nothing: face counts as built",
          len(fluid.Shape.Faces) == 6 and len(block.Shape.Faces) == 6)

    r = run("PREP.SHARE_TOPOLOGY", bodies=["Fluid", "Block"], name_interfaces=False)
    check("PREP.SHARE_TOPOLOGY imprints the contact", r.succeeded, r.message)
    check("fluid top is now split (7 faces)", len(doc.getObject("Fluid").Shape.Faces) == 7,
          str(len(doc.getObject("Fluid").Shape.Faces)))
    _, _, pairs = report(run, ["Fluid", "Block"])
    p = pairs.get(("Fluid", "Block"), {})
    check("after sharing: conformal", p.get("kind") == "conformal", str(p.get("kind")))
    check("after sharing: 200 mm2 paired, none unpaired",
          len(p.get("paired", [])) == 1 and rel(p["paired"][0]["area_mm2"], 200.0) < 1e-9
          and not p.get("unpaired"), str(p.get("paired")))


def overlapping():
    print("\nOVERLAPPING: two plates share 10x20x3 mm3")
    doc, run = session()
    a = box(doc, "PlateA", (0, 0, -5), (40, 20, 5))
    d = box(doc, "PlateD", (30, 0, -8), (20, 20, 6))
    before = (a.Shape.Volume, d.Shape.Volume, len(doc.Objects))
    r, payload, pairs = report(run, ["PlateA", "PlateD"])
    p = pairs.get(("PlateA", "PlateD"), {})
    check("pair is overlapping", p.get("kind") == "overlapping", str(p.get("kind")))
    check("overlap volume is 10*20*3 = 600 mm3", rel(p.get("overlap_mm3", 0), 600.0) < 1e-9,
          str(p.get("overlap_mm3")))
    loc = p.get("location") or [0, 0, 0]
    check("overlap centroid is (35, 10, -3.5)",
          all(abs(x - y) < 1e-6 for x, y in zip(loc, (35.0, 10.0, -3.5))), str(loc))
    check("action hands the ownership decision to the user", "owns" in p.get("action", ""), p.get("action", ""))
    check("report warns about the overlap", any("share volume" in w for w in r.warnings), str(r.warnings))

    r2 = run("PREP.SHARE_TOPOLOGY", bodies=["PlateA", "PlateD"])
    check("PREP.SHARE_TOPOLOGY refuses the overlap", not r2.succeeded and "overlap" in (r2.message or ""),
          r2.message or "")
    r3 = run("CFD.CHT_SPLIT", fluid="PlateA", solid="PlateD")
    check("CFD.CHT_SPLIT refuses the overlap", not r3.succeeded and "overlap" in (r3.message or ""),
          r3.message or "")
    after = (doc.getObject("PlateA").Shape.Volume, doc.getObject("PlateD").Shape.Volume, len(doc.Objects))
    check("no solid merged, cut or created: volumes 4000 and 2400 and object count unchanged",
          abs(after[0] - 4000.0) < 1e-6 and abs(after[1] - 2400.0) < 1e-6 and after == before,
          f"{before} -> {after}")


def gapped():
    print("\nGAPPED: 0.5 mm between fluid top and a cover")
    doc, run = session()
    box(doc, "Fluid", (0, 0, 0), (40, 20, 10))
    box(doc, "Cover", (0, 0, 10.5), (40, 20, 5))
    r, payload, pairs = report(run, ["Fluid", "Cover"])
    p = pairs.get(("Fluid", "Cover"), {})
    check("pair is gapped", p.get("kind") == "gapped", str(p.get("kind")))
    check("gap is 0.5 mm", abs(p.get("gap_mm", -1) - 0.5) < 1e-9, str(p.get("gap_mm")))
    check("nearest faces named on both bodies",
          sorted(f.split(".")[0] for f in p.get("nearest_faces", [])) == ["Cover", "Fluid"],
          str(p.get("nearest_faces")))
    loc = p.get("location") or [0, 0, 0]
    check("gap located on the z mid-plane 10.25", abs(loc[2] - 10.25) < 1e-6, str(loc))
    r, payload, pairs = report(run, ["Fluid", "Cover"], tolerance=mm(1.0))
    p = pairs.get(("Fluid", "Cover"), {})
    check("at a 1 mm tolerance the same pair is touching (conformal), 800 mm2",
          p.get("kind") == "conformal" and rel(p.get("contact_area_mm2", 0), 800.0) < 1e-6,
          f"{p.get('kind')} {p.get('contact_area_mm2')}")
    r, payload, pairs = report(run, ["Fluid", "Cover"], max_gap=mm(0.4))
    check("with max_gap 0.4 mm the pair is separate",
          pairs.get(("Fluid", "Cover"), {}).get("kind") == "separate")


def edge_and_apart():
    print("\nEDGE CONTACT and SEPARATE")
    doc, run = session()
    box(doc, "X", (0, 0, 0), (10, 10, 10))
    box(doc, "Y", (10, 10, 0), (10, 10, 10))
    box(doc, "Far", (100, 100, 100), (5, 5, 5))
    r, payload, pairs = report(run, ["X", "Y", "Far"])
    p = pairs.get(("X", "Y"), {})
    check("edge-sharing boxes: edge_contact, no area",
          p.get("kind") == "edge_contact" and p.get("contact_area_mm2") == 0.0, str(p.get("kind")))
    check("far body is separate from both",
          pairs.get(("X", "Far"), {}).get("kind") == "separate"
          and pairs.get(("Y", "Far"), {}).get("kind") == "separate")
    check("3 pairs reported", len(pairs) == 3, str(len(pairs)))
    bad = run("CFD.INTERFACE_REPORT", bodies=["X"])
    check("one body is refused with a message", not bad.succeeded and "at least 2" in (bad.message or ""),
          bad.message or "")
    bad = run("CFD.INTERFACE_REPORT", bodies=["X", "Y"], tolerance=mm(0.0))
    check("zero tolerance is refused", not bad.succeeded and "tolerance" in (bad.message or ""),
          bad.message or "")


def assembly():
    print("\nASSEMBLY: one fluid, four solids, every pair")
    doc, run = session()
    fluid = box(doc, "Fluid", (0, 0, 0), (40, 20, 10))
    box(doc, "Plate", (0, 0, -5), (40, 20, 5))            # conformal with Fluid (800)
    box(doc, "Block", (10, 5, 10), (20, 10, 10))           # non-conformal with Fluid (200)
    box(doc, "Spreader", (30, 0, -8), (20, 20, 6))         # overlaps Plate (600)
    box(doc, "Lid", (0, 0, 20.5), (40, 20, 5))             # 0.5 mm over Block's top (z 20)
    names = ["Fluid", "Plate", "Block", "Spreader", "Lid"]
    snapshot = {n: (doc.getObject(n).Shape.Volume, len(doc.getObject(n).Shape.Faces)) for n in names}
    count = len(doc.Objects)
    r, payload, pairs = report(run, names, max_gap=mm(5.0))
    check("10 pairs for 5 bodies", len(pairs) == 10, str(len(pairs)))
    want = {
        ("Fluid", "Plate"): "conformal",
        ("Fluid", "Block"): "non_conformal",
        ("Plate", "Spreader"): "overlapping",
        ("Block", "Lid"): "gapped",
        ("Fluid", "Spreader"): "gapped",    # Spreader top z=-2, Fluid bottom z=0: 2 mm
        ("Fluid", "Lid"): "separate",       # 10.5 mm
        ("Plate", "Block"): "separate",     # 10 mm
    }
    for pair, kind in want.items():
        check(f"{pair[0]}/{pair[1]} is {kind}", pairs.get(pair, {}).get("kind") == kind,
              str(pairs.get(pair, {}).get("kind")))
    counts = payload["summary"]["counts"]
    check("summary counts: 1 conformal, 1 non_conformal, 1 overlapping",
          counts["conformal"] == 1 and counts["non_conformal"] == 1 and counts["overlapping"] == 1, str(counts))
    check("2 unpaired contact faces (fluid top, block bottom)", payload["summary"]["unpaired_faces"] == 2,
          str(payload["summary"]["unpaired_faces"]))
    check("assembly is not clean", not payload["summary"]["clean"])
    check("Fluid/Spreader gap is 2 mm", abs(pairs[("Fluid", "Spreader")]["gap_mm"] - 2.0) < 1e-9)
    check("Block/Lid gap is 0.5 mm", abs(pairs[("Block", "Lid")]["gap_mm"] - 0.5) < 1e-9)
    after = {n: (doc.getObject(n).Shape.Volume, len(doc.getObject(n).Shape.Faces)) for n in names}
    check("the report mutated nothing: volumes, face counts and object count unchanged",
          after == snapshot and len(doc.Objects) == count)
    # The reviewed conformal pair then goes through CHT_SPLIT unchanged.
    r = run("CFD.CHT_SPLIT", fluid="Fluid", solid="Plate")
    cht = artifact(r, "cht_contact") or {}
    check("CFD.CHT_SPLIT on the reviewed conformal pair: 1 paired, 800 mm2",
          r.succeeded and cht.get("paired") == 1 and rel(cht.get("contact_area_mm2", 0), 800.0) < 1e-9,
          r.message or str(cht))


def main():
    conformal()
    non_conformal()
    overlapping()
    gapped()
    edge_and_apart()
    assembly()
    print()
    if _failures:
        print(f"FAILED ({len(_failures)}): " + "; ".join(_failures))
        raise SystemExit(1)
    print("ALL PASS")


main()
