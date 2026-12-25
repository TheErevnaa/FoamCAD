# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5054: what a person sees when a file with unreadable edge names is opened: it is repaired and marked as changed,
with a line that says why; Undo cannot bring the bad names back; the file on disk changes only when it is saved. In one
that is not repaired, a round that fails when a sketch is left is named.

Run: python Distribution/gui_evidence.py --timeout 600 --script Test/bug5054_repair_on_open_gui_check.py
"""
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest import mock

LOST = ["Fillet001", "Fillet002"]  # rounds that 1.1.6 had already lost when it saved the file


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.notices import NOTICES
    from foamcad.cad import material_names, name_repair
    from foamcad.param import handlers as param

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    failed = []

    def check(what, ok, detail=""):
        if not ok:
            failed.append(what)
        print("  [%s] %s: %s" % ("PASS" if ok else "FAIL", what, detail), flush=True)

    def settle(s):
        end = time.time() + s
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    told, report = [], material_names.REPORTER[0]

    def reporter(summary, text):
        told.append(summary)
        if report is not None:
            report(summary, text)

    def opened(path):
        told.clear()
        doc = FoamApp.openDocument(str(path))
        FoamGui.setActiveDocument(doc.Name)
        settle(8)
        return doc

    def seen(doc):
        """(marked as changed, title of the window's tab, failed features, unreadable shapes, undo steps)"""
        tab = window.findChild(QtWidgets.QMdiArea).activeSubWindow()
        return (bool(FoamGui.getDocument(doc.Name).Modified), tab.windowTitle() if tab else "",
                [o.Name for o in doc.Objects if "Invalid" in o.State],
                [o.Name for o in name_repair.unreadable_shapes(doc)], list(doc.UndoNames))

    folder = Path(tempfile.mkdtemp(prefix="bug5054_open_"))
    fixtures = Path(__file__).parent / "fixtures"
    material_names.REPORTER[0] = reporter
    try:
        path = Path(shutil.copy(fixtures / "bug5115_plain_116.foamcad", folder))
        doc = opened(path)
        changed, title, lost, bad, undo = seen(doc)
        check("a right file is not marked as changed, nothing is said",
              not (changed or lost or bad or undo or told), (changed, title, lost, bad, undo, told))
        FoamApp.closeDocument(doc.Name)
        settle(1)

        # every name in it can be read, but 1.1.6 left its Fusion the names of 12 faces and 28 edges for the 11 and 24 it has
        # after the refining: 22 of them are another element's (BUG-5115)
        path = Path(shutil.copy(fixtures / "bug5054_right_1f.foamcad", folder))
        doc = opened(path)
        changed, title, lost, bad, undo = seen(doc)
        check("a file with the names of other faces is repaired: marked as changed, one line says why, nothing to undo",
              changed and not (lost or bad or undo) and len(told) == 1 and "Save the file" in told[0],
              (changed, title, lost, bad, undo, told))
        FoamGui.runCommand("Std_Save")
        settle(5)
        FoamApp.closeDocument(doc.Name)
        settle(1)
        doc = opened(path)
        changed, title, lost, bad, undo = seen(doc)
        check("saved and opened again it is a right file: not marked as changed, nothing is said",
              not (changed or lost or bad or undo or told), (changed, title, lost, bad, undo, told))
        FoamApp.closeDocument(doc.Name)
        settle(1)

        path = Path(shutil.copy(fixtures / "bug5054_broken_1f.foamcad", folder))
        saved = path.read_bytes()
        doc = opened(path)
        changed, title, lost, bad, undo = seen(doc)
        check("broken file opened: every name can be read, only the lost rounds are failed",
              not bad and lost == LOST, (bad, lost))
        check("broken file opened: marked as changed, and one line says why",
              changed and len(told) == 1 and "Save the file" in told[0], (changed, title, told))
        check("broken file opened: nothing to undo, the file on disk is as it was",
              not undo and path.read_bytes() == saved, undo)
        FoamGui.runCommand("Std_Undo")
        settle(3)
        changed, title, lost, bad, undo = seen(doc)
        check("Undo right after opening changes nothing",
              changed and not bad and lost == LOST and not undo and list(doc.Fillet.EdgeLinks[1]) == ["Edge24"],
              (changed, title, lost, bad, undo, doc.Fillet.EdgeLinks[1]))
        FoamGui.runCommand("Std_Save")
        settle(5)
        changed, title, lost, bad, undo = seen(doc)
        check("saved: no longer marked as changed, the file is new", not changed and path.read_bytes() != saved,
              (changed, title))
        FoamApp.closeDocument(doc.Name)
        settle(1)

        doc = opened(path)
        changed, title, lost, bad, undo = seen(doc)
        check("opened again: healthy, not changed, nothing said",
              not (changed or bad or undo or told) and lost == LOST, (changed, title, lost, bad, undo, told))
        FoamApp.closeDocument(doc.Name)
        settle(1)

        # a file that could not be repaired: the round fails when a sketch is changed and left, and that is said
        shutil.copy(fixtures / "bug5054_broken_1f.foamcad", path)
        with mock.patch.object(name_repair, "repair", return_value=""), \
                mock.patch.object(param, "_follow_dressup_edges", return_value=[]):
            doc = opened(path)
            at = next(i for i, c in enumerate(doc.SB.Constraints) if c.Type.startswith("Distance") and c.Driving)
            value = doc.SB.Constraints[at].Value + 1
            before = len(NOTICES.items)
            FoamGui.getDocument(doc.Name).setEdit("SB")
            settle(2)
            doc.openTransaction("Modify sketch constraints")
            doc.SB.setDatum(at, FoamApp.Units.Quantity("%g mm" % value))
            doc.commitTransaction()
            doc.SB.recompute()
            settle(1)
            next(b for b in window.findChildren(QtWidgets.QPushButton)
                 if b.isVisible() and b.text().replace("&", "") == "Close").click()
            settle(12)
        said = [n.text for n in NOTICES.items[before:] if "failed in this rebuild" in n.text]
        check("not repaired, a sketch changed and left: the change stays, the round that fails is named once",
              abs(doc.SB.Constraints[at].Value - value) < 1e-9 and "Invalid" in doc.Fillet.State
              and len(said) == 1 and "1 feature(s) failed in this rebuild: Fillet." in said[0],
              (doc.SB.Constraints[at].Value, doc.Fillet.State, [n.text for n in NOTICES.items[before:]]))
    except Exception as exc:  # noqa: BLE001 - what stops the check is a red row
        check("the check ran to its end", False, "%s: %s" % (type(exc).__name__, exc))
        traceback.print_exc()
    finally:
        material_names.REPORTER[0] = report
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
    print("BUG-5054, repair at opening: %d failed" % len(failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug5054_repair_on_open_gui_check"):
    sys.exit(main())
