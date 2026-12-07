# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-3 probe (BUG-1821): does TechDraw's PDF writer emit real text for some label font?

Run with ``Distribution/gui_evidence.py --script Test/w4_h3_pdf_probe_gui_check.py``. For each candidate label font it
makes a sheet with a box view, a dimension and an annotation, exports it with the stock ``exportPageAsPdf`` and counts
text operators (``Tj``/``TJ``) and embedded font programs in the file. Nothing is asserted: it prints the table.
"""
import os
import tempfile
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import re
import sys
import traceback
import zlib
from pathlib import Path

OUT = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h3_pdf_probe_gui_check"))


def stream_text(data):
    ops, fonts = 0, set(re.findall(rb"/BaseFont\s*/(\S+)", data))
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        raw = m.group(1)
        try:
            raw = zlib.decompress(raw)
        except Exception:
            pass
        ops += len(re.findall(rb"\b(?:Tj|TJ)\b", raw))
    return ops, sorted(f.decode("latin-1") for f in fonts), data.count(b"/FontFile")


def main():
    import FoamApp
    import FoamGui
    import TechDrawGui
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke

    def run(op, **kw):
        r = _settled(invoke(op, **kw))
        if r is None or not r.succeeded:
            raise RuntimeError("%s: %s" % (op, getattr(r, "message", "none")))
        return r

    doc = FoamApp.newDocument("H3Probe")
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    doc.recompute()
    run("DRAWING.NEW_SHEET", name="P1")
    run("DRAWING.VIEW.BASE", sheet="P1", source=["Box"], direction="front", scale=1.0, name="V1")
    run("DRAWING.DIMENSION", view="V1", edge="Box.Edge1", kind="auto", name="D1")
    FoamGui.updateGui()
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/TechDraw/Labels")
    original = prefs.GetString("LabelFont", "")
    rows = []
    OUT.mkdir(parents=True, exist_ok=True)
    for font in (original or "(default)", "Arial", "Segoe UI", "Times New Roman", "Courier New", "osifont"):
        if font != (original or "(default)"):
            prefs.SetString("LabelFont", font)
            doc.getObject("D1").ViewObject.Font = font  # BUG-1821: the preference only reaches new labels
            doc.getObject("D1").recompute()
            doc.getObject("P1").recompute()
            FoamGui.updateGui()
        path = OUT / ("probe_%s.pdf" % re.sub(r"\W", "_", font))
        TechDrawGui.exportPageAsPdf(doc.getObject("P1"), str(path))
        ops, fonts, programs = stream_text(path.read_bytes())
        from foamcad.drawing.pdf import visible_texts  # decoded text a reader sees, not only operator counts
        rows.append({"label_font": font, "text_ops": ops, "visible_texts": visible_texts(path.read_bytes()),
                     "base_fonts": fonts, "font_programs": programs, "bytes": path.stat().st_size})
        print("[PROBE] %s" % json.dumps(rows[-1]), flush=True)
    prefs.SetString("LabelFont", original)
    (OUT / "probe_fonts.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    FoamApp.closeDocument(doc.Name)
    print("[PASS] probe finished: %d fonts tried" % len(rows), flush=True)
    return 0


try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    print("[FAIL] probe raised %s" % traceback.format_exc().splitlines()[-1], flush=True)
    raise
