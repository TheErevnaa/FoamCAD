# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane B run 18 (live GUI): BUG-4443, two Export PDF calls on the same sheet half a second apart.

R27 (ERE-3, harness py/s3.py) exported the 906-face plate sheet to p<N>_1.pdf, Done, and 0.5 s later to p<N>_2.pdf,
Done, in 12 pairs after console lines that moved the plate. The first file was missing in 6 pairs. The harness opened
each export through its ``find()`` helper, which presses Esc (to the view) before typing into command search, so the
second export's opening sent an Esc while the first export still waited behind views drawing again. An Esc on a tool
whose apply is still pending cancels it and says so (BUG-3769, owner D2): the R27 session log has six
"Export Drawing PDF: cancelled while it was being applied in the background; nothing was applied" warnings.

This check replays both orders through the real panel on a sheet whose views are drawing again (the plate moved):
  S1 the R27 harness order: Done, 0.5 s, Esc, ribbon Export PDF, second path, Done. Every first export that was
     still queued at the Esc is cancelled with the cancel notice (never a missing file without one); an export
     that had already run wrote its file. The second export always writes its file.
  S2 without the Esc: Done, 0.5 s, ribbon Export PDF (a tool switch while the first waits), second path, Done.
     Both files are written in every pair: opening the tool again never drops or replaces a waiting export.

Run with ``Distribution/gui_evidence.py --script Test/p27s11b_r18_export_pair_check.py``.
"""
from job_wait import resolve as _settled  # noqa: E402,F401
import os
import sys
import time
import traceback
from pathlib import Path

PAIRS = int(os.environ.get("R18_PAIRS", "4"))
CANCEL_WORDS = "cancelled while it was being applied in the background"


def main():
    import FoamApp
    import Part

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from w4_n923_common import EVIDENCE, Kit, Recorder
    from Gui import job_host
    from Gui.drawing_ready import views_busy
    from Gui.notices import NOTICES

    rec = Recorder("r18pair")
    g = Kit()
    out = EVIDENCE / "r18"
    out.mkdir(parents=True, exist_ok=True)

    def option_dock():
        return g.window.findChild(g.QtWidgets.QDockWidget, "FoamCADOptions")

    def field(name):
        return option_dock()._foamcad_fields[name][0]

    def views(doc):
        return [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewPart"]

    def idle(doc):
        return job_host.host().jobs() == [] and not views_busy(doc)

    def open_export():
        g.press_ribbon("FoamCAD_DrawingExportPdf")
        g.pump(300)
        return option_dock() is not None and option_dock().isVisible() \
            and "path" in getattr(option_dock(), "_foamcad_fields", {})

    def cancel_notices():
        return sum(1 for n in NOTICES.entries() if CANCEL_WORDS in n.text and "Export Drawing PDF" in n.text)

    # ------------------------------------------------------------------ fixture: the R26/R27 plate and its sheet
    doc = FoamApp.newDocument("R18Plate")
    FoamApp.setActiveDocument(doc.Name)
    g.FoamGui.setActiveDocument(doc.Name)
    n = 30
    plate = Part.makeBox(10.0 * n + 10, 10.0 * n + 10, 8)
    holes = [Part.makeCylinder(3, 8, FoamApp.Vector(10 + 10 * i, 10 + 10 * j, 0)) for i in range(n) for j in range(n)]
    part = doc.addObject("Part::Feature", "Plate")
    part.Shape = plate.cut(Part.makeCompound(holes))
    doc.recompute()
    g.settle()
    g.FoamGui.Selection.clearSelection()
    made = False
    g.press_ribbon("FoamCAD_DrawingMake")
    g.pump(300)
    if option_dock() is not None and option_dock().isVisible():
        g.click(option_dock()._foamcad_apply_button, 300)
        made = g.wait(lambda: doc.getObject("Drawing") is not None and len(views(doc)) >= 4, 300.0)
    g.wait(lambda: idle(doc), 300.0)
    if option_dock() is not None and option_dock().isVisible():
        option_dock()._foamcad_close()
    g.pump(300)
    rec.step("S0 fixture: 906-face plate, Make Drawing (four views)", "SETUP + GUI ribbon Make Drawing + Done",
             "four drawing views, all drawn", made and len(part.Shape.Faces) > 900 and idle(doc),
             "faces=%d views=%d" % (len(part.Shape.Faces), len(views(doc))))

    def pair(tag, i, esc):
        """One R27 pair on a sheet drawing again. Returns the row."""
        first, second = out / ("%s%d_1.pdf" % (tag, i)), out / ("%s%d_2.pdf" % (tag, i))
        for p in (first, second):
            if p.exists():
                p.unlink()
        part.Placement.Base = FoamApp.Vector(5 + i % 5 + (10 if esc else 20), 0, 0)  # as R27's console line
        doc.recompute()
        drawing = g.wait(lambda: views_busy(doc), 30.0)
        notices_before = cancel_notices()
        opened1 = open_export()
        if opened1:
            g.type_into(field("path"), str(first))
            g.click(option_dock()._foamcad_apply_button, 0)
        receipt1 = option_dock()._foamcad_receipt() if opened1 and option_dock() is not None else None
        g.pump(500)  # R27: time.sleep(0.5) between the two exports
        waiting_at_second = receipt1 is not None and not receipt1.done
        if esc:  # R27's find(): Esc to the view before command search
            g.activate()
            area = g.window.findChild(g.QtWidgets.QMdiArea)
            sub = area.activeSubWindow() if area is not None else None
            target = (sub.widget() if sub is not None else None) or g.app.focusWidget() or g.window
            g.QtTest.QTest.keyClick(target, g.Q.Key_Escape)
            g.pump(200)
        opened2 = open_export()
        if opened2:
            g.type_into(field("path"), str(second))
            g.click(option_dock()._foamcad_apply_button, 0)
        g.wait(lambda: idle(doc) and (receipt1 is None or receipt1.done), 300.0)
        g.wait(lambda: second.exists(), 30.0)
        g.pump(300)
        if option_dock() is not None and option_dock().isVisible():
            option_dock()._foamcad_close()
            g.pump(200)
        outcome1 = getattr(receipt1, "outcome", None)
        row = dict(pair=i, drawing=drawing, opened=(opened1, opened2), waiting_at_second=waiting_at_second,
                   outcome1=outcome1, first=first.exists(), second=second.exists(),
                   cancel_notices=cancel_notices() - notices_before)
        rec.note("%s pair %d: %s" % ("esc" if esc else "switch", i, row))
        return row

    esc_rows = [pair("e", i, True) for i in range(PAIRS)]
    silent = [r for r in esc_rows if not r["first"] and r["cancel_notices"] < 1]
    cancelled = [r for r in esc_rows if not r["first"]]
    rec.step("S1 R27 order (Done, 0.5 s, Esc, Export PDF, Done) on a sheet drawing again: a first export still "
             "queued at the Esc is cancelled with a notice, never a silent missing file; the second always writes",
             "SETUP move the plate; GUI ribbon Export PDF + typed path + Done; 0.5 s; Esc key; GUI ribbon Export PDF "
             "+ typed path + Done; READ files, receipt, Notices",
             "every pair: second PDF written, both panels opened; a missing first PDF has outcome cancelled and one "
             "cancel notice; the R27 race reproduced (a first export still waiting at the Esc) at least once",
             all(r["opened"] == (True, True) and r["second"] for r in esc_rows) and not silent
             and all(r["outcome1"] == "cancelled" for r in cancelled)
             and any(r["waiting_at_second"] for r in esc_rows),
             "pairs=%d first_missing=%d silent=%d waiting_at_esc=%d" % (
                 len(esc_rows), len(cancelled), len(silent), sum(r["waiting_at_second"] for r in esc_rows)))

    switch_rows = [pair("s", i, False) for i in range(PAIRS)]
    rec.step("S2 without the Esc (Done, 0.5 s, Export PDF again, Done): both PDFs written in every pair",
             "SETUP move the plate; GUI ribbon Export PDF + typed path + Done; 0.5 s; GUI ribbon Export PDF (tool "
             "switch) + typed path + Done; READ files",
             "every pair: both PDFs, first export succeeded, no cancel notice; the first still waiting at the switch "
             "at least once",
             all(r["opened"] == (True, True) and r["first"] and r["second"] and r["cancel_notices"] == 0
                 for r in switch_rows) and any(r["waiting_at_second"] for r in switch_rows),
             "pairs=%d both=%d waiting_at_switch=%d" % (
                 len(switch_rows), sum(1 for r in switch_rows if r["first"] and r["second"]),
                 sum(r["waiting_at_second"] for r in switch_rows)))

    try:
        FoamApp.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        pass
    g.settle()
    rec.dump()
    return 1 if rec.failed else 0


try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    print("[FAIL] p27s11b_r18_export_pair_check raised %s" % traceback.format_exc().splitlines()[-1], flush=True)
    raise
