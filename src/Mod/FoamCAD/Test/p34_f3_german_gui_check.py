# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4720, the Ribbon tabs page and the F1 help box in German.

    python Distribution/gui_evidence.py --script Test/p34_f3_german_gui_check.py

Rows (one [PASS]/[FAIL] line each):
  P   with the language set to Deutsch on the preferences page, every tab line on the Ribbon tabs page and
      its hover tip differ from their English source;
  H   the F1 help box of IFC Import, Pull and Assign Material: the long text and every parameter line differ
      from the English box, and the parameter names stay as they are typed.
Pictures of the page and the boxes go to the folder ``F3_OUT`` names (default: the temporary folder). The
language is put back at the end.
"""
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

COMMANDS = ("FoamCAD_ImportIfc", "FoamCAD_Pull", "FoamCAD_MaterialAssign")


def main():
    import FoamGui
    from PySide6 import QtWidgets

    from Gui import command_help, i18n, preferences_page
    from Gui import ribbon_tabs_page as rtp

    out = Path(os.environ.get("F3_OUT") or tempfile.mkdtemp(prefix="p34_f3_"))
    out.mkdir(parents=True, exist_ok=True)
    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def choose(code):
        page = preferences_page.PreferencesPage()
        page.loadSettings()
        index = page.language.findData(code)
        if index < 0:
            return False
        page.language.setCurrentIndex(index)
        page.saveSettings()
        settle(1.5)
        return True

    def box_text(action, name):
        box = command_help.show_help(action)
        settle(0.8)
        text = box.text() if box is not None else ""
        if box is not None:
            box.grab().save(str(out / ("f1-%s-%s.png" % (action, name))))
            box.close()
            settle(0.3)
        return text

    original = i18n.preference_value()
    try:
        check("the language is English first", choose("") and i18n.current_language() == "")
        english = {action: box_text(action, "en") for action in COMMANDS}
        check("the language is Deutsch", choose("de") and i18n.current_language() == "de", i18n.current_language())

        # ------------------------------------------------------------------ P: the Ribbon tabs page
        page = rtp.RibbonTabsPage()
        page.loadSettings()
        page.form.resize(max(page.form.width(), 1000), max(page.form.height(), 760))
        page.form.show()
        settle(0.8)
        page.form.grab().save(str(out / "ribbon-tabs-page-de.png"))
        ticks = [t for t in page.form.findChildren(QtWidgets.QCheckBox)
                 if t.objectName().startswith("FoamCADRibbonTab_")]
        same_line, same_tip, shown = [], [], []
        for tick in ticks:
            key = tick.objectName().replace("FoamCADRibbonTab_", "")
            line = page.form.findChild(QtWidgets.QLabel, "FoamCADRibbonTabLine_" + key)
            source = rtp.tab_line(key)
            shown.append((key, line.text() if line is not None else None))
            if line is None or not line.text() or line.text() == source[0]:
                same_line.append(key)
            if source[1] and source[1] in (tick.toolTip() + (line.toolTip() if line is not None else "")):
                same_tip.append(key)
        print("page lines: %r" % shown, flush=True)
        check("P: the page lists the 17 tabs", len(ticks) == 17, len(ticks))
        check("P: every tab line is German", not same_line, same_line)
        check("P: every hover tip is German", not same_tip, same_tip)
        page.form.close()

        # ------------------------------------------------------------------ H: the F1 help box
        for action in COMMANDS:
            en, de = english[action], box_text(action, "de")
            print("F1 %s en: %s" % (action, " | ".join(en.splitlines())), flush=True)
            print("F1 %s de: %s" % (action, " | ".join(de.splitlines())), flush=True)
            tip = str(FoamGui.Command.get(action).getInfo().get("toolTip", "") or "")
            entry = command_help.help_for(action)
            rows = command_help.shown_parameters(entry["operation"])
            check("H %s: the box opens in both languages" % action, bool(en) and bool(de))
            check("H %s: the title line is German" % action, de.splitlines()[:1] != en.splitlines()[:1],
                  de.splitlines()[:1])
            long_en = [line for line in en.splitlines() if len(line) > 60 and not line.startswith("  ")]
            check("H %s: no long text line of the English box is in the German one" % action,
                  long_en and not [line for line in long_en if line in de.splitlines()],
                  [line[:60] for line in long_en if line in de.splitlines()])
            english_rows = [row["name"] for row in rows
                            if any(c.isalpha() for c in row["description"]) and row["description"] in de]
            check("H %s: every parameter line is German (%d parameters)" % (action, len(rows)),
                  rows and not english_rows, english_rows)
            check("H %s: the parameter names are unchanged" % action,
                  all(("  %s: " % row["name"]) in de for row in rows))
            check("H %s: the command's English tool tip is not in the box" % action,
                  not tip or i18n.tr(tip) != tip and tip not in de, tip[:80])
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        choose(original if original is not None else "")
    print("P34 F3 GERMAN GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p34_f3_german_gui_check"):
    sys.exit(main())
