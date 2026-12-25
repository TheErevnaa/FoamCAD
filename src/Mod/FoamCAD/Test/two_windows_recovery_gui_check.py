# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4936 (live): a second FoamCAD window never removes or offers a recovery checkpoint of one that still runs.

Run with ``Distribution/gui_evidence.py --script Test/two_windows_recovery_gui_check.py``. Two ordinary windows (none
of Erevnaa.AI's variables), each with an unsaved model of the same name and one recovery copy kept per document. The
first window then ends without closing, as in a crash (its own ``os._exit``), and its work must be offered.
"""
import shutil
import sys
import tempfile
from pathlib import Path

from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import two_tabs  # noqa: E402

TIMEOUT_S = 1200
WORK = Path(tempfile.mkdtemp(prefix="two rec "))
failed, tabs = [], []

UNSAVED = """
import FoamApp
from Gui.recovery_dialog import _store
_store().keep = 1
d = FoamApp.newDocument('Fan')
d.addObject('Part::Box', 'Box').Length = %d
d.recompute()
r = _store().checkpoint(d, reason='check')
out['file'] = str(_store()._directory(r.document) / r.file)
"""
OFFERED = """
from PySide6 import QtWidgets
from Gui.recovery_dialog import _store
s = _store()
out['offered'] = [str(s._directory(r.document) / r.file) for r in s.pending().records]
out['shown'] = [w.objectName() for w in QtWidgets.QApplication.allWidgets() if w.isVisible()
                and w.objectName() in ('FoamCADRecoveryDialog', 'FoamCADRecoveryAvailable')]
"""


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle():
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(50)


def start(name):
    tab = two_tabs.Tab(WORK, name, settle=settle)
    tabs.append(tab)
    check(tab.ready(), "window %s starts" % name)
    return tab


def run():
    a = start("a")
    first = a.ask(UNSAVED % 77)
    if not check(Path(first.get("file", "")).is_file(), "window a has unsaved work and a checkpoint (%s)" % first):
        return
    b = start("b")
    b.wait(lambda: False, 6)  # the recovery look comes 2.5 s after the start and later
    seen = b.ask(OFFERED)
    check(seen.get("offered") == [] and seen.get("shown") == [], "window b does not offer it (%s)" % seen)
    second = b.ask(UNSAVED % 10)
    check(Path(second.get("file", "")).is_file(), "window b has work of the same name and its own checkpoint")
    check(Path(first["file"]).is_file(), "window a's checkpoint is still there")
    check(b.close() == 0, "window b closes")
    check(Path(first["file"]).is_file() and a.alive(), "and still after b has closed")

    a.ask("import os\nos._exit(3)", 20)
    check(a.wait(lambda: not a.alive(), 60) and a.process.poll() != 0,
          "window a ends without closing (exit code %s)" % a.process.poll())
    c = start("c")
    c.wait(lambda: c.ask(OFFERED).get("shown"), 30)
    seen = c.ask(OFFERED)
    check(seen.get("offered") == [first["file"]], "its work is offered, and b's, which was closed, is not (%s)" % seen)
    check(bool(seen.get("shown")), "the window shows the offer")
    back = c.ask("import FoamApp\nfrom Gui.recovery_dialog import _store\nr = _store().pending().records[0]\n"
                 "d = FoamApp.openDocument(str(_store().restore(r, %r)))\nout['length'] = d.Box.Length.Value"
                 % str(WORK / "back.foamcad"))
    check(back.get("length") == 77, "restored, it is the unsaved model (%s)" % back)


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, "check raised %r" % exc)
finally:
    left = [t.pid for t in tabs if t.close() is None]
    if left:
        check(False, "still running: %s" % left)
    if failed:
        for tab in tabs:
            print("--- output of", tab.name,
                  (tab.folder / "output.txt").read_text(encoding="utf-8", errors="replace")[-1500:])
    shutil.rmtree(WORK, ignore_errors=True)
print("BUG-4936 TWO WINDOWS RECOVERY: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
