# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4778: the Preview button of Update from File ran the whole reimport on the window's thread.

Real input: the ribbon command, QTest clicks on Browse / Preview / Update, Escape, Undo. A plate with 400 holes is
re-read from a STEP file with other holes. Expected: the window answers while the preview runs, the button is off and
the card says so; Escape during a preview leaves nothing behind; Update during a preview commits one undo step.
"""
import os
import sys
import time
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

for _cand in (Path(__file__).resolve().parent if "__file__" in globals() else None,
              Path(App.getHomePath()) / "Mod" / "FoamCAD" / "Test"):
    if _cand is not None and (_cand / "w4_n926_lib.py").exists():
        sys.path.insert(0, str(_cand))
        sys.path.insert(0, str(_cand.parent))
        break
os.environ.setdefault("FOAMCAD_W4_N926_OUT", os.path.join(
    os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir(), "foamcad-bug4778"))
import w4_n926_lib as L  # noqa: E402
from job_wait import wait_idle as _idle  # noqa: E402
from Gui import commands_reimport as CR  # noqa: E402

J = L.Journey("bug4778")
WORK = L.OUT / ("work-%s" % os.getpid())
WORK.mkdir(parents=True, exist_ok=True)
ROUTE = "GUI real input"
window = Gui.getMainWindow()
SIDE = 20


class Gaps(QtCore.QObject):
    """The longest time the event loop did not turn."""

    def __init__(self):
        super().__init__()
        self.last, self.worst = time.perf_counter(), 0.0
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(10)

    def tick(self):
        now = time.perf_counter()
        self.worst, self.last = max(self.worst, now - self.last), now


def plate(radius, path):
    import Part

    holes = [Part.makeCylinder(radius, 5, App.Vector(10 * i + 5, 10 * j + 5, 0)) for i in range(SIDE) for j in range(SIDE)]
    Part.makeBox(10 * SIDE, 10 * SIDE, 5).cut(holes).Solids[0].exportStep(str(path))


def card_of():
    return window.findChild(QtWidgets.QDialog, "FoamCADReimportCard")


def button(name):
    return card_of().findChild(QtWidgets.QPushButton, name)


def summary():
    return card_of().findChild(QtWidgets.QLabel, "FoamCADReimportSummary").text()


def click(name):
    QtTest.QTest.mouseClick(button(name), QtCore.Qt.LeftButton)


def open_card(part, path):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(App.ActiveDocument.Name, part)
    Gui.runCommand("FoamCAD_UpdateFromFile")
    QtTest.QTest.qWait(500)
    CR.inject_path(str(path))
    click("FoamCADReimportBrowse")
    QtTest.QTest.qWait(200)


def state(doc, part):
    shape = doc.getObject(part).Shape
    return round(shape.Volume, 3), len(shape.Faces), len(doc.Objects), doc.UndoCount


def main():
    a, b = WORK / "a.step", WORK / "b.step"
    plate(3.0, a)
    plate(2.0, b)
    doc = App.newDocument("Bug4778")
    App.setActiveDocument(doc.Name)
    imported = L.execute(L.facade_for(doc), "DOC.IMPORT.STEP", path=str(a))
    part = next(x.payload for x in imported.artifacts if x.kind == "import_report")["objects"][0]
    QtTest.QTest.qWait(3000)
    before = state(doc, part)

    open_card(part, b)
    gaps, began = Gaps(), time.perf_counter()
    click("FoamCADReimportPreview")
    busy, said = not button("FoamCADReimportPreview").isEnabled(), summary()
    while not button("FoamCADReimportPreview").isEnabled() and time.perf_counter() - began < 120:
        QtTest.QTest.qWait(20)
    QtTest.QTest.qWait(50)
    took, text = time.perf_counter() - began, summary()
    J.check("P1", ROUTE, "the window answers while Preview runs (longest stop under 0.5 s)", gaps.worst < 0.5,
            "longest stop %.2f s, preview %.2f s" % (gaps.worst, took))
    J.check("P2", ROUTE, "the button is off and the card says it works", busy and "preview" in said.lower(), said[:120])
    J.check("P3", ROUTE, "the report comes and nothing changed", "not changed" in text and state(doc, part) == before,
            "%s | %s -> %s" % (text[:160], before, state(doc, part)))

    click("FoamCADReimportPreview")
    QtTest.QTest.qWait(150)
    QtTest.QTest.keyClick(card_of(), QtCore.Qt.Key_Escape)
    QtTest.QTest.qWait(300)
    from Gui import job_host
    J.check("P4", ROUTE, "Escape during a preview closes the card, ends the preview and changes nothing",
            card_of() is None and not job_host.host().jobs() and state(doc, part) == before,
            "jobs %d, %s" % (len(job_host.host().jobs()), state(doc, part)))

    open_card(part, b)
    click("FoamCADReimportPreview")
    QtTest.QTest.qWait(150)
    click("FoamCADReimportUpdate")
    QtTest.QTest.qWait(100)
    _idle()
    after = state(doc, part)
    J.check("P5", ROUTE, "Update during a preview commits one undo step", after[3] == before[3] + 1 and after[0] > before[0],
            "%s -> %s" % (before, after))
    if card_of() is not None:
        card_of().close()
    QtTest.QTest.qWait(200)
    Gui.runCommand("Std_Undo")
    _idle()
    J.check("P6", ROUTE, "one Undo brings the old part back", state(doc, part)[:3] == before[:3], str(state(doc, part)))
    App.closeDocument(doc.Name)


try:
    main()
except Exception:  # noqa: BLE001
    import traceback

    J.check("run", ROUTE, "the check ran to its end", False, traceback.format_exc()[-600:])
J.save()
if J.failed:
    raise RuntimeError("%d failed: %s" % (len(J.failed), "; ".join(J.failed)))
