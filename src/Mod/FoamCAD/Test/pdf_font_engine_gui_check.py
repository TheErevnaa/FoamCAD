# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1821: a drawing's PDF carries its label text as real, embedded text, for every label font.

Run with ``Distribution/gui_evidence.py --script Test/pdf_font_engine_gui_check.py``.

The user path: a sheet with a front view, a dimension (value 20) and a note, shown in its page view, exported with
DRAWING.EXPORT.PDF. For each label font the dimension is switched to (its ``ViewObject.Font``) the PDF is read back
with ``pdf.visible_texts``: text a reader sees (render mode 3, the invisible fallback layer, does not count), decoded
through each font's ToUnicode map. PASS needs, for every font: the dimension value and the note as visible text, an
embedded font program, the font named in the PDF, and no "outlines only" warning from the export.

An earlier version counted Tj operators of the stock export, never decoded them and changed no font (it reported
"text_items": 0 and osifont for every row), so it could not say whether the label text was there.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
import re
import sys
import tempfile
import traceback
from pathlib import Path

OUT = Path(os.environ.get("FOAMCAD_PDF_TEXT_OUT") or tempfile.mkdtemp(prefix="foamcad-1821-"))
FONTS = ("osifont", "Arial", "Segoe UI", "Times New Roman", "Courier New")
NOTE = "BREAK ALL EDGES"
failed = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def squeeze(text):
    return re.sub(r"\s+", "", text)


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtTest, QtWidgets
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from foamcad.drawing import pdf as P

    def run(op, **kw):
        r = _settled(invoke(op, **kw))
        if r is None or not r.succeeded:
            raise RuntimeError("%s: %s" % (op, getattr(r, "message", "none")))
        return r

    doc = FoamApp.newDocument("PdfLabelText")
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    doc.recompute()
    run("DRAWING.NEW_SHEET", name="P1")
    run("DRAWING.VIEW.BASE", sheet="P1", source=["Box"], direction="front", scale=1.0, name="V1")
    run("DRAWING.DIMENSION", view="V1", edge="Box.Edge1", kind="auto", name="D1")
    from foamcad.cad.units import Quantity
    run("DRAWING.ANNOTATE", kind="note", view="V1", text=NOTE, x=Quantity(60.0, "mm"), y=Quantity(40.0, "mm"),
        name="N1")
    page, dim = doc.getObject("P1"), doc.getObject("D1")
    page.ViewObject.doubleClicked()  # the page view a user exports from
    QtTest.QTest.qWait(500)
    views = [v for v in FoamGui.getMainWindow().findChildren(QtWidgets.QGraphicsView) if v.scene() is not None]
    check(bool(views), "the sheet is shown in a page view (%d)" % len(views))
    check(abs(box.Shape.Edge1.Length - 20.0) < 1e-9, "the dimensioned edge Box.Edge1 is 20 mm long")
    rows = []
    OUT.mkdir(parents=True, exist_ok=True)
    for font in FONTS:
        dim.ViewObject.Font = font
        dim.recompute()
        FoamGui.updateGui()
        QtTest.QTest.qWait(200)
        path = OUT / ("label_%s.pdf" % re.sub(r"\W", "_", font))
        result = run("DRAWING.EXPORT.PDF", sheet="P1", path=str(path), overwrite=True)
        payload = next((a.payload for a in result.artifacts if a.kind == "drawing_pdf"), {})
        data = path.read_bytes()
        texts = P.visible_texts(data)
        base_fonts = sorted({f.decode("latin-1") for f in re.findall(rb"/BaseFont\s*/(\S+)", data)})
        row = {"font": font, "engine": payload.get("engine"), "visible_texts": texts, "base_fonts": base_fonts,
               "font_programs": data.count(b"/FontFile"), "text_strings": payload.get("text_strings"),
               "warnings": list(result.warnings)}
        rows.append(row)
        print("[ROW] %s" % json.dumps(row), flush=True)
        squeezed = [squeeze(t) for t in texts]
        check(row["engine"] == "techdraw_gui", "%s: exported by TechDraw's own writer" % font)
        check("20" in squeezed, "%s: the dimension value 20 is real text in the PDF" % font)
        check(squeeze(NOTE) in "".join(squeezed), "%s: the note is real text in the PDF" % font)
        check(row["font_programs"] > 0, "%s: the label font is embedded (%d font programs)" % (font, row["font_programs"]))
        check(any(squeeze(font).lower() in f.lower() for f in base_fonts),
              "%s: the PDF names the label font (%s)" % (font, base_fonts))
        check(not any("outlines only" in w for w in row["warnings"]) and row["text_strings"] == len(texts),
              "%s: no 'outlines only' warning; text_strings %s counts the real text" % (font, row["text_strings"]))
    (OUT / "label_text.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    FoamApp.closeDocument(doc.Name)
    print("BUG-1821 PDF LABEL TEXT: %d failures" % len(failed), flush=True)
    return 1 if failed else 0


try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    print("[FAIL] check raised %s" % traceback.format_exc().splitlines()[-1], flush=True)
    raise
