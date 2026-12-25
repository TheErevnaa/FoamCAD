# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-2: the Repair tab's Check dock -- findings with Fix, Fix all, and the export scorecard.

A panel renders and interacts; it never decides.  The findings and the scorecard come from
PREP.ANALYZE (`diagnosis`, `export_scorecard` artifacts); every fix leaves through
`commands.invoke("PREP.FIX", ...)`, with one finding id (the row's Fix) or none (Fix all).  The
verdict is geometry readiness for export; FoamCAD does not mesh and the dock says so.
"""

from __future__ import annotations

import FoamApp
import FoamGui

from foamcad.facade import Quantity
from foamcad.prep import checkfix

try:
    from .commands import invoke
    from .commands_document import artifact
    from .family_async import call
    from .panel import _dock, _qt, follow_document
    from . import surface_keys_params as kp  # BUG-2777: PREP.ANALYZE's other keys (Advanced)
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from commands import invoke  # type: ignore[no-redef]
    from family_async import call  # type: ignore[no-redef]
    from commands_document import artifact  # type: ignore[no-redef]
    from panel import _dock, _qt, follow_document  # type: ignore[no-redef]
    import surface_keys_params as kp  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]

DOCK_NAME = "FoamCADRepairCheck"
#: D-B048-4: the Fix button is the first column, so it is in view at the dock's default width.
FINDING_COLUMNS = ("", "Severity", "Finding", "What it means")
SCORE_MARK = {"pass": "OK", "info": "OK", "warn": "Check", "fail": "Fix"}
SEVERITY_ORDER = {"blocking_error": 0, "warning": 1, "recommendation": 2, "information": 3}
#: The severity filter's choices: label -> `checkfix.filter_severity` level.
SEVERITY_FILTERS = (("All findings", "all"), ("Blocking errors", "blocking_error"),
                    ("Warnings and worse", "warning"), ("Recommendations and worse", "recommendation"))


def finding_rows(payload: dict) -> list[dict]:
    """The findings of a diagnosis payload as table rows, worst first, each saying if Fix applies."""
    rows = []
    for f in (payload or {}).get("findings", []):
        rows.append({
            "id": f["id"], "severity": f.get("severity", ""), "text": f.get("explanation", ""),
            "action": f.get("suggested_action", ""), "fixable": f["id"] in checkfix.FIX_STAGE,
            "stage": checkfix.FIX_STAGE.get(f["id"], ""),
            "targets": checkfix.zoom_target(f), "point": checkfix.zoom_point(f),
        })
    rows.sort(key=lambda r: (SEVERITY_ORDER.get(r["severity"], 9), r["id"]))
    return rows


def finding_instances(rows: list[dict], excluded=()) -> list[dict]:
    """A2-08: one entry per problem: each sub-element a finding names is its own instance.

    A finding without sub-elements is one instance (its witness point, or the whole body). ``excluded``
    holds (finding id, element) pairs the user set aside; they are left out of stepping and counts."""
    out = []
    skip = set(excluded or ())
    for index, row in enumerate(rows):
        for element in (row["targets"] or [None]):
            if (row["id"], element) in skip:
                continue
            out.append({"row": index, "id": row["id"], "element": element, "point": row["point"],
                        "fixable": row["fixable"]})
    return out


def instance_text(position: int, instances: list[dict]) -> str:
    """"Problem 3 of 12: FREE_EDGES Edge7" for the stepping label; "No problems" when there are none."""
    if not instances:
        return tr("No problems")
    if position < 0 or position >= len(instances):
        return tr("%d problem(s): use Next to visit them") % len(instances)
    item = instances[position]
    return tr("Problem %d of %d: %s %s") % (position + 1, len(instances), item["id"],
                                           item["element"] or tr("(whole body)"))


def step(position: int, count: int, delta: int) -> int:
    """The next / previous instance index, wrapping; -1 when there is nothing to visit."""
    if count <= 0:
        return -1
    if position < 0:
        return 0 if delta > 0 else count - 1
    return (position + delta) % count


def fixed_text(before: int, after: int) -> str:
    """"5 of 12 problems fixed (7 left)" after a fix, from the instance counts either side."""
    fixed = max(0, before - after)
    return tr("%d of %d problem(s) fixed (%d left)") % (fixed, before, after)


def _instance_ref(finding, element) -> dict:
    return {"finding": finding} if element is None else {"finding": finding, "element": element}


def fix_request(item=None, excluded=()) -> dict:
    """A2-08: the PREP.FIX instance parameters: ``instances`` for Fix this one (``item``, a Check instance),
    ``exclude`` for Fix all with problems set aside; {} is the whole Fix all."""
    if item is not None:
        return {"instances": [_instance_ref(item["id"], item["element"])]}
    if excluded:
        return {"exclude": [_instance_ref(f, e) for f, e in sorted(excluded, key=lambda fe: (fe[0], fe[1] or ""))]}
    return {}


def refusal_text(result) -> str:
    """A PREP.FIX refusal as the panel says it: an instance fix the stage cannot limit acts on the whole body."""
    if getattr(result, "error_code", "") == "UNSUPPORTED_OPERATION":
        return tr("this fix works on the whole body")
    return str(kernel_words(getattr(result, "message", "")) or "")


def limited_text(report: dict) -> str:
    """"GEOM.SLIVER_FACES: 1 fixed, 2 left alone" for the findings a fix limited to some instances."""
    limited = (report or {}).get("limited") or {}
    return "; ".join("%s: %d fixed, %d left alone" % (fid, len(lim.get("fix", ())), len(lim.get("leave", ())))
                     for fid, lim in sorted(limited.items()))


def scorecard_text(card: dict) -> str:
    """The one-line verdict."""
    if not card:
        return tr("Ready for export: select a body and press Check")
    if card.get("ready_for_export"):
        return tr("Ready for export: YES (%d of %d checks pass)") % (card["passed"], card["total"])
    return tr("Ready for export: NO (%d blocker(s), %d warning(s))") % (card["blockers"], card["warnings"])


def show_check_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the Check dock and run Check on the selection."""
    QtCore, QtGui = _qt()
    from PySide import QtWidgets  # noqa: PLC0415

    dock, body, is_new = _dock(DOCK_NAME, tr("FoamCAD Repair: Check and Fix"))
    if is_new:
        layout = QtWidgets.QVBoxLayout(body)
        verdict = QtWidgets.QLabel(scorecard_text({}), body)
        verdict.setObjectName("FoamCADRepairVerdict")
        font = verdict.font()
        font.setBold(True)
        verdict.setFont(font)
        layout.addWidget(verdict)

        score = QtWidgets.QTableWidget(0, 3, body)
        score.setObjectName("FoamCADRepairScorecard")
        score.setHorizontalHeaderLabels([tr("Check"), tr("Result"), tr("Findings")])
        score.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        score.verticalHeader().setVisible(False)
        layout.addWidget(score)

        options = QtWidgets.QHBoxLayout()
        severity = QtWidgets.QComboBox(body)
        severity.setObjectName("FoamCADRepairSeverity")
        for label, _level in SEVERITY_FILTERS:
            severity.addItem(tr(label))
        severity.setToolTip(tr("Show only findings at this severity or worse"))
        min_feature = number_spin_box(body)
        min_feature.setObjectName("FoamCADRepairMinFeature")
        min_feature.setDecimals(4)
        min_feature.setRange(0.0, 1.0e6)
        min_feature.setSpecialValueText(tr("automatic"))
        min_feature.setSuffix(" mm")
        min_feature.setToolTip(tr("The smallest feature that matters: edges shorter than this and faces "
                               "smaller than its square are reported and removed. 0 = size-relative."))
        options.addWidget(QtWidgets.QLabel(tr("Show"), body))
        options.addWidget(severity)
        options.addWidget(QtWidgets.QLabel(tr("Min feature"), body))
        options.addWidget(min_feature)
        layout.addLayout(options)
        advanced, advanced_box, extra = _advanced_options(body, QtCore, QtWidgets)
        layout.addWidget(advanced)
        layout.addWidget(advanced_box)

        table = QtWidgets.QTableWidget(0, len(FINDING_COLUMNS), body)
        table.setObjectName("FoamCADRepairFindings")
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        table.setHorizontalHeaderLabels([tr(c) for c in FINDING_COLUMNS])
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        layout.addWidget(table)

        # A2-08: step through the problems one at a time, frame each, set one aside.
        stepping = QtWidgets.QHBoxLayout()
        previous = QtWidgets.QPushButton(tr("Previous"), body)
        previous.setObjectName("FoamCADRepairPrevious")
        following = QtWidgets.QPushButton(tr("Next"), body)
        following.setObjectName("FoamCADRepairNext")
        exclude = QtWidgets.QPushButton(tr("Exclude"), body)
        exclude.setObjectName("FoamCADRepairExclude")
        exclude.setToolTip(tr("Leave this problem out of the list and the counts (it is not changed)"))
        counter = QtWidgets.QLabel(instance_text(-1, []), body)
        counter.setObjectName("FoamCADRepairInstance")
        fix_one = QtWidgets.QPushButton(tr("Fix this one"), body)
        fix_one.setObjectName("FoamCADRepairFixOne")
        fix_one.setToolTip(tr("Fix only the problem Next selected (where the fix can be limited to it)"))
        for widget in (previous, following, exclude, fix_one):
            stepping.addWidget(widget)
        stepping.addWidget(counter, 1)
        layout.addLayout(stepping)

        buttons = QtWidgets.QHBoxLayout()
        check_button = QtWidgets.QPushButton(tr("Check"), body)
        check_button.setObjectName("FoamCADRepairCheckButton")
        fix_all = QtWidgets.QPushButton(tr("Fix all"), body)
        fix_all.setObjectName("FoamCADRepairFixAll")
        buttons.addWidget(check_button)
        buttons.addWidget(fix_all)
        layout.addLayout(buttons)

        status = QtWidgets.QLabel("", body)
        status.setObjectName("FoamCADRepairStatus")
        status.setWordWrap(True)
        layout.addWidget(status)
        note = QtWidgets.QLabel(checkfix.NOTE, body)
        note.setWordWrap(True)
        layout.addWidget(note)

        check_button.clicked.connect(lambda: run_check(dock))
        fix_all.clicked.connect(lambda: run_fix(dock, None))
        severity.currentIndexChanged.connect(lambda _i: rerender(dock))
        min_feature.editingFinished.connect(lambda: run_check(dock))
        table.itemSelectionChanged.connect(lambda: zoom_to_finding(dock))
        previous.clicked.connect(lambda: visit(dock, -1))
        following.clicked.connect(lambda: visit(dock, 1))
        exclude.clicked.connect(lambda: exclude_current(dock))
        fix_one.clicked.connect(lambda: fix_current(dock))
        dock._foamcad_counter, dock._foamcad_instances, dock._foamcad_position = counter, [], -1
        dock._foamcad_excluded, dock._foamcad_before = set(), None
        dock._foamcad_severity, dock._foamcad_min_feature = severity, min_feature
        dock._foamcad_payload, dock._foamcad_card, dock._foamcad_items = {}, {}, []
        dock._foamcad_verdict, dock._foamcad_score = verdict, score
        dock._foamcad_table, dock._foamcad_status = table, status
        dock._foamcad_fix_all, dock._foamcad_target = fix_all, None
        dock._foamcad_advanced, dock._foamcad_extra = advanced, extra
        # BUG-2777: the PREP.ANALYZE key each control sets, as the options panel names its fields (ui_state)
        dock._foamcad_fields = dict({"min_feature": min_feature}, **extra)
        for name, widget in extra.items():
            signal = widget.valueChanged if hasattr(widget, "valueChanged") else widget.textChanged
            signal.connect(lambda *_: _mark_advanced(dock))
        follow_document(DOCK_NAME, _follow_document)
    run_check(dock)
    return dock


def _active_name() -> str:  # pragma: no cover - requires a GUI session
    document = FoamApp.ActiveDocument
    return document.Name if document is not None else ""


def _follow_document(dock):  # pragma: no cover - requires a GUI session
    """D-B048-3: another model: the body checked before is not this model's, so the panel clears and asks."""
    if getattr(dock, "_foamcad_target_doc", None) in (None, _active_name()):
        return
    dock._foamcad_target, dock._foamcad_target_doc = None, None
    dock._foamcad_excluded = set()
    render(dock, {}, {})
    dock._foamcad_status.setText(tr("select a body, then Check"))


def _target_name(dock):  # pragma: no cover - requires a GUI session
    _follow_document(dock)
    selection = FoamGui.Selection.getSelection()
    if len(selection) == 1:
        dock._foamcad_target = selection[0].Name
        dock._foamcad_target_doc = _active_name()
    elif len(selection) > 1:
        dock._foamcad_status.setText(tr("select one body to check (%d selected)") % len(selection))
        return None
    return dock._foamcad_target


def run_check(dock):  # pragma: no cover - requires a GUI session
    """PREP.ANALYZE on the target; fill the verdict, scorecard and findings."""
    name = _target_name(dock)
    if name is None:
        if dock._foamcad_target is None:
            dock._foamcad_status.setText(tr("select a body, then Check"))
        return None
    def done(result):
        if result is None:
            dock._foamcad_status.setText(tr("no active document"))
            return
        payload = artifact(result, "diagnosis")
        card = artifact(result, "export_scorecard")
        dock._foamcad_excluded = set()  # a new Check starts with every problem in the list
        render(dock, payload, card)
        # D-B048-1: the body by its tree label; D-B048-2: a Min feature typed earlier (it outlives a document
        # change) is said on the line, so a result on its thresholds does not read as the automatic one
        doc = FoamApp.ActiveDocument
        body = doc.getObject(name) if doc is not None else None
        text = tr("%s: %d finding(s), %d problem(s)") % (getattr(body, "Label", name) if body else name,
                                                          len(payload.get("findings", [])),
                                                          len(dock._foamcad_instances))
        minimum = float(dock._foamcad_min_feature.value())
        if minimum > 0.0:
            text += tr("; Min feature %g mm (set in this panel; 0 is automatic)") % minimum
        dock._foamcad_status.setText(text)

    try:
        params = _analyze_params(dock)
    except ValueError as exc:  # a typed Advanced value that is not one: said, nothing run
        dock._foamcad_status.setText(tr("refused: %s") % kernel_words(exc))
        return None
    return call(invoke, "PREP.ANALYZE", done, target=name, **params)


def _advanced_options(body, QtCore, QtWidgets):  # pragma: no cover - requires a GUI session
    """BUG-2777: PREP.ANALYZE's surface-quality keys in a collapsed Advanced group; (toggle, box, {key: widget})."""
    toggle = QtWidgets.QToolButton(body)
    toggle.setObjectName("FoamCADRepairAdvanced")
    toggle.setCheckable(True)
    toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    toggle.setArrowType(QtCore.Qt.RightArrow)
    toggle.setText(tr("Advanced"))
    toggle.setStyleSheet("QToolButton { border: none; }")
    box = QtWidgets.QWidget(body)
    box.setObjectName("FoamCADRepairAdvancedBox")
    form = QtWidgets.QFormLayout(box)
    form.setContentsMargins(12, 0, 0, 0)
    extra = {}
    for key in kp.ADVANCED["PREP.ANALYZE"]:
        if key.name == "min_feature":  # the Min feature box above
            continue
        if key.kind == "int":
            widget = QtWidgets.QSpinBox(box)
            widget.setRange(int(key.minimum), int(key.maximum))
            widget.setValue(int(key.default))
        elif key.kind == "angle":
            widget = number_spin_box(box)
            widget.setRange(float(key.minimum), float(key.maximum))
            widget.setDecimals(2)
            widget.setSuffix(" deg")
            widget.setSpecialValueText(tr("default"))
        elif key.kind == "length":  # BUG-3491: target_size, gap (0 = the size-relative default, nothing sent)
            widget = number_spin_box(box)
            widget.setRange(0.0, float(key.maximum))
            widget.setDecimals(4)
            widget.setSuffix(" mm")
            widget.setSpecialValueText(tr("automatic"))
        else:
            widget = QtWidgets.QLineEdit(box)
        widget.setObjectName("FoamCADRepair_" + key.name)
        widget.setToolTip(tr(key.help) if key.help else "")
        form.addRow(tr(key.label), widget)
        extra[key.name] = widget
    box.setVisible(False)

    def shown(on):
        toggle.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
        box.setVisible(bool(on))

    toggle.toggled.connect(shown)
    return toggle, box, extra


def _advanced_values(dock) -> dict:  # pragma: no cover - requires a GUI session
    values = {}
    for name, widget in dock._foamcad_extra.items():
        if hasattr(widget, "suffix") and widget.suffix().strip() in ("deg", "mm"):
            values[name] = Quantity(float(widget.value()), widget.suffix().strip())
        elif hasattr(widget, "value"):
            values[name] = widget.value()
        else:
            values[name] = widget.text()
    return values


def _mark_advanced(dock):  # pragma: no cover - requires a GUI session
    """The collapsed Advanced group says so when it holds a value that is sent."""
    try:
        held = bool(kp.params("PREP.ANALYZE", _advanced_values(dock), ("min_feature",)))
    except ValueError:
        held = True
    dock._foamcad_advanced.setText(tr("Advanced (set)") if held else tr("Advanced"))


def _analyze_params(dock) -> dict:  # pragma: no cover - requires a GUI session
    """PREP.ANALYZE's parameters from the dock: min_feature and the Advanced keys typed (ValueError names one)."""
    params = _feature_params(dock)
    params.update(kp.params("PREP.ANALYZE", _advanced_values(dock), ("min_feature",)))
    return params


def _feature_params(dock) -> dict:  # pragma: no cover - requires a GUI session
    """`min_feature` for PREP.ANALYZE / PREP.FIX from the dock's field (0 = automatic, nothing passed)."""
    value = float(dock._foamcad_min_feature.value())
    return {"min_feature": Quantity(value, "mm")} if value > 0.0 else {}


def rerender(dock):  # pragma: no cover - requires a GUI session
    """Redraw from the last diagnosis, for a changed severity filter (no new Check)."""
    render(dock, dock._foamcad_payload, dock._foamcad_card)


def zoom_to_finding(dock):  # pragma: no cover - requires a GUI session
    """Select the sub-elements the clicked finding names on the target and frame them in the view."""
    rows = dock._foamcad_table.selectionModel().selectedRows()
    if not rows or rows[0].row() >= len(dock._foamcad_items):
        return None
    row = dock._foamcad_items[rows[0].row()]
    doc = FoamApp.ActiveDocument
    target = doc.getObject(dock._foamcad_target) if doc and dock._foamcad_target else None
    if target is None:
        return None
    FoamGui.Selection.clearSelection()
    if row["targets"]:
        FoamGui.Selection.addSelection(target, row["targets"])
    else:
        FoamGui.Selection.addSelection(target)
    if FoamGui.getMainWindow() is not None and FoamGui.ActiveDocument is not None:
        if row["point"] is not None and not row["targets"]:
            _frame_point(row["point"])
        else:
            FoamGui.SendMsgToActiveView("ViewSelection")
    dock._foamcad_status.setText("%s: %s" % (row["id"], ", ".join(row["targets"][:6]) or tr("whole body")))
    return row


def visit(dock, delta):  # pragma: no cover - requires a GUI session
    """A2-08: select and frame the next (+1) or previous (-1) problem instance."""
    instances = dock._foamcad_instances
    dock._foamcad_position = step(dock._foamcad_position, len(instances), delta)
    dock._foamcad_counter.setText(instance_text(dock._foamcad_position, instances))
    if dock._foamcad_position < 0:
        return None
    item = instances[dock._foamcad_position]
    table = dock._foamcad_table
    table.blockSignals(True)  # the row follows the instance without re-selecting the whole finding
    table.selectRow(item["row"])
    table.blockSignals(False)
    doc = FoamApp.ActiveDocument
    target = doc.getObject(dock._foamcad_target) if doc and dock._foamcad_target else None
    if target is None:
        return None
    FoamGui.Selection.clearSelection()
    if item["element"]:
        FoamGui.Selection.addSelection(target, item["element"])
    else:
        FoamGui.Selection.addSelection(target)
    if FoamGui.getMainWindow() is not None and FoamGui.ActiveDocument is not None:
        if item["point"] is not None and not item["element"]:
            _frame_point(item["point"])
        else:
            FoamGui.SendMsgToActiveView("ViewSelection")
    return item


def exclude_current(dock):  # pragma: no cover - requires a GUI session
    """A2-08: set the current problem aside (GUI only: nothing in the model changes)."""
    position = dock._foamcad_position
    if position < 0 or position >= len(dock._foamcad_instances):
        dock._foamcad_status.setText(tr("use Next to pick the problem to exclude"))
        return None
    item = dock._foamcad_instances[position]
    dock._foamcad_excluded.add((item["id"], item["element"]))
    _refresh_instances(dock)
    dock._foamcad_position = min(position, len(dock._foamcad_instances)) - 1
    return visit(dock, 1) if dock._foamcad_instances else None


def _refresh_instances(dock):  # pragma: no cover - requires a GUI session
    dock._foamcad_instances = finding_instances(dock._foamcad_items, dock._foamcad_excluded)
    dock._foamcad_position = -1
    dock._foamcad_counter.setText(instance_text(-1, dock._foamcad_instances))


def _frame_point(point):  # pragma: no cover - requires a GUI session
    """Centre the camera on `point` (mm), keeping the viewing direction and distance."""
    try:
        camera = FoamGui.ActiveDocument.ActiveView.getCameraNode()
        rotation = camera.orientation.getValue()
        axis = rotation.multVec(type(camera.position.getValue())(0, 0, -1))
        distance = max(float(camera.focalDistance.getValue()), 1.0)
        camera.position.setValue(point[0] - axis[0] * distance, point[1] - axis[1] * distance,
                                 point[2] - axis[2] * distance)
    except Exception:  # noqa: BLE001 - framing is a convenience; the selection already shows it
        FoamGui.SendMsgToActiveView("ViewSelection")


def render(dock, payload: dict, card: dict):  # pragma: no cover - requires a GUI session
    """Put a diagnosis and its scorecard into the dock."""
    from PySide import QtWidgets  # noqa: PLC0415

    dock._foamcad_payload, dock._foamcad_card = payload, card

    dock._foamcad_verdict.setText(scorecard_text(card))
    rows = card.get("rows", []) if card else []
    score = dock._foamcad_score
    score.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate((row["label"], tr(SCORE_MARK.get(row["status"], row["status"])),
                                   ", ".join(row["findings"]) or "none")):
            score.setItem(i, j, QtWidgets.QTableWidgetItem(value))
    score.resizeColumnsToContents()

    items = finding_rows(payload)
    level = SEVERITY_FILTERS[dock._foamcad_severity.currentIndex()][1]
    shown = checkfix.filter_severity(items, level)
    items = [r for r in items if any(r is k for k in shown)]
    dock._foamcad_items = items
    table = dock._foamcad_table
    table.setRowCount(len(items))
    for i, row in enumerate(items):
        for j, value in enumerate((row["severity"], row["id"], row["text"]), start=1):
            table.setItem(i, j, QtWidgets.QTableWidgetItem(value))
        button = QtWidgets.QPushButton(tr("Fix") if row["fixable"] else tr("No auto fix"), table)
        button.setObjectName("FoamCADRepairFix_" + row["id"])
        button.setEnabled(row["fixable"])
        button.setToolTip(row["action"])
        button.clicked.connect(lambda _c=False, fid=row["id"]: run_fix(dock, [fid]))
        table.setCellWidget(i, 0, button)
    table.resizeColumnsToContents()
    dock._foamcad_fix_all.setEnabled(any(r["fixable"] for r in items))
    _refresh_instances(dock)


def fix_current(dock):  # pragma: no cover - requires a GUI session
    """A2-08: Fix this one: PREP.FIX limited to the problem Next selected."""
    position = dock._foamcad_position
    if position < 0 or position >= len(dock._foamcad_instances):
        dock._foamcad_status.setText(tr("use Next to pick the problem to fix"))
        return None
    return run_fix(dock, None, dock._foamcad_instances[position])


def run_fix(dock, ids, item=None):  # pragma: no cover - requires a GUI session
    """PREP.FIX with `ids` (one finding), `item` (one problem instance) or neither (Fix all, leaving the
    excluded problems alone); then Check the result."""
    name = _target_name(dock)
    if name is None:
        return None
    if ids:
        params = {"findings": list(ids)}
    else:
        params = fix_request(item, () if item is not None else dock._foamcad_excluded)
    params.update(_feature_params(dock))
    dock._foamcad_before = len(dock._foamcad_instances)

    def done(result):
        if result is None:
            dock._foamcad_status.setText(tr("no active document"))
            return
        if not (result.succeeded or result.needs_review):
            dock._foamcad_status.setText(tr("refused: %s") % refusal_text(result))
            return
        report = artifact(result, "fix_report")
        if result.created:
            dock._foamcad_target = result.created[0].identifier
        after = report.get("after", {})
        stages = ", ".join("%s %s" % (s["operation"], s["status"]) for s in report.get("stages", []))
        limited = limited_text(report)
        dock._foamcad_status.setText(tr("fixed: %s.%s %s") % (stages or tr("nothing to do"),
                                                         " %s." % limited if limited else "", scorecard_text(after)))
        run_check_quiet(dock)

    return call(invoke, "PREP.FIX", done, target=name, **params)


def run_check_quiet(dock):  # pragma: no cover - requires a GUI session
    """Re-run Check on the (new) target without touching the status line."""
    def done(result):
        if result is not None:
            render(dock, artifact(result, "diagnosis"), artifact(result, "export_scorecard"))
            if dock._foamcad_before is not None:  # A2-08: say how many problems the fix removed
                dock._foamcad_status.setText("%s %s." % (dock._foamcad_status.text(),
                                                         fixed_text(dock._foamcad_before,
                                                                    len(dock._foamcad_instances))))
                dock._foamcad_before = None

    try:
        params = _analyze_params(dock)
    except ValueError:  # Check said why; the re-run after a fix keeps to what it can send
        params = _feature_params(dock)
    return call(invoke, "PREP.ANALYZE", done, target=dock._foamcad_target, **params)
