# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-2: BUG-1884 reimport card, real input (Update from File, STEP solid and DXF sketch).

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh H-2 gui Test/w4_n926_reimport_gui_check.py gui-reimport

Real input: the ribbon command FoamCAD_UpdateFromFile, QTest mouse clicks on Browse / Preview / Update, the Escape
key. The OS file dialog cannot be driven, so the path comes through commands_reimport.inject_path (BUG-1843 pattern);
everything after the path is the real card and the real facade. Fixtures are built by script. Read-back is in-process.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

for _cand in (Path(__file__).resolve().parent if "__file__" in globals() else None,
              Path(App.getHomePath()) / "Mod" / "FoamCAD" / "Test"):
    if _cand is not None and (_cand / "w4_n926_lib.py").exists():
        sys.path.insert(0, str(_cand))
        sys.path.insert(0, str(_cand.parent))
        break

os.environ.setdefault("FOAMCAD_W4_N926_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_n926_reimport_gui_check"))
import w4_n926_lib as L  # noqa: E402
from Gui import commands_reimport as CR  # noqa: E402

J = L.Journey("reimport-gui")
WORK = L.OUT / ("work-reimport-gui-%s" % os.getpid())
WORK.mkdir(parents=True, exist_ok=True)
ROUTE = "GUI real input (ribbon command, QTest clicks, Esc) + in-process read-back"
window = Gui.getMainWindow()
V = App.Vector


def wait(ms=300):
    QtTest.QTest.qWait(ms)


def shot(name):
    try:
        window.grab().save(str(L.OUT / ("gui-%s.png" % name)))
    except Exception:  # noqa: BLE001
        pass


def snapshot(doc):
    return sorted((o.Name, o.TypeId, round(o.Shape.Volume, 6) if hasattr(o, "Shape") and not o.Shape.isNull() else 0.0,
                   len(o.Shape.Faces) if hasattr(o, "Shape") and not o.Shape.isNull() else 0,
                   bool(getattr(o, "Suppressed", False)), getattr(o, "GeometryCount", 0)) for o in doc.Objects)


def card_of():
    return window.findChild(QtWidgets.QDialog, "FoamCADReimportCard")


def child(card, cls, name):
    return card.findChild(cls, name)


def table_text(card):
    t = child(card, QtWidgets.QTableWidget, "FoamCADReimportTable")
    return [[t.item(r, c).text() for c in range(t.columnCount())] for r in range(t.rowCount())]


def open_card(name):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(App.ActiveDocument.Name, name)
    Gui.runCommand("FoamCAD_UpdateFromFile")
    wait(600)
    return card_of()


def pick(card, path):
    CR.inject_path(str(path))
    QtTest.QTest.mouseClick(child(card, QtWidgets.QPushButton, "FoamCADReimportBrowse"), QtCore.Qt.LeftButton)
    wait(200)


def click(card, name):
    QtTest.QTest.mouseClick(child(card, QtWidgets.QPushButton, name), QtCore.Qt.LeftButton)
    _idle()   # BUG-4778: Preview runs in a worker too
    wait(1200)


def dxf_text(lines):
    out = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for x0, y0, x1, y1 in lines:
        out += ["0", "LINE", "8", "0", "10", repr(float(x0)), "20", repr(float(y0)), "30", "0.0",
                "11", repr(float(x1)), "21", repr(float(y1)), "31", "0.0"]
    return "\n".join(out + ["0", "ENDSEC", "0", "EOF"]) + "\n"


def step_solid():
    import Part

    step = "U1 STEP solid"
    v1, v2 = WORK / "rb_v1.step", WORK / "rb_v2.step"
    Part.makeBox(10, 10, 10).exportStep(str(v1))
    Part.makeBox(10, 4, 10).fuse(Part.makeBox(10, 6, 10, V(0, 4, 0))).Solids[0].exportStep(str(v2))
    doc = App.newDocument("H2GuiStep")
    App.setActiveDocument(doc.Name)
    f = L.facade_for(doc)

    def run(op, **p):
        r = L.execute(f, op, **p)
        if not r.succeeded:
            raise AssertionError("%s: %s" % (op, r.message))
        return r

    b = doc.addObject("Part::Box", "Base")
    b.Length = b.Width = b.Height = 10
    doc.recompute()
    part = next(a.payload for a in run("DOC.IMPORT.STEP", path=str(v1)).artifacts if a.kind == "import_report")["objects"][0]
    asm = run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    run("CAD.ASSEMBLY.INSERT", assembly=asm, source="Base", name="RA")
    run("CAD.ASSEMBLY.INSERT", assembly=asm, source=part, name="RB")
    doc.getObject("RB").Placement = App.Placement(V(40, 0, 0), App.Rotation())
    run("CAD.ASSEMBLY.GROUND", assembly=asm, target="RA")
    run("CAD.ASSEMBLY.MATE.CREATE", assembly=asm, reference1="RA.Face2", reference2="RB.Face1")
    joints = [o for o in doc.Objects if getattr(o, "JointType", None) is not None]
    J.check(step, "setup (script)", "an imported solid with one active mate", len(joints) == 1 and not joints[0].Suppressed)

    card = open_card(part)
    J.check(step, ROUTE, "FoamCAD_UpdateFromFile opens the Update from file card", card is not None)
    if card is None:
        return
    target = child(card, QtWidgets.QComboBox, "FoamCADReimportTarget")
    J.check(step, ROUTE, "the selected solid is pre-chosen in the card", target.currentData()[0] == part, str(target.currentText()))
    J.check(step, ROUTE, "STEP options visible, DXF-only options hidden",
            child(card, QtWidgets.QSpinBox, "FoamCADReimportSolid").isVisible()
            and not child(card, QtWidgets.QComboBox, "FoamCADReimportUnits").isVisible())
    # ---- Esc cancels cleanly after a Preview
    before = snapshot(doc)
    undo0 = doc.UndoCount
    pick(card, v2)
    J.check(step, ROUTE, "Browse (injected path) fills the file field",
            child(card, QtWidgets.QLineEdit, "FoamCADReimportFile").text() == str(v2))
    click(card, "FoamCADReimportPreview")
    rows = table_text(card)
    summary = child(card, QtWidgets.QLabel, "FoamCADReimportSummary").text()
    J.check(step, ROUTE, "Preview lists the mate as Ambiguous with candidate faces and says it is suspended",
            any(r[0] == "Mate" and r[2] == "Ambiguous" and "fits several faces" in r[3] and "suspended" in r[3] for r in rows),
            "rows=%s" % rows)
    J.check(step, ROUTE, "Preview summary says the model is not changed and counts the results",
            "not changed" in summary and "ambiguous" in summary, summary[:240])
    J.check(step, ROUTE, "Preview changed nothing (objects, faces, mate, undo depth)",
            snapshot(doc) == before and doc.UndoCount == undo0)
    shot("reimport-preview")
    QtTest.QTest.keyClick(card, QtCore.Qt.Key_Escape)
    wait(500)
    J.check(step, ROUTE, "Esc closes the card and the model is as it was", card_of() is None and snapshot(doc) == before
            and doc.UndoCount == undo0)
    # ---- Update commits one undo step
    card = open_card(part)
    pick(card, v2)
    click(card, "FoamCADReimportPreview")
    click(card, "FoamCADReimportUpdate")
    _idle()
    obj = doc.getObject(part)
    J.check(step, ROUTE, "Update replaced the solid (10 faces: four faces split at y=4) and suspended the ambiguous mate",
            len(obj.Shape.Faces) == 10 and all(j.Suppressed for j in joints), "faces=%d" % len(obj.Shape.Faces))
    J.check(step, ROUTE, "Update is exactly one undo step", doc.UndoCount == undo0 + 1, "%d -> %d" % (undo0, doc.UndoCount))
    shot("reimport-updated")
    card_c = card_of()
    if card_c is not None:
        card_c.close()
    wait(300)
    # ---- unchanged file refused in the card
    card = open_card(part)
    pick(card, v2)
    click(card, "FoamCADReimportPreview")
    text = child(card, QtWidgets.QLabel, "FoamCADReimportSummary").text()
    J.check(step, ROUTE, "Preview of a file with the same geometry says it would be refused, with the reason",
            ("refused" in text.lower() or "not applied" in text.lower()) and "nothing to update" in text, text[:240])
    card.close()
    wait(200)
    App.closeDocument(doc.Name)


def step_scale():
    """F-9-9: the card shows the scale of the import, an update keeps it, and one typed there is taken."""
    import Part

    step = "U3 STEP scale"
    path = WORK / "scaled.step"
    Part.makeBox(10, 10, 10).exportStep(str(path))
    doc = App.newDocument("H2GuiScale")
    App.setActiveDocument(doc.Name)
    L.execute(L.facade_for(doc), "DOC.IMPORT.STEP", path=str(path), scale=2)
    body = next(o for o in doc.Objects if o.TypeId == "Part::Feature")
    Part.makeBox(10, 10, 12).exportStep(str(path))
    for typed, high in ((None, 24), (3.0, 36)):
        card = open_card(body.Name)
        field = child(card, QtWidgets.QDoubleSpinBox, "FoamCADReimportScale")
        J.check(step, ROUTE, "the Scale field shows the scale of the import", field.isVisible() and field.value() == 2.0,
                "%s %s" % (field.isVisible(), field.value()))
        if typed:
            field.setValue(typed)
        shot("reimport-scale-%d" % high)
        click(card, "FoamCADReimportPreview")
        click(card, "FoamCADReimportUpdate")
        _idle()
        J.check(step, ROUTE, "Update with the scale %s" % (typed or "of the import"),
                round(body.Shape.BoundBox.ZLength, 6) == high, "%s, %s" % (body.Shape.BoundBox.ZLength,
                child(card, QtWidgets.QLabel, "FoamCADReimportSummary").text()))
        if card_of() is not None:
            card_of().close()
        wait(300)
    App.closeDocument(doc.Name)


def dxf_sketch():
    step = "U2 DXF sketch"
    a, b = WORK / "plate_a.dxf", WORK / "plate_b.dxf"
    sq = [(0, 0, 100, 0), (100, 0, 100, 50), (100, 50, 0, 50), (0, 50, 0, 0)]
    a.write_text(dxf_text(sq), encoding="ascii")
    b.write_text(dxf_text([(0, 0, 120, 0), (120, 0, 120, 50), (120, 50, 0, 50), (0, 50, 0, 0)]), encoding="ascii")
    doc = App.newDocument("H2GuiDxf")
    App.setActiveDocument(doc.Name)
    f = L.facade_for(doc)
    r = L.execute(f, "SKETCH.IMPORT.DXF", file=str(a), name="Plate")
    sk = doc.getObject("Plate") or doc.getObject(r.created[0].identifier)
    J.check(step, "setup (script)", "a 4-line imported sketch", r.succeeded and sk is not None and sk.GeometryCount == 4, r.message[:120])
    card = open_card(sk.Name)
    J.check(step, ROUTE, "the card opens for the sketch with the DXF options visible and STEP-only hidden",
            card is not None and child(card, QtWidgets.QComboBox, "FoamCADReimportUnits").isVisible()
            and not child(card, QtWidgets.QSpinBox, "FoamCADReimportSolid").isVisible())
    if card is None:
        return
    for name in ("Units", "Anchor", "OpenChains"):
        J.check(step, ROUTE, "option %s is in the panel" % name, child(card, QtWidgets.QComboBox, "FoamCADReimport" + name) is not None)
    before = snapshot(doc)
    undo0 = doc.UndoCount
    pick(card, b)
    click(card, "FoamCADReimportPreview")
    rows = table_text(card)
    J.check(step, ROUTE, "Preview lists the four lines with a result each (kept or moved or ambiguous or lost)",
            len([r_ for r_ in rows if r_[0] == "Sketch geometry"]) == 4, "rows=%s" % rows)
    J.check(step, ROUTE, "Preview changed nothing", snapshot(doc) == before and doc.UndoCount == undo0)
    click(card, "FoamCADReimportUpdate")
    _idle()
    xs = max(max(g.StartPoint.x, g.EndPoint.x) for g in sk.Geometry)
    J.check(step, ROUTE, "Update re-read the file: the sketch spans 0..120 mm", abs(xs - 120.0) < 1e-6, "xmax=%s" % xs)
    J.check(step, ROUTE, "Update is exactly one undo step", doc.UndoCount == undo0 + 1, "%d -> %d" % (undo0, doc.UndoCount))
    shot("reimport-dxf")
    c = card_of()
    if c is not None:
        c.close()
    wait(200)
    App.closeDocument(doc.Name)


def main():
    start = time.time()
    for key, fn in (("U1", step_solid), ("U2", dxf_sketch), ("U3", step_scale)):
        try:
            fn()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            J.check("section " + key, ROUTE, "section ran to the end without raising", False, traceback.format_exc()[-400:])
        c = card_of()
        if c is not None:
            c.close()
        print("[INFO] section %s done at %.0f s" % (key, time.time() - start), flush=True)
    J.save()
    asserted = sum(1 for r in J.rows if r.get("result") in ("pass", "fail"))
    print("H-2 GUI: %d assertions, %d failed" % (asserted, len(J.failed)), flush=True)
    if J.failed or asserted == 0:
        raise RuntimeError("%d failed: %s" % (len(J.failed), "; ".join(J.failed[:12])))


main()
