# SPDX-License-Identifier: LGPL-2.1-or-later
"""What the window shows for a while is not written into the model file (F-11-8).

Color by Region, Show Unassigned, Isolate Domain and Interface Xray change how bodies look until they are switched off.
A file written meanwhile (Save As, Save, Save a Copy, the recovery file) holds the model's own look; the window goes on
showing the display, the modified mark stays as it was, and one change makes one recovery file, not one each time.
Run: Distribution/gui_evidence.py --script Test/p38_display_not_saved_gui_check.py
"""
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtWidgets

sys.path.insert(0, os.path.join(App.getHomePath(), "Mod", "FoamCAD", "Test"))
from job_wait import resolve, wait_idle  # noqa: E402

from Gui import autosave, region_display  # noqa: E402
from Gui.commands import invoke  # noqa: E402

WORK = Path(tempfile.mkdtemp())
failed = 0
reports = []


def check(label, ok, detail=""):
    global failed
    failed += not ok
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)


def end_itself():
    time.sleep(175)
    print("[FAIL] ended by itself", flush=True)
    os._exit(9)


def pump(seconds=0.5, until=None):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)
        if until and until():
            return


def look(doc):
    out = {}
    for name in ("Box", "Other"):
        view = Gui.getDocument(doc.Name).getObject(name)
        out[name] = (view.Visibility, view.Transparency,
                     sorted({tuple(round(c, 2) for c in x[:3]) for x in view.DiffuseColor}))
    return out


def read(path):
    copy = WORK / ("read%d.foamcad" % len(list(WORK.iterdir())))
    copy.write_bytes(Path(path).read_bytes())
    doc = App.openDocument(str(copy))
    pump()
    got = look(doc)
    App.closeDocument(doc.Name)
    pump(0.1)
    return got


def recovery_files():
    root = Path(App.getUserAppDataDir()) / "Recovery"
    return set(root.rglob("*.foamcad")) if root.is_dir() else set()


def checkpoint(doc):
    """One turn of the autosave: (documents begun, the new file or None)."""
    App.setActiveDocument(doc.Name)
    autosave._LAST.clear()
    del reports[:]
    old = recovery_files()
    begun = autosave.checkpoint_modified_documents()
    pump(25 if begun else 0.3, lambda: bool(reports))
    pump()
    new = sorted(recovery_files() - old, key=lambda p: p.stat().st_mtime)
    return begun, new[-1] if new else None


def one(mode):
    doc = App.newDocument("Look")
    for name, x in (("Box", 0), ("Other", 30)):
        doc.addObject("Part::Feature", name).Shape = Part.makeBox(10, 10, 10, App.Vector(x, 0, 0))
    doc.recompute()
    pump()
    resolve(invoke("SEM.SURFACE.CREATE", name="Inlet", role="interface_side" if "xray" in mode else "inlet",
                   members=["Box.Face1"]))
    resolve(invoke("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Box"]))
    pump()
    own, gui = look(doc), Gui.getDocument(doc.Name)
    if mode:
        region_display.dispatch(mode)
        pump()
        check("control: %s changes the window" % mode, look(doc) != own, look(doc))
    shown = look(doc)
    label = "F-11-8 " + mode if mode else "control, no display"
    path = WORK / ("model%s.foamcad" % mode)

    def written(way, file, modified):
        got = read(file) if file else None
        App.setActiveDocument(doc.Name)
        check("%s: %s holds the model's own look" % (label, way), got == own, got)
        check("control: %s, %s: the window shows the same as before" % (mode or "no display", way),
              look(doc) == shown and gui.Modified == modified, (look(doc), gui.Modified))

    doc.saveAs(str(path))
    wait_idle()
    pump()
    written("Save As", path, False)
    doc.getObject("Other").Label = "Other two"
    pump(0.3)
    doc.save()
    wait_idle()
    pump()
    written("Save", path, False)
    copy = WORK / ("copy%s.foamcad" % mode)
    doc.saveCopy(str(copy))
    pump()
    written("Save a Copy", copy, False)
    doc.getObject("Other").Label = "Other three"
    gui.Modified = True
    pump()
    begun, file = checkpoint(doc)
    check("control: %s: a recovery file is written" % (mode or "no display"), begun == 1 and file is not None, (begun, reports))
    written("the recovery file", file, True)
    begun, file = checkpoint(doc)
    check("control: %s: no second recovery file without a change" % (mode or "no display"), begun == 0, begun)
    if mode:
        App.setActiveDocument(doc.Name)
        region_display.dispatch(mode)
        pump()
        check("control: %s switched off gives the own look back" % mode, look(doc) == own, look(doc))
    App.closeDocument(doc.Name)
    pump(0.3)


def main():
    threading.Thread(target=end_itself, daemon=True).start()
    kept = autosave._report
    autosave._report = lambda document, record, error: (reports.append(error), kept(document, record, error))[1]
    try:
        for mode in ("", "color-by-region", "show-unassigned", "isolate-domain", "interface-xray"):
            try:
                one(mode)
            except Exception:  # noqa: BLE001
                check((mode or "no display") + " ran to its end", False, traceback.format_exc()[-700:])
    finally:
        autosave._report = kept
        for name in list(App.listDocuments()):
            App.closeDocument(name)


main()
