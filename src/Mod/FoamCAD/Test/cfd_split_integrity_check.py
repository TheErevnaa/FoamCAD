# SPDX-License-Identifier: LGPL-2.1-or-later
"""CFD splits keep the model where it was (TD-L6-002, TD-L6-006, TD-L6-007).

Drives the facade, headless:

  * CFD.CHT_SPLIT on two touching Part::Box bodies (the F17 fixture): each
    body's world bounding box and Placement are unchanged and they do not
    overlap afterwards -- the split used to move Right from (20,0,0) to the
    origin. Also a rotated, placed plate with a chip on a corner: the plate
    stays put and keeps the imprinted face across a document recompute.
  * PREP.SHARE_TOPOLOGY on the same boxes: bodies stay put.
  * CFD.ROTATING_REGION / CFD.POROUS_REGION with the GUI's default zone on a
    fluid held in a one-solid compound (the F27 enclosure) and on an extracted
    duct fluid whose solid is orientation-Reversed (the F26 fixture), the zone
    wholly inside it. Both used to fail with their own defaults.
  * A fluid that is a compound of several solids (ISSUE-26): touching solids
    are fused into one volume, disjoint ones stay separate solids, the fluid
    and a CHT partner keep their placements, and loose faces are refused.
  * CFD.EXTRACT_INTERNAL's seed and leak_max_gap fields, as a panel sends
    them: accepted, and a gap bound that searches nothing is refused.

Run:  foamcadcmd Test/cfd_split_integrity_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def mm(v: float) -> Quantity:
    return Quantity(float(v), "mm")


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"cfdsplit{_n[0]}")
    graph = RevisionGraph(root_actor="user")
    f = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_cad(f)
    register_prep(f)
    register_cfd(f)
    register_naming(f)

    def run(command_id, **params):
        _n[0] += 1
        return f.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                mode=ExecutionMode.EXECUTE,
                idempotency_key=f"cfdsplit-{_n[0]}",
                params=params,
            )
        )

    return doc, run


def box(doc, name, size, at=(0, 0, 0), rotation=None):
    obj = doc.addObject("Part::Box", name)
    obj.Length, obj.Width, obj.Height = size
    obj.Placement = FoamApp.Placement(V(*at), rotation or FoamApp.Rotation())
    doc.recompute()
    return obj


def add(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def bbox(obj):
    b = obj.Shape.BoundBox
    return tuple(round(x, 6) for x in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax))


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def cht_boxes_stay_put() -> None:
    for fluid, solid in (("Left", "Right"), ("Right", "Left")):
        print(f"\nCFD.CHT_SPLIT on two Part::Box bodies (F17), fluid={fluid}")
        doc, run = session()
        objs = {"Left": box(doc, "Left", (20, 20, 20)), "Right": box(doc, "Right", (20, 20, 20), (20, 0, 0))}
        before = {n: (bbox(o), str(o.Placement)) for n, o in objs.items()}
        r = run("CFD.CHT_SPLIT", fluid=fluid, solid=solid, tolerance=mm(0.001))
        check("committed", r.succeeded, r.message)
        for n, o in objs.items():
            check(f"{n} world bbox unchanged", bbox(o) == before[n][0], f"{before[n][0]} -> {bbox(o)}")
            check(f"{n} Placement unchanged", str(o.Placement) == before[n][1], str(o.Placement))
        overlap = objs["Left"].Shape.common(objs["Right"].Shape).Volume
        check("no overlap afterwards", overlap < 1e-6, f"{overlap:.6g} mm^3")
        FoamApp.closeDocument(doc.Name)


def cht_placed_plate_keeps_imprint() -> None:
    print("\nCFD.CHT_SPLIT, chip on a corner of a rotated, placed Part::Box plate")
    doc, run = session()
    turn = FoamApp.Rotation(V(0, 0, 1), 30)
    plate = box(doc, "Plate", (60, 40, 5), (15, -5, 3), turn)
    corner = plate.Placement.multVec(V(0, 0, 5))
    chip = box(doc, "Chip", (10, 10, 4), (corner.x, corner.y, corner.z), turn)
    before = bbox(plate), str(plate.Placement), round(plate.Shape.Volume, 6)
    r = run("CFD.CHT_SPLIT", fluid="Chip", solid="Plate", tolerance=mm(0.001))
    check("committed", r.succeeded, r.message)
    after = bbox(plate), str(plate.Placement), round(plate.Shape.Volume, 6)
    check("plate bbox, Placement and volume unchanged", after == before, f"{before} -> {after}")
    check("plate holds the imprint (7 faces)", len(plate.Shape.Faces) == 7, str(len(plate.Shape.Faces)))
    contact = artifact(r, "cht_contact") or {}
    check("contact area is the chip's footprint (100 mm^2)",
          abs(contact.get("contact_area_mm2", 0.0) - 100.0) < 1e-6, str(contact.get("contact_area_mm2")))
    check("plate is not left Touched", "Touched" not in plate.State, str(plate.State))
    doc.recompute()
    check("a document recompute keeps plate and imprint",
          (bbox(plate), len(plate.Shape.Faces)) == (before[0], 7), f"{bbox(plate)}, {len(plate.Shape.Faces)} faces")
    FoamApp.closeDocument(doc.Name)


def share_topology_boxes_stay_put() -> None:
    print("\nPREP.SHARE_TOPOLOGY on two Part::Box bodies")
    doc, run = session()
    objs = [box(doc, "Left", (20, 20, 20)), box(doc, "Right", (20, 20, 20), (20, 0, 0))]
    before = [bbox(o) for o in objs]
    r = run("PREP.SHARE_TOPOLOGY", bodies=[o.Name for o in objs], name_interfaces=False)
    check("committed", r.succeeded, r.message)
    check("both bodies' bboxes unchanged", [bbox(o) for o in objs] == before, str([bbox(o) for o in objs]))
    FoamApp.closeDocument(doc.Name)


def gui_default_zone(shape) -> dict:
    """The zone Gui/commands.py RotatingRegion.Activated pre-fills."""
    b = shape.BoundBox
    return {
        "zone": "cylinder",
        "radius": mm(max(b.XLength, b.YLength) / 4.0),
        "height": mm(max(b.ZLength / 2.0, 1.0)),
        "base": [mm(b.Center.x), mm(b.Center.y), mm(b.Center.z - b.ZLength / 4.0)],
        "axis": (0.0, 0.0, 1.0),
    }


def zone_defaults() -> None:
    # F27: an enclosure with the body cut out, held (as CFD.ENCLOSURE.BOX's
    # subtract leaves it) in a compound of one solid.
    domain = Part.makeBox(500, 160, 100, V(-100, -60, 0)).cut(Part.makeBox(100, 40, 20))
    compound = Part.Compound([domain.Solids[0]])
    # F26: the fluid CFD.EXTRACT_INTERNAL takes out of a capped pipe, as the
    # fixture was made -- its solid comes out orientation-Reversed.
    pipe = Part.makeCylinder(25, 200).cut(Part.makeCylinder(20, 200))
    caps = [{"centre": [mm(0), mm(0), mm(z)], "normal": (0.0, 0.0, n), "radius": mm(20)}
            for z, n in ((0, -1.0), (200, 1.0))]
    cases = (("compound fluid (F27)", compound), ("extracted duct fluid (F26)", pipe))
    for label, shape in cases:
        for op in ("CFD.ROTATING_REGION", "CFD.POROUS_REGION"):
            print(f"\n{op}, GUI default zone, {label}")
            doc, run = session()
            if shape is pipe:
                r = run("CFD.EXTRACT_INTERNAL", walls=[add(doc, "Pipe", pipe).Name], caps=caps, name="Fluid")
                check("duct fluid extracted", r.succeeded, r.message[:200])
                fluid = next(doc.getObject(c.identifier) for c in r.created if doc.getObject(c.identifier))
            else:
                fluid = add(doc, "Fluid", shape)
            detail = f"{fluid.Shape.ShapeType}, orientation {fluid.Shape.Orientation}, volume {fluid.Shape.Volume:.6g}"
            r = run(op, fluid=fluid.Name, **gui_default_zone(fluid.Shape))
            check("committed", r.succeeded, r.message[:300] + " | " + detail)
            split = artifact(r, "zone_split") or {}
            for side in ("inside", "outside"):
                name = split.get(side, {}).get("object")
                obj = doc.getObject(name) if name else None
                ok = obj is not None and obj.Shape.isValid() and obj.Shape.Volume > 0
                check(f"{side} volume valid and positive", ok,
                      f"{obj.Shape.Volume:.6g}" if obj is not None else "missing")
            total = sum(split.get(s, {}).get("volume_mm3", 0.0) for s in ("inside", "outside"))
            check("halves add up to the fluid", abs(total - abs(fluid.Shape.Volume)) < 1e-3,
                  f"{total:.6g} vs {abs(fluid.Shape.Volume):.6g}")
            FoamApp.closeDocument(doc.Name)



def multi_solid_fluid() -> None:
    """ISSUE-26: a fluid held as several solids is fused, not refused."""
    print("\nCFD.ROTATING_REGION on a compound of two disjoint solids")
    doc, run = session()
    two = add(doc, "Fluid", Part.Compound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, V(20, 0, 0))]))
    r = run("CFD.ROTATING_REGION", fluid=two.Name, zone="cylinder", radius=mm(2), height=mm(4),
            base=[mm(5), mm(5), mm(3)])
    check("committed", r.succeeded, r.message[:200])
    split = artifact(r, "zone_split") or {}
    outside = doc.getObject(split.get("outside", {}).get("object", "")) if split else None
    check("the surrounding fluid is both volumes, valid",
          outside is not None and outside.Shape.isValid() and len(outside.Shape.Solids) == 2,
          f"{len(outside.Shape.Solids)} solid(s), valid={outside.Shape.isValid()}" if outside else "missing")
    check("the warning names the volumes that do not touch",
          any("solid 1 | solid 2" in w for w in r.warnings), str(r.warnings)[:300])
    FoamApp.closeDocument(doc.Name)

    for op in ("CFD.ROTATING_REGION", "CFD.POROUS_REGION"):
        print(f"\n{op} across the joint of a placed compound of two touching solids")
        doc, run = session()
        joined = add(doc, "Fluid", Part.Compound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, V(10, 0, 0))]))
        joined.Placement = FoamApp.Placement(V(5, -3, 2), FoamApp.Rotation(V(0, 0, 1), 20))
        doc.recompute()
        before = bbox(joined), str(joined.Placement), round(joined.Shape.Volume, 6)
        centre = joined.Placement.multVec(V(10, 5, 3))
        r = run(op, fluid=joined.Name, zone="cylinder", radius=mm(2), height=mm(4),
                base=[mm(centre.x), mm(centre.y), mm(centre.z)])
        check("committed", r.succeeded, r.message[:200])
        split = artifact(r, "zone_split") or {}
        halves = [doc.getObject(split.get(s, {}).get("object", "")) for s in ("inside", "outside")] if split else []
        check("both halves valid, one solid each",
              len(halves) == 2 and all(h is not None and h.Shape.isValid() and len(h.Shape.Solids) == 1
                                       for h in halves),
              str([(len(h.Shape.Solids), h.Shape.isValid()) for h in halves if h is not None]))
        total = sum(split.get(s, {}).get("volume_mm3", 0.0) for s in ("inside", "outside"))
        check("halves add up to the fluid (2000 mm^3)", abs(total - 2000.0) < 1e-3, f"{total:.6g}")
        inside = split.get("inside", {}).get("volume_mm3", 0.0)
        check("the zone lies across the joint (inside 16*pi mm^3)",
              abs(inside - 16 * 3.141592653589793) < 1e-3, str(inside))
        after = bbox(joined), str(joined.Placement), round(joined.Shape.Volume, 6)
        check("the fluid object is unchanged", after == before, f"{before} -> {after}")
        check("the warning says the solids were fused", any("solids 1, 2" in w for w in r.warnings),
              str(r.warnings)[:300])
        FoamApp.closeDocument(doc.Name)

    print("\nCFD.CHT_SPLIT, fluid a placed compound of two touching solids")
    doc, run = session()
    fluid = add(doc, "Fluid", Part.Compound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, V(10, 0, 0))]))
    fluid.Placement = FoamApp.Placement(V(0, 0, 5), FoamApp.Rotation())
    doc.recompute()
    chip = box(doc, "Chip", (4, 4, 2), (8, 3, 15))
    before = {o.Name: (bbox(o), str(o.Placement)) for o in (fluid, chip)}
    r = run("CFD.CHT_SPLIT", fluid=fluid.Name, solid=chip.Name, tolerance=mm(0.001))
    check("committed", r.succeeded, r.message[:200])
    for o in (fluid, chip):
        after = bbox(o), str(o.Placement)
        check(f"{o.Name} bbox and Placement unchanged", after == before[o.Name], f"{before[o.Name]} -> {after}")
    check("the fluid is one valid solid of 2000 mm^3",
          fluid.Shape.isValid() and len(fluid.Shape.Solids) == 1 and abs(fluid.Shape.Volume - 2000.0) < 1e-6,
          f"{len(fluid.Shape.Solids)} solid(s), {fluid.Shape.Volume:.6g}")
    contact = artifact(r, "cht_contact") or {}
    check("contact is the chip's footprint across the joint (16 mm^2)",
          abs(contact.get("contact_area_mm2", 0.0) - 16.0) < 1e-6, str(contact.get("contact_area_mm2")))
    doc.recompute()
    check("a document recompute keeps the fluid where it is", bbox(fluid) == before[fluid.Name][0], str(bbox(fluid)))
    FoamApp.closeDocument(doc.Name)

    print("\nCFD.ROTATING_REGION on a compound of two solids and a loose face")
    doc, run = session()
    loose = add(doc, "Fluid", Part.Compound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, V(10, 0, 0)),
                                             Part.makePlane(5, 5, V(40, 0, 0))]))
    r = run("CFD.ROTATING_REGION", fluid=loose.Name, zone="cylinder", radius=mm(2), height=mm(4),
            base=[mm(5), mm(5), mm(3)])
    check("refused with a reason", not r.succeeded and "loose faces" in r.message, r.message[:200])
    check("nothing was added", len(doc.Objects) == 1, str([o.Name for o in doc.Objects]))
    FoamApp.closeDocument(doc.Name)


def extract_seed_and_gap() -> None:
    print("\nCFD.EXTRACT_INTERNAL with seed and leak_max_gap")
    outer = Part.makeBox(100, 100, 100)
    vessel = outer.cut(Part.makeBox(80, 80, 80, V(10, 10, 10)))
    lower = vessel.common(Part.makeBox(200, 200, 50, V(-50, -50, 0)))
    upper = vessel.common(Part.makeBox(200, 200, 50, V(-50, -50, 50)))
    seed = [mm(50), mm(50), mm(50)]

    doc, run = session()
    walls = [add(doc, "Lower", lower).Name, add(doc, "Upper", upper).Name]
    r = run("CFD.EXTRACT_INTERNAL", walls=walls, seed=seed, leak_max_gap=mm(5))
    check("sealed vessel from a seed, leak_max_gap=5 mm: committed", r.succeeded, r.message[:200])
    fluid = [doc.getObject(c.identifier) for c in r.created if doc.getObject(c.identifier) is not None]
    vol = fluid[0].Shape.Volume if fluid else 0.0
    check("the seed's cavity (80^3 mm^3)", abs(vol - 512000.0) < 1e-3, f"{vol:.6g}")
    FoamApp.closeDocument(doc.Name)

    for gap, reason in ((mm(0), "leak_max_gap must exceed"), (5.0, "Quantity")):
        doc, run = session()
        walls = [add(doc, "Lower", lower).Name, add(doc, "Upper", upper).Name]
        r = run("CFD.EXTRACT_INTERNAL", walls=walls, seed=seed, leak_max_gap=gap)
        check(f"leak_max_gap={gap!r}: refused", not r.succeeded and reason in r.message, r.message[:200])
        FoamApp.closeDocument(doc.Name)


def main() -> int:
    for step in (cht_boxes_stay_put, cht_placed_plate_keeps_imprint, share_topology_boxes_stay_put,
                 zone_defaults, multi_solid_fluid, extract_seed_and_gap):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            check(f"{step.__name__} raised", False, repr(exc))
    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
