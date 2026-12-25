# SPDX-License-Identifier: LGPL-2.1-or-later
"""A compact human editor for saved agent recipes and native checkpoints."""
import json
from PySide import QtCore, QtWidgets
from foamcad.agent.workflow import WorkflowService, WorkflowConflict
from foamcad.agent.job import JobStep
from foamcad.facade import Quantity
from .workflow_tree import recipe_tree, step_label, step_alias, suppress_refusal
from .native_calls import fit_active as _fit_active
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]


def adopt_branch(facade):
    """ISSUE-28: the GUI and the branch's agent session use the facade the
    panel opened a branch with, so the branch keeps one journal, not two."""
    from . import agent_session
    from .commands import _SESSIONS
    name = facade.document.Name
    if _SESSIONS.get(name) is facade:
        return
    _SESSIONS[name] = facade
    live = agent_session._LIVE.get(name)
    if live is not None and live.facade is not facade:
        agent_session.start_live_agent_session(facade)
    elif live is None:
        agent_session._branch_session(facade)  # publishes it when the setting is on


def show(facade):
    import FoamApp
    import FoamGui
    from foamcad.agent.persistence import save_to_document
    save_to_document(facade)
    # The checkpoint folder is the document's (checkpoint_root), and follows Save / Save As.
    service = WorkflowService(facade, follow_document=True)
    dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
    dialog.setWindowTitle(tr("Model workflow"))
    dialog.resize(650, 480)
    layout = QtWidgets.QVBoxLayout(dialog)
    session_bar = QtWidgets.QLabel(tr("Active Session: {session_id} | Document Revision: {head}").format(
                                       session_id=getattr(facade, 'session_id', 'Live GUI'), head=str(facade.head)))
    # BUG-4643: the theme's own text colour (a fixed #444 vanished on the Dark theme's background)
    session_bar.setStyleSheet("font-size: 11px; padding: 2px;")
    layout.addWidget(session_bar)
    tree = QtWidgets.QTreeWidget()
    tree.setObjectName("FoamCADWorkflowSteps")  # OD-8: the input tools reach the steps (S-B093-1)
    tree.setHeaderLabels([tr("Saved workflow"), tr("Operation")])
    tree.setColumnWidth(0, 260)
    layout.addWidget(tree)
    form_host = QtWidgets.QWidget()
    form = QtWidgets.QFormLayout(form_host)
    layout.addWidget(form_host)
    status = QtWidgets.QLabel(tr("Select a step to edit its dimensions. Earlier recipe versions are retained."))
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QtWidgets.QGridLayout()
    layout.addLayout(buttons)
    editors = {}
    # What the tree shows: (revision, workflow_version). `dirty` holds unsaved
    # form edits; `pending` keeps them across a reload after a save conflict.
    loaded = {"state": None, "dirty": False, "pending": None}

    def live_state():
        return str(service.facade.head), service.store.version

    def refresh():
        if service.facade is not facade:  # Restore, Open bundle or Save opened a branch
            adopt_branch(service.facade)
        choice = selected()
        loaded["state"], loaded["dirty"] = live_state(), False
        recipes = service.store.snapshot()[0]
        tree.blockSignals(True)
        tree.clear()
        session_bar.setText(tr("Active Session: {session_id} | Document Revision: {head}").format(
                                session_id=getattr(facade, 'session_id', 'Live GUI'), head=str(facade.head)))
        history = QtWidgets.QTreeWidgetItem([tr("Recorded model history"), ""])
        tree.addTopLevelItem(history)
        from .history_observer import journal_rows
        for label, detail, entry_status, children in journal_rows(service.facade.journal):
            item = QtWidgets.QTreeWidgetItem([label, detail])
            item.setToolTip(0, "Recorded result: " + entry_status + ". Edit native feature dimensions in the model tree; restore checkpoints to revert.")
            for child_label, child_detail, _, _ in children:
                item.addChild(QtWidgets.QTreeWidgetItem([child_label, child_detail]))
            history.addChild(item)
        fixed_icon = dialog.style().standardIcon(QtWidgets.QStyle.SP_MessageBoxWarning)

        def step_item(name, index, row):
            item = QtWidgets.QTreeWidgetItem([step_label(row), row["command_id"]])
            item.setData(0, QtCore.Qt.UserRole, (name, index))
            if row.get("fixed_reference"):
                item.setIcon(0, fixed_icon)
                item.setText(1, row["command_id"] + " [fixed reference]")
                item.setToolTip(0, "Names a face or edge directly; after an edit, a re-run may pick a different one.")
            if (name, index) == choice:
                reselect.append(item)
            return item

        reselect = []
        for name, recipe, children in recipe_tree(recipes):
            parent = QtWidgets.QTreeWidgetItem([name, tr("{count} steps").format(count=len(recipe['steps']))])
            tree.addTopLevelItem(parent)
            for kind, key, rows in children:
                if kind == "step":
                    parent.addChild(step_item(name, key, rows))
                    continue
                group = QtWidgets.QTreeWidgetItem([key, tr("{count} steps").format(count=len(rows))])
                parent.addChild(group)
                for index, row in rows:
                    group.addChild(step_item(name, index, row))
                group.setExpanded(True)
            parent.setExpanded(True)
        if reselect:
            tree.setCurrentItem(reselect[0])
        tree.blockSignals(False)
        populate()
        if not recipes:
            status.setText(tr("No saved agent recipes yet. Existing native features remain editable in the model "
                              "tree."))

    def selected():
        item = tree.currentItem()
        return item.data(0, QtCore.Qt.UserRole) if item else None

    def populate():
        while form.rowCount():
            form.removeRow(0)
        editors.clear()
        loaded["dirty"] = False
        choice = selected()
        if not choice:
            return
        name, index = choice
        step = JobStep.from_dict(service.recipes[name]["steps"][index])
        pending, loaded["pending"] = loaded["pending"], None
        if pending and pending[0] == choice:
            step.params.update(pending[1])
            loaded["dirty"] = True
        for key, value in step.params.items():
            if isinstance(value, Quantity):
                widget = number_spin_box()
                widget.setRange(-1e12, 1e12)
                widget.setDecimals(8)
                widget.setSuffix(" " + value.unit)
                widget.setValue(value.value)
                editors[key] = lambda w=widget, unit=value.unit: Quantity(w.value(), unit)
            elif isinstance(value, bool):
                widget = QtWidgets.QCheckBox()
                widget.setChecked(value)
                editors[key] = widget.isChecked
            elif isinstance(value, (int, float)):
                widget = QtWidgets.QSpinBox() if isinstance(value, int) else number_spin_box()
                widget.setRange(-1000000, 1000000)
                widget.setValue(value)
                editors[key] = widget.value
            elif isinstance(value, (list, tuple)) and value and all(isinstance(v, Quantity) for v in value):
                widget = QtWidgets.QWidget()
                coordinates = QtWidgets.QHBoxLayout(widget)
                coordinates.setContentsMargins(0, 0, 0, 0)
                components = []
                for item in value:
                    component = number_spin_box()
                    component.setRange(-1e12, 1e12)
                    component.setDecimals(8)
                    component.setSuffix(' ' + item.unit)
                    component.setValue(item.value)
                    coordinates.addWidget(component)
                    components.append((component, item.unit))
                editors[key] = lambda parts=components, container=type(value): container(Quantity(w.value(), unit) for w, unit in parts)
            elif isinstance(value, str):
                widget = QtWidgets.QLineEdit(value)
                editors[key] = widget.text
            else:
                widget = QtWidgets.QLabel(str(value))
                widget.setWordWrap(True)
            for editor in [widget] + widget.findChildren(QtWidgets.QAbstractSpinBox):
                for signal in ("valueChanged", "toggled", "textEdited"):
                    if hasattr(editor, signal):
                        getattr(editor, signal).connect(lambda *_: loaded.__setitem__("dirty", True))
            form.addRow(key.replace("_", " ").capitalize(), widget)

    def action(kind):
        try:
            choice = selected()
            if kind == "example":
                from foamcad.agent.examples import corpus
                examples = corpus()
                label, accepted = QtWidgets.QInputDialog.getItem(dialog, tr("Example workflow"), tr("Model"),
                                                                 list(examples), 0, False)
                if accepted:
                    service.put(label, [s.to_dict() for s in examples[label]], str(service.facade.head))
                    refresh()
                    status.setText(tr("Example loaded. Select a step to edit it, or preview and run."))
                return
            if kind == "export":
                from .options_host import file_dialog  # noqa: PLC0415

                directory = file_dialog("folder", dialog, tr("Choose an empty folder for the portable workflow "
                                                             "bundle"),
                                        key="workflow")
                if directory:
                    result = service.export_bundle(directory)
                    status.setText(tr("Portable model, history and checkpoints exported to {directory}").format(
                                       directory=result["directory"]))
                return
            if kind == "import":
                from .options_host import file_dialog  # noqa: PLC0415

                directory = file_dialog("folder", dialog, tr("Open a portable workflow bundle"), key="workflow")
                if directory:
                    result = service.open_bundle(directory)
                    FoamApp.setActiveDocument(result["document"])
                    _fit_active()
                    refresh()
                    status.setText(tr("Bundle checksums verified; model opened as a separate document."))
                return
            if kind == "checkpoint":
                record = service.checkpoint("Human checkpoint")
                status.setText(tr("Checkpoint saved: {id}").format(id=record["id"]))
                return
            if kind == "restore":
                files = sorted(service.checkpoint_directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
                records = [json.loads(path.read_text(encoding="utf-8")) for path in files]
                labels = [r["label"] + " — " + r["id"] for r in records]
                if not labels:
                    raise ValueError(tr("No checkpoints have been saved yet"))
                label, accepted = QtWidgets.QInputDialog.getItem(dialog, tr("Restore checkpoint"), tr("Checkpoint"),
                                                                 labels, 0, False)
                if accepted:
                    result = service.restore_checkpoint(records[labels.index(label)]["id"])
                    FoamApp.setActiveDocument(result["document"])
                    _fit_active()
                    refresh()
                    status.setText(tr("Checkpoint opened as a separate editable document."))
                return
            if not choice:
                raise ValueError(tr("Select a workflow step first"))
            name, index = choice
            if kind == 'suppress':
                rows = service.recipes[name]['steps']
                refusal = suppress_refusal(rows, step_alias(rows[index], index))
                if refusal:
                    raise ValueError(refusal)
                service.suppress(name, step_alias(rows[index], index), str(service.facade.head))
                FoamApp.setActiveDocument(service.facade.document.Name)
                refresh()
                status.setText(tr('Step suppressed in a new recipe version. Preview before rebuilding.'))
                return
            if kind == "save":
                values = {key: read() for key, read in editors.items()}
                rows = list(service.recipes[name]["steps"])
                step = JobStep.from_dict(rows[index])
                step.params.update(values)
                rows[index] = step.to_dict()
                try:
                    service.edit(name, rows, str(service.facade.head), expected_version=loaded["state"][1])
                except WorkflowConflict:
                    # Keep the unsaved values in the form over the reloaded recipe.
                    loaded["pending"] = (choice, values)
                    refresh()
                    status.setText(tr("Recipe changed, reloaded. Your edits are still in the form; Save changes "
                                      "again to apply them."))
                    return
                FoamApp.setActiveDocument(service.facade.document.Name)
                refresh()
                status.setText(tr("Recipe changes saved. Completed workflows rebuild in a separate branch; "
                                  "preview before running."))
            else:
                present = service.existing_bodies(name) if kind == "run" else []
                if present:  # OD-8 (D-B093-1): a second set of bodies is added beside the ones the model holds
                    from foamcad.agent.workflow import second_set_warning  # noqa: PLC0415
                    Box = QtWidgets.QMessageBox
                    if Box.question(dialog, tr("Run recipe"), second_set_warning(present) + "\n\n" + tr("Run anyway?"),
                                    Box.Yes | Box.No, Box.No) != Box.Yes:
                        status.setText(tr("Not run: the model is unchanged."))
                        return
                from .history_observer import suspend_all
                with suspend_all():
                    result = service.run(name, str(service.facade.head), preview=kind == "preview")
                actual = result.get("result", result)
                status.setText(tr("Completed") if actual["ok"] else tr("Stopped: {message}").format(
                                                                    message=next(
                    (s["message"] for s in actual["steps"] if not s["committed"] and s["status"] != "skipped"),
                    actual["steps"][-1]["message"])))
                _fit_active()
        except Exception as exc:
            status.setText(str(exc))

    for index, (label, kind) in enumerate((("Example…", "example"), ("Save changes", "save"), ("Preview", "preview"), ("Run", "run"), ("Checkpoint", "checkpoint"), ("Restore…", "restore"), ("Export…", "export"), ("Open bundle…", "import"), ('Suppress step', 'suppress'))):
        button = QtWidgets.QPushButton(label)
        button.setObjectName("FoamCADWorkflow_" + kind)  # OD-8: the input tools reach the buttons (S-B093-1)
        button.clicked.connect(lambda checked=False, mode=kind: action(mode))
        buttons.addWidget(button, index // 4, index % 4)
    tree.itemSelectionChanged.connect(populate)

    def poll():
        # Reads only the revision and workflow_version. Agent calls also run on
        # this (GUI) thread, so a poll never overlaps one.
        try:
            service.facade.document.Name
        except Exception:  # the document was closed
            timer.stop()
            return
        if live_state() == loaded["state"]:
            return
        if loaded["dirty"]:
            status.setText(tr("Recipe changed by agent; not reloaded while you have unsaved edits."))
        else:
            refresh()

    timer = QtCore.QTimer(dialog)
    timer.setInterval(500)
    timer.timeout.connect(poll)
    dialog.finished.connect(timer.stop)
    refresh()
    timer.start()
    dialog.show()
    dialog._workflow_service = service
    dialog._workflow_timer = timer
    return dialog
