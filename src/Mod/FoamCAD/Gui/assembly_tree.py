# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly actions around FoamCAD's one native Gui::TreeWidget.

Only adds controls beside the native tree.  FoamCAD keeps selection, context
menus, row painting and drag/drop ownership.
"""

from __future__ import annotations

import FoamApp
import FoamGui

from .assembly_context import (display_name, identity, is_assembly, is_occurrence,
                               link_source, parent_assembly, selected_destination)
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


ASSEMBLY_ACTIONS = (
    ("Insert part…", "FoamCAD_AssemblyInsert"),
    ("Duplicate instance (linked)", "FoamCAD_AssemblyDuplicate"),
    ("Make independent copy…", "FoamCAD_AssemblyIndependentCopy"),
    ("Copy occurrences", "FoamCAD_AssemblyCopy"),
    ("Paste linked occurrences", "FoamCAD_AssemblyPasteLinked"),
    ("Paste independent copies", "FoamCAD_AssemblyPasteIndependent"),
    ("Move into subassembly…", "FoamCAD_AssemblyReparent"),
    ("Rename…", "FoamCAD_AssemblyRename"),
    ("Edit in context", "FoamCAD_ContextEdit"),                         # PLAN-021 A5-16
    ("Open Part", "FoamCAD_OpenPart"),                                  # PLAN-027 D17
    ("Mate…", "FoamCAD_AssemblyMate"),
    ("Component pattern…", "FoamCAD_AssemblyPattern"),
    ("Replace component…", "FoamCAD_AssemblyReplace"),
    ("Suppress / unsuppress component", "FoamCAD_AssemblySuppressComponent"),
    ("Fix / Float component", "FoamCAD_AssemblyGround"),
    ("Isolate occurrence", "FoamCAD_AssemblyIsolate"),
    ("Isolate, others see-through", "FoamCAD_AssemblyIsolateTransparent"),
    ("Exit isolation", "FoamCAD_AssemblyExitIsolation"),
    ("Flexible / Rigid sub-assembly", "FoamCAD_AssemblyFlexible"),
    ("Drag component…", "FoamCAD_AssemblyDrag"),
    ("Assembly mass…", "FoamCAD_AssemblyMass"),
    ("Create joint", "FoamCAD_AssemblyJointCreate"),
    ("Edit joint", "FoamCAD_AssemblyJointEdit"),
    ("Suppress / unsuppress joint", "FoamCAD_AssemblyJointSuppress"),  # PLAN-021 A5-06
    ("Repair joint references…", "FoamCAD_AssemblyJointRepair"),
    ("Solve", "FoamCAD_AssemblySolve"),
    ("Delete occurrence…", "FoamCAD_AssemblyDeleteOccurrence"),
    ("Part properties…", "FoamCAD_PartProperties"),
    ("Export assembly STEP + BOM…", "FoamCAD_AssemblyExport"),
    ("Activate assembly", "Assembly_ActivateAssembly"),                # PLAN-035 A1: off the ribbon
)


#: BUG-2958: the Assembly actions that work in a document without an assembly (describe plain parts). PLAN-035 A2:
#: Insert part makes the assembly when the first part is placed.
WITHOUT_ASSEMBLY = frozenset({"FoamCAD_PartProperties", "FoamCAD_AssemblyInsert"})


def action_state(command, document, command_active=True):
    """BUG-2958: (enabled, reason) of an Assembly actions entry. With no document, or no assembly in the document,
    only the entries in `WITHOUT_ASSEMBLY` stay on; the others say why they are off. ``command_active`` is the
    command's own IsActive."""
    if document is None:
        return False, tr("Open a document first.")
    if command not in WITHOUT_ASSEMBLY and not any(is_assembly(obj) for obj in getattr(document, "Objects", ())):
        return False, tr("No assembly in this document: create one with New Assembly first.")
    if not command_active:
        return False, tr("Not available for the current selection.")
    return True, ""


def _command_active(command):  # pragma: no cover - GUI
    try:
        return bool(FoamGui.Command.get(command).isActive())
    except Exception:  # noqa: BLE001 - an unknown command stays as the document allows
        return True


def run_action(command, tree=None):  # pragma: no cover - GUI
    """Run an Assembly actions entry. PLAN-035 A1: the stock Activate command is registered by its module, which the
    Assembly workbench imports only when it is first shown, so that module is imported first when it was not.
    The focus goes back to the tree: the menu leaves it on the window, where Esc never reached the task the entry
    opened (Activate Assembly; the tree's Esc goes to the open task, P24-W4CELLS-001)."""
    if command.startswith("Assembly_") and command not in FoamGui.listCommands():
        import CommandCreateAssembly  # noqa: F401 - registers Assembly_ActivateAssembly
    from .options_host import run_once  # noqa: PLC0415 - OD-1: one use

    run_once(command)
    if tree is not None:
        tree.setFocus()


def refresh_action_states(menu):  # pragma: no cover - GUI
    """Enable each Assembly actions entry as `action_state` says, with the reason as its tooltip."""
    document = FoamApp.ActiveDocument
    for action in menu.actions():
        command = action.data()
        if not command:
            continue
        enabled, reason = action_state(command, document, _command_active(command))
        action.setEnabled(enabled)
        action.setToolTip(reason or action.text())


#: Panels installed by ``install_toolbar``: (tree, dof_label) pairs.
_PANELS = []
_MARKED = []          # (tree, (text0, text2), original foreground, original tooltip) of highlighted rows
_SLOW_MS = 1500.0     # a measured analysis slower than this is not repeated on selection
_LAST_COST = {}
_REPORTS = {}         # (document, assembly) -> (change count, report): BUG-1673, see `_ChangeCount`
OFFENDER_COLOR = "#d62728"


def dof_summary(report):
    """(one-line text, tooltip, offending joint names) for a diagnostics report."""
    cls = report.get("classification")
    dof = report.get("total_dof", report.get("dof"))
    exact = "" if report.get("dof_exact", True) else tr(" (upper bound)")
    offenders = list(report.get("conflicting_joints") or ())
    if cls == "inconsistent":
        text = tr("Conflict: {items}").format(items=", ".join(offenders or report.get("violated_joints") or ["?"]))
        offenders = offenders or list(report.get("violated_joints") or ())
    elif cls == "no_ground":
        text = tr("No grounded part: fix one component (Fix / Float)")
    elif cls == "over_constrained_redundant":
        offenders = [r["joint"] for r in report.get("redundant_joints", ())]
        text = tr("Fully constrained, redundant: {items}").format(items=", ".join(offenders))
    elif cls == "fully_constrained":
        text = tr("Fully constrained (0 DOF)")
    elif cls == "under_constrained":
        text = tr("%s DOF%s") % (dof, exact) + (tr(" · redundant: {items}").format(items=", ".join(
            r["joint"] for r in report["redundant_joints"])) if report.get("redundant_joints") else "")
    else:
        text = report.get("message", "")
    if report.get("missing_parts"):  # BUG-3693: a part whose file moved away is named, not silently dropped
        text += tr(" · part file missing: {items}").format(items=", ".join(report["missing_parts"]))
        missing = list(report.get("missing_part_joints") or ())
        labels = {j.get("name"): j.get("label") for j in report.get("joints") or ()}
        offenders += missing + [labels[n] for n in missing if labels.get(n)]  # the tree shows labels
    timings = report.get("timings_ms", {})
    tip = [report.get("message", text)]
    tip += list(report.get("limits", ()))
    if timings:
        tip.append(tr("collect %.0f ms · pose solve %.0f ms · total %.0f ms") % (
            timings.get("collect", 0), timings.get("pose_solve", 0),
            timings.get("analysis_total", 0)))
    return text, "\n".join(tip), offenders


def clear_offenders():
    """Remove highlighting added by ``mark_offenders``.

    BUG-2076/1823: the rows are items of FoamCAD's native document tree. A QTreeWidgetItem is not a
    QObject, so PySide does not learn when the native tree deletes it (closing the document, a rebuild):
    a kept wrapper dangles, ``item.setForeground`` on it is a write into freed memory (heap corruption
    in the next ``free``, access violations in this function) and the ``RuntimeError`` guard never
    fires. Rows are therefore not kept; they are looked up again by their text in the live trees.
    """
    marked = list(_MARKED)
    _MARKED.clear()
    if not marked:
        return
    from .assembly_ui import qt
    _QtCore, QtWidgets = qt()
    for tree, _label in _PANELS:
        pending = [entry for entry in marked if entry[0] is tree]
        if not pending:
            continue
        try:
            iterator = QtWidgets.QTreeWidgetItemIterator(tree)
            while iterator.value() and pending:
                item = iterator.value()
                key = (item.text(0), item.text(2))
                for entry in pending:
                    if entry[1] == key:
                        item.setForeground(0, entry[2])
                        item.setToolTip(0, entry[3])
                        pending.remove(entry)
                        break
                iterator += 1
        except RuntimeError:  # the panel itself was destroyed
            pass


def mark_offenders(names, tooltip=""):  # pragma: no cover - GUI
    """Paint the tree rows of ``names`` (joint internal names or labels) red."""
    from .assembly_ui import qt
    QtCore, QtWidgets = qt()
    try:
        from PySide import QtGui
    except ImportError:  # pragma: no cover
        QtGui = QtWidgets
    clear_offenders()
    wanted = set(names)
    count = 0
    for tree, _label in _PANELS:
        iterator = QtWidgets.QTreeWidgetItemIterator(tree)
        while iterator.value():
            item = iterator.value()
            if item.text(2) in wanted or item.text(0) in wanted:
                # a value key, never the item: see clear_offenders
                _MARKED.append((tree, (item.text(0), item.text(2)), item.foreground(0), item.toolTip(0)))
                item.setForeground(0, QtGui.QBrush(QtGui.QColor(OFFENDER_COLOR)))
                item.setToolTip(0, tooltip)
                count += 1
            iterator += 1
    return count


def target_assembly(selection=None):
    """The assembly the panel summarises: selection owner, active, or the only one."""
    doc = FoamApp.ActiveDocument
    if doc is None:
        return None
    chosen = selected_destination(selection if selection is not None
                                  else FoamGui.Selection.getSelection())
    if chosen is not None:
        return chosen
    try:
        active = FoamGui.activeDocument().activeView().getActiveObject("assembly")
    except (AttributeError, RuntimeError):
        active = None
    if is_assembly(active):
        return active
    roots = [o for o in doc.Objects if is_assembly(o) and parent_assembly(o) is None]
    return roots[0] if len(roots) == 1 else None


class _ChangeCount:
    """BUG-1673: one count of every change the App side reports in any open document (any property, created
    and deleted objects, recompute, undo, redo, an aborted transaction, a document opened or closed), so a DOF
    report is reused while nothing has changed. All documents count because an assembly's report also reads
    the part documents its occurrences link to. The panel re-analysed the assembly after every selection
    change (the tree follows the 3D selection): 40-100 ms of joint diagnostics per click and per clear on the
    2,000-occurrence assembly, which held the view's next frame back into the next click."""

    def __init__(self):
        self.count = 0

    def _bump(self, *_args):
        self.count += 1

    slotChangedObject = slotCreatedObject = slotDeletedObject = _bump
    slotRecomputedDocument = slotUndoDocument = slotRedoDocument = slotAbortTransaction = _bump
    slotDeletedDocument = slotCreatedDocument = _bump


_CHANGES = []


def _change_stamp():
    """The App change count, or None when App notifications are unavailable (then nothing is reused)."""
    if not _CHANGES:
        changes = _ChangeCount()
        try:
            FoamApp.addDocumentObserver(changes)
        except (AttributeError, RuntimeError, TypeError):
            return None
        _CHANGES.append(changes)
    return _CHANGES[0].count


def _in_edit(assembly) -> bool:
    """Whether *assembly* is the one in edit. Its view provider is asked: what getInEdit() gives for an assembly has no
    .Object to compare (BUG-5041)."""
    asked = getattr(getattr(assembly, "ViewObject", None), "isInEditMode", None)
    return bool(asked and asked())


def _active_prefix(assembly) -> str:
    """The word Active while *assembly* is the one in edit (BUG-5041: a later refresh of the line dropped the word)."""
    return tr("Active · ") if _in_edit(assembly) else ""


def refresh_dof(assembly=None, *, force=False, prefix=""):
    """Recompute the DOF summary label and the offender highlighting.

    Read-only: the diagnostics analyse copies of the poses and move nothing.
    Returns the report, or None when nothing was analysed.
    """
    import time
    from foamcad.cad import assembly_diagnostics
    assembly = assembly if assembly is not None else target_assembly()
    labels = [label for _tree, label in _PANELS]
    if assembly is None:
        for label in labels:
            label.setText(tr("{prefix}DOF: select an assembly").format(prefix=prefix))
            label.setToolTip("")
        clear_offenders()
        return None
    prefix = prefix or _active_prefix(assembly)
    key = (assembly.Document.Name, assembly.Name)
    if not force and _LAST_COST.get(key, 0.0) > _SLOW_MS:
        for label in labels:
            label.setText(tr("{prefix}DOF: large assembly, run Joint diagnostics").format(prefix=prefix))
        return None
    stamp = _change_stamp()
    cached = _REPORTS.get(key)
    if not force and stamp is not None and cached is not None and cached[0] == stamp:
        report = cached[1]  # BUG-1673: nothing has changed since this assembly was analysed
    else:
        started = time.perf_counter()
        try:
            report = assembly_diagnostics.analyze_assembly(assembly, detail=False)
        except Exception as exc:  # noqa: BLE001 - a panel label must never raise
            _REPORTS.pop(key, None)
            for label in labels:
                label.setText(tr("{prefix}DOF: unavailable").format(prefix=prefix))
                label.setToolTip(kernel_words(exc))
            return None
        _LAST_COST[key] = (time.perf_counter() - started) * 1000.0
        if stamp is not None:
            _REPORTS[key] = (stamp, report)
    text, tip, offenders = dof_summary(report)
    for label in labels:
        label.setText("%s%s · %s" % (prefix, assembly.Label, text))
        label.setToolTip(tip)
        label.setProperty("foamcadDofState", report["classification"])
    # BUG-3693: a relation whose part file is missing is marked whatever the DOF class (it was under-constrained)
    if offenders and (report["classification"] in ("inconsistent", "over_constrained_redundant")
                      or report.get("missing_part_joints")):
        mark_offenders(offenders, tip)
    else:
        clear_offenders()
    return report


def describe_selection(selection, *, detailed=True):
    label = display_name if detailed else lambda obj: str(getattr(obj, 'Label', getattr(obj, 'Name', '')))
    if not selection:
        return tr("Select an assembly or occurrence")
    if len(selection) > 1:
        assembly = selected_destination(selection)
        return tr("{count} selected · {label}").format(
                   count=len(selection),
                   label=label(assembly)) if assembly else tr("{count} selected · choose assembly").format(
                                                                                     count=len(selection))
    obj = selection[0]
    assembly = selected_destination(selection)
    if is_assembly(obj):
        return tr("Assembly: {label}").format(label=label(obj))
    if is_occurrence(obj):
        source = link_source(obj)
        state = tr("unresolved source") if source is obj else tr("linked source {label}").format(label=label(source))
        # M7 D-B054-10: a suppressed component says so (it is hidden and out of the solve)
        visible = (tr("suppressed") if getattr(obj, "FoamCADSuppressed", "") else
                   tr("visible") if getattr(getattr(obj, "ViewObject", None), "Visibility", True) else tr("hidden"))
        grounded = any(getattr(joint, "ObjectToGround", None) is obj
                       for group in getattr(assembly, "Group", ())
                       if getattr(group, "TypeId", "") == "Assembly::JointGroup"
                       for joint in getattr(group, "Group", ())) if assembly else False
        flags = visible + (tr(" · grounded") if grounded else "")
        return f"{label(obj)} · {state} · {flags}" + (
            tr(" · in {value}").format(value=label(assembly) if assembly else tr('unknown assembly'))
            if detailed else '')
    return (tr("{label} · in {value}").format(
        label=label(obj), value=label(assembly) if assembly else tr('no assembly'))
            if detailed else label(obj))


def _find_items(tree, QtWidgets, term):
    term = term.casefold()
    iterator = QtWidgets.QTreeWidgetItemIterator(tree)
    found = []
    while iterator.value():
        item = iterator.value()
        if term in item.text(0).casefold():
            found.append(item)
        iterator += 1
    return found


def double_click_command(obj):
    """PLAN-021 A5-16: the command a double-click on a tree row runs instead of the native one, or None (pure):
    an occurrence of a part enters Edit in Context; a sub-assembly occurrence and everything else stay native."""
    if not is_occurrence(obj) or is_assembly(getattr(obj, "LinkedObject", None)):
        return None
    return "FoamCAD_ContextEdit"


def drop_intent(source, destination, modifiers, qt):
    """Describe a native-tree drag only when FoamCAD can identify both ends."""
    if source is None or destination is None or not is_assembly(destination):
        return None
    if not (is_occurrence(source) or is_assembly(source)):
        return None
    owner = parent_assembly(source)
    if owner is None or getattr(source, "Document", None) is not getattr(destination, "Document", None):
        return None
    if modifiers & qt.ControlModifier:
        return "linked" if is_occurrence(source) else None
    if modifiers & qt.ShiftModifier:
        return "independent" if is_occurrence(source) else None
    return "move" if owner is not destination else None  # same-parent reorder stays native


DROP_EFFECTS = {
    "move": "Move; world placement preserved",
    "linked": "Duplicate linked occurrence",
    "independent": "Make independent copy (dependency-free source)",
}
DROP_HINTS = {"move": "Ctrl = linked copy, Shift = independent copy",
              "linked": "release Ctrl to move instead",
              "independent": "release Shift to move instead"}


def drop_badge(source_name, destination_name, intent):
    """Badge text while dragging: what a drop does now and which key switches it (pure)."""
    return tr("Drop %s into %s · %s (%s)") % (source_name, destination_name, tr(DROP_EFFECTS[intent]),
                                              tr(DROP_HINTS[intent]))


def escape_leaves_assembly(in_edit_type, task_open, leave_with_escape=True) -> bool:
    """M7 D-B057-2: Esc in the tree leaves an active assembly as Esc in the view does (stock
    ViewProviderAssembly.keyPressed): only with no task open, and when the LeaveEditWithEscape preference allows."""
    return in_edit_type == "Assembly::AssemblyObject" and not task_open and bool(leave_with_escape)


def _escape_in_tree():  # pragma: no cover - GUI
    """Leave the active assembly on Esc in the tree; True when it did."""
    gui_document = FoamGui.ActiveDocument
    if gui_document is None:
        return False
    obj = next(filter(_in_edit, gui_document.Document.findObjects("Assembly::AssemblyObject")), None)
    leave = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Assembly").GetBool("LeaveEditWithEscape", True)
    if not escape_leaves_assembly(getattr(obj, "TypeId", ""), FoamGui.Control.activeDialog(), leave):
        return False
    gui_document.resetEdit()
    return True


def _install_drop_adapter(page, tree, context, QtCore):  # pragma: no cover - GUI
    """Handle only identified assembly drops; all other native gestures pass through."""
    class DropAdapter(QtCore.QObject):
        def candidate(self, event):
            doc = FoamApp.ActiveDocument
            selected = FoamGui.Selection.getSelection()
            if doc is None or len(selected) != 1:
                return None
            source = selected[0]
            if getattr(source, "Document", None) is not doc:
                return None
            item = tree.itemAt(event.position().toPoint())
            name = item.text(2) if item else ""  # native Gui::TreeWidget internal-name column
            destination = doc.getObject(name) if name else None
            intent = drop_intent(source, destination, event.keyboardModifiers(), QtCore.Qt)
            return (source, destination, intent) if intent else None

        def eventFilter(self, watched, event):
            kind = event.type()
            if kind == QtCore.QEvent.KeyPress:  # M7 D-B057-2: Esc in the tree (keys reach the tree, not its viewport)
                return (event.key() == QtCore.Qt.Key_Escape and not event.modifiers() and _escape_in_tree())
            if kind == QtCore.QEvent.MouseButtonDblClick:  # A5-16: a part occurrence enters Edit in Context
                doc = FoamApp.ActiveDocument
                item = tree.itemAt(event.position().toPoint())
                name = item.text(2) if item else ""
                obj = doc.getObject(name) if doc is not None and name else None
                if double_click_command(obj) is None:
                    return False
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(doc.Name, obj.Name)
                FoamGui.runCommand("FoamCAD_ContextEdit")
                return True
            if kind == QtCore.QEvent.DragMove:
                candidate = self.candidate(event)
                if candidate:
                    source, destination, intent = candidate
                    context.setText(drop_badge(display_name(source), display_name(destination), intent))
                return False
            if kind == QtCore.QEvent.DragLeave:
                context.setText(describe_selection(FoamGui.Selection.getSelection()))
                return False
            if kind != QtCore.QEvent.Drop:
                return False
            candidate = self.candidate(event)
            if candidate is None:
                return False
            source, destination, intent = candidate
            from .commands_assembly import _run, when_done
            owner = parent_assembly(source)
            if intent == "move":
                result = _run("CAD.ASSEMBLY.REPARENT", assembly=owner.Name,
                              target=source.Name, destination=destination.Name,
                              preserve_world=True)
            else:
                operation = ("CAD.ASSEMBLY.DUPLICATE" if intent == "linked"
                             else "CAD.ASSEMBLY.COPY.INDEPENDENT")
                result = _run(operation, assembly=destination.Name,
                              targets=[{"document": identity(source)[0], "object": source.Name}])
            where = display_name(destination)
            if result is None:
                context.setText(tr("Drop refused for {where}").format(where=where))
            else:  # BUG-2421 A4: a routed move/copy is pending; say what happened when it ends
                context.setText(tr("Dropping into %s…") % where)
                when_done(result, lambda ended: context.setText(
                    (tr("Dropped into ") if ended is not None else tr("Drop refused for ")) + where))
            event.acceptProposedAction()
            return True

    adapter = DropAdapter(tree.viewport())
    tree.viewport().installEventFilter(adapter)
    tree.installEventFilter(adapter)
    page._foamcad_assembly_drop_adapter = adapter


def follow_active_document(window, timer, QtWidgets) -> bool:
    """BUG-4597: start *timer* (the selection header refresh) whenever another view becomes active, so the header
    names the active document's selection; switching documents changes no tree row selection."""
    mdi = window.findChild(QtWidgets.QMdiArea) if window is not None else None
    if mdi is None:
        return False

    def restart(*_args):
        try:
            timer.start()
        except RuntimeError:  # the tree page is gone
            pass

    mdi.subWindowActivated.connect(restart)
    return True


def _one_line(label, QtWidgets):  # pragma: no cover - GUI
    """BUG-5175: a line above the tree never grows with its text (the rows under the mouse would move); the whole
    text is in its tooltip."""
    label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)


def install_toolbar(page, layout, tree, QtWidgets):  # pragma: no cover - GUI
    """A keyboard accessible fallback for assembly work, above the native tree."""
    toolbar = QtWidgets.QWidget(page)
    toolbar.setObjectName("FoamCADAssemblyTreeToolbar")
    row = QtWidgets.QHBoxLayout(toolbar)
    row.setContentsMargins(4, 2, 4, 2)
    search = QtWidgets.QLineEdit(toolbar)
    search.setObjectName("FoamCADAssemblyTreeSearch")
    search.setPlaceholderText(tr("Find in tree"))
    search.setAccessibleName("Find in native model tree")
    row.addWidget(search, 1)
    actions = QtWidgets.QToolButton(toolbar)
    actions.setText(tr("Assembly actions"))
    actions.setObjectName("FoamCADAssemblyTreeActions")  # BUG-2958: reachable by the input tools
    actions.setAccessibleName("Assembly actions")
    actions.setPopupMode(QtWidgets.QToolButton.InstantPopup)
    try:
        from .ribbon import arrow_room  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from ribbon import arrow_room  # type: ignore[no-redef]  # noqa: PLC0415
    arrow_room(actions)
    menu = QtWidgets.QMenu(actions)
    for label, command in ASSEMBLY_ACTIONS:
        action = menu.addAction(tr(label))
        action.triggered.connect(lambda _checked=False, name=command: run_action(name, tree))
        action.setData(command)
    menu.setToolTipsVisible(True)
    menu.aboutToShow.connect(lambda m=menu: refresh_action_states(m))  # BUG-2958
    actions.setMenu(menu)
    row.addWidget(actions)
    layout.addWidget(toolbar)
    context = QtWidgets.QLabel(tr("Select an assembly or occurrence"), page)
    context.setObjectName("FoamCADAssemblyTreeContext")
    _one_line(context, QtWidgets)
    context.setAccessibleName("Assembly selection and source identity")
    layout.addWidget(context)
    dof_label = QtWidgets.QLabel(tr("DOF: select an assembly"), page)
    dof_label.setObjectName("FoamCADAssemblyTreeDof")
    _one_line(dof_label, QtWidgets)
    dof_label.setAccessibleName("Assembly degrees of freedom summary")
    layout.addWidget(dof_label)
    _PANELS.append((tree, dof_label))
    try:
        from .commands_assembly import install_activation_observer
        install_activation_observer()
    except Exception:  # noqa: BLE001 - the observer is supplementary
        pass

    def refresh_line():
        selection = FoamGui.Selection.getSelection()
        context.setText(describe_selection(selection, detailed=False))
        context.setToolTip(describe_selection(selection))

    def refresh_context():
        refresh_line()
        refresh_dof()

    def find_next():
        matches = _find_items(tree, QtWidgets, search.text().strip()) if search.text().strip() else []
        if not matches:
            context.setText(tr("No matching tree item") if search.text().strip()
                            else describe_selection(FoamGui.Selection.getSelection()))
            return
        current = tree.currentItem()
        index = matches.index(current) + 1 if current in matches else 0
        item = matches[index % len(matches)]
        tree.setCurrentItem(item)
        tree.scrollToItem(item)

    search.returnPressed.connect(find_next)
    from .assembly_ui import qt
    QtCore, _widgets = qt()
    # D-01: one refresh per burst; a lasso emits this once per picked object.
    pending = QtCore.QTimer(context)
    pending.setSingleShot(True)
    pending.timeout.connect(refresh_context)
    tree.itemSelectionChanged.connect(pending.start)
    # M7 D-B054-10: a hidden/shown row updates the line. Only the line: a DOF refresh here dropped the "Active · "
    # prefix that Activate sets (activating restyles the row, q07_mechanism_gui_check).
    row_changed = QtCore.QTimer(context)
    row_changed.setSingleShot(True)
    row_changed.timeout.connect(refresh_line)
    tree.itemChanged.connect(lambda *_a: row_changed.start())
    follow_active_document(FoamGui.getMainWindow(), pending, QtWidgets)
    _install_drop_adapter(page, tree, context, QtCore)
    refresh_context()
    page._foamcad_assembly_search = search
    page._foamcad_assembly_context = context
    page._foamcad_assembly_dof = dof_label
    page._foamcad_assembly_actions = actions
    return toolbar
