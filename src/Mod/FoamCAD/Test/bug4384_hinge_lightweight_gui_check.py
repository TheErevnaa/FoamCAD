# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4384 / BUG-4399 / BUG-4400 (R16-C1): Lightweight on A1_alt's Hinge, the refusal's Notices entry, Mate undo.

Run with ``Distribution/gui_evidence.py --script Test/bug4384_hinge_lightweight_gui_check.py``; the session record
is the result. Fixtures are copied afresh (``BUG4384_FIXTURE``: plan-026 sessions/w4-draft-b, A1_alt.foamcad with
its part files; ``BUG4400_FIXTURE``: plan-026 fixtures/bug4253-a1).

1. BUG-4384: A1_alt was saved with three joints whose Shaft/BodyLink references are already lost ("?Face9"); the
   GUI opens them Touched. Hinge picked in the Structure tree (the assembly with sub-path "Hinge."), Lightweight:
   it must commit (one undo step, Hinge a box, no part moved) and name those joints in one warning, not roll back
   with "A1_Assembly broke 3 dependent object(s)". Undo gives Hinge back.
2. BUG-4399: Shaft picked, Lightweight: refused up front (drawing dimensions), and the refusal is ONE Notices entry.
3. BUG-4400: on three fresh opens of W4a-A1, two Mates each through the Mate card (references typed, Enter):
   each adds one undo step to the assembly and none to the part documents.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import Gui, check, finish, note, settle  # noqa: E402

import FoamApp  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

A1_ALT = Path(os.environ.get("BUG4384_FIXTURE")
              or r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w4-draft-b")
MATES = Path(os.environ.get("BUG4400_FIXTURE")
             or r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\fixtures\bug4253-a1")


def fresh_copy(folder, main):
    target = Path(tempfile.mkdtemp(prefix="bug4384_"))
    for item in folder.glob("*.foamcad"):
        shutil.copy2(item, target / item.name)
    return target / main


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(200)


def _entries():
    """Every notice so far, oldest first (``NOTICES.entries()`` is newest first)."""
    from Gui import notices
    return list(reversed(list(notices.NOTICES.entries())))


def wait_for(predicate, timeout_s=30.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        settle(100)
    return predicate()


def lost_joints(doc):
    found = []
    for obj in doc.Objects:
        for prop in ("Reference1", "Reference2"):
            ref = getattr(obj, prop, None)
            if ref and len(ref) > 1 and ref[1] and "?" in str(ref[1][0]):
                found.append(obj.Name)
                break
    return found


def pick_component(doc, assembly, name):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, assembly, name + ".")
    settle(200)


def placements(doc):
    return {o.Name: str(o.Placement) for o in doc.Objects if o.TypeId == "App::Link"}


def lightweight_rows():
    from foamcad.cad import assembly_scale
    path = fresh_copy(A1_ALT, "A1_alt.foamcad")
    doc = FoamApp.openDocument(str(path))
    FoamApp.setActiveDocument(doc.Name)
    settle(1500)
    hinge, shaft = doc.getObject("Hinge"), doc.getObject("Shaft")
    lost = lost_joints(doc)
    note("joints opened with a lost reference: %s; invalid on open: %s"
         % (lost, [o.Name for o in doc.Objects if "Invalid" in o.State]))
    check(len(lost) == 3, "BUG-4384: the fixture has its three joints saved with lost references")

    # 1. Hinge
    undo, before, seen = doc.UndoCount, placements(doc), len(_entries())
    pick_component(doc, "A1_Assembly", "Hinge")
    Gui.runCommand("FoamCAD_AssemblyLightweight")
    wait_for(lambda: assembly_scale.is_lightweight(hinge) or len(_entries()) > seen)
    settle(1000)
    heard = _entries()[seen:]
    for n in heard:
        note("notice %s: %s" % (n.level, " ".join(n.text.split())[:400]))
    check(assembly_scale.is_lightweight(hinge), "BUG-4384: Hinge is lightweight (%s)"
          % getattr(hinge.LinkedObject, "Name", None))
    check(doc.UndoCount == undo + 1, "BUG-4384: one undo step (%d -> %d, %s)"
          % (undo, doc.UndoCount, doc.UndoNames[:2]))
    check(not any("broke" in n.text for n in heard), "BUG-4384: no 'broke N dependent object(s)' rollback")
    warned = [n for n in heard if n.level == "warning" and "already named a face" in n.text]
    check(len(warned) == 1 and all(j in warned[0].text for j in ("J2_hinge_on_plate", "J1_flange_flip")),
          "BUG-4384: one warning names the joints that were already broken")
    after = placements(doc)
    moved = [k for k in before if k in after and before[k] != after[k]]
    check(not moved, "BUG-4384: no component moved (%s)" % moved)
    doc.undo()
    settle(800)
    check(not assembly_scale.is_lightweight(hinge), "BUG-4384: one Undo gives Hinge its exact shape back")

    # 2. Shaft refusal: one Notices entry
    seen, undo = len(_entries()), doc.UndoCount
    pick_component(doc, "A1_Assembly", "Shaft")
    Gui.runCommand("FoamCAD_AssemblyLightweight")
    wait_for(lambda: len(_entries()) > seen, 20.0)
    settle(1500)
    heard = _entries()[seen:]
    for n in heard:
        note("notice %s: %s" % (n.level, " ".join(n.text.split())[:300]))
    refusals = [n for n in heard if "Shaft cannot be shown as a lightweight box" in n.text]
    check(len(refusals) == 1, "BUG-4399: the Shaft refusal is one Notices entry (%d)" % len(refusals))
    check(not assembly_scale.is_lightweight(shaft) and doc.UndoCount == undo,
          "BUG-4384: Shaft is refused up front (nothing changed)")
    close_all()


def card():
    for widget in _qt_live.top_level_widgets() + Gui.getMainWindow().findChildren(QtWidgets.QDialog):
        if widget.objectName() == "FoamCADAssemblyMateCard" and widget.isVisible():
            return widget
    return None


def type_into(dialog, name, text, enter):
    edit = dialog.findChild(QtWidgets.QLineEdit, name)
    edit.setFocus()
    edit.selectAll()
    QtTest.QTest.keyClicks(edit, text)
    settle(2500)  # the inferred type and the live preview follow the typed reference
    if enter:
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
        settle(500)


def mate_rows():
    """Three fresh opens, two Mates each (the second in the other order): the first Mate after an open is the one
    that showed two undo entries (its live preview rebuilt the stale part document M6_bracket)."""
    for opened in range(1, 4):
        path = fresh_copy(MATES, "W4a-A1.foamcad")
        doc = FoamApp.openDocument(str(path))
        FoamApp.setActiveDocument(doc.Name)
        settle(1500)
        others = {d.Name: d for d in FoamApp.listDocuments().values() if d is not doc}
        joints = lambda: sorted(o.Name for o in doc.Objects if hasattr(o, "JointType"))  # noqa: E731
        opened_with = len(joints())
        for n, (first, second) in enumerate((("Housing.Face7", "BodyLink.Face26"),
                                             ("BodyLink.Face26", "Housing.Face7")), 1):
            tag = "BUG-4400 open %d mate %d" % (opened, n)
            Gui.Selection.clearSelection()
            Gui.runCommand("FoamCAD_AssemblyMate")
            settle(800)
            dialog = card()
            if not check(dialog is not None, tag + ": the Mate card opened"):
                return
            undo, before = doc.UndoCount, joints()
            parts = {name: d.UndoCount for name, d in others.items()}
            type_into(dialog, "FoamCADMateRef1", first, True)  # Enter with one reference: "Pick two references"
            type_into(dialog, "FoamCADMateRef2", second, True)
            wait_for(lambda: len(joints()) > len(before), 20.0)
            settle(1500)
            made = [j for j in joints() if j not in before]
            status = dialog.findChild(QtWidgets.QLabel, "FoamCADMateStatus")
            grown = {name: d.UndoCount for name, d in others.items() if d.UndoCount != parts[name]}
            note("%s: %s + %s: card %r; new joints %s; undo %d -> %d %s; part documents' undo changed: %s" % (
                tag, first, second, status.text() if status else None, made, undo, doc.UndoCount,
                doc.UndoNames[:3], grown))
            check(len(made) == 1, tag + ": one joint made")
            check(doc.UndoCount == undo + 1, tag + ": one undo step (%d -> %d)" % (undo, doc.UndoCount))
            check(not grown, tag + ": no undo step in the part documents (%s)" % grown)
            dialog.reject()
            settle(500)
        doc.undo()
        settle(800)
        doc.undo()
        settle(800)
        check(doc.UndoCount == 0 and len(joints()) == opened_with, "BUG-4400 open %d: two Undos remove both mates (%d left, "
              "%d joints)" % (opened, doc.UndoCount, len(joints())))
        close_all()


try:
    lightweight_rows()
    mate_rows()
except Exception as exc:
    import traceback
    traceback.print_exc()
    check(False, "raised %r" % exc)
finally:
    finish("BUG-4384/4399/4400 GUI CHECK")
