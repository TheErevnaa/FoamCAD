# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-3 (BUG-1822): the default layout of the N9-23 assembly drawing, exported from the GUI process.

Run with ``Distribution/gui_evidence.py --script Test/w4_h3_layout_gui_check.py``. Builds the N9-23 drawing with the
facade defaults (no X/Y given anywhere), applies the NoPins configuration so the Pin dimension is DANGLING, exports
``final_assy.pdf`` and ``final_assy.dxf`` to ``H-3/exports`` and records where every item sits. The verdict is the
independent reader ``w4_h3_layout_reader.py`` run on those files afterwards; this script only writes them.
"""
import os
import tempfile
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import sys
import traceback
from pathlib import Path

OUT = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h3_layout_gui_check"))


def main():
    import FoamApp
    import FoamGui

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from foamcad.facade import Quantity
    from foamcad.drawing import assembly_handlers as AH
    import q12_assembly_fixture as FIX

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    record = {"steps": [], "views": {}}
    exports = OUT / "exports"
    exports.mkdir(parents=True, exist_ok=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, getattr(result, "message", "no result")))
        return result

    doc = FoamApp.newDocument("H3Layout")
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    asm, links = FIX.build(None, mm, lambda facade, op, **kw: run(op, **kw))
    run("DRAWING.NEW_SHEET", name="Assy", template="A3_Landscape")
    run("DRAWING.VIEW.BASE", sheet="Assy", assembly=asm, direction="front", scale=0.5, name="Front")
    run("DRAWING.VIEW.PROJECTED", base="Front", direction="top", name="Top")
    run("DRAWING.VIEW.SECTION", base="Front", axis="z", side="-", offset=mm(30), name="Sec")
    bb = doc.getObject(links["Cap"][0]).Shape.BoundBox
    run("DRAWING.VIEW.DETAIL", base="Front", at=[mm(bb.Center.x), mm(bb.Center.y), mm(bb.Center.z)],
        radius=mm(15), magnification=4.0, name="Det")
    run("DRAWING.BOM", sheet="Assy", assembly=asm, name="BOM")
    run("DRAWING.BALLOON", view="Front", bom="BOM", part="Post", name="BalPost")
    run("DRAWING.BALLOON", view="Front", bom="BOM", part="Bolt", name="BalBolt")

    def edge_of(obj, geom, length=None, direction=None, radius=None):
        for index, edge in enumerate(obj.Shape.Edges, start=1):
            if type(edge.Curve).__name__ != geom:
                continue
            if length is not None and abs(edge.Length - length) > 1e-6:
                continue
            if radius is not None and abs(edge.Curve.Radius - radius) > 1e-6:
                continue
            if direction is not None:
                v = edge.valueAt(edge.LastParameter) - edge.valueAt(edge.FirstParameter)
                v.normalize()
                if max(abs(abs(v.x) - direction[0]), abs(abs(v.y) - direction[1]), abs(abs(v.z) - direction[2])) > 1e-6:
                    continue
            return "Edge%d" % index
        return None

    post, base, pin = (doc.getObject(links[n][0]) for n in ("Post", "Base", "Pin"))
    run("DRAWING.DIMENSION", view="Front", edge="%s.%s" % (post.Name, edge_of(post, "Line", 40.0, (0, 0, 1))),
        kind="length", tol_plus=mm(0.1), tol_minus=mm(0.05), name="DimPost")
    run("DRAWING.DIMENSION", view="Front", edge="%s.%s" % (base.Name, edge_of(base, "Line", 120.0, (1, 0, 0))),
        kind="length", tol_plus=mm(0.1), tol_minus=mm(0.1), name="DimBase")
    run("DRAWING.DIMENSION", view="Front", edge="%s.%s" % (pin.Name, edge_of(pin, "Circle", radius=1.5)),
        kind="diameter", name="DimPin")
    run("CAD.FEATURE.SET", object="Post", property="Height", value=mm(60))
    allv = [n for ns in links.values() for n in ns]
    run("CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="All", visible=allv)
    run("CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="NoPins", visible=[n for n in allv if not n.startswith("Pin")])
    run("CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm, name="NoPins")
    run("DRAWING.REFRESH", sheet="Assy")
    FoamGui.updateGui()

    page = doc.getObject("Assy")
    for view in page.Views:
        entry = {"type": view.TypeId, "x": round(view.X.Value if hasattr(view.X, "Value") else float(view.X), 2),
                 "y": round(view.Y.Value if hasattr(view.Y, "Value") else float(view.Y), 2)}
        if view.TypeId == "TechDraw::DrawViewDimension":
            entry["status"] = getattr(view, "FcStatus", "")
        try:
            entry["rect"] = [round(v, 2) for v in AH._rect(view)]
        except Exception:
            pass
        record["views"][view.Name] = entry
    results = {}
    for op, name in (("DRAWING.EXPORT.PDF", "final_assy.pdf"), ("DRAWING.EXPORT.DXF", "final_assy.dxf")):
        path = exports / name
        if path.exists():
            path.unlink()
        r = run(op, sheet="Assy", path=str(path))
        results[name] = [path.exists() and path.stat().st_size, [str(w)[:160] for w in getattr(r, "warnings", [])],
                         [dict(a.data) if hasattr(a, "data") else str(a)[:200] for a in getattr(r, "artifacts", [])][:1]]
    record["exports"] = results
    (OUT / "layout_record.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
    ok = all(v[0] for v in results.values())
    print("[%s] w4_h3_layout_gui_check wrote %s" % ("PASS" if ok else "FAIL", results), flush=True)
    return 0 if ok else 1


try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    print("[FAIL] w4_h3_layout_gui_check raised %s" % traceback.format_exc().splitlines()[-1], flush=True)
    raise
