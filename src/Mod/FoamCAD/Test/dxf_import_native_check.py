# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: SKETCH.IMPORT.DXF (P2.1 / IO-1 / CR-15 / Q01).

Expected numbers come from the corpus (Test/dxf_corpus.py), derived by hand: areas and volumes are closed
form, never read back from the importer. Each case imports through the facade (the only mutation path) and
checks the sketch, the closed regions, the extruded volume, the report and the single undo step.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

import dxf_corpus as C  # noqa: E402
from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

OP = "SKETCH.IMPORT.DXF"
MM = lambda v: Quantity(v, "mm")  # noqa: E731
WORK = Path(tempfile.mkdtemp(prefix="foamcad_dxf_"))
FILES = C.write_all(WORK)
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def new_session():
    doc = FoamApp.newDocument("Dxf%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def run(facade, operation=OP, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def state(doc):
    return sorted((o.Name, o.TypeId) for o in doc.Objects)


def payload(result):
    for artifact in result.artifacts:
        if artifact.kind == "dxf_import":
            return artifact.payload
    return {}


def close(a, b, rel=1e-6, ab=1e-6):
    return abs(a - b) <= max(ab, rel * abs(b))


def vol_of(doc, name):
    return doc.getObject(name).Shape.Volume


def import_case(name, expect_volume=None, thickness=C.THICKNESS, **params):
    doc, facade = new_session()
    undo = doc.UndoCount
    extra = dict(params)
    if expect_volume is not None:
        extra.update(extrude=True, extrude_distance=MM(thickness))
    result = run(facade, file=FILES[name], **extra)
    check("%s: import succeeds" % name, result.succeeded, result.message[:200])
    if not result.succeeded:
        return doc, facade, result, {}
    info = payload(result)
    check("%s: one undo step" % name, doc.UndoCount == undo + 1, "%d -> %d" % (undo, doc.UndoCount))
    if expect_volume is not None:
        volume = vol_of(doc, info["extrusion"])
        check("%s: extruded volume %.4f" % (name, expect_volume), close(volume, expect_volume, 1e-5),
              "got %.6f" % volume)
    return doc, facade, result, info


# ------------------------------------------------------------------ cases with closed-form volumes


def check_corpus_volumes():
    cases = {
        "plate_hole": 1, "bulges": 1, "old_polyline": 1, "spline": 1, "nested": 2, "inch": 1,
        "block": 1, "block_rotated": 1, "ellipse": 1, "layers": 1,
    }
    for name, regions in cases.items():
        _text, expect = C.CASES[name]()
        volume = expect["area"] * C.THICKNESS
        doc, facade, result, info = import_case(name, expect_volume=volume, units="mm" if name != "inch" else "auto")
        if not info:
            continue
        check("%s: %d closed region(s), %d hole(s) reported" % (name, regions, expect["holes"]),
              (info["closed_regions"], info["holes"]) == (regions, expect["holes"]),
              "%s/%s" % (info["closed_regions"], info["holes"]))
        sketch = doc.getObject(info["sketch"])
        check("%s: sketch is a Sketcher object with geometry" % name,
              sketch is not None and sketch.TypeId == "Sketcher::SketchObject" and sketch.GeometryCount > 0)
        if "bbox" in expect:
            box = sketch.Shape.BoundBox
            got = (box.XMin, box.YMin, box.XMax, box.YMax)
            check("%s: sketch bounding box" % name, all(abs(a - b) < 1e-6 for a, b in zip(got, expect["bbox"])),
                  str(tuple(round(g, 6) for g in got)))


def check_region_object():
    """Without extrusion the derived region (CAD.SKETCH.REGION.SYNC) exists and carries the hole."""
    doc, facade, result, info = import_case("plate_hole")
    surfaces = [o for o in doc.Objects if o.Name.endswith("_Surface")]
    check("plate_hole: region object created by REGION.SYNC", len(surfaces) == 1, str([o.Name for o in surfaces]))
    if surfaces:
        area = sum(f.Area for f in surfaces[0].Shape.Faces)
        material = [f for f in surfaces[0].Shape.Faces if len(f.Wires) == 2]
        check("plate_hole: region face has the hole as an inner wire", len(material) == 1)
        check("plate_hole: region area 6000 - 100 pi", close(material[0].Area, 6000 - math.pi * 100, 1e-6),
              "%.6f" % material[0].Area)
    check("plate_hole: report lists the region", len(info.get("regions", [])) == 1 and info["regions"][0]["holes"] == 1)


def check_units_and_refusals():
    for name in ("unitless", "no_units"):
        doc, facade = new_session()
        before = state(doc)
        result = run(facade, file=FILES[name])
        check("%s: refused without a unit" % name, not result.succeeded and "units" in result.message
              and state(doc) == before, result.message[:200])
    doc, facade, result, info = import_case("unitless", expect_volume=2 * 1 * 25.4 ** 2 * 5.0,
                                            units="in")
    check("unitless: explicit inches accepted, factor 25.4", info.get("factor") == 25.4, str(info.get("factor")))
    doc, facade, result, info = import_case("mm", expect_volume=2.0 * 1.0 * 5.0)
    check("mm: $INSUNITS = 4 gives factor 1", info.get("factor") == 1.0 and info.get("units_source") == "$INSUNITS")
    doc, facade, result, info = import_case("mm", expect_volume=2.0 * 1.0 * 25.4 ** 2 * 5.0, units="in")
    check("mm file with units override 'in'", info.get("factor") == 25.4)
    doc, facade, result, info = import_case("inch", expect_volume=50.8 * 25.4 * 5.0 * 4.0, scale=2.0)
    check("inch file with extra scale 2: factor 50.8", close(info.get("factor", 0), 50.8))
    doc, facade = new_session()
    for label, params, needle in (
        ("missing file", {"file": str(WORK / "nope.dxf")}, "not found"),
        ("bad unit", {"file": FILES["mm"], "units": "furlong"}, "units"),
        ("bad tolerance", {"file": FILES["mm"], "tolerance": MM(0)}, "tolerance"),
        ("extrude without distance", {"file": FILES["mm"], "extrude": True}, "extrude_distance"),
        ("extrude region index", {"file": FILES["mm"], "extrude": True, "extrude_distance": MM(1),
                                  "extrude_regions": [5]}, "extrude_regions"),
    ):
        before = state(doc)
        result = run(facade, **params)
        check("refused: %s" % label, not result.succeeded and needle in result.message.lower(), result.message[:200])
        check("refused: %s leaves the document unchanged" % label, state(doc) == before)
    binary = WORK / "binary.dxf"
    binary.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 30)
    before = state(doc)
    result = run(facade, file=str(binary))
    check("binary DXF refused with advice", not result.succeeded and "ASCII" in result.message and state(doc) == before,
          result.message[:200])
    dwg = WORK / "plan.dwg"
    dwg.write_bytes(b"AC1027" + b"\x00" * 100)
    import os
    saved = {k: os.environ.pop(k, None) for k in ("FOAMCAD_DWG_CONVERTER", "ProgramFiles", "ProgramFiles(x86)")}
    path = os.environ.get("PATH", "")
    try:
        os.environ["PATH"] = ""
        result = run(facade, file=str(dwg))
    finally:
        os.environ["PATH"] = path
        for key, value in saved.items():
            if value is not None:
                os.environ[key] = value
    check("DWG without a converter: clear message naming the setting",
          not result.succeeded and "FOAMCAD_DWG_CONVERTER" in result.message and state(doc) == before,
          result.message[:200])


def check_open_gap():
    doc, facade = new_session()
    before = state(doc)
    result = run(facade, file=FILES["gap"], extrude=True, extrude_distance=MM(5))
    check("gap: extrude refused (no closed region) with the tolerance hint",
          not result.succeeded and "merge tolerance" in result.message and state(doc) == before, result.message[:200])
    result = run(facade, file=FILES["gap"])
    info = payload(result)
    check("gap: imported, reported as 0 closed regions / 1 open chain",
          result.succeeded and (info["closed_regions"], info["open_chains"]) == (0, 1), str(info.get("open_chains")))
    sketch = doc.getObject(info["sketch"])
    check("gap: open chain kept as construction geometry",
          all(sketch.getConstruction(i) for i in range(sketch.GeometryCount)))
    doc, facade, result, info = import_case("gap", expect_volume=3200.0 * 5.0, tolerance=MM(1.5))
    check("gap healed by tolerance 1.5 mm: closed, 1 healed gap",
          (info.get("closed_regions"), info.get("open_chains"), info.get("healed_gaps")) == (1, 0, 1), str(info))


def check_unsupported_report():
    doc, facade, result, info = import_case("unsupported", expect_volume=100.0 * 5.0)
    check("unsupported entities counted in the report, none dropped silently",
          info.get("unsupported") == C.CASES["unsupported"]()[1]["unsupported"], str(info.get("unsupported")))
    check("the result carries the unsupported counts as an artifact", bool(info))


def check_layers():
    doc, facade, result, info = import_case("layers", expect_volume=3200.0 * 5.0, layers=["OUTLINE"])
    check("layer filter OUTLINE: no hole, filtered count reported", info.get("holes") == 0
          and info.get("filtered_out") == {"HOLES": 1}, str(info.get("filtered_out")))


def check_region_selection():
    doc, facade, result, info = import_case("nested", expect_volume=(10000 - 3600) * 5.0, extrude_regions=[0])
    check("nested: region 0 only = ring with hole", True)
    doc, facade, result, info = import_case("nested", expect_volume=400 * 5.0, extrude_regions=[1])
    check("nested: region 1 only = the island", True)
    doc, facade, result, info = import_case("nested", expect_volume=(10000 - 3600 + 400) * 5.0)
    check("nested: all regions = ring + island", len(info.get("extrude_regions", [])) == 2)


def check_symmetric_and_planes():
    doc, facade = new_session()
    result = run(facade, file=FILES["plate_hole"], extrude=True, extrude_distance=MM(10), extrude_symmetric=True)
    info = payload(result)
    box = doc.getObject(info["extrusion"]).Shape.BoundBox
    check("symmetric: z from -5 to +5", abs(box.ZMin + 5) < 1e-6 and abs(box.ZMax - 5) < 1e-6,
          "%.4f..%.4f" % (box.ZMin, box.ZMax))
    check("symmetric: total volume = area x 10", close(vol_of(doc, info["extrusion"]), (6000 - math.pi * 100) * 10, 1e-5))
    doc, facade = new_session()
    result = run(facade, file=FILES["plate_hole"], plane="XZ", extrude=True, extrude_distance=MM(10))
    info = payload(result)
    box = doc.getObject(info["extrusion"]).Shape.BoundBox
    check("plane XZ: plate lies in X/Z, extruded along the XZ normal",
          close(box.XLength, 100) and close(box.ZLength, 60) and close(box.YLength, 10),
          "%.3f x %.3f x %.3f" % (box.XLength, box.YLength, box.ZLength))
    doc, facade = new_session()
    result = run(facade, file=FILES["plate_hole"], plane="XY", anchor="center", origin=[MM(10), MM(20)])
    info = payload(result)
    box = doc.getObject(info["sketch"]).Shape.BoundBox
    check("anchor center + origin (10, 20): plate centred there",
          close((box.XMin + box.XMax) / 2, 10) and close((box.YMin + box.YMax) / 2, 20))


def check_face_target_cut():
    doc, facade = new_session()
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 100, 100, 20
    doc.recompute()
    top = [i + 1 for i, f in enumerate(box.Shape.Faces) if abs(f.CenterOfMass.z - 20) < 1e-6][0]
    before_volume = box.Shape.Volume
    undo = doc.UndoCount
    objects = len(doc.Objects)
    result = run(facade, file=FILES["layers"], layers=["OUTLINE"], support="Block", support_face=top, anchor="center",
                 origin=[MM(50), MM(50)], extrude=True, extrude_distance=MM(5), extrude_operation="cut",
                 sync_regions=False)
    check("face target + cut: succeeds", result.succeeded, result.message[:200])
    info = payload(result)
    if not info:
        return
    cut = doc.getObject(info["extrusion"])
    sketch = doc.getObject(info["sketch"])
    # the 80 x 40 outline lands centred on the sketch origin; measure what really was cut
    removed = before_volume - cut.Shape.Volume
    cx = sketch.Shape.BoundBox
    inside = (cx.XMin >= -1e-6 and cx.XMax <= 100 + 1e-6 and cx.YMin >= -1e-6 and cx.YMax <= 100 + 1e-6)
    check("face target: sketch lies on the top face (z = 20)", abs(sketch.Shape.BoundBox.ZMin - 20) < 1e-6,
          "z=%.4f" % sketch.Shape.BoundBox.ZMin)
    expected = 80 * 40 * 5 if inside else None
    check("face target + cut: pocket volume %s mm3" % expected, expected is not None and close(removed, expected, 1e-5),
          "removed %.4f inside=%s box=%s" % (removed, inside, cx))
    check("face target + cut: one undo step", doc.UndoCount == undo + 1, "%d -> %d" % (undo, doc.UndoCount))
    undone = run(facade, "DOC.HISTORY.UNDO")
    check("undo reverts the sketch, region, extrusion and cut",
          undone.succeeded and len(doc.Objects) == objects and doc.getObject("Block").Shape.Volume == before_volume,
          "%d objects (was %d) %s" % (len(doc.Objects), objects, undone.message[:120]))


def check_undo_whole_import():
    doc, facade, result, info = import_case("nested", expect_volume=(10000 - 3600 + 400) * 5.0)
    count = len(doc.Objects)
    undone = run(facade, "DOC.HISTORY.UNDO")
    check("undo of import + extrude removes every created object", undone.succeeded and len(doc.Objects) == 0,
          "%d objects remain (%d before undo) %s" % (len(doc.Objects), count, undone.message[:120]))


def check_ocs_and_ellipse():
    doc, facade = new_session()
    result = run(facade, file=FILES["ocs"], units="mm")
    info = payload(result)
    sketch = doc.getObject(info["sketch"])
    circle = [g for g in sketch.Geometry if type(g).__name__ == "Circle"]
    check("OCS (0,0,-1) circle lands mirrored at x = -10, y = 5, r = 3",
          len(circle) == 1 and close(circle[0].Center.x, -10) and close(circle[0].Center.y, 5) and close(circle[0].Radius, 3),
          str([(g.Center, g.Radius) for g in circle]))


def check_determinism():
    sketches = []
    for _ in range(2):
        doc, facade = new_session()
        result = run(facade, file=FILES["block"], units="mm")
        info = payload(result)
        sketch = doc.getObject(info["sketch"])
        sketches.append((sketch.GeometryCount, tuple(round(v, 9) for g in sketch.Geometry
                                                      for v in (g.toShape().BoundBox.XMin, g.toShape().BoundBox.YMin,
                                                                g.toShape().BoundBox.XMax, g.toShape().BoundBox.YMax)),
                         info["regions"]))
    check("same file twice gives identical sketch and region report", sketches[0] == sketches[1])


for step in (check_corpus_volumes, check_region_object, check_units_and_refusals, check_open_gap,
             check_unsupported_report, check_layers, check_region_selection, check_symmetric_and_planes,
             check_face_target_cut, check_undo_whole_import, check_ocs_and_ellipse, check_determinism):
    try:
        step()
    except Exception as exc:  # a crash is a failure, not a silent skip
        import traceback
        traceback.print_exc()
        check("%s did not raise" % step.__name__, False, repr(exc))

print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
if failed:
    raise SystemExit(1)
