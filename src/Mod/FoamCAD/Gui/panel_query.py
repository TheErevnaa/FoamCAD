# SPDX-License-Identifier: LGPL-2.1-or-later
"""The FoamCAD Inspect dock: one surface for the eleven §15.9 read models.

§15.9 gives the Facade a read side -- eleven versioned query models that exist
so "clients must not need to traverse arbitrary FoamCAD internals to build
their UI or agent context". Until now the GUI had no way to ask any of them,
which made eleven `gui=required` matrix rows promises with nothing behind them.

**Why one dock rather than eleven panels.** The eleven payloads differ, but
they all arrive inside the same envelope: a status, a model name and version,
document/revision provenance, an optional refusal with its remedy, and
warnings. That envelope is the part a reviewer must never lose -- "twelve
regions are valid" means nothing without *which revision of which document*,
and a refusal rendered as an empty table is a false answer. Eleven panels would
each render that frame, and the eleventh would render it differently from the
first. One dock renders it once, and the query selector chooses which model
fills the tree below it.

**The panel renders; it never decides.** Every row here comes from a
`QueryResult` produced by `foamcad.query`'s dispatcher. Nothing in this file
reads `doc.Objects`, measures a shape, or judges whether something is stale --
a second reading of product state in the GUI is exactly what §3.5 forbids on
the write side and what §15.9 exists to prevent on the read side.

The tree renderer is structure-driven rather than per-model, and that is a
§3.10 decision, not laziness: a renderer with a hand-written column list per
model can only show the fields its author thought to list, so a read model that
reports something as unresolved, unreviewed, or unknown can lose that field on
its way to the screen. Rendering the payload's own structure means anything a
model says arrives on the screen. The per-query headlines above the tree add no
judgement of their own; they restate counters and flags the payload already
carries, and they exist because the honesty-critical fields (gates that did not
run, providers that are not bound, regions awaiting review) are otherwise three
scrolls down.

Qt is imported lazily and defensively, as in `panel.py`: this module must
import in a GUI-less session, and a Qt failure must never take the workbench
down.
"""

from __future__ import annotations

import FoamApp
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error  # type: ignore[no-redef]

try:  # FoamCAD imports this package as `Gui.` or flat, depending on the path
    from .commands_query import ask, selection_targets
    from . import measure_zone
    from .result_text import header_lines, in_units, mass_lines, payload_json, plain_message
except ImportError:  # pragma: no cover - flat import path
    from commands_query import ask, selection_targets
    import measure_zone
    from result_text import header_lines, in_units, mass_lines, payload_json, plain_message
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: Object name of the singleton dock. Looked up through Qt rather than held in
#: a module global, for the reason `panel._find_dock` documents: a dock the
#: user closed leaves a live Python wrapper over a dead C++ object.
DOCK_NAME = "FoamCADInspect"

#: The tree's two columns. Field and value, because the payloads are trees of
#: named things and any wider fixed schema would fit one model and not the ten
#: others.
_COLUMNS = ("Field", "Value")

#: Keys that name a row when a list of records is expanded, best first. A
#: finding is known by its finding_id, a region by its display name, an
#: operation by its ID; falling back to an index makes a list of records read
#: as "0, 1, 2", which is the least useful thing a tree can say.
_LABEL_KEYS = (
    "display_name",
    "finding_id",
    "operation_id",
    "publication_id",
    "job_id",
    "entry_id",
    "reference",
    "name",
    "sem_id",
    "consumer",
    "revision",
)

#: Payload keys the header states verbatim, so the tree does not repeat them.
_HEADER_KEYS = ("model", "model_version")

#: BUG-2653: the read models that measure whole shapes; their large shapes are measured in `query_jobs`' worker.
MEASURED_QUERIES = frozenset({"QUERY.DOCUMENT_INVENTORY", "QUERY.GEOMETRY_PROPERTIES"})
#: ... and how many answers in a row may land before a still-changing model is left for the user to ask again.
MEASURE_TRIES = 2

def density_presets():
    """PLAN-021 A4-14: the Density field's material choices, with the unit the handler reads. D-B045-1: the
    names and densities of Measure's Material list (the material library), so one name has one density."""
    from foamcad.cad import materials  # noqa: PLC0415

    found = ((name, materials.density_of(name)) for name in materials.names())
    return tuple((name, "%g kg/m3" % density) for name, density in found if density)

#: How long Inspect waits after a selection change before it measures again (ms).
_FOLLOW_DELAY_MS = 300


def _follow_selection(dock, follow):  # pragma: no cover - requires a GUI session
    """A4-14: Mass properties re-measure the selection when it changes (with "Follow the selection" on).

    The observer only restarts a single-shot timer; the query runs once the selection settles, and only
    while the dock is shown with the geometry query selected.
    """
    import FoamGui  # noqa: PLC0415

    QtCore, _QtGui = _qt()
    timer = QtCore.QTimer(dock)
    timer.setSingleShot(True)
    timer.setInterval(_FOLLOW_DELAY_MS)

    def measure():
        if (follow.isChecked() and dock.isVisible()
                and _current_query(dock) == "QUERY.GEOMETRY_PROPERTIES" and selection_targets()):
            _fill_from_selection(dock, followed=True)

    timer.timeout.connect(measure)

    class Observer:
        def addSelection(self, *_args):  # noqa: N802 - FoamCAD API
            timer.start()

        removeSelection = setSelection = clearSelection = addSelection

    observer = Observer()
    FoamGui.Selection.addObserver(observer)
    dock._foamcad_follow_observer = observer
    dock.destroyed.connect(lambda *_: FoamGui.Selection.removeObserver(observer))


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def _specs():
    """The registered query specs, in §15.9's order.

    Read from `foamcad.query` rather than restated here. The selector then
    lists exactly what the dispatcher will answer, with each model's own
    one-line summary -- a hardcoded list in the GUI would be a second opinion
    about what the read side offers, and it would be the stale one.
    """
    from foamcad.query import SPECS  # noqa: PLC0415

    return SPECS


def show_query_panel(query_id=""):  # pragma: no cover - requires a GUI session
    """Open (or focus) the Inspect dock, optionally on a named query.

    With no query, a visible dock is hidden instead: the Inspect Dock button
    toggles, like Import Report (TD-L5-026).
    """
    QtCore, QtGui = _qt()
    import FoamGui  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    if window is None:
        return None

    dock = window.findChild(QtGui.QDockWidget, DOCK_NAME)
    if dock is not None and not query_id and dock.isVisible():
        dock.hide()
        return dock
    if dock is None:
        dock = _build(window)
        _place(window, dock)

    dock.show()
    dock.raise_()
    _query_mode(dock, True)

    if query_id == "QUERY.GEOMETRY_PROPERTIES":
        targets = selection_targets()
        _ensure_field(dock, "target")[1].setText(targets[0] if len(targets) == 1 else "")

    if query_id:
        index = dock._foamcad_selector.findData(query_id)
        if index >= 0:
            # Setting the index fires the signal, which asks. Only ask by hand
            # when the selection did not move, or the dock would answer twice.
            if index == dock._foamcad_selector.currentIndex():
                refresh_query_panel(dock)
            else:
                dock._foamcad_selector.setCurrentIndex(index)
            return dock

    refresh_query_panel(dock)
    return dock


def _query_mode(dock, on):  # pragma: no cover - GUI
    """M7 D-B045-3/D-B046-2: a tool's report in Inspect hides the query box, its fields and Ask, which belong to
    the last query (another body's Target and Density, a query Ask would run over the report); choosing a query
    again (Inspect Dock, a Measure query button) brings them back."""
    dock._foamcad_selector.setEnabled(on)
    dock._foamcad_selector.setVisible(on)
    if getattr(dock, '_foamcad_ask', None) is not None:
        dock._foamcad_ask.setVisible(on)
    if on:
        _show_fields(dock)
        return
    for label, widget in dock._foamcad_fields.values():
        label.setVisible(False)
        widget.setVisible(False)


def _place(window, dock):  # pragma: no cover - GUI
    """D-B048-7: Inspect opens as a tab beside an open Check panel; stacked under it, its findings list was about
    two rows high."""
    QtCore, QtGui = _qt()
    window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
    for name in ("FoamCADRepairCheck", "FoamCADChecks"):
        checks = window.findChild(QtGui.QDockWidget, name)
        if (checks is not None and checks.isVisible() and not checks.isFloating()
                and window.dockWidgetArea(checks) == QtCore.Qt.RightDockWidgetArea):
            window.tabifyDockWidget(checks, dock)
            return


def show_inspect_payload(title, payload, summary=""):  # pragma: no cover - GUI
    """Render an operation artifact in the shared Inspect dock.

    Console-only commands use this surface without pretending their artifact
    is one of the versioned QUERY.* read models.  The title and summary remain
    visible, the payload is rendered structurally, and choosing a query again
    restores the normal read-model workflow.
    """
    QtCore, QtGui = _qt()
    import FoamGui  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    if window is None:
        return None
    dock = window.findChild(QtGui.QDockWidget, DOCK_NAME)
    if dock is None:
        dock = _build(window)
        _place(window, dock)
    dock.show()
    dock.raise_()
    _query_mode(dock, False)
    measure_zone._use_user_units()  # noqa: SLF001 - BUG-3650: the report follows the unit system in force
    dock._foamcad_header.setText("\n".join(header_lines(title, payload, summary)))
    tree = dock._foamcad_tree
    tree.clear()
    _render(tree, payload if isinstance(payload, dict) else {"result": payload})
    _reveal_findings(dock)
    for column in range(len(_COLUMNS)):
        tree.resizeColumnToContents(column)
    dock._foamcad_result = None
    # Kept so a filtered view can re-render what was actually produced instead
    # of running the operation a second time, and so Copy JSON has something
    # to copy (TD-L5-014).
    dock._foamcad_payload = payload
    dock._foamcad_payload_title = title
    # M7 D-B043-1: the payload answers the model as it is now (a check that stores its verdict changed it on the
    # way), so the change watcher must not wipe it as stale on its next tick.
    if hasattr(dock, '_foamcad_generation'):
        dock._foamcad_document = FoamApp.ActiveDocument
        dock._foamcad_answer_generation = dock._foamcad_generation
    return dock


def _reveal_findings(dock):  # pragma: no cover - requires a GUI session
    """Show the rows a finding click selects from (TI-E-017).

    An operation payload has no headline rendering, so with "Show technical
    details" off its findings -- the only rows that select geometry -- were
    hidden, and each sat under a collapsed list. Reveal both.
    """
    QtCore, QtGui = _qt()
    tree = dock._foamcad_tree
    found = False
    iterator = QtGui.QTreeWidgetItemIterator(tree)
    while iterator.value():
        item = iterator.value()
        if item.data(0, QtCore.Qt.UserRole):
            found = True
            parent = item.parent()
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
        iterator += 1
    if found:
        dock._foamcad_details.setChecked(True)


#: Presentation-only views over a PREP.ANALYZE result.  Each names finding ids
#: the shared diagnosis already emits; none of them can produce a finding the
#: unfiltered Check Geometry button would not have shown.
ANALYSIS_VIEWS: dict[str, tuple[str, tuple[str, ...]]] = {
    "faults": (
        "Geometry Faults",
        (
            "GEOM.INVALID_SHAPE", "GEOM.EMPTY", "GEOM.NO_SOLID",
            "GEOM.ZERO_VOLUME", "GEOM.OPEN_SHELL", "GEOM.MULTIPLE_SOLIDS",
        ),
    ),
    "free-edges": ("Free Edges", ("GEOM.FREE_EDGES",)),
}


def _findings_of(payload) -> list:
    """Pull the diagnosis findings out of a rendered PREP.ANALYZE payload."""
    findings: list = []
    for artifact in (payload or {}).get("artifacts", ()):
        if artifact.get("kind") != "diagnosis":
            continue
        body = artifact.get("payload") or {}
        for item in body.get("findings", ()) or ():
            findings.append(item)
    return findings


def filter_findings(payload, wanted) -> list:
    """The findings whose ID is in *wanted*.

    PREP.ANALYZE serialises a finding's ID under ``id`` (diagnose.to_dict);
    reading only ``finding_id`` left every filtered view empty (TI-E-008).
    """
    return [
        item for item in _findings_of(payload)
        if str(item.get("finding_id") or item.get("id") or "") in wanted
    ]


#: Evidence keys that list 1-based subelement indices of the finding's entity,
#: and the FoamCAD subelement prefix each one names (diagnose.analyze).
_EVIDENCE_SUBELEMENTS = (("edges", "Edge"), ("faces", "Face"))


def finding_selection(finding):
    """``(object_name, [subelements])`` a finding points at, or None (TI-E-017).

    Read off the finding the diagnosis already produced: ``entity`` is the
    object, and ``evidence.edges`` / ``evidence.faces`` hold 1-based indices
    (free, short, sliver). A finding with no indices selects the whole object.
    """
    if not isinstance(finding, dict):
        return None
    entity = str(finding.get("entity") or "")
    if not entity or not (finding.get("finding_id") or finding.get("id")):
        return None
    # Region findings name a face reference, ``doc#Object.Face4``.
    entity = entity.partition("#")[2] or entity
    entity, _, own = entity.partition(".")
    evidence = finding.get("evidence") or {}
    subs = [own] if own else []
    if isinstance(evidence, dict):
        for key, prefix in _EVIDENCE_SUBELEMENTS:
            indices = evidence.get(key)
            if not isinstance(indices, (list, tuple)):
                continue  # a count (GEOM.NO_SOLID's "faces": 6), not indices
            for index in indices:
                if isinstance(index, int) and not isinstance(index, bool):
                    subs.append(f"{prefix}{index}")
    return entity, subs


def _select_finding(item):  # pragma: no cover - requires a GUI session
    """Select what the clicked finding row (or any row under it) points at."""
    QtCore, _ = _qt()
    import FoamGui  # noqa: PLC0415

    while item is not None:
        target = item.data(0, QtCore.Qt.UserRole)
        if target:
            break
        item = item.parent()
    if not target:
        return
    document = FoamApp.ActiveDocument
    entity, _, subs = str(target).partition("|")
    if document is None or document.getObject(entity) is None:
        return
    FoamGui.Selection.clearSelection()
    if not subs:
        FoamGui.Selection.addSelection(document.Name, entity)
        return
    for sub in subs.split(","):
        FoamGui.Selection.addSelection(document.Name, entity, sub)


#: M7 D-B046-7: the publication gates the Validation query leaves out, in words
_GATE_WORDS = {
    "VOLUME.NO_FLUID_VOLUME": "a fluid volume exists",
    "PARTITION.UNASSIGNED_FACE": "every face is in a region",
}


def analysis_summary(kind, found, checked, unchecked, total=None) -> str:
    """The one-line result of an analysis view (STALE-TOOLS row 35).

    An empty Free Edges view says what was checked, so "nothing" cannot be read
    as "nothing ran"; a body the diagnosis could not check is named, never
    counted as clean.
    """
    if not checked:
        return "NOT CHECKED - " + "; ".join(unchecked)
    bodies = "%d bod%s" % (checked, "y" if checked == 1 else "ies")
    if kind == "free-edges" and not found and not unchecked:
        return "No free edges: %s checked, shells closed" % bodies
    summary = "%d finding(s) on %d checked bod%s" % (
        found, checked, "y" if checked == 1 else "ies")
    other = (total or 0) - found
    if other > 0:  # M7 D-B045-6: the view shows one class; say what it left out and where it is
        summary += "; %d other finding(s) not shown here (Check Geometry lists all)" % other
    if unchecked:
        summary += "; NOT CHECKED: " + "; ".join(unchecked)
    if found:
        summary += ". Click a finding to select its geometry."
    return summary


def show_analysis_view(kind):  # pragma: no cover - requires a GUI session
    """Show one class of PREP.ANALYZE findings.

    Presentation only.  The command side (``commands_gp7.analyse_bodies``) runs
    the governed PREP.ANALYZE once per selected body; this narrows what is
    displayed.  It never
    re-derives a finding, and a body the diagnosis could not check is named
    rather than counted as clean (TD-L5-015: with two bodies selected the old
    path read a stale payload and reported "0 of 0").
    """
    import FoamGui  # noqa: PLC0415

    try:
        from .commands_gp7 import analyse_bodies
    except ImportError:  # pragma: no cover - flat import path
        from commands_gp7 import analyse_bodies  # type: ignore[no-redef]

    title, wanted = ANALYSIS_VIEWS[kind]
    objects = []
    for obj in FoamGui.Selection.getSelection():
        if obj not in objects and getattr(obj, "Shape", None) is not None:
            objects.append(obj)
    if not objects:
        return show_inspect_payload(
            title,
            {"status": "not checked", "findings": []},
            "NOT CHECKED - select one or more bodies first",
        )

    def show(pairs):  # analyse_bodies now ends through `then` (2D.2); it used to return the pairs
        findings, total, unchecked = [], 0, []
        for obj, result in pairs:
            if result is None or not (result.succeeded or result.needs_review):
                unchecked.append("%s: %s" % (obj.Label, getattr(result, "message", "no document")))
                continue
            payload = {"artifacts": [{"kind": a.kind, "payload": a.payload} for a in result.artifacts]}
            total += len(_findings_of(payload))
            findings.extend(filter_findings(payload, wanted))
        checked = len(objects) - len(unchecked)
        summary = analysis_summary(kind, len(findings), checked, unchecked, total)
        show_inspect_payload(
            title,
            {
                "status": "checked" if checked else "not checked",
                "bodies": [obj.Name for obj in objects],
                "showing": f"{len(findings)} of {total} findings",
                "findings": findings,
            },
            summary,
        )

    analyse_bodies(objects, show)
    return None


def _build(window):  # pragma: no cover - requires a GUI session
    """Construct the dock and its widgets, once."""
    QtCore, QtGui = _qt()

    dock = QtGui.QDockWidget(tr("FoamCAD Inspect"), window)
    dock.setObjectName(DOCK_NAME)
    body = QtGui.QWidget(dock)
    layout = QtGui.QVBoxLayout(body)

    selector = QtGui.QComboBox(body)
    for spec in _specs():
        selector.addItem(tr(spec.summary), spec.query_id)  # BUG-2459: shown in the interface language
    layout.addWidget(selector)

    # BUG-2660: the parameter rows are built the first time a query declares one (`_ensure_field`), not here: the
    # dock's first sizeHint polishes every widget under it against the window's style sheet, and building all rows
    # for every query made that one turn 797 ms in a sweep (QueryCapabilities declares none of them).
    form = QtGui.QFormLayout()
    fields = {}
    layout.addLayout(form)

    header = QtGui.QLabel("", body)
    header.setWordWrap(True)
    header.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
    header.setSizePolicy(QtGui.QSizePolicy.Preferred, QtGui.QSizePolicy.Maximum)
    header.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    layout.addWidget(header)

    tree = QtGui.QTreeWidget(body)
    tree.setColumnCount(len(_COLUMNS))
    tree.setHeaderLabels([tr(c) for c in _COLUMNS])
    tree.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
    tree.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
    details = QtGui.QCheckBox(tr("Show technical details"), body)
    details.toggled.connect(tree.setVisible)
    layout.addWidget(details)
    tree.hide()
    layout.addWidget(tree, 1)  # D-B090-8: the shown table takes the free height
    layout.addStretch(1)
    spacer = layout.count() - 1
    details.toggled.connect(lambda shown: layout.setStretch(spacer, 0 if shown else 1))

    buttons = QtGui.QHBoxLayout()
    ask_button = QtGui.QPushButton(tr("Ask"), body)
    copy_button = QtGui.QPushButton(tr("Copy JSON"), body)
    buttons.addWidget(ask_button)
    buttons.addWidget(copy_button)
    layout.addLayout(buttons)

    dock.setWidget(body)
    dock._foamcad_selector = selector
    dock._foamcad_ask = ask_button
    dock._foamcad_fields = fields
    dock._foamcad_body = body
    dock._foamcad_form = form
    dock._foamcad_header = header
    dock._foamcad_tree = tree
    dock._foamcad_details = details
    dock._foamcad_result = None

    selector.currentIndexChanged.connect(lambda *_: _on_query_changed(dock))
    ask_button.clicked.connect(lambda: refresh_query_panel(dock))
    # TI-E-017: a finding row selects the edges/faces it names in the model.
    tree.itemClicked.connect(lambda item, _column: _select_finding(item))
    copy_button.clicked.connect(lambda: _copy_json(dock))
    _show_fields(dock)
    dock._foamcad_document = FoamApp.ActiveDocument
    dock._foamcad_generation = 0
    dock._foamcad_answer_generation = 0

    class DocumentObserver:
        def changed(self, obj, *_args):
            document = getattr(obj, 'Document', obj)
            if document is dock._foamcad_document:
                dock._foamcad_generation += 1

        slotChangedObject = changed
        slotCreatedObject = changed
        slotDeletedObject = changed
        slotUndoDocument = changed
        slotRedoDocument = changed

    observer = DocumentObserver()
    FoamApp.addDocumentObserver(observer)
    dock.destroyed.connect(lambda *_: FoamApp.removeDocumentObserver(observer))
    dock._foamcad_change_observer = observer

    def invalidate_other_document():
        current = FoamApp.ActiveDocument
        same_document = current is dock._foamcad_document
        if same_document and dock._foamcad_generation == dock._foamcad_answer_generation:
            return
        _query_jobs().cancel()  # BUG-2653: a measurement for the old state would only be dropped when it lands
        dock._foamcad_document = current
        dock._foamcad_answer_generation = dock._foamcad_generation
        dock._foamcad_result = None
        dock._foamcad_payload = None
        tree.clear()
        header.setText(tr("Model changed. Click Ask to refresh this inspection.") if same_document
                       else tr("Document changed. Select an inspection and click Ask to update."))
        if not same_document:  # M7 D-B046-5: the revision boxes list the new document's revisions
            for key in ("left", "right", "revision"):
                if key in dock._foamcad_fields:
                    dock._foamcad_fields[key][1].setEditText("")
            if current is not None and dock._foamcad_selector.isEnabled():
                _fill_revisions(dock)

    timer = QtCore.QTimer(dock)
    timer.timeout.connect(invalidate_other_document)
    timer.start(250)
    dock._foamcad_document_timer = timer
    return dock


#: BUG-2660: the parameter rows in form order. A key ``<param>_from_<how>`` is a helper row shown with ``<param>``.
_FIELD_ORDER = ("target", "target_from_selection", "density", "density_from_preset", "target_from_follow", "left",
                "right", "revision", "release_class")


def _add_row(dock, key, label_text, widget, tip=""):  # pragma: no cover - requires a GUI session
    """Insert *key*'s row at its place in `_FIELD_ORDER`, whatever rows exist already."""
    _QtCore, QtGui = _qt()
    label = QtGui.QLabel(label_text, dock._foamcad_body)
    if tip:
        widget.setToolTip(tip)
        label.setToolTip(tip)
    if not widget.objectName():  # BUG-3656: each field can be named by assistive tools and ui_state
        widget.setObjectName("FoamCADInspect_" + key)
    if label_text:
        widget.setAccessibleName(label_text)
    fields = dock._foamcad_fields
    index = sum(1 for k in fields if _FIELD_ORDER.index(k) < _FIELD_ORDER.index(key))
    dock._foamcad_form.insertRow(index, label, widget)
    fields[key] = (label, widget)
    return widget


def _target_rows(dock):  # pragma: no cover - requires a GUI session
    _QtCore, QtGui = _qt()
    body = dock._foamcad_body
    target = QtGui.QLineEdit(body)
    target.setPlaceholderText(tr("Object or Object.FaceN"))
    _add_row(
        dock,
        "target",
        tr("Target"),
        target,
        tr("The object or subelement to measure. 'From selection' fills this from "
        "the 3D view."),
    )
    from_selection = QtGui.QPushButton(tr("From selection"), body)
    _add_row(dock, "target_from_selection", "", from_selection)
    from_selection.clicked.connect(lambda: _fill_from_selection(dock))
    follow = QtGui.QCheckBox(tr("Follow the selection"), body)
    follow.setObjectName("FoamCADInspectFollow")
    follow.setChecked(True)
    _add_row(dock, "target_from_follow", "", follow, tr("Re-measure whenever the 3D selection changes"))
    _follow_selection(dock, follow)


def _density_rows(dock):  # pragma: no cover - requires a GUI session
    _QtCore, QtGui = _qt()
    body = dock._foamcad_body
    density = QtGui.QLineEdit(body)
    density.setPlaceholderText(tr("e.g. 7850 (a plain number is kg/m3) or 7.85 g/cm3"))  # BUG-3649
    _add_row(
        dock,
        "density",
        tr("Density"),
        density,
        tr("Mass properties (mass, inertia) need a density: kg/m3 as a number, or "
        "a value with a unit. Blank uses the object's material, if it has one."),
    )
    density.editingFinished.connect(lambda: refresh_query_panel(dock))  # A4-14: not only on Return
    # PLAN-021 A4-14: a density can be chosen, not only typed; the choice fills the field with a unit.
    preset = QtGui.QComboBox(body)
    preset.setObjectName("FoamCADDensityPreset")
    preset.addItem(tr("Choose a material..."), "")
    for name, value in density_presets():
        preset.addItem("%s (%s)" % (tr(name), value), value)  # i18n-ok: layout
    _add_row(dock, "density_from_preset", tr("Material"), preset, tr("Fill Density with a common material's density"))

    def chosen(index):
        value = preset.itemData(index)
        if value:
            density.setText(value)
            refresh_query_panel(dock)

    preset.currentIndexChanged.connect(chosen)


def _revision_row(key, label_text, tip):
    def build(dock):  # pragma: no cover - requires a GUI session
        _QtCore, QtGui = _qt()
        combo = QtGui.QComboBox(dock._foamcad_body)
        combo.setEditable(True)
        _add_row(dock, key, tr(label_text), combo, tr(tip))

    return build


def _release_class_row(dock):  # pragma: no cover - requires a GUI session
    _QtCore, QtGui = _qt()
    release_class = QtGui.QComboBox(dock._foamcad_body)
    _add_row(dock, "release_class", tr("Release class"), release_class, tr("Blank lists every row."))
    _fill_release_classes(release_class)
    # D-B090-3: the counts follow the chosen class (they stayed on the previous answer until Ask)
    release_class.currentIndexChanged.connect(lambda *_: refresh_query_panel(dock))


_ANCESTRY_TIP = ("The list is the head's ancestry, which is what the read side "  # i18n-ok: tr() in _revision_row
                 "reports. A revision on another branch can be pasted in.")
_FIELD_BUILDERS = {  # parameter -> builder of its row(s)
    "target": _target_rows,
    "density": _density_rows,
    "left": _revision_row("left", "Left revision", _ANCESTRY_TIP),  # i18n-ok: tr() in _revision_row
    "right": _revision_row("right", "Right revision", _ANCESTRY_TIP),  # i18n-ok: tr() in _revision_row
    "revision": _revision_row(
        "revision", "Revision", "Blank reads the head. The answer always states which revision it used."  # i18n-ok
    ),
    "release_class": _release_class_row,
}


def _ensure_field(dock, name):  # pragma: no cover - requires a GUI session
    """BUG-2660: *name*'s ``(label, widget)``, building its row(s) the first time it is wanted."""
    if name not in dock._foamcad_fields:
        _FIELD_BUILDERS[name](dock)
    return dock._foamcad_fields[name]


def _fill_release_classes(combo):  # pragma: no cover - requires a GUI session
    """Offer the release classes the capability registry defines, plus 'any'."""
    combo.addItem(tr("(any)"), "")
    try:
        from foamcad.capability.registry import ReleaseClass  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - the filter is a convenience, not the query
        return
    for value in ReleaseClass:
        combo.addItem(tr(value.value), value.value)


def _current_query(dock):  # pragma: no cover - requires a GUI session
    return dock._foamcad_selector.itemData(dock._foamcad_selector.currentIndex())


def _spec_for(query_id):
    for spec in _specs():
        if spec.query_id == query_id:
            return spec
    return None


def _show_fields(dock):  # pragma: no cover - requires a GUI session
    """Show only the parameters the selected query declares.

    Driven by the spec's own `params`, so a query that gains a parameter gains
    a widget without this file learning about it -- and a widget that has no
    parameter behind it can never be shown, which is how a panel comes to send
    something the dispatcher will reject.
    """
    query_id = _current_query(dock)
    spec = _spec_for(query_id)
    declared = {name for name, _ in (spec.params if spec else ())}
    for name in sorted(declared & set(_FIELD_BUILDERS), key=_FIELD_ORDER.index):
        _ensure_field(dock, name)
    for key, (label, widget) in dock._foamcad_fields.items():
        wanted = key.split("_from_")[0] in declared
        label.setVisible(wanted)
        widget.setVisible(wanted)

    if "left" in declared or "revision" in declared:
        _fill_revisions(dock)


def _on_query_changed(dock):  # pragma: no cover - requires a GUI session
    _show_fields(dock)
    refresh_query_panel(dock)


def _fill_revisions(dock):  # pragma: no cover - requires a GUI session
    """Populate the revision combos from the dependency model's ancestry.

    Asked rather than walked. `RevisionGraph` is right there behind the Facade
    and reading it here would be one line -- and it would be a second, unversioned
    view of revision history living in a dock widget.
    """
    dock._foamcad_revisions_of = _active_document_name()
    result = ask("QUERY.DEPENDENCIES")
    if result is None or not result.answered:
        return
    revisions = result.payload.get("revision", {})
    ancestry = list(revisions.get("ancestry", []))
    head = revisions.get("head", "")
    if head and head not in ancestry:
        ancestry.insert(0, head)

    for key in ("left", "right", "revision"):
        if key not in dock._foamcad_fields:  # BUG-2660: a row the query does not declare is not built
            continue
        _, combo = dock._foamcad_fields[key]
        previous = combo.currentText()
        combo.clear()
        if key == "revision":
            combo.addItem("")  # blank means "the head", per the read models
        combo.addItems(ancestry)
        # M7 D-B046-5 / D-B036-9: a revision of another document (the model shown before) is not kept
        if previous and previous in ancestry:
            combo.setEditText(previous)
        elif key == "left" and len(ancestry) > 1:
            combo.setCurrentIndex(1)  # the head's parent, the usual comparison
        elif key == "right" and ancestry:
            combo.setCurrentIndex(0)


def _active_document_name() -> str:  # pragma: no cover - requires a GUI session
    import FoamApp  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    return document.Name if document is not None else ""


def _fill_from_selection(dock, followed=False):  # pragma: no cover - requires a GUI session
    """Put the first picked reference in the target box.

    Reading the 3D selection is interaction, which is the GUI's own job. What
    the reference *means* is still resolved by `QUERY.GEOMETRY_PROPERTIES`.
    """
    targets = selection_targets()
    if not targets:
        dock._foamcad_header.setText(tr("nothing is selected in the 3D view"))
        return
    _, widget = _ensure_field(dock, "target")
    widget.setText(targets[0])
    refresh_query_panel(dock, followed=followed)


def _params(dock):  # pragma: no cover - requires a GUI session
    """The visible parameter widgets, as query parameters.

    Blank values are dropped rather than sent as empty strings: the dispatcher
    treats `""` as absent for required parameters and the read models treat a
    missing revision as "the head", so an empty widget must mean the same.
    """
    query_id = _current_query(dock)
    spec = _spec_for(query_id)
    params = {}
    for name, _required in spec.params if spec else ():
        entry = dock._foamcad_fields.get(name)
        if entry is None:
            continue
        widget = entry[1]
        if hasattr(widget, "currentText"):
            value = widget.currentText()
            data = widget.itemData(widget.currentIndex()) if not widget.isEditable() else None
            if data is not None:
                value = data
        else:
            value = widget.text()
        value = str(value).strip()
        if value:
            params[name] = value
    return params


def refresh_query_panel(dock=None, followed=False):  # pragma: no cover - requires a GUI session
    """Ask the selected query and render its answer (``followed``: asked on its own, BUG-4107)."""
    QtCore, QtGui = _qt()
    if dock is None:
        import FoamGui  # noqa: PLC0415

        window = FoamGui.getMainWindow()
        dock = window.findChild(QtGui.QDockWidget, DOCK_NAME) if window else None
        if dock is None:
            return None

    query_id = _current_query(dock)
    # D-B036-9: the revision lists were filled for the model open when the query was chosen; the ribbon button and
    # Ask on another model now read that model's revisions first
    if (("left" in dock._foamcad_fields or "revision" in dock._foamcad_fields)
            and getattr(dock, "_foamcad_revisions_of", None) != _active_document_name()):
        _fill_revisions(dock)
    tree = dock._foamcad_tree
    tree.clear()
    dock._foamcad_result = None
    dock._foamcad_payload = None
    measure_zone._use_user_units()  # noqa: SLF001 - BUG-3650: headlines follow a unit system changed since startup

    params = _params(dock)
    if query_id == "QUERY.GEOMETRY_PROPERTIES" and not params.get("target"):
        dock._foamcad_header.setText(tr("Select one body, face or edge, then click From selection."))
        return None
    if query_id in MEASURED_QUERIES:
        query_jobs = _query_jobs()  # BUG-2653: large shapes are measured in a worker
        query_jobs.cancel()  # a newer ask supersedes the request in flight
        # A pass right after an answer landed that still misses a shape asks once more; it never measures here, so a
        # shape that changed meanwhile cannot put the whole measurement back on the GUI thread (BUG-2658).
        again = query_jobs.landed_for(_dock_state(dock), getattr(dock, "_foamcad_measured", None))
        tries = getattr(dock, "_foamcad_measure_tries", 0) + 1 if again else 0
        dock._foamcad_measured = None
        dock._foamcad_measure_tries = tries
        collecting = query_jobs.Measurements(query_jobs.jobs(), collect=True)
        result = ask(query_id, measurements=collecting, followed=followed, **params)
        if result is not None and collecting.missing:  # the answer holds stand-ins: never shown
            if tries >= MEASURE_TRIES:
                dock._foamcad_header.setText(tr("The model kept changing while it was measured. Click Ask to try again."))
                return None
            dock._foamcad_followed = followed  # BUG-4107: the re-ask after measuring keeps the follow
            _measure_then_refresh(dock, collecting.missing, collecting.wants)
            return None
    else:
        result = ask(query_id, **params)
    if result is None:
        dock._foamcad_header.setText(
            tr("%s: no active document. The read models describe a document's "
            "product state; there is nothing to describe.") % query_id
        )
        return None

    dock._foamcad_result = result
    dock._foamcad_document = FoamApp.ActiveDocument
    dock._foamcad_answer_generation = getattr(dock, '_foamcad_generation', 0)
    dock._foamcad_header.setToolTip("\n".join(_header_lines(result)))
    dock._foamcad_header.setText("\n".join(_summary_lines(result)))
    if not result.answered:
        # Deliberately no rows. An empty tree under a refusal would read as
        # "the answer is nothing", which is a different and false claim (§3.10).
        return result

    payload = {k: v for k, v in result.payload.items() if k not in _HEADER_KEYS}
    _render(tree, payload)
    for column in range(len(_COLUMNS)):
        tree.resizeColumnToContents(column)
    return result


def _query_jobs():  # pragma: no cover - requires a GUI session
    try:
        from . import query_jobs  # noqa: PLC0415
    except ImportError:  # flat module path
        import query_jobs  # type: ignore[no-redef]  # noqa: PLC0415
    return query_jobs


def _dock_state(dock):  # pragma: no cover - requires a GUI session
    return (FoamApp.ActiveDocument, getattr(dock, "_foamcad_generation", 0), _current_query(dock), repr(_params(dock)))


def _measure_then_refresh(dock, missing, wants=None):  # pragma: no cover - requires a GUI session
    """Measure *missing* (stamp -> shape; what each lacks in *wants*, BUG-2658) in the worker lane, then ask
    again if nothing changed meanwhile."""
    token = _dock_state(dock)
    count = len(missing)
    dock._foamcad_header.setText(tr("Measuring %d large shape(s) in the background...") % count)
    # The tree stays empty and Ask stays usable: a newer ask cancels this one.
    dock._foamcad_document = token[0]
    dock._foamcad_answer_generation = token[1]

    def landed(asked, ok, message):
        try:
            current = _dock_state(dock)
        except RuntimeError:  # the dock was closed meanwhile
            return
        if not _query_jobs().landed_for(current, asked):
            dock._foamcad_header.setText(tr("Model changed while measuring. Click Ask to refresh this inspection."))
            return
        if not ok:
            dock._foamcad_header.setText(tr("Background measurement failed: %s. Click Ask to try again.") % message)
            return
        dock._foamcad_measured = asked
        refresh_query_panel(dock, followed=getattr(dock, "_foamcad_followed", False))

    _query_jobs().submit(missing, token, landed, wants)


def _summary_lines(result):
    """Readable result with every refusal and warning retained."""
    title = result.query_id.removeprefix('QUERY.').replace('_', ' ').capitalize()
    lines = [title]
    provenance = result.provenance
    if provenance is not None:
        lines.append(str(provenance.document or tr('(unnamed)')))
        if not provenance.is_head:
            lines.append(tr('Historical result — not the current model'))
    if result.refusal is not None:
        lines.append(result.refusal.message)
        if result.refusal.remedy:
            lines.append(result.refusal.remedy)
    elif result.failed:
        lines.append(result.message)
    lines.extend(tr('Warning: {warning}').format(warning=plain_message(warning)) for warning in result.warnings)
    if result.answered:
        lines.extend(_headlines(result.query_id, result.payload))
    return lines


def _header_lines(result):
    """The envelope, in words: status, model, provenance, warnings, headlines.

    Pure, and unit-tested outside Qt for that reason -- this is where a result
    could most easily be made to read as more certain than it is.
    """
    status = result.status.value
    lines = [tr("%s -- %s (model %s v%d)") % (
        result.query_id, status, result.model or tr("(none)"), result.model_version
    )]

    provenance = result.provenance
    if provenance is not None and provenance.revision:
        if provenance.is_head:
            lines.append(
                tr("document %s, revision %s (head)")
                % (provenance.document or tr("(unnamed)"), provenance.revision)
            )
        else:
            # A historical answer presented as current is §3.11's failure in
            # miniature, so the panel says which one it is holding.
            lines.append(
                tr("document %s, revision %s -- HISTORICAL; the head is %s")
                % (
                    provenance.document or tr("(unnamed)"),
                    provenance.revision,
                    provenance.head_revision or tr("(unknown)"),
                )
            )

    if result.refusal is not None:
        lines.append(tr("refused (%s): %s") % (result.refusal.reason.value, result.refusal.message))
        if result.refusal.remedy:
            lines.append(tr("remedy: %s") % result.refusal.remedy)
    elif result.failed:
        lines.append(tr("failed: %s") % result.message)

    for warning in result.warnings:
        lines.append(tr("warning: %s") % warning)

    if result.answered:
        lines.extend(_headlines(result.query_id, result.payload))
    return lines


def _headlines(query_id, payload):
    """Restate the payload's own honesty-critical fields, above the fold.

    Adds no judgement. Every string below is a count or a flag the read model
    put in the payload; the panel's contribution is deciding which ones a user
    must not have to scroll to find. The unbound-provider notes are worded the
    way `read_models` words them, because "nothing has reported using this" and
    "nothing uses this" are different claims and only the first is earned.
    """
    counts = payload.get("counts", {}) or {}
    lines = []

    if query_id == "QUERY.DOCUMENT_INVENTORY":
        lines.append(
            tr("%s object(s), %s top-level, %s named, %s invalid, %s awaiting recompute")
            % (
                counts.get("objects", 0), counts.get("top_level", 0),
                counts.get("named", 0), counts.get("invalid", 0),
                counts.get("touched", 0),
            )
        )
    elif query_id == "QUERY.GEOMETRY_PROPERTIES":
        shape = payload.get("shape", {}) or {}
        head = (payload.get("target", ""), shape.get("solid_count", 0), shape.get("face_count", 0))
        volume = shape.get("volume_mm3")
        if volume is None:
            lines.append(tr("%s: %s solid(s), %s face(s), volume %s mm^3") % (*head, volume))
        else:  # BUG-3650: in the unit system in force, as the status chip and Measure read it
            lines.append(in_units(tr("%s: %s solid(s), %s face(s), volume %s mm^3") % (*head, "%s"),
                                  tr("%s: %s solid(s), %s face(s), volume %s") % (*head, "%s"), volume, "volume", 6))
        edge, vertex = payload.get("edge"), payload.get("vertex")
        if edge:  # BUG-4107: a picked edge is measured, not refused
            lines.append(tr("%s: %s, length %.3f mm") % (edge.get("reference", ""), edge.get("curve_type", ""),
                                                       edge.get("length_mm", 0.0)))
        if vertex:
            lines.append(tr("%s: at (%s) mm") % (vertex.get("reference", ""),
                                                 ", ".join("%.3f" % v for v in vertex.get("point_mm", ()))))
        if not payload.get("faces"):
            lines.append(tr("no per-face geometry was readable for this target"))
        if "mass_properties" in payload:
            # TD-L5-012: mass needs a density, which the Density field supplies.
            lines.extend(mass_lines(payload.get("mass_properties") or {})
                         or [tr("no mass: enter a density (or assign a material) and Ask again")])
    elif query_id == "QUERY.CURRENT_SELECTION":
        lines.append(
            tr("%s entry(ies): %s face(s), %s edge(s), %s named, %s unresolved")
            % (
                counts.get("entries", 0), counts.get("faces", 0),
                counts.get("edges", 0), counts.get("named", 0),
                counts.get("unresolved", 0),
            )
        )
        lines.append(tr(
            "this is your live GUI selection, not a stored property of the "
            "model: it has no headless equivalent"
        ))
    elif query_id == "QUERY.SEMANTIC_REGIONS":
        pending = payload.get("pending_review", []) or []
        lines.append(
            tr("%s region(s) in this revision, %s published, %s empty")
            % (counts.get("regions", 0), counts.get("published", 0), counts.get("empty", 0))
        )
        if pending:
            lines.append(tr("%d region(s) awaiting a human review decision") % len(pending))
    elif query_id == "QUERY.DEPENDENCIES":
        stale = payload.get("stale", []) or []
        lines.append(
            tr("publishable: %s; %d stale artifact(s): %s")
            % (payload.get("publishable"), len(stale), ", ".join(stale)) if stale else
            tr("publishable: %s; %d stale artifact(s)") % (payload.get("publishable"), len(stale))
        )
    elif query_id == "QUERY.VALIDATION":
        lines.append(
            tr("publishable: %s; %s blocking, %s warning(s)")
            % (payload.get("publishable"), counts.get("blocking", 0),
               counts.get("warnings", 0))
        )
        not_run = payload.get("gates_not_run", []) or []
        if not_run:
            # A clear panel must not read as "everything was checked". M7 D-B046-7: said as checks this panel
            # leaves to Validate Package, not as finding ids
            lines.append(tr("Not checked here (Publish > Validate Package checks them): %s")
                         % ", ".join(tr(_GATE_WORDS.get(gate, gate)) for gate in not_run))
    elif query_id == "QUERY.CAPABILITIES":
        lines.append(
            tr("%s operation(s): %s available here, %s certified")
            % (counts.get("operations", 0), counts.get("available", 0),
               counts.get("certified", 0))
        )
        unbound = payload.get("unbound_v1_operations", []) or []
        blockers = payload.get("gate_blockers", []) or []
        if unbound:
            lines.append(
                tr("%d V1 operation(s) the matrix declares are not bound in this "
                   "runtime") % len(unbound)
            )
        if blockers:
            lines.append(tr("%d gate blocker(s) recorded in the matrix") % len(blockers))
    elif query_id == "QUERY.REVISION_COMPARISON":
        relationship = payload.get("relationship", {}) or {}
        lines.append(
            tr("changed: %s; common ancestor %s")
            % (payload.get("changed"), relationship.get("common_ancestor") or tr("(none)"))
        )
    elif query_id == "QUERY.PUBLICATION_STATUS":
        readiness = payload.get("readiness", {}) or {}
        lines.append(
            tr("%s publication(s); the head is publishable: %s (%s blocking)")
            % (counts.get("publications", 0), readiness.get("publishable"),
               readiness.get("blocking_count", 0))
        )
        if readiness.get("externally_modified"):
            lines.append(tr("the head has been modified outside the Facade (§3.5 class 3)"))
    elif query_id == "QUERY.JOB_STATUS":
        journal = payload.get("journal", {}) or {}
        lines.append(
            tr("%s job(s), %s journal entry(ies)")
            % (counts.get("jobs", 0), counts.get("journal_entries", 0))
        )
        if not payload.get("provider_bound"):
            lines.append(tr(
                "no job service is bound: the journal below is what this "
                "runtime can evidence, not a complete job history"
            ))
        if journal.get("ungoverned_mutations"):
            lines.append(tr("the journal records mutations that did not go through the Facade"))
        if journal.get("external_mutations"):
            lines.append(tr("the journal records external mutations"))
    return lines


def _render(parent, value, key=""):  # pragma: no cover - requires a GUI session
    """Put `value` under `parent`, following the payload's own structure.

    Recursive and total: every leaf reaches a row (a long list's later rows when
    its "more" row is opened). See the module docstring for why this is
    structure-driven rather than a per-model column list.
    """
    _, QtGui = _qt()
    if not key and isinstance(parent, QtGui.QTreeWidget) and getattr(parent, "_foamcad_rest", None):
        parent._foamcad_rest.clear()  # the cleared tree's "more" rows are gone (BUG-2577)

    if isinstance(value, dict):
        item = QtGui.QTreeWidgetItem(parent, [key, ""]) if key else parent
        target = finding_selection(value) if key else None
        if target is not None:
            QtCore, _ = _qt()
            item.setData(0, QtCore.Qt.UserRole, "%s|%s" % (target[0], ",".join(target[1])))
            item.setToolTip(0, "Click to select this finding's geometry")
        for name in value:
            _render(item, value[name], name)
        if key and isinstance(item, QtGui.QTreeWidgetItem):
            item.setExpanded(True)
        return item

    if isinstance(value, (list, tuple)):
        item = QtGui.QTreeWidgetItem(parent, ["%s (%d)" % (key, len(value)), ""])
        holds_finding = any(finding_selection(entry) is not None for entry in value)
        _render_rows(item, value, 0, len(value) if holds_finding else _CHUNK_ROWS)
        return item

    return QtGui.QTreeWidgetItem(parent, [key, _text(value)])


#: BUG-2577: a list renders this many rows, then a "more" row whose expansion renders the next ones. Curve Analysis
#: of a body reports ~70 rows per edge for thousands of edges; building them all up front held the GUI 83 s. A list
#: of findings renders whole, so `_reveal_findings` can open every finding row.
_CHUNK_ROWS = 50


def _render_rows(item, value, start, count):  # pragma: no cover - requires a GUI session
    """Rows ``start`` .. ``start + count`` of the list ``value`` under ``item``; the rest wait behind a "more" row."""
    _, QtGui = _qt()
    stop = min(len(value), start + count)
    for index in range(start, stop):
        entry = value[index]
        if isinstance(entry, dict):
            _render(item, entry, _label_for(entry, index))
        else:
            QtGui.QTreeWidgetItem(item, ["[%d]" % index, _text(entry)])
    if stop < len(value):
        more = QtGui.QTreeWidgetItem(item, [tr("... {count} more").format(count=len(value) - stop), ""])
        more.setChildIndicatorPolicy(QtGui.QTreeWidgetItem.ShowIndicator)
        tree = item.treeWidget()
        rest = getattr(tree, "_foamcad_rest", None)
        if rest is None:
            rest = tree._foamcad_rest = {}
            tree.itemExpanded.connect(lambda expanded: _expand_rest(tree, expanded))
        rest[id(more)] = (more, value, stop)


def _expand_rest(tree, item):  # pragma: no cover - requires a GUI session
    """A "more" row was opened: render the next rows under it (BUG-2577)."""
    entry = tree._foamcad_rest.pop(id(item), None)
    if entry is not None and entry[0] is item:
        _render_rows(item, entry[1], entry[2], _CHUNK_ROWS)


def _label_for(record, index):
    """A name for one record in a list, or its index if it carries none."""
    for candidate in _LABEL_KEYS:
        value = record.get(candidate)
        if value:
            return str(value)
    return "[%d]" % index


def _text(value):
    """A scalar as display text, distinguishing absent from empty.

    `None` is rendered as `(none)` rather than as a blank cell. In these
    payloads `None` means "not measured" -- an unrecomputed shape has no
    volume -- and a blank cell reads as zero.
    """
    if value is None:
        return tr("(none)")
    if isinstance(value, bool):
        return tr("true") if value else tr("false")
    return str(value)


def _copy_json(dock):  # pragma: no cover - requires a GUI session
    """Put the whole result envelope on the clipboard.

    The envelope, not the payload: an answer separated from its revision and
    its warnings is the thing that gets pasted into a bug report and believed.
    """
    import json  # noqa: PLC0415

    _, QtGui = _qt()
    result = dock._foamcad_result
    payload = getattr(dock, "_foamcad_payload", None)
    if result is None and payload is None:
        user_error(tr("[FoamCAD] Copy JSON: there is no answer to copy yet\n"))
        return
    title = result.query_id if result is not None else getattr(dock, "_foamcad_payload_title", "")
    try:
        if result is not None:
            text = json.dumps(result.to_dict(), indent=2, sort_keys=True, default=str)
        else:
            # An operation result (Measure, Interference...) shown here has no
            # query envelope; copy the payload the dock rendered (TD-L5-014).
            text = payload_json(title, payload)
    except Exception as exc:  # noqa: BLE001 - a payload we cannot serialise
        user_error(tr("[FoamCAD] could not serialise the answer: %s\n") % exc)
        return
    QtGui.QApplication.clipboard().setText(text)
    FoamApp.Console.PrintMessage(
        "[FoamCAD] %s: answer copied to the clipboard\n" % title
    )
