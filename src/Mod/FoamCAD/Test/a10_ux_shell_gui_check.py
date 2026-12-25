# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the A10 shell features, driven in the live GUI.

Named views, camera projection, capture and turntable, duplicate removal, simple mode,
the frame-time chip, F1 help, shortcut conflicts, ribbon customisation, the
accessibility presets, the update check, and BUG-266/267/366 (Cut and the
preferences icon). Every check names what it saw; screenshots go to the A10 folder.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

SHOTS = Path(os.environ.get("FOAMCAD_A10_SHOTS",
                            os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-a10_ux_shell_gui_check")))


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    SHOTS.mkdir(parents=True, exist_ok=True)

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def shot(name, widget=None):
        widget = widget or window
        area = QtCore.QRect(widget.mapTo(window, QtCore.QPoint(0, 0)), widget.size())
        window.grab(area).save(str(SHOTS / name))
        return (SHOTS / name).is_file()

    def section(title):
        print("-- " + title, flush=True)

    skipped = 0

    def active(label):
        """A key or shortcut needs the active window: raise FoamCAD and wait up to 2 s; a row that still has
        no active window is a SKIP (rerun it), never a PASS or a FAIL (the desktop is shared)."""
        nonlocal skipped
        window.raise_()
        window.activateWindow()
        end = time.time() + 2.0
        while QtWidgets.QApplication.activeWindow() is None and time.time() < end:
            settle(0.05)
        if QtWidgets.QApplication.activeWindow() is not None:
            return True
        skipped += 1
        print("[SKIP] window not active: %s; rerun" % label, flush=True)
        return False

    tmp = Path(tempfile.mkdtemp(prefix="a10_gui_"))
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    view_pref = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    doc = FoamApp.newDocument("A10Shell")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        res = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(40), width=mm(30), height=mm(20),
                     position=(mm(0), mm(0), mm(0))))
        block = doc.getObject(res.created[0].identifier)
        FoamGui.SendMsgToActiveView("ViewFit")
        FoamGui.activeView().viewIsometric()
        settle(0.8)
        view = FoamGui.activeView()
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")

        # -- duplicates -----------------------------------------------------------------
        section("UX-0.6 duplicates")
        for action, home in (("FoamCAD_PrepAnalyze", "Measure"), ("FoamCAD_Interference", "Measure"),
                             ("FoamCAD_Curvature", "Surface"), ("FoamCAD_Zebra", "Surface"),
                             ("FoamCAD_CurvatureMap", "Surface")):
            found = window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + action)
            check("%s has one ribbon button (found %d)" % (action, len(found)), len(found) == 1)
            if len(found) == 1:
                page = found[0]
                while page is not None and not page.objectName().startswith("FoamCADRibbonPage"):
                    page = page.parentWidget()
                owner = None
                for index in range(tabs.count()):
                    widget = tabs.widget(index)
                    if widget is not None and (widget.isAncestorOf(found[0])):
                        owner = tabs.tabText(index)
                check("%s sits on the %s tab" % (action, home), owner == home, owner)

        # -- display ribbon -----------------------------------------------------------------
        section("UX-3 / IO-6 ribbon controls")
        for action in ("FoamCAD_NamedViews", "Std_PerspectiveCamera", "FoamCAD_CaptureImage", "Std_ViewIsometric"):
            check("Display button %s exists" % action,
                  window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action) is not None)
        for action in ("FoamCAD_SaveNamedView", "Std_OrthographicCamera", "Std_ToggleClipPlane",
                       "FoamCAD_Turntable", "Std_ViewScreenShot", "Std_Print", "Std_PrintPdf", "Std_PrintPreview",
                       "FoamCAD_CheckForUpdates"):
            found = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + action) \
                or window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action)
            check("ribbon menu entry %s exists" % action, found is not None)
        check("Std_Print is a ribbon button on the File tab",
              window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_Std_Print") is not None)
        for index in range(tabs.count()):
            if tabs.tabText(index) == "Display":
                tabs.setCurrentIndex(index)
        settle(0.8)
        check("Display ribbon screenshot", shot("display-ribbon.png", tabs))

        # -- named views --------------------------------------------------------------------
        section("UX-3 named views")
        from Gui import commands_views as cv
        from foamcad.cad import camera_ops  # BUG-3248: named views live in the camera store (lane 4-A), not Meta

        def names_of(d, want=None):
            for _ in range(50):  # CAD.CAMERA.SET runs as a facade command; give it a few turns
                if want is None or cv.view_names(d) == want:
                    break
                settle(0.1)
            return cv.view_names(d)
        FoamGui.runCommand("Std_ViewFront")
        settle(2.0)  # the view animates to a standard orientation
        front = view.getCamera()
        cv.save_view("Front check")
        FoamGui.runCommand("Std_ViewTop")
        settle(2.0)
        top = view.getCamera()
        cv.save_view("Top check")
        saved_names = names_of(doc, ["Front check", "Top check"])
        check("two views saved in the document", saved_names == ["Front check", "Top check"], saved_names)
        FoamGui.runCommand("Std_ViewIsometric")
        settle(2.0)
        dialog = cv.build_views_dialog()
        ctl = dialog._foamcad
        dialog.show()
        settle(0.3)
        items = [ctl["list"].item(i).text() for i in range(ctl["list"].count())]
        check("Named Views dialog lists both", items == ["Front check", "Top check"], items)
        ctl["list"].setCurrentRow(0)
        ctl["restore"]()
        settle()
        check("restoring 'Front check' puts the camera back", view.getCamera() == front)
        ctl["list"].setCurrentRow(1)
        ctl["restore"]()
        settle()
        check("restoring 'Top check' puts the camera back", view.getCamera() == top)
        ctl["list"].setCurrentRow(1)
        top_record = camera_ops.load_store(doc)["Top check"]["camera"]
        ctl["rename_to"]("Plan view")
        names_of(doc, ["Front check", "Plan view"])
        check("rename keeps the camera", camera_ops.load_store(doc).get("Plan view", {}).get("camera") == top_record)
        ctl["list"].setCurrentRow(0)
        shot("named-views-dialog.png", dialog)
        ctl["delete"]()
        left = names_of(doc, ["Plan view"])
        check("delete removes one view", left == ["Plan view"], left)
        dialog.close()
        saved = tmp / "views.FCStd"
        doc.saveAs(str(saved))
        FoamApp.closeDocument(doc.Name)
        reopened = FoamApp.openDocument(str(saved))
        kept = names_of(reopened)
        check("saved views survive Save and reopen", kept == ["Plan view"], kept)
        FoamApp.setActiveDocument(reopened.Name)
        FoamGui.setActiveDocument(reopened.Name)
        doc = reopened
        settle(0.8)
        view = FoamGui.activeView()

        # -- projection ---------------------------------------------------------------------
        section("UX-3 perspective / orthographic")
        persp_button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_Std_PerspectiveCamera")
        ortho_action = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_Std_OrthographicCamera")
        persp_button.click()
        settle(0.8)
        persp = view.getCameraType()
        ortho_action.trigger()
        settle(0.8)
        ortho = view.getCameraType()
        check("ribbon Perspective then Orthographic switch the camera type", ortho != persp, (persp, ortho))
        check("camera type text names them", "Orthographic" in ortho and "Perspective" in persp, (persp, ortho))

        # -- section planes -----------------------------------------------------------------
        section("UX-3 section planes")
        FoamGui.runCommand("Std_ToggleClipPlane")
        settle(1.0)
        clip = window.findChild(QtWidgets.QDialog, "Gui__Dialog__Clipping")
        check("Std_ToggleClipPlane opens FoamCAD's clipping panel", clip is not None and clip.isVisible())
        if clip is not None:
            boxes = [b for b in clip.findChildren(QtWidgets.QGroupBox) if b.isCheckable()]
            spins = [w.objectName() for w in clip.findChildren(QtWidgets.QDoubleSpinBox)]
            check("the panel has independent X, Y and Z planes (and a view-direction one)",
                  {"clipX", "clipY", "clipZ"} <= set(spins) and len(boxes) >= 3, (spins, len(boxes)))
            for box in boxes[:2]:
                box.setChecked(True)
            settle(0.5)
            check("two planes can be on together", sum(1 for b in boxes if b.isChecked()) >= 2,
                  [b.isChecked() for b in boxes])
            shot("section-planes.png", window)
            for box in boxes:
                box.setChecked(False)
        FoamGui.runCommand("Std_ToggleClipPlane")
        settle(0.5)

        # -- capture ------------------------------------------------------------------------
        section("IO-6 capture")
        from PySide6.QtGui import QImage
        png = tmp / "transparent.png"
        cv.save_image(str(png), (1280, 720), "Transparent")
        image = QImage(str(png))
        check("capture writes a 1280 x 720 PNG", (image.width(), image.height()) == (1280, 720),
              (image.width(), image.height()))
        corner = image.pixelColor(2, 2)
        check("transparent background has an alpha channel and a clear corner",
              image.hasAlphaChannel() and corner.alpha() == 0, corner.alpha())
        white = tmp / "white.png"
        cv.save_image(str(white), (1920, 1080), "White")
        image = QImage(str(white))
        check("Full HD capture is 1920 x 1080", (image.width(), image.height()) == (1920, 1080))
        check("white background reads white in the corner", image.pixelColor(2, 2).red() > 240)
        try:
            cv.save_image(str(tmp / "t.jpg"), (800, 600), "Transparent")
            check("transparent JPEG is refused", False)
        except ValueError as exc:
            check("transparent JPEG is refused with advice", "PNG" in str(exc), str(exc))
        check("save-picture renderer is a safe one",
              view_pref.GetString("SavePicture", "") in ("FramebufferObject", "GrabFramebuffer"),
              view_pref.GetString("SavePicture", ""))
        capture_dialog = cv.build_capture_dialog()
        ctl = capture_dialog._foamcad
        labels = [ctl["size"].itemText(i) for i in range(ctl["size"].count())]
        check("capture dialog offers a resolution picker with presets", any("4K" in t for t in labels), labels)
        ctl["size"].setCurrentIndex(labels.index("HD 1280 x 720"))
        ctl["background"].setCurrentText("Black")
        ctl["path"].setText(str(tmp / "dialog.png"))
        capture_dialog.show()
        settle(0.3)
        shot("capture-dialog.png", capture_dialog)
        ctl["run"]()
        settle(0.3)
        dialog_image = QImage(str(tmp / "dialog.png"))
        check("the dialog's OK writes the chosen size", (dialog_image.width(), dialog_image.height()) == (1280, 720))
        capture_dialog.close()

        # -- turntable ----------------------------------------------------------------------
        section("IO-6 turntable")
        before = view.getCamera()
        folder = tmp / "turn"
        folder.mkdir()
        cameras = []
        done = cv.run_turntable(str(folder), "turntable", 6, 360.0, (640, 360), "White",
                                progress=lambda _i, _n: cameras.append(view.getCamera()))
        names = sorted(p.name for p in folder.iterdir())
        check("turntable wrote 6 numbered PNGs", names == ["turntable_%03d.png" % i for i in range(1, 7)], names)
        first = QImage(str(folder / names[0]))
        third = QImage(str(folder / names[2]))
        def colours(image):
            return len({image.pixel(x, y) for x in range(0, image.width(), 8) for y in range(0, image.height(), 8)})

        # BUG-2434 build-3 evidence: distinct cameras 1 = the camera never moved; colours 1 = a blank render;
        # 6 cameras and several colours with equal frames = a render that ignores the camera.
        print("[INFO] turntable cameras distinct: %d of %d; frame 1 colours %d, frame 3 colours %d; save method %s" % (
            len(set(cameras)), len(cameras), colours(first), colours(third),
            FoamApp.ParamGet(cv.SAVE_PICTURE_PATH).GetString("SavePicture", "")), flush=True)
        block = doc.getObject("Block")
        print("[INFO] turntable: Block %s visible %s; frame sizes %s %s; camera before %r" % (
            block is not None, getattr(getattr(block, "ViewObject", None), "Visibility", None),
            (first.width(), first.height()), (third.width(), third.height()), before[:160]), flush=True)
        check("frames differ (the camera moved)", first != third)
        check("camera restored afterwards", view.getCamera() == before)

        # -- frame time ---------------------------------------------------------------------
        section("UX-0.8 frame-time chip")
        from Gui import frame_sampler as fs
        chip = window.findChild(QtWidgets.QLabel, "FoamCADFrameTime")
        control = fs._CONTROL
        check("status bar has the frame-time chip, hidden by default", chip is not None and not chip.isVisible())
        control["action"].setChecked(True)
        settle(0.3)
        for _ in range(30):
            view.viewRotateLeft()
            settle(0.05)
        control["refresh"]()
        check("chip shows a reading after the view redraws", chip.isVisible() and "fps" in chip.text(), chip.text())
        shot("frame-time-chip.png", window.statusBar())
        control["action"].setChecked(False)
        settle(0.2)
        check("toggling off hides the chip and detaches the probe", not chip.isVisible() and not control["probe"].attached)

        # -- simple mode ----------------------------------------------------------------------
        section("UX-0.10 simple mode")
        layout = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout")
        was = layout.GetString("Preset", "all")
        layout.SetString("Preset", "simple")
        tabs._foamcad_layout_apply()
        settle(0.5)
        shown = [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)]
        check("simple mode shows exactly Sketch, Design, Display, Assembly, Measure",
              sorted(shown) == sorted(["Sketch", "Design", "Display", "Assembly", "Measure"]), shown)
        shot("simple-mode.png", tabs)
        layout.SetString("Preset", was)
        tabs._foamcad_layout_apply()
        settle(0.4)
        shown_all = [tabs.tabText(i) for i in range(tabs.count()) if tabs.isTabVisible(i)]
        check("back to all tools shows more than five tabs", len(shown_all) > 5, shown_all)

        # -- F1 help ------------------------------------------------------------------------
        section("UX-9 F1 help")
        from Gui import command_help as ch
        for index in range(tabs.count()):
            if tabs.tabText(index) == "Design":
                tabs.setCurrentIndex(index)
        settle(0.6)
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Fillet") \
            or window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Pull")
        check("a Design ribbon button exists for the F1 check", button is not None)
        if button is not None and active("F1 on a ribbon button opens its help"):
            button.setFocus()
            settle(0.2)
            QtTest.QTest.keyClick(button, QtCore.Qt.Key_F1)
            settle(0.6)
            box = window.findChild(QtWidgets.QMessageBox, "FoamCADCommandHelp")
            check("F1 on a ribbon button opens its help", box is not None)
            if box is not None:
                text = box.text()
                check("help names the place and the operation", " > " in text and "Operation:" in text,
                      text.splitlines()[0])
                shot("f1-help.png", box)
                box.close()
                settle(0.2)

        # -- shortcut conflicts ---------------------------------------------------------------
        section("UX-9 shortcut conflicts")
        from Gui import shortcuts
        rows = shortcuts.rows()
        clashes = shortcuts.find_conflicts(rows)
        check("shortcuts.rows() lists commands", len(rows) > 50, len(rows))
        check("find_conflicts runs on the live table", isinstance(clashes, dict), sorted(clashes)[:6])
        dlg = shortcuts.build_assign_dialog(window, "Std_Save")
        dlg._foamcad_editor.setKeySequence(QtGui.QKeySequence("Ctrl+C"))
        dlg.show()
        settle(0.3)
        status = dlg._foamcad_status.text()
        check("assigning Ctrl+C to Save is flagged against Copy", "Already used by" in status and "Copy" in status,
              status[:200])
        shot("shortcut-conflict.png", dlg)
        dlg.close()

        # -- ribbon customisation -------------------------------------------------------------
        section("UX-9 customise ribbon")
        from Gui import ribbon_customize as rc
        params.GetString("Layout", "")
        dlg = rc.build_dialog(tabs, window)
        dlg.show()
        settle(0.3)
        tab_item, item = dlg._foamcad_items["Display/Region Display"]
        from PySide6 import QtCore as qc
        item.setCheckState(0, qc.Qt.Unchecked)
        dlg._foamcad_accept()
        settle(0.5)
        saved_hidden = FoamApp.ParamGet(rc.PREF_PATH).GetString(rc.PREF_KEY, "")
        check("hidden group is saved in the preference", "Display/Region Display" in saved_hidden, saved_hidden)
        group = window.findChild(QtWidgets.QWidget, "FoamCADRibbonGroup_Display_RegionDisplay")
        for index in range(tabs.count()):
            if tabs.tabText(index) == "Display":
                tabs.setCurrentIndex(index)
        settle(0.5)
        check("the Region Display group is hidden on the Display tab", group is not None and not group.isVisible(),
              group.objectName() if group else "group widget not found")
        shot("ribbon-customised.png", tabs)
        dlg2 = rc.build_dialog(tabs, window)
        check("reopened dialog shows it unticked",
              dlg2._foamcad_items["Display/Region Display"][1].checkState(0) == qc.Qt.Unchecked)
        dlg2._foamcad_items["Display/Region Display"][1].setCheckState(0, qc.Qt.Checked)
        dlg2._foamcad_accept()
        settle(0.5)
        check("showing it again restores the group", group is not None and group.isVisible())

        # -- accessibility ------------------------------------------------------------------
        section("UX-10 accessibility")
        from Gui import accessibility as ax
        before_sel = view_pref.GetUnsigned("SelectionColor", 0x1CAD1CFF)
        ax.apply("high-contrast", window)
        settle(0.8)
        window_colour = app.palette().color(QtGui.QPalette.Window).name().upper()
        check("high contrast paints a black window palette", window_colour == "#000000", window_colour)
        shot("high-contrast.png")
        ax.apply("colour-blind", window)
        settle(0.5)
        check("colour-blind sets the 3D selection colour to Okabe-Ito orange",
              view_pref.GetUnsigned("SelectionColor", 0) == ax._packed("#E69F00"),
              hex(view_pref.GetUnsigned("SelectionColor", 0)))
        shot("colour-blind.png")
        ax.apply("default", window)
        settle(0.5)
        check("default restores the user's selection colour",
              view_pref.GetUnsigned("SelectionColor", 0) == before_sel, hex(view_pref.GetUnsigned("SelectionColor", 0)))

        # -- update check -------------------------------------------------------------------
        section("UX-8 update check")
        from Gui import update_check as uc
        feed = tmp / "feed.json"
        feed.write_text(json.dumps({"version": "99.0.0", "url": "file:///download"}), encoding="utf-8")
        check("off by default: no contact", uc.check(False, feed.as_uri(), "0.0.1")["status"] == "disabled")
        newer = uc.check(True, feed.as_uri(), "0.0.1")
        check("enabled with a file feed reports a newer version", newer["status"] == "newer", newer)
        check("missing feed is reported, not raised",
              uc.check(True, (tmp / "none.json").as_uri(), "0.0.1")["status"] == "unreachable")
        check("preference default is off", params.GetBool("UpdateCheckEnabled", False) is False)

        # -- Cut (BUG-366) --------------------------------------------------------------------
        section("BUG-366 Cut")
        cut = FoamGui.Command.get("FoamCAD_CutToClipboard")
        key_action = window.findChild(QtGui.QAction, "FoamCADCutShortcut")
        stock_keys = [a.shortcut().toString() for a in FoamGui.Command.get("Std_Cut").getAction()]
        check("Ctrl+X is carried by FoamCAD's Cut action", key_action is not None
              and key_action.shortcut().toString() == "Ctrl+X", key_action)
        check("the stock Cut action gave the key up", "Ctrl+X" not in stock_keys, stock_keys)
        extra = doc.getObject("Block")
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(extra)
        settle(0.3)
        view.getViewer if hasattr(view, "getViewer") else None
        mdi_widget = view.graphicsView() if hasattr(view, "graphicsView") else None
        target = mdi_widget or window
        cut_active = active("Ctrl+X in the 3D view cuts the selected body")
        target.setFocus()
        settle(0.2)
        print("[INFO] Ctrl+X: focus %s, Cut active %s, selection %s, active window %s" % (
            type(QtWidgets.QApplication.focusWidget()).__name__, getattr(cut, "isActive", lambda: None)() if cut is not None else None,
            [o.Name for o in FoamGui.Selection.getSelection()],
            type(QtWidgets.QApplication.activeWindow()).__name__), flush=True)
        if cut_active:
            QtTest.QTest.keyClick(target, QtCore.Qt.Key_X, QtCore.Qt.ControlModifier)
            settle(1.0)
            _idle_end = time.time() + 5.0
            while doc.getObject("Block") is not None and time.time() < _idle_end:
                settle(0.2)
            check("Ctrl+X in the 3D view cuts the selected body", doc.getObject("Block") is None)
            FoamGui.runCommand("Std_Undo") if False else doc.undo()
            settle(0.5)

        tree_ok = False
        tree = None
        visible_trees = [w for w in window.findChildren(QtWidgets.QTreeWidget)
                         if w.isVisible() and w.topLevelItemCount()]
        # the model tree (the core tree widget), not a FoamCAD dock's list that happens to come first
        tree = next((w for w in visible_trees if w.metaObject().className() == "Gui::TreeWidget"), None)
        print("[INFO] visible trees %s" % [(w.metaObject().className(), w.objectName()) for w in visible_trees],
              flush=True)
        if tree is not None:
            check("model tree found", True)
            doc_item = tree.topLevelItem(0)
            leaf = doc_item.child(0) if doc_item.childCount() else doc_item
            tree.setCurrentItem(leaf)
            FoamGui.Selection.clearSelection()
            if doc.getObject("Block"):
                FoamGui.Selection.addSelection(doc.getObject("Block"))
            settle(0.3)
            seen = {}

            poll = QtCore.QTimer()
            poll.setInterval(100)

            def read_menu():
                # BUG-3248 follow-up: polled, not one read at 900 ms (the menu came up later in 1 of 3 runs)
                seen["polls"] = seen.get("polls", 0) + 1
                menu = app.activePopupWidget() or next(
                    (w for w in _qt_live.top_level_widgets() if isinstance(w, QtWidgets.QMenu) and w.isVisible()), None)
                if menu is not None and menu.actions():
                    seen["texts"] = [a.text().replace("&", "") for a in menu.actions()]
                    menu.close()
                    poll.stop()
                elif seen["polls"] > 60:
                    poll.stop()

            poll.timeout.connect(read_menu)
            poll.start()
            point = tree.visualItemRect(leaf).center()
            QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.RightButton, QtCore.Qt.NoModifier, point)
            context = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, point, tree.viewport().mapToGlobal(point))
            if "texts" not in seen:
                app.sendEvent(tree.viewport(), context)
            for _ in range(30):
                if "texts" in seen or not poll.isActive():
                    break
                settle(0.2)
            poll.stop()
            texts = seen.get("texts", [])
            check("tree context menu opened", bool(texts), texts[:5])
            if texts:
                cuts = [t for t in texts if t.startswith("Cut")]
                check("tree menu has exactly one Cut", len(cuts) == 1, cuts)
                # the stock Std_Cut and the facade Cut are both labelled "Cut"; the object name decides
        else:
            check("model tree found", False)

        # -- preferences icon (BUG-267) -----------------------------------------------------------
        section("BUG-267 preferences icon")
        check("preferences-foamcad icon is registered", FoamGui.isIconCached("preferences-foamcad"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            from Gui import accessibility as ax2
            ax2.apply("default")
        except Exception:
            pass
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
    print("A10 UX SHELL GUI: %d pass, %d fail, %d skipped (window not active; rerun)" % (passed, failed, skipped),
          flush=True)
    return 1 if failed else 0  # a skipped row asked for a rerun: gui_evidence makes the session INCONCLUSIVE


if __name__ in ("__main__", "a10_ux_shell_gui_check"):
    sys.exit(main())
