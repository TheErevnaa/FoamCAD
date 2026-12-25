# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4384 / BUG-4399 / BUG-4400 (R16-C1): Lightweight on A1_alt's Hinge, the refusal's Notices entry, Mate undo.

Run with ``Distribution/gui_evidence.py --script Test/bug4384_hinge_lightweight_gui_check.py``; the session record
is the result. ``build`` makes the assemblies the bugs were found on, small (plan-026 sessions/w4-draft-b A1_alt and
fixtures/bug4253-a1 W4a-A1): four parts, each in its own file, on three joints.

1. BUG-4384: A1_alt is saved with three joints whose Shaft/BodyLink references are already lost ("?Face9"); the
   GUI opens them Touched. Hinge picked in the Structure tree (the assembly with sub-path "Hinge."), Lightweight:
   it must commit (one undo step, Hinge a box, no part moved) and name those joints in one warning, not roll back
   with "A1_Assembly broke 3 dependent object(s)". Undo gives Hinge back.
2. BUG-4399: Shaft picked, Lightweight: refused up front (drawing dimensions), and the refusal is ONE Notices entry.
3. BUG-4400, BUG-5016: on three fresh opens of an assembly whose bracket file still waits for a rebuild, two Mates
   each through the Mate card (references typed, Enter): each adds one undo step to the assembly and none to the part documents.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import Gui, check, finish, note, settle  # noqa: E402

import FoamApp  # noqa: E402
import q20_scale_fixture  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

#: Part file: the solids fused in it (kind, size, position). Bracket and Shaft lose all but the first when the joints
#: on them are to be lost.
PARTS = {"Bracket": (("Box", (100, 60, 10), (0, 0, 0)), ("Box", (30, 60, 20), (0, 0, 10)), ("Box", (20, 20, 6), (60, 20, 10))),
         "Housing": (("Box", (30, 30, 20), (0, 0, 0)), ("Cylinder", (6, 30), (15, 15, 20))),
         "Shaft": (("Cylinder", (5, 60), (0, 0, 0)), ("Cylinder", (9, 8), (0, 0, 20))),
         "Hinge": (("Box", (20, 20, 4), (0, 0, 0)), ("Box", (4, 20, 15), (0, 0, 4)))}


def face(shape, z=None, radius=None):
    """The number of the flat upward face at height ``z``, or of the cylinder of ``radius``."""
    return "Face%d" % next(n for n, f in enumerate(shape.Faces, 1)
                           if (radius is None and f.Surface.TypeId == "Part::GeomPlane" and f.normalAt(0, 0).z > 0.9
                               and abs(f.CenterOfMass.z - z) < 1e-6)
                           or (radius is not None and abs(getattr(f.Surface, "Radius", 0) - radius) < 1e-6))


def build(lost):
    """(path, refs) of a fresh A1.foamcad with its part files. ``lost``: the three joints name faces their part no longer
    has, and a drawing dimensions Shaft; otherwise the bracket's file is saved with an edit it still waits to rebuild."""
    folder = Path(tempfile.mkdtemp(prefix="bug4384_"))
    parts = {}
    for name, solids in PARTS.items():
        doc = parts[name] = FoamApp.newDocument(name)
        made = []
        for n, (kind, size, at) in enumerate(solids):
            solid = doc.addObject("Part::" + kind, "Solid%d" % n)
            for prop, value in zip(("Length", "Width", "Height") if kind == "Box" else ("Radius", "Height"), size):
                setattr(solid, prop, value)
            solid.Placement.Base = FoamApp.Vector(*at)
            made.append(solid)
        doc.addObject("Part::MultiFuse", "Body").Shapes = made
        doc.recompute()
        doc.saveAs(str(folder / (name + ".foamcad")))
    doc = FoamApp.newDocument("A1")
    doc.saveAs(str(folder / "A1.foamcad"))  # links to other files need it saved
    run = q20_scale_fixture.session(doc)
    run("CAD.ASSEMBLY.CREATE", name="A1_Assembly")
    for name, part in parts.items():
        run("CAD.ASSEMBLY.INSERT", assembly="A1_Assembly", fix_first=False, source="Body", source_document=part.Name,
            name="BodyLink" if name == "Bracket" else name)
    run("CAD.ASSEMBLY.GROUND", assembly="A1_Assembly", target="BodyLink")
    shapes = {name: part.Body.Shape for name, part in parts.items()}
    bracket = shapes["Bracket"]
    for name, kind, first, second in (
            ("J1_flange_flip", "Fixed", "Housing." + face(shapes["Housing"], z=20), "BodyLink." + face(bracket, z=16)),
            ("R3_shaft_concentric_bore", "Cylindrical", "Shaft." + face(shapes["Shaft"], radius=9), "Housing." + face(shapes["Housing"], radius=6)),
            ("J2_hinge_on_plate", "Fixed", "Hinge." + face(shapes["Hinge"], z=4), "BodyLink." + face(bracket, z=16))):
        if lost or name != "J1_flange_flip":  # Housing is free for the mates
            run("CAD.ASSEMBLY.JOINT.CREATE", assembly="A1_Assembly", joint_type=kind, reference1=first, reference2=second, name=name)
    if lost:
        page, view = doc.addObject("TechDraw::DrawPage", "Drawing"), doc.addObject("TechDraw::DrawViewPart", "Front")
        page.Template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
        page.Template.Template = str(next((Path(FoamApp.getResourceDir()) / "Mod/TechDraw/Templates").rglob("*.svg")))
        page.addView(view)
        view.Source = [doc.Shaft]
        size = doc.addObject("TechDraw::DrawViewDimension", "ShaftLength")
        size.Type = "Distance"
        size.References3D = [(doc.Shaft, "Edge1")]
        page.addView(size)
        for name in ("Bracket", "Shaft"):
            parts[name].Body.Shapes = [parts[name].Solid0, parts[name].addObject("Part::Box", "Far")]
            parts[name].Far.Placement.Base.z = 1 if name == "Shaft" else 5
            parts[name].recompute()
        doc.recompute()
    else:
        parts["Bracket"].Solid0.Length = 105  # not rebuilt
    for part in (*parts.values(), doc):
        part.save()
    path = doc.FileName
    refs = "Housing." + face(shapes["Housing"], z=20), "BodyLink." + face(bracket, z=10)
    close_all()
    return path, refs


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
    path, _refs = build(lost=True)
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
        path, (housing, bracket) = build(lost=False)
        doc = FoamApp.openDocument(str(path))
        FoamApp.setActiveDocument(doc.Name)
        settle(1500)
        others = {d.Name: d for d in FoamApp.listDocuments().values() if d is not doc}
        waiting = [n for n, d in others.items() if any("Touched" in o.State for o in d.Objects)]
        note("open %d: part documents that wait for a rebuild: %s" % (opened, waiting))
        joints = lambda: sorted(o.Name for o in doc.Objects if hasattr(o, "JointType"))  # noqa: E731
        opened_with = len(joints())
        for n, (first, second) in enumerate(((housing, bracket), (bracket, housing)), 1):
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
            dialog = card()  # OD-1: gone once the mate is made
            status = dialog.findChild(QtWidgets.QLabel, "FoamCADMateStatus") if dialog else None
            grown = {name: d.UndoCount for name, d in others.items() if d.UndoCount != parts[name]}
            note("%s: %s + %s: card %r; new joints %s; undo %d -> %d %s; part documents' undo changed: %s" % (
                tag, first, second, status.text() if status else None, made, undo, doc.UndoCount,
                doc.UndoNames[:3], grown))
            check(len(made) == 1, tag + ": one joint made")
            check(doc.UndoCount == undo + 1, tag + ": one undo step (%d -> %d)" % (undo, doc.UndoCount))
            check(not grown, tag + ": no undo step in the part documents (%s)" % grown)
            if dialog:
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
