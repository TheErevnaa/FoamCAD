# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 N9-26 exchange and reimport journey, headless facade route (Q01, Q13, Q14, Q15 exchange side).

Route for every step here: "headless facade" (DOC.EXPORT.STEP, DOC.IMPORT.STEP, SKETCH.EXPORT.DXF, SKETCH.IMPORT.DXF,
CAD.ASSEMBLY.REPLACE) with files judged by two independent readers in separate processes (see ORACLE.md). The GUI
route is Test/w4_n926_exchange_gui_check.py. No step here counts as a GUI pass.

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh N9-26 checks w4_n926_exchange <name>
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

import w4_n926_lib as L  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.facade import ExecutionMode  # noqa: E402

J = L.Journey("headless")
WORK = L.OUT / ("work-headless-%s" % os.getpid())
WORK.mkdir(parents=True, exist_ok=True)
ROUTE = "headless facade + independent readers"


def mm(v):
    return Quantity(float(v), "mm")


def payload(result, kind):
    for a in result.artifacts:
        if a.kind == kind:
            return a.payload
    return {}


def objs(doc):
    return sorted((o.Name, o.TypeId) for o in doc.Objects)


# --------------------------------------------------------------------------------------------- A STEP export matrix
def part_a():
    step = "A STEP export"
    doc = FoamApp.newDocument("W4N926A")
    facade = L.facade_for(doc)
    L.build_machine(doc, material=True)
    exported = {}
    for unit, verify, schema in (("MM", True, "AP242"), ("INCH", False, "AP242"), ("M", False, "AP242"), ("MM", False, "AP214")):
        label = "%s %s" % (schema, unit)
        path = WORK / ("machine_%s_%s.step" % (schema, unit))
        r = L.execute(facade, "DOC.EXPORT.STEP", path=str(path), unit=unit, schema=schema, overwrite=True,
                      verify_roundtrip=verify)
        J.check(step + " " + label, ROUTE, "DOC.EXPORT.STEP succeeds", r.succeeded, r.message[:200])
        if not r.succeeded:
            continue
        exported[label] = path
        receipt = payload(r, "export")
        if unit != "MM":
            said_all = (" ".join(str(w) for w in r.warnings) + " " + str(receipt)).lower()
            # F-B (BUG-1882): the old assertion could only see the warning wording, so a file that KEPT the tree failed
            # it. Kept = the receipt names the one root assembly and no flatten note; the METADATA lines below read
            # the written file for the products themselves.
            kept = receipt.get("bodies") == ["Machine"] and "assembly_flattened" not in receipt
            J.check(step + " " + label, ROUTE, "a unit other than mm either keeps the assembly tree or tells the user it was flattened (receipt/warnings)",
                    kept or "flatten" in said_all or "assembly tree" in said_all or "not kept" in said_all or "structure" in said_all,
                    "warnings=%s receipt bodies=%s" % (list(r.warnings), receipt.get("bodies")))
        if verify:
            rt = receipt.get("roundtrip", {})
            J.info(step, "AP242 MM verify_roundtrip verdict: ok=%s lossless=%s losses=%s mismatches=%s warnings=%s" % (
                rt.get("ok"), rt.get("lossless"), rt.get("losses"), rt.get("mismatches"), list(r.warnings)))
            J.check(step + " " + label, ROUTE, "export's own round-trip verdict ok (mismatch-free)", rt.get("ok"), str(rt.get("mismatches")))
            said = " ".join(str(w) for w in r.warnings).lower() + " " + str(rt.get("losses", "")).lower()
            carried = [c["name"] for c in (receipt.get("user_properties") or {}).get("carried", [])]
            J.check(step + " " + label, ROUTE, "the plate's custom property Material is carried (receipt user_properties) "
                    "or named as a loss (BUG-1881: it was a loss before H-11)",
                    "Material" in carried or "custom" in said or "material" in said or "property" in said,
                    "carried=%s warnings=%s losses=%s" % (carried, list(r.warnings), rt.get("losses")))
        L.judge_step(J, step + " " + label, ROUTE, path, unit_key=unit, expect_loss_material=(label == "AP242 MM"))
    FoamApp.closeDocument(doc.Name)
    return exported


# --------------------------------------------------------------------------------------------- B import back, re-export
def part_b(exported):
    step = "B STEP reimport"
    src = exported.get("AP242 MM")
    if not src:
        J.check(step, ROUTE, "fixture file from step A exists", False, "step A produced no AP242 MM file")
        return
    doc = FoamApp.newDocument("W4N926B")
    facade = L.facade_for(doc)
    r = L.execute(facade, "DOC.IMPORT.STEP", path=str(src))
    J.check(step, ROUTE, "DOC.IMPORT.STEP succeeds on the exported file", r.succeeded, r.message[:200])
    if not r.succeeded:
        return
    rep = payload(r, "import_report")
    J.check(step, ROUTE, "import mode is structure and file unit mm", rep.get("import_mode") == "structure" and rep.get("file_unit") == "mm",
            "mode=%s unit=%s" % (rep.get("import_mode"), rep.get("file_unit")))
    parts = sorted(o.Label for o in doc.Objects if o.TypeId == "App::Part")
    links = [o for o in doc.Objects if o.TypeId == "App::Link"]
    J.check(step, ROUTE, "assemblies Machine and Fastener, 2 links", {"Machine", "Fastener"} <= set(parts) and len(links) == 2,
            "parts=%s links=%d" % (parts, len(links)))
    plate = next((o for o in doc.Objects if o.Label == "Plate" and o.TypeId.startswith("Part::")), None)
    bolt = next((o for o in doc.Objects if o.Label == "Bolt" and o.TypeId.startswith("Part::")), None)
    J.check(step, ROUTE, "volumes after import: plate %.1f, bolt %.4f" % (L.PLATE_V, L.BOLT_V),
            plate is not None and bolt is not None and L.close(plate.Shape.Volume, L.PLATE_V) and L.close(bolt.Shape.Volume, L.BOLT_V),
            "plate=%s bolt=%s" % (plate.Shape.Volume if plate else None, bolt.Shape.Volume if bolt else None))
    # world centres of the three bolt occurrences, composed from the document's own placements
    coms = L.bolt_world_coms(doc)
    J.check(step, ROUTE, "bolt occurrence centres after import %s" % L.BOLT_COMS,
            all(any(all(abs(x - y) < 1e-3 for x, y in zip(c, w)) for c in coms) for w in L.BOLT_COMS) and len(coms) == 3, "got %s" % coms)
    # re-export from the imported document and compare the two files with the independent readers
    again = WORK / "machine_again.step"
    r2 = L.execute(facade, "DOC.EXPORT.STEP", path=str(again), unit="MM", overwrite=True)
    J.check(step, ROUTE, "re-export of the imported document succeeds", r2.succeeded, r2.message[:200])
    if r2.succeeded:
        t1, o1 = L.read_text("step", src), L.read_occt(src, "first")
        t2, o2 = L.read_text("step", again), L.read_occt(again, "second")
        v1 = sorted(round(s["volume"], 3) for s in o1.get("solids", []))
        v2 = sorted(round(s["volume"], 3) for s in o2.get("solids", []))
        J.check(step, ROUTE, "GEOMETRY re-export: same four volumes as the first file", v1 == v2 and len(v1) == 4, "%s vs %s" % (v1, v2))
        c1 = sorted(tuple(round(c, 2) for c in s["com"]) for s in o1.get("solids", []))
        c2 = sorted(tuple(round(c, 2) for c in s["com"]) for s in o2.get("solids", []))
        J.check(step, ROUTE, "GEOMETRY re-export: same world centres", c1 == c2, "%s vs %s" % (c1, c2))
        J.check(step, ROUTE, "METADATA re-export: same product names", t1.get("products") == t2.get("products"),
                "%s vs %s" % (t1.get("products"), t2.get("products")))
        J.check(step, ROUTE, "METADATA re-export: same colours", t1.get("colours") == t2.get("colours"), "%s vs %s" % (t1.get("colours"), t2.get("colours")))
        J.check(step, ROUTE, "METADATA re-export: face name shank kept", t2.get("has_text", {}).get("shank"))
    FoamApp.closeDocument(doc.Name)

    # C. negative: truncated and garbage files are refused, the document is left alone
    step = "C STEP negative"
    data = Path(src).read_bytes()
    cut = WORK / "truncated.step"
    cut.write_bytes(data[: len(data) // 2])
    junk = WORK / "junk.step"
    junk.write_text("this is not a STEP file\n" * 20, encoding="ascii")
    for label, path in (("truncated", cut), ("garbage", junk)):
        doc = FoamApp.newDocument("W4N926C")
        facade = L.facade_for(doc)
        before = objs(doc)
        try:
            r = L.execute(facade, "DOC.IMPORT.STEP", path=str(path))
            raised = None
        except Exception as exc:  # noqa: BLE001
            r, raised = None, exc
        J.check(step, ROUTE, "%s file: refused, no exception escapes the facade" % label,
                raised is None and r is not None and not r.succeeded, "raised=%r message=%r" % (raised, r.message[:160] if r else None))
        J.check(step, ROUTE, "%s file: document unchanged" % label, objs(doc) == before, "%s -> %s" % (before, objs(doc)))
        if r is not None and not r.succeeded:
            msg = r.message.lower()
            J.check(step, ROUTE, "%s file: message names the file and what to do" % label,
                    path.name.lower() in msg and len(r.message) > 40, r.message[:200])
        FoamApp.closeDocument(doc.Name)


# --------------------------------------------------------------------------------------------- D DXF export and reimport
def part_d():
    step = "D DXF export"
    doc = FoamApp.newDocument("W4N926D")
    facade = L.facade_for(doc)
    plate = L.sketch_plate(doc)
    curves = L.sketch_curves(doc)
    written = {}
    for version, units, ver_tag, ins in (("R12", "mm", "AC1009", 4), ("R2000", "mm", "AC1015", 4), ("R12", "in", "AC1009", 1),
                                         ("R2000", "in", "AC1015", 1)):
        label = "%s %s" % (version, units)
        path = WORK / ("plate_%s_%s.dxf" % (version, units))
        r = L.execute(facade, "SKETCH.EXPORT.DXF", sketch=plate.Name, file=str(path), units=units, version=version,
                      overwrite=True, construction="layer", curve_tolerance=mm(0.01))
        J.check(step + " " + label, ROUTE, "SKETCH.EXPORT.DXF succeeds", r.succeeded, r.message[:200])
        if not r.succeeded:
            continue
        written[label] = path
        d = L.read_text("dxf", path)
        scale = 25.4 if units == "in" else 1.0
        exp = L.expected_plate_dxf(scale)
        J.check(step + " " + label, ROUTE, "independent reader: $ACADVER %s, $INSUNITS %d" % (ver_tag, ins),
                d.get("version") == ver_tag and d.get("insunits") == ins, "got %s/%s" % (d.get("version"), d.get("insunits")))
        J.check(step + " " + label, ROUTE, "independent reader: entities %s (17 total)" % exp["entities"],
                d.get("entities") == exp["entities"] and d.get("total_entities") == 17, "got %s" % d.get("entities"))
        e = d.get("extents") or [None] * 4
        J.check(step + " " + label, ROUTE, "independent reader: extents %s in %s" % ([round(v, 5) for v in exp["extents"]], units),
                e[0] is not None and all(abs(a - b) < 2e-3 / scale for a, b in zip(e, exp["extents"])), "got %s" % e)
    # curve sketch: R12 samples, R2000 writes ELLIPSE and SPLINE
    for version in ("R12", "R2000"):
        path = WORK / ("curves_%s.dxf" % version)
        r = L.execute(facade, "SKETCH.EXPORT.DXF", sketch=curves.Name, file=str(path), units="mm", version=version,
                      overwrite=True, construction="layer", curve_tolerance=mm(0.01))
        J.check(step + " curves " + version, ROUTE, "SKETCH.EXPORT.DXF of ellipse and B-spline succeeds", r.succeeded, r.message[:200])
        if r.succeeded:
            ents = L.read_text("dxf", path).get("entities", {})
            if version == "R2000":
                J.check(step + " curves " + version, ROUTE, "ELLIPSE 1 and SPLINE 1 written exactly", ents.get("ELLIPSE") == 1 and ents.get("SPLINE") == 1, str(ents))
            else:
                J.check(step + " curves " + version, ROUTE, "no ELLIPSE/SPLINE in R12, sampled POLYLINEs instead",
                        not ents.get("ELLIPSE") and not ents.get("SPLINE") and ents.get("POLYLINE", 0) >= 2, str(ents))
    # refusals: existing file without overwrite; unknown unit
    r = L.execute(facade, "SKETCH.EXPORT.DXF", sketch=plate.Name, file=str(written.get("R12 mm", WORK / "plate_R12_mm.dxf")),
                  units="mm", version="R12", overwrite=False, construction="layer", curve_tolerance=mm(0.01))
    J.check(step, ROUTE, "existing file without overwrite is refused with a next action", not r.succeeded and "overwrite" in r.message.lower(), r.message[:200])
    FoamApp.closeDocument(doc.Name)

    # reimport each exported plate: regions, areas, extrusion volume, units
    step = "D DXF reimport"
    for label, path in written.items():
        doc2 = FoamApp.newDocument("W4N926D2")
        f2 = L.facade_for(doc2)
        r = L.execute(f2, "SKETCH.IMPORT.DXF", file=str(path), extrude=True, extrude_distance=mm(5))
        J.check(step + " " + label, ROUTE, "SKETCH.IMPORT.DXF of the exported file succeeds", r.succeeded, r.message[:200])
        if r.succeeded:
            info = payload(r, "dxf_import")
            vol = doc2.getObject(info["extrusion"]).Shape.Volume
            want = (L.RING_AREA + L.ISLAND_AREA) * 5
            J.check(step + " " + label, ROUTE, "2 closed regions, 3 holes, extruded volume %.3f" % want,
                    info.get("closed_regions") == 2 and info.get("holes") == 3 and L.close(vol, want, 2e-5),
                    "regions=%s holes=%s vol=%.4f" % (info.get("closed_regions"), info.get("holes"), vol))
        FoamApp.closeDocument(doc2.Name)
    return written


# --------------------------------------------------------------------------------------------- E version matrix
def part_e():
    step = "E DXF versions"
    area = 6000 - math.pi * 100
    for version in ("AC1009", "AC1015", "AC1018", "AC1021", "AC1024", "AC1027", "AC1032"):
        path = WORK / ("ver_%s.dxf" % version)
        path.write_text(L.plate_dxf_text(version), encoding="ascii")
        doc = FoamApp.newDocument("W4N926E")
        f = L.facade_for(doc)
        r = L.execute(f, "SKETCH.IMPORT.DXF", file=str(path))
        info = payload(r, "dxf_import") if r.succeeded else {}
        regions = info.get("regions") or []
        got_area = regions[0].get("area") if regions and isinstance(regions[0], dict) else None
        J.check(step + " " + version, ROUTE, "import: 1 closed region, 1 hole, area %.3f" % area,
                r.succeeded and info.get("closed_regions") == 1 and info.get("holes") == 1 and (got_area is None or L.close(got_area, area, 1e-4)),
                "%s regions=%s holes=%s area=%s" % (r.message[:100], info.get("closed_regions"), info.get("holes"), got_area))
        FoamApp.closeDocument(doc.Name)
    # unsupported entities are named, geometry unaffected
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import dxf_corpus as C
    text, exp = C.case_unsupported()
    path = WORK / "unsupported.dxf"
    path.write_text(text, encoding="ascii")
    doc = FoamApp.newDocument("W4N926E2")
    f = L.facade_for(doc)
    r = L.execute(f, "SKETCH.IMPORT.DXF", file=str(path))
    info = payload(r, "dxf_import") if r.succeeded else {}
    J.check(step + " unsupported", ROUTE, "TEXT, MTEXT, DIMENSION, HATCH, 3DSOLID, ACAD_PROXY_ENTITY each reported once, 1 region kept",
            r.succeeded and info.get("unsupported") == exp["unsupported"] and info.get("closed_regions") == 1,
            "%s unsupported=%s" % (r.message[:100], info.get("unsupported")))
    FoamApp.closeDocument(doc.Name)


# --------------------------------------------------------------------------------------------- F DWG route
def _clean_env():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("QT_", "PYTHON"))}
    sysroot = env.get("SystemRoot", r"C:\Windows")
    env["PATH"] = os.pathsep.join([os.path.join(sysroot, "System32"), sysroot])
    return env


def part_f(written):
    step = "F DWG route"
    from foamcad.cad import dxf_import
    from foamcad.drawing import export_ext

    converter = dxf_import.find_dwg_converter()
    J.info(step, "converter found by the product's own lookup: %s" % converter)
    J.check(step, "harness", "an ODA File Converter is installed for the external step (needed to MAKE a DWG; the product has none)",
            bool(converter))
    fake = WORK / "fake.dwg"
    fake.write_bytes(b"AC1032" + b"\x00" * 200)
    doc = FoamApp.newDocument("W4N926F")
    f = L.facade_for(doc)
    before = objs(doc)
    r = L.execute(f, "SKETCH.IMPORT.DXF", file=str(fake))
    J.check(step, ROUTE, "product import of a .dwg is refused, document unchanged, message tells the way out",
            not r.succeeded and objs(doc) == before and "dxf" in r.message.lower() and "convert" in r.message.lower(), r.message[:260])
    if not (converter and Path(converter).exists()):
        J.check(step, "harness", "DXF -> DWG -> DXF through ODA (external)", False, "no converter")
        FoamApp.closeDocument(doc.Name)
        return
    for label in ("R12 mm", "R2000 mm"):
        src = written.get(label)
        tag = "F DWG route " + label
        if not src:
            J.check(tag, "harness", "source DXF exists", False)
            continue
        slug = label.replace(" ", "_")
        in_dir, out_dir = WORK / ("dwg_in_" + slug), WORK / ("dwg_out_" + slug)
        for d in (in_dir, out_dir):
            d.mkdir(exist_ok=True)
        shutil.copy(src, in_dir / "plate.dxf")
        cmd = export_ext.converter_command(converter, str(in_dir / "plate.dxf"), str(out_dir / "plate.dwg"))
        J.info(tag, "product-emitted command (run by the harness, not by FoamCAD): %s" % " ".join(cmd))
        proc = subprocess.run(cmd, capture_output=True, text=True, env=_clean_env(), timeout=180, creationflags=0x08000000)
        dwg = out_dir / "plate.dwg"
        err = (out_dir / "plate.dwg.err").read_text(errors="replace")[-300:] if (out_dir / "plate.dwg.err").exists() else ""
        J.check(tag, "harness: external ODA run", "ODA turns the FoamCAD-exported %s DXF into a DWG with the command FoamCAD emits" % label,
                dwg.exists() and dwg.stat().st_size > 0, "rc=%s err=%s" % (proc.returncode, " | ".join(err.splitlines())))
        if not dwg.exists():
            continue
        magic = dwg.read_bytes()[:6]
        J.check(tag, "harness: independent file magic", "DWG header magic is AC10xx", magic.startswith(b"AC10"), "magic=%r" % magic)
        back_in, back_out = WORK / ("dwg_back_in_" + slug), WORK / ("dwg_back_out_" + slug)
        for d in (back_in, back_out):
            d.mkdir(exist_ok=True)
        shutil.copy(dwg, back_in / "plate.dwg")
        proc2 = subprocess.run([converter, str(back_in), str(back_out), "ACAD2018", "DXF", "0", "1", "plate.dwg"],
                               capture_output=True, text=True, env=_clean_env(), timeout=180, creationflags=0x08000000)
        back = back_out / "plate.dxf"
        J.check(tag, "harness: external ODA run", "ODA turns the DWG back into a DXF", back.exists(), "rc=%s" % proc2.returncode)
        if back.exists():
            d = L.read_text("dxf", back)
            J.check(tag, "harness: independent reader on ODA's DXF", "same entity census as the file FoamCAD wrote: LINE 14, CIRCLE 1, ARC 2",
                    all((d.get("entities") or {}).get(k) == v for k, v in (("LINE", 14), ("CIRCLE", 1), ("ARC", 2))), str(d.get("entities")))
            doc3 = FoamApp.newDocument("W4N926F3")
            f3 = L.facade_for(doc3)
            r3 = L.execute(f3, "SKETCH.IMPORT.DXF", file=str(back), extrude=True, extrude_distance=mm(5))
            info = payload(r3, "dxf_import") if r3.succeeded else {}
            vol = doc3.getObject(info["extrusion"]).Shape.Volume if info.get("extrusion") else 0.0
            J.check(tag, ROUTE + " (DXF made by an external converter)", "FoamCAD imports the converter's DXF: 2 regions, volume %.3f" % ((L.RING_AREA + 100) * 5),
                    r3.succeeded and info.get("closed_regions") == 2 and L.close(vol, (L.RING_AREA + 100) * 5, 2e-5),
                    "%s regions=%s vol=%s" % (r3.message[:100], info.get("closed_regions"), vol))
            FoamApp.closeDocument(doc3.Name)
        env_before = os.environ.get("FOAMCAD_DWG_CONVERTER")
        os.environ["FOAMCAD_DWG_CONVERTER"] = converter
        try:
            r4 = L.execute(f, "SKETCH.IMPORT.DXF", file=str(dwg))
        finally:
            if env_before is None:
                os.environ.pop("FOAMCAD_DWG_CONVERTER", None)
            else:
                os.environ["FOAMCAD_DWG_CONVERTER"] = env_before
        J.check(tag, ROUTE, "a real DWG with the converter configured is a refusal that gives the exact command to run (declared route: assisted, not native)",
                not r4.succeeded and "ODAFileConverter" in r4.message and objs(doc) == before, r4.message[:300])
    FoamApp.closeDocument(doc.Name)


# --------------------------------------------------------------------------------------------- G reimport and associations
def part_g():
    step = "G reimport association"
    V, P = FoamApp.Vector, FoamApp.Placement
    doc = FoamApp.newDocument("W4N926G")
    f = L.facade_for(doc)
    for name, size in (("Base", (10, 10, 10)), ("Old", (10, 10, 10))):
        o = doc.addObject("Part::Box", name)
        o.Length, o.Width, o.Height = size
    doc.recompute()
    asm = f_run(f, "CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    f_run(f, "CAD.ASSEMBLY.INSERT", assembly=asm, source="Base", name="RA")
    f_run(f, "CAD.ASSEMBLY.INSERT", assembly=asm, source="Old", name="RB")
    rb = doc.getObject("RB")
    rb.Placement = P(V(40, 0, 0), FoamApp.Rotation())
    f_run(f, "CAD.ASSEMBLY.GROUND", assembly=asm, target="RA")
    f_run(f, "CAD.ASSEMBLY.MATE.CREATE", assembly=asm, reference1="RA.Face2", reference2="RB.Face1")
    joints = [o for o in doc.Objects if getattr(o, "JointType", None) is not None]
    J.check(step, ROUTE, "setup: one mate between RA.Face2 and RB.Face1 exists and is active", len(joints) == 1 and not getattr(joints[0], "Suppressed", False))
    # v1 and v2 of the part as STEP files; v2 has the x=0 face split in two coplanar pieces (10x4, 10x6)
    v1 = WORK / "rb_v1.step"
    v2 = WORK / "rb_v2.step"
    Part.makeBox(10, 10, 10).exportStep(str(v1))
    split = Part.makeBox(10, 4, 10).fuse(Part.makeBox(10, 6, 10, V(0, 4, 0)))   # one solid, no refine: the x=0 face stays two faces
    split = split.Solids[0]
    coplanar = [fc for fc in split.Faces if abs(fc.BoundBox.XMax) < 1e-9 and abs(fc.BoundBox.XMin) < 1e-9]
    J.check(step, "setup (script)", "v2 is ONE solid whose x=0 face is split in two coplanar faces", len(split.Solids) == 1 and len(coplanar) == 2, "faces on x=0: %d" % len(coplanar))
    split.exportStep(str(v2))
    n0 = len(doc.Objects)
    r = L.execute(f, "DOC.IMPORT.STEP", path=str(v2))
    J.check(step, ROUTE, "STEP v2 imports", r.succeeded, r.message[:160])
    rep = payload(r, "import_report")
    new_names = [n for n in (rep.get("objects") or [])]
    J.info(step, "STEP import of v2 created objects %s (document had %d objects, now %d)" % (new_names, n0, len(doc.Objects)))
    J.check(step, ROUTE, "REIMPORT IS A NEW IMPORT: the mated occurrence still points at the old part and the mate is untouched "
            "(no silent reassignment)", rb.LinkedObject.Name == "Old" and not getattr(joints[0], "Suppressed", False))
    r_again = L.execute(f, "DOC.IMPORT.STEP", path=str(v2))
    twice = [o for o in doc.Objects if o.TypeId.startswith("Part::Feature")]
    J.info(step, "importing the same file twice: objects now %d, warnings=%s (a reimport is a plain new import: no source link, no update-in-place path exists)" % (len(twice), list(r_again.warnings)))
    ops = sorted(getattr(f, "_handlers", {}))
    # H-2: DOC.REIMPORT.* added to the prefixes -- the reimport ops live under DOC.REIMPORT, which the old prefix list could not see
    update_ops = [o for o in ops if o.startswith(("DOC.IMPORT", "DOC.REIMPORT", "DOC.EXPORT", "CAD.ASSEMBLY")) and any(
        w in o for w in ("REIMPORT", "RELOAD", "REFRESH", "UPDATE", "RELINK", "SYNC"))]
    J.info(step, "registered DOC.IMPORT ops: %s; update-from-file style ops: %s" % ([o for o in ops if o.startswith("DOC.IMPORT")], update_ops))
    J.check(step, ROUTE, "an update-from-file / reimport operation exists that previews association changes (Q14: reimport previews association changes)",
            bool(update_ops), "registered ops with REIMPORT/RELOAD/REFRESH/UPDATE/RELINK/SYNC in DOC.IMPORT/DOC.EXPORT/CAD.ASSEMBLY: %s" % update_ops)
    source = new_names[0] if new_names else None
    if source is None:
        J.check(step, ROUTE, "imported object name known for the replace probe", False, "no object names in import_report")
        FoamApp.closeDocument(doc.Name)
        return
    # PREVIEW_ONLY of the replace: changes nothing, and previews the association change
    objs_before = objs(doc)
    pr = L.execute(f, "CAD.ASSEMBLY.REPLACE", mode=ExecutionMode.PREVIEW_ONLY, assembly=asm, target="RB", source=source)
    J.info(step, "REPLACE PREVIEW_ONLY: status=%s message=%r artifacts=%s" % (pr.status, pr.message[:160], [a.kind for a in pr.artifacts]))
    J.check(step, ROUTE, "PREVIEW_ONLY changes nothing: objects, link source, mate state", objs(doc) == objs_before
            and rb.LinkedObject.Name == "Old" and not getattr(joints[0], "Suppressed", False))
    prev_payload = {}
    for a in pr.artifacts:
        if isinstance(a.payload, dict):
            prev_payload.update(a.payload)
    ambiguous = prev_payload.get("ambiguous") or [u for u in prev_payload.get("unmapped", []) if u.get("candidates")]
    J.check(step, ROUTE, "PREVIEW shows the association change BEFORE commit: the mated face is ambiguous on the new part with >= 2 candidates",
            bool(ambiguous) and len(ambiguous[0].get("candidates", [])) >= 2, "preview payload keys=%s" % sorted(prev_payload))
    # commit: not guessed, mate suspended, reported, one undo step restores everything
    undo0 = doc.UndoCount
    cr = L.execute(f, "CAD.ASSEMBLY.REPLACE", assembly=asm, target="RB", source=source)
    J.check(step, ROUTE, "committed replace succeeds", cr.succeeded, cr.message[:200])
    cp = payload(cr, "assembly_operation")
    amb = cp.get("ambiguous") or [u for u in cp.get("unmapped", []) if u.get("candidates")]
    J.check(step, ROUTE, "commit does not guess: mate suspended and candidates listed (>= 2)",
            bool(amb) and len(amb[0].get("candidates", [])) >= 2 and all(getattr(j, "Suppressed", False) for j in joints), "payload=%s" % {k: cp.get(k) for k in ("kept", "remapped", "unmapped")})
    J.check(step, ROUTE, "replace is exactly one undo step", doc.UndoCount == undo0 + 1, "%d -> %d" % (undo0, doc.UndoCount))
    u = L.execute(f, "DOC.HISTORY.UNDO")
    J.check(step, ROUTE, "undo restores the old part and the active mate", u.succeeded and doc.getObject("RB").LinkedObject.Name == "Old"
            and not any(getattr(j, "Suppressed", False) for j in doc.Objects if getattr(j, "JointType", None) is not None), u.message[:160])
    FoamApp.closeDocument(doc.Name)


def f_run(facade, op, **params):
    r = L.execute(facade, op, **params)
    if not r.succeeded:
        raise AssertionError("%s: %s: %s" % (op, r.status.value, r.message))
    return r


def main():
    print("N9-26 headless exchange journey, work folder %s" % WORK, flush=True)
    sections = []
    try:
        exported = part_a()
        sections.append("A")
        part_b(exported)
        sections.append("B/C")
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        J.check("STEP sections", ROUTE, "A..C ran to the end without raising", False, traceback.format_exc()[-300:])
    written = {}
    for label, fn in (("D", part_d), ("E", part_e)):
        try:
            res = fn()
            if label == "D":
                written = res or {}
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            J.check("section " + label, ROUTE, "ran to the end without raising", False, traceback.format_exc()[-300:])
    for label, fn in (("F", lambda: part_f(written)), ("G", part_g)):
        try:
            fn()
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            J.check("section " + label, ROUTE, "ran to the end without raising", False, traceback.format_exc()[-300:])
    J.save()
    asserted = sum(1 for r in J.rows if r.get("result") in ("pass", "fail"))
    print("RESULT: %d assertions, %d failed" % (asserted, len(J.failed)), flush=True)
    return 1 if J.failed or asserted == 0 else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
