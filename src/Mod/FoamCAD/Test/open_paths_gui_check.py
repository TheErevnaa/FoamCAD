# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2252: every GUI open path of a .foamcad document is the stepped open, not the blocking one.

Run through Distribution/gui_evidence.py:

    python Distribution/gui_evidence.py --script Test/open_paths_gui_check.py

Gui::Application::open (recent files via ModuleIO, QFileOpenEvent, downloads) and the command-line /
second-instance file lists (MainWindow::delayedStartup, MainWindow::processMessages) offer a .foamcad/.FCStd file to
SteppedOpen::tryOpen first. FoamGui.open is a different route (ApplicationPy::sOpen, which used FileHandler and opened
no document); since the BUG-2252 sOpen patch it hands .foamcad/.FCStd to Application::open too. The check drives
FoamGui.open twice; the recent-files entry itself is driven by open_document_paths_gui_check. Each call must return before
the document exists (the open is pending in Gui/open_session), and the document must then appear, complete, with
the same objects. FoamApp.openDocument stays the synchronous scripting API (it returns the document).
"""
import os
import tempfile
import time

import FoamApp
import FoamGui
import Part
from PySide6 import QtWidgets

from Gui import open_session

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def pump(seconds, until):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until():
            return True
        time.sleep(0.005)
    return until()


def open_docs(path):
    key = os.path.normcase(os.path.abspath(path))
    return [d for d in FoamApp.listDocuments().values()
            if d.FileName and os.path.normcase(os.path.abspath(d.FileName)) == key]


def make_file(folder, name, bodies):
    doc = FoamApp.newDocument(name)
    for i in range(bodies):
        feat = doc.addObject("Part::Feature", "B%d" % i)
        feat.Shape = Part.makeBox(10 + i, 10, 10)
    doc.recompute()
    path = os.path.join(folder, name + ".foamcad")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    return path


def stepped_via(label, opener, path, bodies):
    check("%s: not open before" % label, not open_docs(path))
    opener(path)
    # returned: the stock path would already hold the document here
    check("%s: returned before the document exists (stepped, not blocking)" % label,
          not open_docs(path) or open_session.active() is not None)
    ok = pump(60, lambda: bool(open_docs(path)) and open_session.active() is None)
    check("%s: the document appeared" % label, ok)
    docs = open_docs(path)
    if docs:
        check("%s: complete (%d objects)" % (label, len(docs[0].Objects)), len(docs[0].Objects) >= bodies)
        FoamApp.closeDocument(docs[0].Name)


def main():
    if not open_session.enabled():
        print("[SKIP] stepped open is off (FOAMCAD_STEPPED_OPEN=0 / inline execution)", flush=True)
        return
    folder = tempfile.mkdtemp(prefix="openpaths")
    p1 = make_file(folder, "OpenPath1", 400)
    p2 = make_file(folder, "OpenPath2", 400)
    stepped_via("FoamGui.open", lambda p: FoamGui.open(p), p1, 400)
    # FoamGui.open: ApplicationPy::sOpen -> Application::open (BUG-2252 patch). The recent-files entry is a
    # different caller (ModuleIO::openFile -> Application::open), driven in open_document_paths_gui_check.
    stepped_via("FoamGui.open, second file", lambda p: FoamGui.open(p), p2, 400)
    # the synchronous scripting API still returns the document at once
    doc = FoamApp.openDocument(p1)
    check("FoamApp.openDocument returns the document synchronously", doc is not None and len(doc.Objects) >= 400)
    FoamApp.closeDocument(doc.Name)
    print("OPEN PATHS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    if failed:
        raise RuntimeError("open paths GUI check failed")


main()
