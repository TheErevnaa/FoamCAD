# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: application-shell rows of wave E (E9).

    python Distribution/gui_evidence.py --script Test/e9_shell_gui_check.py

BUG-203  the Report view keeps at most ReportViewMaxLines lines (oldest dropped), so a long session's log is bounded
BUG-630  the native model tree draws the Feature Browser's stock state icon over a held feature's row
BUG-1072 without ffmpeg the turntable dialog offers an animated GIF and writes a valid one
BUG-850  newDocument + its first view: wall time and the longest event-loop stall, with the slowest Python callers
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import cProfile
import io
import os
import pstats
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    output = Path(os.environ.get("FOAMCAD_CHECK_OUTPUT") or tempfile.gettempdir())

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def section(name, function):
        print("--- %s" % name, flush=True)
        try:
            function()
        except Exception:
            traceback.print_exc()
            check("%s ran without an exception" % name, False)

    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(1.0)

    from Gui import commands

    def ok(result):
        return result is not None and result.succeeded

    from foamcad.facade import Quantity

    def mm(value):
        return Quantity(float(value), "mm")

    # ------------------------------------------------------------------ BUG-203
    def report_section():
        from Gui import commands_support
        view = window.findChild(QtWidgets.QTextEdit, "Report view")
        check("BUG-203: the Report view exists", view is not None)
        cap = view.document().maximumBlockCount()
        check("BUG-203: the Report view is capped at startup (%d lines)" % cap,
              cap == commands_support.REPORT_VIEW_MAX_LINES)
        params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
        had = params.GetInt("ReportViewMaxLines", -1)
        params.SetInt("ReportViewMaxLines", 300)
        try:
            check("BUG-203: the preference sets the cap (300)", commands_support.install_report_cap() == 300)
            for i in range(1200):
                FoamApp.Console.PrintMessage("E9 report line %d\n" % i)
            settle(1.5)
            count = view.document().blockCount()
            text = view.toPlainText()
            check("BUG-203: after 1,200 messages the view holds <= 300 lines (%d)" % count, count <= 300)
            check("BUG-203: the newest line is kept and the oldest dropped",
                  "E9 report line 1199" in text and "E9 report line 10\n" not in text)
        finally:
            if had < 0:
                params.RemInt("ReportViewMaxLines")
            else:
                params.SetInt("ReportViewMaxLines", had)
            commands_support.install_report_cap()
        check("BUG-203: the cap is back to the default (%d)" % view.document().maximumBlockCount(),
              view.document().maximumBlockCount() == commands_support.REPORT_VIEW_MAX_LINES)

    # ------------------------------------------------------------------ BUG-630
    def tree_section():
        from Gui import structure, history_observer  # noqa: F401
        doc = FoamApp.newDocument("E9Tree")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle()
        try:
            check("fixture: a block", ok(_settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Blk",
                                                          length=mm(20), width=mm(20), height=mm(10)))))
            edges = [i + 1 for i, e in enumerate(doc.getObject("Blk").Shape.Edges)
                     if abs(e.Vertexes[0].Point.z - e.Vertexes[-1].Point.z) > 1][:4]
            check("fixture: a fillet on the block", ok(_settled(commands.invoke("CAD.FILLET", base="Blk", edges=edges,
                                                                        radius=mm(1), name="Fillet"))))
            structure.install_structure()
            settle(0.5)
            dock = window.findChild(QtWidgets.QDockWidget, structure.DOCK_NAME)
            tree = getattr(dock, "_foamcad_native_tree", None)
            check("the Structure dock hosts the native tree", tree is not None)
            dock.show()
            dock.raise_()
            tree.expandAll()
            settle(0.5)
            tips = getattr(tree.viewport(), "_foamcad_state_tips", None)
            check("BUG-630: the state filter is on the native tree", tips is not None)
            label = doc.getObject("Fillet").Label

            def row_rect():
                for item in tree.findItems(label, QtCore.Qt.MatchExactly | QtCore.Qt.MatchRecursive, 0):
                    tree.scrollToItem(item)
                    return tree.visualItemRect(item)
                return None

            settle(0.3)
            tree.viewport().repaint()
            settle(0.3)
            healthy = list(tips.last_overlays)
            rect = row_rect()
            before = tree.viewport().grab(rect).toImage() if rect is not None else None
            check("BUG-630: a healthy tree gets no state overlay (%s)" % healthy, (label, "rollback") not in healthy)

            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, "Blk")
            FoamGui.runCommand("FoamCAD_RollbackTo")
            settle(1.5)  # the overlay's state cache lives 1 s
            tree.expandAll()
            settle(0.3)
            tree.viewport().repaint()
            settle(0.3)
            held = list(tips.last_overlays)
            from Gui import native_tree_states
            print("  states %s; overlay error %r; top item %r" % (
                native_tree_states.states_for(doc), tips.last_error,
                tree.topLevelItem(0).text(0) if tree.topLevelItemCount() else None), flush=True)
            check("BUG-630: the rolled-back fillet row gets the rollback overlay (%s)" % held, (label, "rollback") in held)
            rect = row_rect()
            after = tree.viewport().grab(rect).toImage() if rect is not None else None
            if rect is not None:
                tree.viewport().grab().save(str(output / "e9-tree-rollback-overlay.png"))
            size = max(8, rect.height() // 2) if rect is not None else 0
            changed = 0
            if before is not None and after is not None:
                for x in range(min(size, after.width())):
                    for y in range(max(0, after.height() - size), after.height()):
                        changed += int(before.pixel(x, y) != after.pixel(x, y))
            check("BUG-630: the overlay pixels on the row's icon changed (%d of %d)" % (changed, size * size),
                  changed > size)
            FoamGui.runCommand("FoamCAD_RollForward")
            settle(1.5)
            tree.viewport().repaint()
            settle(0.3)
            check("BUG-630: rolling forward removes the overlay (%s)" % tips.last_overlays,
                  (label, "rollback") not in tips.last_overlays)
        finally:
            FoamApp.closeDocument(doc.Name)
            settle()

    # ------------------------------------------------------------------ BUG-1072
    def gif_section():
        from Gui import capture, commands_views
        doc = FoamApp.newDocument("E9Gif")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        real = capture.find_encoder
        try:
            check("fixture: a body", ok(_settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=mm(10),
                                                         width=mm(20), height=mm(30)))))
            FoamGui.ActiveDocument.ActiveView.fitAll()
            settle(0.5)
            capture.find_encoder = lambda *a, **k: None  # a machine without ffmpeg
            folder = tempfile.mkdtemp(prefix="e9gif")
            seen = {}
            dialog = commands_views.build_capture_dialog(turntable=True)
            f = dialog._foamcad
            seen.update(text=f["video"].text(), enabled=f["video"].isEnabled(), fps=f["fps"].isEnabled())
            check("BUG-1072: without ffmpeg the dialog offers an animated GIF (%s)" % seen,
                  "GIF" in seen["text"] and seen["enabled"])
            f["video"].setChecked(True)
            check("BUG-1072: ticking it enables the speed field", f["fps"].isEnabled())
            f["frames"].setValue(6)
            f["fps"].setValue(12)
            f["size"].setCurrentIndex(f["size"].count() - 1)
            f["width"].setValue(320)
            f["height"].setValue(240)
            f["path"].setText(folder)
            started = time.perf_counter()
            f["run"]()
            spent = time.perf_counter() - started
            gif = os.path.join(folder, "turntable.gif")
            pngs = sorted(n for n in os.listdir(folder) if n.endswith(".png"))
            check("BUG-1072: six PNG frames and turntable.gif were written in %.1f s (%s; %s)"
                  % (spent, pngs, f["message"].text()), len(pngs) == 6 and os.path.isfile(gif))
            reader = QtGui.QImageReader(gif)
            count = reader.imageCount()
            frame = reader.read()
            check("BUG-1072: Qt reads the GIF as a 6-frame animation of %dx%d" % (frame.width(), frame.height()),
                  count == 6 and not frame.isNull() and frame.width() == 320)
            check("BUG-1072: the dialog lists the GIF among its results",
                  gif in getattr(dialog, "result_paths", []))
        finally:
            capture.find_encoder = real
            FoamApp.closeDocument(doc.Name)
            settle()

    # ------------------------------------------------------------------ BUG-850
    def newdoc_section():
        stalls = []
        last = [time.perf_counter()]
        timer = QtCore.QTimer()
        timer.setInterval(10)

        def tick():
            now = time.perf_counter()
            stalls.append(now - last[0])
            last[0] = now

        timer.timeout.connect(tick)
        timer.start()
        rows = []
        profile = cProfile.Profile()
        for i in range(5):
            settle(0.5)
            stalls.clear()
            last[0] = time.perf_counter()
            started = time.perf_counter()
            if i >= 1:
                profile.enable()
            doc = FoamApp.newDocument("E9New%d" % i)
            created = time.perf_counter() - started
            settle(1.5)
            if i >= 1:
                profile.disable()
            rows.append((created, max(stalls) if stalls else 0.0))
            print("newDocument %d: call %.3f s, longest stall in the next 1.5 s %.3f s" % (i, rows[-1][0], rows[-1][1]),
                  flush=True)
        timer.stop()
        stream = io.StringIO()
        pstats.Stats(profile, stream=stream).sort_stats("cumulative").print_stats(25)
        print("BUG-850 profile of newDocument + 1.5 s settle (repetitions 1..4):\n" + stream.getvalue()[:6000],
              flush=True)
        warm = rows[1:]
        worst = max(max(r) for r in warm)
        print("BUG-850 warm worst (call or stall): %.3f s" % worst, flush=True)
        # Before the fix the ribbon's Graphviz PATH search ran on the GUI thread and stalls reached 13.7 s here; the
        # ~1 s left is FoamApp.newDocument itself in C++ (the 3D view and its GL context), not Python.
        check("BUG-850: a warm newDocument and its first view never hold the GUI for 1.5 s (worst %.3f s)" % worst,
              worst < 1.5)
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        settle()

    selected = os.environ.get("E9_SECTIONS", "report,tree,gif,newdoc").split(",")
    for key, title, function in (("report", "BUG-203 report cap", report_section),
                                 ("tree", "BUG-630 tree overlay", tree_section),
                                 ("gif", "BUG-1072 GIF", gif_section),
                                 ("newdoc", "BUG-850 newDocument", newdoc_section)):
        if key in selected:
            section(title, function)
    print("E9 shell GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "e9_shell_gui_check"):
    sys.exit(main())
