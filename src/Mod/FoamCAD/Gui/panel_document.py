# SPDX-License-Identifier: LGPL-2.1-or-later
"""Dock panels for the document family and its four stragglers.

Same rule as `Gui/panel.py`, restated because it is the only rule that matters
here: **a panel renders and interacts, it never decides.** Every number below
was measured behind the Facade -- by the importer's diagnosis, by the query
layer's revision comparison, by the defeature handler's own plan -- and every
mutation leaves through `commands.invoke` or `commands_document.preview`.

Five panels:

    show_import_report            what an import actually produced (8.2, 3.8)
    show_revision_compare_panel   DOC.REVISION.COMPARE, as a diff (16.2)
    show_assembly_place_panel     CAD.ASSEMBLY.PLACE, exact entry (6.6)
    show_sketch_constrain_panel   CAD.SKETCH.CONSTRAIN, exact entry (6.2)
    show_defeature_rule_panel     PREP.DEFEATURE.RULE, preview first (10.3)

Qt is imported lazily and defensively throughout, as in `panel.py`: this module
must be importable in a GUI-less session, and a Qt failure must never take the
workbench down.
"""

from __future__ import annotations

import FoamApp
import FoamGui

from foamcad.facade import LifecycleState, Quantity
from foamcad.facade.dispatch import undo_label

try:
    from .commands import invoke, session
    from .commands_document import (
        IMPORT_UNITS,
        artifact,
        capability,
        describe_operation_record,
        preview,
    )
    from .panel import _dock, _find_dock, _qt, follow_document
except ImportError:  # pragma: no cover - depends on FoamCAD's sys.path
    from commands import invoke, session
    from commands_document import (
        IMPORT_UNITS,
        artifact,
        capability,
        describe_operation_record,
        preview,
    )
    from panel import _dock, _find_dock, _qt, follow_document
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from .number_box import number_spin_box
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]


def _monospace(widget):  # pragma: no cover - requires a GUI session
    """Fixed-pitch, because every panel here renders aligned numbers."""
    _, QtGui = _qt()
    font = QtGui.QFont("Courier New")
    font.setStyleHint(QtGui.QFont.TypeWriter)
    widget.setFont(font)
    return widget


# ==========================================================================
# The import report (8.2 steps 6-10, 3.8)
# ==========================================================================
#
# 8.2 makes an import a ten-step workflow ending in a healing proposal, and the
# importer performs all ten. What was missing was anybody telling the user the
# answers. The failure this panel exists to prevent is specific and it is in the
# matrix in as many words: IGES "frequently produces open shells" and STL is
# "no exact geometry; tessellation only". A user who imports either and is shown
# nothing believes they have a solid, and finds out at publication -- which is
# the latest and most expensive moment for that discovery.
#
# So the panel leads with what arrived, in the diagnosis's own vocabulary:
# `classification` is one of solid / open_shell / surface / invalid / empty, and
# it was decided by `foamcad.prep.diagnose`, not here.


def show_import_report(operation_id, path, result):  # pragma: no cover - GUI session
    """Render one import's report into the Import Report dock.

    Called after the import, with whatever `invoke` returned -- including None
    (no active document) and a refusal. A failed import must land here too: an
    empty panel after a failed import reads as "nothing was imported and that
    is fine", and the message says which of the two it was.

    D29 (BUG-3796): a clean import (every body a valid closed solid, no warning) does not open the dock, which
    would narrow the 3D view; one status-line message says so, and an already open dock is refreshed in place.
    """
    text = import_report_text(operation_id, path, result)
    if not import_report_needed(result):
        try:
            from .statusbar import user_message
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from statusbar import user_message  # type: ignore[no-redef]
        user_message(clean_import_message(result))
        dock = _find_dock("FoamCADImportReport")
        if dock is None or not dock.isVisible():
            return dock
    else:
        shown = _find_dock("FoamCADImportReport")
        shown = shown is not None and shown.isVisible()
        dock = _import_report_dock()
        if not shown:  # D-B025-5: opened by the import; it closes when the next tool opens (options_host)
            dock._foamcad_opened_by_import = True
    dock._foamcad_text.setPlainText(text)
    dock._foamcad_document = getattr(FoamApp.ActiveDocument, "Name", None)
    return dock


def import_report_needed(result) -> bool:
    """D29 (BUG-3796): whether an import's report opens on its own: no result, no report, a review, a warning,
    a failure, nothing imported, or a body that is not a valid closed solid (or has a warning finding)."""
    if result is None or getattr(result, "needs_review", False) or getattr(result, "warnings", None):
        return True
    payload = artifact(result, "import_report")
    if not payload or not getattr(result, "succeeded", False) or not payload.get("inventory"):
        return True
    for entry in payload.get("inventory", []):
        if entry.get("classification") != "solid" or not entry.get("is_valid") or not entry.get("is_closed"):
            return True
        if any(f.get("severity") in ("warning", "blocking_error") for f in entry.get("findings", [])):
            return True
    return False


def clean_import_message(result) -> str:
    """D29 (BUG-3796): the one status-line message of a clean import."""
    count = len((artifact(result, "import_report") or {}).get("objects", []))
    return tr("[FoamCAD] Imported %d object(s), all clean solids; Repair > Import Report shows the details\n") % count


#: What the Import Report says before anything was imported (TI-E-016).
IMPORT_REPORT_EMPTY = (
    "No import in this session yet.\n\n"
    "Use File > Import (STEP, IGES, BREP or STL). The report of what arrived "
    "-- solids, open shells, free edges and the healing proposal -- appears "
    "here."
)


def _import_report_dock():  # pragma: no cover - requires a GUI session
    """Get or create the Import Report dock, showing the empty state if new."""
    _, QtGui = _qt()

    dock, body, is_new = _dock("FoamCADImportReport", tr("FoamCAD Import Report"))
    if is_new:
        layout = QtGui.QVBoxLayout(body)
        text = QtGui.QTextEdit(body)
        text.setReadOnly(True)
        _monospace(text)
        layout.addWidget(text)
        dock._foamcad_text = text
        text.setPlainText(tr(IMPORT_REPORT_EMPTY))
    return dock


def toggle_import_report():  # pragma: no cover - requires a GUI session
    """Repair > Import Report: toggle the dock, creating it empty (TI-E-016).

    The dock used to exist only after an import, so the button reported "no
    dock answers to FoamCADImportReport" in a fresh session.
    """
    existing = _find_dock("FoamCADImportReport")
    doc = FoamApp.ActiveDocument
    name = getattr(doc, "Name", None)
    if existing is not None and existing.isVisible() and (
            name is None or getattr(existing, "_foamcad_document", None) == name):
        existing.hide()
        return existing
    dock = _import_report_dock()
    dock._foamcad_opened_by_import = False  # D-B025-5: the user's own report stays open
    if name is not None and getattr(dock, "_foamcad_document", None) != name:
        # L5-016: a saved document reads the record its import saved.
        dock._foamcad_text.setPlainText(document_import_report_text(doc))
        dock._foamcad_document = name
    return dock


#: What the Import Report says for a document no FoamCAD import produced.
IMPORT_REPORT_NOT_IMPORTED = "This document was not imported; there is no import report."


def document_import_report_text(doc) -> str:
    """The Import Report for *doc*, from the record its import saved (L5-016)."""
    from types import SimpleNamespace  # noqa: PLC0415

    from foamcad.prep.import_record import records  # noqa: PLC0415

    if doc is None:
        return tr(IMPORT_REPORT_EMPTY)
    found = records(doc)
    if not found:
        return tr(IMPORT_REPORT_NOT_IMPORTED)
    blocks = []
    for record in found:
        result = SimpleNamespace(
            artifacts=[SimpleNamespace(kind="import_report",
                                       payload=record.get("import_report") or {})],
            warnings=list(record.get("warnings") or ()),
            message="", needs_review=False,
            status=SimpleNamespace(value="COMMITTED"),
        )
        blocks.append(import_report_text(
            record.get("operation_id", ""), record.get("path", ""), result))
    return ("\n\n" + "-" * 60 + "\n\n").join(blocks)


def import_report_text(operation_id, path, result) -> str:
    """The report, as text. Separated from the widget so it can be tested.

    Nothing in here inspects geometry. `classification`, `solids`, `free_edges`
    and the findings all come out of the `import_report` artifact the handler
    built from `foamcad.prep.diagnose`; the volume and the extent likewise.
    """
    row = capability(operation_id)
    lines = ["%s" % operation_id, tr("File: %s") % path, ""]

    # The format's declared limitation, read off the matrix row rather than
    # restated here, so it cannot drift away from the certification record.
    #
    # A missing registry is announced rather than skipped. For an availability
    # question, failing closed means answering "no"; for a *disclosure* it means
    # the opposite -- silence reads as "this format has no limitations", which
    # is the one thing that must never be implied by accident (3.10).
    if row is None:
        lines += [
            tr("Known limitation of this format: UNAVAILABLE -- the Capability "
               "Assurance Matrix could not be read, so this import's recorded "
               "limitations cannot be shown."),
            "",
        ]
    elif row.known_limitations:
        lines += [tr("Known limitation of this format: %s") % row.known_limitations, ""]
    lines += [tr("Units: %s") % (IMPORT_UNITS.get(operation_id) or tr("unknown")), ""]

    if result is None:
        lines.append(tr("No active document: nothing was imported."))
        return "\n".join(lines)

    payload = artifact(result, "import_report")
    if not payload:
        # No report artifact means the import did not reach the inventory step.
        # Reported as a refusal with the handler's own reason: a panel that went
        # quiet here would read as "the file was fine and empty".
        lines += [
            tr("The import did NOT produce geometry (%s).") % result.status.value,
            result.message or "",
        ]
        for warning in result.warnings:
            lines.append(tr("  warning: %s") % warning)
        return "\n".join(lines)

    if result.needs_review:
        # The geometry arrived; the revision is in review. Both facts, because
        # either one alone misleads.
        lines += [
            tr("The import committed and entered REVIEW: %s") % (result.message or ""),
            "",
        ]

    lines += [
        tr("Imported %d object(s), %d bytes:")
        % (len(payload.get("objects", [])), payload.get("size_bytes", 0)),
        "",
    ]
    for entry in payload.get("inventory", []):
        lines += inventory_lines(entry)

    translation = payload.get("mesh_translation")
    if translation:
        lines += [
            "",
            tr("Mesh translation: %d triangle(s) from %d vertex(es).")
            % (translation.get("triangles", 0), translation.get("vertices", 0)),
        ]

    # TI-D-005: what the Import options changed, stated beside the inventory.
    options = payload.get("import_options") or {}
    if options.get("scale"):
        lines += [
            "",
            tr("Units correction: every imported shape was scaled by %g about the "
               "origin, as requested in the import options.") % options["scale"],
        ]
    if options.get("merged"):
        lines += [
            "",
            tr("Merged %d imported object(s) into one body, as requested.")
            % options["merged"],
        ]

    if payload.get("structure") is not None:
        def _groups(nodes):
            return sum(1 + _groups(n["children"]) for n in nodes if "children" in n)
        lines += [
            "",
            tr("Assembly structure kept: %d group(s) from the file's products; "
               "every body is named after its product.") % _groups(payload["structure"]),
        ]

    proposal = payload.get("healing_proposal") or []
    lines += ["", tr("Healing proposal -- OFFERED, NOT APPLIED:")]
    if proposal:
        lines += ["  %s" % finding for finding in proposal]
        lines.append(tr(
            "  Run Prepare > Heal, Sew or Cap Openings to act on these. "
            "Nothing was repaired on import."
        ))
    else:
        lines.append(tr("  none: no finding here has an automatic repair."))

    if result.warnings:
        lines += ["", tr("Warnings:")]
        lines += ["  %s" % warning for warning in result.warnings]
    return "\n".join(lines)


def inventory_lines(entry: dict) -> list:
    """One imported object's diagnosis, with the solid/shell verdict first.

    `classification` leads because it is the answer to the question the user did
    not know to ask. "Block: open_shell" is the sentence that stops an IGES
    import being mistaken for a watertight part four workflow steps later.
    """
    box_note = ""
    closed_shell = not entry.get("solids") and entry.get("faces") and entry.get("free_edges") == 0
    if closed_shell:  # D-B026-3: no free edge, so not "NOT closed"; it is a shell, and a shell holds no volume
        box_note = tr("   <-- closed shell(s), not a solid: no volume until Sew or Convert to solid makes one")
    elif not entry.get("is_closed"):
        box_note = tr("   <-- NOT closed: this is not a watertight solid")

    lines = [
        "  %s: %s%s" % (entry.get("entity", "?"), entry.get("classification", "?"), box_note),
        tr("      valid=%s  solids=%s  shells=%s  faces=%s  free edges=%s")
        % (
            entry.get("is_valid"),
            entry.get("solids"),
            entry.get("shells"),
            entry.get("faces"),
            entry.get("free_edges"),
        ),
        (tr("      volume=none (not a solid)   area=%s mm2") % entry.get("area_mm2") if closed_shell else
         tr("      volume=%s mm3   area=%s mm2") % (entry.get("volume_mm3"), entry.get("area_mm2"))),
    ]
    for finding in entry.get("findings", []):
        if finding.get("severity") in ("warning", "blocking_error"):
            lines.append(
                "      [%s] %s: %s"
                % (finding["severity"], finding["id"], finding["explanation"])
            )
            if finding.get("suggested_action"):
                lines.append("           -> %s" % finding["suggested_action"])
    return lines


# ==========================================================================
# Revision comparison (DOC.REVISION.COMPARE; 15.3, 16.2)
# ==========================================================================
#
# The command is DOC.REVISION.COMPARE and it is what the button runs. But its
# artifact is one revision's inventory and measurements -- a *side*, not a diff
# -- because 16.2 records per revision and the handler's own docstring says a
# geometric diff belongs elsewhere.
#
# Showing the user two lists and letting their eyes do the subtraction would be
# the console dump this panel exists to avoid, and computing the difference here
# would be the second implementation 3.5 forbids. There is already a certified
# one: QUERY.REVISION_COMPARISON, whose read model knows that a region which
# kept its identity and changed its faces is a membership change rather than a
# region change. So the panel runs the committed command and renders the
# committed query, and owns neither.


_COMPARE_COLUMNS = ("What", "Before", "After")


def show_revision_compare_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the Revision Comparison dock."""
    QtCore, QtGui = _qt()

    dock, body, is_new = _dock("FoamCADRevisionCompare", tr("FoamCAD Revision Comparison"))
    if is_new:
        layout = QtGui.QVBoxLayout(body)

        form = QtGui.QFormLayout()
        baseline = QtGui.QComboBox(body)
        form.addRow(tr("Compare from"), baseline)
        against = QtGui.QComboBox(body)
        form.addRow(tr("Compare to"), against)
        layout.addLayout(form)

        tree = QtGui.QTreeWidget(body)
        tree.setColumnCount(len(_COMPARE_COLUMNS))
        tree.setHeaderLabels([tr(c) for c in _COMPARE_COLUMNS])
        tree.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
        layout.addWidget(tree)

        # CF-10: the diff coloured on the bodies themselves.
        colour = QtGui.QCheckBox(tr("Colour the difference in the viewport"), body)
        colour.setObjectName("FoamCADRevisionColourDiff")
        colour.setChecked(True)
        colour.setToolTip(tr("Added bodies green, changed bodies amber; removed bodies and the previous "
                          "position of moved ones as dashed boxes (red, amber)"))
        layout.addWidget(colour)

        status = QtGui.QLabel("", body)
        status.setWordWrap(True)
        layout.addWidget(status)

        buttons = QtGui.QHBoxLayout()
        for label, slot in (
            ("Refresh revisions", lambda: _load_revisions(dock)),
            ("Compare", lambda: _compare_revisions(dock)),
        ):
            button = QtGui.QPushButton(tr(label), body)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        layout.addLayout(buttons)

        dock._foamcad_baseline = baseline
        dock._foamcad_against = against
        dock._foamcad_tree = tree
        dock._foamcad_status = status
        dock._foamcad_colour = colour
        dock._foamcad_last_diff = None
        colour.toggled.connect(lambda on: _show_revision_colours(dock, on))
        from .dock_style import on_closed  # noqa: PLC0415

        on_closed(dock, lambda: _show_revision_colours(dock, False))

    _install_panel_observer()
    _load_revisions(dock)
    follow_document("FoamCADRevisionCompare", _follow_revision_dock)  # D-B027-4
    return dock


def _follow_revision_dock(dock):  # pragma: no cover - requires a GUI session
    """D-B027-4: another document in front: its revisions are listed and the earlier document's result goes."""
    shown_for = getattr(dock, "_foamcad_doc_name", None)
    if _sync_revision_dock(dock):
        dock._foamcad_tree.clear()
        dock._foamcad_last_diff = None
        if shown_for and shown_for in FoamApp.listDocuments():  # its colours go with the result
            try:
                from . import analysis_overlay  # noqa: PLC0415
            except ImportError:
                import analysis_overlay  # type: ignore[no-redef]  # noqa: PLC0415
            analysis_overlay.clear(shown_for, "revision")


def _sync_revision_dock(dock):  # pragma: no cover - requires a GUI session
    """Reload the combos when the active document is not the one they list.

    TD-L7-024: revision ids belong to one document's journal; after a
    document switch the old ids are refused by the comparison query.
    """
    name = getattr(FoamApp.ActiveDocument, "Name", None)
    if getattr(dock, "_foamcad_doc_name", None) != name:
        _load_revisions(dock)
        return True
    return False


def revision_choices(facade) -> list:
    """Revisions this document has produced, newest last, as (id, label).

    Read from the operation journal, which is public on the Facade and is the
    16.1 record of what happened. Not from the revision graph: the graph is the
    Facade's private collaborator, and a panel reaching into it to populate a
    combo box would be exactly the traversal 15.9 exists to remove.

    A revision appears once, labelled with the command that produced it, which
    is what makes the list navigable -- "rev_01J...B7H1A" identifies a revision
    and tells a user nothing about which one it was.
    """
    seen = {}
    order = []
    for entry in facade.journal:
        rev = str(entry.revision)
        if rev in seen:
            continue
        # M7 D-B027-2: the step's words ("Revision Create: baseline"), not its operation id and ULID
        label = undo_label(entry.command_id).replace("FoamCAD: ", "", 1)
        note = entry.params.get("label") if isinstance(entry.params, dict) else None
        if note:
            label = "%s: %s" % (label, note)
        seen[rev] = label
        order.append(rev)

    head = str(facade.head)
    if head not in seen:
        order.append(head)
        seen[head] = tr("current")
    return [(rev, "%d. %s" % (number, seen[rev])) for number, rev in enumerate(order, 1)]


def default_baseline(facade, choices) -> int:
    """The row to compare the newest revision with: the one before the last step a person made. BUG-4902: the scene
    is set up as a step of its own after the first body, so the row before the newest showed an empty difference."""
    scene = {str(entry.revision) for entry in facade.journal if entry.command_id == "CAD.SCENE.ENSURE"}
    last = len(choices) - 1
    while last > 1 and choices[last][0] in scene:
        last -= 1
    return last - 1


def _load_revisions(dock):  # pragma: no cover - requires a GUI session
    """Fill both combo boxes from the journal, defaulting to the last step."""
    document = FoamApp.ActiveDocument
    dock._foamcad_doc_name = getattr(document, "Name", None)
    if document is None:
        for combo in (dock._foamcad_baseline, dock._foamcad_against):
            combo.clear()
        dock._foamcad_status.setText(tr("no active document"))
        return []

    facade = session(document)
    choices = revision_choices(facade)
    for combo in (dock._foamcad_baseline, dock._foamcad_against):
        combo.clear()
        for rev, label in choices:
            combo.addItem(label, rev)

    # Default to "what did the last operation change": the one before it
    # against the newest. A default of head-against-head would compare a
    # revision with itself and render an empty diff, which reads as "nothing
    # changed" rather than as "you have not chosen anything yet".
    if len(choices) >= 2:
        dock._foamcad_baseline.setCurrentIndex(default_baseline(facade, choices))
    dock._foamcad_against.setCurrentIndex(len(choices) - 1)
    dock._foamcad_status.setText(
        tr("%d revision(s) in this document's journal") % len(choices)
    )
    return choices


def _compare_revisions(dock):  # pragma: no cover - requires a GUI session
    """Run the committed command, then render the committed query's diff."""
    QtCore, QtGui = _qt()
    tree = dock._foamcad_tree
    tree.clear()

    document = FoamApp.ActiveDocument
    if document is None:
        dock._foamcad_status.setText(tr("no active document"))
        return None
    _sync_revision_dock(dock)

    # 3.5: the button's operation is DOC.REVISION.COMPARE, and it runs. The
    # query below reads; it does not replace the command.
    invoke("DOC.REVISION.COMPARE")

    left = dock._foamcad_baseline.currentData()
    right = dock._foamcad_against.currentData()
    if not left or not right:
        dock._foamcad_status.setText(tr("choose two revisions to compare"))
        return None

    payload, message = revision_diff(session(document), left, right)
    if payload is None:
        dock._foamcad_status.setText(tr("comparison refused: %s") % message)
        return None

    for label, node in diff_rows(payload):
        item = QtGui.QTreeWidgetItem(tree, [label, "", ""])
        for row in node:
            QtGui.QTreeWidgetItem(item, list(row))
        item.setExpanded(True)
    for column in range(len(_COMPARE_COLUMNS)):
        tree.resizeColumnToContents(column)

    dock._foamcad_last_diff = payload
    _show_revision_colours(dock, dock._foamcad_colour.isChecked())

    relationship = payload.get("relationship", {})
    ancestor = relationship.get("common_ancestor")
    found = dock._foamcad_baseline.findData(ancestor) if ancestor else -1
    dock._foamcad_status.setText(
        tr("common ancestor %s; %s")
        % (
            # M7 D-B027-3: the revision's name in the lists, not its identifier
            dock._foamcad_baseline.itemText(found) if found >= 0 else (ancestor or tr("none")),
            tr("the same revision -- nothing to diff")
            if payload.get("identical_revision")
            else tr("%d body change(s), %d measurement change(s)")
            % (
                len(payload["body_inventory"]["added"])
                + len(payload["body_inventory"]["removed"])
                + len(payload["body_inventory"]["changed"]),
                len(payload["measurements"]["added"])
                + len(payload["measurements"]["removed"])
                + len(payload["measurements"]["changed"]),
            ),
        )
    )
    return payload


def _show_revision_colours(dock, on):  # pragma: no cover - requires a GUI session
    """Paint (on) or remove (off) the last comparison's colour diff on the active document's bodies."""
    document = FoamApp.ActiveDocument
    if document is None:
        return None
    try:
        from . import analysis_overlay  # noqa: PLC0415
    except ImportError:
        import analysis_overlay  # type: ignore[no-redef]  # noqa: PLC0415
    payload = getattr(dock, "_foamcad_last_diff", None)
    if not on or not payload or payload.get("identical_revision"):
        analysis_overlay.clear(document.Name, "revision")
        return None
    _overlay, counts = analysis_overlay.show_revision(document, payload["body_inventory"],
                                                      payload.get("face_diff"))
    dock._foamcad_colour_counts = counts
    dock._foamcad_colour.setToolTip(
        tr("Coloured: %(added)d added (green), %(changed)d changed (amber); %(per_face)d per face ("
        "changed faces amber, new faces green, unchanged grey); %(removed)d removed, "
        "%(ghosts)d dashed ghost box(es)") % counts)
    return counts


def revision_diff(facade, left, right):
    """Ask QUERY.REVISION_COMPARISON for the diff. Returns (payload, message).

    Built per call rather than cached: `query_facade` reads the Facade's live
    collaborators, so a stale one would answer about a document state that no
    longer exists -- and 3.11 forbids presenting a stale answer as current.
    """
    from foamcad.facade import Actor, Source  # noqa: PLC0415
    from foamcad.query import QueryStatus, query_facade  # noqa: PLC0415

    answer = query_facade(facade).ask(
        "QUERY.REVISION_COMPARISON",
        actor=Actor.USER,
        source=Source.GUI,
        left=str(left),
        right=str(right),
    )
    if answer.status is not QueryStatus.ANSWERED:
        return None, kernel_words(answer.message)
    return answer.payload, kernel_words(answer.message)


def _number(value) -> str:
    return "%g" % round(float(value), 3)


def value_text(value) -> str:
    """D-B027-3: a compared value in words and units, not a dictionary's text.

    A body's record (label, type, placement, bounding box, volume) reads "Plate: 60 x 40 x 10 mm, volume
    24000 mm³, at (0, 0, 0)"; any other value is shown as it is.
    """
    if not isinstance(value, dict):
        return value if isinstance(value, str) else str(value)
    parts = []
    box = value.get("bbox")
    if isinstance(box, (list, tuple)) and len(box) == 6:
        parts.append(tr("%s x %s x %s mm") % tuple(_number(box[i + 3] - box[i]) for i in range(3)))
    if value.get("volume") is not None:
        parts.append(tr("volume %s mm³") % _number(value["volume"]))
    placement = value.get("placement")
    if isinstance(placement, (list, tuple)) and len(placement) >= 3:
        parts.append(tr("at (%s, %s, %s)") % tuple(_number(v) for v in placement[:3]))
    label = str(value.get("label") or "")
    text = ", ".join(parts) or tr("no shape")
    return "%s: %s" % (label, text) if label else text


def diff_rows(payload: dict) -> list:
    """Group the comparison payload into (section, [(what, before, after)]).

    Rendering only. Every judgement -- what counts as changed, what counts as a
    membership change rather than a region change -- was made by the read model.
    """
    sections = []
    for title, key in (
        (tr("Bodies"), "body_inventory"),
        (tr("Measurements"), "measurements"),
        (tr("Parameters"), "parameters"),
    ):
        block = payload.get(key, {}) or {}
        rows = []
        for name, value in (block.get("added") or {}).items():
            rows.append((name, "—", value_text(value)))
        for name, value in (block.get("removed") or {}).items():
            rows.append((name, value_text(value), "—"))
        for change in block.get("changed") or []:
            rows.append((change["name"], value_text(change["before"]), value_text(change["after"])))
        sections.append((("%s (%d)" % (title, len(rows))), rows))

    operations = payload.get("operations", {}) or {}
    sections.append(
        (
            tr("Operations (%d added)") % len(operations.get("added", [])),
            [(tr("count"), str(operations.get("count_before")), str(operations.get("count_after")))]
            + [(op, "—", tr("added")) for op in operations.get("added", [])],
        )
    )

    regions = payload.get("regions", {}) or {}
    region_rows = [(sem, "—", tr("added")) for sem in regions.get("added", [])]
    region_rows += [(sem, tr("present"), "—") for sem in regions.get("removed", [])]
    for change in regions.get("membership_changed", []):
        region_rows.append(
            (
                # 12.18: identity kept, faces moved. Naming it a membership
                # change rather than a region change is the read model's call
                # and the whole point of asking it.
                tr("%s (membership)") % change["display_name"],
                tr("%d member(s)") % change["member_count_before"],
                tr("%d member(s)") % change["member_count_after"],
            )
        )
    sections.append((tr("Named regions (%d)") % len(region_rows), region_rows))

    validation = payload.get("validation_status", {}) or {}
    sections.append(
        (
            tr("Validation"),
            [(tr("status"), str(validation.get("before")), str(validation.get("after")))],
        )
    )
    return sections


# ==========================================================================
# Assembly placement (CAD.ASSEMBLY.PLACE, 6.6)
# ==========================================================================
#
# Exact entry, for the reason 5.1's creation panel gives: a toolbar button that
# places a component at a hardcoded coordinate is a default with a correction
# workflow, and for a placement there is no plausible default at all.
#
# No millimetre arithmetic here either. The unit string rides in the Quantity
# and `foamcad.cad.units` resolves it, which is why the panel can offer inches
# without knowing what an inch is.

_LENGTH_UNITS = ("mm", "cm", "m", "in", "ft")  # i18n-ok: unit symbols
_ANGLE_UNITS = ("deg", "rad")  # i18n-ok: unit symbols


def show_assembly_place_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the component placement dock."""
    QtCore, QtGui = _qt()

    dock, body, is_new = _dock("FoamCADAssemblyPlace", tr("FoamCAD Place Component"))
    _install_panel_observer()
    if not is_new:
        tool_guidance.renew_note(dock._foamcad_note)  # BUG-4718: built once, so follow the setting now
        _reset_place_panel(dock)  # M7 D-B052-1: a reopened tool starts from the component as it is now
        _sync_place_panel(dock)
        _focus_place(dock)
        return dock

    layout = QtGui.QVBoxLayout(body)
    form = QtGui.QFormLayout()

    position = {}
    for axis in ("x", "y", "z"):
        spin = number_spin_box(body)
        spin.setObjectName("FoamCADPlace_position_" + axis)  # BUG-3473: addressable by the input tools
        spin.setDecimals(4)
        spin.setRange(-1.0e6, 1.0e6)
        form.addRow(tr("Position %s") % axis.upper(), spin)
        position[axis] = spin

    length_unit = QtGui.QComboBox(body)
    length_unit.addItems(list(_LENGTH_UNITS))
    form.addRow(tr("Position units"), length_unit)

    rotation = number_spin_box(body)
    rotation.setDecimals(4)
    rotation.setRange(-3600.0, 3600.0)
    form.addRow(tr("Rotate by"), rotation)
    # BUG-2988: PLACE's relative_rotation key (on: turn the current orientation; off: set it absolutely)
    relative = QtGui.QCheckBox(tr("Add to the current rotation"), body)
    relative.setObjectName("FoamCADPlace_relative_rotation")
    relative.setChecked(True)
    # M7 D-B052-3: on by default here (Rotate by goes back to 0 after Done, so Done never re-turns), while the
    # operation's relative_rotation key defaults to off; the tooltip names the difference
    relative.setToolTip(tr("On (the panel default): Rotate by turns the current orientation; it goes back to 0 "
                           "after Done.\nOff: Rotate by sets the orientation about the axis in the chosen "
                           "frame (the default of the operation's relative_rotation key for scripts and the "
                           "agent)."))
    form.addRow(tr("Rotation"), relative)

    angle_unit = QtGui.QComboBox(body)
    angle_unit.addItems(list(_ANGLE_UNITS))
    form.addRow(tr("Rotation units"), angle_unit)

    axis_box = QtGui.QComboBox(body)
    axis_box.addItems(["X", "Y", "Z"])
    axis_box.setCurrentIndex(2)
    # Any direction can be typed as "x, y, z" (e.g. "0, 1, 1" for a 45 deg arm).
    axis_box.setEditable(True)
    axis_box.setToolTip(tr("X, Y, Z, or any direction typed as x, y, z"))
    form.addRow(tr("Rotation axis"), axis_box)
    frame = _choice_combo(body)
    frame.addItems(["Local", "World", "Reference"])  # i18n-ok: _choice_combo draws tr(word) and reads back the word (BUG-2459)
    form.addRow(tr("Coordinate frame"), frame)
    reference = QtGui.QComboBox(body)
    form.addRow(tr("Reference object"), reference)
    anchor = {}
    for axis in ("x", "y", "z"):
        spin = number_spin_box(body)
        spin.setDecimals(4)
        spin.setRange(-1.0e6, 1.0e6)
        form.addRow(tr("Anchor offset {axis}").format(axis=axis.upper()), spin)
        anchor[axis] = spin
    layout.addLayout(form)

    dock._foamcad_note = disclosure = QtGui.QLabel(body)
    tool_guidance.set_note(
        disclosure, tr("The position replaces the current one; it is not added to it."),
        tr("Placement is a live property, so this stays editable afterwards. The "
        "position replaces the component's current one; it is not added to it. "
        "Local coordinates are relative to the owning assembly; World "
        "coordinates include every rotated parent. Reference uses the chosen "
        "object's origin and axes. The anchor offset is in component-local "
        "coordinates; Position places that anchor in the selected frame."))
    disclosure.setWordWrap(True)
    layout.addWidget(disclosure)

    use_current = QtGui.QPushButton(tr("Use current anchor position"), body)
    use_current.setToolTip(tr("Fill Position XYZ from the selected component and anchor"))
    layout.addWidget(use_current)

    status = QtGui.QLabel(tr("select a component in the 3D view"), body)
    status.setObjectName("FoamCADPlaceStatus")  # BUG-3473: ui_state lists a ...Status label as a panel message
    status.setWordWrap(True)
    layout.addWidget(status)

    buttons = QtGui.QHBoxLayout()
    preview_button = QtGui.QPushButton(tr("Preview"), body)
    place = QtGui.QPushButton(tr("Done"), body)  # BUG-3380: always usable; it commits the values shown
    cancel = QtGui.QPushButton(tr("Cancel"), body)  # BUG-2869 / D9: Done (left), Cancel (right)
    buttons.addWidget(preview_button)
    buttons.addWidget(place)
    buttons.addWidget(cancel)
    layout.addLayout(buttons)
    preview_button.clicked.connect(lambda: _preview_place_component(dock))
    place.clicked.connect(lambda: _place_component(dock))
    cancel.clicked.connect(lambda: _escape_tool_dock(dock))
    dock._foamcad_commit_button = place  # Enter in the dock or the 3D view presses Done (panel.commit_tool_dock)

    dock._foamcad_position = position
    dock._foamcad_length_unit = length_unit
    dock._foamcad_rotation = rotation
    dock._foamcad_relative = relative
    dock._foamcad_fields = {"position_x": position["x"], "position_y": position["y"], "position_z": position["z"],
                            "rotation": rotation, "relative_rotation": relative, "axis": axis_box, "frame": frame,
                            "reference": reference, "anchor_x": anchor["x"], "anchor_y": anchor["y"],
                            "anchor_z": anchor["z"]}
    dock._foamcad_angle_unit = angle_unit
    dock._foamcad_axis = axis_box
    dock._foamcad_frame = frame
    dock._foamcad_reference = reference
    dock._foamcad_anchor = anchor
    dock._foamcad_status = status
    dock._foamcad_place = place
    dock._foamcad_previewed = None
    # Live preview (TD-L4-007): every edit re-previews after a short pause, so
    # typing a coordinate does not run one preview per keystroke.
    timer = QtCore.QTimer(dock)
    timer.setSingleShot(True)
    timer.setInterval(300)
    timer.timeout.connect(lambda: dock.isVisible() and _preview_place_component(dock))
    dock._foamcad_preview_timer = timer
    use_current.clicked.connect(lambda: _use_current_anchor(dock))
    for widget in (*position.values(), *anchor.values(), rotation):
        widget.valueChanged.connect(lambda *_: _place_edited(dock))
    relative.toggled.connect(lambda *_: _place_edited(dock))
    for widget in (length_unit, angle_unit, axis_box, frame, reference):
        widget.currentIndexChanged.connect(lambda *_: _place_edited(dock))
    axis_box.editTextChanged.connect(lambda *_: _place_edited(dock))
    # BUG-3380 (D9 C03): a click on empty canvas places at the values shown, like Done, and the dock stays open.
    from .assembly_card_host import _EscapeRevert, empty_click_filter  # noqa: PLC0415
    empty_click_filter(dock, dock.isVisible, lambda: _canvas_place(dock), "place")
    # BUG-3473 (D9 C11): a key a number box refuses ('abc') is explained on the status line, as on the cards
    keys = _EscapeRevert(dock).make_filter()
    for widget in (*position.values(), *anchor.values(), rotation):
        widget.installEventFilter(keys)
    dock._foamcad_key_filter = keys
    _sync_place_panel(dock)
    _focus_place(dock)
    return dock


def _focus_place(dock):  # pragma: no cover - GUI session
    """W3-E (D9): the opened Place dock takes the keyboard in Position X, so one Esc closes it and Enter places
    (the ribbon button that opened it kept the focus, and keys there reached no tool)."""
    QtCore, _ = _qt()
    field = (getattr(dock, "_foamcad_fields", None) or {}).get("position_x")

    def focus():
        try:
            if field is not None and dock.isVisible():
                field.setFocus(QtCore.Qt.OtherFocusReason)
        except RuntimeError:  # closed meanwhile
            pass

    QtCore.QTimer.singleShot(0, focus)


def _escape_tool_dock(dock):  # pragma: no cover - GUI session
    from .panel import escape_tool_dock  # noqa: PLC0415

    escape_tool_dock(dock)  # drops the preview and closes the dock (one Esc does the same)


def _refresh_place_references(dock):  # pragma: no cover - GUI session
    """List the active document's placeable objects, keeping the choice."""
    combo = dock._foamcad_reference
    current = combo.currentText()
    document = FoamApp.ActiveDocument
    names = ([obj.Name for obj in document.Objects if hasattr(obj, "Placement")]
             if document is not None else [])
    combo.blockSignals(True)
    try:
        combo.clear()
        combo.addItem("")
        combo.addItems(names)
        combo.setCurrentIndex(names.index(current) + 1 if current in names else 0)
    finally:
        combo.blockSignals(False)


def _reset_place_panel(dock):  # pragma: no cover - GUI session
    """M7 D-B052-1: forget the last use: rotation and anchor offset 0, the first frame, no reference, no status,
    and no loaded target, so `_sync_place_panel` loads the component's present position."""
    for spin in (dock._foamcad_rotation, *dock._foamcad_anchor.values()):
        spin.blockSignals(True)
        spin.setValue(0.0)
        spin.blockSignals(False)
    for combo in (dock._foamcad_frame, dock._foamcad_reference):
        combo.blockSignals(True)
        combo.setCurrentIndex(0)
        combo.blockSignals(False)
    dock._foamcad_status.setText("")
    dock._foamcad_target = object()  # matches no selection: the next sync loads
    dock._foamcad_edited = False


def _sync_place_panel(dock):  # pragma: no cover - GUI session
    """Start from the current document and selection (TD-L4-007, V2-N5).

    Runs when the panel opens and when the document or selection changes. A
    new document clears the previous one's pose and reference list; exactly
    one selected component loads its current anchor position and previews it.
    """
    document = FoamApp.ActiveDocument
    name = getattr(document, "Name", None)
    selection = [obj for obj in FoamGui.Selection.getSelection()
                 if document is not None and getattr(obj, "Document", None) is document]
    target = selection[0].Name if len(selection) == 1 else None
    new_document = name != getattr(dock, "_foamcad_doc_name", None)
    if not new_document and target == getattr(dock, "_foamcad_target", None):
        # M7 D-B052-1: an undo or redo moved the component and nothing was typed since: load it again
        if target is None or getattr(dock, "_foamcad_edited", False) or not getattr(dock, "_foamcad_reload", False):
            return False
    dock._foamcad_reload = False
    dock._foamcad_doc_name = name
    dock._foamcad_target = target
    dock._foamcad_status.setProperty("foamcadState", "")  # a new component: the old reason is done
    _invalidate_place_preview(dock)
    if new_document:
        _refresh_place_references(dock)
        if document is not None:  # BUG-2583: warm the preview lane now, not on the first pick
            _preview_jobs().prime(document, tool=True)
    if target is None:
        if new_document:
            for spin in (*dock._foamcad_position.values(), dock._foamcad_rotation):
                spin.blockSignals(True)
                spin.setValue(0.0)
                spin.blockSignals(False)
        dock._foamcad_status.setText(tr("select a component in the 3D view")
                                     if document is not None else tr("no active document"))
        return True
    dock._foamcad_rotation.blockSignals(True)
    dock._foamcad_rotation.setValue(0.0)  # M7 D-B052-1: "Rotate by" turns from the place just loaded
    dock._foamcad_rotation.blockSignals(False)
    if _use_current_anchor(dock) is not False:
        _schedule_place_preview(dock)
    dock._foamcad_edited = False  # loading the anchor is not the user's edit
    return True


def _place_edited(dock):  # pragma: no cover - GUI session
    dock._foamcad_edited = True
    dock._foamcad_status.setProperty("foamcadState", "")  # an edit ends a refused key's reason (BUG-3473)
    return _schedule_place_preview(dock)


def _place_says(dock, text):
    """BUG-3473: the reason a refused key gave stays on the status line until the next edit; a preview that lands
    later does not paint over it."""
    status = dock._foamcad_status
    if status.property("foamcadState") != "invalid":
        status.setText(text)


def place_canvas_commit_allowed(edited) -> bool:
    """BUG-3380: like Pull, an empty canvas click commits only a value changed since the last commit."""
    return bool(edited)


def _canvas_place(dock):  # pragma: no cover - GUI session
    if not place_canvas_commit_allowed(getattr(dock, "_foamcad_edited", False)):
        return "nothing changed since the last placement"
    return _place_component(dock)


def _schedule_place_preview(dock):  # pragma: no cover - GUI session
    """Invalidate now, preview once the edits pause."""
    _invalidate_place_preview(dock)
    timer = getattr(dock, "_foamcad_preview_timer", None)
    if timer is None:
        return _preview_place_component(dock)
    timer.start()
    return None


class _PanelObserver:  # pragma: no cover - GUI session
    """Keeps document-bound docks on the active document and selection."""

    def _later(self, *_args):
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, _sync_open_panels)

    addSelection = removeSelection = setSelection = clearSelection = _later
    slotActivateDocument = slotDeletedDocument = _later  # noqa: N815 - FoamCAD API
    def _undone(self, *_args):
        """M7 D-B052-1: an undo or redo moves the component; the Place panel loads it again unless values were typed."""
        place = _find_dock("FoamCADAssemblyPlace")
        if place is not None:
            place._foamcad_reload = True
        self._later()

    slotUndoDocument = slotRedoDocument = _undone  # noqa: N815 - FoamCAD API


_PANEL_OBSERVER = [None]


def _install_panel_observer():  # pragma: no cover - GUI session
    if _PANEL_OBSERVER[0] is not None:
        return _PANEL_OBSERVER[0]
    observer = _PanelObserver()
    try:
        FoamGui.Selection.addObserver(observer)
        FoamApp.addDocumentObserver(observer)
    except Exception as exc:  # noqa: BLE001 - panels still work, just not live
        FoamApp.Console.PrintWarning("FoamCAD: panel observer not installed: %s\n" % exc)
    _PANEL_OBSERVER[0] = observer
    return observer


def _sync_open_panels():  # pragma: no cover - GUI session
    compare = _find_dock("FoamCADRevisionCompare")
    if compare is not None and compare.isVisible():
        _sync_revision_dock(compare)
    place = _find_dock("FoamCADAssemblyPlace")
    if place is not None and place.isVisible():
        _sync_place_panel(place)
    rule = _find_dock("FoamCADDefeatureRule")
    if rule is not None and rule.isVisible():
        names = [obj.Name for obj in FoamGui.Selection.getSelection()]
        if defeature_selection_changed(rule, names):
            timer = getattr(rule, "_foamcad_timer", None)
            if timer is not None:
                timer.start()


def defeature_selection_changed(dock, names) -> bool:
    """BUG-2875: whether the selected objects differ from the ones the Defeature count last saw (and remember them).

    A face picked on the same body changes nothing, so the dry run is not repeated for it.
    """
    names = tuple(sorted(names))
    if getattr(dock, "_foamcad_selected", None) == names:
        return False
    dock._foamcad_selected = names
    return True


def _use_current_anchor(dock):  # pragma: no cover - GUI session
    """Set exact XYZ to the current anchor without moving the component."""
    selection = FoamGui.Selection.getSelection()
    if len(selection) != 1 or FoamApp.ActiveDocument is None:
        dock._foamcad_status.setText(tr("Select exactly one component first"))
        return
    from foamcad.cad.reference_frames import (anchor_in_frame, frame_placement,
                                              world_placement)
    target = selection[0]
    if not hasattr(target, "Placement"):  # BUG-5035: a joint, a relation, a folder or a light is picked too
        dock._foamcad_status.setText(tr("%s has no position; select a component") % target.Label)
        return False
    name = dock._foamcad_reference.currentText()
    reference = target.Document.getObject(name) if name else None
    try:
        pose = frame_placement(target, dock._foamcad_frame.currentText(), reference,
                               FoamApp.Placement, FoamApp.Vector, FoamApp.Rotation)
    except ValueError as exc:
        dock._foamcad_status.setText(kernel_words(exc))
        return
    from .manipulator import SCALES
    scale = SCALES[dock._foamcad_length_unit.currentText()]
    anchor = FoamApp.Vector(*[dock._foamcad_anchor[key].value() * scale
                              for key in ("x", "y", "z")])
    point = anchor_in_frame(world_placement(target), pose, anchor)
    for key, value in zip(("x", "y", "z"), (point.x, point.y, point.z)):
        dock._foamcad_position[key].setValue(value / scale)
    dock._foamcad_status.setText(tr("Current anchor position loaded; Preview checks the placement"))


def _invalidate_place_preview(dock):  # pragma: no cover - GUI session
    dock._foamcad_previewed = None
    dock._foamcad_asked = None  # a background preview still running answers a request no longer shown


def _placement_request(dock):  # pragma: no cover - GUI session
    selection = FoamGui.Selection.getSelection()
    doc = FoamApp.ActiveDocument
    if len(selection) != 1 or doc is None or getattr(selection[0], "Document", None) is not doc:
        dock._foamcad_status.setText(
            tr("select exactly one component to place (%d selected)") % len(selection)
        )
        return None
    unit = dock._foamcad_length_unit.currentText()
    params = dict(
        target=selection[0].Name,
        position=[
            Quantity(float(dock._foamcad_position[axis].value()), unit)
            for axis in ("x", "y", "z")
        ],
        rotation=Quantity(
            float(dock._foamcad_rotation.value()), dock._foamcad_angle_unit.currentText()
        ),
        axis=dock._foamcad_axis.currentText(),
        frame=dock._foamcad_frame.currentText(),
        relative_rotation=dock._foamcad_relative.isChecked(),
        anchor=[Quantity(float(dock._foamcad_anchor[axis].value()), unit)
                for axis in ("x", "y", "z")],
    )
    if params["frame"] == "Reference":
        params["reference"] = dock._foamcad_reference.currentText()
        if not params["reference"] or params["reference"] == selection[0].Name:
            # M7 D-B052-4: a choice still to make, said in plain words (not a refusal with the operation id)
            dock._foamcad_status.setText(tr("Choose a Reference object other than the component."))
            return None
    return selection[0], params


def _preview_jobs():
    try:
        from . import preview_jobs
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import preview_jobs  # type: ignore[no-redef]
    return preview_jobs


def _preview_place_component(dock):  # pragma: no cover - GUI session
    """Preview the exact selected occurrence and values to be committed.

    BUG-2583: the exact preview clones and tessellates the component (3.5 s per pick on the pavilion, on the
    GUI thread, and on every selection change while this dock is open), so it runs on the preview lane: the
    answer arrives in `completed`, and only the request still current when it lands may enable Done.
    """
    _invalidate_place_preview(dock)
    request = _placement_request(dock)
    if request is None:
        return None
    target, params = request
    document = FoamApp.ActiveDocument
    asked = (document, target.Name, session(document).head, params)
    dock._foamcad_asked = asked

    def completed(result):
        try:
            current = dock._foamcad_asked is asked
        except RuntimeError:  # the dock was deleted meanwhile
            return
        if current:
            _place_preview_result(dock, target, asked, result)
            done = getattr(dock, "_foamcad_preview_done", None)
            if done is not None:  # the live checks read the final outcome here (Test/job_wait.py)
                done(result)

    def pending(text):
        try:
            _place_says(dock, text)
            dock._foamcad_status.repaint()
        except RuntimeError:
            pass

    with _preview_jobs().asynchronous(completed, pending):
        result = preview("CAD.ASSEMBLY.PLACE", **params)
    if result is not None and result.status is LifecycleState.RUNNING:
        _place_says(dock, result.message)
        return result
    _place_preview_result(dock, target, asked, result)
    return result


def _place_preview_result(dock, target, asked, result):  # pragma: no cover - GUI session
    if result is not None and result.status is LifecycleState.PLANNED:
        dock._foamcad_previewed = asked
        dock._foamcad_place.setEnabled(True)
        _place_says(dock, tr("Preview ready for %s; Done commits one placement") % target.Label)
    else:
        _place_says(dock, tr("preview refused: %s") % getattr(result, "message", "no active document"))


def _place_component(dock):  # pragma: no cover - requires a GUI session
    """Commit the selection and values shown, refusing a preview the model or selection has since outdated.

    BUG-3380 (D9): Done does not wait for the live preview. With no preview answered yet (an edit restarts it)
    Done commits the values shown and the facade validates them; an answered preview whose document, target,
    revision or values no longer match is refused."""
    previewed = dock._foamcad_previewed
    _invalidate_place_preview(dock)
    request = _placement_request(dock)
    if request is None:  # the status already names what is missing
        return None
    target, params = request
    if previewed is not None:
        doc, name, head, saved_params = previewed
        if (FoamApp.ActiveDocument is not doc or target.Name != name
                or session(doc).head != head or params != saved_params):
            dock._foamcad_status.setText(tr("Selection, model, or values changed; preview again"))
            return None
    dock._foamcad_edited = False

    def done(result):   # 2D.2: once its worker ends
        from .result_text import no_change_line  # noqa: PLC0415

        quiet = no_change_line(result)  # BUG-4232: values where the part already is commit nothing
        if quiet:
            dock._foamcad_status.setText(quiet)
        elif result.succeeded:
            # M7 D-B052-2: the turn is applied: Rotate by goes back to 0 so a second Done does not turn it again
            dock._foamcad_rotation.blockSignals(True)
            dock._foamcad_rotation.setValue(0.0)
            dock._foamcad_rotation.blockSignals(False)
            dock._foamcad_status.setText(
                tr("placed %s at (%s) %s")
                % (
                    target.Label,
                    ", ".join(
                        "%g" % dock._foamcad_position[a].value() for a in ("x", "y", "z")
                    ),
                    dock._foamcad_length_unit.currentText(),
                )
            )
        else:
            dock._foamcad_status.setText(tr("refused: %s") % kernel_words(result.message))

    result = invoke("CAD.ASSEMBLY.PLACE", then=done, **params)
    if result is None:
        dock._foamcad_status.setText(tr("no active document"))
    return result


# ==========================================================================
# Constrained sketch (CAD.SKETCH.CONSTRAIN, 6.2)
# ==========================================================================


def show_sketch_constrain_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the constrained-rectangle dock."""
    QtCore, QtGui = _qt()

    dock, body, is_new = _dock("FoamCADSketchConstrain", tr("FoamCAD Constrained Sketch"))
    if not is_new:
        tool_guidance.renew_note(dock._foamcad_note)  # BUG-4718: built once, so follow the setting now
        return dock

    layout = QtGui.QVBoxLayout(body)
    form = QtGui.QFormLayout()

    fields = {}
    for name, label, default in (("width", "Width", 20.0), ("height", "Height", 10.0)):
        spin = number_spin_box(body)
        spin.setDecimals(4)
        spin.setRange(0.0001, 1.0e6)
        spin.setValue(default)
        form.addRow(tr(label), spin)
        fields[name] = spin

    unit = QtGui.QComboBox(body)
    unit.addItems(list(_LENGTH_UNITS))
    form.addRow(tr("Units"), unit)

    plane = QtGui.QComboBox(body)
    plane.addItems(["XY", "XZ", "YZ"])  # i18n-ok: plane names, read back
    form.addRow(tr("Plane"), plane)
    layout.addLayout(form)

    row = capability("CAD.SKETCH.CONSTRAIN")
    # The row's limitation is "Redundancy resolution may need user choice", and
    # its fallback is the native Sketcher in Advanced mode. Both are stated,
    # because a user whose constraints come back redundant needs to know that
    # this panel is the convenience path and not the only one (19.2).
    dock._foamcad_note = disclosure = QtGui.QLabel(body)
    tool_guidance.set_note(
        disclosure, tr("Type the size; Create makes a closed rectangle."),
        tr("Creates a closed, fully-constrained rectangle. %s The full Sketcher "
        "remains available in Advanced mode for anything this cannot express.")
        % (
            (tr("Known limitation: %s.") % row.known_limitations)
            if row is not None and row.known_limitations
            else ""
        ))
    disclosure.setWordWrap(True)
    layout.addWidget(disclosure)

    status = QtGui.QLabel("", body)
    status.setWordWrap(True)
    layout.addWidget(status)

    create = QtGui.QPushButton(tr("Create"), body)
    layout.addWidget(create)
    create.clicked.connect(lambda: _create_constrained_sketch(dock))

    dock._foamcad_fields = fields
    dock._foamcad_unit = unit
    dock._foamcad_plane = plane
    dock._foamcad_status = status
    return dock


def _create_constrained_sketch(dock):  # pragma: no cover - requires a GUI session
    unit = dock._foamcad_unit.currentText()
    # TI-C-012: inside Sketch Mode the rectangle goes into the sketch in edit.
    gui = FoamGui.activeDocument()
    in_edit = getattr(gui.getInEdit() if gui is not None else None, "Object", None)
    if in_edit is not None and str(in_edit.TypeId).startswith("Sketcher::"):
        where = {"sketch": in_edit.Name}
    else:
        where = {"plane": dock._foamcad_plane.currentText()}

    def done(result):   # 2D.2: once its worker ends
        if result.succeeded:
            # The handler warns when the sketch came back under-constrained. That
            # warning is the point of the operation, so it is repeated where the
            # user is looking rather than left in the report view.
            note = "; ".join(result.warnings) if result.warnings else tr("fully constrained")
            # BUG-1805: inside Sketch Mode nothing is created (the rectangle joins the sketch in edit), so
            # name what changed instead of printing an empty name.
            created = ", ".join(str(e.identifier) for e in result.created)
            if created:
                text = tr("created %s (%s)") % (created, note)
            else:
                changed = ", ".join(str(e.identifier) for e in result.modified) or str(where.get("sketch", "the sketch"))
                text = tr("added the rectangle to %s (%s)") % (changed, note)
            dock._foamcad_status.setText(text)
        else:
            dock._foamcad_status.setText(tr("refused: %s") % kernel_words(result.message))

    result = invoke(
        "CAD.SKETCH.CONSTRAIN",
        then=done,
        **where,
        width=Quantity(float(dock._foamcad_fields["width"].value()), unit),
        height=Quantity(float(dock._foamcad_fields["height"].value()), unit),
    )
    if result is None:
        dock._foamcad_status.setText(tr("no active document"))
    return result


# ==========================================================================
# Rule-driven defeaturing (PREP.DEFEATURE.RULE, 10.2, 10.3)
# ==========================================================================
#
# This one deletes geometry, and 10.3 sets the terms:
#
#     Report failures individually rather than failing the complete batch
#     without explanation.
#
# The handler honours that already. It emits a `defeature_plan` naming each
# rule, its threshold, how many features it matched and which faces; and when
# the removal fails it re-raises with the per-rule match counts attached. The
# panel's job is to not lose any of it -- so Preview renders the plan rule by
# rule, and a failed Apply keeps the plan on screen beside the reason.
#
# **Preview is a real DRY_RUN**, not a rehearsal written here. The dispatcher
# runs the handler inside a transaction it then aborts, so the plan on screen
# was produced by the code that would do the removal. A preview computed in the
# GUI would be a second implementation (3.5) and, worse, a second opinion.
#
# Per-feature exclusion (10.3, R4-m7): the plan lists every candidate feature
# with the faces it would remove; unticking one sends its faces as
# `exclude_faces`, and selecting a row highlights those faces on the body.
# "One size" (R4-C4) sends `size`, which every feature rule takes as its limit.

_PLAN_COLUMNS = ("Rule", "Threshold", "Matched", "Faces")

#: CF-3 rule types beyond holes and area: (facade param, label, kind, default threshold).
_EXTRA_RULES = (
    ("max_round_radius", "Remove rounds up to radius", "length", 2.0),
    ("max_chamfer_width", "Remove chamfers up to width", "length", 1.0),
    ("max_step_height", "Remove steps up to height", "length", 1.0),
    ("max_boss_diameter", "Remove bosses up to diameter", "length", 6.0),
    ("max_protrusion_height", "Remove protrusions up to height", "length", 1.0),
    ("max_emboss_depth", "Remove logos / emboss up to depth", "length", 0.5),
    ("min_aspect_ratio", "Remove thin faces, length : width at least", "number", 50.0),
)
_SENSES = ("any", "convex", "concave")  # i18n-ok: values sent to the facade


def show_defeature_rule_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the rule-driven defeaturing dock."""
    QtCore, QtGui = _qt()

    prior = _find_dock("FoamCADDefeatureRule")
    reopened = prior is not None and not prior.isVisible()
    dock, body, is_new = _dock("FoamCADDefeatureRule", tr("FoamCAD Defeature by Rule"))
    _install_panel_observer()  # BUG-2875: the count follows the selection, not only the rule widgets
    if not is_new:
        tool_guidance.renew_note(dock._foamcad_note)  # BUG-4718: built once, so follow the setting now
        if reopened:  # D-B032-5: a closed panel opened again starts from its defaults, not the last run's ticks
            _reset_defeature_panel(dock)
        return dock

    # D-B032-2: the form is taller than an 800 px screen; unscrolled, its minimum height grew the main window
    # (800 to 1035 px, 1163 after a run) and held it there. It scrolls inside the dock instead.
    scroll = QtGui.QScrollArea(dock)
    scroll.setObjectName("FoamCADDefeatureRuleScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtGui.QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    scroll.setWidget(body)
    dock.setWidget(scroll)

    layout = QtGui.QVBoxLayout(body)
    form = QtGui.QFormLayout()

    holes_on = QtGui.QCheckBox(tr("Remove holes below a diameter"), body)
    holes_on.setChecked(True)
    form.addRow("", holes_on)

    hole_diameter = number_spin_box(body)
    hole_diameter.setDecimals(4)
    hole_diameter.setRange(0.0001, 1.0e6)
    hole_diameter.setValue(6.0)
    form.addRow(tr("Maximum hole diameter"), hole_diameter)

    unit = QtGui.QComboBox(body)
    unit.addItems(list(_LENGTH_UNITS))
    form.addRow(tr("Diameter units"), unit)

    area_on = QtGui.QCheckBox(tr("Remove faces below an area"), body)
    form.addRow("", area_on)

    face_area = number_spin_box(body)
    face_area.setDecimals(4)
    face_area.setRange(0.0001, 1.0e9)
    face_area.setValue(1.0)
    # Square millimetres, and not offered in any other unit, because the
    # handler takes this one dimensionless and reads it as mm2. A unit box that
    # the handler ignored would be the millimetre/metre defect with a dropdown.
    face_area.setSuffix(" mm2")
    form.addRow(tr("Minimum face area"), face_area)

    # CF-3: the other rule types of the one Defeature tool, each a checkbox + a threshold.
    extra = {}
    for param, label, kind, default in _EXTRA_RULES:
        check = QtGui.QCheckBox(tr(label), body)
        check.setObjectName("FoamCADDefeature_" + param)
        spin = number_spin_box(body)
        spin.setDecimals(4)
        spin.setRange(0.0001, 1.0e6)
        spin.setValue(default)
        if kind == "number":
            spin.setSuffix(" : 1")
        form.addRow(check, spin)
        extra[param] = (check, spin, kind)
    sense = _choice_combo(body)
    sense.setObjectName("FoamCADDefeatureSense")
    sense.addItems(list(_SENSES))
    form.addRow(tr("Rounds and chamfers"), sense)
    keep_through = QtGui.QCheckBox(tr("Keep through holes (flow passages)"), body)
    keep_through.setObjectName("FoamCADDefeatureKeepThrough")
    form.addRow("", keep_through)
    hole_type = _choice_combo(body)
    hole_type.setObjectName("FoamCADDefeatureHoleType")
    hole_type.addItems(["any", "blind", "through"])  # i18n-ok: _choice_combo draws tr(word) and reads back the word (BUG-2459)
    hole_type.setToolTip(tr("Which holes the hole rule removes: blind ones end inside the body, through ones "
                            "pass out of it"))
    form.addRow(tr("Holes to remove"), hole_type)
    size_on = QtGui.QCheckBox(tr("One size for every feature type"), body)
    size_on.setObjectName("FoamCADDefeatureSizeOn")
    size_on.setToolTip(tr("Holes, bosses, rounds, chamfers, steps, protrusions and emboss up to this size, "
                       "each by its own measure; a threshold set above still wins over it"))
    size_spin = number_spin_box(body)
    size_spin.setObjectName("FoamCADDefeatureSize")
    size_spin.setDecimals(4)
    size_spin.setRange(0.0001, 1.0e6)
    size_spin.setValue(2.0)
    form.addRow(size_on, size_spin)
    # A6-18: the result's name, the repair policy and the deviation ceiling reach PREP.DEFEATURE.RULE.
    from foamcad.prep.policy import RepairPolicy  # noqa: PLC0415

    result_name = QtGui.QLineEdit(body)
    result_name.setObjectName("FoamCADDefeatureName")
    result_name.setPlaceholderText(tr("operation default"))
    form.addRow(tr("Result name"), result_name)
    policy = _choice_combo(body)
    policy.setObjectName("FoamCADDefeaturePolicy")
    policy.addItems([p.value for p in RepairPolicy])
    policy.setCurrentText(RepairPolicy.DECLARED_TOLERANCE.value)
    policy.setToolTip(tr("How far the defeature may move geometry; unbounded always lands in review."))
    form.addRow(tr("Repair policy"), policy)
    max_deviation = number_spin_box(body)
    max_deviation.setObjectName("FoamCADDefeatureMaxDeviation")
    max_deviation.setDecimals(4)
    max_deviation.setRange(0.0, 1.0e6)
    max_deviation.setSpecialValueText(tr("policy budget"))
    form.addRow(tr("Maximum deviation"), max_deviation)
    # PLAN-024 3-G: the working tolerance the repair runs at (0 = the policy's own).
    tolerance = number_spin_box(body)
    tolerance.setObjectName("FoamCADDefeatureTolerance")
    tolerance.setDecimals(6)
    tolerance.setRange(0.0, 1.0e6)
    tolerance.setSpecialValueText(tr("policy budget"))
    tolerance.setToolTip(tr("Sewing/fix precision the repair runs at, in the length unit above."))
    form.addRow(tr("Tolerance"), tolerance)
    layout.addLayout(form)

    count = QtGui.QLabel(tr("faces removed: select a body"), body)
    count.setObjectName("FoamCADDefeatureCount")
    layout.addWidget(count)

    table = QtGui.QTableWidget(0, len(_PLAN_COLUMNS), body)
    table.setHorizontalHeaderLabels([tr(c) for c in _PLAN_COLUMNS])
    table.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    layout.addWidget(table)

    layout.addWidget(QtGui.QLabel(tr("Features found (untick to keep one; select to see it):"), body))
    candidates = QtGui.QListWidget(body)
    candidates.setObjectName("FoamCADDefeatureCandidates")
    layout.addWidget(candidates)

    dock._foamcad_note = disclosure = QtGui.QLabel(body)  # the warning stays in view (D16)
    tool_guidance.set_note(
        disclosure, tr("Preview first; Apply DELETES the listed features."),
        tr("Preview runs the operation in dry-run and discards the result, so the "
        "plan below is what would actually be removed. Apply DELETES those "
        "features. Each rule is reported separately: one rule matching nothing, "
        "or failing, does not silently discard the others. Untick a feature in "
        "the list to keep it."))
    disclosure.setWordWrap(True)
    layout.addWidget(disclosure)

    status = QtGui.QLabel(tr("select a body, then Preview"), body)
    status.setWordWrap(True)
    layout.addWidget(status)

    buttons = QtGui.QHBoxLayout()
    preview_button = QtGui.QPushButton(tr("Preview"), body)
    apply_button = QtGui.QPushButton(tr("Apply (deletes geometry)"), body)
    # Disabled until a preview has run. 3.8 forbids silent modification, and a
    # user who has not looked at the plan has not been told anything.
    apply_button.setEnabled(False)
    buttons.addWidget(preview_button)
    buttons.addWidget(apply_button)
    layout.addLayout(buttons)

    preview_button.clicked.connect(lambda: _preview_defeature(dock))
    apply_button.clicked.connect(lambda: _apply_defeature(dock))

    dock._foamcad_holes_on = holes_on
    dock._foamcad_hole_diameter = hole_diameter
    dock._foamcad_unit = unit
    dock._foamcad_area_on = area_on
    dock._foamcad_face_area = face_area
    dock._foamcad_table = table
    dock._foamcad_status = status
    dock._foamcad_apply = apply_button
    dock._foamcad_previewed = None
    dock._foamcad_extra = extra
    dock._foamcad_sense = sense
    dock._foamcad_keep_through = keep_through
    dock._foamcad_count = count
    dock._foamcad_hole_type, dock._foamcad_size_on, dock._foamcad_size = hole_type, size_on, size_spin
    dock._foamcad_candidates, dock._foamcad_kept = candidates, set()
    dock._foamcad_result_name, dock._foamcad_policy, dock._foamcad_max_deviation = result_name, policy, max_deviation
    dock._foamcad_tolerance = tolerance
    dock._foamcad_defaults = remember_defaults(
        [holes_on, hole_diameter, unit, area_on, face_area, sense, keep_through, hole_type, size_on, size_spin,
         result_name, policy, max_deviation, tolerance] + [w for check, spin, _k in extra.values() for w in (check, spin)])

    # CF-3: the live "faces removed: n" -- a plan_only dry run, debounced, so dragging a threshold
    # re-counts without a boolean per tick and without ever touching the model.
    timer = QtCore.QTimer(dock)
    timer.setSingleShot(True)
    timer.setInterval(300)
    timer.timeout.connect(lambda: update_defeature_count(dock))
    dock._foamcad_timer = timer
    candidates.itemChanged.connect(lambda item: _candidate_toggled(dock, item, timer))
    candidates.itemSelectionChanged.connect(lambda: _highlight_candidate(dock))
    for widget in [holes_on, hole_diameter, unit, area_on, face_area, sense, keep_through,
                   hole_type, size_on, size_spin]:
        for signal in ("toggled", "valueChanged", "currentIndexChanged"):
            if hasattr(widget, signal):
                getattr(widget, signal).connect(lambda *_a: timer.start())
    for check, spin, _kind in extra.values():
        check.toggled.connect(lambda *_a: timer.start())
        spin.valueChanged.connect(lambda *_a: timer.start())
    timer.start()
    return dock


def defeature_params(dock) -> dict:  # pragma: no cover - requires a GUI session
    """The rule parameters the panel's widgets describe.

    `min_face_area` is a dimensionless Quantity because that is what the
    handler's `to_scalar` accepts; the handler reads it as mm2. Stated here
    rather than converted here -- this file owns no unit factors.
    """
    params = {}
    if dock._foamcad_holes_on.isChecked():
        params["max_hole_diameter"] = Quantity(
            float(dock._foamcad_hole_diameter.value()), dock._foamcad_unit.currentText()
        )
    if dock._foamcad_area_on.isChecked():
        params["min_face_area"] = Quantity(float(dock._foamcad_face_area.value()), "")
    for param, (check, spin, kind) in getattr(dock, "_foamcad_extra", {}).items():
        if check.isChecked():
            params[param] = (Quantity(float(spin.value()), dock._foamcad_unit.currentText())
                             if kind == "length" else float(spin.value()))
    if getattr(dock, "_foamcad_size_on", None) is not None and dock._foamcad_size_on.isChecked():
        params["size"] = Quantity(float(dock._foamcad_size.value()), dock._foamcad_unit.currentText())
    if params:
        hole_kind = dock._foamcad_hole_type.currentText() if hasattr(dock, "_foamcad_hole_type") else "any"
        if hole_kind != "any":
            params["hole_type"] = hole_kind
        kept = sorted({f for faces in getattr(dock, "_foamcad_kept", ()) for f in faces})
        if kept:
            params["exclude_faces"] = kept
        sense = dock._foamcad_sense.currentText() if hasattr(dock, "_foamcad_sense") else "any"
        if sense != "any":
            params["feature_sense"] = sense
        if getattr(dock, "_foamcad_keep_through", None) is not None and dock._foamcad_keep_through.isChecked():
            params["keep_through"] = True
        if getattr(dock, "_foamcad_policy", None) is not None:
            params.update(defeature_output_params(
                dock._foamcad_result_name.text(), dock._foamcad_policy.currentText(),
                dock._foamcad_max_deviation.value(), dock._foamcad_unit.currentText(),
                dock._foamcad_tolerance.value()))
    return params


def defeature_output_params(name, policy, max_deviation, unit, tolerance=0.0) -> dict:
    """A6-18: name / policy / max_deviation / tolerance for PREP.DEFEATURE.RULE; an empty name and a 0
    deviation or tolerance mean the defaults."""
    out = {}
    if str(name or "").strip():
        out["name"] = str(name).strip()
    if policy and policy != "declared_tolerance":
        out["policy"] = policy
    if float(max_deviation or 0.0) > 0:
        out["max_deviation"] = Quantity(float(max_deviation), unit)
    if float(tolerance or 0.0) > 0:
        out["tolerance"] = Quantity(float(tolerance), unit)
    return out


def _ask_defeature(dock, asked, show, **params):  # pragma: no cover - requires a GUI session
    """Dry-run the rules beside the window (BUG-4777): ``show(result)`` runs now or when the answer lands, unless the
    panel has asked again since. *asked* is ("count" or "preview", target, rule parameters)."""
    dock._foamcad_asked = asked

    def completed(result):
        try:
            if dock._foamcad_asked is not asked:
                return
        except RuntimeError:  # the dock was deleted meanwhile
            return
        dock._foamcad_asked = None
        show(result)
        done = getattr(dock, "_foamcad_preview_done", None)
        if done is not None and asked[0] == "preview":  # the live checks read the final outcome (Test/job_wait.py)
            done(result)

    with _preview_jobs().asynchronous(completed):
        result = preview("PREP.DEFEATURE.RULE", target=asked[1], **params)
    if result is not None and result.status is LifecycleState.RUNNING:
        dock._foamcad_count.setText(tr("faces removed: calculating…"))
    else:
        dock._foamcad_asked = None
        show(result)
    return result


def update_defeature_count(dock):  # pragma: no cover - requires a GUI session
    """The live "faces removed: n" line: a plan_only dry run of the current rules."""
    label = dock._foamcad_count
    selection = FoamGui.Selection.getSelection()
    target = selection[0].Name if len(selection) == 1 else None
    params = defeature_params(dock) if target else {}
    asked, dock._foamcad_asked = getattr(dock, "_foamcad_asked", None), None
    if asked is not None and asked[0] == "preview":
        if asked[1:] == (target, params):
            dock._foamcad_asked = asked  # the Preview still running measures this very count
            return None
        label.setText("")
        dock._foamcad_status.setText(tr("The rules or the body changed: press Preview again"))
    if target is None:
        label.setText(tr("faces removed: select exactly one body"))
        return None
    if not params:
        label.setText(tr("faces removed: 0 (enable a rule)"))
        return None

    def show(result):
        plan = artifact(result, "defeature_plan")
        if not plan:
            label.setText(tr("faces removed: ? (%s)") % (kernel_words(getattr(result, "message", "")) or tr("no plan")))
            return
        render_plan(dock._foamcad_table, plan)
        render_candidates(dock, plan)
        label.setText(tr("faces removed: %d of %d") % (plan.get("faces_to_remove", 0), plan.get("faces_before", 0)))

    return _ask_defeature(dock, ("count", target, params), show, plan_only=True, **params)


def render_candidates(dock, plan: dict):  # pragma: no cover - requires a GUI session
    """The plan's candidate features as a checkable list; unticked ones stay on the body."""
    QtCore, QtGui = _qt()
    widget = dock._foamcad_candidates
    widget.blockSignals(True)
    widget.clear()
    for cand in (plan or {}).get("candidates", []):
        faces = tuple(cand.get("faces", []))
        item = QtGui.QListWidgetItem("%s: %s" % (cand.get("rule", "?"), ", ".join("Face%d" % f for f in faces)))
        item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
        item.setCheckState(QtCore.Qt.Unchecked if faces in dock._foamcad_kept else QtCore.Qt.Checked)
        item.setData(QtCore.Qt.UserRole, list(faces))
        widget.addItem(item)
    widget.blockSignals(False)


def _candidate_toggled(dock, item, timer):  # pragma: no cover - requires a GUI session
    """Unticking a feature keeps it (its faces go out as exclude_faces); the count re-runs."""
    QtCore, _ = _qt()
    faces = tuple(item.data(QtCore.Qt.UserRole) or ())
    if item.checkState() == QtCore.Qt.Unchecked:
        dock._foamcad_kept.add(faces)
    else:
        dock._foamcad_kept.discard(faces)
    dock._foamcad_apply.setEnabled(False)
    timer.start()


def _highlight_candidate(dock):  # pragma: no cover - requires a GUI session
    """Select the highlighted feature's faces on the body so it is visible in the 3D view."""
    QtCore, _ = _qt()
    item = dock._foamcad_candidates.currentItem()
    selection = FoamGui.Selection.getSelection()
    if item is None:
        return None
    body = selection[0] if len(selection) == 1 else getattr(dock, "_foamcad_target_obj", None)
    if body is None:
        return None
    dock._foamcad_target_obj = body
    names = ["Face%d" % f for f in (item.data(QtCore.Qt.UserRole) or [])]
    FoamGui.Selection.clearSelection()
    if names:
        FoamGui.Selection.addSelection(body, names)
    return names


def _selected_target(dock):  # pragma: no cover - requires a GUI session
    selection = FoamGui.Selection.getSelection()
    if len(selection) != 1:
        dock._foamcad_status.setText(
            tr("select exactly one body to defeature (%d selected)") % len(selection)
        )
        return None
    return selection[0].Name


def _preview_defeature(dock):  # pragma: no cover - requires a GUI session
    """Dry-run the operation and render its plan, rule by rule."""
    dock._foamcad_apply.setEnabled(False)
    dock._foamcad_previewed = None
    if (getattr(dock, "_foamcad_asked", None) or ("",))[0] == "preview":
        dock._foamcad_asked = None

    target = _selected_target(dock)
    if target is None:
        return None

    params = defeature_params(dock)
    if not params:
        dock._foamcad_status.setText(tr("enable at least one rule"))
        return None

    def show(answer):
        _defeature_preview_result(dock, target, params, answer)
        if dock._foamcad_count.text() == tr("faces removed: calculating…"):
            dock._foamcad_timer.start()  # this Preview replaced a count still running and measured none itself

    result = _ask_defeature(dock, ("preview", target, params), show, **params)
    if result is not None and result.status is LifecycleState.RUNNING:
        dock._foamcad_status.setText(kernel_words(result.message))
    return result


def _defeature_preview_result(dock, target, params, result):  # pragma: no cover - requires a GUI session
    if result is None:
        dock._foamcad_status.setText(tr("no active document"))
        return

    plan = artifact(result, "defeature_plan")
    render_plan(dock._foamcad_table, plan)
    render_candidates(dock, plan)

    if result.status is not LifecycleState.PLANNED:
        # A refusal is still per-rule information: the handler's message
        # carries the match counts, which is the explanation 10.3 asks for.
        dock._foamcad_status.setText(tr("preview refused: %s") % kernel_words(result.message))
        return

    total = plan.get("total_faces", 0)
    dock._foamcad_status.setText(
        tr("%d rule(s), %d distinct face(s) would be removed from %s. Nothing has "
        "been changed.") % (len(plan.get("rules", [])), total, target)
    )
    measured = artifact(result, "defeature_features")
    if measured and measured.get("faces_removed") is not None:
        dock._foamcad_count.setText(measured_count_text(measured, total))
        failed = measured.get("failed") or []
        if failed:
            dock._foamcad_status.setText(dock._foamcad_status.text() + tr(" %d group(s) cannot be removed: %s") % (
                len(failed), "; ".join("%s (%s)" % (f["rule"], f["reason"][:50]) for f in failed[:3])))
    if total:
        dock._foamcad_apply.setEnabled(True)
        dock._foamcad_previewed = (target, params)


def measured_count_text(measured: dict, listed: int) -> str:
    """The measured "faces removed" line. M7 D-B032-7: the table lists the matched faces; when more go (a blind
    hole's floor goes with its wall), the line says so instead of leaving the extra face unexplained."""
    removed = int(measured.get("faces_removed") or 0)
    text = tr("faces removed: %d of %d (measured)") % (removed, measured.get("faces_before", 0))
    if removed > listed:
        text += tr("; %d not in the table go with a matched feature (a blind hole takes its floor)") % (
            removed - listed)
    return text


#: (getter, setter) pairs by which `remember_defaults` reads a widget's state; the first one a widget has wins.
_STATE_ACCESSORS = (("isChecked", "setChecked"), ("value", "setValue"), ("currentIndex", "setCurrentIndex"),
                    ("text", "setText"))


def remember_defaults(widgets) -> list:
    """M7 D-B032-5: each widget's starting state (check, number, choice or text), for `restore_defaults`."""
    saved = []
    for widget in widgets:
        for get, put in _STATE_ACCESSORS:
            if hasattr(widget, get) and hasattr(widget, put):
                saved.append((widget, put, getattr(widget, get)()))
                break
    return saved


def restore_defaults(saved) -> None:
    for widget, put, value in saved:
        getattr(widget, put)(value)


def _reset_defeature_panel(dock):  # pragma: no cover - requires a GUI session
    """M7 D-B032-5: the reopened Defeature panel shows its defaults and no earlier plan or result."""
    restore_defaults(getattr(dock, "_foamcad_defaults", ()))
    dock._foamcad_table.setRowCount(0)
    dock._foamcad_candidates.clear()
    dock._foamcad_kept = set()
    dock._foamcad_previewed = dock._foamcad_asked = None
    dock._foamcad_selected = None  # the next selection re-counts
    dock._foamcad_apply.setEnabled(False)
    dock._foamcad_status.setText(tr("select a body, then Preview"))
    dock._foamcad_timer.start()


def render_plan(table, plan: dict):  # pragma: no cover - requires a GUI session
    """Put one `defeature_plan` artifact into the table, one row per rule.

    One row per rule and never a summary: a rule that matched nothing gets its
    own visible zero. Folding it away would leave a user who typed a threshold
    unable to tell "no feature was that small" from "that rule never ran".
    """
    _, QtGui = _qt()
    rules = plan.get("rules", []) if plan else []
    table.setRowCount(len(rules))
    for index, rule in enumerate(rules):
        threshold = rule.get("threshold_mm")
        if threshold is not None:
            threshold = "%g mm" % threshold
        elif rule.get("threshold") is not None:
            threshold = "%g : 1" % rule["threshold"]
        else:
            threshold = "%g mm2" % rule.get("threshold_mm2", 0.0)
        faces = ", ".join("Face%d" % f for f in rule.get("faces", [])) or "—"
        for column, value in enumerate(
            (rule.get("rule", "?"), threshold, str(rule.get("matched", 0)), faces)
        ):
            table.setItem(index, column, QtGui.QTableWidgetItem(str(value)))
    table.resizeColumnsToContents()


def _apply_defeature(dock):  # pragma: no cover - requires a GUI session
    """Commit exactly what was previewed, or nothing.

    The target and parameters come from the preview rather than from the
    widgets, so editing a threshold after previewing cannot apply a plan the
    user never saw. The Apply button is disabled again either way: the next
    apply needs its own preview.
    """
    previewed = dock._foamcad_previewed
    dock._foamcad_apply.setEnabled(False)
    dock._foamcad_previewed = None
    if previewed is None:
        dock._foamcad_status.setText(tr("preview first: this operation deletes geometry"))
        return None

    target, params = previewed

    def done(result):   # 2D.2: once its worker ends
        if result.succeeded or result.needs_review:
            dock._foamcad_status.setText(
                "%s\n%s"
                % (
                    tr("committed") if result.succeeded else tr("committed, awaiting review"),
                    describe_operation_record(artifact(result, "operation_record")),
                )
            )
        else:
            # 10.3 again: the handler's message names which rules matched what, so
            # it is shown verbatim rather than replaced with "failed".
            dock._foamcad_status.setText(tr("refused: %s") % kernel_words(result.message))

    result = invoke("PREP.DEFEATURE.RULE", then=done, target=target, **params)
    if result is None:
        dock._foamcad_status.setText(tr("no active document"))
    return result


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
