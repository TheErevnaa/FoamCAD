# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-12-22 (PLAN-038): the note at opening a file of an older version, in the Report view.

    python Distribution/gui_evidence.py --script Test/p38_config_note_gui_check.py

A file that this version saved is opened without a note. The same file with the new entry renamed, so that it reads
as one of 1.1.6, names the suppressed feature that the active configuration does not list; the model stays as it was.
Judged by [PASS]/[FAIL] lines.
"""
import shutil
import sys
import tempfile
import threading
import traceback
import zipfile
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtTest, QtWidgets

try:
    HERE = Path(__file__).resolve().parent
except NameError:
    HERE = Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD" / "Test"
sys.path[:0] = [str(HERE.parent), str(HERE)]
from job_wait import resolve  # noqa: E402

_failures = []


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)


def run(operation, **params):
    from Gui.commands import invoke
    result = resolve(invoke(operation, **params))
    if not getattr(result, "succeeded", False):
        raise RuntimeError("fixture %s: %s" % (operation, getattr(result, "message", result)))
    QtTest.QTest.qWait(200)


def report():
    view = FoamGui.getMainWindow().findChild(QtWidgets.QTextEdit, "Report view")
    return view.toPlainText() if view is not None else ""


def note():
    from foamcad.facade import Quantity
    from Gui import commands
    folder = Path(tempfile.mkdtemp(prefix="p38 note "))
    doc = FoamApp.newDocument("Note")
    doc.UndoMode = 1
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 40, 20, 10
    doc.recompute()
    top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
    run("DIRECT.PULL.PLANAR", base="Block", faces=[top], distance=Quantity(5.0, "mm"))
    pull = next(o for o in doc.Objects if hasattr(o, "Suppressed"))
    pull_name, label = pull.Name, pull.Label
    run("PARAM.CONFIG.ADD", name="K1")
    run("DIRECT.STACK.SUPPRESS", target=pull_name, suppressed=True)
    new, old = folder / "new.FCStd", folder / "old.FCStd"  # a plain zip, which .foamcad is not
    doc.saveAs(str(new))
    FoamApp.closeDocument(doc.Name)
    changed = 0
    with zipfile.ZipFile(new) as source, zipfile.ZipFile(old, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item)
            changed += data.count(b"config_suppressed")
            target.writestr(item.filename, data.replace(b"config_suppressed", b"config_unknown_xx"))
    check(changed > 0, "control: the file has the entry (%d)" % changed)
    for path, wanted in ((new, 0), (old, 1)):
        before = report().count("does not list it")
        doc = FoamApp.openDocument(str(path))
        commands.session(doc)
        QtTest.QTest.qWait(1500)
        lines = [ln for ln in report().splitlines() if "does not list it" in ln][before:]
        volume = round(doc.getObject(pull_name).Shape.Volume)
        check(len(lines) == wanted and all(label in ln and "K1" in ln for ln in lines) and volume == 8000,
              "%s: %d note(s), volume %s: %s" % (path.name, wanted, volume, lines))
        FoamApp.closeDocument(doc.Name)
    shutil.rmtree(folder, ignore_errors=True)


def main():
    import os
    watchdog = threading.Timer(240, lambda: (print("  [FAIL] watchdog", flush=True), os._exit(3)))
    watchdog.daemon = True
    watchdog.start()
    try:
        note()
    except Exception:  # noqa: BLE001 - a crash is a FAIL line
        traceback.print_exc()
        check(False, "note raised")
    watchdog.cancel()
    print("P38 CONFIG NOTE CHECK: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)), flush=True)
    return 1 if _failures else 0


if __name__ in ("__main__", "p38_config_note_gui_check"):
    sys.exit(main())
