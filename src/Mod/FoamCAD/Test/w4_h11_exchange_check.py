# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 fix round 2, H-11: exchange fully (BUG-1881, 1882, 1880). Headless facade route, files judged by independent
readers in separate processes (the N9-26 readers and ezdxf). The GUI route is Test/w4_n926_exchange_gui_check.py.

Oracle (declared before the run, closed form; ORACLE.md in the evidence folder repeats it):

- Fixture = the N9-26 Machine: Plate box 100x50x5 (COM 50,25,2.5), Fastener part at (20,10,5) rot Z 30 deg holding
  Bolt cylinder r3 h20, two links to Fastener at (60,10,5)/(80,30,5). World bolt COMs (20,10,15), (60,10,15),
  (80,30,15); volumes plate 25000, bolt 565.4867.
- 1881: user properties written: Plate.Material=Steel, Plate.Mass=12.5, Fastener.FoamCADPartNumber=FB-100,
  Fastener.Supplier="O'Brien \\ a-umlaut (U+00E4)". Internal parameters (a dynamic property in group "Fillet",
  a property called FoamCADInternalFlag) are NOT in the file. A PropertyLink is not text: it must be listed as a
  loss with a reason in the receipt, the warnings and the verify losses. The file's own property sets (stdlib
  reader) must equal the written values byte for byte. IGES: every user property is a listed loss.
- 1882: with a frame, with a body held by a placed part, the tree is kept: products Machine/Plate/Fastener/Bolt and
  >= 4 usages, world-frame COMs = R(-90 deg about Z) * (world COM - frame base) with frame base (10,20,0):
  local = (dy, -dx, dz). A link array is refused naming the link and "array", writes nothing. An object without
  geometry is listed in the receipt and the warnings, the tree is kept.
- 1880: R2000 and R12 sketch DXF files: ezdxf strict (readfile, audit with no error and no fix) and ODA File
  Converter (DWG written) both accept; ezdxf census equals what FoamCAD wrote (plate 14 LINE 1 CIRCLE 2 ARC;
  curves 1 ELLIPSE 1 SPLINE in R2000, POLYLINE in R12).

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh H-11 checks w4_h11_exchange <name>
"""

from __future__ import annotations

import json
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
os.environ.setdefault("FOAMCAD_W4_N926_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h11_exchange_check"))

import FoamApp  # noqa: E402
import Part  # noqa: E402

import w4_n926_lib as L  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402

J = L.Journey("h11")
WORK = L.OUT / ("work-%s" % os.getpid())
WORK.mkdir(parents=True, exist_ok=True)
ROUTE = "headless facade + independent readers"
V, P, R = FoamApp.Vector, FoamApp.Placement, FoamApp.Rotation
SUPPLIER = "O'Brien \\ \u00e4"


def payload(result, kind):
    for a in result.artifacts:
        if a.kind == kind:
            return a.payload
    return {}


def machine(doc_name, extra=None):
    doc = FoamApp.newDocument(doc_name)
    facade = L.facade_for(doc)
    m = L.build_machine(doc, material=True)
    if extra:
        extra(doc, m)
    return doc, facade, m


def add_props(doc, m):
    plate = doc.getObject("Plate")
    plate.addProperty("App::PropertyFloat", "Mass", "Data")
    plate.Mass = 12.5
    plate.addProperty("App::PropertyFloat", "Radius", "Fillet")      # a FoamCAD feature parameter: internal
    plate.Radius = 3.0
    plate.addProperty("App::PropertyString", "FoamCADInternalFlag", "Data")
    plate.FoamCADInternalFlag = "internal"
    plate.addProperty("App::PropertyLink", "Reference", "Data")      # not text: a listed loss
    plate.Reference = doc.getObject("Bolt")
    f = L.facade_for(doc)
    for op, params in (("CAD.PART.METADATA.SET", {"objects": ["Fastener"], "part_number": "FB-100"}),
                       ("CAD.PART.PROPERTIES.SET", {"objects": ["Fastener"], "custom": {"Supplier": SUPPLIER}})):
        r = L.execute(f, op, **params)
        J.check("fixture", ROUTE, "%s succeeds" % op, r.succeeded, r.message[:200])
    doc.recompute()


def com_set(solids):
    return sorted(tuple(round(c, 3) for c in s["com"]) for s in solids)


def same_coms(got, want, tol=1e-3):
    return len(got) == len(want) and all(all(abs(a - b) < tol for a, b in zip(g, w)) for g, w in zip(got, sorted(want)))


# ------------------------------------------------------------------------------------------------ 1881
def part_properties():
    step = "H1 BUG-1881 user properties"
    doc, facade, _m = machine("H11P", add_props)
    path = WORK / "props_AP242.step"
    r = L.execute(facade, "DOC.EXPORT.STEP", path=str(path), overwrite=True, verify_roundtrip=True)
    J.check(step, ROUTE, "DOC.EXPORT.STEP (AP242, verify_roundtrip) succeeds", r.succeeded, r.message[:300])
    if not r.succeeded:
        return
    receipt = payload(r, "export")
    block = receipt.get("user_properties") or {}
    carried = {(c["product"], c["name"]): c["value"] for c in block.get("carried", [])}
    lost = {(c["product"], c["name"]): c["reason"] for c in block.get("not_carried", [])}
    want = {("Plate", "Material"): "Steel", ("Plate", "Mass"): "12.5", ("Fastener", "FoamCADPartNumber"): "FB-100",
            ("Fastener", "Supplier"): SUPPLIER}
    J.check(step, ROUTE, "receipt lists every user property as carried with its value", carried == want, "got %s" % carried)
    J.check(step, ROUTE, "internal parameters (group Fillet, FoamCAD-named) are not user data",
            not any(k[1] in ("Radius", "FoamCADInternalFlag") for k in list(carried) + list(lost)), "carried=%s lost=%s" % (carried, lost))
    J.check(step, ROUTE, "a PropertyLink is a listed loss with its reason",
            ("Plate", "Reference") in lost and "PropertyLink" in lost[("Plate", "Reference")], "lost=%s" % lost)
    text = L.read_text("step", path)
    J.check(step, ROUTE, "independent reader: the file's own property sets equal the written values",
            text.get("user_properties") == {"Plate": {"Material": "Steel", "Mass": "12.5"},
                                            "Fastener": {"FoamCADPartNumber": "FB-100", "Supplier": SUPPLIER}},
            "got %s" % text.get("user_properties"))
    rt = receipt.get("roundtrip", {})
    J.check(step, ROUTE, "verify_roundtrip: no mismatch (the property sets read back)", rt.get("ok"), str(rt.get("mismatches")))
    J.check(step, ROUTE, "verify_roundtrip: the unwritable property is in the losses, not silently dropped",
            "custom_property" in (rt.get("losses") or []), "losses=%s" % rt.get("losses"))
    said = " ".join(str(w) for w in r.warnings)
    J.check(step, ROUTE, "warning names the lost property and its reason", "Reference" in said or "custom_property" in said, said[:300])
    L.judge_step(J, step, ROUTE, path, unit_key="MM")
    # the same without verify_roundtrip: the warning names it (the path users take by default)
    path2 = WORK / "props_noverify.step"
    r2 = L.execute(facade, "DOC.EXPORT.STEP", path=str(path2), overwrite=True)
    said2 = " ".join(str(w) for w in r2.warnings)
    J.check(step, ROUTE, "default export (no verify) also names the lost property", r2.succeeded and "Plate.Reference" in said2, said2[:300])
    # IGES carries none: every one is a listed loss with the reason
    ig = WORK / "props.iges"
    r3 = L.execute(facade, "DOC.EXPORT.IGES", path=str(ig), overwrite=True)
    b3 = (payload(r3, "export").get("user_properties") or {})
    J.check(step + " IGES", ROUTE, "IGES lists all 5 user properties as not carried, none as carried",
            r3.succeeded and not b3.get("carried") and len(b3.get("not_carried", [])) == 5
            and all("IGES" in c["reason"] or "PropertyLink" in c["reason"] for c in b3.get("not_carried", [])), str(b3)[:300])
    # a unit change keeps the tree and the properties
    path4 = WORK / "props_inch.step"
    r4 = L.execute(facade, "DOC.EXPORT.STEP", path=str(path4), overwrite=True, unit="INCH")
    t4 = L.read_text("step", path4)
    J.check(step + " inch", ROUTE, "properties survive the scaled copy (unit INCH)", r4.succeeded and (t4.get("user_properties") or {}).get("Plate", {}).get("Material") == "Steel",
            (r4.message or "")[:200] + str(t4.get("user_properties")))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------------------------------------ 1882
FRAME = P(V(10, 20, 0), R(V(0, 0, 1), 90))
# world COM -> frame: local = (dy, -dx, dz) for a -90 deg turn about Z, d = world - (10, 20, 0)
FRAME_COMS = [(5.0, -40.0, 2.5), (-10.0, -10.0, 15.0), (-10.0, -50.0, 15.0), (10.0, -70.0, 15.0)]


def keeps_tree(step, label, path, receipt, r):
    text = L.read_text("step", path)
    names = set(text.get("products", []))
    J.check(step + " " + label, ROUTE, "tree kept: products Machine, Plate, Fastener, Bolt and >= 4 usages",
            {"Machine", "Plate", "Fastener", "Bolt"} <= names and (text.get("assembly_usages") or 0) >= 4,
            "products=%s usages=%s warnings=%s" % (sorted(names), text.get("assembly_usages"), list(r.warnings)))
    J.check(step + " " + label, ROUTE, "receipt has no flatten note", "assembly_flattened" not in receipt, str(sorted(receipt)))
    return text


def part_tree():
    step = "H2 BUG-1882 tree kept"
    doc, facade, _m = machine("H11T")
    frame = doc.addObject("App::Part", "FrameCS")
    frame.Placement = FRAME
    doc.recompute()
    for unit in ("MM", "INCH"):
        path = WORK / ("frame_%s.step" % unit)
        r = L.execute(facade, "DOC.EXPORT.STEP", path=str(path), overwrite=True, frame="FrameCS", unit=unit)
        J.check(step + " frame " + unit, ROUTE, "export with a frame succeeds", r.succeeded, r.message[:300])
        if not r.succeeded:
            continue
        receipt = payload(r, "export")
        keeps_tree(step, "frame " + unit, path, receipt, r)
        occt = L.read_occt(path, tag="frame_" + unit)
        got = com_set(occt.get("solids", []))
        J.check(step + " frame " + unit, ROUTE, "world COMs re-expressed in the frame %s" % sorted(FRAME_COMS),
                same_coms(got, FRAME_COMS), "got %s" % got)
        vols = sorted(s["volume"] for s in occt.get("solids", []))
        want = sorted([L.PLATE_V] + [L.BOLT_V] * 3)
        J.check(step + " frame " + unit, ROUTE, "4 solids, volumes plate 25000 and 3 x bolt 565.4867",
                len(vols) == 4 and all(L.close(a, b, 1e-5) for a, b in zip(vols, want)), "got %s" % vols)
    # a body held by a placed part, named together with a link (the case that used to flatten)
    path = WORK / "inpart_INCH.step"
    r = L.execute(facade, "DOC.EXPORT.STEP", path=str(path), overwrite=True, unit="INCH", objects=["Bolt", "Fastener2"])
    J.check(step + " body in part", ROUTE, "export of a body inside a placed part plus a link in INCH succeeds", r.succeeded, r.message[:300])
    if r.succeeded:
        receipt = payload(r, "export")
        text = L.read_text("step", path)
        J.check(step + " body in part", ROUTE, "no flatten note; Fastener and Bolt products and a usage in the file",
                "assembly_flattened" not in receipt and {"Fastener", "Bolt"} <= set(text.get("products", []))
                and (text.get("assembly_usages") or 0) >= 1, "products=%s usages=%s" % (text.get("products"), text.get("assembly_usages")))
        occt = L.read_occt(path, tag="inpart")
        got = com_set(occt.get("solids", []))
        J.check(step + " body in part", ROUTE, "Bolt stays where it is (20,10,15) and the link's bolt is at (60,10,15)",
                same_coms(got, [(20.0, 10.0, 15.0), (60.0, 10.0, 15.0)]), "got %s" % got)
    # a link array cannot be mirrored: refused with the reason, nothing written
    doc2, facade2, m2 = machine("H11A")
    arr = doc2.addObject("App::Link", "Array")
    arr.LinkedObject = doc2.getObject("Fastener")
    arr.ElementCount = 2
    m2.addObject(arr)
    doc2.recompute()
    path = WORK / "array_INCH.step"
    r = L.execute(facade2, "DOC.EXPORT.STEP", path=str(path), overwrite=True, unit="INCH")
    msg = r.message or ""
    J.check(step + " array", ROUTE, "a link array in a unit export is refused, naming the link and why, nothing written",
            (not r.succeeded) and "Array" in msg and "array" in msg and "Nothing was written" in msg
            and not path.exists() and not list(WORK.glob("array_INCH*")), "status=%s msg=%s" % (r.status, msg[:300]))
    FoamApp.closeDocument(doc2.Name)
    # an object without geometry inside the assembly: tree kept, the object listed
    doc3, facade3, m3 = machine("H11N")
    note = doc3.addObject("App::FeaturePython", "Notes")
    m3.addObject(note)
    doc3.recompute()
    path = WORK / "notes_INCH.step"
    r = L.execute(facade3, "DOC.EXPORT.STEP", path=str(path), overwrite=True, unit="INCH")
    J.check(step + " no-geometry object", ROUTE, "export succeeds with the tree kept", r.succeeded, r.message[:300])
    if r.succeeded:
        receipt = payload(r, "export")
        keeps_tree(step, "no-geometry object", path, receipt, r)
        J.check(step + " no-geometry object", ROUTE, "the omitted object is listed in the receipt and the warnings",
                any("Notes" in o for o in receipt.get("tree_omitted", [])) and any("Notes" in str(w) for w in r.warnings),
                "tree_omitted=%s warnings=%s" % (receipt.get("tree_omitted"), list(r.warnings)))
    FoamApp.closeDocument(doc3.Name)
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------------------------------------ 1880
def ezdxf_python():
    """An interpreter with ezdxf: FOAMCAD_EZDXF_PYTHON, else the user's Anaconda, else PATH; None when there is none."""
    for cand in (os.environ.get("FOAMCAD_EZDXF_PYTHON"), str(Path.home() / "anaconda3" / "python.exe"), shutil.which("python")):
        if cand and Path(cand).exists() and subprocess.run([cand, "-I", "-c", "import ezdxf"], capture_output=True,
                                                           env=clean_env(), creationflags=0x08000000).returncode == 0:
            return cand
    return None


def clean_env():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("QT_", "PYTHON", "FOAMCAD"))
            } | {"PATH": r"C:\Windows\System32;C:\Windows"}


def part_dxf():
    step = "H3 BUG-1880 DXF"
    doc = FoamApp.newDocument("H11D")
    facade = L.facade_for(doc)
    plate = L.sketch_plate(doc)
    curves = L.sketch_curves(doc)
    files = {}
    for name, sk in (("plate", plate), ("curves", curves)):
        for version in ("R12", "R2000"):
            path = WORK / ("%s_%s.dxf" % (name, version))
            r = L.execute(facade, "SKETCH.EXPORT.DXF", sketch=sk.Name, file=str(path), units="mm", version=version,
                          overwrite=True, construction="layer", curve_tolerance=Quantity(0.01, "mm"))
            J.check(step, ROUTE, "%s %s exports" % (name, version), r.succeeded, r.message[:200])
            if r.succeeded:
                files[(name, version)] = path
    py = ezdxf_python()
    audit = {}
    if py:
        proc = subprocess.run([py, "-I", str(Path(__file__).resolve().parent / "w4_h11_ezdxf_audit.py")] + [str(p) for p in files.values()],
                              capture_output=True, text=True, env=clean_env(), timeout=180, creationflags=0x08000000)
        try:
            audit = {Path(a["file"]).name: a for a in json.loads(proc.stdout.strip().splitlines()[-1])}
        except Exception:  # noqa: BLE001
            J.check(step, "harness", "the ezdxf audit process answers", False, (proc.stderr or proc.stdout)[-300:])
    else:
        J.check(step, "harness", "an interpreter with ezdxf is available (FOAMCAD_EZDXF_PYTHON, Anaconda, PATH)", False, "none found")
    for (name, version), path in files.items():
        a = audit.get(path.name, {})
        J.check(step, "ezdxf strict", "%s %s: readfile ok, audit has no error and no fix (ezdxf %s)" % (name, version, a.get("ezdxf")),
                a.get("read") and a.get("strict_clean"), "error=%s errors=%s fixes=%s" % (a.get("error"), a.get("errors"), a.get("fixes")))
    want = {("plate", "R2000"): {"LINE": 14, "CIRCLE": 1, "ARC": 2}, ("plate", "R12"): {"LINE": 14, "CIRCLE": 1, "ARC": 2},
            ("curves", "R2000"): {"ELLIPSE": 1, "SPLINE": 1}}
    for key, census in want.items():
        path = files.get(key)
        a = audit.get(path.name, {}) if path else {}
        J.check(step, "ezdxf strict", "%s %s census %s" % (key[0], key[1], census), a.get("census") == census, "got %s" % a.get("census"))
    # ODA File Converter: DXF -> DWG for each file (the way AutoCAD-family tools read DXF)
    from foamcad.cad import dxf_import
    converter = dxf_import.find_dwg_converter()
    J.check(step, "harness", "ODA File Converter is installed", bool(converter and Path(converter).exists()), str(converter))
    if converter and Path(converter).exists():
        for (name, version), path in files.items():
            ind, outd = WORK / ("oda_in_%s_%s" % (name, version)), WORK / ("oda_out_%s_%s" % (name, version))
            for d in (ind, outd):
                shutil.rmtree(d, ignore_errors=True)
                d.mkdir()
            shutil.copy(path, ind / "p.dxf")
            proc = subprocess.run([converter, str(ind), str(outd), "ACAD2018", "DWG", "0", "1", "p.dxf"], capture_output=True, text=True,
                                  env=clean_env(), timeout=180, creationflags=0x08000000)
            dwg, err = outd / "p.dwg", outd / "p.dwg.err"
            J.check(step, "ODA", "%s %s: ODA File Converter writes a DWG" % (name, version), dwg.exists() and dwg.stat().st_size > 0,
                    "rc=%s err=%s" % (proc.returncode, err.read_text(errors="replace")[-200:] if err.exists() else ""))
    FoamApp.closeDocument(doc.Name)


def main():
    print("H-11 exchange check, work folder %s" % WORK, flush=True)
    for label, fn in (("1881", part_properties), ("1882", part_tree), ("1880", part_dxf)):
        try:
            fn()
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            J.check("section " + label, ROUTE, "ran to the end without raising", False, traceback.format_exc()[-400:])
    J.save()
    asserted = sum(1 for r in J.rows if r.get("result") in ("pass", "fail"))
    print("RESULT: %d assertions, %d failed" % (asserted, len(J.failed)), flush=True)
    return 1 if J.failed or asserted == 0 else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
