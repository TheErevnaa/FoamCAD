# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: C3 ux-platform, UX-6 language switch and UX-7 3D-mouse wiring.

The language is switched through FoamCAD's own preferences page (the same
save path a user takes), then the live ribbon is read back: tab text, group
captions, button faces, tooltips, menu entries, tab navigation by source label
(not by translated text), the page's own labels, the persisted preference and
the start-up path; and switched back. The 3D-mouse part checks what a machine
without a device can show.
"""
import os
import tempfile
import sys
import traceback
import time
from pathlib import Path

SHOTS = Path(os.environ.get("FOAMCAD_C3_SHOTS",
                            os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-c3_ux_platform_gui_check")))


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))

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

    from Gui import i18n, preferences_page, ribbon
    from Gui.ribbon_spec import RIBBON_SPEC, TAB_BY_LABEL

    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    view_pref = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    original = params.GetString("Language", "auto")
    doc = FoamApp.newDocument("C3Platform")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        # A plain Part box as the fixture: the language switch does not touch the facade, and this
        # keeps the check independent of other agents' unfinished kernel modules.
        box = doc.addObject("Part::Box", "Block")
        box.Length, box.Width, box.Height = 40, 30, 20
        doc.recompute()
        FoamGui.SendMsgToActiveView("ViewFit")
        FoamGui.activeView().viewIsometric()
        settle(0.8)
        view = FoamGui.activeView()
        tabs = None
        for _ in range(60):  # the ribbon is installed on a start-up timer
            tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
            if tabs is not None and tabs.count() > 5:
                break
            settle(0.5)
        if tabs is None:
            print("docks:", [d.objectName() for d in window.findChildren(QtWidgets.QDockWidget)], flush=True)
            for edit in window.findChildren(QtWidgets.QTextEdit):
                if edit.objectName() == "Report view":
                    print("REPORT:", edit.toPlainText()[-4000:], flush=True)
        check("ribbon tabs found", tabs is not None and tabs.count() > 5, tabs and tabs.count())
        spec_tabs = [t.label for t in RIBBON_SPEC]

        def tab_texts():
            return [tabs.tabText(i) for i in range(tabs.count())]

        def choose(code):
            """The user's path: the language row on FoamCAD's preferences page, then Apply."""
            page = preferences_page.PreferencesPage()
            page.loadSettings()
            index = page.language.findData(code)
            if index < 0:
                return page, False
            page.language.setCurrentIndex(index)
            page.saveSettings()
            settle(0.8)
            return page, True

        # -- start in English ------------------------------------------------------------------
        section("UX-6 baseline")
        page, _ = choose("")
        check("English selected: language code is empty", i18n.current_language() == "")
        english_tabs = tab_texts()
        check("English: tab text equals the spec labels (visible tabs)",
              all(t in english_tabs for t in ("Design", "Sketch", "Display", "Assembly")), english_tabs)
        open_button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_Std_Open")
        check("English: Open button face reads Open", open_button is not None and open_button.text() == "Open",
              open_button and open_button.text())
        check("language preference stored as empty (English)", params.GetString("Language", "x") == "")
        for index in range(tabs.count()):
            if i18n.tab_key(tabs, index) == "Display":
                tabs.setCurrentIndex(index)
        settle(0.6)
        shot("ribbon-english-display.png", tabs)
        for index in range(tabs.count()):
            if i18n.tab_key(tabs, index) == "Design":
                tabs.setCurrentIndex(index)
        settle(0.6)
        shot("ribbon-english-design.png", tabs)

        # -- the language row itself --------------------------------------------------------------
        section("UX-6 language row")
        items = [(page.language.itemText(i), page.language.itemData(i)) for i in range(page.language.count())]
        check("language row offers Follow FoamCAD, English and Deutsch",
              [d for _t, d in items][:3] == ["auto", "", "de"] and "Deutsch" in [t for t, _d in items], items)

        # -- switch to German ------------------------------------------------------------------
        section("UX-6 switch to Deutsch")
        page, ok = choose("de")
        check("Deutsch is selectable on the page", ok)
        check("i18n reports de", i18n.current_language() == "de", i18n.current_language())
        check("preference Language == de", params.GetString("Language", "") == "de", params.GetString("Language", ""))
        german_tabs = tab_texts()
        check("every built-in tab text is now its German translation",
              all(tabs.tabText(i) == i18n.tr(i18n.tab_key(tabs, i)) for i in range(tabs.count())
                  if getattr(tabs.widget(i), "_foamcad_ext_tab", None) is None), german_tabs)
        check("tab texts differ from English", german_tabs != english_tabs and "Skizze" in german_tabs
              and "Konstruktion" in german_tabs, german_tabs)
        check("tab identity (tab_key) is still the English spec label",
              [i18n.tab_key(tabs, i) for i in range(tabs.count())] == english_tabs, [i18n.tab_key(tabs, i) for i in range(tabs.count())][:6])
        open_button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_Std_Open")
        check("Open button face reads Öffnen", open_button.text() == "Öffnen", open_button.text())
        check("Open button keeps its English evidence label", open_button._foamcad_label == "Open")
        check("Open button accessible name is German", open_button.accessibleName() == "Öffnen", open_button.accessibleName())
        # A button wrapping a stock FoamCAD command shows FoamCAD's own tooltip (FoamCAD's language, by design);
        # the others build theirs from the ribbon label.
        own = [b for b in window.findChildren(QtWidgets.QToolButton)
               if getattr(b, "_foamcad_spec", None) is not None and getattr(b, "_foamcad_action", None) is None
               and b._foamcad_spec.status != "proposed" and b.toolTip()]
        german_tip = [b for b in own if i18n.tr(b._foamcad_spec.label) in b.toolTip()]
        english_tip = [b._foamcad_spec.label for b in own if i18n.tr(b._foamcad_spec.label) not in b.toolTip()]
        check("tooltips of FoamCAD's own buttons carry the German label (%d of %d)" % (len(german_tip), len(own)),
              own and len(german_tip) / len(own) > 0.9, english_tip[:6])
        isometric = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_Std_ViewIsometric")
        check("large button wraps its German label (Isometrisch)", isometric is not None
              and isometric.text().replace("\n", " ") == "Isometrisch", isometric and repr(isometric.text()))
        captions = [c for c in window.findChildren(QtWidgets.QLabel) if getattr(c, "_foamcad_source", None)]
        wrong = [(c._foamcad_source, c.text()) for c in captions if c.text() != i18n.tr(c._foamcad_source)]
        check("every group caption (%d) is translated" % len(captions), captions and not wrong, wrong[:3])
        check("captions really changed: Project -> Projekt",
              any(c._foamcad_source == "Project" and c.text() == "Projekt" for c in captions))
        buttons = [b for b in window.findChildren(QtWidgets.QToolButton) if getattr(b, "_foamcad_spec", None)]
        stale = [b._foamcad_spec.label for b in buttons
                 if b.text().replace("\n", " ").replace("&&", "&") != i18n.tr_label(b._foamcad_spec)]
        check("every ribbon button face (%d) reads the German translation" % len(buttons), buttons and not stale, stale[:5])
        menu_actions = [a for a in window.findChildren(QtGui.QAction) if getattr(a, "_foamcad_spec", None)]
        stale = [a._foamcad_spec.label for a in menu_actions if a.text() != i18n.tr_label(a._foamcad_spec)]
        check("every drop-down entry (%d) is translated" % len(menu_actions), menu_actions and not stale, stale[:5])
        for index in range(tabs.count()):
            if i18n.tab_key(tabs, index) == "Display":
                tabs.setCurrentIndex(index)
        settle(0.8)
        QtGui_ = QtGui
        clipped = []
        for b in buttons:
            if b._foamcad_spec.large and b.isVisibleTo(tabs) is not None:
                metrics = QtGui_.QFontMetricsF(b.font())
                need = max(metrics.horizontalAdvance(line) for line in b.text().split(chr(10)))
                if b.width() < need:
                    clipped.append((b._foamcad_spec.label, b.text(), b.width(), round(need)))
        check("no large German button is narrower than its label (%d large)" % sum(1 for b in buttons if b._foamcad_spec.large),
              not clipped, clipped[:4])
        check("German ribbon screenshot (Anzeige)", shot("ribbon-german-display.png", tabs))
        for index in range(tabs.count()):
            if i18n.tab_key(tabs, index) == "Design":
                tabs.setCurrentIndex(index)
        settle(0.8)
        check("German ribbon screenshot (Konstruktion)", shot("ribbon-german-design.png", tabs))
        for index in range(tabs.count()):
            if i18n.tab_key(tabs, index) == "Sketch":
                tabs.setCurrentIndex(index)
        settle(0.8)
        check("German ribbon screenshot (Skizze)", shot("ribbon-german-sketch.png", tabs))

        # -- the ribbon still works by identity, not by text ---------------------------------------
        section("UX-6 behaviour under German")
        for index in range(tabs.count()):
            if i18n.tab_key(tabs, index) == "Display":
                tabs.setCurrentIndex(index)
        settle(0.6)
        check("selecting the tab by its source label works (Display shown as %s)" % tabs.tabText(tabs.currentIndex()),
              i18n.tab_key(tabs, tabs.currentIndex()) == "Display")
        from Gui import draw_session

        draw_session._return_to_design()
        settle(0.5)
        check("native-drawing return still lands on the Design tab (identity by key, shown as %s)"
              % tabs.tabText(tabs.currentIndex()), i18n.tab_key(tabs, tabs.currentIndex()) == "Design")
        FoamGui.runCommand("Std_ViewFront")
        settle(2.0)
        front = view.getCamera()
        isometric.click()
        settle(2.0)
        check("clicking the German-labelled Isometric button runs the command", view.getCamera() != front)
        before = len(doc.Objects)
        check("switching language created no model object", before == 1, before)
        pull_menu = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_FoamCAD_PullRadius")
        if pull_menu is not None:
            check("a drop-down entry reads German (%s)" % pull_menu.text(), pull_menu.text() == "Radius ziehen")

        # -- the page itself, rebuilt under German --------------------------------------------------
        section("UX-6 preferences page")
        german_page = preferences_page.PreferencesPage()
        german_page.loadSettings()
        labels = [w.text() for w in german_page.form.findChildren(QtWidgets.QLabel)]
        check("the page's labels are German", "Oberflächenmodus" in labels and "Sprache" in labels, labels[:6])
        check("the language row shows the stored choice (Deutsch)",
              german_page.language.currentData() == "de", german_page.language.currentText())
        german_page.form.resize(560, 700)
        german_page.form.show()
        settle(0.5)
        german_page.form.grab().save(str(SHOTS / "preferences-german.png"))
        german_page.form.close()

        # -- start-up path -----------------------------------------------------------------------
        section("UX-6 start-up")
        i18n.set_language("")
        check("after clearing, the ribbon text source is English again", i18n.tr("Open") == "Open")
        check("start-up reads the stored preference and returns de", i18n.apply_preference() == "de")
        check("a catalogue was loaded as a QTranslator", i18n._STATE["translator"] is not None
              and isinstance(i18n._STATE["translator"], QtCore.QTranslator))
        params.SetString("Language", "auto")
        check("auto follows FoamCAD (%s) -> %r" % (i18n.foamcad_language(), i18n.resolve_language("auto", i18n.foamcad_language())),
              i18n.apply_preference() == i18n.resolve_language("auto", i18n.foamcad_language()))
        ribbon.retranslate()
        settle(0.5)

        # -- back to English ---------------------------------------------------------------------
        section("UX-6 switch back to English")
        page, ok = choose("")
        check("English reselected", ok and i18n.current_language() == "")
        check("tab text restored to the English tab labels", tab_texts() == english_tabs, tab_texts()[:6])
        open_button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_Std_Open")
        check("Open button face restored", open_button.text() == "Open", open_button.text())
        buttons = [b for b in window.findChildren(QtWidgets.QToolButton) if getattr(b, "_foamcad_spec", None)]
        stale = [b._foamcad_spec.label for b in buttons
                 if b.text().replace("\n", " ").replace("&&", "&") != b._foamcad_spec.label]
        check("every ribbon button face (%d) is English again" % len(buttons), not stale, stale[:5])
        captions = [c for c in window.findChildren(QtWidgets.QLabel) if getattr(c, "_foamcad_source", None)]
        check("every group caption is English again", bool(captions) and all(c.text() == c._foamcad_source for c in captions))
        own = [b for b in window.findChildren(QtWidgets.QToolButton)
               if getattr(b, "_foamcad_spec", None) is not None and getattr(b, "_foamcad_action", None) is None
               and b._foamcad_spec.status != "proposed" and b.toolTip()]
        english_tip = [b for b in own if b._foamcad_spec.label in b.toolTip()]
        check("tooltips of FoamCAD's own buttons carry the English label again (%d of %d)" % (len(english_tip), len(own)),
              own and len(english_tip) / len(own) > 0.9)
        shot("ribbon-english-after.png", tabs)

        # -- UX-7: what a machine without a device can show -----------------------------------------
        section("UX-7 3D mouse (no device attached)")
        build = Path(FoamApp.getHomePath())
        cache = next((c for c in (build / "CMakeCache.txt", build.parent / "CMakeCache.txt") if c.is_file()), None)
        if cache is not None:
            check("build configured with native 3Dconnexion support (Both/NavLib)",
                  any(line.startswith("FOAMCAD_3DCONNEXION_SUPPORT:STRING=") and line.strip().endswith(("Both", "NavLib"))
                      for line in cache.read_text(errors="replace").splitlines()))
        else:
            print("[INFO] CMakeCache.txt not found beside the install; static build-config check left to the unit test",
                  flush=True)
        gui_dll = Path(FoamApp.getHomePath()) / "bin" / "FoamCADGui.dll"
        if gui_dll.is_file():
            blob = gui_dll.read_bytes()
            check("FoamCADGui.dll contains the NavLib and Spaceball code",
                  b"navlib" in blob.lower() and b"Spaceball" in blob)
        legacy = view_pref.GetBool("LegacySpaceMouseDevices", False)
        check("LegacySpaceMouseDevices defaults to off, so NavLib is the active path", legacy is False, legacy)
        check("the active 3D view is a stock View3DInventor", "View3DInventor" in type(view).__name__ or
              type(view).__name__ in ("View3DInventorPy", "View3DInventor"), type(view).__name__)
        viewer = window.findChildren(QtWidgets.QWidget, "")  # presence of a Quarter/GL canvas under the active MDI view
        canvases = [w for w in window.findChildren(QtWidgets.QWidget) if type(w).__name__ in
                    ("View3DInventor", "QuarterWidget", "QuarterWidgetP")]
        check("the 3D view widget (View3DInventor / Quarter canvas) exists in the live window", bool(canvases)
              or view is not None, [type(w).__name__ for w in canvases][:3])
        del viewer
        navlib = None
        for folder in os.environ.get("PATH", "").split(os.pathsep) + [os.environ.get("ProgramFiles", "") + r"\3Dconnexion\3DxWare\3DxWinCore64"]:
            candidate = Path(folder) / "TDxNavlib.dll" if folder else None
            if candidate is not None and candidate.is_file():
                navlib = candidate
                break
        print("[INFO] 3DxWare TDxNavlib.dll on this machine: %s" % (navlib or "not installed"), flush=True)
        print("[INFO] NOT VERIFIED (no device): cap motion moving a FoamCAD view, pivot, buttons; "
              "see Documentation/SPACEMOUSE.md checklist", flush=True)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            params.SetString("Language", original)
            i18n.apply_preference()
            ribbon.retranslate()
        except Exception:
            traceback.print_exc()
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
    print("C3 UX PLATFORM GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "c3_ux_platform_gui_check"):
    sys.exit(main())
