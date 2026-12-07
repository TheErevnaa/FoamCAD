# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the Parameters ribbon reaches
PARAM.REPLACE and PARAM.UNREGISTER.

Register Parameter's drop-down holds Edit Definition (PARAM.REPLACE) and
Unregister (PARAM.UNREGISTER). This presses both entries on a registered
parameter and checks the model through the panel's own rows.

    python Distribution/gui_evidence.py --script Test/param_ribbon_gui_check.py
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from foamcad.facade import Quantity
    from Gui import panel_param

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def tab(label):
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None:
            for index in range(tabs.count()):
                if tabs.tabText(index) == label:
                    tabs.setCurrentIndex(index)
        settle()

    def press(name):
        action = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + name)
        ok = action is not None and action.isEnabled()
        check("ribbon menu entry %s is there and enabled" % name, ok)
        if ok:
            action.trigger()
        settle(1.0)

    def rows():
        return {r["display_name"]: r for r in panel_param.parameter_rows()}

    def ribbon_enabled(name):
        """The ribbon control's own enabled state, a button or a drop-down entry."""
        widget = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
        if widget is None:
            widget = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + name)
        return None if widget is None else widget.isEnabled()

    needs_parameter = ("FoamCAD_ParamRegenerate", "FoamCAD_ParamSet")
    doc = FoamApp.newDocument("ParamRibbonGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        tab("Parameters")
        settle(1.5)
        for name in needs_parameter:
            check("%s is disabled with no parameter (%s)" % (name, ribbon_enabled(name)),
                  ribbon_enabled(name) is False)
        FoamGui.Selection.clearSelection()
        settle(1.5)
        from job_wait import resolve  # A-D5: a scheduled command returns a pending Receipt; settle it before reading
        result = resolve(commands.invoke("PARAM.REGISTER", name="Span", type="continuous", dimension="length",
                                 unit="mm", value=Quantity(40.0, "mm"), minimum=Quantity(5.0, "mm")))
        check("fixture: Span registered", result is not None and result.succeeded)
        # BUG-383: no selection or document signal follows; the command itself must refresh.
        settle(1.5)
        for name in needs_parameter:
            check("BUG-383: %s is enabled after Register, no selection change (%s)"
                  % (name, ribbon_enabled(name)), ribbon_enabled(name) is True)

        # A6-12: Edit Definition and Unregister are forms inside the Parameters panel, not modal dialogs; the
        # check types into the form and clicks its OK, then lets the scheduled PARAM command finish (E3-2).
        from job_wait import wait_idle

        def inline_form():
            return getattr(panel_param.show_parameters_panel(), "_foamcad_inline", None)

        def click_ok(form):
            box = form.findChild(QtWidgets.QDialogButtonBox)
            QtTest.QTest.mouseClick(box.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
            settle(0.5)
            wait_idle(60)
            settle(0.5)

        press("FoamCAD_ParamReplace")
        form = inline_form()
        check("Edit Definition opens its form in the Parameters panel, no modal",
              form is not None and form.isVisible() and app.activeModalWidget() is None)
        if form is not None:
            maximum = form._foamcad_fields["maximum"]
            maximum.setFocus()
            maximum.selectAll()
            QtTest.QTest.keyClicks(maximum, "90")
            click_ok(form)
        span = rows().get("Span", {})
        check("Edit Definition stored maximum 90 mm through PARAM.REPLACE (%s)" % span.get("maximum"),
              "90" in str(span.get("maximum")))

        press("FoamCAD_ParamUnregister")
        form = inline_form()
        check("Unregister opens its confirmation in the Parameters panel, no modal",
              form is not None and form.isVisible() and app.activeModalWidget() is None)
        if form is not None:
            click_ok(form)
        check("Unregister removed Span through PARAM.UNREGISTER (%s)" % sorted(rows()),
              "Span" not in rows())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("PARAM RIBBON GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "param_ribbon_gui_check"):
    sys.exit(main())
