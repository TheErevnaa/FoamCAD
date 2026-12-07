# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP/IGES length units and the export coordinate system (BUG-1070, BUG-1071).

Drives the facade, headless:

  1. ``unit`` on DOC.EXPORT.STEP / IGES writes the file in that unit, converted: the file's
     own text declares the unit and holds coordinates in it (read without OCCT), and the file
     reads back at the model's size. OCCT's STEP writer only relabels, so a stock write of a
     10 mm box in metres reads back 10 m (shown first, as the defect).
  2. A stock STEP "Unit" preference of metres no longer relabels FoamCAD's default mm export.
  3. ``frame`` writes STEP, IGES, BREP and glTF relative to a coordinate system.
  4. Link instances in a part, written in metres, come back as two solids of the right volume.
  5. glTF ``up_axis``: Y (the convention, as before) or Z under one root node turned back.
  6. Bad values are refused.

Run:  python Distribution/run_checks.py --filter export_units_frame
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Import  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.publish.handlers import step_writer_converts  # noqa: E402
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def session(name: str):
    doc = FoamApp.newDocument(name)
    graph = RevisionGraph(root_actor="user")
    f = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
               journal=OperationJournal(), document=doc)
    register_cad(f)
    register_publish(f)

    def run(command_id, **params):
        _n[0] += 1
        return f.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                 expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
                                 idempotency_key=f"unitsframe-{_n[0]}", params=params))

    return doc, run


def receipt(path):
    with open(path + ".json", encoding="utf-8") as handle:
        return json.load(handle)


def step_points(path) -> list:
    """Every CARTESIAN_POINT's coordinates, read from the text."""
    with open(path, encoding="latin-1") as handle:
        text = handle.read()
    return [tuple(float(v) for v in m.group(1).split(","))
            for m in re.finditer(r"CARTESIAN_POINT\('[^']*',\(([^)]*)\)\)", text)]


def close(a, b, tol=1e-6):
    return abs(a - b) <= tol * max(1.0, abs(b))


def units_section(out):
    print("\n[1] STEP/IGES units are converted")
    doc, run = session("unitsframe1")
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 10, 20, 30
    box.Label = "Block"
    doc.recompute()

    stock = os.path.join(out, "stock_m.step")
    Part.setStaticValue("write.step.unit", "M")
    Import.export([box], stock, legacy=False)
    Part.setStaticValue("write.step.unit", "MM")
    # OCCT 7 relabels the mm numbers as metres (reads back 1000x); OCCT 8 converts them itself.
    check("stock STEP writer %s" % ("converts mm numbers into metres (OCCT 8)" if step_writer_converts()
                                    else "relabels mm numbers as metres (reads back 1000x)"),
          close(Part.read(stock).BoundBox.ZLength, 30.0 if step_writer_converts() else 30000.0),
          "%.6g mm" % Part.read(stock).BoundBox.ZLength)

    for unit, per_mm in (("M", 1000.0), ("CM", 10.0), ("INCH", 25.4), ("FT", 304.8)):
        path = os.path.join(out, "box_%s.step" % unit.lower())
        r = run("DOC.EXPORT.STEP", path=path, unit=unit)
        check(f"STEP {unit}: exported", r.succeeded, r.message[:300])
        if not r.succeeded:
            continue
        rec = receipt(path)
        z_max = max(p[2] for p in step_points(path))
        check(f"STEP {unit}: the file's own coordinates are in {unit} (z max {z_max:.6g})",
              close(z_max, 30.0 / per_mm), "expected %.6g" % (30.0 / per_mm))
        back = Part.read(path).BoundBox
        check(f"STEP {unit}: reads back at the model's size",
              close(back.XLength, 10.0) and close(back.ZLength, 30.0), "%.6g x %.6g mm" % (back.XLength, back.ZLength))
        check(f"STEP {unit}: receipt records the unit, its label and the area check",
              rec.get("unit") == unit and rec.get("units") == unit.lower() and rec.get("unit_label") in (unit, "FOOT")
              and close(rec.get("unit_area_ratio") or 0, 1.0), str({k: rec.get(k) for k in ("unit", "units", "unit_label", "unit_area_ratio")}))
        check(f"STEP {unit}: body name kept", "'Block'" in open(path, encoding="latin-1").read())
    check("no export scratch document is left",
          not any(d.startswith("FoamCADExportFrame") for d in FoamApp.listDocuments()), str(list(FoamApp.listDocuments())))

    for unit in ("INCH", "M"):
        path = os.path.join(out, "box_%s.igs" % unit.lower())
        r = run("DOC.EXPORT.IGES", path=path, unit=unit)
        check(f"IGES {unit}: exported", r.succeeded, r.message[:300])
        if r.succeeded:
            rec = receipt(path)
            back = Part.read(path).BoundBox
            check(f"IGES {unit}: declared {rec.get('unit_label')} and reads back at the model's size",
                  rec.get("unit_label") == unit and close(back.ZLength, 30.0, 1e-6), "%.9g mm" % back.ZLength)

    print("\n[2] a stock metre preference does not relabel the default export")
    grp = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part/STEP")
    saved = grp.GetInt("Unit", 0)
    grp.SetInt("Unit", 1)
    Part.setStaticValue("write.step.unit", "M")
    try:
        path = os.path.join(out, "box_default.step")
        r = run("DOC.EXPORT.STEP", path=path)
        check("default export under a metre preference: exported", r.succeeded, r.message[:300])
        text = open(path, encoding="latin-1").read() if r.succeeded else ""
        check("default export is labelled mm and reads back 30 mm",
              ".MILLI." in text and close(Part.read(path).BoundBox.ZLength, 30.0) if text else False)
        check("the stock preference's static is restored afterwards",
              Part.exportUnits()["write.step.unit"] == "M", str(Part.exportUnits()))
    finally:
        grp.SetInt("Unit", saved)
        Part.setStaticValue("write.step.unit", "MM")

    print("\n[6] bad values are refused")
    r = run("DOC.EXPORT.STEP", path=os.path.join(out, "bad.step"), unit="furlong")
    check("an unknown unit is refused", not r.succeeded, r.message[:200])
    r = run("DOC.EXPORT.BREP", path=os.path.join(out, "bad.brep"), unit="M")
    check("unit on BREP (unitless) is refused", not r.succeeded, r.message[:200])
    r = run("DOC.EXPORT.STEP", path=os.path.join(out, "bad2.step"), frame="Nowhere")
    check("a frame that does not exist is refused", not r.succeeded, r.message[:200])
    FoamApp.closeDocument(doc.Name)


def frame_section(out):
    print("\n[3] the coordinate system choice")
    doc, run = session("unitsframe3")
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 10, 20, 30
    lcs = doc.addObject("Part::LocalCoordinateSystem", "LCS")
    lcs.Placement = FoamApp.Placement(V(100, 0, 0), FoamApp.Rotation(V(0, 0, 1), 90))
    doc.recompute()
    expected = box.Shape.copy()
    expected.transformShape(lcs.Placement.inverse().toMatrix())
    want = expected.BoundBox
    for op, ext in (("DOC.EXPORT.STEP", "step"), ("DOC.EXPORT.IGES", "igs"), ("DOC.EXPORT.BREP", "brep")):
        path = os.path.join(out, "framed.%s" % ext)
        r = run(op, path=path, objects=["Box"], frame="LCS")
        check(f"{ext}: exported in frame LCS", r.succeeded, r.message[:300])
        if not r.succeeded:
            continue
        got = Part.read(path).BoundBox
        check(f"{ext}: coordinates are relative to LCS (box at x -100 turned 90 deg)",
              all(abs(a - b) < 1e-6 for a, b in zip((got.XMin, got.YMin, got.ZMin, got.XMax, got.YMax, got.ZMax),
                                                     (want.XMin, want.YMin, want.ZMin, want.XMax, want.YMax, want.ZMax))),
              "got %s want %s" % (got, want))
        check(f"{ext}: receipt names the frame", receipt(path).get("frame", {}).get("object") == "LCS")
    path = os.path.join(out, "framed_m.step")
    r = run("DOC.EXPORT.STEP", path=path, objects=["Box"], frame="LCS", unit="M")
    got = Part.read(path).BoundBox if r.succeeded else None
    check("STEP: frame and unit together", r.succeeded and abs(got.XMin - want.XMin) < 1e-6 and abs(got.YMax - want.YMax) < 1e-6,
          r.message[:200] if not r.succeeded else str(got))

    print("\n[4] link instances written in metres")
    part = doc.addObject("App::Part", "Assy")
    leaf = doc.addObject("Part::Box", "Leaf")
    leaf.Length = leaf.Width = leaf.Height = 5
    part.addObject(leaf)
    leaf.Visibility = False
    for i, x in enumerate((50.0, 80.0)):
        link = doc.addObject("App::Link", "Inst%d" % i)
        link.LinkedObject = leaf
        link.Placement = FoamApp.Placement(V(x, 0, 0), FoamApp.Rotation())
        link.Label = "Fastener%d" % i
        part.addObject(link)
    part.Placement = FoamApp.Placement(V(0, 0, 200), FoamApp.Rotation())
    doc.recompute()
    path = os.path.join(out, "assy_m.step")
    r = run("DOC.EXPORT.STEP", path=path, objects=["Inst0", "Inst1"], unit="M")
    check("links: exported in metres", r.succeeded, r.message[:300])
    if r.succeeded:
        shape = Part.read(path)
        solids = sorted(round(s.BoundBox.XMin, 6) for s in shape.Solids)
        check("links: two solids of 125 mm3 at x 50 and 80, z 200 (part placement kept)",
              len(shape.Solids) == 2 and all(close(s.Volume, 125.0) for s in shape.Solids) and solids == [50.0, 80.0]
              and close(shape.BoundBox.ZMin, 200.0), "%s z %.6g" % (solids, shape.BoundBox.ZMin))
        text = open(path, encoding="latin-1").read()
        check("links: the instance labels are the product names", "'Fastener0'" in text and "'Fastener1'" in text)

    print("\n[5] glTF up axis")
    for up in ("Y", "Z"):
        path = os.path.join(out, "up_%s.gltf" % up.lower())
        r = run("DOC.EXPORT.GLTF", path=path, objects=["Box"], up_axis=up)
        check(f"glTF up {up}: exported", r.succeeded, r.message[:300])
        if not r.succeeded:
            continue
        gltf = json.load(open(path, encoding="utf-8"))
        roots = [gltf["nodes"][i] for i in gltf["scenes"][0]["nodes"]]
        turned = [n for n in roots if n.get("name") == "FoamCAD Z up"]
        check(f"glTF up {up}: {'one root turned +90 deg about X' if up == 'Z' else 'no extra root node'}",
              (len(turned) == 1 and abs(turned[0]["rotation"][0] - 0.5 ** 0.5) < 1e-9) if up == "Z" else not turned,
              str(roots)[:200])
        check(f"glTF up {up}: receipt records it", receipt(path).get("up_axis") == up)
    FoamApp.closeDocument(doc.Name)


def placed_alone_section(out):
    """BUG-1180: one placed body exported alone keeps its placement (ExportOCAF2 dropped it for a lone shape)."""
    print("\n[7] a lone placed body")
    doc, run = session("LoneBody")
    body = doc.addObject("Part::Feature", "Lone")
    body.Shape = Part.makeBox(30, 20, 10)
    body.Placement = FoamApp.Placement(V(7, 0, 0), FoamApp.Rotation(V(0, 0, 1), 90))
    doc.recompute()
    want = body.Shape.BoundBox
    for ext in ("step", "iges", "glb"):
        path = os.path.join(out, "lone." + ext)
        op = {"step": "DOC.EXPORT.STEP", "iges": "DOC.EXPORT.IGES", "glb": "DOC.EXPORT.GLTF"}[ext]
        extra = {"verify_roundtrip": True} if ext == "step" else {}
        r = run(op, path=path, objects=["Lone"], **extra)
        check(f"lone {ext}: exported", r.succeeded, r.message[:300])
        if not r.succeeded or ext == "glb":
            continue
        got = Part.read(path).BoundBox
        check(f"lone {ext}: read back where the body is ({got.XMin:.6g}..{got.XMax:.6g}, {got.YMin:.6g}..{got.YMax:.6g})",
              all(close(getattr(got, k), getattr(want, k)) for k in ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax")),
              str(want))
        if ext == "step":
            verdict = receipt(path).get("roundtrip", {})
            check("lone step: the round-trip verdict is clean", verdict.get("ok") is True and not verdict.get("mismatches"),
                  json.dumps(verdict)[:300])
            check("lone step: the product keeps the body's label", "'Lone'" in open(path, encoding="latin-1").read())
    FoamApp.closeDocument(doc.Name)


def main() -> int:
    out = tempfile.mkdtemp(prefix="foamcad-units-frame-")
    units_section(out)
    frame_section(out)
    placed_alone_section(out)
    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
