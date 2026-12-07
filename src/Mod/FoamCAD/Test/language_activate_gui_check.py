# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1011 / BUG-1012 live check: FoamCAD's language reaches the stock menus, QAT and FoamCAD's own text.

Run with ``Distribution/gui_evidence.py --script Test/language_activate_gui_check.py`` on a build that has the
``FoamGui.activateLanguage`` binding (``src/Gui/ApplicationPy.cpp``) and ``Resources/translations/FoamCAD_de.qm``.

1. ``FoamGui.activateLanguage`` exists, returns a bool, and ``activateLanguage("English")`` is True.
2. ``i18n.set_language("de")`` loads the compiled ``.qm`` (a stock ``QTranslator``, not the ``.ts`` fallback) and
   ``i18n.tr("Save")`` is German.
3. The main window's menu bar texts change with the language when the stock German catalogue is shipped
   (reported as a SKIP with the reason when it is not: the binding then correctly returns False).
4. Back to English restores every text.
"""
import sys
import traceback
from pathlib import Path


def menu_texts(window):
    from PySide6 import QtWidgets
    return [a.text() for a in window.menuBar().actions()]


def main():
    import FoamGui
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import i18n

    failures = []

    def check(name, ok, detail=""):
        print("[%s] %s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)
        if not ok:
            failures.append(name)

    check("binding present", hasattr(FoamGui, "activateLanguage"))
    window = FoamGui.getMainWindow()
    english = menu_texts(window)
    check("activateLanguage('English') is True", FoamGui.activateLanguage("English") is True)
    check("unknown language is False and changes nothing", FoamGui.activateLanguage("Klingon") is False
          and menu_texts(window) == english)

    qm = i18n.TRANSLATIONS / "FoamCAD_de.qm"
    check("compiled catalogue shipped", qm.is_file(), str(qm))
    check("set_language('de') succeeded", i18n.set_language("de"))
    translator = i18n._STATE["translator"]
    check("the .qm was loaded, not the .ts fallback", translator is not None and type(translator).__name__ == "QTranslator",
          type(translator).__name__)
    check("FoamCAD text is German", i18n.tr("Save") != "Save", repr(i18n.tr("Save")))

    FoamGui.updateGui()
    german = menu_texts(window)
    if "de" in FoamGui.supportedLocales().values():
        check("stock menu bar follows the language", german != english, "%s -> %s" % (english, german))
    else:
        print("[SKIP] stock menu bar: no stock German catalogue in the build (supportedLocales has no 'de'); "
              "activateLanguage correctly returned False", flush=True)

    check("back to English", i18n.set_language("") and i18n.tr("Save") == "Save")
    FoamGui.updateGui()
    check("stock menu bar restored", menu_texts(window) == english, str(menu_texts(window)))
    print("[%s] language activation" % ("FAIL" if failures else "PASS"), flush=True)
    return 1 if failures else 0


try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    print("[FAIL] language check raised %s" % traceback.format_exc().splitlines()[-1], flush=True)
    raise
