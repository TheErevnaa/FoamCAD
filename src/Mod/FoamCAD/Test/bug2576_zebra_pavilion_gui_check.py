# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2576 on the b7 crash's own sequence: Zebra on the pavilion, the document closed, a new one of the same name.

b7 crashed (access violation in _coin.pyd under ``findChild``) in gui_block's B11 row ``FoamCAD_Zebra|pavilion``: the
row closes every document and makes a new ``Blk`` with the pavilion, and pressing Zebra there cleared the display
kept for the closed ``Blk``. This check runs that sequence three times per session through the ribbon command:

* Zebra on (Done keeps the display), close the document while it is on, a new ``Blk`` with the pavilion, Zebra
  again: the panel opens on the new document (nothing inherited), Done shows it, pressing again removes it;
* the same with the panel still open when the document closes.

Run with ``Distribution/gui_evidence.py --script Test/bug2576_zebra_pavilion_gui_check.py``. A crash shows as a
missing summary line and a fault.log entry.
"""
import os

import FoamApp as App
import FoamGui as Gui
import Part
import shiboken6
from PySide6 import QtTest, QtWidgets

from Gui import zebra

NAME = "Blk"
PAVILION = os.environ.get("FOAMCAD_BLOCK_PAVILION") or "N:/FoamCAD/Pavilion_Handoff/Pavilion_Shell_vents50.step"
failed = []
_shape = [None]


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=150):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def dock():
    return Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")


def close_all():
    d = dock()
    if d is not None and shiboken6.isValid(d) and d.isVisible():
        d.close()
    Gui.Selection.clearSelection()
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    settle(300)


def pavilion_doc():
    """gui_block's fixture: every document closed, a new `Blk` holding the pavilion, an axonometric view."""
    close_all()
    if _shape[0] is None:
        _shape[0] = Part.read(PAVILION)
    doc = App.newDocument(NAME)
    App.setActiveDocument(doc.Name)
    body = doc.addObject("Part::Feature", "Pavilion")
    body.Shape = _shape[0]
    doc.recompute()
    Gui.activeDocument().activeView().viewAxonometric()
    settle(300)
    return doc


def zebra_on():
    Gui.runCommand("FoamCAD_Zebra")
    settle(300)
    d = dock()
    return d if d is not None and d.isVisible() else None


def cycle(run, panel_open_at_close):
    tag = "cycle %d (%s)" % (run, "panel open at close" if panel_open_at_close else "Done kept")
    doc = pavilion_doc()
    check(doc.Name == NAME, "%s: the fixture document is %s" % (tag, doc.Name))
    d = zebra_on()
    if not check(d is not None, "%s: Zebra opens its panel on the pavilion" % tag):
        return
    if not panel_open_at_close:
        d._foamcad_apply_button.click()
        settle(300)
        check(zebra.active(NAME), "%s: Done keeps the display" % tag)
    for _ in range(100):  # the panel's live preview takes a moment on the 2172-face pavilion
        if zebra.kept(NAME) is not None:
            break
        settle(200)
    old = zebra.kept(NAME)  # the kept display, or the live preview's while the panel is up
    check(old is not None, "%s: a display is on before the close" % tag)
    if panel_open_at_close:  # the document goes first, with the panel and its preview still up
        App.closeDocument(NAME)
        settle(300)
    doc = pavilion_doc()  # closes Blk with the effect on, as the next gui_block row does
    check(not zebra.active(NAME) and zebra.kept(NAME) is None and NAME not in zebra._ACTIVE._entries,
          "%s: closing the document dropped its display (stored %s)" % (tag, list(zebra._ACTIVE._entries)))
    d = zebra_on()  # b7: clear() of the closed document's display -> findChild on freed nodes
    # the panel previews live, so a display may already be on: it must be the new document's, never the old one
    check(d is not None and old is not None and zebra.kept(NAME) is not old,
          "%s: on the new %s the command opens its panel (nothing inherited; showing %s)"
          % (tag, doc.Name, "a new preview" if zebra.active(NAME) else "nothing yet"))
    if d is not None:
        d._foamcad_apply_button.click()
        settle(300)
    check(zebra.active(NAME), "%s: Done shows Zebra on the new document" % tag)
    Gui.runCommand("FoamCAD_Zebra")
    settle(300)
    check(not zebra.active(NAME), "%s: pressing Zebra again removes it" % tag)


try:
    for run in range(3):
        cycle(run, panel_open_at_close=bool(run % 2))
    close_all()
    check(not zebra._ACTIVE._entries, "no display is stored after the last close (%s)" % list(zebra._ACTIVE._entries))
except Exception as exc:
    failed.append("raised %r" % exc)
    raise
finally:
    print("BUG-2576 ZEBRA PAVILION REOPEN: %s" % ("FAILED: %s" % failed if failed else "PASSED"), flush=True)
if failed:
    raise RuntimeError("BUG-2576 zebra pavilion check failed: %s" % failed)
