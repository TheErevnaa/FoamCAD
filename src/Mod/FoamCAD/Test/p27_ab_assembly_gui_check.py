# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AB, live GUI: assembly rows of replays P5 (R509 in-document, R516 BUG-4080 / BUG-4081) and P9
(R808 BUG-3693).

Run with ``Distribution/gui_evidence.py --script Test/p27_ab_assembly_gui_check.py``. Fixture copies only: the A1
files of plan-026 session w4-assembly-b are copied into a temporary folder (``FOAMCAD_AB_A1`` overrides the source).

1. R509 in-document: a box 'Bracket' and an assembly with two instances of it, both in this document. The top face
   of instance Bracket1 is picked in the assembly (Asm / Bracket1.FaceN) and Pull runs from the command with 3 typed
   and Enter: one undo step, status 'Edited part Bracket (2 instances)', both instances 600 mm3 larger; one Ctrl+Z
   puts both back.
2. BUG-4080: A1 open, M7 (the Shaft's part) opened in its own tab, its top face pulled 3 mm, saved, the A1 tab
   activated again: the assembly re-solves, the Shaft shows the edited part, and (BUG-4246) A1's undo stack gains no
   'Assembly Solve' step.
3. BUG-4081: A1 reopened with M9_hinge_final.foamcad renamed away, then Assembly Solve: refused with the missing
   path in words, not 'internal error'.
4. BUG-3693 (replay R808): A1 opened with M7.foamcad absent. The after-open warning names the component 'Shaft'
   (shown as 'Shaft (Body) -> .../M7.foamcad (file not found)'), the DOF summary refresh paints the native tree row
   R3_shaft_concentric_bore004 red, and Assembly Solve names M7.foamcad instead of 'internal error'. The warning is
   taken from the open hook (open_session.note_missing_references) with user_warning captured; a real Ctrl+O shows
   the same text in Notices.
5. BUG-3918 (replay R846): A1 of plan-026 session w2-grid-final-a (``FOAMCAD_AB_A1_GRID``). M6_bracket opened in
   its own tab, its base top pulled 5 mm, saved, A1 activated again. H1 still joins the hinge pin to the R3.5 hole
   (a cylinder, not the 15 mm2 plane that took the number Face18), it is not suppressed, Assembly Solve succeeds
   without 'native solver returned' and the Hinge does not move.
6. BUG-4094 / BUG-3920 (replay R847): a face of the Housing component picked in the assembly (the pick resolves to
   M5's PolarPattern001), Move Face, Target Component, Copy, Position X + 40 on what it shows, Done: a new
   component 40 mm along X from Housing, Housing where it was, no 'No object named' refusal.
"""
import os
import shutil
import tempfile
import time

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

from foamcad.facade.envelope import Quantity
from job_wait import resolve as _settled  # 2D.2: a routed command's result, once it ended

A1_SOURCE = os.environ.get("FOAMCAD_AB_A1", r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w4-assembly-b")
FILES = ("A1.foamcad", "M5.foamcad", "M6_bracket.foamcad", "M7.foamcad", "M9_hinge_final.foamcad")
A1_GRID = os.environ.get("FOAMCAD_AB_A1_GRID",
                         r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w2-grid-final-a")
failed = []


def mm(value):
    return Quantity(float(value), "mm")


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=80):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def wait_until(condition, timeout=30.0, step=100):
    end = time.monotonic() + timeout
    while True:
        settle(step)
        try:
            if condition():
                return True
        except RuntimeError:
            return False
        if time.monotonic() > end:
            return False


def status_text():
    bar = Gui.getMainWindow().statusBar()
    return bar.currentMessage() if bar is not None else ""


def activate(doc):
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    Gui.activateView("Gui::View3DInventor", True)
    settle(500)


def top_face(shape):
    return max(range(len(shape.Faces)), key=lambda i: shape.Faces[i].CenterOfMass.z) + 1


def r509_in_document():
    from Gui import options_host
    from Gui.commands import invoke

    doc = App.newDocument("P27ABR509")
    activate(doc)
    invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Bracket", length=mm(20), width=mm(10), height=mm(5))
    wait_until(lambda: doc.getObject("Bracket") is not None, 10)
    invoke("CAD.ASSEMBLY.CREATE", name="Asm")
    wait_until(lambda: doc.getObject("Asm") is not None, 10)
    invoke("CAD.ASSEMBLY.INSERT", assembly="Asm", sources=[{"object": "Bracket", "name": "Bracket1"},
                                                           {"object": "Bracket", "name": "Bracket2"}],
           position=(mm(0), mm(0), mm(0)))
    if not check(wait_until(lambda: doc.getObject("Bracket2") is not None, 10), "R509: two instances in Asm"):
        return
    invoke("CAD.ASSEMBLY.PLACE", target="Bracket2", position=[mm(40), mm(0), mm(0)])
    settle(300)
    Gui.SendMsgToActiveView("ViewFit")
    links = [doc.getObject("Bracket1"), doc.getObject("Bracket2")]
    volumes = [link.Shape.Volume for link in links]
    face = top_face(links[0].Shape)
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, "Asm", "Bracket1.Face%d" % face)
    settle(200)
    undo0 = doc.UndoCount
    import Gui.commands as commands_module
    said, write = [], commands_module.user_warnings  # the warning line lands in Notices; the prompt moves on

    def capture(texts):
        texts = list(texts)
        said.extend(texts)
        return write(texts)

    commands_module.user_warnings = capture
    Gui.runCommand("FoamCAD_Pull")
    form = None
    if wait_until(lambda: options_host._find() is not None and options_host._find().isVisible(), 15):
        form = options_host._find()
    fields = getattr(form, "_foamcad_fields", {}) if form is not None else {}
    if not check("distance" in fields, "R509: Pull opens its options on the picked instance face"):
        return
    editor = fields["distance"][0].lineEdit()
    QtTest.QTest.mouseClick(editor, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, editor.rect().center())
    QtTest.QTest.keyClick(editor, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
    QtTest.QTest.keyClicks(editor, "3")
    settle(800)
    QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Return)
    wait_until(lambda: doc.UndoCount > undo0, 20)
    settle(300)
    doc.recompute()
    commands_module.user_warnings = write
    text = " ".join(said) + status_text()
    grown = [round(link.Shape.Volume - v, 3) for link, v in zip(links, volumes)]
    check(doc.UndoCount == undo0 + 1, "R509: one undo step (%d)" % (doc.UndoCount - undo0))
    check("Edited part Bracket (2 instances)" in text, "R509: status names the part and instances: %r" % text)
    check(all(abs(g - 600.0) < 1e-3 for g in grown), "R509: both instances grew 600 mm3: %s" % grown)
    Gui.runCommand("Std_Undo")
    settle(500)
    doc.recompute()
    check(all(abs(link.Shape.Volume - v) < 1e-3 for link, v in zip(links, volumes)), "R509: one Ctrl+Z restores both")
    if form is not None and hasattr(form, "_foamcad_close"):
        form._foamcad_close()
    App.closeDocument(doc.Name)


def r516_undo(folder):
    from Gui.commands import invoke

    a1 = App.openDocument(os.path.join(folder, "A1.foamcad"))
    activate(a1)
    shaft = next(o for o in a1.Objects if o.TypeId == "App::Link" and o.Label == "Shaft")
    m7 = App.openDocument(os.path.join(folder, "M7.foamcad"))
    activate(m7)
    body = m7.getObject("Body")
    invoke("DIRECT.PULL.PLANAR", base=body.Name, faces=[top_face(body.Shape)], distance=mm(3))
    wait_until(lambda: m7.UndoCount > 0, 20)
    Gui.runCommand("Std_Save")
    settle(800)
    undo0, names0 = a1.UndoCount, list(a1.UndoNames)
    activate(a1)
    followed = wait_until(lambda: shaft.LinkedObject is not None and shaft.LinkedObject.Name != "Body", 30)
    check(followed, "BUG-4080: the Shaft shows the edited part (%s)" % getattr(shaft.LinkedObject, "Name", None))
    settle(800)
    # BUG-4246 (lead ruling Q3): the refresh solve follows the part outside the undo history, so A1's undo stack
    # is what the user made; the BUG-4080 Ctrl+Z of an automatic solve no longer exists
    check(a1.UndoCount == undo0 and list(a1.UndoNames) == names0,
          "BUG-4246: the refresh adds no undo step to A1 (%s -> %s)" % (names0[:2], list(a1.UndoNames)[:2]))
    for doc in (a1, m7):
        App.closeDocument(doc.Name)
    for name in list(App.listDocuments()):
        if name in ("M5", "M6_bracket", "M7", "M9_hinge_final"):
            App.closeDocument(name)


def r516_missing(folder):
    from Gui.commands import invoke

    os.replace(os.path.join(folder, "M9_hinge_final.foamcad"), os.path.join(folder, "M9_renamed_away.foamcad"))
    a1 = App.openDocument(os.path.join(folder, "A1.foamcad"))
    activate(a1)
    settle(1500)
    result = _settled(invoke("CAD.ASSEMBLY.SOLVE", assembly="A1_Assembly"))
    settle(500)
    message = getattr(result, "message", "") or status_text()
    check("internal error" not in message and "M9_hinge_final.foamcad" in message and "missing" in message,
          "BUG-4081: the solve names the missing file: %r" % message)
    App.closeDocument(a1.Name)
    for name in list(App.listDocuments()):
        if name in ("M5", "M6_bracket", "M7"):
            App.closeDocument(name)


def r808_missing_shaft():
    from Gui import assembly_tree, open_session
    from Gui.commands import invoke
    from PySide6 import QtGui

    folder = tempfile.mkdtemp(prefix="p27ab_r808_")
    try:
        for name in FILES:
            if name != "M7.foamcad":
                shutil.copy2(os.path.join(A1_SOURCE, name), folder)
        path = os.path.join(folder, "A1.foamcad")
        a1 = App.openDocument(path)
        activate(a1)
        settle(1500)
        said = []
        import Gui.statusbar as statusbar
        saved = statusbar.user_warning
        statusbar.user_warning = said.append
        try:
            open_session.note_missing_references(a1, path)
        finally:
            statusbar.user_warning = saved
        text = said[0] if said else ""
        check("Shaft (Body) -> " in text and "M7.foamcad (file not found)" in text,
              "BUG-3693: the open warning names the component Shaft: %r" % text)
        assembly = a1.getObjectsByLabel("A1_Assembly")[0]
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(a1.Name, assembly.Name)
        report = assembly_tree.refresh_dof(assembly, force=True)
        settle(300)
        check(report is not None and "R3_shaft_concentric_bore" in (report.get("missing_part_joints") or ()),
              "BUG-3693: the DOF report lists R3 as a relation of the missing part: %r" % (report or {}).get("message"))
        red = []
        for tree in Gui.getMainWindow().findChildren(QtWidgets.QTreeWidget):
            iterator = QtWidgets.QTreeWidgetItemIterator(tree)
            while iterator.value():
                item = iterator.value()
                if item.text(0) == "R3_shaft_concentric_bore004":
                    red.append(item.foreground(0).color() == QtGui.QColor(assembly_tree.OFFENDER_COLOR))
                iterator += 1
        check(bool(red) and all(red), "BUG-3693: the R3_shaft_concentric_bore004 tree row is red: %r" % red)
        result = _settled(invoke("CAD.ASSEMBLY.SOLVE", assembly="A1_Assembly"))
        settle(500)
        message = getattr(result, "message", "") or status_text()
        check("internal error" not in message and "Shaft: the file of its part is missing" in message
              and "M7.foamcad" in message, "BUG-3693: the solve names the missing Shaft file: %r" % message)
        App.closeDocument(a1.Name)
        for name in list(App.listDocuments()):
            if name in ("M5", "M6_bracket", "M9_hinge_final"):
                App.closeDocument(name)
    finally:
        shutil.rmtree(folder, True)


def fixture_copy(source, prefix):
    folder = tempfile.mkdtemp(prefix=prefix)
    for name in FILES:
        shutil.copy2(os.path.join(source, name), folder)
    return folder


def close_folder(folder):
    for doc in list(App.listDocuments().values()):
        if os.path.normcase(os.path.dirname(doc.FileName or "")) == os.path.normcase(folder):
            App.closeDocument(doc.Name)


def r846_stale_joint():
    from foamcad.cad import assembly_joint_repair as repair
    from Gui.commands import invoke

    folder = fixture_copy(A1_GRID, "p27ab_r846_")
    try:
        a1 = App.openDocument(os.path.join(folder, "A1.foamcad"))
        activate(a1)
        h1 = a1.getObjectsByLabel("H1_hinge_hole_concentric")[0]
        hinge = a1.getObject("Hinge")
        hinge_at = hinge.Placement.copy()
        check(h1.Reference2[1][0] == "Face18", "BUG-3918: H1 starts on BodyLink Face18 (%s)" % h1.Reference2[1][0])
        body = a1.getObject("BodyLink").LinkedObject
        m6 = App.openDocument(os.path.join(folder, "M6_bracket.foamcad"))
        activate(m6)
        body = m6.getObject(body.Name)
        top = max((f.Area, i) for i, f in enumerate(body.Shape.Faces, 1)
                  if type(f.Surface).__name__ == "Plane" and f.normalAt(0, 0).z > 0.99)[1]
        undo0 = m6.UndoCount
        invoke("DIRECT.PULL.PLANAR", base=body.Tip.Name, faces=[top], distance=mm(5))
        check(wait_until(lambda: m6.UndoCount > undo0, 20), "BUG-3918: the base top of M6 pulled 5 mm")
        Gui.runCommand("Std_Save")
        settle(800)
        activate(a1)
        settle(1500)
        assembly = next(o for o in a1.Objects if o.TypeId == "Assembly::AssemblyObject")
        result = _settled(invoke("CAD.ASSEMBLY.SOLVE", assembly=assembly.Name))
        settle(500)
        warnings = list(getattr(result, "warnings", ()) or ())
        check(getattr(result, "succeeded", False) and not [w for w in warnings if "native solver returned" in w],
              "BUG-3918: Assembly Solve succeeds after the pull: %r %r" % (getattr(result, "message", ""), warnings))
        face = repair._local_shape(h1.Reference2[0]).getElement(h1.Reference2[1][0])
        check(type(face.Surface).__name__ == "Cylinder" and abs(face.Surface.Radius - 3.5) < 1e-6,
              "BUG-3918: H1 is on the R3.5 hole, not a plane (%s, %s)" % (h1.Reference2[1][0],
                                                                         type(face.Surface).__name__))
        check(not h1.Suppressed, "BUG-3918: H1 is not suppressed")
        check(hinge.Placement.isSame(hinge_at, 1e-6), "BUG-3918: the Hinge stays: %s" % hinge.Placement)
    finally:
        close_folder(folder)
        shutil.rmtree(folder, True)


def r847_move_face_component():
    from Gui import open_part, options_host

    folder = fixture_copy(A1_SOURCE, "p27ab_r847_")
    try:
        a1 = App.openDocument(os.path.join(folder, "A1.foamcad"))
        activate(a1)
        settle(1000)
        housing = a1.getObject("Housing")
        assembly = next(o for o in a1.Objects if o.TypeId == "Assembly::AssemblyObject")
        tip = housing.LinkedObject.Tip.Name
        at = housing.Placement.copy()
        links0 = {o.Name for o in a1.Objects if o.TypeId == "App::Link"}
        face = top_face(housing.LinkedObject.Shape)
        picked = None
        for sub in ("%s.%s.Face%d" % (housing.Name, tip, face), "%s.Face%d" % (housing.Name, face)):
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(a1.Name, assembly.Name, sub)
            settle(200)
            entries = Gui.Selection.getSelectionEx()
            if entries and open_part.picked_component(Gui.Selection.getSelectionEx("", 0)) is housing:
                picked = entries[0].Object
                break
        if not check(picked is not None, "BUG-4094: a face of Housing picked in the assembly (%r)"
                     % getattr(picked, "Name", None)):
            return
        print("  pick resolves to %s of %s" % (picked.Name, picked.Document.Name), flush=True)
        Gui.runCommand("FoamCAD_MoveFace")
        dock = None
        if wait_until(lambda: options_host._find() is not None and options_host._find().isVisible(), 15):
            dock = options_host._find()
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        if not check("target" in fields, "BUG-4094: Move Face opens its options"):
            return
        fields["target"][0].setCurrentText("Component")
        settle(300)
        # Position shows Housing where the move reads it: 40 more than shown puts the copy 40 mm along X
        x = fields["position_x"][0].value()
        print("  Position X shown for Housing: %s" % x, flush=True)
        fields["copy"][0].setChecked(True)
        fields["position_x"][0].setValue(x + 40.0)
        settle(300)
        result = _settled(dock._foamcad_apply())
        settle(800)
        message = getattr(result, "message", "") or status_text()
        made = [o for o in a1.Objects if o.TypeId == "App::Link" and o.Name not in links0]
        check("no object named" not in message.lower(), "BUG-4094: Done is not refused: %r" % message)
        # the field shows 4 decimals
        check(len(made) == 1 and abs(made[0].Placement.Base.x - (at.Base.x + 40.0)) < 1e-3,
              "BUG-4094: one copy 40 mm along X: %s" % [(o.Name, str(o.Placement)) for o in made])
        check(housing.Placement.isSame(at, 1e-6), "BUG-4094: Housing stays: %s" % housing.Placement)
        if hasattr(dock, "_foamcad_close"):
            dock._foamcad_close()
    finally:
        close_folder(folder)
        shutil.rmtree(folder, True)


def run():
    r509_in_document()
    folder = tempfile.mkdtemp(prefix="p27ab_gui_")
    try:
        for name in FILES:
            shutil.copy2(os.path.join(A1_SOURCE, name), folder)
        r516_undo(folder)
        for name in ("M7.foamcad",):  # the Pull saved M7: start the missing-file case from the fixture again
            shutil.copy2(os.path.join(A1_SOURCE, name), folder)
        r516_missing(folder)
    finally:
        shutil.rmtree(folder, True)
    r808_missing_shaft()
    r846_stale_joint()
    r847_move_face_component()
    print("p27_ab_assembly_gui_check: %d failed" % len(failed), flush=True)
    if failed:
        raise AssertionError("; ".join(failed))


run()
