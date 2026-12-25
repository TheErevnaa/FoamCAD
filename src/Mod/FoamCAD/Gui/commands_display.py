# SPDX-License-Identifier: LGPL-2.1-or-later
"""Delete, show, hide, colour and make-component through the facade.

The GUI reached these through FoamCAD's own Std_Delete, Std_HideSelection and
Std_SetAppearance, so a person missed what the facade operations add:
CAD.DELETE's obstacle-fuse repair and region retirement (BUG-032/033),
CAD.VISIBILITY.SET's consumed-operand and joint-marker rules (BUG-003/034/045)
and CAD.APPEARANCE.SET's stored colour (BUG-043). What an operation does not
cover -- sketch geometry in edit mode, folders, assemblies, joints, links --
still goes to FoamCAD's own command.
"""

from __future__ import annotations

import os
import shutil
import threading
import time

import FoamApp
import FoamGui

try:
    from .icon_map import icon_path
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from icon_map import icon_path  # type: ignore[no-redef]
try:
    from . import cut_regions, native_tasks, temp_display
    from .native_tasks import run_command
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import cut_regions  # type: ignore[no-redef]
    import native_tasks  # type: ignore[no-redef]
    import temp_display  # type: ignore[no-redef]
    from native_tasks import run_command  # type: ignore[no-redef]
try:
    from .statusbar import user_message, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_message, user_warning  # type: ignore[no-redef]
try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr, trn
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]


def _invoke(command_id, **params):
    try:
        from .commands import invoke
    except ImportError:  # pragma: no cover - flat import path
        from commands import invoke  # type: ignore[no-redef]
    return invoke(command_id, **params)


def _invoke_then(command_id, then, **params):
    """`_invoke` that hands the result to `then` on the GUI thread once the command committed (PLAN-019 P3)."""
    try:
        from .commands import invoke
        from .family_async import call
    except ImportError:  # pragma: no cover - flat import path
        from commands import invoke  # type: ignore[no-redef]
        from family_async import call  # type: ignore[no-redef]
    return call(invoke, command_id, then, **params)


def selected_objects():
    """Selected objects of the active document, a sub-element pick as its object."""
    doc = FoamApp.ActiveDocument
    if doc is None:
        return []
    found = []
    for entry in FoamGui.Selection.getSelectionEx(doc.Name):
        obj = entry.Object
        if obj is not None and obj not in found:
            found.append(obj)
    return found


def facade_deletable(obj) -> bool:
    """Whether CAD.DELETE owns deleting `obj`: a shaped body, not a container.

    Folders, components and PartDesign bodies ask FoamCAD what to do with
    their members; assemblies, joints, links and origin features have their
    own native handling. Those stay with Std_Delete. A feature or sketch
    inside a PartDesign Body is the facade's (BUG-2487): CAD.DELETE takes it
    out of the Body (the Body relinks its Tip and the next feature) with the
    hidden axis line or binder a revolve made.
    """
    type_id = str(getattr(obj, "TypeId", ""))
    if type_id.startswith(("Assembly::", "App::Link", "App::Origin", "App::Line",
                           "App::Plane", "App::Point", "PartDesign::Body")):
        return False
    if hasattr(obj, "JointType") or hasattr(obj, "ObjectToGround"):
        return False
    if getattr(obj, "hasExtension", lambda *_: False)("App::GroupExtension"):
        return False
    return getattr(obj, "Shape", None) is not None


def _in_edit() -> bool:
    gui_doc = getattr(FoamGui, "ActiveDocument", None)
    return gui_doc is not None and gui_doc.getInEdit() is not None


def _assembly_in_edit() -> bool:
    from . import toolmode

    return toolmode.assembly_in_edit(FoamGui.ActiveDocument)


def _native_delete(objects):
    FoamGui.Selection.clearSelection()
    for obj in objects:
        FoamGui.Selection.addSelection(obj)
    run_command("Std_Delete")


class _DisplayCommand(_FoamCADCommand):
    menu_text = ""
    tool_tip = ""
    icon_key = "whatsthis"
    operation_id = ""

    def GetResources(self):  # noqa: N802 - FoamCAD API
        # The base appends the row's disclosure when it is uncertified (BUG-194).
        resources = super().GetResources()
        resources["Pixmap"] = icon_path(self.icon_key)
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        # ISSUE-25: the ribbon polls this; hasSelection stops at the first entry
        # instead of building a list of every selected object (2,000 after a lasso).
        return FoamApp.ActiveDocument is not None and FoamGui.Selection.hasSelection("", 1)

    #: What the disabled control asks for, in the words of its tooltip (N9-09).
    needs = "select what it acts on first"

    def unavailable_reason(self):
        """Why `IsActive` is false now, as the ribbon, Find Command and the tree menu all say it; "" when it can run."""
        if FoamApp.ActiveDocument is None:
            return "open a document first"
        if self.IsActive():
            return ""
        return self._reason_in_document()

    def _reason_in_document(self):
        return self.needs


#: Set by a test to answer the "remove from drawings" question without a dialog (callable(names) -> bool).
DRAWN_CONFIRM = [None]


def drawn_bodies(objects):
    """{body name: [TechDraw object names]} for the bodies a drawing view or dimension still uses (BUG-714)."""
    try:
        from foamcad.drawing.handlers import drawn_users
    except ImportError:  # pragma: no cover - plain CPython
        return {}
    found = {}
    for obj in objects:
        users = drawn_users(obj)
        if users:
            found[obj.Name] = users
    return found


def confirm_remove_from_drawings(drawn):
    """Ask whether to delete bodies that drawings still draw, taking them out of those views (BUG-714)."""
    hook = DRAWN_CONFIRM[0]
    names = sorted(drawn)
    if hook is not None:
        return bool(hook(names))
    from PySide import QtWidgets  # noqa: PLC0415

    box = QtWidgets.QMessageBox(FoamGui.getMainWindow())
    box.setIcon(QtWidgets.QMessageBox.Question)
    box.setWindowTitle(tr("Delete drawn body"))
    one = len(names) == 1
    box.setText((tr("%s is drawn on a drawing sheet.") if one else tr("%s are drawn on a drawing sheet.")) %
                ", ".join(names))
    box.setInformativeText(tr("Delete removes it from those views (a view left empty goes too; its dimensions on it "
                              "are flagged). One Undo brings everything back.") if one else
                           tr("Delete removes them from those views (a view left empty goes too; its dimensions on "
                              "them are flagged). One Undo brings everything back."))
    go = box.addButton(tr("Delete and remove from views"), QtWidgets.QMessageBox.AcceptRole)
    box.addButton(QtWidgets.QMessageBox.Cancel)
    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    box.exec()
    return box.clickedButton() is go and not document_left(before)


def _delete_native(native):
    native = [obj for obj in native if FoamApp.ActiveDocument.getObject(obj.Name) is obj]
    if native:
        _native_delete(native)


def scene_delete_steps(objects):
    """``([(operation, params), ...], rest)``: the scene lights and dynamic grids of *objects* as their CAD.SCENE.*
    deletes, and what is left. BUG-4581/4588: they have no shape, so Delete, Shift+Delete and Ctrl+X handed them to
    Std_Delete (App removeObject) instead of CAD.SCENE.LIGHT.DELETE / CAD.SCENE.GRID.SET ``remove``."""
    from foamcad.scene import model as m

    lights = [obj.Name for obj in objects if m.scene_type(obj) == m.TYPE_LIGHT]
    grids = [obj.Name for obj in objects if m.scene_type(obj) == m.TYPE_GRID]
    steps = [(m.OP_LIGHT_DELETE, {"lights": lights})] if lights else []
    steps += [(m.OP_GRID_SET, {m.GRID_REF_KEY: name, m.GRID_REMOVE_KEY: True}) for name in grids]
    rest = [obj for obj in objects if m.scene_type(obj) not in (m.TYPE_LIGHT, m.TYPE_GRID)]
    return steps, rest


def occurrence_delete_steps(objects):
    """``([(operation, params)], rest, refusal)`` for Delete. BUG-4729: the occurrences of *objects* that sit
    directly in an assembly go through CAD.ASSEMBLY.DELETE.OCCURRENCE, not Std_Delete (App removeObject); it takes
    their own joints in that assembly along (BUG-5008). Several are one CAD.BATCH, one undo step. *rest* is what is left
    for the other paths. Anything else built on an occurrence (*refusal*, a whole sentence for the status bar) stops
    the whole Delete: no steps, nothing deleted."""
    from foamcad.cad.assembly_export import is_assembly, is_occurrence
    from foamcad.cad.assembly_joint_repair import joints_referencing

    items, rest = [], []
    for obj in objects:
        parents = [p for p in getattr(obj, "InList", ()) if is_assembly(p) and obj in getattr(p, "Group", ())]
        if not (is_occurrence(obj) and len(parents) == 1):
            rest.append(obj)
            continue
        assembly = parents[0]
        own = [joint for owner, joint in joints_referencing(getattr(obj, "Document", None), obj) if owner is assembly]
        others = [o for o in getattr(obj, "InList", ()) if o is not assembly and not any(o is j for j in own)]
        if others:
            return [], list(objects), tr("[FoamCAD] Delete: {part} was not deleted; {other} is built on it. "
                                         "Nothing was deleted.\n").format(part=obj.Label, other=others[0].Label)
        items.append(("CAD.ASSEMBLY.DELETE.OCCURRENCE", {"assembly": assembly.Name, "target": obj.Name}))
    if len(items) > 1:
        items = [("CAD.BATCH", {"steps": [{"id": "s%d" % number, "operation": op, "params": params}  # i18n-ok: op ids
                                          for number, (op, params) in enumerate(items, 1)]})]
    return items, rest, ""


def _invoke_chain(steps, done):
    """Run *steps* one after another (each its own undo step); `done()` once every one has committed."""
    if not steps:
        done()
        return
    (operation, params), later = steps[0], steps[1:]
    _invoke_then(operation, lambda result: (result is not None and result.succeeded
                                            and _invoke_chain(later, done)), **params)


class Delete(_DisplayCommand):
    menu_text = "Delete"
    tool_tip = ("Delete the selected bodies and show again the operands nothing else uses; "
                "removing one obstacle repairs the fused obstacles and the domain cut from them")
    icon_key = "delete"
    operation_id = "CAD.DELETE"
    needs = "select the bodies to delete first"

    operands = False

    def Activated(self):  # noqa: N802 - FoamCAD API
        if _in_edit():  # sketch geometry and other in-edit deletions are native
            steps, rest, refusal = (occurrence_delete_steps(selected_objects()) if _assembly_in_edit()
                                    else ([], [], ""))
            if refusal:
                user_warning(refusal)
                return
            if steps:  # BUG-4729: in an active assembly (in edit) its occurrences still go through the facade op
                _invoke_chain(steps, lambda: rest and _native_delete(
                    [o for o in rest if FoamApp.ActiveDocument.getObject(o.Name) is o]))
                return
            FoamGui.runCommand("Std_Delete")
            return
        if self._sub_element_pick():
            return
        objects = selected_objects()
        drawing = [obj for obj in objects if str(getattr(obj, "TypeId", "")).startswith("TechDraw::")]
        if drawing:  # PLAN-021 A5-28: sheet objects go through DRAWING.DELETE, then the rest as below
            rest = [obj for obj in objects if obj not in drawing]

            def then(result):
                if result is not None and result.succeeded and rest:
                    self._delete([o for o in rest if FoamApp.ActiveDocument.getObject(o.Name) is o])

            _invoke_then("DRAWING.DELETE", then, objects=[obj.Name for obj in drawing])
            return
        self._delete(objects)

    def _delete(self, objects):
        from foamcad.cad.assembly_operations import refuse_locked  # noqa: PLC0415
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415

        try:  # F-8-11: also what goes to Std_Delete, as a layer or a text
            refuse_locked(objects)
        except GeometryError as exc:
            user_warning("[FoamCAD] %s\n" % kernel_words(exc))
            return
        steps, objects = scene_delete_steps(objects)
        if steps:  # BUG-4581/4588: lights and grids through CAD.SCENE.*, then the rest as below
            rest = objects
            _invoke_chain(steps, lambda: rest and self._delete(
                [o for o in rest if FoamApp.ActiveDocument.getObject(o.Name) is o]))
            return
        steps, objects, refusal = occurrence_delete_steps(objects)
        if refusal:
            user_warning(refusal)
            return
        if steps:  # BUG-4729: assembly occurrences through CAD.ASSEMBLY.DELETE.OCCURRENCE, then the rest as below
            rest = objects
            _invoke_chain(steps, lambda: rest and self._delete(
                [o for o in rest if FoamApp.ActiveDocument.getObject(o.Name) is o]))
            return
        governed = [obj for obj in objects if facade_deletable(obj)]
        native = [obj for obj in objects if obj not in governed]
        if governed:
            params = {"operands": True} if self.operands else {}
            drawn = drawn_bodies(governed)
            if drawn:  # BUG-714: a drawn body is refused unless the person agrees to leave the views
                if not confirm_remove_from_drawings(drawn):
                    return
                params["remove_from_drawings"] = True
            def native_rest(result):
                if result is None or not result.succeeded:
                    return  # refused and reported; the native rest waits for a retry
                _delete_native(native)

            _invoke_then("CAD.DELETE", native_rest, objects=[obj.Name for obj in governed], **params)
            return
        _delete_native(native)


    def _sub_element_pick(self) -> bool:
        """BUG-480: a face/edge pick resolves to its body, so never delete the body.

        Faces of one body go to Fill (DIRECT.FILL.FACE_SET, one undo step); anything
        else with a sub-element (edges, vertices, a body plus a face, faces of several
        bodies) is refused with nothing deleted. Returns True when it handled the pick.
        """
        entries = list(FoamGui.Selection.getSelectionEx())
        picked = [e for e in entries if any(getattr(e, "SubElementNames", ()))]
        if not picked:
            return False
        names = [e.Object.Name for e in picked]
        faces = []
        if len(entries) == 1:
            subs = [n for n in entries[0].SubElementNames if n]
            if subs and all(n.startswith("Face") and n[4:].isdigit() for n in subs):
                faces = [int(n[4:]) for n in subs]
        if faces:
            _invoke("DIRECT.FILL.FACE_SET", base=picked[0].Object.Name, faces=faces)
            return True
        user_warning(tr("[FoamCAD] Delete: %s has an edge or vertex picked, or a face picked "
                     "together with other objects, and Delete removes the whole body. Select "
                     "only bodies to delete them, or only the faces of one body to remove the "
                     "faces (Fill). Nothing was deleted.\n") %", ".join(names))
        return True


class DeleteWithHistory(Delete):
    menu_text = "Delete with Operands"
    tool_tip = ("Delete the selected bodies and the operands they were built from that "
                "nothing else uses (Shift+Delete)")
    icon_key = "deletehist"
    operands = True


class Cut(Delete):
    """Std_Cut is disabled in the 3D view (BUG-352); this is copy then CAD.DELETE."""

    menu_text = "Cut"
    tool_tip = "Copy the selected bodies to the clipboard and delete them"
    icon_key = "cutc"
    needs = "select the bodies to cut first"
    operands = True  # F-2-7: the copy holds what a body was built from, so the originals must not stay behind and show

    def _reason_in_document(self):
        if _in_edit():
            return "leave edit mode first (Cut is not offered while a sketch or feature is being edited)"
        return self.needs

    def GetResources(self):  # noqa: N802 - FoamCAD API
        # BUG-366: Ctrl+X reaches this command, not the stock Std_Cut that is disabled in the 3D view.
        resources = super().GetResources()
        resources.update({"Accel": "Ctrl+X"})
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return super().IsActive() and not _in_edit()

    def Activated(self):  # noqa: N802 - FoamCAD API
        # BUG-390: a face/edge pick resolves to its whole body, so Cut would delete the body.
        picked = [e.Object.Name for e in FoamGui.Selection.getSelectionEx()
                  if any(getattr(e, "SubElementNames", ()))]
        if picked:
            user_warning(tr("[FoamCAD] Cut: %s has a face or edge selected, and Cut removes the "
                         "whole body. Select the whole body to cut it, or use Pull/Combine to "
                         "remove material. Nothing was copied or deleted.\n") %", ".join(picked))
            return
        # The clipboard must be filled while the selection still exists. If CAD.DELETE then
        # refuses, the copy stays on the clipboard and the model is unchanged.
        cut_regions.remember(copy_with_dependencies())
        super().Activated()



class Copy(_DisplayCommand):
    """Std_Copy with feedback: it copies silently, so say how many (STALE-TOOLS row 6)."""

    menu_text = "Copy"
    tool_tip = "Copy the selected objects to the clipboard (Ctrl+C); Paste inserts them"
    icon_key = "copy"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None  # enabled, so the hint below is reachable

    def Activated(self):  # noqa: N802 - FoamCAD API
        picked = selected_objects()
        count = len(picked)
        if not count:
            user_warning(tr("[FoamCAD] Copy: select what to copy first\n"))
            return
        if _occurrences_only(picked):  # M7 D-B051-1: the tree menu's Copy fills what Paste linked reads
            _copy_from_shortcut()
            return
        copy_with_dependencies()
        user_message(tr("[FoamCAD] Copied %d object(s)\n") % count)


def copy_with_dependencies():
    """BUG-3708: Std_Copy opens the stock Object selection dialog when a picked body depends on others (a Pull
    result on its hidden operands). A body is copied with what it is built from in its document, without asking:
    those objects are selected for the copy only, then the selection is put back. PLAN-027 INT2: in an edit (a
    sketch's geometry picked) the selection is the edit's own and is left alone, as Cut leaves edit mode alone; the
    stock copy runs on it as before."""
    cut_regions.forget()
    _LAST_COPY["occurrences"] = False  # PLAN-035 A1: Ctrl+V pastes this copy, not occurrences copied before
    doc = FoamApp.ActiveDocument
    picked = [] if _in_edit() else selected_objects()
    try:
        needed = FoamApp.getDependentObjects(picked) if picked else []
    except Exception:  # noqa: BLE001 - the stock copy still runs (and asks)
        needed = []
    extra = [obj for obj in needed if obj not in picked and getattr(obj, "Document", None) is doc]
    for obj in extra:
        FoamGui.Selection.addSelection(obj)
    try:
        FoamGui.runCommand("Std_Copy")
    finally:
        for obj in extra:
            FoamGui.Selection.removeSelection(obj)
    return picked + extra


#: PLAN-035 A1: whether the last copy (Ctrl+C, the ribbon or the tree's Copy occurrences) took assembly occurrences:
#: every Paste then pastes them linked.
_LAST_COPY = {"occurrences": False}

#: PERF r7 (BUG-2597): Pastes asked for while commands of their document were still running, oldest first.
#: Each entry: {"doc": name, "waits": [Receipt], "clip": the clipboard as it was, or None}.
_PASTES: list = []


def _in_flight(doc_name) -> list:
    """Receipts of `doc_name`'s commands still running or queued that will make an undo step."""
    try:
        from . import job_host
    except ImportError:  # pragma: no cover - flat module path
        import job_host  # type: ignore[no-redef]
    from foamcad.facade.dispatch import NO_UNDO_OPERATIONS

    return [r for r in job_host.in_flight(doc_name)
            if not r.done and getattr(r.command, "command_id", "") not in NO_UNDO_OPERATIONS]


def _later(fn):  # pragma: no cover - replaced by unit tests
    from PySide6 import QtCore

    QtCore.QTimer.singleShot(0, fn)


def _copy_mime(data):  # pragma: no cover - GUI
    from PySide6 import QtCore

    copy = QtCore.QMimeData()
    for fmt in (data.formats() if data is not None else ()):
        copy.setData(fmt, data.data(fmt))
    return copy


def _clipboard_snapshot():  # pragma: no cover - GUI
    from PySide6 import QtWidgets

    return _copy_mime(QtWidgets.QApplication.clipboard().mimeData())


def _paste_clipboard(snapshot):  # pragma: no cover - GUI
    """Std_Paste of `snapshot`, the clipboard as it was when Paste was asked for; a newer copy is put back after."""
    if snapshot is None:
        run_command("Std_Paste")
        return
    from PySide6 import QtWidgets

    board = QtWidgets.QApplication.clipboard()
    now = board.mimeData()
    formats = list(snapshot.formats())
    if now is not None and list(now.formats()) == formats and all(now.data(f) == snapshot.data(f) for f in formats):
        run_command("Std_Paste")
        return
    newer = _copy_mime(now)
    board.setMimeData(snapshot)
    try:
        run_command("Std_Paste")
    finally:
        board.setMimeData(newer)


def _paste_into(doc, snapshot):
    from . import options_host

    before = {obj.Name for obj in getattr(doc, "Objects", ())}
    form_before = options_host._find()  # BUG-3282: a Move form opened from here on is the paste's
    _paste_clipboard(snapshot)
    cut_regions.give_back(doc, [obj for obj in getattr(doc, "Objects", ()) if obj.Name not in before])
    _later(lambda: _show_pasted(doc.Name, before, form_before))


#: What the next run of the Paste command does instead of asking for a Paste (`_in_a_command`).
_TURN: list = []


def _in_a_command(fn):
    """Run `fn` inside a command, as a Paste that did not have to wait runs: what a command does until it ends is one
    undo step, so the names that come with the paste are in the paste's step (F-11-22)."""
    _TURN.append(fn)
    FoamGui.runCommand("FoamCAD_Paste")
    while _TURN:  # the command is not available now
        _TURN.pop()()


def _overlapped(body, others) -> list:
    """Labels of the solid bodies among *others* whose boxes meet *body*'s (boxes: a note, not a clash check)."""
    from foamcad.cad.history import body_of

    box, found = body.Shape.BoundBox, []
    for other in others:
        shape = getattr(other, "Shape", None)
        if shape is None or not getattr(shape, "Solids", None) or body_of(other) is not None:
            continue
        if getattr(getattr(other, "ViewObject", None), "Visibility", True) and box.intersect(shape.BoundBox):
            found.append(other.Label)
    return found


def _show_pasted(doc_name, before, form_before=None):
    """D12 (BUG-3862): what was pasted is selected, a body gets the Move handles, and an overlap is said.

    BUG-3282: Move opens two turns after the selection (``_open_pasted``), and not again when the pick already
    opened an armed Move, or the Move left open on the cut body opened again on the paste (BUG-3237), so no turn
    builds its form twice."""
    doc = FoamApp.ActiveDocument
    if doc is None or doc.Name != doc_name:
        return
    if doc_name in native_tasks._pending:  # the paste's recompute has not been handed over yet
        native_tasks._schedule(native_tasks.FLUSH_DELAY_MS, lambda: _show_pasted(doc_name, before, form_before))
        return
    if _after_landing(doc_name, lambda: _show_pasted(doc_name, before, form_before)):
        return
    objects = getattr(doc, "Objects", ())
    new = [obj for obj in objects if obj.Name not in before]
    tops = [obj for obj in new if not any(user in new for user in getattr(obj, "InList", ()))]
    if not tops:
        return
    from . import options_host, toolmode

    tools = {options_host.active_tool(), getattr(toolmode.armed(), "tool_id", "")}
    if tools - {"", "Select", "Move"}:
        return  # another tool is open: its picks stay
    FoamGui.Selection.clearSelection()
    for obj in tops:
        FoamGui.Selection.addSelection(obj)  # an armed Move opens its form on this pick (toolmode)
    body = tops[0]
    if len(tops) != 1 or not getattr(getattr(body, "Shape", None), "Solids", None):
        return
    # Two turns on: the next one refreshes the status bar for this selection (a zero timer posted now too)
    _later(lambda: _later(lambda: _open_pasted(doc_name, body.Name, before, form_before)))


def _after_landing(doc_name, fn) -> bool:
    """BUG-3282 (lane D run 7): while the paste's recompute runs in a worker, `fn` waits for it (True), on a turn
    after the landing. The pick and Move's form were built beside that worker, whose Python held the GIL in turns
    (Move's 2 x 23 signal connects alone took 150 ms), and the landing's apply came in the same turns."""
    try:
        from . import job_host
    except ImportError:  # pragma: no cover - flat module path
        import job_host  # type: ignore[no-redef]

    waits = [r for r in job_host.in_flight(doc_name) if not r.done]
    if not waits:
        return False
    left = [len(waits)]

    def landed(_receipt):
        left[0] -= 1
        if not left[0]:
            _later(fn)

    for receipt in waits:
        receipt.add_done_callback(landed)
    return True


def _open_pasted(doc_name, name, before, form_before):
    """BUG-3282: two turns after the selection: Move on the pasted body, unless the pick already opened one."""
    doc = FoamApp.ActiveDocument
    if doc is None or doc.Name != doc_name:
        return
    objects = list(getattr(doc, "Objects", ()))
    tops = [obj for obj in objects if obj.Name == name]
    picked = [obj.Name for obj in FoamGui.Selection.getSelection(doc_name)]
    if not tops or picked != [name]:
        return  # undone, or something else picked since
    body = tops[0]
    from . import options_host, toolmode

    if {options_host.active_tool(), getattr(toolmode.armed(), "tool_id", "")} - {"", "Select", "Move"}:
        return  # another tool opened since: its picks stay
    form = options_host._find()
    if form is not None and form is not form_before and options_host.active_tool() == "Move":
        pass  # an armed Move opened its form on the pick, or the old one opened again on the paste: not twice
    elif body.isDerivedFrom("App::Part") or body.isDerivedFrom("App::Link"):
        # literal names: the non-facade gate reads them as view-only tool openers
        FoamGui.runCommand("FoamCAD_DirectMoveComponent")
    else:
        FoamGui.runCommand("FoamCAD_DirectMoveBody")
    _hold_paste_move(doc_name, [obj.Name for obj in tops], body.Label, toolmode.armed(), options_host._find())
    _rebase_on_landing(doc_name, options_host._find())
    over =_overlapped(body, [obj for obj in objects if obj.Name in before])
    if over:
        user_message(tr("[FoamCAD] Pasted %s at the same coordinates: it overlaps %s. Move is open to place it\n")
                     % (body.Label, ", ".join(over[:3])))


def _rebase_on_landing(doc_name, form):
    """BUG-3282: the paste's recompute lands after its Move opened. The form, with nothing edited, opened again when
    it landed (BUG-3237), a second Move build; now it takes that recompute as its model."""
    try:
        from . import job_host
    except ImportError:  # pragma: no cover - flat module path
        import job_host  # type: ignore[no-redef]
    from . import options_host

    waits = [r for r in job_host.in_flight(doc_name) if not r.done]
    rebase = getattr(form, "_foamcad_rebase", None)
    if not waits or rebase is None:
        return
    left = [len(waits)]

    def landed(_receipt):
        left[0] -= 1
        if not left[0] and options_host._find() is form:
            rebase()  # in the landing's own call, before the form's context check sees the change

    for receipt in waits:
        receipt.add_done_callback(landed)


#: BUG-4280: (document name, pasted object names, label, armed mode, Move form) of the Move a Paste opened.
_PASTE_MOVE = [None]


def paste_move_ends(held, names_now, armed, form, picked) -> bool:
    """BUG-4280: an undo took back the Paste whose body the Move was opened on, and that Move (its armed mode or
    its form) is still open with nothing else picked: it ends with the paste instead of staying open on nothing."""
    if held is None or set(held[1]) & set(names_now) or picked:
        return False
    return (armed is not None and armed is held[3]) or (form is not None and form is held[4])


def _hold_paste_move(doc_name, names, label, armed, form):
    _PASTE_MOVE[0] = (doc_name, tuple(names), label, armed, form) if (armed or form) is not None else None
    if _PASTE_MOVE[0] is not None:
        from .history_observer import after_history

        after_history(_after_paste_history)


def _after_paste_history(document):
    """After an undo/redo (inside its signal): look at the paste's Move later, once the history step is done."""
    held = _PASTE_MOVE[0]
    if held is not None and getattr(document, "Name", None) == held[0]:
        _later(_end_paste_move)


def _end_paste_move():  # pragma: no cover - GUI
    held = _PASTE_MOVE[0]
    doc = FoamApp.listDocuments().get(held[0]) if held is not None else None
    if doc is None:
        _PASTE_MOVE[0] = None
        return
    names = [obj.Name for obj in doc.Objects]
    if set(held[1]) & set(names):
        return  # the paste is there (a redo, or another document's undo): its Move stays
    _PASTE_MOVE[0] = None  # gone: whatever happens now, this record is spent
    from . import options_host, toolmode

    picked = [o for o in FoamGui.Selection.getSelection(held[0]) if o.Name not in held[1]]
    if not paste_move_ends(held, names, toolmode.armed(), options_host._find(), picked):
        return
    reason = tr("the paste of %s was undone") % held[2]
    toolmode.disarm(reason)
    if options_host._find() is held[4]:
        options_host._dispose_existing("cancel")
    user_message(tr("[FoamCAD] Move closed: %s\n") % reason)


#: BUG-3282: turns a Paste waits at most for an open form to take in the model change before it (`_form_settling`)
SETTLE_TURNS = 40


def _form_settling() -> bool:
    """BUG-3282 (lane D run 7): the open form (Move left open on the cut body) takes in the Cut's landed delete now,
    and its re-find, close and re-arm (90-270 ms) run on turns before the Paste, not inside Std_Paste's turn."""
    from . import options_host

    settle = getattr(options_host._find(), "_foamcad_settle", None)
    try:
        return bool(settle is not None and settle())
    except RuntimeError:  # the form's widgets were deleted
        return False


def _drain_pastes():
    """Run the waiting Pastes whose commands have all landed, in the order they were asked for."""
    while _PASTES:
        head = _PASTES[0]
        if any(not r.done for r in head["waits"]):
            return
        head["settle"] = head.get("settle", 0) + 1
        if head["settle"] <= SETTLE_TURNS and _form_settling():
            _later(_drain_pastes)
            return
        _PASTES.pop(0)
        doc = FoamApp.ActiveDocument
        if doc is None or doc.Name != head["doc"]:
            user_warning(tr("[FoamCAD] Paste: %s is no longer the active document, so nothing was pasted\n")
                         % head["doc"])
            continue
        _in_a_command(lambda doc=doc, clip=head["clip"]: _paste_into(doc, clip))


def request_paste(doc_name):
    """Paste into `doc_name` now, or, while its earlier commands are still running (a Cut's delete in a worker),
    once they have landed, so the undo steps keep the order the user did things in (BUG-2597)."""
    waits = _in_flight(doc_name)
    if not waits and not _PASTES:
        _paste_into(FoamApp.ActiveDocument, None)
        return
    _PASTES.append({"doc": doc_name, "waits": waits, "clip": _clipboard_snapshot()})
    user_message(tr("[FoamCAD] Paste: it runs as soon as the command before it has finished\n"))
    for receipt in waits:
        receipt.add_done_callback(lambda _r: _later(_drain_pastes))
    _drain_pastes()


def _stock_paste_enabled() -> bool:
    """Std_Paste's own test, asked now: its action's enabled state lags a Copy by up to one update tick."""
    return bool(FoamGui.Command.get("Std_Paste").isActive())


class Paste(_DisplayCommand):
    """Std_Paste after the commands still running in the document (PERF r7, BUG-2597).

    Cut copies and then deletes in a worker; a stock Paste right after it ran before the delete landed, so undo
    took back the Delete first. The ribbon, Ctrl+V and the tree menu run this instead.
    """

    menu_text = "Paste"
    tool_tip = "Insert the objects on the clipboard (Ctrl+V), after any command still running"
    icon_key = "paste"
    needs = "copy or cut something first"

    def GetResources(self):  # noqa: N802 - FoamCAD API
        resources = super().GetResources()
        resources.update({"Accel": "Ctrl+V"})
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None and (_LAST_COPY["occurrences"] or _stock_paste_enabled()
                                                       or bool(_PASTES or _TURN))

    def Activated(self):  # noqa: N802 - FoamCAD API
        if _TURN:
            _TURN.pop()()
            return
        doc = FoamApp.ActiveDocument
        if doc is None:
            return
        if _LAST_COPY["occurrences"]:  # PLAN-035 A1 / BUG-4750: every Paste, not only Ctrl+V, pastes them linked
            FoamGui.runCommand("FoamCAD_AssemblyPasteLinked")
            return
        request_paste(doc.Name)


class SelectAll(_DisplayCommand):
    """Std_SelectAll with feedback (STALE-TOOLS row 6)."""

    menu_text = "Select All"
    tool_tip = "Select every object in the document (Ctrl+A)"
    icon_key = "selectall"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self):  # noqa: N802 - FoamCAD API
        from .options_host import command_selection

        with command_selection():  # BUG-2596: an open tool keeps this selection
            FoamGui.runCommand("Std_SelectAll")
            doc = FoamGui.activeDocument()
            if doc is None or doc.getInEdit() is None:  # sketch edit keeps the Sketcher's own select-all
                from .selection_tools import drop_datums_from_selection, drop_unmodelled_from_selection
                drop_datums_from_selection()  # BUG-2892: no origin axes, planes or datums
                drop_unmodelled_from_selection()  # BUG-5039: nor the scene, nor the record of the names
        user_message(tr("[FoamCAD] Selected %d object(s)\n") % len(selected_objects()))


class SelectAllInstances(_DisplayCommand):
    """BUG-2953: the model tree's Select All Instances, into the selection the 3D view and the tools read.

    Std_TreeSelectAllInstances only highlights tree rows and leaves Gui::Selection empty. This selects the object
    and every link to the same source (assembly occurrences), each by the path the tree gives it; the same list
    is the ``instances`` of the object in document_inspect (`foamcad.cad.instances`)."""

    menu_text = "Select All Instances"
    tool_tip = "Select the object and every link to it (each occurrence of a part)"
    icon_key = "selinstance"
    needs = "select an object first"

    def Activated(self):  # noqa: N802 - FoamCAD API
        from foamcad.cad.instances import instances

        doc, picked = FoamApp.ActiveDocument, selected_objects()
        if doc is None or not picked:
            return
        from .options_host import command_selection

        found = instances(doc, picked[0])
        with command_selection():  # BUG-4596: an open tool keeps this selection (BUG-2596)
            FoamGui.Selection.clearSelection()
            for row in found:
                FoamGui.Selection.addSelection(doc.Name, row["top"], row["subname"])
        user_message(tr("[FoamCAD] Selected {count} instance(s) of {name}\n").format(
            count=len(found), name=picked[0].Label))


#: preference directory -> (monotonic time, found); the ribbon polls IsActive every 350 ms.
_graphviz_cache: dict = {}
_graphviz_rechecking: set = set()
_GRAPHVIZ_RECHECK_SECONDS = 60.0
GRAPHVIZ_MISSING = ("Graphviz 'dot' was not found. Install Graphviz or set its path in "
                    "Preferences")


def _find_dot(directory: str) -> bool:
    found = bool(directory) and any(
        os.path.isfile(os.path.join(directory, name)) for name in ("dot.exe", "dot"))
    return found or shutil.which("dot") is not None


def graphviz_available() -> bool:
    """Whether Graphviz ``dot`` can be found: the Paths > Graphviz folder, then PATH.

    BUG-850/392: a PATH search stats every PATH folder; with slow or missing folders one search took
    1-7 s, and the ribbon's refresh repeated it on the GUI thread every few seconds (newDocument stalled
    up to 13 s). Only the first answer per folder is looked up here; later re-checks run on a worker
    thread and the cached answer is returned meanwhile.
    """
    directory = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Paths").GetString(
        "Graphviz", "")
    cached = _graphviz_cache.get(directory)
    now = time.monotonic()
    if cached is None:
        found = _find_dot(directory)
        _graphviz_cache[directory] = (now, found)
        return found
    if now - cached[0] >= _GRAPHVIZ_RECHECK_SECONDS and directory not in _graphviz_rechecking:
        _graphviz_rechecking.add(directory)

        def recheck():
            try:
                _graphviz_cache[directory] = (time.monotonic(), _find_dot(directory))
            finally:
                _graphviz_rechecking.discard(directory)

        threading.Thread(target=recheck, name="foamcad-graphviz-check", daemon=True).start()
    return cached[1]


class DependencyGraph(_DisplayCommand):
    """Std_DependencyGraph, guarded: without Graphviz it opened a blank view (row 14)."""

    menu_text = "Dependency Graph"
    tool_tip = "Show the dependency graph of the objects in the active document (needs Graphviz)"
    icon_key = "depgraph"

    def unavailable_reason(self):
        if FoamApp.ActiveDocument is None:
            return "open a document first"
        return GRAPHVIZ_MISSING

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None and graphviz_available()

    def Activated(self):  # noqa: N802 - FoamCAD API
        if not graphviz_available():
            user_warning(tr("[FoamCAD] Dependency Graph: %s\n") % tr(GRAPHVIZ_MISSING))
            return
        # D-B088-5: the stock command opens one more tab per click; bring this document's open graph forward
        from PySide6 import QtWidgets  # noqa: PLC0415

        doc = FoamApp.ActiveDocument.Name
        area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)  # BUG-4311: never QMdiSubWindow.mdiArea()
        open_tab = _GRAPH_TABS.get(doc)
        if area is not None and open_tab is not None and any(w is open_tab for w in area.subWindowList()):
            area.setActiveSubWindow(open_tab)
            return
        before = set(area.subWindowList()) if area is not None else set()
        FoamGui.runCommand("Std_DependencyGraph")
        if area is not None and area.activeSubWindow() is not None:
            _GRAPH_TABS[doc] = area.activeSubWindow()
        if area is not None:  # D-B088-3: the graph is of this document and closes with it
            _GRAPHS.extend((doc, sub) for sub in area.subWindowList() if sub not in before)
            _watch_graph_documents()


#: D-B088-5: document name -> the tab its Dependency Graph opened in (reused while it is open).
_GRAPH_TABS = {}

#: D-B088-3: (document name, graph sub-window) of each open Dependency Graph; the stock view outlived its document
_GRAPHS = []
_GRAPH_WATCH = [None]


def graphs_to_close(graphs, document):
    """The sub-windows of *graphs* ((document, window) pairs) drawn from *document* (pure)."""
    return [window for name, window in graphs if name == document]


def _watch_graph_documents():  # pragma: no cover - GUI
    if _GRAPH_WATCH[0] is not None:
        return

    class _Watch:
        def slotDeletedDocument(self, doc):  # noqa: N802 - FoamCAD observer slot name
            name = doc.Name
            for window in graphs_to_close(_GRAPHS, name):
                try:
                    window.close()
                except RuntimeError:  # already gone with its view
                    pass
            _GRAPHS[:] = [(n, w) for n, w in _GRAPHS if n != name]
            _GRAPH_TABS.pop(name, None)

    _GRAPH_WATCH[0] = _Watch()
    FoamApp.addDocumentObserver(_GRAPH_WATCH[0])


def _view_overlay(document, args):
    try:
        from .view_tools import _view_overlay as overlay
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from view_tools import _view_overlay as overlay  # type: ignore[no-redef]
    overlay(document, None, args)


def _boxed(document) -> list:
    return [obj.Name for obj in getattr(document, "Objects", ()) or ()
            if getattr(getattr(obj, "ViewObject", None), "BoundingBox", False) is True]


class BoundingBox(_DisplayCommand):
    """Bounding boxes of the selected objects as a real toggle.

    Row 13: Std_SelBoundingBox's ``runCommand`` item 0 means "off", so the ribbon click never turned it on.
    BUG-3471: the button drew the selection-highlight box (a preference) while MCP ``view_overlay bounding_box``
    sets each object's ViewObject.BoundingBox; both now go through Gui/view_tools ``_view_overlay``: on boxes the
    selected objects, off clears every box in the document (and the selection-box preference, if it was left on).
    """

    menu_text = "Bounding Box"
    tool_tip = "Draws a box around each selected object; press again to hide the boxes"
    icon_key = "bbox"
    PREFERENCES = "User parameter:BaseApp/Preferences/View"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def is_checked(self):
        return bool(FoamApp.ActiveDocument is not None and _boxed(FoamApp.ActiveDocument))

    def Activated(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        if doc is None:
            return
        boxed = _boxed(doc)
        if boxed:
            _view_overlay(doc, {"bounding_box": False, "objects": boxed})
            if FoamApp.ParamGet(self.PREFERENCES).GetBool("ShowSelectionBoundingBox", False):
                FoamGui.runCommand("Std_SelBoundingBox", 0)
            user_message(tr("[FoamCAD] Bounding Box: off\n"))
            return
        names = [obj.Name for obj in selected_objects()
                 if "BoundingBox" in getattr(getattr(obj, "ViewObject", None), "PropertiesList", ())]
        if not names:
            user_message(tr("[FoamCAD] Bounding Box: select an object to see its box, then press it again\n"))
            _show_unpressed("FoamCAD_BoundingBox")
            return
        _view_overlay(doc, {"bounding_box": True, "objects": names})
        user_message(tr("[FoamCAD] Bounding Box: on (%s)\n") % ", ".join(names))


def _show_unpressed(name):  # pragma: no cover - GUI
    """M7 D-B068-2: a toggle that turned nothing on shows released now, not at the ribbon's next refresh tick."""
    from PySide import QtWidgets  # noqa: PLC0415

    for button in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractButton):
        if getattr(button, "_foamcad_action_name", "") == name and button.isChecked():
            button.setChecked(False)


class _Visibility(_DisplayCommand):
    operation_id = "CAD.VISIBILITY.SET"
    visible = True
    needs = "select the objects to show or hide first"

    def Activated(self):  # noqa: N802 - FoamCAD API
        objects = model_first(selected_objects())
        if objects:
            _invoke("CAD.VISIBILITY.SET", objects=[obj.Name for obj in objects],
                    visible=self.visible)


def model_first(objects):
    """D-B069-1: a selection that holds model objects leaves out the scene's grid, lights and scene object (Select
    Visible picks them too, and Hide then blanked the scene); a selection of scene objects alone is kept."""
    from foamcad.scene.model import is_scene_object  # noqa: PLC0415

    model = [obj for obj in objects if not is_scene_object(obj)]
    return model or list(objects)


_WHOLE_BODY = ("A face, edge or vertex acts on its whole body: faces are not hidden or "
               "shown one at a time.")


class ShowSelection(_Visibility):
    menu_text = "Show"
    tool_tip = ("Show the selection; an operand of a boolean is shown, but the merged body may still cover "
                "it. " + _WHOLE_BODY)  # M7 D-B069-2
    icon_key = "showsel"


class HideSelection(_Visibility):
    menu_text = "Hide"
    tool_tip = "Hide the selection. " + _WHOLE_BODY
    icon_key = "hideobjects"
    visible = False


def _is_container(obj) -> bool:
    derived = getattr(obj, "isDerivedFrom", lambda *_: False)
    return bool(derived("App::DocumentObjectGroup") or derived("App::Part"))


def _visibility_object_key(obj):
    document = getattr(obj, "Document", None)
    name = getattr(obj, "Name", None)
    # Native object names are unique within a document. Keep document identity
    # so same-named objects in different documents never alias. Stand-ins
    # without native identity retain ordinary object identity.
    return (id(document), name) if document is not None and name else (None, id(obj))


def _container_parents(obj, memberships=None):
    result = []
    for parent in getattr(obj, "InList", ()) or ():
        if not _is_container(parent):
            continue
        if memberships is None:
            contained = obj in (getattr(parent, "Group", ()) or ())
        else:
            key = _visibility_object_key(parent)
            if key not in memberships:
                memberships[key] = {_visibility_object_key(child)
                                    for child in getattr(parent, "Group", ()) or ()}
            contained = _visibility_object_key(obj) in memberships[key]
        if contained:
            result.append(parent)
    return result


def _invertible_candidate(obj) -> bool:
    """Cheap type/ownership eligibility, without reading shape or container members."""
    if not hasattr(obj, "Visibility") or _is_container(obj):
        return False
    type_id = str(getattr(obj, "TypeId", ""))
    if type_id.startswith(("Assembly::", "App::Link", "App::Origin", "App::Line", "App::Plane",
                           "App::Point")):
        return False
    if hasattr(obj, "JointType") or hasattr(obj, "ObjectToGround"):
        return False
    owner = getattr(obj, "getParentGeoFeatureGroup", lambda: None)()
    if owner is not None and str(getattr(owner, "TypeId", "")) == "PartDesign::Body":
        return False  # a feature inside a body: the body is the part
    # W7-X27: BUG-3462 keeps a link's source among the model's bodies for regions and exports; Invert and Show
    # hidden still leave it alone (V4 §5.3: links and their sources do not change), so a hidden source is not shown.
    if any(str(getattr(user, "TypeId", "")).startswith("App::Link") for user in getattr(obj, "InList", None) or ()):
        return False
    return True


def _invertible(obj) -> bool:
    """A shaped leaf body: not a container, joint, link, origin, sketch or body feature."""
    if not _invertible_candidate(obj):
        return False
    shape = getattr(obj, "Shape", None)
    try:
        # BUG-2224: countElement reads the face count without building the element cache (shape.Faces costs
        # about 28 ms on a 2353-face body, and the ribbon asks every IsActive after each undo).
        return shape is not None and not shape.isNull() and shape.countElement("Face") > 0
    except Exception:  # noqa: BLE001 - a stand-in without topology is not a body
        return False


def _effectively_visible(obj, _seen=None, memberships=None) -> bool:
    """Shown itself and inside no hidden folder or component."""
    if not obj.Visibility:
        return False
    seen = _seen or set()
    for parent in _container_parents(obj, memberships):
        if id(parent) not in seen and hasattr(parent, "Visibility"):
            seen.add(id(parent))
            if not _effectively_visible(parent, seen, memberships):
                return False
    return True


def visibility_groups(doc):
    """(shown names, hidden names) of the shaped leaf bodies of `doc`.

    top_level_objects leaves out what a boolean consumed and the component
    wrappers, so a hidden operand is never offered for showing (Q8).
    """
    from foamcad.facade.dispatch import top_level_objects

    shown, hidden = [], []
    for obj in top_level_objects(doc):
        if _invertible(obj):
            (shown if _effectively_visible(obj) else hidden).append(obj.Name)
    return shown, hidden


def has_visibility_group(doc, hidden_only=False):
    """Whether `visibility_groups(doc)` would list a body (a hidden one when `hidden_only`), stopping at the first.

    `IsActive` of Show hidden and Invert visibility runs on every selection change; the full lists
    walk every object of the document each time (BUG-1673).
    """
    from foamcad.facade.dispatch import iter_top_level_objects

    memberships = {}  # one synchronous probe only; never persist across edits/Undo
    # M4P-B: a body needs a Shape with faces, so only Part::Feature-derived objects can qualify. FoamCAD filters
    # by type natively; the walk over 10,000 App::Link occurrences cost about 120 ms per probe and the ribbon
    # makes several probes per pass and four passes per selection change.
    try:
        candidates = doc.findObjects("Part::Feature")
    except Exception:  # noqa: BLE001 - a stand-in document without the native filter: walk everything
        candidates = None
    # Links/joints/containers are never offered. Reject them before walking
    # parent.Group: a common10k-member parent copied once per occurrence
    # otherwise makes this enablement probe quadratic. BUG-1673: and before
    # the top-level test, which asks each of a linked source's ~500 links
    # whether it consumes the source (about 20 ms a probe at 2000 occurrences).
    candidates = (obj for obj in (getattr(doc, "Objects", ()) if candidates is None else candidates)
                  if _invertible_candidate(obj))
    for obj in iter_top_level_objects(doc, candidates):
        # Keep visibility before topology for eligible bodies: a visible body
        # must not need Shape/Faces just to answer "any hidden body?".
        if (not hidden_only or not _effectively_visible(obj, memberships=memberships)) and _invertible(obj):
            return True
    return False


def invert_steps(shown, hidden):
    """CAD.BATCH steps that swap the two groups: hide the shown, show the hidden; an empty group adds none."""
    steps = []
    if shown:
        steps.append({"id": "hide", "operation": "CAD.VISIBILITY.SET",
                      "params": {"objects": list(shown), "visible": False}})
    if hidden:
        steps.append({"id": "show", "operation": "CAD.VISIBILITY.SET",
                      "params": {"objects": list(hidden), "visible": True}})
    return steps


class InvertVisibility(_DisplayCommand):
    menu_text = "Invert visibility"
    tool_tip = ("Hide what is shown and show what is hidden, over the bodies of the document; "
                "a boolean's consumed operands and folders are left as they are. One undo step")
    icon_key = "visibility"
    operation_id = "CAD.VISIBILITY.SET"
    needs = "the document has no bodies to show or hide"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        return doc is not None and has_visibility_group(doc)

    def Activated(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        if doc is None:
            return
        steps = invert_steps(*visibility_groups(doc))
        if steps:
            _invoke("CAD.BATCH", steps=steps)


def _ask_hidden(items):  # pragma: no cover - replaced by GUI checks
    """Pick from [(name, label)] the hidden bodies to show; the chosen names, or None."""
    from PySide6 import QtCore, QtWidgets

    dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADShowHiddenDialog")
    dialog.setWindowTitle(tr("Show hidden"))
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.addWidget(QtWidgets.QLabel(tr("Choose the hidden bodies to show:")))
    listing = QtWidgets.QListWidget()
    listing.setObjectName("FoamCADShowHiddenList")
    listing.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
    for name, label in items:
        item = QtWidgets.QListWidgetItem(label)
        item.setData(QtCore.Qt.UserRole, name)
        listing.addItem(item)
    layout.addWidget(listing)
    buttons = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr("Show"))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    if dialog.exec() != QtWidgets.QDialog.Accepted or document_left(before):
        return None
    return [item.data(QtCore.Qt.UserRole) for item in listing.selectedItems()]


class ShowHidden(_DisplayCommand):
    menu_text = "Show hidden…"
    tool_tip = "Pick from a list of the hidden bodies and show the ones you choose"
    icon_key = "showsel"
    operation_id = "CAD.VISIBILITY.SET"
    needs = "nothing is hidden in this document"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        return doc is not None and has_visibility_group(doc, hidden_only=True)

    def Activated(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        if doc is None:
            return
        hidden = visibility_groups(doc)[1]
        if not hidden:
            user_message(tr("[FoamCAD] Show hidden: nothing is hidden\n"))
            return
        chosen = _ask_hidden([(name, doc.getObject(name).Label) for name in hidden])
        if chosen:
            _invoke("CAD.VISIBILITY.SET", objects=list(chosen), visible=True)


#: What the Appearance form asks beyond colour and transparency (D8, UX-7):
#: ``material``, ``edge_color``, ``line_width`` and ``faces``. A module value so
#: `_ask_appearance` keeps its (colour, transparency) answer; cleared per run.
_EXTRAS = {}
#: Face numbers picked with the objects, offered as "selected faces only".
_PICKED_FACES = []
#: The "selected faces only" switch as the form shows it, so the live preview follows it (BUG-3648).
_FACES_ONLY = [True]
#: PLAN-028 A4: the bodies the form textures (set per run) and the texture preview it calls on every change.
_TEXTURE_BODIES = []
_TEXTURE_PREVIEW = [None]
_PREVIEW_VIEWS = []  # PLAN-028 PB: the view providers the form previews on
_YOUR_IMAGE = "Your image…"  # i18n-ok: _choice_combo draws tr(word) and reads back the word


def _texture_bodies(objects) -> list:
    """The bodies CAD.APPEARANCE.SET textures for `objects` (folders and components opened up, as it does)."""
    from foamcad.cad.assembly_operations import _is_container, _shown_tree

    bodies = [item for obj in objects for item in _shown_tree(obj)
              if not _is_container(item) and getattr(item, "Shape", None) is not None]
    return list(dict.fromkeys(bodies))


def _user_textures(taken):  # pragma: no cover - GUI
    """PLAN-028 PB (PF06): [(name, path)] of the pictures in Preferences > FoamCAD > Your texture folder."""
    from foamcad.cad.appearance_style import user_textures
    from foamcad.scene import model as scene_model
    from foamcad.scene import textures as tx

    try:
        folder = str(FoamApp.ParamGet(scene_model.PREFERENCES_PATH).GetString("UserTextureDir", "")).strip()
        names = os.listdir(folder) if folder and os.path.isdir(folder) else []
    except Exception:  # noqa: BLE001 - an unreadable folder or preference offers nothing
        folder, names = "", []
    return user_textures(folder, names, tx.IMAGE_SUFFIXES, taken)


def _texture_rows(dialog, form, refresh):  # pragma: no cover - replaced by GUI checks
    """Texture, tile size, rotation, Size from the object and Default look (PLAN-028 A4).

    Returns ``collect()``: the CAD.APPEARANCE.SET texture keys for what changed (nothing when nothing did)."""
    from PySide6 import QtGui, QtWidgets

    from foamcad.cad.assembly_operations import _default_shape_color, _texture_tile_preference
    from foamcad.cad.units import deg, mm as length_mm
    from foamcad.scene import model as scene_model
    from foamcad.scene import textures as tx

    first = _TEXTURE_BODIES[0] if _TEXTURE_BODIES else None
    textured = first is not None and tx.has_texture(first)
    start_name = tx.source_name(first) if textured else scene_model.TEXTURE_NONE
    start_tile = float(tx.texture_of(first)["scale"]) if textured else (
        tx.default_scale(first, _texture_tile_preference()) if first is not None else tx.FALLBACK_SCALE)
    start_rotation = float(tx.texture_of(first)["rotation"]) if textured else 0.0
    # PLAN-028 PC (TX19): the pictures of Your texture folder join the gallery; the body's own picture comes last
    from .scene_fx import preference

    names, user_paths, start_name = tx.texture_choices(start_name, tx.user_images(preference(tx.USER_FOLDER_KEY)))
    state = {"image": "", "fit": False, "default_look": False, "choice": start_name}
    combo = _choice_combo(dialog)
    combo.setObjectName("FoamCADAppearanceTexture")
    combo.addItems(names + [_YOUR_IMAGE])  # i18n-ok: _choice_combo draws tr(word) and reads back the word
    combo.setCurrentText(start_name)
    combo.setToolTip(tr("A picture laid on the bodies with a box projection, in real millimetres"))
    picked = QtWidgets.QLabel("", dialog)
    picked.setObjectName("FoamCADAppearanceTextureFile")
    tile = number_spin_box(dialog)
    tile.setObjectName("FoamCADAppearanceTextureTile")
    tile.setRange(0.01, 1.0e6)
    tile.setDecimals(2)
    tile.setSuffix(" mm")
    tile.setValue(start_tile)
    tile.setToolTip(tr("Size of one repetition of the picture"))
    rotation = number_spin_box(dialog)
    rotation.setObjectName("FoamCADAppearanceTextureRotation")
    rotation.setRange(-360.0, 360.0)
    rotation.setDecimals(1)
    rotation.setSuffix(" °")
    rotation.setValue(start_rotation)
    fit = QtWidgets.QPushButton(tr("Size from the object"), dialog)
    fit.setObjectName("FoamCADAppearanceTextureFit")
    fit.setToolTip(tr("Tile size from the body: half its diagonal, rounded"))
    default_look = QtWidgets.QPushButton(tr("Default look"), dialog)
    default_look.setObjectName("FoamCADAppearanceDefaultLook")
    default_look.setToolTip(tr("The colour, lines and points a new body has, no transparency and no texture"))
    # PLAN-028 PI (TX16): the last tile is upstream's 'Custom': choose a picture file
    tiles = _texture_tiles(dialog, names + [_YOUR_IMAGE], user_paths, first, lambda name: combo.setCurrentText(name))
    note = QtWidgets.QLabel(tr(TEXTURE_NOTE), dialog)  # PLAN-028 PC (TX25): upstream's texture note
    note.setObjectName("FoamCADAppearanceTextureNote")
    note.setWordWrap(True)
    chips = QtWidgets.QLabel("", dialog)  # PLAN-028 PC (TX25): Objects / Texture chips
    chips.setObjectName("FoamCADAppearanceTextureChips")

    def enable():
        on = combo.currentText() != scene_model.TEXTURE_NONE
        for widget in (tile, rotation, fit):
            widget.setEnabled(on)

    def describe():  # PLAN-028 PC (TX16, TX25): the tiles and chips follow the combo
        tiles.pick(combo.currentText())
        chips.setText(texture_chips(len(_TEXTURE_BODIES), _picture_size(
            combo.currentText(), user_paths, state["image"], first)))

    def show():
        enable()
        describe()
        hook = _TEXTURE_PREVIEW[0]
        if hook is None:
            return
        text = combo.currentText()
        if text in user_paths:  # PLAN-028 PC (TX19): a picture of Your texture folder
            hook("image", user_paths[text], tile.value(), rotation.value())
        elif text == scene_model.TEXTURE_NONE:
            hook("none", "", tile.value(), rotation.value())
        elif text in scene_model.TEXTURE_GALLERY:
            hook("gallery", text, tile.value(), rotation.value())
        elif text == _YOUR_IMAGE:
            hook("image", state["image"], tile.value(), rotation.value())
        else:
            hook("keep", "", tile.value(), rotation.value())

    def chosen(_index=None):
        state["default_look"] = False
        if combo.currentText() == _YOUR_IMAGE:
            filters = "Images (%s)" % " ".join("*" + suffix for suffix in tx.IMAGE_SUFFIXES)
            path, _ = QtWidgets.QFileDialog.getOpenFileName(dialog, tr("Texture image"), "", filters)
            if not path:
                combo.blockSignals(True)
                combo.setCurrentText(state["choice"])
                combo.blockSignals(False)
                return
            state["image"] = path
            picked.setText(os.path.basename(path))
        state["choice"] = combo.currentText()
        show()

    def tile_changed(_value):
        state["fit"] = False
        state["default_look"] = False
        show()

    def rotation_changed(_value):
        state["default_look"] = False
        show()

    def fit_now():
        if first is not None:
            tile.blockSignals(True)
            tile.setValue(tx.default_scale(first))
            tile.blockSignals(False)
        state["fit"] = True
        show()

    def default_now():
        combo.blockSignals(True)
        combo.setCurrentText(scene_model.TEXTURE_NONE)
        combo.blockSignals(False)
        state["choice"] = scene_model.TEXTURE_NONE
        colour = getattr(dialog, "_foamcad_color", None)
        if colour is not None:
            colour[0] = QtGui.QColor.fromRgbF(*_default_shape_color())
            dialog._foamcad_touched.update(("color", "transparency"))
        amount = dialog.findChild(QtWidgets.QSpinBox, "FoamCADAppearanceTransparency")
        if amount is not None:
            amount.blockSignals(True)
            amount.setValue(0)
            amount.blockSignals(False)
        state["default_look"] = True
        show()
        refresh()

    combo.currentIndexChanged.connect(chosen)
    tile.valueChanged.connect(tile_changed)
    rotation.valueChanged.connect(rotation_changed)
    fit.clicked.connect(fit_now)
    default_look.clicked.connect(default_now)
    form.addRow(tr("Texture"), combo)
    form.addRow(tiles)
    form.addRow("", picked)
    form.addRow(tr("Tile size"), tile)
    form.addRow(tr("Texture rotation"), rotation)
    buttons = QtWidgets.QHBoxLayout()
    buttons.addWidget(fit)
    buttons.addWidget(default_look)
    form.addRow(buttons)
    form.addRow(note)
    form.addRow(chips)
    enable()
    describe()

    def collect():
        if state["default_look"]:
            return {"default_look": True}
        out = {}
        text = combo.currentText()
        if text == _YOUR_IMAGE and state["image"]:
            out["texture"] = state["image"]
        elif text != start_name and text != _YOUR_IMAGE:
            out["texture"] = user_paths.get(text, text)
        if out.get("texture", start_name) == scene_model.TEXTURE_NONE:
            return out
        if state["fit"]:
            out["texture_fit"] = True
        elif abs(tile.value() - start_tile) > 1e-9:
            out["texture_scale"] = length_mm(float(tile.value()))
        if abs(rotation.value() - start_rotation) > 1e-9:
            out["texture_rotation"] = deg(float(rotation.value()))
        return out

    dialog._foamcad_texture = {"combo": combo, "tile": tile, "rotation": rotation, "state": state,
                               "fit": fit, "default_look": default_look}
    return collect


#: PLAN-028 PC (TX25): what upstream's texture section says.
TEXTURE_NOTE = ("Box projection: each face takes the image from the axis it faces most, at real size. "
                "Shown in the Flat Lines and Shaded modes.")


def texture_chips(count: int, size) -> str:
    """'Objects: 2   Texture: 256 × 256 px' (or 'none'): the Appearance form's chips (TX25, as upstream)."""
    picture = "%d × %d px" % tuple(size) if size else tr("none")  # i18n-ok: pixel size
    return "%s: %d   %s: %s" % (tr("Objects"), count, tr("Texture"), picture)


def _picture_size(text, user_paths, image, first):  # pragma: no cover - GUI
    """(width, height) of the picture the texture choice shows, None for none (a file header read only)."""
    from PySide6 import QtGui

    from foamcad.scene import model as scene_model
    from foamcad.scene import textures as tx

    if text == scene_model.TEXTURE_NONE:
        return None
    if text in scene_model.TEXTURE_GALLERY:
        return (tx.GALLERY_PIXELS, tx.GALLERY_PIXELS)
    path = user_paths.get(text) or (image if text == _YOUR_IMAGE else
                                    str(getattr(first, scene_model.TEXTURE_IMAGE, "") or ""))
    size = QtGui.QImageReader(path).size() if path else None
    return (size.width(), size.height()) if size is not None and size.isValid() else None


def _texture_tiles(dialog, names, user_paths, first, choose):  # pragma: no cover - GUI
    """PLAN-028 PC (TX16): the texture choices as picture tiles (upstream's gallery), beside the combo.

    The combo stays the one source of truth: a tile click sets it, ``tiles.pick(name)`` follows it. The
    thumbnails are drawn by one worker (`offthread`); the gallery pictures are the generated PNGs."""
    from PySide6 import QtCore, QtGui, QtWidgets

    from foamcad.scene import model as scene_model
    from foamcad.scene import textures as tx

    from .scene_fx import offthread

    side = 56
    tiles = QtWidgets.QListWidget(dialog)
    tiles.setObjectName("FoamCADAppearanceTextureGallery")
    tiles.setViewMode(QtWidgets.QListView.IconMode)
    tiles.setIconSize(QtCore.QSize(side, side))
    tiles.setGridSize(QtCore.QSize(side + 28, side + 30))
    tiles.setMovement(QtWidgets.QListView.Static)
    tiles.setResizeMode(QtWidgets.QListView.Adjust)
    tiles.setWrapping(True)
    tiles.setWordWrap(True)
    tiles.setMinimumHeight(side + 40)
    tiles.setToolTip(tr("Click a picture to lay it on the bodies"))
    own = str(getattr(first, scene_model.TEXTURE_IMAGE, "") or "") if first is not None else ""
    sources = {}
    for name in names:
        item = QtWidgets.QListWidgetItem(tr(name), tiles)
        item.setData(QtCore.Qt.UserRole, name)
        item.setToolTip(user_paths.get(name, tr(name)))
        sources[name] = ("gallery", name) if name in scene_model.TEXTURE_GALLERY else (
            ("file", user_paths[name]) if name in user_paths else
            (None if name in (scene_model.TEXTURE_NONE, _YOUR_IMAGE) else ("file", own)))
        if name == _YOUR_IMAGE:  # PLAN-028 PI (TX16): the 'Custom' tile opens the file chooser
            from .icon_map import icon_path

            item.setIcon(QtGui.QIcon(icon_path("open")))

    def clicked(item):
        choose(item.data(QtCore.Qt.UserRole))

    tiles.itemClicked.connect(clicked)

    def pick(name):
        tiles.blockSignals(True)
        for row in range(tiles.count()):
            item = tiles.item(row)
            item.setSelected(item.data(QtCore.Qt.UserRole) == name)
        tiles.blockSignals(False)

    def draw():  # worker: file paths and plain QImages only
        out = []
        for name, source in sources.items():
            if source is None or not source[1]:
                continue
            path = tx.write_gallery(source[1]) if source[0] == "gallery" else source[1]
            reader = QtGui.QImageReader(path)
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(size.scaled(side, side, QtCore.Qt.KeepAspectRatio))
            image = reader.read()
            if not image.isNull():
                out.append((name, image))
        return out

    def landed(images):
        try:
            for row in range(tiles.count()):
                item = tiles.item(row)
                for name, image in images:
                    if item.data(QtCore.Qt.UserRole) == name:
                        item.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(image)))
        except RuntimeError:  # the form closed first
            pass

    offthread.submit(("appearance-tiles",), draw, landed)
    tiles.pick = pick
    return tiles


def texture_preview(bodies):
    """The Appearance form's texture preview over `bodies`: display only (`texture_view.preview`), never stored.

    A gallery picture is drawn by a worker the first time (`offthread`); the form stays live meanwhile."""
    from foamcad.scene import model as scene_model
    from foamcad.scene import textures as tx

    from .commands_selecttools import _deleted
    from .scene_fx import offthread, texture_view

    key = ("appearance-gallery",)

    def show(path, tile, rotation):
        for body in bodies:
            if _deleted(body):  # BUG-5119: while the worker drew the picture
                continue
            own = str(getattr(body, scene_model.TEXTURE_IMAGE, "") or "") if path is None else path
            texture_view.preview(body, own, tile, rotation)

    def hook(kind, value, tile, rotation):
        offthread.cancel(key)  # a slower gallery picture asked for earlier must not land over this one
        if kind == "gallery":
            offthread.submit(key, lambda: tx.write_gallery(value), lambda path: show(path, tile, rotation))
        elif kind == "keep":
            show(None, tile, rotation)
        else:
            show(value or "", tile, rotation)

    return hook


# PLAN-028 PB (AP01, AP03-AP10) ----------------------------------------------------------------------------
def view_style_start(vobj) -> dict:
    """{CAD.APPEARANCE.SET view-style key: value} the form starts at, read off the first body's view (pure)."""
    from foamcad.cad import appearance_style as style

    out = {}
    materials = list(getattr(vobj, "ShapeAppearance", None) or ())
    out["shininess"] = float(materials[0].Shininess) if materials else 0.0
    for key, prop in style.VIEW_PROPERTIES.items():
        if hasattr(vobj, prop):
            out[key] = getattr(vobj, prop)
    if hasattr(vobj, "PointColor"):
        out["point_color"] = "#%02x%02x%02x" % tuple(int(round(c * 255)) for c in tuple(vobj.PointColor)[:3])
    return out


def view_style_changes(start: dict, now: dict) -> dict:
    """The view-style keys whose form value differs from where it started (pure)."""
    out = {}
    for key, value in now.items():
        old = start.get(key)
        if isinstance(value, float) and isinstance(old, (int, float)):
            if abs(value - float(old)) > 1e-9:
                out[key] = value
        elif isinstance(value, str) and isinstance(old, str):
            if value.lower() != old.lower():
                out[key] = value
        elif value != old:
            out[key] = value
    return out


def _swatches(dialog, colours, name, picked):  # pragma: no cover - GUI
    """A row of stock tool buttons, one per preset colour; `picked(hex)` runs on a click."""
    from PySide6 import QtWidgets

    row = QtWidgets.QHBoxLayout()
    row.setSpacing(2)
    for index, colour in enumerate(colours):
        button = QtWidgets.QToolButton(dialog)
        button.setObjectName("%s%d" % (name, index))
        button.setToolTip(colour)
        button.setFixedSize(20, 20)
        button.setStyleSheet("background-color: %s" % colour)
        button.clicked.connect(lambda _c=False, c=colour: picked(c))
        row.addWidget(button)
    row.addStretch(1)
    return row


def _view_style_rows(dialog, form, views, edge_pick):  # pragma: no cover - replaced by GUI checks
    """Shininess, Display mode, Lighting, and a collapsed "Lines and points" section (draw style, point colour,
    point size) with the reference's line colour swatches. Every change shows at once on the views."""
    from PySide6 import QtCore, QtGui, QtWidgets

    from foamcad.cad import appearance_style as style

    first = views[0] if views else None
    start = view_style_start(first) if first is not None else {}
    shine = number_spin_box(dialog)
    shine.setObjectName("FoamCADAppearanceShininess")
    shine.setRange(0.0, 1.0)
    shine.setSingleStep(0.05)
    shine.setDecimals(2)
    shine.setValue(float(start.get("shininess", 0.0)))
    shine.setToolTip(tr("0 = matte, 1 = small sharp highlights"))
    form.addRow(tr("Shininess"), shine)
    combos = {}
    for key, label, choices in (("display_mode", "Display mode", style.DISPLAY_MODES),  # i18n-ok: tr(label) below
                                ("lighting", "Lighting", style.LIGHTINGS)):
        prop = style.VIEW_PROPERTIES[key]
        offered = list(first.getEnumerationsOfProperty(prop) or choices) \
            if first is not None and hasattr(first, "getEnumerationsOfProperty") and hasattr(first, prop) else []
        combo = _choice_combo(dialog)
        combo.setObjectName("FoamCADAppearance" + prop)
        if offered:
            combo.addItems(offered)  # i18n-ok: _choice_combo draws tr(word) and reads back the word
            combo.setCurrentText(str(start.get(key, offered[0])))
            form.addRow(tr(label), combo)
            combos[key] = combo
        else:
            combo.hide()
    toggle = QtWidgets.QToolButton(dialog)
    toggle.setObjectName("FoamCADAppearanceLinesToggle")
    toggle.setText(tr("Lines and points"))
    toggle.setCheckable(True)
    toggle.setChecked(False)
    toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    toggle.setArrowType(QtCore.Qt.RightArrow)
    section = QtWidgets.QWidget(dialog)
    section.setObjectName("FoamCADAppearanceLinesSection")
    inner = QtWidgets.QFormLayout(section)
    inner.setContentsMargins(12, 0, 0, 0)
    draw = _choice_combo(section)
    draw.setObjectName("FoamCADAppearanceDrawStyle")
    if first is not None and hasattr(first, "DrawStyle"):
        draw.addItems(list(first.getEnumerationsOfProperty("DrawStyle") or style.DRAW_STYLES))  # i18n-ok
        draw.setCurrentText(str(start.get("draw_style", "Solid")))
        inner.addRow(tr("Draw style"), draw)
        combos["draw_style"] = draw
    else:
        draw.hide()
    inner.addRow(tr("Line colour"), _swatches(section, style.LINE_COLORS, "FoamCADAppearanceLineSwatch", edge_pick))
    point = [start.get("point_color")]
    point_button = QtWidgets.QPushButton(point[0] or tr("unchanged"), section)
    point_button.setObjectName("FoamCADAppearancePointColor")
    size = number_spin_box(section)
    size.setObjectName("FoamCADAppearancePointSize")
    size.setRange(1.0, 12.0)
    size.setSingleStep(1.0)
    size.setDecimals(0)
    size.setSuffix(" px")
    size.setValue(float(start.get("point_size", 2.0) or 2.0))

    def values():
        out = {"shininess": float(shine.value()), "point_size": float(size.value())}
        out.update({key: combo.currentText() for key, combo in combos.items()})
        if point[0]:
            out["point_color"] = point[0]
        return out

    def show(*_args):  # display only, put back when the form closes
        for view in _living(views):
            with temp_display.writing(_PREVIEW, view, *_PREVIEWED):
                show_on(view)

    def show_on(view):
        for key, value in view_style_changes(start, values()).items():
            prop = "ShapeAppearance" if key == "shininess" else style.VIEW_PROPERTIES.get(key, "PointColor")
            if not hasattr(view, prop):
                continue
            try:
                if key == "shininess":
                    materials = list(view.ShapeAppearance)
                    for material in materials:
                        material.Shininess = value
                    view.ShapeAppearance = materials
                elif key == "point_color":
                    view.PointColor = tuple(int(value[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
                elif key in ("display_mode", "lighting", "draw_style") and \
                        value not in (view.getEnumerationsOfProperty(prop) or ()):
                    continue
                else:
                    setattr(view, prop, value)
            except Exception:  # noqa: BLE001 - a view that refuses keeps its look
                continue

    def set_point(colour):
        point[0] = colour
        point_button.setText(colour)
        point_button.setStyleSheet("background-color: %s" % colour)
        show()

    def pick_point():
        picked = QtWidgets.QColorDialog.getColor(QtGui.QColor(point[0] or "#191919"), dialog, "Point colour")
        if picked.isValid():
            set_point(picked.name())

    point_button.clicked.connect(pick_point)
    point_row = QtWidgets.QHBoxLayout()
    point_row.addWidget(point_button)
    point_row.addLayout(_swatches(section, style.LINE_COLORS, "FoamCADAppearancePointSwatch", set_point))
    inner.addRow(tr("Point colour"), point_row)
    inner.addRow(tr("Point size"), size)
    section.setVisible(False)

    def expand(on):
        section.setVisible(bool(on))
        toggle.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
        dialog.adjustSize()

    toggle.toggled.connect(expand)
    form.addRow(toggle)
    form.addRow(section)
    shine.valueChanged.connect(show)
    size.valueChanged.connect(show)
    for combo in combos.values():
        combo.currentIndexChanged.connect(show)
    dialog._foamcad_view_style = {"shininess": shine, "point_size": size, "point_color": point,
                                  "toggle": toggle, "section": section, **combos}
    return lambda: view_style_changes(start, values())


def _extra_rows(dialog, form, refresh):  # pragma: no cover - replaced by GUI checks
    """Material, edge colour / width and the selected-faces switch of the Appearance form."""
    from PySide6 import QtGui, QtWidgets

    try:
        from foamcad.cad.appearance_style import stock_library
        names = sorted(stock_library())
    except Exception:  # noqa: BLE001 - no Materials module: the form simply has no library row
        names = []
    material = _choice_combo(dialog)
    material.setObjectName("FoamCADAppearanceMaterial")
    material.addItems(["(none)"] + names)  # i18n-ok: _choice_combo draws tr(word) and reads back the word (BUG-2459)
    if names:
        material.setToolTip(tr("A stock FoamCAD material: sets its colour and transparency"))
        form.addRow(tr("Material"), material)
    else:
        material.hide()
    edge = [None]
    edge_button = QtWidgets.QPushButton(tr("unchanged"), dialog)
    edge_button.setObjectName("FoamCADAppearanceEdgeColor")

    def pick_edge(colour=None):
        if colour is None:
            picked = QtWidgets.QColorDialog.getColor(QtGui.QColor("#000000"), dialog, "Edge colour")
            if not picked.isValid():
                return
            colour = picked.name()
        edge[0] = colour
        edge_button.setText(edge[0])
        edge_button.setStyleSheet("background-color: %s" % edge[0])

    edge_button.clicked.connect(lambda _c=False: pick_edge())
    form.addRow(tr("Edge colour"), edge_button)
    width = number_spin_box(dialog)
    width.setObjectName("FoamCADAppearanceLineWidth")
    width.setRange(0.0, 10.0)
    width.setSingleStep(0.5)
    width.setSpecialValueText(tr("unchanged"))
    width.setSuffix(" px")
    form.addRow(tr("Edge width"), width)
    faces = QtWidgets.QCheckBox(tr("Selected faces only (%d)") % len(_PICKED_FACES), dialog)
    faces.setObjectName("FoamCADAppearanceFacesOnly")
    faces.setChecked(True)
    _FACES_ONLY[0] = True

    def faces_toggled(checked):
        _FACES_ONLY[0] = bool(checked)
        refresh()

    faces.toggled.connect(faces_toggled)
    if _PICKED_FACES:
        form.addRow(faces)
    else:
        faces.hide()  # BUG-3652: a child outside the layout was drawn over the Color label

    view_collect = _view_style_rows(dialog, form, list(_PREVIEW_VIEWS), pick_edge)  # PLAN-028 PB
    texture_collect = _texture_rows(dialog, form, refresh)

    def collect():
        out = dict(texture_collect())
        out.update(view_collect())
        if material.currentIndex() > 0:
            out["material"] = material.currentText()
        if edge[0]:
            out["edge_color"] = edge[0]
        if width.value() > 0:
            out["line_width"] = float(width.value())
        if _PICKED_FACES and faces.isChecked():
            out["faces"] = list(_PICKED_FACES)
        return out

    dialog._foamcad_extras = collect
    dialog._foamcad_material = material
    dialog._foamcad_edge = edge
    dialog._foamcad_width = width


def _ask_appearance(color, transparency, preview=None, then=None):  # pragma: no cover - replaced by GUI checks
    """A colour and transparency from a small form: ``then(answer)``, or ``then(None)`` if cancelled.
    BUG-4755: in the answer and the preview each is None while the user has not set it: bodies keep their own.

    Both options CAD.APPEARANCE.SET takes are on show: a colour swatch that
    opens QColorDialog, and Transparency in percent (QColorDialog's own alpha
    channel ran the other way and was not labelled as transparency).
    ``preview(color, transparency)`` runs on every change (ISSUE-39).

    PLAN-021 A4-15: the form is modeless (no nested event loop on the GUI thread): the view can be turned
    and picked while it is open, and the answer arrives through ``then`` when it closes.
    """
    from PySide6 import QtGui, QtWidgets

    dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADAppearanceDialog")
    dialog.setWindowTitle(tr("Appearance"))
    form = QtWidgets.QFormLayout(dialog)
    chosen = [QtGui.QColor.fromRgbF(*color)]
    swatch = QtWidgets.QPushButton(dialog)
    swatch.setObjectName("FoamCADAppearanceColor")

    def paint():
        swatch.setText(chosen[0].name())
        swatch.setStyleSheet("background-color: %s" % chosen[0].name())

    touched = set()  # BUG-4755: what the user set, though it may equal the first body's value
    opened = (chosen[0].name(), int(transparency))

    def answer():
        name, percent = chosen[0].name(), int(amount.value())
        return (name if "color" in touched or name != opened[0] else None,
                percent if "transparency" in touched or percent != opened[1] else None)

    def refresh(*_):
        paint()
        if preview is not None:
            preview(*answer())

    def pick():
        picked = QtWidgets.QColorDialog.getColor(chosen[0], dialog, "Color")
        if picked.isValid():
            chosen[0] = picked
            touched.add("color")
            refresh()

    swatch.clicked.connect(pick)
    paint()
    amount = QtWidgets.QSpinBox(dialog)
    amount.setObjectName("FoamCADAppearanceTransparency")
    amount.setRange(0, 100)
    amount.setSuffix(" %")
    amount.setValue(int(transparency))
    amount.valueChanged.connect(lambda _value: (touched.add("transparency"), refresh()))
    form.addRow(tr("Color"), swatch)
    from foamcad.cad.appearance_style import SHAPE_COLORS  # PLAN-028 PB (AP01): the reference's presets

    def preset(colour):
        chosen[0] = QtGui.QColor(colour)
        touched.add("color")
        refresh()

    form.addRow("", _swatches(dialog, SHAPE_COLORS, "FoamCADAppearanceSwatch", preset))
    form.addRow(tr("Transparency"), amount)
    _extra_rows(dialog, form, refresh)
    buttons = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    buttons.setObjectName("FoamCADAppearanceButtons")  # BUG-3414: addressable by the input tools
    from .doc_scoped import belong  # noqa: PLC0415

    left = belong(dialog, dialog.reject)  # F-12-16
    buttons.accepted.connect(lambda: None if left() else dialog.accept())
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    dialog._foamcad_color = chosen  # GUI checks set the colour without the picker
    dialog._foamcad_refresh = refresh  # ... and then show it, as the picker does
    dialog._foamcad_touched = touched  # Default look sets both

    def finished(result):
        _FORM[0] = None
        accepted = result == QtWidgets.QDialog.Accepted
        said = answer()
        if accepted:
            _EXTRAS.update(dialog._foamcad_extras())
        dialog.deleteLater()
        if then is not None:
            then(said if accepted else None)

    dialog.finished.connect(finished)
    dialog.setModal(False)
    _FORM[0] = dialog
    dialog.show()
    return None


def _open_document(name):
    """The open App document called *name*, or None (BUG-4614)."""
    return FoamApp.listDocuments().get(name)


#: The owner's name of the Appearance form's preview in temp_display, and the view properties it may write.
_PREVIEW = "appearance"
_PREVIEWED = ("Transparency", "ShapeColor", "ShapeAppearance", "DisplayMode", "Lighting", "DrawStyle", "PointSize",
              "PointMaterial", "PointColor")


def _living(views) -> list:
    """The *views* whose object was not deleted under the open form (F-10-13)."""
    out = []
    for view in views:
        try:
            getattr(view, "Object", None)
        except ReferenceError:
            continue
        out.append(view)
    return out


def _in_document(obj) -> bool:
    """Whether *obj* was not deleted under the open form (F-10-13)."""
    try:
        return getattr(obj, "isAttachedToDocument", lambda: True)()
    except ReferenceError:
        return False


#: The Appearance form while it is open (F-10-12: once at most).
_FORM = [None]


def _preview_views(objects) -> list:
    """View providers that show a colour for `objects`, through folders and components."""
    views, seen, todo = [], set(), list(objects)
    while todo:
        obj = todo.pop(0)
        if id(obj) in seen:
            continue
        seen.add(id(obj))
        view = getattr(obj, "ViewObject", None)
        if view is not None and hasattr(view, "ShapeColor") and hasattr(view, "Transparency"):
            views.append(view)
        todo.extend(getattr(obj, "Group", ()) or ())
    return views


def preview_faces(view, face_count, faces, rgb, transparency) -> None:
    """Live preview of the picked *faces* of one body: they show *rgb* at *transparency* % (None: their own), the rest
    as they are."""
    from foamcad.cad import appearance_style as style

    shown = style.face_appearance(view, face_count)
    for number in faces:
        if 1 <= number <= face_count:
            own = shown[number - 1]
            shown[number - 1] = (own[0] if rgb is None else tuple(rgb),
                                 own[1] if transparency is None else int(transparency))
    style.apply_face_colours(view, [c for c, _t in shown], [t for _c, t in shown])


def _picked_faces(objects) -> list:
    """1-based face numbers selected on the single picked body (empty otherwise)."""
    if len(objects) != 1:
        return []
    numbers = []
    for entry in FoamGui.Selection.getSelectionEx():
        for name in getattr(entry, "SubElementNames", ()) or ():
            if str(name).startswith("Face") and str(name)[4:].isdigit():
                numbers.append(int(str(name)[4:]))
    return sorted(set(numbers))


class Appearance(_DisplayCommand):
    menu_text = "Appearance…"
    tool_tip = ("Colour and transparency of the selected bodies, folders or components; "
                "kept with the model, so saves, reopen and revisions show it")
    icon_key = "appearance"
    operation_id = "CAD.APPEARANCE.SET"
    needs = "select a body first"

    def Activated(self):  # noqa: N802 - FoamCAD API
        if _FORM[0] is not None:  # F-10-12: a second form took the first one's preview for the bodies' own look
            _FORM[0].raise_()
            _FORM[0].activateWindow()
            user_message(tr("[FoamCAD] Appearance: the form is open already. Close it to start with other bodies.\n"))
            return
        objects = selected_objects()
        if not objects:
            return
        vobj = getattr(objects[0], "ViewObject", None)
        color = tuple(tuple(getattr(vobj, "ShapeColor", (0.8, 0.8, 0.8)))[:3])
        views = _preview_views(objects)
        document = getattr(objects[0], "Document", None)
        document_name = getattr(document, "Name", None)
        get_gui = getattr(FoamGui, "getDocument", None)  # absent from the unit tests' stand-in
        gui_document = get_gui(document_name) if document_name and get_gui else None
        was_modified = getattr(gui_document, "Modified", True)

        def unmodified():
            """M7 D-B068-9: the preview is display only; the document is marked as changed by OK, not a swatch."""
            if not was_modified and not gone() and getattr(gui_document, "Modified", False):
                gui_document.Modified = False

        def gone():
            """BUG-4614: the form is modeless; its document may close (and a new one take its name) while it is
            open. Its view providers are then deleted and are never written again."""
            return document is not None and _open_document(document_name) is not document

        def preview(name, transparency):
            if gone():
                return
            rgb = None if name is None else tuple(int(name[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
            if _PICKED_FACES and _FACES_ONLY[0] and len(views) == 1:  # BUG-3648: only the picked faces change
                for view in _living(views):
                    with temp_display.writing(_PREVIEW, view, *_PREVIEWED) as own:
                        if own.get("ShapeAppearance") is not None:
                            view.ShapeAppearance = own["ShapeAppearance"]
                        preview_faces(view, len(objects[0].Shape.Faces), _PICKED_FACES, rgb, transparency)
                unmodified()
                return
            for view in _living(views):
                with temp_display.writing(_PREVIEW, view, *_PREVIEWED):
                    if rgb is not None:
                        view.ShapeColor = rgb
                    if transparency is None:
                        continue
                    view.Transparency = transparency
                    count = len(getattr(view, "ShapeAppearance", None) or ())
                    if count > 1:  # per-face materials: Transparency follows Face1 only
                        from foamcad.cad import appearance_style as style
                        style.apply_face_colours(view, style.face_colours(view), [transparency] * count)
            unmodified()

        _EXTRAS.clear()
        _PREVIEW_VIEWS[:] = views  # PLAN-028 PB: the view-style rows preview on them
        _PICKED_FACES[:] = _picked_faces(objects)
        _TEXTURE_BODIES[:] = _texture_bodies(objects)
        _TEXTURE_PREVIEW[0] = texture_preview(list(_TEXTURE_BODIES))
        shown = int(getattr(vobj, "Transparency", 0) or 0)
        if _PICKED_FACES and len(views) == 1 and hasattr(objects[0], "Shape"):  # the form starts at the face's own
            from foamcad.cad import appearance_style as style
            color, shown = style.face_appearance(views[0], len(objects[0].Shape.Faces))[_PICKED_FACES[0] - 1]

        def restore():  # the preview is display only: CAD.APPEARANCE.SET makes the change
            _TEXTURE_PREVIEW[0] = None
            if gone():  # BUG-4614: nothing to put back; the views went with the document
                return
            if _TEXTURE_BODIES:
                from .scene_fx import texture_view

                texture_view.end_preview(list(_TEXTURE_BODIES))
            for view in _living(views):
                temp_display.put_back(_PREVIEW, view)
            unmodified()

        def finish(answer):  # A4-15: the form is modeless; its answer arrives here when it closes
            closed = gone()
            restore()
            if answer is not None and closed:
                user_warning(tr("[FoamCAD] Appearance: the document was closed while the form was open; nothing "
                                "was applied\n"))
            elif answer is not None:
                left = [obj for obj in objects if _in_document(obj)]
                if len(left) < len(objects):  # F-10-13
                    count = len(objects) - len(left)
                    user_warning(trn("[FoamCAD] Appearance: {n} deleted body was left out.\n",
                                     "[FoamCAD] Appearance: {n} deleted bodies were left out.\n", count).format(n=count))
                if left:
                    self._apply(left, left[0].ViewObject, color, answer)

        try:
            _ask_appearance(color, shown, preview=preview, then=finish)
        except Exception:
            restore()
            raise

    def _apply(self, objects, vobj, color, answer):  # noqa: D401 - the form's answer, sent
        extras = dict(_EXTRAS)
        # BUG-4755: only what the user set; each body keeps the rest
        send = {key: value for key, value in zip(("color", "transparency"), answer) if value is not None}
        if extras.get("default_look"):  # PLAN-028: the default colour and transparency come with it
            from foamcad.cad.assembly_operations import _default_shape_color

            default = {"color": "#%02x%02x%02x" % tuple(int(round(c * 255)) for c in _default_shape_color()[:3]),
                       "transparency": 0}
            after = {key: value for key, value in send.items() if value != default[key]}  # BUG-4794: set after it
            if after and "faces" in extras:  # for the picked faces; the default look is for whole bodies
                del extras["default_look"]
            else:
                send = after
                extras.pop("faces", None)
        if "material" in extras:  # the library supplies what the form left as it was
            start = "#%02x%02x%02x" % tuple(int(round(c * 255)) for c in color)
            if send.get("color", "").lower() == start:
                send.pop("color")
            if send.get("transparency") == int(getattr(vobj, "Transparency", 0) or 0):
                send.pop("transparency")
        elif not send:
            extras.pop("faces", None)  # the picked faces take a colour, transparency or material only
        if send or extras:
            _invoke("CAD.APPEARANCE.SET", objects=[obj.Name for obj in objects], **send, **extras)


_COMPONENT_FORM = object()  # BUG-2988: _ask_label's answer "open the Make Component form"


def _ask_label(default):  # pragma: no cover - GUI checks replace this seam with a label answer
    return _COMPONENT_FORM


def component_assembly(active, assemblies):
    """BUG-4708: the name of the assembly a new component joins (pure): the one being edited, else the document's
    only one; None when there is none or the choice is open (the component then stays at the document root)."""
    if active is not None and active in assemblies:
        return active.Name
    return assemblies[0].Name if len(assemblies) == 1 else None


def _component_assembly(doc):  # pragma: no cover - GUI
    try:
        from .assembly_context import assemblies  # noqa: PLC0415
    except ImportError:
        from assembly_context import assemblies  # type: ignore[no-redef]  # noqa: PLC0415
    try:
        active = FoamGui.activeDocument().activeView().getActiveObject("assembly")
    except (AttributeError, RuntimeError):
        active = None
    return component_assembly(active, assemblies(doc))


def component_params(values, objects, assembly=None):
    """BUG-2988: the Make Component form -> CAD.COMPONENT.CREATE label / name / objects (pure)."""
    label = str(values.get("label") or "").strip()
    if not label:
        raise ValueError(tr("Give the component a label."))
    params = {"objects": list(objects), "label": label}
    if assembly:
        params["assembly"] = assembly
    name = str(values.get("name") or "").strip()
    if name:
        if not name.replace("_", "").isalnum() or name[0].isdigit():
            raise ValueError(tr("{name!r} is not a valid name (letters, digits and _; not starting with a digit)")
                             .format(name=name))
        params["name"] = name
    return params


def _component_form(default, objects, assembly=None):  # pragma: no cover - GUI form
    from types import SimpleNamespace  # noqa: PLC0415
    try:
        from .options_host import OptionField, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, show_options  # type: ignore[no-redef]  # noqa: PLC0415

    def apply(values):
        try:
            params = component_params(values, objects, assembly)
        except ValueError as exc:
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())
        return _invoke("CAD.COMPONENT.CREATE", **params)

    fields = (OptionField("label", "Label", "text", default, remember=False, help="Shown in the model tree"),
              OptionField("name", "Internal name", "text", "", remember=False, group="Advanced",
                          help="Empty: Component, Component001, ..."))
    show_options("MakeComponent", "Make Component", fields, apply,
                 instructions=tr("Enter files the selection in a new component (one undo step). Esc closes."),
                 prompt=tr("Name the component, then Enter."))


class MakeComponent(_DisplayCommand):
    menu_text = "Make Component"
    tool_tip = ("File the selected bodies, with the operands they are built from, "
                "in a new component that isolates, hides and reports as one unit")
    icon_key = "makecomp"
    operation_id = "CAD.COMPONENT.CREATE"
    needs = "select the bodies to group first"

    def Activated(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        objects = selected_objects()
        if doc is None or not objects:
            return
        labels = {obj.Label for obj in doc.Objects}
        default, index = "Component", 2
        while default in labels:
            default, index = f"Component {index}", index + 1
        label = _ask_label(default)
        assembly = _component_assembly(doc)  # BUG-4708: the component joins the assembly in use
        if label is _COMPONENT_FORM:  # BUG-2988: label and name on a non-modal form
            _component_form(default, [obj.Name for obj in objects], assembly)
        elif label:
            _invoke("CAD.COMPONENT.CREATE", **component_params({"label": label}, [obj.Name for obj in objects],
                                                              assembly))


def card_choices(cards):
    """BUG-3251: ``(uuid, name)`` of each material card -> {shown name: uuid}, by name (pure).

    A name several cards share (the two "Default" cards) is shown with the start of each UUID."""
    pairs = [(str(name), str(uuid)) for uuid, name in cards if name]
    count = {}
    for name, _uuid in pairs:
        count[name] = count.get(name, 0) + 1
    shown = {(name if count[name] == 1 else f"{name} ({uuid[:8]})"): uuid for name, uuid in pairs}
    return dict(sorted(shown.items(), key=lambda kv: kv[0].lower()))


def material_params(values, objects, choices):
    """BUG-3251: the Material form -> CAD.MATERIAL.SET objects / material (the card's UUID) (pure)."""
    shown = str(values.get("material") or "").strip()
    if shown not in choices:
        raise ValueError(tr("Pick a material from the list: {shown!r} is not a material card.").format(shown=shown))
    return {"objects": list(objects), "material": choices[shown]}


def _material_cards():  # pragma: no cover - needs the Material module
    import Materials  # noqa: PLC0415

    return card_choices((uuid, card.Name) for uuid, card in Materials.MaterialManager().Materials.items())


def _material_form(objects, current):  # pragma: no cover - GUI form
    from types import SimpleNamespace  # noqa: PLC0415
    try:
        from .options_host import OptionField, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, show_options  # type: ignore[no-redef]  # noqa: PLC0415

    choices = _material_cards()
    default = next((shown for shown, uuid in choices.items() if uuid == current), next(iter(choices), ""))

    def apply(values):
        try:
            params = material_params(values, objects, choices)
        except ValueError as exc:
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())
        return _invoke("CAD.MATERIAL.SET", **params)

    fields = (OptionField("material", "Material", "choice", default, choices=tuple(choices), remember=False,
                          help="The material card set as the ShapeMaterial of the selected objects"),)
    show_options("SetMaterial", "Material", fields, apply,
                 instructions=tr("Done sets the material on the selected objects (one undo step). Esc closes."),
                 prompt=tr("Choose the material, then Done."))


#: M7 OD-3 (D-B066-3): the Point Size form's range, in screen pixels.
POINT_SIZE_RANGE = (1, 10)


def point_size_params(values, objects):
    """The Point Size form -> CAD.DISPLAY.SET objects / point_size (pure)."""
    size = int(values.get("point_size") or 0)
    low, high = POINT_SIZE_RANGE
    if not low <= size <= high:
        raise ValueError(tr("Point size must be {low} to {high} pixels").format(low=low, high=high))
    if not objects:
        raise ValueError(tr("No shown body has vertex dots to size"))
    return {"objects": list(objects), "point_size": float(size)}


def _shown_point_bodies(doc):  # pragma: no cover - reads the live document
    return [obj.Name for obj in doc.Objects
            if getattr(obj, "ViewObject", None) is not None and obj.ViewObject.Visibility
            and "PointSize" in obj.ViewObject.PropertiesList]


class PointSize(_DisplayCommand):
    """M7 OD-3 (D-B066-3): the Points style drew 2 px dots; this form sets PointSize on the shown bodies."""

    operation_id = "CAD.DISPLAY.SET"
    menu_text = "Point Size…"
    tool_tip = ("Set the size of the vertex dots (1 to 10 pixels) on the shown bodies; Points shows only them. "
                "Saved with the document's view settings. One undo step")
    icon_key = "pointsize"
    needs = "open a document first"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - GUI form
        from types import SimpleNamespace  # noqa: PLC0415
        try:
            from .options_host import OptionField, show_options  # noqa: PLC0415
        except ImportError:
            from options_host import OptionField, show_options  # type: ignore[no-redef]  # noqa: PLC0415

        doc = FoamApp.ActiveDocument
        names = _shown_point_bodies(doc)
        if not names:
            user_message(tr("[FoamCAD] Point Size: show a body first\n"))
            return
        low, high = POINT_SIZE_RANGE
        current = int(round(doc.getObject(names[0]).ViewObject.PointSize))

        def apply(values):
            try:
                params = point_size_params(values, _shown_point_bodies(doc))
            except ValueError as exc:
                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                       artifacts=())
            return _invoke(self.operation_id, **params)

        fields = (OptionField("point_size", "Point size (px)", "int", min(max(current, low), high), minimum=low,
                              maximum=high, remember=False, help="Screen pixels of each vertex dot"),)
        from .sketch_fillet import anything_in_edit  # noqa: PLC0415

        show_options("PointSize", "Point Size", fields, apply, allow_edit=anything_in_edit(),
                     instructions=tr("Done sets the dot size on every shown body (one undo step). Esc closes."),
                     prompt=tr("Choose the dot size, then Done."))


class SetMaterial(_DisplayCommand):
    """BUG-3251: the tree's Material entry. Std_SetMaterial's task panel wrote ShapeMaterial outside the facade, with
    no undo step; this form commits CAD.MATERIAL.SET."""

    menu_text = "Material"
    tool_tip = "Set the material (ShapeMaterial) of the selected objects"
    icon_key = "material"
    operation_id = "CAD.MATERIAL.SET"
    needs = "select the bodies to give a material first"

    def Activated(self):  # noqa: N802 - FoamCAD API
        objects = selected_objects()
        if FoamApp.ActiveDocument is None or not objects:
            return
        current = getattr(getattr(objects[0], "ShapeMaterial", None), "UUID", "")
        _material_form([obj.Name for obj in objects], current)


def _in_folder(obj) -> bool:
    """In a folder, or (BUG-3468) directly in a component (App::Part, not an assembly): CAD.GROUP.ASSIGN
    group="/" moves both."""
    def kind(parent, type_id):
        return getattr(parent, "isDerivedFrom", lambda *_: False)(type_id)

    return any((kind(parent, "App::DocumentObjectGroup")
                or (kind(parent, "App::Part") and not kind(parent, "Assembly::AssemblyObject")))
               and obj in getattr(parent, "Group", ()) for parent in getattr(obj, "InList", ()))


class MoveToTopLevel(_DisplayCommand):
    menu_text = "Move to Top Level"
    tool_tip = ("Take the selected objects out of their folder (to the top of the document, or of their assembly "
                "or component); an object in no folder leaves its component, keeping its position. A part of an "
                "assembly stays in its assembly")
    icon_key = "reparent"
    operation_id = "CAD.GROUP.ASSIGN"
    needs = "select an object that sits inside a folder or a component first"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None and any(map(_in_folder, selected_objects()))

    def Activated(self):  # noqa: N802 - FoamCAD API
        names = [obj.Name for obj in selected_objects() if _in_folder(obj)]
        if names:
            _invoke("CAD.GROUP.ASSIGN", group="/", objects=names)


def _invoke_each(items):
    try:
        from .commands import invoke_each
    except ImportError:  # pragma: no cover - flat import path
        from commands import invoke_each  # type: ignore[no-redef]
    return invoke_each(items)


def toggle_steps(objects, prop, operation, params):
    """``[(operation, params), ...]`` that flip ``prop`` of each of ``objects`` as the stock toggles do (each object
    to the opposite of its own state), as at most two steps: the ones now on are turned off, the ones now off on.
    ``params(names, value)`` gives one step's parameters. Run with ``invoke_each``: one undo step (BUG-2950/2951)."""
    on, off = [], []
    for obj in objects:
        holder = obj if prop == "Visibility" else getattr(obj, "ViewObject", None)
        if holder is None or not hasattr(holder, prop):
            continue
        (on if bool(getattr(holder, prop)) else off).append(obj.Name)
    return [(operation, params(names, value)) for names, value in ((on, False), (off, True)) if names]


def visibility_steps(objects):
    return toggle_steps(objects, "Visibility", "CAD.VISIBILITY.SET",
                        lambda names, value: {"objects": names, "visible": value})


def selectability_steps(objects):
    return toggle_steps(objects, "Selectable", "CAD.DISPLAY.SET",
                        lambda names, value: {"objects": names, "properties": {"Selectable": value}})


class ToggleVisibility(_DisplayCommand):
    """BUG-2950: Space and the tree's Toggle Visibility through CAD.VISIBILITY.SET. Std_ToggleVisibility flipped
    Visibility (a NoModify property) inside a view transaction, which records nothing: no undo step."""

    menu_text = "Toggle Visibility"
    tool_tip = "Hide the selected objects that show and show the hidden ones (Space; one undo step)"
    icon_key = "togglevisibility"
    operation_id = "CAD.VISIBILITY.SET"

    def Activated(self):  # noqa: N802 - FoamCAD API
        steps = visibility_steps(selected_objects())
        if steps:
            _invoke_each(steps)


class ToggleSelectability(_DisplayCommand):
    """BUG-2951: the tree's Toggle Selectability through CAD.DISPLAY.SET. Std_ToggleSelectability wrote the view
    property inside a view transaction that records nothing, so the toggle made no undo step and no journal entry."""

    menu_text = "Toggle Selectability"
    tool_tip = "Make the selected objects pickable in the 3D view, or not (one undo step)"
    icon_key = "toggleselectable"
    operation_id = "CAD.DISPLAY.SET"

    def Activated(self):  # noqa: N802 - FoamCAD API
        steps = selectability_steps(selected_objects())
        if steps:
            _invoke_each(steps)


def show_all_steps(names, with_hidden_faces):
    """CAD.BATCH steps of Show all: show *names*, and every face hidden on the bodies *with_hidden_faces*.

    BUG-4644: Show all made objects visible but left faces hidden one by one (CAD.VISIBILITY.FACES) hidden.
    """
    steps = []
    if names:
        steps.append({"id": "show", "operation": "CAD.VISIBILITY.SET",
                      "params": {"objects": list(names), "visible": True}})
    if with_hidden_faces:
        steps.append({"id": "faces", "operation": "CAD.VISIBILITY.FACES",
                      "params": {"targets": [{"object": name} for name in with_hidden_faces], "visible": True}})
    return steps


class ShowAll(_DisplayCommand):
    menu_text = "Show all"
    tool_tip = ("Show every object in the document and every hidden face; a boolean's consumed operands stay "
                "hidden")
    icon_key = "showeverything"
    operation_id = "CAD.VISIBILITY.SET"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self):  # noqa: N802 - FoamCAD API
        # Std_ShowObjects showed every object, so a Cut's solid operands
        # covered its hollow result (BUG-061). The facade shows the top-level
        # tree and keeps what a boolean consumed hidden.
        from foamcad.facade.dispatch import top_level_objects

        from foamcad.cad import face_visibility

        doc = FoamApp.ActiveDocument
        names = [obj.Name for obj in top_level_objects(doc) if hasattr(obj, "Visibility")]
        faces = [obj.Name for obj in doc.Objects if face_visibility.hidden_faces(obj)]  # BUG-4644
        if faces:
            _invoke("CAD.BATCH", steps=show_all_steps(names, faces))  # one undo step
        elif names:
            _invoke("CAD.VISIBILITY.SET", objects=names, visible=True)


def _history_tree_entries():
    """The history commands' tree-menu rows (commands_history), anchored on Std_Cut."""
    try:
        from .commands_history import _HistoryTreeMenu
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands_history import _HistoryTreeMenu  # type: ignore[no-redef]
    return _HistoryTreeMenu().modifyContextMenu("Tree")


class _TreeMenu:
    """Put the facade routes into the model tree's right-click menu.

    A workbench manipulator, so the entries appear whatever workbench the
    ribbon tab has activated. FoamCAD Delete replaces Std_Delete there; it
    hands whatever CAD.DELETE does not own back to Std_Delete. FoamCAD Show all
    replaces Std_ShowObjects, which showed consumed operands (BUG-061), and
    FoamCAD Show/Hide replace Std_ShowSelection/Std_HideSelection, with Isolate
    beside them (BUG-049). Toggle Visibility (Space) and Toggle Selectability are
    FoamCAD's too, one undo step each (BUG-2950/2951); stock Toggle Freeze is not
    offered (BUG-2956).
    """

    def modifyContextMenu(self, recipient):  # noqa: N802 - FoamCAD API
        if recipient != "Tree":
            return []
        return [{"insert": "FoamCAD_Delete", "menuItem": "Std_Delete"},
                {"insert": "FoamCAD_DeleteWithHistory", "menuItem": "Std_Delete"},
                {"remove": "Std_Delete"},
                {"insert": "FoamCAD_ShowAll", "menuItem": "Std_ShowObjects"},
                {"remove": "Std_ShowObjects"},
                {"insert": "FoamCAD_ShowSelection", "menuItem": "Std_ShowSelection"},
                {"remove": "Std_ShowSelection"},
                {"insert": "FoamCAD_HideSelection", "menuItem": "Std_HideSelection"},
                {"insert": "FoamCAD_IsolateSelection", "menuItem": "Std_HideSelection"},
                {"remove": "Std_HideSelection"},
                # BUG-2950: Toggle Visibility through the facade (the stock one makes no undo step)
                {"insert": "FoamCAD_ToggleVisibility", "menuItem": "Std_ToggleVisibility"},
                {"remove": "Std_ToggleVisibility"},
                # BUG-2951: Toggle Selectability through the facade (the stock one makes no undo step)
                {"insert": "FoamCAD_ToggleSelectability", "menuItem": "Std_ToggleSelectability"},
                {"remove": "Std_ToggleSelectability"},
                # BUG-2956: stock Toggle Freeze sets a status bit no transaction records (no undo step) and that is
                # not saved; FoamCAD keeps a feature from computing with Suppress (FoamCAD_SuppressFeature, below,
                # one undo step), so the stock entry is not offered
                {"remove": "Std_ToggleFreeze"},
                # BUG-2953: the stock entry leaves Gui::Selection empty
                {"insert": "FoamCAD_SelectAllInstances", "menuItem": "Std_TreeSelectAllInstances"},
                {"remove": "Std_TreeSelectAllInstances"},
                {"insert": "FoamCAD_Appearance", "menuItem": "Std_RandomColor"},
                # BUG-1236: the Material module adds its own "Appearance" beside ours.
                {"remove": "Std_SetAppearance"},
                # BUG-3251: Material through CAD.MATERIAL.SET; the Material module's own entry is dropped as the
                # menu shows (drop_stock_appearance), since its manipulator may run after this one
                {"insert": "FoamCAD_SetMaterial", "menuItem": "Std_RandomColor"},
                {"remove": "Std_SetMaterial"},
                # M7 D-B051-1: FoamCAD Copy (no Object selection dialog; occurrences copied for Paste linked)
                {"insert": "FoamCAD_Copy", "menuItem": "Std_Copy"},
                {"remove": "Std_Copy"},
                {"insert": "FoamCAD_OpenPart", "menuItem": "Std_Cut"},  # PLAN-027 D17
                {"insert": "FoamCAD_MakeComponent", "menuItem": "Std_Cut"},
                # BUG-2878: the viewport's body operations in the tree too
                {"insert": "FoamCAD_DirectCombineMerge", "menuItem": "Std_Cut"},
                {"insert": "FoamCAD_DirectCombineSubtract", "menuItem": "Std_Cut"},
                {"insert": "FoamCAD_DirectMoveComponent", "menuItem": "Std_Cut"},
                {"insert": "FoamCAD_MoveToTopLevel", "menuItem": "Std_Cut"},
                # BUG-2955 r2: the history rows (Rollback, Insert Feature Here...) go in here, before the Std_Cut they
                # are anchored on is removed: manipulators run in no fixed order, so their own manipulator lost them
                # in sessions where this one ran first.
                *_history_tree_entries(),
                # BUG-366: the tree's Cut is the facade Cut (Std_Cut is disabled for 3D bodies).
                {"insert": "FoamCAD_CutToClipboard", "menuItem": "Std_Cut"},
                {"remove": "Std_Cut"},
                # PERF r7 (BUG-2597): the tree's Paste waits for a Cut's delete still running in a worker.
                {"insert": "FoamCAD_Paste", "menuItem": "Std_Paste"},
                {"insert": "Std_DuplicateSelection", "menuItem": "Std_Paste"},  # BUG-3877
                {"remove": "Std_Paste"}]


_TREE_MENU = [None]
_MENU_FILTER = [None]


def drop_stock_appearance(menu) -> bool:
    """Take the Material module's "Appearance" out of a popup that offers FoamCAD's (BUG-1236).

    Both are workbench manipulators and FoamCAD keeps them in a std::set ordered by pointer, so
    whether our `remove` runs after the Material module's insert is not ours to decide.
    """
    actions = list(menu.actions())
    names = {a.objectName() for a in actions}
    # BUG-3251: the Material module's "Material" goes the same way where FoamCAD's Material is offered
    drops = {stock for ours, stock in (("FoamCAD_Appearance", "Std_SetAppearance"),
                                       ("FoamCAD_SetMaterial", "Std_SetMaterial")) if ours in names}
    stock = [a for a in actions if a.objectName() in drops]
    for action in stock:
        menu.removeAction(action)
    return bool(stock)


#: BUG-4581: the rows a light's tree menu keeps: on/off and Show/Hide through the facade, Delete
#: (CAD.SCENE.LIGHT.DELETE), Rename and the light's own "Edit light…" (scene_fx.pb_scene.LIGHT_EDIT_ACTION). The
#: generic body rows (Combine, Subtract, Suppress, Roll back...) apply to no light; Delete was the 32nd of 39 rows.
LIGHT_MENU_ROWS = frozenset({"FoamCADLightEdit", "FoamCAD_ToggleVisibility", "FoamCAD_ShowSelection",
                             "FoamCAD_HideSelection", "FoamCAD_Delete", "Rename"})  # the tree's own Rename has no name


def lights_only(objects) -> bool:
    from foamcad.scene import model as m

    objects = list(objects or ())
    return bool(objects) and all(m.scene_type(obj) == m.TYPE_LIGHT for obj in objects)


def light_menu_drops(names) -> list:
    """The indices of a light's tree-menu rows (by action objectName, else text) that are not LIGHT_MENU_ROWS."""
    return [index for index, name in enumerate(names) if name not in LIGHT_MENU_ROWS]


def tidy_tree_menu(menu) -> int:
    """BUG-2878: the model tree's popup without duplicates, variants and developer rows.

    The tree's popup is parentless and opens while the tree has the focus. Developer rows come back with the
    FoamCAD preference ``TreeMenuDeveloperRows``. Returns how many rows were hidden.
    """
    from PySide6 import QtWidgets
    from .viewport_menu import tree_menu_drops

    focus = QtWidgets.QApplication.focusWidget()
    if menu.parent() is not None or focus is None or not focus.inherits("Gui::TreeWidget"):
        return 0
    developer = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").GetBool(
        "TreeMenuDeveloperRows", False)
    actions = [a for a in menu.actions() if not a.isSeparator()]
    texts = [a.menu().title() if a.menu() is not None else a.text() for a in actions]
    drops = tree_menu_drops(texts, developer)
    if lights_only(FoamGui.Selection.getSelection()):  # BUG-4581
        drops = sorted(set(drops) | set(light_menu_drops([a.objectName() or a.text() for a in actions])))
    for index in drops:
        actions[index].setVisible(False)
    return len(drops)


def _install_menu_filter():
    """An application-wide watch that calls drop_stock_appearance as each menu shows."""
    if _MENU_FILTER[0] is not None:
        return
    from PySide6 import QtCore, QtWidgets

    class _Filter(QtCore.QObject):
        def eventFilter(self, obj, event, kind=None):  # noqa: N802 - Qt API
            if (event.type() if kind is None else kind) == QtCore.QEvent.Show and isinstance(obj, QtWidgets.QMenu):
                drop_stock_appearance(obj)
                tidy_tree_menu(obj)
            return False

    app = QtWidgets.QApplication.instance()
    if app is not None:
        from . import event_dispatch  # noqa: PLC0415

        _MENU_FILTER[0] = _Filter(app)
        event_dispatch.install(app, _MENU_FILTER[0], (QtCore.QEvent.Show,))  # BUG-2662


def install_tree_menu():
    if _TREE_MENU[0] is None:
        _TREE_MENU[0] = _TreeMenu()
        FoamGui.addWorkbenchManipulator(_TREE_MENU[0])
        claim_cut_shortcut()
        claim_copy_shortcut()
        claim_paste_shortcut()
        claim_redo_alias()
        claim_visibility_shortcut()
        claim_recompute_shortcut()
        try:
            _install_menu_filter()
        except Exception as exc:  # noqa: BLE001 - a second Appearance entry is cosmetic
            FoamApp.Console.PrintWarning(f"[FoamCAD] Appearance de-duplication: {exc}\n")
    return _TREE_MENU[0]


def _cut_from_shortcut():
    """Ctrl+X: FoamCAD Cut when it applies, otherwise the stock Cut (text fields keep their own)."""
    try:
        from .commands import _REGISTERED_COMMANDS
    except ImportError:  # pragma: no cover - flat module path
        from commands import _REGISTERED_COMMANDS  # type: ignore[no-redef]
    ours = _REGISTERED_COMMANDS.get("FoamCAD_CutToClipboard")
    if ours is not None and ours.IsActive():
        FoamGui.runCommand("FoamCAD_CutToClipboard")
        return
    stock = FoamGui.Command.get("Std_Cut").getAction()
    if stock and stock[0].isEnabled():
        run_command("Std_Cut")


#: BUG-4697: the window action holding a stock command's key names that command here (read by shortcuts.rows)
CLAIMED_FOR = "foamcadShortcutFor"


def _claim_shortcut(stock_name, key, label, object_name, slot):
    """Move `key` from the stock command to a window action that runs `slot`. A command with no menu or
    toolbar has no QAction to carry an accelerator, so the key lives on a window action."""
    try:
        from PySide import QtGui

        window = FoamGui.getMainWindow()
        if window is None or window.findChild(QtGui.QAction, object_name) is not None:
            return
        stock_cmd = FoamGui.Command.get(stock_name)
        try:
            stock_cmd.setShortcut("")
        except Exception:  # noqa: BLE001
            pass
        for stock in stock_cmd.getAction():
            stock.setShortcuts([])
        action = QtGui.QAction(tr(label), window)
        action.setObjectName(object_name)
        action.setShortcut(QtGui.QKeySequence(key))
        action.setProperty(CLAIMED_FOR, stock_name)  # BUG-4697: the shortcut list still names the command's key
        action.triggered.connect(slot)
        window.addAction(action)
    except Exception as exc:  # noqa: BLE001 - the menu entry still works without the key
        FoamApp.Console.PrintWarning(f"[FoamCAD] {key} claim: {exc}\n")


def claim_cut_shortcut():
    """BUG-366: Ctrl+X runs FoamCAD Cut, and the stock Cut action gives it up."""
    _claim_shortcut("Std_Cut", "Ctrl+X", "Cut", "FoamCADCutShortcut", _cut_from_shortcut)


def _paste_from_shortcut():
    """Ctrl+V: FoamCAD Paste (text fields keep their own). PLAN-035 A1: after Ctrl+C on assembly occurrences, a
    linked paste of them into the assembly the selection names (Paste linked of the tree menu)."""
    paste = Paste()
    if paste.IsActive():
        paste.Activated()


def _toggle_visibility_from_shortcut():
    """Space: FoamCAD Toggle Visibility (BUG-2950); text fields keep their own Space."""
    if FoamApp.ActiveDocument is not None and FoamGui.Selection.hasSelection("", 1):
        FoamGui.runCommand("FoamCAD_ToggleVisibility")


def claim_visibility_shortcut():
    """BUG-2950: Space runs FoamCAD Toggle Visibility (one undo step), and Std_ToggleVisibility gives the key up."""
    _claim_shortcut("Std_ToggleVisibility", "Space", "Toggle Visibility", "FoamCADToggleVisibilityShortcut",
                    _toggle_visibility_from_shortcut)


def _occurrences_only(objects):
    """Whether *objects* are all occurrences (links) held by an assembly (PLAN-035 A1)."""
    try:
        from .assembly_context import is_occurrence, parent_assembly
    except ImportError:  # pragma: no cover - flat module path
        from assembly_context import is_occurrence, parent_assembly  # type: ignore[no-redef]
    return bool(objects) and all(is_occurrence(obj) and parent_assembly(obj) is not None for obj in objects)


def _copy_from_shortcut():
    """BUG-3708: Ctrl+C runs FoamCAD Copy (no Object selection dialog); text fields keep their own. PLAN-035 A1:
    on assembly occurrences only, it runs the tree menu's Copy assembly occurrences, and the next Ctrl+V pastes
    them linked (the stock copy of a link pasted nothing)."""
    picked = selected_objects() if FoamApp.ActiveDocument is not None else []
    if not picked:
        return
    if _occurrences_only(picked):
        try:
            from . import commands_assembly as assembly
        except ImportError:  # pragma: no cover - flat module path
            import commands_assembly as assembly  # type: ignore[no-redef]
        FoamGui.runCommand("FoamCAD_AssemblyCopy")  # says why when the occurrences are in two assemblies
        _LAST_COPY["occurrences"] = set(assembly._CLIPBOARD) == {assembly.identity(obj) for obj in picked}
        return
    FoamGui.runCommand("FoamCAD_Copy")


def claim_copy_shortcut():
    """BUG-3708: Ctrl+C runs FoamCAD Copy, which copies a body with what it is built from without asking."""
    _claim_shortcut("Std_Copy", "Ctrl+C", "Copy", "FoamCADCopyShortcut", _copy_from_shortcut)


def recompute_key(has_document, must_execute):
    """BUG-4089: what F5 says instead of a rebuild of the active document (pure); "" when it rebuilds.
    The stock Std_Refresh is off while nothing is touched and has no QAction under the ribbon, so F5 did nothing
    and said nothing."""
    if not has_document:
        return tr("[FoamCAD] Recompute: open a document first\n")
    if not must_execute:
        return tr("[FoamCAD] Recompute: nothing to recompute, the model is up to date\n")
    return ""


def _must_execute(doc):
    try:
        return bool(doc.mustExecute())
    except Exception:  # noqa: BLE001 - no mustExecute: any touched object needs the rebuild
        return any("Touched" in (getattr(o, "State", None) or ()) for o in getattr(doc, "Objects", ()) or ())


def _recompute_from_shortcut():
    """F5: rebuild the active document as the ribbon's Recompute does (DOC.RECOMPUTE), or say why not."""
    doc = FoamApp.ActiveDocument
    text = recompute_key(doc is not None, doc is not None and _must_execute(doc))
    if text:
        user_message(text)
    else:
        native_tasks.recompute_scheduled(doc)


def claim_recompute_shortcut():
    """BUG-4089: F5 recomputes the active document (or says there is nothing to recompute); Std_Refresh gives it up."""
    _claim_shortcut("Std_Refresh", "F5", "Recompute", "FoamCADRecomputeShortcut", _recompute_from_shortcut)


def claim_paste_shortcut():
    """PERF r7 (BUG-2597): Ctrl+V runs FoamCAD Paste, which waits for a Cut's delete still running."""
    _claim_shortcut("Std_Paste", "Ctrl+V", "Paste", "FoamCADPasteShortcut", _paste_from_shortcut)


def claim_redo_alias():
    """BUG-2992: Ctrl+Shift+Z redoes, as Ctrl+Y does; Std_Redo keeps Ctrl+Y (only the alias is added)."""
    try:
        from PySide import QtGui

        window = FoamGui.getMainWindow()
        if window is None or window.findChild(QtGui.QAction, "FoamCADRedoAlias") is not None:
            return
        action = QtGui.QAction(tr("Redo"), window)
        action.setObjectName("FoamCADRedoAlias")
        action.setShortcut(QtGui.QKeySequence("Ctrl+Shift+Z"))
        action.triggered.connect(lambda: run_command("Std_Redo")
                                 if any(a.isEnabled() for a in FoamGui.Command.get("Std_Redo").getAction())
                                 else None)
        window.addAction(action)
    except Exception as exc:  # noqa: BLE001 - Ctrl+Y and the menu still redo
        FoamApp.Console.PrintWarning(f"[FoamCAD] Ctrl+Shift+Z claim: {exc}\n")


COMMANDS = {
    "FoamCAD_Delete": Delete,
    "FoamCAD_DeleteWithHistory": DeleteWithHistory,
    "FoamCAD_CutToClipboard": Cut,
    "FoamCAD_Copy": Copy,
    "FoamCAD_Paste": Paste,
    "FoamCAD_SelectAll": SelectAll,
    "FoamCAD_SelectAllInstances": SelectAllInstances,
    "FoamCAD_DependencyGraph": DependencyGraph,
    "FoamCAD_BoundingBox": BoundingBox,
    "FoamCAD_ShowSelection": ShowSelection,
    "FoamCAD_HideSelection": HideSelection,
    "FoamCAD_ShowAll": ShowAll,
    "FoamCAD_ToggleVisibility": ToggleVisibility,
    "FoamCAD_ToggleSelectability": ToggleSelectability,
    "FoamCAD_InvertVisibility": InvertVisibility,
    "FoamCAD_PointSize": PointSize,
    "FoamCAD_ShowHidden": ShowHidden,
    "FoamCAD_Appearance": Appearance,
    "FoamCAD_MakeComponent": MakeComponent,
    "FoamCAD_MoveToTopLevel": MoveToTopLevel,
    "FoamCAD_SetMaterial": SetMaterial,
}


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
