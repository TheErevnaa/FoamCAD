# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: a .FCStd document opens through every GUI open path.

Seen 2026-11-12: ``FoamGui.open`` on a .FCStd printed "File type 'fcstd' not supported" and opened
nothing: ApplicationPy::sOpen only offered the file to FileHandler (macros, Inventor, images), never to
Application::open. This check opens temp .FCStd documents through:

- ``FoamGui.open``;
- the ``Std_Open`` path after its file dialog (``open_session.open_from_gui``, what SteppedOpen::tryOpen
  calls); the dialog itself is not driven;
- the recent-files menu: the QAction whose tooltip is the file, triggered (RecentFilesAction ->
  ModuleIO::openFile -> Application::open);

and asserts each time that the document is open (stepped open finished) with its objects.
"""
import os
import shutil
import sys
import tempfile
import time
import traceback


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtGui, QtWidgets
    from Gui import open_session

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def opened(path):
        key = os.path.normcase(os.path.abspath(path))
        return [d for d in FoamApp.listDocuments().values()
                if d.FileName and os.path.normcase(os.path.abspath(d.FileName)) == key]

    def wait_open(path, seconds=60):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if opened(path) and open_session.active() is None:
                return opened(path)[0]
            time.sleep(0.01)
        return None

    def make(folder, name):
        doc = FoamApp.newDocument(name)
        for i in range(3):
            doc.addObject("Part::Feature", "B%d" % i).Shape = Part.makeBox(10 + i, 10, 10)
        doc.recompute()
        path = os.path.join(folder, name + ".FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        return path

    def close(path):
        for doc in opened(path):
            FoamApp.closeDocument(doc.Name)
        app.processEvents()

    def recent_entry(path):
        return [act for act in window.findChildren(QtGui.QAction)
                if act.toolTip() and os.path.normcase(act.toolTip()) == os.path.normcase(path)]

    def verdict(label, path):
        doc = wait_open(path)
        check("%s: the document is open with its 3 bodies" % label, doc is not None and len(doc.Objects) == 3)

    folder = tempfile.mkdtemp(prefix="open_document_paths_")
    try:
        a, b = make(folder, "OpenPathA"), make(folder, "OpenPathB")

        FoamGui.open(a)
        verdict("FoamGui.open", a)
        # BUG-4931: the document is there some turns before its open has ended (the after-open hooks run one per
        # turn). A document closed in between counts as a cancelled open and is not listed, by design.
        end = time.time() + 20
        while not recent_entry(a) and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        close(a)

        # Std_Open after its file dialog: SteppedOpen::tryOpen -> open_session.open_from_gui for a
        # document (CommandDoc.cpp), Application::open only when that declines. The dialog itself is
        # not driven (a native dialog cannot be answered from a script).
        check("Std_Open path: the stepped open takes the file", open_session.open_from_gui(b))
        verdict("Std_Open path", b)
        close(b)

        # The GUI open (FoamGui.open above) lists the file in the recent-files menu; the
        # direct open_from_gui call does not (the C++ SteppedOpen poll adds it).
        recent = recent_entry(a)
        check("recent files: an entry for the file FoamGui.open opened", bool(recent))
        if recent:
            recent[0].trigger()
            verdict("recent files", a)
            close(a)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("open paths fixture completes without exception", False)
    finally:
        for path in (os.path.join(folder, n + ".FCStd") for n in ("OpenPathA", "OpenPathB")):
            close(path)
        shutil.rmtree(folder, ignore_errors=True)
    print("OPEN DOCUMENT PATHS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "open_document_paths_gui_check"):
    sys.exit(main())
