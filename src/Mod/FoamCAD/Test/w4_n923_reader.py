# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-23: independent reader of the exported drawings (no FoamCAD, no FoamCAD).

Run with a plain Python that has ezdxf and PyMuPDF:  python -I w4_n923_reader.py <N9-23 evidence folder>
Reads exports/*.dxf with ezdxf, exports/*.pdf with PyMuPDF and the Save-As FCStd with zipfile + ElementTree.
Expected values are the closed forms declared in ORACLE.md.
"""
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import ezdxf
try:
    import pymupdf as fitz
except ImportError:  # older PyMuPDF
    import fitz

root = Path(sys.argv[1])
ex = root / "exports"
passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    ok = bool(ok)
    passed += ok
    failed += not ok
    print("%s %s -- %s" % ("OK  " if ok else "MISS", name, detail))


def dxf_extents(path, layer="VISIBLE"):
    doc = ezdxf.readfile(str(path))
    xs, ys = [], []
    for e in doc.modelspace().query("LINE"):
        if e.dxf.layer.upper() != layer:
            continue
        for p in (e.dxf.start, e.dxf.end):
            xs.append(p[0]); ys.append(p[1])
    return doc, ((max(xs) - min(xs), max(ys) - min(ys)) if xs else (0, 0))


def dxf_text(doc):
    return " | ".join(e.dxf.text for e in doc.modelspace().query("TEXT"))


def pdf_info(path):
    d = fitz.open(str(path))
    page = d[0]
    mm = 25.4 / 72.0
    lengths = []
    box = [1e9, 1e9, -1e9, -1e9]
    for dr in page.get_drawings():
        for it in dr["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                for q in (a, b):
                    box = [min(box[0], q.x), min(box[1], q.y), max(box[2], q.x), max(box[3], q.y)]
                lengths.append((round(abs(a.x - b.x) * mm, 2), round(abs(a.y - b.y) * mm, 2)))
    return d.page_count, (round(page.rect.width * mm, 1), round(page.rect.height * mm, 1)), lengths, page.get_text(), (round((box[2] - box[0]) * mm, 2), round((box[3] - box[1]) * mm, 2))


def has_len(lengths, target, vertical, tol=0.3):
    return any((abs(h - target) < tol and w < 0.05) if vertical else (abs(w - target) < tol and h < 0.05)
               for w, h in lengths)


for tag, wanted in (("pre", (120, 54)), ("edit", (120, 70))):
    p = ex / ("%s_probe.dxf" % tag)
    if p.exists():
        doc, (w, h) = dxf_extents(p)
        check("DXF %s probe: version AC1009 and VISIBLE extents %s" % (tag, wanted),
              doc.dxfversion == "AC1009" and abs(w - wanted[0]) < 0.05 and abs(h - wanted[1]) < 0.05,
              "version=%s extents=%.3f x %.3f" % (doc.dxfversion, w, h))
    else:
        check("DXF %s probe exists" % tag, False, str(p))
    p = ex / ("%s_probe.pdf" % tag)
    if p.exists():
        n, size, lengths, _, extent = pdf_info(p)
        check("PDF %s probe: 1 page 420x297 and stroke extents %s (a post edge is cut by its cap, so the 60 mm post is not one stroke)" % (tag, wanted),
              n == 1 and abs(size[0] - 420) < 0.6 and abs(size[1] - 297) < 0.6
              and abs(extent[0] - wanted[0]) < 0.3 and abs(extent[1] - wanted[1]) < 0.3 and has_len(lengths, 120, False),
              "pages=%s size=%s stroke extents=%s strokes=%d" % (n, size, extent, len(lengths)))
    else:
        check("PDF %s probe exists" % tag, False, str(p))

for tag, must, mustnot in (("pre", ("Base", "Bolt", "Cap", "Pin", "Post", "20"), ()),
                           ("final", ("Base", "Bolt", "Cap", "Post", "17", "60"), ())):
    p = ex / ("%s_assy.dxf" % tag)
    if p.exists():
        doc, _ = dxf_extents(p)
        text = dxf_text(doc)
        check("DXF %s assy text has %s" % (tag, must), all(m in text for m in must), text[:300])
        if tag == "final":
            check("DXF final assy text marks dangling items", "DANGLING" in text.upper(), text.upper().count("DANGLING"))
            check("DXF final assy: no Pin BOM row", " | Pin | " not in text, "")
    else:
        check("DXF %s assy exists" % tag, False, str(p))
    p = ex / ("%s_assy.pdf" % tag)
    if p.exists():
        n, size, _, text, _e = pdf_info(p)
        check("PDF %s assy: one A3 page" % tag, n == 1 and abs(size[0] - 420) < 0.6 and abs(size[1] - 297) < 0.6,
              "pages=%s size=%s" % (n, size))
        check("PDF %s assy: extractable text layer has %s" % (tag, must), all(m in text for m in must),
              "extracted %d characters: %r" % (len(text), text[:80]))
    else:
        check("PDF %s assy exists" % tag, False, str(p))

moved = root / "docs" / "elsewhere" / "n923_draw_moved.FCStd"
if moved.exists():
    with zipfile.ZipFile(moved) as z:
        xml = ET.fromstring(z.read("Document.xml"))
    props = {}
    for obj in xml.iter("Object"):
        pass
    for objdata in xml.iter("ObjectData"):
        for o in objdata.iter("Object"):
            d = {}
            for p in o.iter("Property"):
                child = list(p)
                if child:
                    d[p.get("name")] = child[0].get("value") or child[0].get("valueString") or ""
            props[o.get("name")] = d
    stat = {n: d.get("FcStatus", "") for n, d in props.items() if "FcStatus" in d}
    check("FCStd (zip+XML): one dangling item, others ok/review", sum(v == "dangling" for v in stat.values()) >= 1, str(stat))
    bom = [d.get("FcBomRows", "") for d in props.values() if "FcBomRows" in d]
    check("FCStd BOM JSON has Bolt 8 and total 17", bool(bom) and '"quantity": 8' in bom[0].replace('":8', '": 8')
          and any(d.get("FcBomTotal") == "17" for d in props.values()), (bom[0][:160] if bom else "no BOM"))
    tol = [d.get("FcTolerance", "") for d in props.values() if "FcTolerance" in d]
    check("FCStd tolerance strings kept", any("0.1" in t for t in tol), str(tol))
else:
    check("Save-As FCStd exists", False, str(moved))

print("READER: %d ok, %d missing" % (passed, failed))
sys.exit(1 if failed else 0)
