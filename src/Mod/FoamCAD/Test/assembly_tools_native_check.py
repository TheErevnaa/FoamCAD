"""Native FoamCADCmd qualification of the assembly review/layout tools (A8: AS-5..AS-11).

Interference with a bounding-box broadphase, patterns (linear, circular, mirror),
replace component, flat/indented BOM, explode steps and lines, native motion::

    python Distribution/run_checks.py --filter assembly_tools_native_check --no-units
"""

from __future__ import annotations

import csv
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(("[PASS] " if ok else "[FAIL] ") + label + (f"  ({detail})" if detail else ""))


class Bench:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        self.counter = 0
        self.assembly = self.run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier

    def execute(self, operation, **params):
        self.counter += 1
        return self.facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API,
            expected_revision=self.graph.head, idempotency_key=f"a8-{self.counter}", params=params))

    def run(self, operation, **params):
        result = self.execute(operation, **params)
        if not result.succeeded:
            raise RuntimeError(f"{operation}: {result.status.value}: {result.message}")
        return result

    def payload(self, result, kind=None):
        rows = [a.payload for a in result.artifacts if kind is None or a.kind == kind]
        return rows[-1]

    def part(self, shape_type, name, **props):
        obj = self.doc.addObject(shape_type, name + "_" + self.doc.Name)
        for key, value in props.items():
            setattr(obj, key, value)
        self.doc.recompute()
        return obj

    def link(self, source, name, at=None, ground=False, rotate_z=0.0):
        made = self.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=self.assembly, source=source.Name, name=name)
        link_name = made.created[0].identifier
        if at is not None or rotate_z:
            self.doc.getObject(link_name).Placement = FoamApp.Placement(
                FoamApp.Vector(*(at or (0, 0, 0))), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), rotate_z))
        if ground:
            self.run("CAD.ASSEMBLY.GROUND", assembly=self.assembly, target=link_name)
        return self.doc.getObject(link_name)

    def mate(self, ref1, ref2, **params):
        return self.run("CAD.ASSEMBLY.MATE.CREATE", assembly=self.assembly, reference1=ref1,
                        reference2=ref2, **params)


def shape_of(link):
    return Part.getShape(link, "", transform=True)


def com(link):
    solids = shape_of(link).Solids
    total = sum(x.Volume for x in solids)
    centre = FoamApp.Vector()
    for x in solids:
        centre = centre + x.CenterOfMass * (x.Volume / total)
    return centre


def world(link, sub):
    return Part.getShape(link, sub, needSubElement=True)


def build_asym(bench, name):
    """A block with an off-centre hole: its centre of mass is not at its centre."""
    box = bench.part("Part::Box", name + "Blk", Length=20, Width=12, Height=8)
    hole = bench.part("Part::Cylinder", name + "Hole", Radius=3, Height=20)
    hole.Placement = FoamApp.Placement(FoamApp.Vector(5, 6, -5), FoamApp.Rotation())
    cut = bench.doc.addObject("Part::Cut", name + "_" + bench.doc.Name)
    cut.Base, cut.Tool = box, hole
    bench.doc.recompute()
    return cut


def hole_centre(link):
    face = [f for f in shape_of(link).Faces if type(f.Surface).__name__ == "Cylinder"][0]
    return face.CenterOfMass


def main() -> int:
    # ------------------------------------------------------------ interference
    bench = Bench("a8_tools_interference")
    box = bench.part("Part::Box", "Box", Length=10, Width=10, Height=10)
    bench.link(box, "A", ground=True)
    bench.link(box, "B", at=(8, 0, 0))     # overlaps A by 2 mm (200 mm3)
    bench.link(box, "C", at=(100, 0, 0))   # far away
    bench.link(box, "D", at=(18, 0, 0))    # touches B only
    r = bench.payload(bench.run("CAD.ASSEMBLY.INTERFERENCE", assembly=bench.assembly),
                      "interference_report")
    hit = [p for p in r["pairs"] if p["interferes"]]
    check("interference: one real overlap, A with B, volume 200 mm3",
          len(hit) == 1 and {hit[0]["left"], hit[0]["right"]} == {"A", "B"} and
          abs(hit[0]["common_volume_mm3"] - 200.0) < 1e-3,
          str([(p["left"], p["right"], p["common_volume_mm3"]) for p in hit]))
    check("interference: B-D touching faces are contact, not interference", r["contact_count"] == 1,
          f"contact={r['contact_count']}")
    check("interference: bounding-box broadphase skipped the far part (6 pairs, 2 compared)",
          r["pairs_total"] == 6 and r["pairs_bbox_candidates"] == 2 and
          r["pairs_skipped_by_bbox"] == 4,
          str({k: r[k] for k in ("pairs_total", "pairs_bbox_candidates", "pairs_skipped_by_bbox")}))
    r2 = bench.payload(bench.run("CAD.ASSEMBLY.INTERFERENCE", assembly=bench.assembly,
                                 ignore_pairs=[["A", "B"]]), "interference_report")
    check("interference: ignore_pairs removes the A-B pair", r2["interference_count"] == 0 and
          r2["pairs_ignored"] == 1, f"count={r2['interference_count']} ignored={r2['pairs_ignored']}")
    r3 = bench.payload(bench.run("CAD.ASSEMBLY.INTERFERENCE", assembly=bench.assembly,
                                 exclude=["B"]), "interference_report")
    check("interference: exclude removes a component", r3["interference_count"] == 0 and
          r3["parts"] == 3 and r3["excluded_parts"] == 1, f"parts={r3['parts']}")
    result = bench.execute("CAD.ASSEMBLY.INTERFERENCE", assembly=bench.assembly, exclude=["Nope"])
    check("interference: unknown name is refused with the name", (not result.succeeded) and
          "Nope" in (result.message or ""), result.message)
    r4 = bench.payload(bench.run("CAD.ASSEMBLY.INTERFERENCE", assembly=bench.assembly,
                                 min_volume=Quantity(500, "mm3")), "interference_report")
    check("interference: min_volume above the overlap reports none", r4["interference_count"] == 0)

    sub = bench.run("CAD.ASSEMBLY.CREATE", name="Sub").created[0].identifier
    for name, at in (("S1", (0, 50, 0)), ("S2", (5, 50, 0))):
        made = bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=sub, source=box.Name, name=name)
        bench.doc.getObject(made.created[0].identifier).Placement = FoamApp.Placement(
            FoamApp.Vector(*at), FoamApp.Rotation())
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=bench.assembly, source=sub, name="SubLink")
    flat = bench.payload(bench.run("CAD.ASSEMBLY.INTERFERENCE", assembly=bench.assembly,
                                   subassemblies="flat"), "interference_report")
    comp = bench.payload(bench.run("CAD.ASSEMBLY.INTERFERENCE", assembly=bench.assembly,
                                   subassemblies="as_components"), "interference_report")
    check("interference: flat finds the overlap inside the sub-assembly",
          flat["interference_count"] == 2, f"flat={flat['interference_count']}")
    check("interference: as_components skips parts of the same sub-assembly",
          comp["interference_count"] == 1 and comp["pairs_within_subassembly"] == 1,
          f"as_components={comp['interference_count']} within={comp['pairs_within_subassembly']}")

    hb = Bench("a8_tools_holes")
    plate = hb.part("Part::Box", "Plate", Length=20, Width=20, Height=20)
    hole = hb.part("Part::Cylinder", "HoleTool", Radius=3, Height=30)
    hole.Placement = FoamApp.Placement(FoamApp.Vector(10, 10, -5), FoamApp.Rotation())
    cut = hb.doc.addObject("Part::Cut", "PlateHole_" + hb.doc.Name)
    cut.Base, cut.Tool = plate, hole
    pin = hb.part("Part::Cylinder", "Pin", Radius=2.5, Height=40)
    hb.doc.recompute()
    hb.link(cut, "Plate", ground=True)
    lpin = hb.link(pin, "Pin", at=(10.5, 10, -10))
    hr = hb.payload(hb.run("CAD.ASSEMBLY.INTERFERENCE", assembly=hb.assembly, hole_alignment=True,
                           hole_tolerance=mm(0.01)), "interference_report")
    row = [h for h in hr["holes"] if h["kind"] == "hole-pin"]
    check("holes: a pin 0.5 mm off its hole is reported misaligned",
          len(row) == 1 and not row[0]["aligned"] and abs(row[0]["axis_offset_mm"] - 0.5) < 1e-6,
          str(row))
    lpin.Placement = FoamApp.Placement(FoamApp.Vector(10.0, 10, -10), FoamApp.Rotation())
    hb.doc.recompute()
    hr = hb.payload(hb.run("CAD.ASSEMBLY.INTERFERENCE", assembly=hb.assembly, hole_alignment=True,
                           hole_tolerance=mm(0.01)), "interference_report")
    row = [h for h in hr["holes"] if h["kind"] == "hole-pin"]
    check("holes: the centred pin is aligned", len(row) == 1 and row[0]["aligned"] and
          hr["misaligned_holes"] == 0, str(row))
    # BUG-883: a conical (tapered / countersunk) hole is checked too, at its throat radius
    cb = Bench("a8_tools_cone_holes")
    cplate = cb.part("Part::Box", "CPlate", Length=20, Width=20, Height=10)
    ctool = cb.part("Part::Cone", "CTool", Radius1=3, Radius2=6, Height=10)
    ctool.Placement = FoamApp.Placement(FoamApp.Vector(10, 10, 0), FoamApp.Rotation())
    ccut = cb.doc.addObject("Part::Cut", "ConeHole_" + cb.doc.Name)
    ccut.Base, ccut.Tool = cplate, ctool
    cpin = cb.part("Part::Cylinder", "CPin", Radius=2.5, Height=30)
    cb.doc.recompute()
    cb.link(ccut, "CPlate", ground=True)
    cb.link(cpin, "CPin", at=(10.4, 10, -10))
    hr = cb.payload(cb.run("CAD.ASSEMBLY.INTERFERENCE", assembly=cb.assembly, hole_alignment=True,
                           hole_tolerance=mm(0.01)), "interference_report")
    row = [h for h in hr["holes"] if "cone" in h.get("surfaces", [])]
    check("holes: a pin 0.4 mm off a tapered hole is reported against the cone (throat 3 mm)",
          len(row) == 1 and not row[0]["aligned"] and abs(row[0]["axis_offset_mm"] - 0.4) < 1e-6
          and abs(min(row[0]["radius_a_mm"], row[0]["radius_b_mm"]) - 2.5) < 1e-6
          and abs(max(row[0]["radius_a_mm"], row[0]["radius_b_mm"]) - 3.0) < 1e-6, str(row))

    # ------------------------------------------------- copy with mates (BUG-1052)
    wb = Bench("a8_tools_copy_mates")
    wplate = wb.part("Part::Box", "WPlate", Length=40, Width=20, Height=10)
    tools = []
    for i, x in enumerate((10, 30)):
        t = wb.part("Part::Cylinder", "WT%d" % i, Radius=3, Height=30)
        t.Placement = FoamApp.Placement(FoamApp.Vector(x, 10, -10), FoamApp.Rotation())
        tools.append(t)
    cut1 = wb.doc.addObject("Part::Cut", "WCut1_" + wb.doc.Name)
    cut1.Base, cut1.Tool = wplate, tools[0]
    cut2 = wb.doc.addObject("Part::Cut", "WCut2_" + wb.doc.Name)
    cut2.Base, cut2.Tool = cut1, tools[1]
    wpin = wb.part("Part::Cylinder", "WPin", Radius=3, Height=30)
    wb.doc.recompute()
    lp = wb.link(cut2, "WP", ground=True)
    wb.link(wpin, "WPinL", at=(10.5, 9, -5))

    def hole(link, x):
        return next(i for i, f in enumerate(shape_of(link).Faces, 1)
                    if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Center.x - x) < 1e-6)

    pin_face = next(i for i, f in enumerate(wpin.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
    m = wb.mate("WP.Face%d" % hole(lp, 10), "WPinL.Face%d" % pin_face, mate_type="Concentric")
    original_joint = wb.payload(m, "assembly_operation")["joints"][0]
    dup = wb.execute("CAD.ASSEMBLY.DUPLICATE", assembly=wb.assembly, target="WPinL", with_joints=True,
                     joint_references={original_joint: "WP.Face%d" % hole(lp, 30)})
    info = wb.payload(dup, "assembly_operation") if dup.succeeded else {}
    copy = wb.doc.getObject(info.get("link", "")) if info else None
    got = (com(copy).x, com(copy).y) if copy is not None else None
    orig = com(wb.doc.getObject("WPinL"))
    check("copy with mates: the copied Concentric mate is retargeted to the second hole (x = 30)",
          dup.succeeded and len(info.get("joints", [])) == 1 and got is not None
          and abs(got[0] - 30) < 1e-6 and abs(got[1] - 10) < 1e-6
          and abs(orig.x - 10) < 1e-6 and abs(orig.y - 10) < 1e-6,
          "%s copy=%s original=(%.6f, %.6f) joints=%s" % (getattr(dup, "message", ""), got, orig.x, orig.y,
                                                          info.get("joints")))
    dup2 = wb.execute("CAD.ASSEMBLY.DUPLICATE", assembly=wb.assembly, target="WPinL", with_joints=True)
    info2 = wb.payload(dup2, "assembly_operation") if dup2.succeeded else {}
    copy2 = wb.doc.getObject(info2.get("link", "")) if info2 else None
    got2 = (com(copy2).x, com(copy2).y) if copy2 is not None else None
    check("copy with mates: without joint_references the copied mate keeps the first hole",
          dup2.succeeded and got2 is not None and abs(got2[0] - 10) < 1e-6 and abs(got2[1] - 10) < 1e-6,
          "%s %s" % (getattr(dup2, "message", ""), got2))
    bad = wb.execute("CAD.ASSEMBLY.DUPLICATE", assembly=wb.assembly, target="WPinL", with_joints=True,
                     joint_references={"NoSuchJoint": "WP.Face1"})
    check("copy with mates: a joint_references name that is not a copied joint is refused",
          not bad.succeeded and "not a joint" in (bad.message or ""), bad.message)

    # ---------------------------------------------------------------- patterns
    pb = Bench("a8_tools_patterns")
    seedsrc = build_asym(pb, "SeedDef")
    seed = pb.link(seedsrc, "Seed", at=(30, 5, 0), ground=True, rotate_z=30)
    com0 = com(seed)
    made = pb.run("CAD.ASSEMBLY.PATTERN", assembly=pb.assembly, kind="linear", target="Seed",
                  direction="X", spacing=mm(40), count=3)
    names = [e.identifier for e in made.created]
    moved = [com(pb.doc.getObject(n)) for n in names]
    check("linear pattern: count 3 gives 2 new instances 40 mm apart",
          len(names) == 2 and abs(moved[0].x - com0.x - 40) < 1e-6 and
          abs(moved[1].x - com0.x - 80) < 1e-6 and abs(moved[1].y - com0.y) < 1e-6, str(names))
    check("linear pattern: instances share the definition (links, not copies)",
          all(pb.doc.getObject(n).LinkedObject == seedsrc for n in names))
    pc = Bench("a8_tools_patterns_c")
    s2 = build_asym(pc, "SeedDef")
    seed2 = pc.link(s2, "Seed", at=(30, 0, 0), ground=True)
    com2 = com(seed2)
    made = pc.run("CAD.ASSEMBLY.PATTERN", assembly=pc.assembly, kind="circular", target="Seed",
                  axis="Z", center=[mm(0), mm(0), mm(0)], count=4)
    got = [com(pc.doc.getObject(e.identifier)) for e in made.created]
    want = [FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), a)).multVec(com2)
            for a in (90, 180, 270)]
    check("circular pattern: 4 instances at 90 degree steps about Z",
          len(got) == 3 and all((g - w).Length < 1e-6 for g, w in zip(got, want)),
          str([(g - w).Length for g, w in zip(got, want)]))
    pm = Bench("a8_tools_patterns_m")
    s3 = build_asym(pm, "SeedDef")
    seed3 = pm.link(s3, "Seed", at=(30, 3, 2), ground=True, rotate_z=30)
    com3 = com(seed3)
    made = pm.run("CAD.ASSEMBLY.PATTERN", assembly=pm.assembly, kind="mirror", target="Seed",
                  plane="YZ", offset=mm(5))
    mirror = pm.doc.getObject(made.created[0].identifier)
    cm = com(mirror)
    want = FoamApp.Vector(2 * 5 - com3.x, com3.y, com3.z)
    check("mirror pattern: centre of mass is reflected through the plane x=5",
          (cm - want).Length < 1e-6, f"got={tuple(cm)} want={tuple(want)}")
    check("mirror pattern: the mirrored link keeps its volume and is valid",
          abs(shape_of(seed3).Volume - shape_of(mirror).Volume) < 1e-6 and shape_of(mirror).isValid())
    p0, p1 = hole_centre(seed3), hole_centre(mirror)
    check("mirror pattern: the hole lands on the reflected position",
          (p1 - FoamApp.Vector(2 * 5 - p0.x, p0.y, p0.z)).Length < 1e-6,
          f"{tuple(p1)} vs {(2 * 5 - p0.x, p0.y, p0.z)}")
    # BUG-883: a sub-assembly mirrors as one rigid link to its definition
    sub_m = pm.run("CAD.ASSEMBLY.CREATE", name="SubM").created[0].identifier
    for name, at in (("SM1", (40, 0, 0)), ("SM2", (40, 20, 0))):
        made = pm.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=sub_m, source=s3.Name, name=name)
        pm.doc.getObject(made.created[0].identifier).Placement = FoamApp.Placement(
            FoamApp.Vector(*at), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 20))
    pm.doc.recompute()
    sub_link = pm.doc.getObject(pm.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=pm.assembly, source=sub_m,
                                       name="SubMLink").created[0].identifier)
    sub_link.Placement = FoamApp.Placement(FoamApp.Vector(3, 4, 1), FoamApp.Rotation())
    pm.doc.recompute()
    before = com(sub_link)
    result = pm.execute("CAD.ASSEMBLY.PATTERN", assembly=pm.assembly, kind="mirror",
                        target=sub_link.Name, plane="YZ", offset=mm(-10))
    check("mirror pattern: a sub-assembly is mirrored (no longer refused)", result.succeeded,
          result.message)
    if result.succeeded:
        sub_mirror = pm.doc.getObject(result.created[0].identifier)
        cmm = com(sub_mirror)
        wantm = FoamApp.Vector(2 * -10 - before.x, before.y, before.z)
        check("mirror pattern: the sub-assembly copy is reflected through x=-10 and keeps volume",
              (cmm - wantm).Length < 1e-6 and
              abs(shape_of(sub_mirror).Volume - shape_of(sub_link).Volume) < 1e-6 and
              shape_of(sub_mirror).isValid() and sub_mirror.TypeId == "App::Link" and
              pm.payload(result).get("rigid_mirrors") == [sub_mirror.Name],
              f"got={tuple(cmm)} want={tuple(wantm)} type={sub_mirror.TypeId}")

    # ----------------------------------------------------------------- replace
    rb = Bench("a8_tools_replace")
    a_src = rb.part("Part::Box", "Abox", Length=10, Width=10, Height=10)
    b_src = rb.part("Part::Box", "Bbox", Length=10, Width=10, Height=10)
    wide = rb.part("Part::Box", "Wide", Length=14, Width=12, Height=10)
    tube = rb.part("Part::Cylinder", "Tube", Radius=4, Height=10)
    ra = rb.link(a_src, "RA", ground=True)
    rbk = rb.link(b_src, "RB", at=(40, 0, 0))
    rb.mate("RA.Face2", "RB.Face1")
    rep = rb.payload(rb.run("CAD.ASSEMBLY.REPLACE", assembly=rb.assembly, target="RB",
                            source=wide.Name), "assembly_operation")
    gap = world(rbk, "Face1").CenterOfMass.x - world(ra, "Face2").CenterOfMass.x
    check("replace: a wider part keeps the mate (face still touches, nothing unmapped)",
          rbk.LinkedObject == wide and not rep["unmapped"] and abs(gap) < 1e-6 and
          len(rep["kept"]) + len(rep["remapped"]) >= 1, f"gap={gap:.3g} {rep['kept']} {rep['remapped']}")
    result = rb.execute("CAD.ASSEMBLY.REPLACE", assembly=rb.assembly, target="RB", source=tube.Name,
                        unmapped="refuse")
    check("replace: unmapped=refuse refuses and leaves the definition",
          (not result.succeeded) and rbk.LinkedObject == wide, result.message)
    rep = rb.payload(rb.run("CAD.ASSEMBLY.REPLACE", assembly=rb.assembly, target="RB", source=tube.Name),
                     "assembly_operation")
    joints = [o for o in rb.doc.Objects if getattr(o, "JointType", None) is not None]
    check("replace: unmapped joint is reported and suppressed (default)",
          rbk.LinkedObject == tube and len(rep["unmapped"]) >= 1 and
          all(getattr(j, "Suppressed", False) for j in joints), str(rep["unmapped"]))

    # --------------------------------------------------------------------- BOM
    bb = Bench("a8_tools_bom")
    bolt = bb.part("Part::Box", "Bolt", Length=2, Width=2, Height=10)
    nut = bb.part("Part::Box", "Nut", Length=4, Width=4, Height=2)
    sub = bb.run("CAD.ASSEMBLY.CREATE", name="Clamp").created[0].identifier
    for name in ("N1", "N2"):
        bb.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=sub, source=nut.Name, name=name)
    bb.link(bolt, "Bolt1", ground=True)
    bb.link(bolt, "Bolt2", at=(20, 0, 0))
    for name in ("ClampA", "ClampB"):
        bb.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=bb.assembly, source=sub, name=name)
    indented = bb.payload(bb.run("CAD.ASSEMBLY.BOM", assembly=bb.assembly, mode="indented"),
                          "assembly_operation")
    rows = {r["item"]: r for r in indented["rows"]}
    check("BOM indented: bolts x2, clamp sub-assembly x2 with nuts below it",
          rows["1"]["quantity"] == 2 and rows["2"]["type"] == "assembly" and rows["2"]["quantity"] == 2
          and rows["2.1"]["level"] == 2 and rows["2.1"]["total_quantity"] == 4,
          str([(r["item"], r["source_label"], r["quantity"], r["total_quantity"])
               for r in indented["rows"]]))
    flat = bb.payload(bb.run("CAD.ASSEMBLY.BOM", assembly=bb.assembly, mode="flat"),
                      "assembly_operation")
    totals = {r["source_label"].split("_")[0]: r["total_quantity"] for r in flat["rows"]}
    check("BOM flat: totals by definition (Bolt 2, Nut 4)", totals == {"Bolt": 2, "Nut": 4}, str(totals))
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "bom.csv")
        bb.run("CAD.ASSEMBLY.BOM", assembly=bb.assembly, mode="indented", path=path)
        with open(path, newline="", encoding="utf-8") as handle:
            table = list(csv.DictReader(handle))
        check("BOM csv written with item/level/quantity columns", len(table) == len(indented["rows"])
              and {"item", "level", "quantity", "total_quantity"} <= set(table[0]))
        result = bb.execute("CAD.ASSEMBLY.BOM", assembly=bb.assembly, path=path)
        check("BOM refuses to overwrite without overwrite=true", not result.succeeded, result.message)

    rigid_link = bb.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=bb.assembly, source=sub, name="ClampRigid",
                        rigid=True).created[0].identifier
    flex_link = bb.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=bb.assembly, source=sub, name="ClampFlex",
                       rigid=False).created[0].identifier
    check("insert: rigid=True makes the sub-assembly link rigid, rigid=False flexible",
          bb.doc.getObject(rigid_link).Rigid is True and bb.doc.getObject(flex_link).Rigid is False,
          str((bb.doc.getObject(rigid_link).Rigid, bb.doc.getObject(flex_link).Rigid)))
    solved = bb.run("CAD.ASSEMBLY.SOLVE", assembly=bb.assembly)
    check("insert: the assembly still solves with a rigid and a flexible sub-assembly", solved.succeeded)

    # ----------------------------------------------------- explode steps / lines
    eb = Bench("a8_tools_explode")
    ebox = eb.part("Part::Box", "E", Length=10, Width=10, Height=10)
    eb.link(ebox, "E1", ground=True)
    e2 = eb.link(ebox, "E2", at=(0, 0, 10))
    e3 = eb.link(ebox, "E3", at=(0, 0, 20))
    eb.run("CAD.ASSEMBLY.EXPLODE", assembly=eb.assembly, name="Out", moves=[
        {"objects": ["E2"], "offset": [mm(0), mm(0), mm(30)]},
        {"objects": ["E3"], "offset": [mm(40), mm(0), mm(60)]}])
    z0 = (e2.Placement.Base.z, e3.Placement.Base.z)
    eb.run("CAD.ASSEMBLY.EXPLODE.STEP", assembly=eb.assembly, name="Out", progress=0.5)
    check("explode step 1 of 2: E2 moved, E3 still home", abs(e2.Placement.Base.z - 40) < 1e-6 and
          abs(e3.Placement.Base.z - 20) < 1e-6, f"E2z={e2.Placement.Base.z} E3z={e3.Placement.Base.z}")
    eb.run("CAD.ASSEMBLY.EXPLODE.STEP", assembly=eb.assembly, name="Out", progress=0.75)
    check("explode progress 0.75: E3 half way through its step",
          abs(e3.Placement.Base.z - 50) < 1e-6 and abs(e3.Placement.Base.x - 20) < 1e-6,
          f"E3={tuple(e3.Placement.Base)}")
    eb.run("CAD.ASSEMBLY.EXPLODE.STEP", assembly=eb.assembly, name="Out", step=2)
    check("explode step 2 of 2: fully exploded", abs(e3.Placement.Base.z - 80) < 1e-6 and
          abs(e3.Placement.Base.x - 40) < 1e-6, f"E3={tuple(e3.Placement.Base)}")
    lines = eb.payload(eb.run("CAD.ASSEMBLY.EXPLODE.LINES", assembly=eb.assembly, name="Out"),
                       "assembly_operation")
    line_objs = [eb.doc.getObject(n) for n in lines["created"]]
    ends = sorted(round(o.Shape.Vertexes[-1].Z + o.Placement.Base.z, 3) for o in line_objs)
    check("explode lines: one trail per moved member, ending at the exploded centre",
          len(line_objs) == 2 and ends == [45.0, 85.0], str(ends))
    again = eb.payload(eb.run("CAD.ASSEMBLY.EXPLODE.LINES", assembly=eb.assembly, name="Out"),
                       "assembly_operation")
    group = [o for o in eb.doc.Objects if o.Name == "ExplodeLines_Out"]
    check("explode lines: re-running replaces the lines (no duplicates)",
          len(group) == 1 and len(group[0].Group) == 2 and again["cleared"] >= 1)
    eb.run("CAD.ASSEMBLY.EXPLODE.LINES", assembly=eb.assembly, name="Out", clear=True)
    check("explode lines: clear removes them", not [o for o in eb.doc.Objects
                                                      if o.Name.startswith("ExplodeLine")])
    eb.run("CAD.ASSEMBLY.EXPLODE.STEP", assembly=eb.assembly, name="Out", step=0)
    check("explode step 0 returns to the assembled pose",
          (e2.Placement.Base.z, e3.Placement.Base.z) == z0 and e3.Placement.Base.x == 0.0,
          f"{e2.Placement.Base.z} {e3.Placement.Base.z}")
    result = eb.execute("CAD.ASSEMBLY.EXPLODE.STEP", assembly=eb.assembly, name="Out", step=9)
    check("explode step beyond the last is refused with the range", (not result.succeeded) and
          "0..2" in (result.message or ""), result.message)

    # ----------------------------------------------------------------- motion
    mb = Bench("a8_tools_motion")
    base = mb.part("Part::Cylinder", "Pin", Radius=5, Height=20)
    arm = mb.part("Part::Box", "Arm", Length=40, Width=6, Height=6)
    mb.link(base, "Pin", ground=True)
    mb.link(arm, "Arm", at=(0, 0, 25))
    jn = mb.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=mb.assembly, joint_type="Revolute",
                reference1="Pin.Face1", reference2="Arm.Face5").created[0].identifier
    mb.run("CAD.ASSEMBLY.MOTION.CREATE", assembly=mb.assembly, joint=jn, motion_type="Angular",
           formula="1.5707963267948966*time", start=0, end=1, step=0.25)
    run = mb.payload(mb.run("CAD.ASSEMBLY.MOTION.RUN", assembly=mb.assembly), "assembly_operation")
    samples = run["samples"]
    angles = [s["angle_deg"] for s in samples]
    check("motion: one sample per simulated time (5 times; the pre-simulation frame 0 is "
          "initial_pose, not a sample)",
          run["frames"] == 6 and len(samples) == 5 and samples[0]["frame"] == 1 and
          samples[0]["time"] == 0.0 and run.get("initial_pose", {}).get("frame") == 0,
          f"frames={run['frames']} samples={[(s['frame'], s['time']) for s in samples]}")
    check("motion: driven angle reaches 90 degrees at t=1 and rises monotonically",
          abs(abs(angles[-1]) - 90.0) < 1.0 and all(abs(angles[i + 1]) >= abs(angles[i]) - 1e-6
                                                    for i in range(len(angles) - 1)),
          str([round(a, 2) for a in angles]))
    result = mb.execute("CAD.ASSEMBLY.MOTION.CREATE", assembly=mb.assembly, joint=jn,
                        motion_type="Linear", formula="time")
    check("motion: Linear on a Revolute joint is refused with the joint type",
          (not result.succeeded) and "Revolute" in (result.message or ""), result.message)
    spin = mb.run("CAD.ASSEMBLY.MOTION.CREATE", assembly=mb.assembly, joint=jn, motion_type="Angular",
                  name="Spin").created[0].identifier
    made = mb.doc.getObject(spin)
    check("motion: name= names the motion object and its label (PLAN-024 BUG-2995)",
          made is not None and made.Label == "Spin" and made.Formula == "(90*time)*pi/180",
          f"{spin}: {made.Label if made else None!r} {made.Formula if made else None!r}")

    print(f"[SUMMARY] {sum(results)} pass, {len(results) - sum(results)} fail")
    return 0 if all(results) else 1


try:
    _code = main()
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    print(f"[FAIL] exception: {exc}")
    _code = 1
print("TOOLS_NATIVE_DONE", _code)
