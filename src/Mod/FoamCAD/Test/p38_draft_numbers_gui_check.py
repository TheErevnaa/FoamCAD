# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-14-1 (PLAN-038): points typed in the Draft tools follow the one number rule (live GUI, English and German window).

    python Distribution/gui_evidence.py --script Test/p38_draft_numbers_gui_check.py

Draft_Wire runs; each text is typed in the X box and Enter pressed. The point taken is compared, or the refusal: no
point is added and the status bar gives the reason. Judged by [PASS]/[FAIL] lines.
"""
import math
import sys
import traceback

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest

_failures = []

POLAR = (12.5 * math.cos(math.radians(30)), 12.5 * math.sin(math.radians(30)))
#: (window, number format, text, the point or the part of the refusal, control)
CASES = (
    ("English", "en_US", "10,20", (10, 20), True),
    ("English", "en_US", "12.5;20", (12.5, 20), True),
    ("English", "en_US", "12,5;20", (12.5, 20), False),
    ("English", "en_US", "12,5 21", (12.5, 21), False),
    ("English", "en_US", "@12.5<30", POLAR, True),
    ("English", "en_US", "@12,5<30", POLAR, False),
    ("English", "en_US", "1,234;5", (1234, 5), False),
    ("English", "en_US", "1,5, 2,5", "1,5, 2,5", False),
    ("English", "en_US", "1,2,3;4", "1,2,3", False),
    ("English", "de_DE", "1.234;5", "1.234", False),
    ("English", "de_DE", "1,234;5", (1.234, 5), True),
    ("German", "de_DE", "12,5;20", (12.5, 20), True),
    ("German", "de_DE", "12.5;21", (12.5, 21), False),
    ("German", "de_DE", "1.234;5", (1234, 5), False),
    ("German", "de_DE", "1.234,5;5", (1234.5, 5), False),
    ("German", "de_DE", "@12,5<30", POLAR, True),
    ("German", "de_DE", "@12.5<30", POLAR, False),
    ("German", "de_DE", "10 mm;2,5 cm", (10, 25), False),
    ("German", "de_DE", "1,2,3;4", "1,2,3", False),
    ("German", "en_US", "1,234;5", "1,234", False),
)


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)


def wait(ms):
    QtTest.QTest.qWait(ms)


def type_point(box, text):
    box.setFocus()
    box.selectAll()
    QtTest.QTest.keyClicks(box, text)
    wait(100)
    QtTest.QTest.keyClick(box, QtCore.Qt.Key_Return)
    wait(300)


def number_format(toolbar, name):
    """The number format of the computer."""
    QtCore.QLocale.setDefault(QtCore.QLocale(name))
    for field in (toolbar.xValue, toolbar.yValue, toolbar.zValue):
        field.setLocale(QtCore.QLocale(name))


def points(window):
    from Gui import statusbar

    said = []
    usual, statusbar.user_error = statusbar.user_error, lambda text: said.append(str(text))
    FoamGui.runCommand("Draft_Wire", 0)
    wait(1000)
    toolbar = FoamGui.draftToolBar
    box = toolbar.xValue
    try:
        type_point(box, "3;4")
        for language, name, text, want, control in CASES:
            if language != window:
                continue
            number_format(toolbar, name)
            nodes = list(toolbar.sourceCmd.node)
            del said[:]
            type_point(box, text)
            new = toolbar.sourceCmd.node[len(nodes):]
            label = "%s window, %s, %r%s: " % (window, name, text, " (control)" if control else "")
            if isinstance(want, str):
                check(not new and want in " ".join(said), label + "refused with the reason (%d points, %s)"
                      % (len(new), ascii(said)))
                continue
            start = nodes[-1] if text.startswith("@") else FoamApp.Vector()
            got = [(round(p.x - start.x, 6), round(p.y - start.y, 6)) for p in new]
            check(len(got) == 1 and math.dist(got[0], want) < 1e-5, label + "%s, should be %s %s"
                  % (got, tuple(round(c, 6) for c in want), ascii(said)))
            if text == "1,234;5" and name == "de_DE" and got:
                check(box.text().startswith("1,234"), "and the box shows a number it reads back the same (%s)"
                      % ascii(box.text()))
        for name in ("en_US", "de_DE"):
            number_format(toolbar, name)
            del said[:]
            nodes = len(toolbar.sourceCmd.node)
            type_point(toolbar.yValue, "7,5")
            value = toolbar.yValue.property("quantity").Value
            check(not said and abs(value - 7.5) < 1e-9, "control: %s, 7,5 alone in Y is 7.5 (%s, %s)" % (name, value, ascii(said)))
            type_point(toolbar.yValue, "1,2,3")
            check("1,2,3" in " ".join(said) and len(toolbar.sourceCmd.node) == nodes + 1,
                  "%s, 1,2,3 alone in Y is refused with the reason (%s)" % (name, ascii(said)))
    finally:
        statusbar.user_error = usual
        FoamGui.Control.closeDialog()
        wait(400)


def main():
    window = FoamGui.getMainWindow()
    window.activateWindow()
    usual, computer = FoamGui.getLocale(), QtCore.QLocale()
    for language in ("English", "German"):
        FoamGui.setLocale(language)
        doc = FoamApp.newDocument("DraftNumbers")
        wait(2500)
        try:
            import WorkingPlane
            WorkingPlane.get_working_plane().set_to_top()
            points(language)
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % language)
        FoamApp.closeDocument(doc.Name)
        wait(500)
        QtCore.QLocale.setDefault(computer)
    FoamGui.setLocale(usual)
    print("P38 DRAFT NUMBERS CHECK: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)), flush=True)
    return 1 if _failures else 0


if __name__ in ("__main__", "p38_draft_numbers_gui_check"):
    sys.exit(main())
