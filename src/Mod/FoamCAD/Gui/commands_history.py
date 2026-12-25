# SPDX-License-Identifier: LGPL-2.1-or-later
"""Rollback bar, suppress / unsuppress and repair of a failed feature (PM-1/2/3, Q04).

Every command here is a facade call (CAD.HISTORY.ROLLBACK, CAD.FEATURE.SUPPRESS, CAD.FEATURE.EDIT); one command
is one undo step. They are offered in the native model tree's right-click menu and in the Feature Browser dock,
and the ribbon's Model Workflow menu. The wording of the states comes from `tree_state`.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from .commands_display import _DisplayCommand, _invoke, _invoke_then, selected_objects
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from commands_display import _DisplayCommand, _invoke, _invoke_then, selected_objects  # type: ignore[no-redef]
try:
    from .commands import pending, when_done
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from commands import pending, when_done  # type: ignore[no-redef]
try:
    from .statusbar import user_error, user_message, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_message, user_warning  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from .number_box import ask_number
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    from number_box import ask_number  # type: ignore[no-redef]


def _model():
    from .commands import session  # noqa: PLC0415

    return session(FoamApp.ActiveDocument).feature_tree()


def _selected_feature():
    """The single selected feature's name, or None (a sub-element pick resolves to its object)."""
    objects = selected_objects()
    return objects[0].Name if len(objects) == 1 else None


def no_feature_reason(tool: str, count: int) -> str:
    """BUG-3479 (W7-X17): why a one-feature command refuses *count* selected objects (pure); it was silent."""
    head = "[FoamCAD] %s: " % tr(tool)
    if count:
        return head + tr("{count} objects are selected; select one feature").format(count=count) + "\n"
    return head + tr("nothing is selected; select the feature in the tree or the view first") + "\n"


_PREFERENCES = "User parameter:BaseApp/Preferences/Mod/FoamCAD"


def get_on_failure() -> str:
    """The user's choice for a rebuild failure after a history command: 'mark' (default) or 'refuse'."""
    value = FoamApp.ParamGet(_PREFERENCES).GetString("HistoryOnFailure", "mark")
    return value if value in ("mark", "refuse") else "mark"


def set_on_failure(value: str) -> None:
    if value in ("mark", "refuse"):
        FoamApp.ParamGet(_PREFERENCES).SetString("HistoryOnFailure", value)


def get_dependents() -> str:
    """What Suppress does with the features built from the suppressed one: 'suppress' (default) or 'refuse'."""
    value = FoamApp.ParamGet(_PREFERENCES).GetString("HistoryDependents", "suppress")
    return value if value in ("suppress", "refuse") else "suppress"


def set_dependents(value: str) -> None:
    if value in ("suppress", "refuse"):
        FoamApp.ParamGet(_PREFERENCES).SetString("HistoryDependents", value)


def _invoke_report(command_id: str, done: str, **params):
    """Run a history command through the scheduler and report its outcome when it commits (PLAN-019 P3)."""
    return _invoke_then(command_id, lambda result: _report(result, done), **params)


def _report(result, done: str) -> None:
    if result is None:
        return
    if not result.succeeded:
        return  # the facade has already reported why
    # BUG-3065: `commands.invoke` has already echoed the facade's warnings once; only the outcome is added here
    user_message(f"[FoamCAD] {done}\n")


def rollback_held(result) -> bool:
    """Whether a committed CAD.HISTORY.ROLLBACK put any feature behind the bar (a Body bar always shows)."""
    for artifact in getattr(result, "artifacts", ()) or ():
        if artifact.kind == "rollback":
            payload = artifact.payload or {}
            return bool(payload.get("held")) or bool(payload.get("body"))
    return True


def is_suppressed(obj) -> bool:
    """Whether `obj` is suppressed by the user or with a parent (a Body feature's native flag, else its hold)."""
    from foamcad.cad import history  # noqa: PLC0415

    if obj is None:
        return False
    return bool(getattr(obj, "Suppressed", False)) or any(r.get("kind") == history.SUPPRESS
                                                          for r in history.reasons(obj))


class _HistoryCommand(_DisplayCommand):
    """A tree command acting on exactly one selected feature."""

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None and _selected_feature() is not None


class RollbackTo(_HistoryCommand):
    menu_text = "Roll back to here"
    tool_tip = ("Put the rollback bar after the selected feature: features after it are not computed, and "
                "new features are inserted at the bar")
    icon_key = "cmd_rollback"
    operation_id = "CAD.HISTORY.ROLLBACK"

    def Activated(self):  # noqa: N802 - FoamCAD API
        name = _selected_feature()
        if name:
            done = tr("rolled back to {name}").format(name=name)

            def report(result):
                # BUG-3333 (W7-X7): with nothing behind the bar the facade's warning says so; "rolled back" would
                # cover it in the status bar
                if result is not None and result.succeeded and not rollback_held(result):
                    return
                _report(result, done)

            _invoke_then("CAD.HISTORY.ROLLBACK", report, to=name, on_failure=get_on_failure())


class RollForward(_DisplayCommand):
    menu_text = "Roll forward"
    tool_tip = "Move the rollback bar to the end so every feature is computed again"
    icon_key = "cmd_rollforward"
    operation_id = "CAD.HISTORY.ROLLBACK"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        # BUG-750: the ribbon polls IsActive; the whole feature tree (every parameter, every volume) was read
        # per poll just for the bar.
        from foamcad.cad import history  # noqa: PLC0415

        return FoamApp.ActiveDocument is not None and bool(history.bar(FoamApp.ActiveDocument))

    def Activated(self):  # noqa: N802 - FoamCAD API
        _invoke_report("CAD.HISTORY.ROLLBACK", tr("rolled forward"), roll_forward=True, on_failure=get_on_failure())


class SuppressFeature(_HistoryCommand):
    menu_text = "Suppress Feature"
    tool_tip = ("Suppress the selected feature and every feature built from it; the dependents are reported "
                "and Unsuppress restores them")
    icon_key = "cmd_suppress_feature"
    operation_id = "CAD.FEATURE.SUPPRESS"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None  # BUG-3479: runs with no feature selected, to say what it needs

    def Activated(self):  # noqa: N802 - FoamCAD API
        name = _selected_feature()
        if not name:
            user_error(no_feature_reason(self.menu_text, len(selected_objects())))  # BUG-3479: not silent
        if name:
            _invoke_report("CAD.FEATURE.SUPPRESS", tr("suppressed {name}").format(
                                                       name=name), object=name, suppressed=True,
                           dependents=get_dependents(), on_failure=get_on_failure())


class UnsuppressFeature(_HistoryCommand):
    menu_text = "Unsuppress Feature"
    tool_tip = "Restore the selected suppressed feature and the features that were suppressed with it"
    icon_key = "cmd_unsuppress_feature"
    operation_id = "CAD.FEATURE.SUPPRESS"

    def Activated(self):  # noqa: N802 - FoamCAD API
        name = _selected_feature()
        if name and not is_suppressed(FoamApp.ActiveDocument.getObject(name)):
            # BUG-2833: a feature that is not suppressed is not "unsuppressed": say so once and commit nothing
            # (the facade's no-op commit printed "done", "nothing to restore" and "unsuppressed" together).
            user_warning(tr("[FoamCAD] Unsuppress: {name} is not suppressed; nothing to restore\n").format(name=name))
        elif name:
            _invoke_report("CAD.FEATURE.SUPPRESS", tr("unsuppressed {name}").format(
                                                       name=name), object=name, suppressed=False,
                           on_failure=get_on_failure())


class FixFeature(_HistoryCommand):
    menu_text = "Fix Feature..."
    tool_tip = ("Repair a feature in an error state: edit the failing parameter or reattach its reference. "
                "Everything behind it recomputes together")
    icon_key = "tree_error"
    operation_id = "CAD.FEATURE.EDIT"

    def Activated(self):  # noqa: N802 - FoamCAD API
        name = _selected_feature()
        if name:
            fix_feature(None, name)


def fix_outcome(result, name: str):
    """What Fix Feature says after CAD.FEATURE.EDIT committed: ``(text or None, is_warning)``.

    23A A4-structure2: every outcome read "<name> edited", also a retry that changed nothing. The words follow the
    command's ``feature_edit`` artifact; when nothing changed the facade's own warning already says so and why.
    """
    if result is None or not result.succeeded:
        return None, False
    payload = next((a.payload for a in result.artifacts if a.kind == "feature_edit"), {}) or {}
    if payload.get("repaired"):
        return tr("{name} repaired: it rebuilds again").format(name=name), False
    if payload.get("errors"):
        return tr("{name} edited, but it still fails to rebuild").format(name=name), True
    if payload.get("change"):
        return tr("{name} edited").format(name=name), False
    return None, False


def _report_fix(result, name: str) -> None:
    if result is None or not result.succeeded:
        return  # the facade has already reported why, and `commands.invoke` echoed its warnings (BUG-3065)
    text, warn = fix_outcome(result, name)
    if text:
        (user_warning if warn else user_message)(f"[FoamCAD] {text}\n")


def _ask(parent, name: str, title: str, text: str, items=None, value=None):  # pragma: no cover - GUI
    """A modal dialog named ``name`` (its input ``name + '_value'``), so the MCP input tools can answer it.

    Returns ``(answer, accepted)``: the chosen item of ``items``, or the number when ``value`` is given.
    """
    from PySide import QtGui  # noqa: PLC0415

    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    parent = parent if parent is not None else FoamGui.getMainWindow()
    if items is None:
        answer, accepted = ask_number(parent, title, text, value, name)
        return answer, accepted and not document_left(before)
    dialog = QtGui.QInputDialog(parent)
    dialog.setObjectName(name)
    dialog.setWindowTitle(title)
    dialog.setLabelText(text)
    dialog.setComboBoxItems(list(items))
    dialog.setComboBoxEditable(False)
    for child in dialog.findChildren(QtGui.QComboBox):
        child.setObjectName(name + "_value")
    accepted = bool(dialog.exec()) and not document_left(before)
    answer = dialog.textValue()
    dialog.deleteLater()
    return answer, accepted


def fix_feature(parent, name: str, invoke=None) -> bool:  # pragma: no cover - requires a GUI session
    """The repair dialog: pick the parameter (or a reference) to change, then run CAD.FEATURE.EDIT."""
    from foamcad.cad.browser import blend_sizes  # noqa: PLC0415
    from foamcad.facade import Quantity  # noqa: PLC0415

    # PLAN-019 P3: the real path reports in `then`, when the scheduler commits; an injected `invoke` (a check)
    # returns its result at once and is reported below.
    reports_itself = invoke is None
    if reports_itself:
        def invoke(command_id, **params):
            return _invoke_then(command_id, lambda result: _report_fix(result, name), **params)
    model = _model()
    node = model.get(name)
    if node is None:
        return False
    obj = FoamApp.ActiveDocument.getObject(name)
    from .tree_state import repairable_parameters  # noqa: PLC0415

    choices = {}
    sizes = dict(blend_sizes(obj))
    for size_name, size in sizes.items():
        choices[f"{size_name}  (now {size:g} mm)"] = (size_name, "mm", size)
    for parameter in repairable_parameters(node):
        if parameter.name in sizes:
            continue
        unit = "deg" if "Angle" in parameter.name else "mm"  # i18n-ok: unit
        try:
            now = float(parameter.value)
        except (TypeError, ValueError):
            continue
        choices[f"{parameter.name}  (now {now:g} {unit})"] = (parameter.name, unit, now)
    attach = "Reattach a reference..."
    retry = "Retry without changes"
    try:
        from . import feature_edit  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import feature_edit  # type: ignore[no-redef]
    panel = "Edit in its options panel..." if feature_edit.editor_of(obj) else None
    labels = [*([panel] if panel else []), *choices, attach, retry]
    if node.state in ("error", "blocked"):
        text = "%s: %s" % (node.label, node.state_reason or node.error or tr("failed"))
    else:  # 23A A4-structure2: a healthy feature was shown as "failed"
        text = tr("{label} rebuilds without an error; you can still change a value or a reference").format(
            label=node.label)
    if node.state_cause:
        text += tr("\nCaused by: {cause}").format(cause=node.state_cause)
    label, accepted = _ask(parent, "FoamCADFixFeature", tr("Fix feature"),
                           tr("{text}\nWhat do you change?").format(text=text), items=labels)
    if not accepted:
        return False
    if label == panel:  # BUG-1073: the feature's own panel; it commits (one undo step) when the user is done
        return feature_edit.open_feature_edit(obj) is not None
    if label == retry:
        result = invoke("CAD.FEATURE.EDIT", object=name, on_failure=get_on_failure())
    elif label == attach:
        links = sorted({p for p in (obj.PropertiesList if obj is not None else ())
                        if obj.getTypeIdOfProperty(p) in ("App::PropertyLink", "App::PropertyLinkSub")
                        and p != "EdgeLinks"})
        if not links:
            user_warning(tr("[FoamCAD] {name} has no single reference to reattach\n").format(name=name))
            return False
        prop, accepted = _ask(parent, "FoamCADFixFeatureReference", tr("Reattach"), tr("Reference"), items=links)
        if not accepted:
            return False
        others = [o.Label + " [" + o.Name + "]" for o in FoamApp.ActiveDocument.Objects
                  if o.Name != name and hasattr(o, "Shape")]
        target, accepted = _ask(parent, "FoamCADFixFeatureTarget", tr("Reattach"),
                                tr("{prop} should point at").format(prop=prop), items=others)
        if not accepted:
            return False
        result = invoke("CAD.FEATURE.EDIT", object=name, reattach_property=prop,
                        reattach_to=target.rsplit("[", 1)[1].rstrip("]"), on_failure=get_on_failure())
    else:
        prop, unit, now = choices[label]
        value, accepted = _ask(parent, "FoamCADFixFeatureValue", tr("Fix feature"), f"{prop} ({unit})", value=now)
        if not accepted:
            return False
        result = invoke("CAD.FEATURE.EDIT", object=name, property=prop, value=Quantity(float(value), unit),
                        on_failure=get_on_failure())
    if reports_itself:
        return True
    when_done(result, lambda final: _report_fix(final, name))  # 2D.2: when its worker ends
    if pending(result):
        return True
    return bool(result is not None and result.succeeded)


class RollbackBefore(_HistoryCommand):
    menu_text = "Roll back to before here"
    tool_tip = ("Put the rollback bar before the selected feature: it and everything after it are not computed, "
                "and the feature it was built on is the tip")
    icon_key = "cmd_rollback"
    operation_id = "CAD.HISTORY.ROLLBACK"

    def Activated(self):  # noqa: N802 - FoamCAD API
        name = _selected_feature()
        if name:
            _invoke_report("CAD.HISTORY.ROLLBACK", tr("rolled back to before {name}").format(
                                                       name=name), to=name, position="before",
                           on_failure=get_on_failure())


class InsertAtBar(_DisplayCommand):
    menu_text = "Insert Feature Here..."
    tool_tip = ("Run a modelling operation at the rollback bar (or after the selected feature) and rebuild what "
                "followed on top of it (CAD.HISTORY.INSERT)")
    icon_key = "cmd_insert_at_bar"
    operation_id = "CAD.HISTORY.INSERT"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self):  # noqa: N802 - FoamCAD API
        insert_feature(None)


def insert_params(text: str, operation: str = "", after: str = "") -> dict:
    """The Insert dialog's Parameters line as the operation's parameters (23A A-L1L6-004).

    Takes ``key=value`` pieces (``edges=[5], distance=1 mm``) or a JSON object as MCP sends it
    (``{"edges": [5], "distance": "1 mm"}``, a ``{"$type": "quantity", ...}`` value too; a text value such as
    ``"1 mm"`` reads as in key=value). With ``operation``, the parameters are also checked against its contract
    (``after`` stands in for the ``base`` the insert fills), so a wrong key or value is refused here, with the
    reason, before anything runs. Raises ValueError with that reason."""
    import json  # noqa: PLC0415

    from foamcad.facade import params as params_contract  # noqa: PLC0415

    try:
        from . import tree_state  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import tree_state  # type: ignore[no-redef]

    text = (text or "").strip()
    if text[:1] in ("{", "["):
        from foamcad.agent.codec import decode  # noqa: PLC0415

        try:
            raw = json.loads(text)
        except ValueError as exc:
            raise ValueError(tr("the parameters are not valid JSON ({error})").format(error=exc)) from None
        if not isinstance(raw, dict):
            raise ValueError(tr("JSON parameters must be an object, e.g. {example}").format(
                example='{"edges": [5], "distance": "1 mm"}'))  # i18n-ok: JSON parameter syntax
        inner = {str(k): tree_state.parse_value(v) if isinstance(v, str) else decode(v) for k, v in raw.items()}
    else:
        inner = tree_state.parse_insert_params(text)
    if operation:
        try:
            params_contract.check(operation, dict(inner, base=after or "base"))
        except ValueError as exc:
            raise ValueError(kernel_words(exc)) from None
    return inner


def insert_feature(parent, invoke=None) -> bool:  # pragma: no cover - requires a GUI session
    """The Insert dialog: pick the operation, where to insert it, its parameters and the failure behaviour."""
    from PySide import QtGui  # noqa: PLC0415

    from foamcad.cad import history  # noqa: PLC0415
    from foamcad.facade import params as params_contract  # noqa: PLC0415
    from foamcad.facade.batch import admitted  # noqa: PLC0415
    from foamcad.facade.param_spec import SPEC  # noqa: PLC0415

    from . import tree_state  # noqa: PLC0415
    from .commands import session  # noqa: PLC0415

    reports_itself = invoke is None  # PLAN-019 P3: see fix_feature
    invoke = invoke or _invoke
    doc = FoamApp.ActiveDocument
    facade = session(doc)
    operations = tree_state.insertable_operations(params_contract.DECLARED, facade._handlers, admitted())
    features = [o.Name for o in doc.Objects if "Shape" in o.PropertiesList and not history._is_structural(o)
                and not history._is_profile(o)]
    anchor = history.insert_anchor(doc, history.bar(doc))
    selected = _selected_feature()
    if not operations or not features:
        user_warning(tr("[FoamCAD] nothing to insert after: the document has no model feature\n"))
        return False

    dialog = QtGui.QDialog(parent or FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADInsertAtBar")
    dialog.setWindowTitle(tr("Insert feature"))
    form = QtGui.QFormLayout(dialog)
    operation = QtGui.QComboBox(dialog)
    operation.setObjectName("FoamCADInsert_operation")
    operation.addItems(operations)
    if "CAD.CHAMFER" in operations:
        operation.setCurrentText("CAD.CHAMFER")
    after = QtGui.QComboBox(dialog)
    after.setObjectName("FoamCADInsert_after")
    after.addItems(features)
    start = anchor if anchor in features else selected if selected in features else features[-1]
    after.setCurrentText(start)
    after.setToolTip(tr("The new feature is built on this one; features that were built on it are rebuilt on the "
                     "new feature. Default: the rollback bar's feature."))
    params = QtGui.QLineEdit(dialog)
    params.setObjectName("FoamCADInsert_params")
    help_text = QtGui.QLabel("", dialog)
    help_text.setObjectName("FoamCADInsert_help")
    help_text.setWordWrap(True)
    on_failure = QtGui.QComboBox(dialog)
    on_failure.setObjectName("FoamCADInsert_on_failure")
    for value, label in tree_state.ON_FAILURE_CHOICES:
        on_failure.addItem(tr(label), value)
    on_failure.setCurrentIndex(max(0, on_failure.findData(get_on_failure())))
    on_failure.setToolTip(tr(tree_state.ON_FAILURE_TIP))

    def describe(*_):
        spec = SPEC.get(operation.currentText(), {})
        needed = [k for k, p in spec.items() if p.required and k != "base"]
        params.setPlaceholderText(", ".join(f"{k}=..." for k in needed) or "name=...")  # i18n-ok: parameter syntax
        picked = _selected_edges(doc, after.currentText())
        if picked and "edges" in spec and not params.isModified():
            params.setText("edges=%s" % picked)  # i18n-ok: editable parameter value
        help_text.setText(tr("Required: %s. Optional: %s.") % (
            ", ".join(needed) or tr("none"),
            ", ".join(sorted(k for k in spec if k not in needed and k != "base")[:12]) or tr("none")))

    operation.currentIndexChanged.connect(describe)
    after.currentIndexChanged.connect(describe)
    describe()
    form.addRow(tr("Operation"), operation)
    form.addRow(tr("Insert after"), after)
    form.addRow(tr("Parameters"), params)
    form.addRow("", help_text)
    form.addRow(tr("If a feature cannot rebuild"), on_failure)
    problem = QtGui.QLabel("", dialog)
    problem.setObjectName("FoamCADInsert_reason")
    problem.setWordWrap(True)
    problem.setStyleSheet("color: #c0392b")
    problem.hide()
    form.insertRow(3, "", problem)
    buttons = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel, parent=dialog)
    parsed = {}

    def accept():
        # 23A A-L1L6-004: refuse a bad line here, with the reason beside it; the dialog and the typed text stay.
        try:
            parsed["inner"] = insert_params(params.text(), operation.currentText(), after.currentText())
        except ValueError as exc:
            problem.setText(kernel_words(exc))
            problem.show()
            dialog.adjustSize()  # the reason gets its full height, not clipped by the help line
            params.setFocus()
            return
        dialog.accept()

    params.textEdited.connect(lambda *_: problem.hide())
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    if not dialog.exec() or document_left(before):
        return False
    inner = parsed["inner"]
    set_on_failure(on_failure.currentData())
    done = tr("inserted {operation} after {after}").format(
               operation=operation.currentText(), after=after.currentText())
    if reports_itself:
        _invoke_report("CAD.HISTORY.INSERT", done, operation=operation.currentText(), after=after.currentText(),
                       params=inner, on_failure=on_failure.currentData())
        return True
    result = invoke("CAD.HISTORY.INSERT", operation=operation.currentText(), after=after.currentText(),
                    params=inner, on_failure=on_failure.currentData())
    when_done(result, lambda final: _report(final, done))   # 2D.2: when its worker ends
    if pending(result):
        return True
    return bool(result is not None and result.succeeded)


def _selected_edges(doc, base: str) -> list:
    """1-based indices of the edges of ``base`` picked in the 3D view."""
    found = []
    for entry in FoamGui.Selection.getSelectionEx(doc.Name):
        if entry.Object is not None and entry.Object.Name == base:
            found.extend(int(name[4:]) for name in entry.SubElementNames
                         if name.startswith("Edge") and name[4:].isdigit())
    return sorted(set(found))


class _EditOrderCommand(_DisplayCommand):
    """Move the selected direct edit (DIRECT.STACK.REORDER, PM-3) or PartDesign Body feature
    (CAD.FEATURE.REORDER, R1-m75) one place in its stack."""

    direction = ""
    operation_id = "DIRECT.STACK.REORDER"

    def _kind(self):
        name = _selected_feature()
        if name is None or FoamApp.ActiveDocument is None:
            return None, None
        obj = FoamApp.ActiveDocument.getObject(name)
        from foamcad.direct import is_direct_edit  # noqa: PLC0415

        if is_direct_edit(obj):
            return name, "edit"  # i18n-ok: feature kind
        from foamcad.cad.history import is_body_feature  # noqa: PLC0415

        return (name, "feature") if is_body_feature(obj) else (name, None)  # i18n-ok: feature kind

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return self._kind()[1] is not None

    def Activated(self):  # noqa: N802 - FoamCAD API
        name, kind = self._kind()
        if kind == "edit":
            _invoke_report("DIRECT.STACK.REORDER",
                           (tr("moved {name} earlier in the edit stack") if self.direction == "down"
                            else tr("moved {name} later in the edit stack")).format(name=name),
                           target=name, direction=self.direction)
        elif kind == "feature":
            way = "earlier" if self.direction == "down" else "later"
            done = (tr("moved {name} earlier in its Body") if way == "earlier"
                    else tr("moved {name} later in its Body")).format(name=name)
            _invoke_report("CAD.FEATURE.REORDER", done, feature=name, direction=way)


class MoveEditEarlier(_EditOrderCommand):
    menu_text = "Move Edit Earlier"
    tool_tip = ("Move the selected direct edit or Body feature one place earlier. Refused, with the reason, when "
                "two direct edits depend on each other or a feature could no longer rebuild")
    icon_key = "cmd_edit_earlier"
    direction = "down"


class MoveEditLater(_EditOrderCommand):
    menu_text = "Move Edit Later"
    tool_tip = ("Move the selected direct edit or Body feature one place later. Refused, with the reason, when "
                "two direct edits depend on each other or a feature could no longer rebuild")
    icon_key = "cmd_edit_later"
    direction = "up"


def build_rename_dialog(obj):  # pragma: no cover - needs a GUI session
    """Label + comment dialog for one object. Returns ``(dialog, read)``; ``read()`` gives only what changed."""
    from PySide import QtGui  # noqa: PLC0415

    dialog = QtGui.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADRename_dialog")
    dialog.setWindowTitle(tr("Rename / comment"))
    layout = QtGui.QVBoxLayout(dialog)
    form = QtGui.QFormLayout()
    layout.addLayout(form)
    label = QtGui.QLineEdit(obj.Label, dialog)
    label.setObjectName("FoamCADRename_label")
    form.addRow(tr("Name"), label)
    comment = QtGui.QPlainTextEdit(obj.Label2, dialog)
    comment.setObjectName("FoamCADRename_comment")
    comment.setMaximumHeight(80)
    comment.setToolTip(tr("Shown as the tooltip of the tree entry"))
    form.addRow(tr("Comment"), comment)
    box = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel, dialog)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)

    def read():
        out = {}
        if label.text().strip() and label.text().strip() != obj.Label:
            out["label"] = label.text().strip()
        if comment.toPlainText() != obj.Label2:
            out["comment"] = comment.toPlainText()
        return out

    dialog._foamcad_fields = {"label": label, "comment": comment, "ok": box.button(QtGui.QDialogButtonBox.Ok)}
    return dialog, read


class RenameObject(_HistoryCommand):
    menu_text = "Rename / Comment..."
    tool_tip = ("Rename the selected object and give it a comment (shown in the tree tooltip). One undo step; "
                "labels stay unique")
    icon_key = "properties"
    operation_id = "CAD.OBJECT.RENAME"

    def Activated(self):  # noqa: N802 - FoamCAD API
        name = _selected_feature()
        if not name:
            return
        dialog, read = build_rename_dialog(FoamApp.ActiveDocument.getObject(name))
        from .options_host import document_left  # noqa: PLC0415

        before = FoamApp.ActiveDocument  # BUG-5047
        if not dialog.exec() or document_left(before):
            return
        params = read()
        if params:
            _invoke_report("CAD.OBJECT.RENAME", tr("renamed {name}").format(name=name), object=name, **params)


#: Native tree context menu: the history commands sit with the other model commands.
_ENTRIES = ("FoamCAD_RollbackTo", "FoamCAD_RollbackBefore", "FoamCAD_RollForward", "FoamCAD_InsertAtBar",
            "FoamCAD_SuppressFeature", "FoamCAD_UnsuppressFeature", "FoamCAD_FixFeature",
            "FoamCAD_MoveEditEarlier", "FoamCAD_MoveEditLater", "FoamCAD_RenameObject")


class _HistoryTreeMenu:
    def modifyContextMenu(self, recipient):  # noqa: N802 - FoamCAD API
        if recipient != "Tree":
            return []
        # commands_display._TreeMenu returns these among its own rows, before it replaces Std_Cut with
        # FoamCAD_CutToClipboard: manipulators run in no fixed order, so a manipulator of its own anchored on the
        # replacement lost them in some sessions (BUG-2955 r2).
        return [{"insert": name, "menuItem": "Std_Cut"} for name in _ENTRIES]


_TREE_MENU = [None]


def install_history_menu():
    """The rows are installed by commands_display.install_tree_menu (see `_HistoryTreeMenu`)."""
    if _TREE_MENU[0] is None:
        _TREE_MENU[0] = _HistoryTreeMenu()
    return _TREE_MENU[0]


COMMANDS = {
    "FoamCAD_RollbackTo": RollbackTo,
    "FoamCAD_RollbackBefore": RollbackBefore,
    "FoamCAD_InsertAtBar": InsertAtBar,
    "FoamCAD_MoveEditEarlier": MoveEditEarlier,
    "FoamCAD_MoveEditLater": MoveEditLater,
    "FoamCAD_RollForward": RollForward,
    "FoamCAD_SuppressFeature": SuppressFeature,
    "FoamCAD_UnsuppressFeature": UnsuppressFeature,
    "FoamCAD_FixFeature": FixFeature,
    "FoamCAD_RenameObject": RenameObject,
}

try:  # registers the parametric solid features' double-click panel (BUG-1073)
    from . import feature_edit as _feature_edit  # noqa: F401
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    try:
        import feature_edit as _feature_edit  # type: ignore[no-redef]  # noqa: F401
    except Exception:  # noqa: BLE001 - headless without FoamGui
        pass
except Exception:  # noqa: BLE001 - headless without FoamGui
    pass
