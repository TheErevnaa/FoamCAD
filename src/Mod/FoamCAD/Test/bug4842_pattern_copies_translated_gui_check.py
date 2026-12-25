# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-4842: the sketch patterns open with their number of copies in a German interface too, and the picks
make the copies.
Run: Distribution/gui_evidence.py --script Test/bug4842_pattern_copies_translated_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)
try:
    import bug2771_sketch_pattern_copies_p24_gui_check as B  # noqa: E402
    import click_sketch_gui_check as C  # noqa: E402
finally:
    L.run = _run


def locale(name):
    return lambda _doc: __import__("FoamGui").setLocale(name)


def copies(_doc):
    """(label, value) of the first number box of the running tool."""
    import FoamGui
    from PySide6 import QtWidgets
    for box in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox, "parameterOne"):
        label = box.parent().findChild(QtWidgets.QLabel, "label") if box.parent() else None
        if box.isVisible() and label is not None:
            return label.text(), box.text()
    return None


def scenario(live, lane):
    P = lambda x, y: [live.mm(x), live.mm(y)]  # noqa: E731
    ok = live.ex("CAD.SKETCH.CREATE", name="SP", plane="XY")[0]
    ok = ok and live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="SP", geometry="line", start=P(-20, -10),
                        end=P(20, -10))[0]
    lane.check(ok, "fixture: one line")
    try:
        for language in ("German", "English"):
            live.gui(locale(language))
            time.sleep(2)
            for action, want, picks in (("FoamCAD_SketchLinearPattern", 2, [(-30, 5), (-30, 12)]),
                                        ("FoamCAD_SketchCircularPattern", 3, [(-30, 15), (-20, 15), (-30, 25)])):
                word = "%s, %s" % (language, action[14:])
                live.gui(B.arm)
                C.start(live, action, False)
                live.ptr(action="move", point=[0, 30, 0], wait_ms=600)
                time.sleep(0.5)
                shown = live.gui(copies)
                lane.check(shown is not None and (language == "English") == ("Copies" in shown[0]),
                           "%s: the box is labelled in that language" % word, shown)
                lane.check(shown is not None and B.count(shown[1]) == want, "%s: opens with %d copies" % (word, want), shown)
                live.shot(word.replace(", ", "_"))
                for x, y in picks:
                    live.ptr(action="click", point=[x, y, 0], wait_ms=500)
                made = live.gui(B.lines)
                lane.check(len(made) == want + 1, "%s: the picks make %d copies" % (word, want), made)
                live.esc_to_idle()
                live.gui(B.reset)
    finally:
        live.gui(locale("English"))


L.run(scenario, "bug4842_pattern_copies_translated_gui_check", timeout=500)
