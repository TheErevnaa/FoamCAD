# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Validate and Publish dock panel (Master Plan 5.6, FC9, §17).

5.6's purpose is "prove that the geometry is ready for downstream use", and
the thing that proves it is the publication gate. A toolbar can run the gate;
it cannot show what the gate found, and a refusal a user cannot read is a
refusal they will work around rather than fix. So the findings get a table.

The panel renders and interacts, it never decides (3.5). Every number in it
came back from `commands.invoke`. It opens no package file for writing: 3.12
permits one publication path and `PUB.PUBLISH_PACKAGE` is it.

Publish begins disabled and is enabled only by a current, fully checked,
publishable validation result. The Facade still re-runs the gate on every
publish (Contract E.4), so the visual gate is a faithful preview rather than
a second decision path. Any edit requires validation again before the panel
offers publication.

Qt is imported lazily and defensively, like `panel.py`: this module must be
importable in a GUI-less session, and a Qt failure must never take the
workbench down.
"""

from __future__ import annotations

try:  # the shared "then=" helper (PLAN-019 P3)
    from .family_async import call
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]

import FoamApp
import FoamGui

try:  # pragma: no cover - depends on which layout the runtime imported
    from . import commands_publish as helpers
    from .commands import invoke
    from .panel import PanelFrame, spin_mm, unit_spin
except ImportError:  # pragma: no cover
    import commands_publish as helpers
    from commands import invoke
    from panel import PanelFrame, spin_mm, unit_spin
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


#: 13.4 requires a stable finding ID, the affected entity, and an explanation.
#: "Next step" is the fourth column because a gate that only says no is a wall.
_FINDING_COLUMNS = ("Finding", "Entity", "Why it blocks publication", "Next step")

_PUBLISH_OBSERVER = [None]


def _find_dock():  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    return window.findChild(QtGui.QDockWidget, "FoamCADValidatePublish")


def _rows_height(table, rows) -> int:  # pragma: no cover - requires a GUI session
    """The height of *table* showing its header and *rows* rows (D-B037-1)."""
    return (table.horizontalHeader().sizeHint().height() + rows * table.verticalHeader().defaultSectionSize()
            + 2 * table.frameWidth())


def show_publish_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the Validate and Publish dock (5.6)."""
    QtCore, QtGui = _qt()

    existing = _find_dock()
    if existing is not None:
        _install_document_observer()
        _follow_model(existing)
        existing.show()
        existing.raise_()
        return existing

    window = FoamGui.getMainWindow()
    dock = QtGui.QDockWidget(tr("FoamCAD Validate and Publish"), window)
    dock.setObjectName("FoamCADValidatePublish")

    body = QtGui.QWidget(dock)
    # The shared task-panel layout (N9-11a, LAYOUT.md): heading, prompt, essentials, collapsed
    # advanced group, state line, buttons -- the same order every panel has.
    frame = PanelFrame(body, tr("Validate and Publish"),
                       tr("Validate the model, then publish the package; nothing is written until you publish."))
    layout = frame.layout

    def add(widget):
        layout.insertWidget(layout.indexOf(frame.state.widget), widget)

    def add_layout(sub):
        layout.insertLayout(layout.indexOf(frame.state.widget), sub)

    directory_row = QtGui.QHBoxLayout()
    directory_row.addWidget(QtGui.QLabel(tr("Package directory (remembered):"), body))
    directory = QtGui.QLineEdit(body)
    directory.setObjectName("FoamCADPublishDirectory")
    directory.setPlaceholderText(tr("where the package is written, and read back from"))
    try:  # A6-24: the destination is remembered (the folder Browse... last chose)
        from .options_host import dialog_folder  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat module path
        from options_host import dialog_folder  # type: ignore[no-redef]  # noqa: PLC0415
    # W7-R-H-002: never empty on first open, so a ribbon generator has somewhere to write.
    directory.setText(dialog_folder("publish") or helpers.default_output(FoamApp.ActiveDocument))
    # D-B036-4: the folder is kept for every model and the next session; say so where the folder is shown
    directory.setToolTip(tr("Remembered: the folder Browse... last chose, kept for every model and the next "
                            "session. Check it before writing a package for another model."))
    directory_row.addWidget(directory)
    browse = QtGui.QPushButton(tr("Browse..."), body)
    directory_row.addWidget(browse)
    add_layout(directory_row)

    # Essentials: what every package states.
    project_id = QtGui.QLineEdit(body)
    project_id.setObjectName("FoamCADPublishProjectId")
    project_id.setPlaceholderText(tr("foamcad"))
    project_id.setToolTip(tr("Project identifier recorded in manifest.json; empty uses 'foamcad'."))
    frame.row(tr("Project id"), project_id)
    require_fluid = QtGui.QCheckBox(tr("Require a published fluid volume"), body)
    require_fluid.setObjectName("FoamCADPublishRequireFluid")
    require_fluid.setChecked(True)
    require_fluid.setToolTip(tr("On: validation and publication refuse a model without a fluid volume. "
                             "Off: for external-boundary or surface-only packages. Kept, for every model, until "
                             "you change it."))
    frame.row(tr("Fluid volume"), require_fluid)

    # Advanced: the STL tessellation, with the shared number-plus-unit control.
    advanced = frame.advanced("Tessellation")
    pair, deviation, deviation_units = unit_spin(body, 0.0, kind="length", minimum=0.0, maximum=1000.0)
    deviation.setObjectName("FoamCADPublishDeviation")
    deviation.setSpecialValueText(tr("Automatic"))
    deviation.setToolTip(tr("Maximum chordal deviation of geometry.stl (an upper bound). "
                         "Automatic scales with the model's size."))
    advanced.addRow(tr("Surface deviation"), pair)
    pair, feature_angle, angle_units = unit_spin(body, 0.0, kind="angle", minimum=0.0, maximum=179.0)
    feature_angle.setObjectName("FoamCADPublishFeatureAngle")
    feature_angle.setSpecialValueText(tr("None"))
    feature_angle.setToolTip(tr("Also write geometry_features.obj with the edges sharper than this."))
    advanced.addRow(tr("Feature edges from"), pair)
    per_patch = QtGui.QCheckBox(tr("Also one STL per surface region"), body)
    per_patch.setObjectName("FoamCADPublishPerPatch")
    per_patch.setToolTip(tr("Writes geometry_<region>.stl beside geometry.stl for each region."))
    advanced.addRow("", per_patch)

    gate = QtGui.QLabel(tr("NOT CHECKED is not a pass — validate all required categories"), body)
    gate.setWordWrap(True)
    add(gate)

    categories = QtGui.QTableWidget(5, 2, body)
    categories.setHorizontalHeaderLabels([tr("Required category"), tr("Gate state")])
    categories.verticalHeader().setVisible(False)
    categories.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
    for row, label in enumerate((
        tr("Geometry validity"), tr("CFD domain validity"), tr("Naming completeness"),
        tr("Interface validation"), tr("Units & CS"),
    )):
        categories.setItem(row, 0, QtGui.QTableWidgetItem(label))
        categories.setItem(row, 1, QtGui.QTableWidgetItem(tr("NOT CHECKED")))
    categories.resizeColumnsToContents()
    # D-B037-1: all five categories show (one row was visible at 1280x800); the panel scrolls as a whole instead
    categories.setMinimumHeight(_rows_height(categories, 5))
    add(categories)

    filter_row = QtGui.QHBoxLayout()
    filter_row.addWidget(QtGui.QLabel(tr("Finding category:"), body))
    category = _choice_combo(body)
    category.addItems(("All", "Geometry", "Domain", "Naming",  # i18n-ok: filter text read back
                       "Interfaces", "Units & CS"))
    filter_row.addWidget(category)
    open_unassigned = QtGui.QPushButton(tr("Open Unassigned (0)"), body)
    filter_row.addWidget(open_unassigned)
    add_layout(filter_row)

    findings = QtGui.QTableWidget(0, len(_FINDING_COLUMNS), body)
    findings.setHorizontalHeaderLabels([tr(c) for c in _FINDING_COLUMNS])
    findings.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
    findings.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
    findings.verticalHeader().setVisible(False)
    findings.setWordWrap(True)
    findings.setMinimumHeight(_rows_height(findings, 3))  # D-B037-1: at least three findings show
    add(findings)

    # The three generators sit under a label that says what they are, because
    # a directory holding geometry.step and no manifest is not a package and
    # a user who ran one button of three should not have to infer that.
    add(QtGui.QLabel(tr("Single files (not a package -- only Publish writes one):"), body))
    singles = QtGui.QHBoxLayout()
    exact = QtGui.QPushButton(tr("Exact geometry"), body)
    tessellation = QtGui.QPushButton(tr("Tessellation"), body)
    manifest = QtGui.QPushButton(tr("Manifest"), body)
    for button in (exact, tessellation, manifest):
        singles.addWidget(button)
    add_layout(singles)

    # A6-24: what the last export wrote, as a list; double-click (or Enter) opens the containing folder.
    add(QtGui.QLabel(tr("Written files (double-click opens the folder):"), body))
    written = QtGui.QListWidget(body)
    written.setObjectName("FoamCADPublishWritten")
    written.setMaximumHeight(110)
    written.itemActivated.connect(lambda item: _open_folder(item.text()))
    add(written)

    # Footer in the shared order: extras, primary (a dock has no secondary button).
    made = frame.buttons("Publish Package", secondary="", extras=("Validate",))
    validate = made["Validate"]
    publish = made["Publish Package"]
    publish.setEnabled(False)
    status = _StatusProxy(frame.state)

    # D-B037-1: the body scrolls inside the dock; at its full height it squeezed the tables to one row, or (with
    # Tessellation open) grew the main window to 1280x883
    scroll = QtGui.QScrollArea(dock)
    scroll.setObjectName("FoamCADValidatePublishScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtGui.QFrame.NoFrame)
    scroll.setWidget(body)
    dock.setWidget(scroll)
    dock._foamcad_directory = directory
    dock._foamcad_gate = gate
    dock._foamcad_categories = categories
    dock._foamcad_category = category
    dock._foamcad_findings = findings
    dock._foamcad_open_unassigned = open_unassigned
    dock._foamcad_publish = publish
    dock._foamcad_status = status
    dock._foamcad_written = written
    dock._foamcad_options = {
        "project_id": project_id, "require_fluid": require_fluid, "deviation": deviation,
        "feature_angle": feature_angle, "per_patch": per_patch,
        "deviation_units": deviation_units, "angle_units": angle_units,
    }
    # Changing what is required retires a gate that was computed under the old setting.
    require_fluid.toggled.connect(lambda _checked: _invalidate_gate(tr("package option changed")))

    browse.clicked.connect(lambda: _browse(dock))
    validate.clicked.connect(lambda: validate_package(dock))
    publish.clicked.connect(lambda: publish_package(dock))
    exact.clicked.connect(lambda: _generate(dock, "PUB.GENERATE_EXACT"))
    tessellation.clicked.connect(lambda: _generate_tessellation(dock))
    manifest.clicked.connect(
        lambda: _generate(dock, "PUB.GENERATE_MANIFEST", **package_params(dock, project=True)))
    category.currentIndexChanged.connect(lambda *_: _filter_findings(dock, str(category.currentText())))
    findings.itemSelectionChanged.connect(lambda: _finding_chosen(dock))
    open_unassigned.clicked.connect(lambda: _open_unassigned())

    from .dock_style import add_right_dock  # noqa: PLC0415

    add_right_dock(window, dock)
    # Shown and raised on first creation, matching the re-open path above.
    # Docks sharing the right-hand area are tabified by Qt, so a freshly added
    # one can land behind a sibling -- and a publication gate the user asked
    # for but cannot see is indistinguishable from one that never opened.
    dock.show()
    dock.raise_()
    _install_document_observer()
    dock._foamcad_directory_own = directory.text()
    _follow_model(dock)
    return dock


def _follow_model(dock):  # pragma: no cover - GUI
    """BUG-5176: the package directory of the model that is open now. The panel stays open from model to model, and
    kept the first one's folder; a folder the user typed or chose stays, unless it holds another model's package."""
    document, field = FoamApp.ActiveDocument, dock._foamcad_directory
    model = (document.Name, document.FileName) if document is not None else None
    if model is None or getattr(dock, "_foamcad_directory_doc", None) == model:
        return
    dock._foamcad_directory_doc = model
    shown = str(field.text()).strip()
    if shown == dock._foamcad_directory_own:
        from .options_host import dialog_folder  # noqa: PLC0415
        shown = dialog_folder("publish")
    dock._foamcad_directory_own = helpers.package_directory(document, shown)
    field.setText(dock._foamcad_directory_own)


def retranslate():  # pragma: no cover - GUI
    """After a change of the interface language: the dock is made again, as its words are set when it is made."""
    dock = _find_dock()
    if dock is None:
        return
    shown, project_id = dock.isVisible(), dock._foamcad_options["project_id"].text()
    dock.setObjectName("")
    dock.close()
    dock.deleteLater()
    if shown:
        show_publish_panel()._foamcad_options["project_id"].setText(project_id)


def _invalidate_gate(reason=""):  # pragma: no cover - GUI
    """Return the visual gate to NOT CHECKED after document state changes."""
    dock = _find_dock()
    if dock is None:
        return
    dock._foamcad_publish.setEnabled(False)
    dock._foamcad_gate.setText(
        tr("NOT CHECKED is not a pass — %s; validate all required categories") % (reason or tr("document changed"))
    )
    for row in range(dock._foamcad_categories.rowCount()):
        dock._foamcad_categories.item(row, 1).setText(tr("NOT CHECKED"))


def _install_document_observer():  # pragma: no cover - GUI
    if _PUBLISH_OBSERVER[0] is not None:
        return

    class Observer:
        def slotChangedObject(self, *_args):
            _invalidate_gate()

        def slotRecomputedDocument(self, *_args):
            _invalidate_gate(tr("document recomputed"))

        def slotDeletedDocument(self, *_args):
            _invalidate_gate(tr("document closed"))

    class ActiveDocument:
        def slotActivateDocument(self, _document):
            dock = _find_dock()
            if dock is not None and dock.isVisible():
                _follow_model(dock)

    FoamGui.addDocumentObserver(ActiveDocument())
    _PUBLISH_OBSERVER[0] = Observer()
    FoamApp.addDocumentObserver(_PUBLISH_OBSERVER[0])


def written_paths(result) -> list:
    """A6-24: the files a publication result wrote, in the order the operation reported them."""
    paths = []
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "path", None):
            paths.append(str(artifact.path))
        # D-B036-5: per-region and feature-edge files ride in the payload, not as artifacts of their own
        payload = getattr(artifact, "payload", None)
        extra = payload.get("extra_files") if isinstance(payload, dict) else None
        if isinstance(extra, dict):
            paths.extend(str(p) for p in extra.values() if isinstance(p, str) and str(p) not in paths)
    return paths


def _show_written(dock, paths):  # pragma: no cover - requires a GUI session
    widget = getattr(dock, "_foamcad_written", None)
    if widget is not None:
        widget.clear()
        widget.addItems(list(paths))


def _open_folder(path):  # pragma: no cover - requires a GUI session
    """Open the folder holding *path* in the system file browser (stock QDesktopServices)."""
    import os  # noqa: PLC0415

    QtCore, QtGui = _qt()
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))


#: A6-24: the ribbon's single-file buttons run the panel's generator of the same operation.
RIBBON_GENERATORS = ("PUB.GENERATE_EXACT", "PUB.GENERATE_TESSELLATION", "PUB.GENERATE_MANIFEST")


def toggle_publish_panel():  # pragma: no cover - requires a GUI session
    """W7-R-H-006: the Publish Panel button shows the dock, or hides it when it is already showing, and says
    which (like the Inspect Dock button, TD-L5-026)."""
    dock = _find_dock()
    if dock is not None and dock.isVisible():
        dock.hide()
        helpers.user_message(tr("[FoamCAD] Validate and Publish panel closed\n"))
        return dock
    dock = show_publish_panel()
    helpers.user_message(tr("[FoamCAD] Validate and Publish panel open: validate, then publish\n"))
    return dock


def validate_and_publish(dock):  # pragma: no cover - requires a GUI session
    """W7-R-H-003: Validate & Export Package. Ask the gate; when it passes and a directory is set, publish the
    package (one PUB.PUBLISH_PACKAGE); otherwise leave the cursor on what is missing. Either way the status
    bar says what happened."""

    def after(_rows):
        if not _alive(dock):
            return
        if dock._foamcad_publish.isEnabled() and str(dock._foamcad_directory.text()).strip():
            publish_package(dock)
        else:
            if not str(dock._foamcad_directory.text()).strip():
                _directory(dock)
            focus_publish_controls(dock)

    return validate_package(dock, then=after)


def generate_from_ribbon(operation_id):  # pragma: no cover - requires a GUI session
    """Open the Validate and Publish panel and run its generator for *operation_id* (A6-24).

    The panel's directory (remembered, Browse... beside it) and its inline options are the only ones;
    with no directory yet, the directory field takes the focus and the status line says so."""
    dock = show_publish_panel()
    if not str(dock._foamcad_directory.text()).strip():
        dock._foamcad_directory.setFocus()
    if operation_id == "PUB.GENERATE_TESSELLATION":
        return _generate_tessellation(dock)
    if operation_id == "PUB.GENERATE_MANIFEST":
        return _generate(dock, operation_id, **package_params(dock, project=True))
    return _generate(dock, operation_id)


def _browse(dock):  # pragma: no cover - requires a GUI session
    chosen = helpers._choose_directory(tr("Package directory"))
    if chosen:
        dock._foamcad_directory.setText(chosen)


class _StatusProxy:  # pragma: no cover - GUI
    """`setText` for the panel's status line, shown through the shared state line.

    Older code (and the GP6 evidence) calls `dock._foamcad_status.setText(...)`; the words that
    mean a refusal get the invalid icon, anything else is shown as a finished action.
    """

    _PROBLEM = ("refused", "blocking finding", "could not", "choose a package directory")

    def __init__(self, state):
        self._state = state
        self.widget = state.widget
        self._text = ""

    def setText(self, text, refused=False):
        """*refused*: the text says so in the interface language, which the words below are not in."""
        self._text = str(text)
        ok = not refused and not any(word in self._text for word in self._PROBLEM)
        self._state.set_result(ok, self._text)
        # W7-R-H-002: the outcome is also said where the user is looking, whichever button asked for it.
        line = tr("[FoamCAD] Validate and Publish: %s\n") % self._text
        (helpers.user_message if ok else helpers.user_warning)(line)

    def text(self):
        return self._text


def _angle_deg(spin, units):  # pragma: no cover - GUI
    try:
        from . import unit_override
    except ImportError:
        import unit_override  # type: ignore
    return float(unit_override.convert(spin.value(), "angle", units.currentText(), "deg"))


def package_params(dock, *, project=False, tessellation=False):  # pragma: no cover - GUI
    """Facade parameters from the panel's option controls.

    Only what the user set is sent: automatic deviation, no feature angle and an
    empty project id leave the facade defaults in place.
    """
    from foamcad.cad.units import Quantity  # noqa: PLC0415

    controls = dock._foamcad_options
    params = {}
    if not controls["require_fluid"].isChecked():
        params["require_fluid_volume"] = False
    if project:
        text = str(controls["project_id"].text()).strip()
        if text:
            params["project_id"] = text
    if tessellation:
        if controls["deviation"].value() > 0.0:
            params["deviation_mm"] = Quantity(
                float(spin_mm(controls["deviation"], controls["deviation_units"])), "mm")
        if controls["feature_angle"].value() > 0.0:
            params["feature_angle"] = Quantity(
                _angle_deg(controls["feature_angle"], controls["angle_units"]), "deg")
        if controls["per_patch"].isChecked():
            params["per_patch_files"] = True
    return params


def _directory(dock):  # pragma: no cover - requires a GUI session
    path = str(dock._foamcad_directory.text()).strip()
    if not path:
        dock._foamcad_status.setText(tr("choose a package directory first"), refused=True)
    return path


def _fill(table, rows, columns):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    table.setRowCount(len(rows))
    for index, row in enumerate(rows):
        for column, key in enumerate(columns):
            item = QtGui.QTableWidgetItem(str(row[key]))
            item.setToolTip(item.text())  # a finding is longer than its column
            table.setItem(index, column, item)
    table.resizeColumnsToContents()


def _show_findings(dock, payload):  # pragma: no cover - requires a GUI session
    """Render one `package_validation` payload: the gate line and its findings."""
    dock._foamcad_gate.setText(helpers.gate_summary(payload))
    rows = helpers.blocking_rows(payload)
    shown = rows + helpers.warning_rows(payload)  # D-B036-2: the warnings the result line counts
    labels = dict(helpers.REQUIRED_CATEGORIES)
    for row in shown:
        # The Facade classified the finding.  An absent/unknown category stays
        # visibly unclassified; the panel never defaults it to Geometry.
        row["category"] = labels.get(row.get("category_id", ""), "Unclassified")
    unassigned = sum(
        row.get("finding_id") == "PARTITION.UNASSIGNED_FACE" for row in rows
    )
    dock._foamcad_open_unassigned.setText(tr("Open Unassigned (%d)") % unassigned)
    _fill(dock._foamcad_findings, shown, ("finding_id", "entity", "explanation", "next_step"))
    dock._foamcad_finding_rows = shown
    # A filter chosen for one document does not carry to another (TD-L7-007).
    doc = FoamApp.ActiveDocument
    doc_name = doc.Name if doc is not None else ""
    if getattr(dock, "_foamcad_findings_doc", doc_name) != doc_name:
        dock._foamcad_category.setCurrentIndex(0)  # "All"
    dock._foamcad_findings_doc = doc_name
    _filter_findings(dock, str(dock._foamcad_category.currentText()))
    category_evidence = helpers.validation_categories(payload)
    for index, evidence in enumerate(category_evidence):
        if not evidence["checked"]:
            state = tr("NOT CHECKED")
        elif not evidence["passed"]:
            state = tr("BLOCKING (%d)") % evidence["blocking"]
        else:
            state = tr("PASS")
        dock._foamcad_categories.item(index, 1).setText(state)
    dock._foamcad_categories.resizeColumnsToContents()
    dock._foamcad_publish.setEnabled(
        bool(payload.get("publishable"))
        and helpers.all_required_categories_pass(payload)
        and not rows
    )
    return rows


def _filter_findings(dock, category):  # pragma: no cover - GUI
    rows = getattr(dock, "_foamcad_finding_rows", [])
    hidden = helpers.hidden_rows(rows, category)
    for index, hide in enumerate(hidden):
        dock._foamcad_findings.setRowHidden(index, hide)
    if rows and category != "All" and not any(hidden):
        dock._foamcad_status.setText(
            tr("no %s findings; showing all %d") % (category, len(rows)))


def _finding_chosen(dock):  # pragma: no cover - GUI
    """A6-07: choosing finding rows selects and frames the faces they are about."""
    try:
        from .issue_list import show_refs
        from .panel_checks import entity_refs, region_members
    except ImportError:  # FoamCAD's flat module path
        from issue_list import show_refs
        from panel_checks import entity_refs, region_members

    rows = getattr(dock, "_foamcad_finding_rows", [])
    chosen = sorted({index.row() for index in dock._foamcad_findings.selectionModel().selectedRows()})
    members_of = region_members()
    refs = []
    for index in chosen:
        if index < len(rows):
            refs.extend(ref for ref in entity_refs(rows[index].get("entity"), members_of) if ref not in refs)
    if refs:
        show_refs(refs)


def _open_unassigned():  # pragma: no cover - GUI
    """List the unassigned faces in Inspect and select them in the model."""
    try:
        from .commands import show_result_in_inspect
    except ImportError:  # FoamCAD's flat module path
        from commands import show_result_in_inspect

    doc = FoamApp.ActiveDocument

    def done(result):
        show_result_in_inspect(tr("Unassigned Faces"), result, tr("Assign these faces before publication"))
        if result is None or doc is None or doc is not FoamApp.ActiveDocument:   # F-17-1
            return
        entities = [
            entity
            for artifact in result.artifacts
            if artifact.kind == "unassigned_report"
            for entity in artifact.payload.get("unassigned", [])
        ]
        FoamGui.Selection.clearSelection()
        for name, sub in helpers.face_selection(entities):
            if doc.getObject(name) is not None:
                FoamGui.Selection.addSelection(doc.Name, name, sub)

    call(invoke, "SEM.FIND_UNASSIGNED", done)


def focus_publish_controls(dock):  # pragma: no cover - requires a GUI session
    """Put the cursor where the next step is: Publish if the gate allows it,
    otherwise the package directory (it must be filled in before Publish)."""
    publish = dock._foamcad_publish
    directory = dock._foamcad_directory
    if publish.isEnabled() and directory.text().strip():
        publish.setFocus()
    else:
        directory.setFocus()


def _alive(dock) -> bool:  # pragma: no cover - requires a GUI session
    """False once the panel was closed while a routed operation was running."""
    try:
        dock.objectName()
    except RuntimeError:  # the C++ widget is gone
        return False
    return True


def validate_package(dock, then=None):  # pragma: no cover - requires a GUI session
    """Ask the gate and show the answer. Changes nothing (semantic_impact none).

    The gate runs through the scheduler, so the panel updates when the answer arrives and `then(rows)` runs
    after that. The rows are also returned when the run finished inline (`FOAMCAD_EXECUTION=inline`); a routed
    run returns [] because it has not finished yet.
    """
    outcome = []

    def done(result):
        if not _alive(dock):
            return
        payload = helpers.validation_payload(result)
        if payload is None:
            dock._foamcad_gate.setText(
                tr("the publication gate could not be read; see the Report view")
            )
            dock._foamcad_findings.setRowCount(0)
            dock._foamcad_open_unassigned.setText(tr("Open Unassigned (0)"))
            dock._foamcad_publish.setEnabled(False)
            for row in range(dock._foamcad_categories.rowCount()):
                dock._foamcad_categories.item(row, 1).setText(tr("NOT CHECKED"))
            rows = []
        else:
            rows = _show_findings(dock, payload)
            dock._foamcad_status.setText(
                tr("validated; nothing was written") if not rows else
                tr("%d blocking finding(s): %s -- each row names the entity and the step that "
                "clears it") % (len(rows), rows[0]["explanation"]), refused=bool(rows)
            )
        outcome.append(rows)
        if then is not None:
            then(rows)

    call(invoke, "PUB.VALIDATE_PACKAGE", done, **package_params(dock))
    return outcome[0] if outcome else []


def _reason(result) -> str:
    """Why *result* was refused, without the operation's id."""
    from foamcad.facade.messages import result_user_text  # noqa: PLC0415

    return kernel_words(result_user_text(result) or result.status)


def _show_status(dock):  # pragma: no cover - requires a GUI session
    """Scroll to the answer of the button just pressed: in a low window it stands below the tables, out of sight."""
    def show():
        if _alive(dock):
            dock.widget().ensureWidgetVisible(dock._foamcad_status.widget)

    _qt()[0].QTimer.singleShot(50, show)  # after the line has its new height


def publish_package(dock):  # pragma: no cover - requires a GUI session
    """Publish the whole package, or show why the gate refused.

    One `invoke`, one operation: exact geometry, tessellation and manifest are
    written by `PUB.PUBLISH_PACKAGE` together or not at all (3.12). This
    panel does not sequence the three generators to imitate that -- a package
    assembled from three separate commits can be half-written, and a manifest
    describing geometry that was never exported fails downstream, at mesh
    time.
    """
    directory = _directory(dock)
    if not directory:
        return None

    outcome = []

    def done(result):
        outcome.append(result)
        if result is None or not _alive(dock):
            return

        if not result.succeeded:
            # The refusal message carries the first few findings; the gate carries
            # all of them. Ask it again so the table shows the current set.
            def refused(rows):
                dock._foamcad_status.setText(
                    tr("publication refused (Contract E.4): %d blocking finding(s) below%s. "
                    "Nothing was written.") % (len(rows), ": " + rows[0]["explanation"]) if rows else
                    tr("publication refused, nothing was written: %s") % _reason(result), refused=True)
                _show_status(dock)

            validate_package(dock, then=refused)
            return

        written = written_paths(result)
        _show_written(dock, written)
        tessellations = [
            helpers.tessellation_summary(a.payload)
            for a in result.artifacts
            if a.kind == "tessellation"
        ]
        dock._foamcad_gate.setText(tr("published: %d file(s) in %s") % (len(written), directory))
        dock._foamcad_findings.setRowCount(0)
        dock._foamcad_status.setText(
            "; ".join([tr("package written to %s") % directory] + tessellations)
        )
        _show_status(dock)

    helpers.invoke_background("PUB.PUBLISH_PACKAGE", then=done, output_dir=directory,
                              **package_params(dock, project=True, tessellation=True))
    return outcome[0] if outcome else None


def _generate(dock, operation_id, _then=None, **params):  # pragma: no cover - requires a GUI
    """Run one single-file generator. Same gate, same refusal path.

    `_then(result)` runs after the panel was updated (the operation is routed, so it has not finished when
    this returns); the result is returned only when the run finished inline.
    """
    directory = _directory(dock)
    if not directory:
        return None
    outcome = []

    def done(result):
        outcome.append(result)
        if result is None or not _alive(dock):
            return
        if not result.succeeded:
            def refused(rows):
                dock._foamcad_status.setText(
                    tr("%s refused (Contract E.4): %d blocking finding(s) below%s")
                    % (operation_id, len(rows), ": " + rows[0]["explanation"]) if rows else  # i18n-ok: an operation id
                    tr("refused: %s") % _reason(result), refused=True)
                _show_status(dock)

            validate_package(dock, then=refused)
        else:
            _show_written(dock, written_paths(result))
            dock._foamcad_status.setText(
                tr("wrote %s") % ", ".join(a.path for a in result.artifacts if a.path)
            )
            _show_status(dock)
        if _then is not None:
            _then(result)

    helpers.invoke_background(operation_id, then=done, output_dir=directory,
                              **dict(package_params(dock), **params))
    return outcome[0] if outcome else None


def _generate_tessellation(dock):  # pragma: no cover - requires a GUI session
    params = package_params(dock, tessellation=True)

    def summarize(result):
        if result is not None and result.succeeded:
            for artifact in result.artifacts:
                if artifact.kind == "tessellation":
                    dock._foamcad_status.setText(
                        helpers.tessellation_summary(artifact.payload)
                    )

    return _generate(dock, "PUB.GENERATE_TESSELLATION", summarize, **params)


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
