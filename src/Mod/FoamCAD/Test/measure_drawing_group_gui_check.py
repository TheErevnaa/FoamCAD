# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py (wave E, BUG-1094): the Measure tab's Drawing group
never shows next to the Drawing tab.

All tools: the Drawing tab shows, so the Measure Drawing group is hidden. Simple and Compact
(Drawing tab hidden): the group shows on the Measure tab. A user-hidden group stays hidden and
the automatic hide is never written to the HiddenGroups preference.
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import ribbon_customize as rc
    from Gui.layout_context import tab_key

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    layout = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout")
    was = layout.GetString("Preset", "all")
    hidden_pref = FoamApp.ParamGet(rc.PREF_PATH).GetString(rc.PREF_KEY, "")
    try:
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        group = window.findChild(QtWidgets.QWidget, "FoamCADRibbonGroup_Measure_Drawing")
        check("ribbon tabs and the Measure Drawing group exist", tabs is not None and group is not None)

        def index_of(label):
            return next(i for i in range(tabs.count()) if tab_key(tabs, i) == label)

        def preset(mode):
            layout.SetString("Preset", mode)
            tabs.setCurrentIndex(index_of("Measure"))  # currentChanged re-applies the layout
            tabs._foamcad_layout_apply()
            settle(0.5)
            return tabs.isTabVisible(index_of("Drawing")), tabs.isTabVisible(index_of("Measure"))

        drawing, measure = preset("all")
        check("All tools: Drawing tab shows and the Measure Drawing group is hidden",
              drawing and measure and not group.isVisible(), (drawing, measure, group.isVisible()))
        drawing, measure = preset("simple")
        check("Simple: Drawing tab hidden and the Measure Drawing group shows",
              not drawing and measure and group.isVisible(), (drawing, measure, group.isVisible()))
        drawing, measure = preset("compact")
        check("Compact on Measure: Drawing tab hidden and the Measure Drawing group shows",
              not drawing and measure and group.isVisible(), (drawing, measure, group.isVisible()))
        drawing, measure = preset("all")
        check("back to All tools hides the group again", drawing and not group.isVisible(), group.isVisible())
        check("the automatic hide is not saved as a user-hidden group",
              "Measure/Drawing" not in FoamApp.ParamGet(rc.PREF_PATH).GetString(rc.PREF_KEY, ""))
        others = [w for w in window.findChildren(QtWidgets.QWidget)
                  if w.objectName().startswith("FoamCADRibbonGroup_Measure_") and w is not group]
        check("the other Measure groups still show", bool(others) and all(w.isVisible() for w in others),
              [w.objectName() for w in others if not w.isVisible()])
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        layout.SetString("Preset", was)
        FoamApp.ParamGet(rc.PREF_PATH).SetString(rc.PREF_KEY, hidden_pref)
        try:
            tabs._foamcad_layout_apply()
        except Exception:
            pass
    print("MEASURE DRAWING GROUP GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "measure_drawing_group_gui_check"):
    sys.exit(main())
