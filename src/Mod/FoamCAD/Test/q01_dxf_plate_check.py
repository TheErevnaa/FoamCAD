# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q01 qualification: one DXF plate that carries every III.7 feature at once (IO-1, CR-15).

Plan III.7, Q01: "DXF plate with nested holes, bulges, blocks, inch/mm/unitless variants and open
gaps  ->  correct scale/placement, deterministic regions/holes, unsupported report, selected-region
extrude and one undo".

The existing dxf_import_native_check proves each feature on its own small file. This check proves
them together on ONE plate, in three unit variants, and adds save/reopen and undo/redo (III.7).
Expected numbers are closed-form arithmetic written below, never read back from the importer.

Plate (mm): 100 x 60 outline
  - round hole r=5 at (20, 30)                                    -> area 25 pi
  - bulged slot: 10 x 4 rectangle with two r=2 bulges, offset 10,8 -> area 40 + 4 pi
  - block HOLE (circle r=2) inserted at (10, 50) and (90, 55)       -> area 8 pi
  - nested pocket 55..95 x 10..50 (1600) holding an island 70..80 x 25..35 (100)
  - TEXT + DIMENSION + HATCH entities                               -> reported unsupported
Regions: [0] plate-with-5-holes, [1] island.  Material area = 4460 - 37 pi.

Run: python Distribution/run_checks.py --filter q01   (or Distribution qualification runner)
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

import dxf_corpus as C  # noqa: E402
from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

OP = "SKETCH.IMPORT.DXF"
T = 5.0
MM = lambda v: Quantity(v, "mm")  # noqa: E731
WORK = Path(tempfile.mkdtemp(prefix="q01_"))
passed = failed = 0

AREA_ALL = 4460.0 - 37.0 * math.pi
AREA_RING = 4360.0 - 37.0 * math.pi
AREA_ISLAND = 100.0


def check(label, ok, detail=""):
    global passed, failed
    passed += int(bool(ok))
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def close(a, b, rel=1e-5):
    return abs(a - b) <= max(1e-6, rel * abs(b))


def plate_dxf(scale=1.0, insunits=4, with_gap=False):
    """The Q01 plate, every coordinate multiplied by *scale* (1/25.4 for the inch variant)."""
    s = scale
    ent = []
    if with_gap:  # 1 mm gap in the top side
        ent.append(C.line("0", 0, 0, 100 * s, 0) + C.line("0", 100 * s, 0, 100 * s, 60 * s)
                   + C.line("0", 100 * s, 60 * s, 50.5 * s, 60 * s) + C.line("0", 49.5 * s, 60 * s, 0, 60 * s)
                   + C.line("0", 0, 60 * s, 0, 0))
    else:
        ent.append(C.rect("0", 0, 0, 100 * s, 60 * s))
    ent.append(C.circle("0", 20 * s, 30 * s, 5 * s))
    ent.append(C.lwpoly("0", [(10 * s, 8 * s, 0), (20 * s, 8 * s, 1), (20 * s, 12 * s, 0), (10 * s, 12 * s, 1)], True))
    ent.append(C.rect("0", 55 * s, 10 * s, 95 * s, 50 * s))
    ent.append(C.rect("0", 70 * s, 25 * s, 80 * s, 35 * s))
    # the slot's r=2 bulges: bulge 1 on a chord of 4 is a semicircle of radius 2
    hole = C.block("HOLE", [C.circle("0", 0, 0, 2 * s)])
    ent.append(C.insert("0", "HOLE", 10 * s, 50 * s))
    ent.append(C.insert("0", "HOLE", 90 * s, 55 * s))
    ent.append(C.text("0", 3 * s, 3 * s))
    ent.append(C.simple("DIMENSION"))
    ent.append(C.simple("HATCH"))
    return C.dxf(ent, insunits=insunits, blocks=[hole])


def new_session():
    doc = FoamApp.newDocument("Q01_%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def run(facade, op=OP, **params):
    return facade.execute(Command(op, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def payload(result):
    for a in result.artifacts:
        if a.kind == "dxf_import":
            return a.payload
    return {}


def write(name, text):
    path = WORK / name
    path.write_text(text, encoding="ascii")
    return str(path)


def objects(doc):
    return sorted((o.Name, o.TypeId) for o in doc.Objects)


def main():
    # slot area: two r=2 semicircles on a 10 x 4 rectangle is 40 + 4 pi (checked via total area below)
    files = {
        "mm": write("plate_mm.dxf", plate_dxf(1.0, 4)),
        "inch": write("plate_in.dxf", plate_dxf(1 / 25.4, 1)),
        "unitless": write("plate_unitless.dxf", plate_dxf(1.0, 0)),
        "gap": write("plate_gap.dxf", plate_dxf(1.0, 4, with_gap=True)),
    }
    results = {}

    # ---- A. three unit variants give the same plate -----------------------------------------------
    for label, params in (("mm ($INSUNITS=4)", dict(file=files["mm"])),
                          ("inch ($INSUNITS=1, geometry /25.4)", dict(file=files["inch"])),
                          ("unitless + explicit units=mm", dict(file=files["unitless"], units="mm"))):
        doc, facade = new_session()
        undo = doc.UndoCount
        r = run(facade, extrude=True, extrude_distance=MM(T), **params)
        check("%s: import + extrude succeeds" % label, r.succeeded, r.message[:200])
        if not r.succeeded:
            continue
        info = payload(r)
        results[label] = info
        check("%s: 2 regions, 5 holes reported" % label,
              (info.get("closed_regions"), info.get("holes")) == (2, 5), "%s/%s" % (info.get("closed_regions"), info.get("holes")))
        vol = doc.getObject(info["extrusion"]).Shape.Volume
        check("%s: extruded volume = (4460 - 37 pi) x 5" % label, close(vol, AREA_ALL * T), "%.4f vs %.4f" % (vol, AREA_ALL * T))
        sk = doc.getObject(info["sketch"]).Shape.BoundBox
        check("%s: sketch bbox is 100 x 60 at the origin" % label,
              close(sk.XLength, 100, 1e-6) and close(sk.YLength, 60, 1e-6) and abs(sk.XMin) < 1e-6 and abs(sk.YMin) < 1e-6,
              "%.4f x %.4f at (%.4f, %.4f)" % (sk.XLength, sk.YLength, sk.XMin, sk.YMin))
        check("%s: one undo step for the whole import+extrude" % label, doc.UndoCount == undo + 1,
              "%d -> %d" % (undo, doc.UndoCount))
        un = info.get("unsupported", {})
        check("%s: TEXT, DIMENSION, HATCH reported unsupported, none silent" % label,
              un == {"TEXT": 1, "DIMENSION": 1, "HATCH": 1}, str(un))
        FoamApp.closeDocument(doc.Name)

    # ---- B. unitless without a unit is refused and leaves the document alone ------------------------
    doc, facade = new_session()
    before = objects(doc)
    r = run(facade, file=files["unitless"])
    check("unitless without units: refused, message names units", not r.succeeded and "units" in r.message.lower(),
          r.message[:200])
    check("unitless refusal commits nothing", objects(doc) == before)
    FoamApp.closeDocument(doc.Name)

    # ---- C. selected-region extrude, undo, redo, determinism --------------------------------------
    doc, facade = new_session()
    n0, undo0 = len(doc.Objects), doc.UndoCount
    r = run(facade, file=files["mm"], extrude=True, extrude_distance=MM(T), extrude_regions=[1])
    info = payload(r)
    check("island only (region 1): succeeds", r.succeeded, r.message[:200])
    if r.succeeded:
        check("island only: volume 100 x 5", close(doc.getObject(info["extrusion"]).Shape.Volume, AREA_ISLAND * T))
        check("island only: one undo step", doc.UndoCount == undo0 + 1)
        n1 = len(doc.Objects)
        u = run(facade, "DOC.HISTORY.UNDO")
        check("undo removes every created object", u.succeeded and len(doc.Objects) == n0, "%d -> %d (was %d)" % (n1, len(doc.Objects), n0))
        rd = run(facade, "DOC.HISTORY.REDO")
        check("redo restores them", rd.succeeded and len(doc.Objects) == n1, rd.message[:160])
        if rd.succeeded and info.get("extrusion") and doc.getObject(info["extrusion"]) is not None:
            check("redo restores the island volume", close(doc.getObject(info["extrusion"]).Shape.Volume, AREA_ISLAND * T))
    FoamApp.closeDocument(doc.Name)

    doc, facade = new_session()
    r = run(facade, file=files["mm"], extrude=True, extrude_distance=MM(T), extrude_regions=[0])
    info = payload(r)
    check("ring only (region 0): volume = (4360 - 37 pi) x 5",
          r.succeeded and close(doc.getObject(info["extrusion"]).Shape.Volume, AREA_RING * T), r.message[:160])
    FoamApp.closeDocument(doc.Name)

    sigs = []
    for _ in range(2):
        doc, facade = new_session()
        r = run(facade, file=files["mm"])
        info = payload(r)
        sk = doc.getObject(info["sketch"])
        sigs.append((sk.GeometryCount, [(round(g.toShape().BoundBox.XMin, 9), round(g.toShape().BoundBox.YMax, 9)) for g in sk.Geometry],
                     info["regions"]))
        FoamApp.closeDocument(doc.Name)
    check("determinism: same file twice gives identical sketch and region report", sigs[0] == sigs[1])

    # ---- D. save / reopen keeps the plate ------------------------------------------------------
    doc, facade = new_session()
    r = run(facade, file=files["mm"], extrude=True, extrude_distance=MM(T))
    info = payload(r)
    saved = WORK / "q01_saved.FCStd"
    doc.saveAs(str(saved))
    vol = doc.getObject(info["extrusion"]).Shape.Volume
    gc = doc.getObject(info["sketch"]).GeometryCount
    FoamApp.closeDocument(doc.Name)
    back = FoamApp.openDocument(str(saved))
    ext, sk = back.getObject(info["extrusion"]), back.getObject(info["sketch"])
    check("save/reopen: extrusion and sketch present", ext is not None and sk is not None)
    if ext is not None and sk is not None:
        back.recompute()
        check("save/reopen: volume identical", close(ext.Shape.Volume, vol, 1e-9), "%.6f vs %.6f" % (ext.Shape.Volume, vol))
        check("save/reopen: sketch geometry count identical", sk.GeometryCount == gc, "%d vs %d" % (sk.GeometryCount, gc))
    FoamApp.closeDocument(back.Name)

    # ---- E. open gap: reported, extrude refused with the tolerance hint, healed by tolerance ----------
    doc, facade = new_session()
    before = objects(doc)
    r = run(facade, file=files["gap"], extrude=True, extrude_distance=MM(T))
    # The outer outline is open, so the only closed loops are the holes/island. Extruding those as
    # material would be a plate whose holes are the solid: it must be refused, or at least warned
    # about by name. (BUG-570: today it commits silently.)
    said = (r.message + " " + " ".join(str(w) for w in r.warnings)).lower()
    check("gap: extrude with an open outer outline is refused or warns about the open chain",
          (not r.succeeded and "tolerance" in said and objects(doc) == before)
          or (r.succeeded and "open" in said and "chain" in said),
          "succeeded=%s message=%r warnings=%r" % (r.succeeded, r.message[:80], list(r.warnings)))
    if r.succeeded:
        run(facade, "DOC.HISTORY.UNDO")
    r = run(facade, file=files["gap"])
    info = payload(r)
    # the gap opens the outline; the island/pocket still close (2 regions: pocket-with-island ring is a hole of an open outline)
    check("gap: imported and the open chain is reported (>= 1)", r.succeeded and info.get("open_chains", 0) >= 1,
          "open_chains=%s closed=%s" % (info.get("open_chains"), info.get("closed_regions")))
    FoamApp.closeDocument(doc.Name)
    doc, facade = new_session()
    r = run(facade, file=files["gap"], tolerance=MM(1.5), extrude=True, extrude_distance=MM(T), extrude_regions=[0])
    info = payload(r)
    check("gap healed by tolerance 1.5 mm: 1 healed gap, 0 open chains",
          r.succeeded and info.get("healed_gaps") == 1 and info.get("open_chains") == 0, str({k: info.get(k) for k in ("healed_gaps", "open_chains")}) + r.message[:120])
    FoamApp.closeDocument(doc.Name)

    # ---- F. other refusals ----------------------------------------------------------------------
    doc, facade = new_session()
    binary = WORK / "binary.dxf"
    binary.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 30)
    before = objects(doc)
    r = run(facade, file=str(binary))
    check("binary DXF refused with advice", not r.succeeded and "ASCII" in r.message and objects(doc) == before, r.message[:160])
    r = run(facade, file=files["mm"], extrude=True, extrude_distance=MM(T), extrude_regions=[7])
    check("region index out of range refused", not r.succeeded and "extrude_regions" in r.message and objects(doc) == before, r.message[:160])
    FoamApp.closeDocument(doc.Name)

    print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


def _run():
    try:
        return main()
    except Exception:  # a crash is a failure, never a silent skip
        import traceback
        traceback.print_exc()
        print("[FAIL] check raised", flush=True)
        return 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(_run())
