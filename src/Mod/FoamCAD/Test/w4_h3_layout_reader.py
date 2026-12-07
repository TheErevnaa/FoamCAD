# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-3 (BUG-1822, BUG-1821): independent layout reader of exported drawings (no FoamCAD, no FoamCAD).

Run with a plain Python that has ezdxf and PyMuPDF:  python -I w4_h3_layout_reader.py <exports folder> <name> [<name> ...] [--png-dir=DIR] [--allow-overlay]
For each ``<name>`` it reads ``<folder>/<name>.pdf`` with PyMuPDF and ``<folder>/<name>.dxf`` with ezdxf and checks the
layout declared in ``Plan/artifacts/plan015-W4-20261024/H-3/ORACLE.md``:

* every drawn stroke and every text lies inside the paper with MARGIN_MM clearance (nothing clipped by the sheet edge);
* no two text words of different lines overlap (the DANGLING flag over a live dimension was the red);
* the round detail view lies wholly inside the margins;
* the PDF has a real text layer: the words are found AND the file embeds a font program (not an invisible overlay
  with the standard Helvetica) -- ``--allow-overlay`` downgrades the embedded-font check to a note;
* the page is rendered to ``<name>.render.png`` next to the PDF for a human look.

Exit status 1 when any check is MISS.
"""
import sys
from pathlib import Path

import ezdxf
from ezdxf import bbox as dxf_bbox
try:
    import pymupdf as fitz
except ImportError:  # older PyMuPDF
    import fitz

MM = 25.4 / 72.0
MARGIN_MM = 5.0          # clearance every drawn item keeps from the paper edge
TEXT_OVERLAP_MM2 = 1.0   # two words of different lines may not overlap by more than this
PNG_DIR = None
passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    ok = bool(ok)
    passed += ok
    failed += not ok
    print("%s %s -- %s" % ("OK  " if ok else "MISS", name, detail), flush=True)


def mmrect(r):
    return (round(r[0] * MM, 2), round(r[1] * MM, 2), round(r[2] * MM, 2), round(r[3] * MM, 2))


def inside(rect, paper, margin):
    return rect[0] >= margin and rect[1] >= margin and rect[2] <= paper[0] - margin and rect[3] <= paper[1] - margin


def pdf_checks(path, allow_overlay):
    d = fitz.open(str(path))
    page = d[0]
    paper = (page.rect.width * MM, page.rect.height * MM)
    check("%s: one page, A3 landscape" % path.name, d.page_count == 1 and abs(paper[0] - 420.2) < 0.5 and abs(paper[1] - 297.0) < 0.5,
          "pages=%d paper=%.1f x %.1f" % (d.page_count, paper[0], paper[1]))
    strokes = fitz.Rect()
    outside = []
    rounds = []
    for dr in page.get_drawings():
        r = dr["rect"]
        strokes |= r
        rect = mmrect(r)
        if not inside(rect, paper, MARGIN_MM):
            outside.append(rect)
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        if 40 < w < 90 and abs(w - h) < 1.5 and any(it[0] == "c" for it in dr["items"]):
            rounds.append(rect)
    check("%s: every stroke inside the paper with %g mm clearance" % (path.name, MARGIN_MM), not outside,
          "strokes extent %s mm; outside: %s" % (mmrect(strokes), outside[:4]))
    words = page.get_text("words")  # x0, y0, x1, y1, word, block, line, word_no
    word_out = [(w[4], mmrect(w[:4])) for w in words if not inside(mmrect(w[:4]), paper, MARGIN_MM)]
    check("%s: every word inside the paper with %g mm clearance" % (path.name, MARGIN_MM), not word_out,
          "%d words; outside: %s" % (len(words), word_out[:4]))
    overlaps = []
    for i, a in enumerate(words):
        for b in words[i + 1:]:
            if (a[5], a[6]) == (b[5], b[6]):
                continue
            w = min(a[2], b[2]) - max(a[0], b[0])
            h = min(a[3], b[3]) - max(a[1], b[1])
            if w > 0 and h > 0 and w * h * MM * MM > TEXT_OVERLAP_MM2:
                overlaps.append((a[4], b[4], round(w * h * MM * MM, 1)))
    check("%s: no two words of different lines overlap" % path.name, not overlaps, "overlaps: %s" % overlaps[:6])
    check("%s: the round detail view lies inside the margins" % path.name,
          bool(rounds) and all(inside(r, paper, MARGIN_MM) for r in rounds), "round strokes %s" % rounds[:3])
    text = page.get_text()
    for needle in ("Base", "Bolt", "Cap", "Post", "Total"):
        check("%s: text layer has %s" % (path.name, needle), needle in text, "%d chars" % len(text))
    raw = Path(path).read_bytes()
    fonts = d.get_page_fonts(0)
    embedded = [f for f in fonts if f[1] not in ("n/a", "")]  # ext column: ttf/cff/... when a font program is embedded
    visible = [b for b in page.get_text("dict")["blocks"] if b["type"] == 0]
    render_modes = raw.count(b" 3 Tr")
    if allow_overlay:
        print("note %s: fonts=%s invisible-text operators=%d (overlay allowed)" % (path.name, fonts, render_modes))
    else:
        check("%s: real embedded text (a font program, no invisible render mode)" % path.name,
              bool(embedded) and render_modes == 0, "fonts=%s invisible-text operators=%d text blocks=%d" % (fonts, render_modes, len(visible)))
    png = (Path(PNG_DIR) if PNG_DIR else Path(path).parent) / (Path(path).stem + ".render.png")
    page.get_pixmap(dpi=110).save(str(png))
    print("render %s" % png)


def dxf_checks(path):
    doc = ezdxf.readfile(str(path))
    msp = doc.modelspace()
    box = dxf_bbox.extents(msp)
    if not box.has_data:
        check("%s: has entities" % path.name, False, "empty")
        return
    lo, hi = box.extmin, box.extmax
    check("%s: every entity inside the A3 sheet with %g mm clearance" % (path.name, MARGIN_MM),
          lo.x >= MARGIN_MM and lo.y >= MARGIN_MM and hi.x <= 420 - MARGIN_MM and hi.y <= 297 - MARGIN_MM,
          "extents (%.1f, %.1f) - (%.1f, %.1f)" % (lo.x, lo.y, hi.x, hi.y))
    texts = [(e.dxf.text, e.dxf.insert.x, e.dxf.insert.y, float(e.dxf.height)) for e in msp.query("TEXT")]
    boxes = [(t, x, y, x + 0.6 * h * len(t), y + h) for t, x, y, h in texts if t.strip()]
    clash = []
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            w = min(a[3], b[3]) - max(a[1], b[1])
            h = min(a[4], b[4]) - max(a[2], b[2])
            if w > 0 and h > 0 and w * h > TEXT_OVERLAP_MM2 * 4:
                clash.append((a[0][:18], b[0][:18], round(w * h, 1)))
    check("%s: no two DXF texts overlap (estimated 0.6 h per character)" % path.name, not clash, "clashes: %s" % clash[:6])


def main(argv):
    global PNG_DIR
    allow_overlay = "--allow-overlay" in argv
    PNG_DIR = next((a.split("=", 1)[1] for a in argv if a.startswith("--png-dir=")), None)
    argv = [a for a in argv if not a.startswith("--")]
    folder = Path(argv[0])
    for name in argv[1:]:
        if (folder / (name + ".pdf")).exists():
            pdf_checks(folder / (name + ".pdf"), allow_overlay)
        else:
            check("%s.pdf exists" % name, False, "missing")
        if (folder / (name + ".dxf")).exists():
            dxf_checks(folder / (name + ".dxf"))
        else:
            check("%s.dxf exists" % name, False, "missing")
    print("READER: %d ok, %d missing" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
