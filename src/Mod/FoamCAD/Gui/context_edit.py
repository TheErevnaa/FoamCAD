# SPDX-License-Identifier: LGPL-2.1-or-later
"""B8 / AS-10: edit a part in place inside its assembly (session, bar, references panel, reference card).

It renders and routes; the work is the ``CAD.CONTEXT.*`` operations through ``commands.invoke``, so every
press is one undo step and a refusal (a cycle, a missing sibling, a non-planar face) appears in the card or
panel status line in the facade's own words.

Edit in context
    enter(): the selected occurrence becomes the *host*. Its siblings are shown ghosted (translucent, still
    pickable), the part is made the native active part, a bar names what is being edited, and automatic
    references whose sibling moved are brought up to date (one undo step). Esc, the bar's Exit button or the
    Exit command restores everything and returns to the assembly.
Reference card
    A planar face (or datum plane, or edges) picked on a sibling in the 3D view becomes a controlled
    reference of the host, optionally with a sketch on it (CAD.CONTEXT.REFERENCE / CAD.CONTEXT.SKETCH).
References panel
    The live state of every reference (current / stale / frozen / missing / cycle), the update mode as an
    editable combo, Update, Update selected (with force for frozen), Select source, Break link.

The pure helpers (``state_label``, ``pick_text``) take plain values for the unit tests.
"""

from __future__ import annotations

from types import SimpleNamespace

import FoamApp
import FoamGui

try:  # pragma: no cover - depends on which import path FoamCAD used
    from .commands import invoke
    from .panel import _dock, _find_dock
    from . import assembly_ui, open_part, temp_display
    from .assembly_context import display_name, is_assembly, is_occurrence, owning_assembly
except ImportError:  # pragma: no cover
    from commands import invoke
    from panel import _dock, _find_dock
    import assembly_ui
    import open_part
    import temp_display
    from assembly_context import display_name, is_assembly, is_occurrence, owning_assembly

from foamcad.cad import context_edit as CE  # noqa: E402
from foamcad.cad import context_model as M  # noqa: E402
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]

DOCK_NAME = "FoamCADContextDock"
BAR_NAME = "FoamCADContextBar"
_COLUMNS = ("Link", "Sibling", "Source", "Mode", "State", "Note")
_CELL_NOTE = 90
#: BUG-2459: update modes in words; the codes (``layout_model.MODES``) are values sent to the facade.
_MODE_TEXT = {"automatic": "automatic", "manual": "manual", "frozen": "frozen"}
_STATE_TEXT = {
    "current": "Current",
    "stale": "Stale - sibling changed",
    "frozen": "Frozen",
    "missing": "Missing - last geometry kept",
    "cycle": "Cycle - last geometry kept",
}
_KIND_LABELS = (("Face plane", "face_plane"), ("Datum plane", "datum_plane"), ("Edge set", "edge_set"))
_GHOST = 0.7

#: The session of the one document being edited in place: {} when none.
_SESSION: dict = {}
_FILTER: list = []


# ------------------------------------------------------------------ pure helpers


def state_label(state: str) -> str:
    return tr(_STATE_TEXT.get(state, state))


def pick_text(pick) -> str:
    """'LB / ShapePartB / Face6' for the card; says what is missing when there is no pick."""
    if not pick:
        return tr("Nothing picked: click a face of another occurrence in the 3D view.")
    occurrence, obj, sub = pick
    return " / ".join(part for part in (occurrence, obj, sub) if part) or occurrence


def source_hint(name, occurrences) -> str:
    """BUG-2994: why a pick of a source part (not an occurrence in the assembly) was not taken (pure)."""
    where = (tr("pick the face on its occurrence {names} in the assembly").format(names=", ".join(occurrences))
             if occurrences else tr("it is not in the assembly; pick a face of another occurrence"))
    return tr("{name} is a source part, not an occurrence: {where}.").format(name=name, where=where)


def outcome_text(result) -> str:
    if result is None:
        return tr("no result")
    text = str(getattr(result, "message", "") or "").strip()
    status = getattr(getattr(result, "status", None), "value", None) or str(getattr(result, "status", ""))
    warnings = [str(w) for w in (getattr(result, "warnings", None) or ())]
    return (text or status) + ("  |  " + "  |  ".join(warnings) if warnings else "")


def _payload(result, kind):
    for artifact in getattr(result, "artifacts", None) or ():
        if artifact.kind == kind:
            return artifact.payload
    return None


def _ctx():
    """A stand-in for the handler context, for the read-only report (only error messages touch it)."""
    return SimpleNamespace(command=SimpleNamespace(command_id="CAD.CONTEXT.WHERE_USED", params={}))


# ------------------------------------------------------------------ session state


def active():
    """The session dict while a part is being edited in place, else None."""
    if not _SESSION:
        return None
    doc = FoamApp.listDocuments().get(_SESSION["doc"])
    assembly = doc.getObject(_SESSION["assembly"]) if doc is not None else None
    if assembly is None or doc.getObject(_SESSION["host"]) is None:
        _SESSION.clear()
        return None
    return _SESSION


def host_object():
    session = active()
    return FoamApp.listDocuments()[session["doc"]].getObject(session["host"]) if session else None


def selected_occurrence():
    """The occurrence the selection points at (a link, or a sub-path of its assembly), or None."""
    for sel in FoamGui.Selection.getSelectionEx("", 0):
        obj = sel.Object
        if is_occurrence(obj) and owning_assembly(obj) is not None:
            return obj
        if is_assembly(obj):
            for name in sel.SubElementNames or ():
                token = name.split(".", 1)[0]
                link = obj.Document.getObject(token)
                if link is not None and is_occurrence(link):
                    return link
    return None


def current_pick():
    """(occurrence, object, subelement) of the first picked sub-element of another occurrence, or None."""
    session = active()
    for sel in FoamGui.Selection.getSelectionEx("", 0):
        obj = sel.Object
        for name in sel.SubElementNames or ():
            if is_assembly(obj):
                path = name
            elif is_occurrence(obj):
                path = obj.Name + "." + name
            else:
                continue
            try:
                pick = M.parse_pick(path)
            except M.ContextRefusal:
                continue
            if session is None or pick[0] != session["host"]:
                return pick
    return None


def source_pick():
    """The hint for a selected sub-element of a plain (source) object, '' when there is none (BUG-2994)."""
    session = active()
    assembly = FoamApp.ActiveDocument.getObject(session["assembly"]) if session and FoamApp.ActiveDocument else None
    for sel in FoamGui.Selection.getSelectionEx("", 0):
        obj = sel.Object
        if not sel.SubElementNames or is_assembly(obj) or is_occurrence(obj):
            continue
        links = [o.Name for o in getattr(assembly, "Group", ()) or ()
                 if is_occurrence(o) and getattr(o, "LinkedObject", None) in (obj, *getattr(obj, "InList", ()))]
        return source_hint(obj.Label or obj.Name, links)
    return ""


def _set_ghost(link, on):
    """Make an occurrence translucent (or restore it). Returns whether it could be done."""
    vo = getattr(link, "ViewObject", None)
    if vo is None:
        return False
    try:
        if not on:
            temp_display.put_back("context_edit", vo)
            return True
        with temp_display.writing("context_edit", vo, "OverrideMaterial", "ShapeMaterial"):
            material = getattr(vo, "ShapeMaterial", None)
            vo.OverrideMaterial = True
            if material is not None:
                material.Transparency = _GHOST
                vo.ShapeMaterial = material
        return True
    except Exception:  # noqa: BLE001 - ghosting is a display aid; never block editing on it
        return False


def _active_view():
    try:
        return FoamGui.ActiveDocument.ActiveView
    except Exception:  # noqa: BLE001
        return None


def enter(host=None):
    """Start editing *host* (an occurrence) in place. Returns the session or None (the reason is shown)."""
    host = host or selected_occurrence()
    if host is None:
        assembly_ui.warn(tr("Select the occurrence to edit in context (click it in the tree or the 3D view)."))
        return None
    assembly = owning_assembly(host)
    if assembly is None:
        assembly_ui.warn(tr("%s is not an occurrence of an assembly.") % host.Label)
        return None
    try:
        definition = CE._host_definition(host)
    except M.ContextRefusal as exc:
        if open_part.external(host):  # D17: refused by name, with the way to edit that part
            open_part.offer(host, kernel_words(exc))
        else:
            assembly_ui.warn(kernel_words(exc))
        return None
    if active():
        exit_context(quiet=True)
    saved = {}
    for name, link in CE._occurrences(assembly).items():
        if link is not host:
            saved[name] = _set_ghost(link, True)
    session = {"doc": host.Document.Name, "assembly": assembly.Name, "host": host.Name,
               "definition": definition.Name, "saved": saved}
    _SESSION.clear()
    _SESSION.update(session)
    view = _active_view()
    if view is not None and definition.TypeId == "App::Part":
        try:
            view.setActiveObject("part", definition)
        except Exception:  # noqa: BLE001 - the native active part is a convenience
            pass
    _show_bar()
    _install_escape()
    _refresh_stale(session)
    show_panel()
    FoamApp.Console.PrintMessage("[FoamCAD] Editing %s in the context of %s. Esc returns to the assembly.\n"
                                 % (display_name(host), display_name(assembly)))
    return session


def _refresh_stale(session):
    """Bring automatic references up to date on entry (one undo step), when any sibling moved."""
    try:
        report = CE.where_used_report(_ctx(), FoamApp.listDocuments()[session["doc"]], session["assembly"])
    except Exception:  # noqa: BLE001
        return
    mine = [r for r in report["references"] if r["host"] == session["host"]]
    if any(r["state"] == "stale" and r["mode"] == "automatic" for r in mine):
        invoke("CAD.CONTEXT.UPDATE", assembly=session["assembly"], host=session["host"],   # 2D.2: reported when done
               then=lambda result: FoamApp.Console.PrintMessage(
                   "[FoamCAD] context references refreshed on entry: %s\n" % outcome_text(result)))


def exit_context(quiet=False):
    """Leave the in-place edit: restore the siblings, drop the bar and the Esc hook. Returns True if one was active."""
    session = active()
    if session is None:
        _remove_bar()
        _remove_escape()
        return False
    doc = FoamApp.listDocuments().get(session["doc"])
    assembly = doc.getObject(session["assembly"]) if doc is not None else None
    if assembly is not None:
        links = CE._occurrences(assembly)
        for name, saved in session["saved"].items():
            if saved and name in links:
                _set_ghost(links[name], False)
    view = _active_view()
    if view is not None:
        try:
            view.setActiveObject("part", None)
        except Exception:  # noqa: BLE001
            pass
    _SESSION.clear()
    _remove_bar()
    _remove_escape()
    if not quiet:
        FoamApp.Console.PrintMessage("[FoamCAD] Back in the assembly.\n")
    return True


# ------------------------------------------------------------------ the bar and Esc


def _show_bar():  # pragma: no cover - GUI
    from .options_host import run_once  # noqa: PLC0415 - OD-1: one use

    QtCore, QtWidgets = assembly_ui.qt()
    window = FoamGui.getMainWindow()
    _remove_bar()
    bar = QtWidgets.QToolBar("Edit in context", window)
    bar.setObjectName(BAR_NAME)
    bar.setMovable(False)
    session = active()
    host, assembly = host_object(), FoamApp.listDocuments()[session["doc"]].getObject(session["assembly"])
    label = QtWidgets.QLabel(tr("  Editing %s in the context of %s  ") % (host.Label, assembly.Label),  # M7: labels
                             bar)
    label.setObjectName("FoamCADContextBanner")
    bar.addWidget(label)
    for text, command, tip in (
            ("Reference face...", "FoamCAD_ContextReference", "Reference a face of a sibling (controlled link)"),
            ("Update", "FoamCAD_ContextUpdate", "Re-read the siblings"),
            ("References", "FoamCAD_ContextPanel", "Show the references panel"),
            ("Exit (Esc)", "FoamCAD_ContextExit", "Return to the assembly")):
        action = bar.addAction(tr(text))
        action.setObjectName("FoamCADContext_" + command.split("_", 1)[1])
        action.setToolTip(tr(tip))
        action.triggered.connect(lambda _checked=False, c=command: run_once(c))
    window.addToolBar(QtCore.Qt.TopToolBarArea, bar)
    bar.show()


def _remove_bar():  # pragma: no cover - GUI
    window = FoamGui.getMainWindow()
    if window is None:
        return
    _QtCore, QtWidgets = assembly_ui.qt()
    for bar in window.findChildren(QtWidgets.QToolBar, BAR_NAME):
        window.removeToolBar(bar)
        bar.deleteLater()


def _escape_may_exit() -> bool:  # pragma: no cover - GUI
    """Esc leaves the context only when nothing else would use it."""
    _QtCore, QtWidgets = assembly_ui.qt()
    app = QtWidgets.QApplication.instance()
    if app.activeModalWidget() is not None or app.activePopupWidget() is not None:
        return False
    if app.activeWindow() not in (None, FoamGui.getMainWindow()):  # W3-E (D9): a card in front closes first
        return False
    try:
        if FoamGui.Control.activeDialog():
            return False
    except Exception:  # noqa: BLE001
        pass
    focus = app.focusWidget()
    if isinstance(focus, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QTextEdit,
                          QtWidgets.QPlainTextEdit)):
        return False
    try:
        from . import toolmode
    except ImportError:  # pragma: no cover
        import toolmode
    if toolmode.armed():
        return False
    try:
        from . import draw_session
    except ImportError:  # pragma: no cover
        import draw_session
    return not getattr(draw_session, "active", lambda: False)()


def _install_escape():  # pragma: no cover - GUI
    QtCore, QtWidgets = assembly_ui.qt()
    if _FILTER:
        return

    class EscapeFilter(QtCore.QObject):
        def eventFilter(self, watched, event, kind=None):  # noqa: N802 - Qt API
            if ((event.type() if kind is None else kind) == QtCore.QEvent.KeyPress
                    and event.key() == QtCore.Qt.Key_Escape
                    and not event.modifiers() and active() is not None and _escape_may_exit()):
                QtCore.QTimer.singleShot(0, exit_context)
                return True
            return False

    from . import event_dispatch  # noqa: PLC0415

    flt = EscapeFilter(FoamGui.getMainWindow())
    flt.setObjectName("FoamCADContextEscape")
    event_dispatch.install(QtWidgets.QApplication.instance(), flt, (QtCore.QEvent.KeyPress,))  # BUG-2662
    _FILTER.append(flt)


def _remove_escape():  # pragma: no cover - GUI
    if not _FILTER:
        return
    _QtCore, QtWidgets = assembly_ui.qt()
    flt = _FILTER.pop()
    from . import event_dispatch  # noqa: PLC0415

    event_dispatch.remove(QtWidgets.QApplication.instance(), flt)
    flt.deleteLater()


# ------------------------------------------------------------------ the references panel


def _status(text):  # pragma: no cover - GUI
    dock = _find_dock(DOCK_NAME)
    if dock is not None:
        dock._foamcad_status.setText(text)
    FoamApp.Console.PrintMessage("[FoamCAD] %s\n" % (text,))


def _selected_link():  # pragma: no cover - GUI
    dock = _find_dock(DOCK_NAME)
    if dock is None:
        return ""
    table = dock._foamcad_table
    row = table.currentRow()
    item = table.item(row, 0) if row >= 0 else None
    return item.text() if item is not None else ""


def _host_params():
    session = active()
    if session is None:
        assembly_ui.warn(tr("Start Edit in Context on the part you are editing first."))
        return None
    return {"assembly": session["assembly"], "host": session["host"]}


def _run(operation, what, **params):  # pragma: no cover - GUI
    base = _host_params()
    if base is None:
        return None
    def done(result):   # 2D.2: once its worker ends
        refresh()
        _status("%s: %s" % (what, outcome_text(result)))

    return invoke(operation, then=done, **base, **params)


def update_links(names=None, force=False):  # pragma: no cover - GUI
    params = {}
    if names:
        params["names"] = list(names)
    if force:
        params["force"] = True
    return _run("CAD.CONTEXT.UPDATE", tr("Update"), **params)


def update_params(values):
    """BUG-2988: the Update references form -> CAD.CONTEXT.UPDATE names / force (pure; empty names: every one)."""
    names = [n for n in str(values.get("names") or "").replace(";", ",").replace(" ", ",").split(",") if n]
    params = {}
    if names:
        params["names"] = list(dict.fromkeys(names))
    if values.get("force"):
        params["force"] = True
    return params


def update_form():  # pragma: no cover - GUI form
    """BUG-2988: Update references as a form with CAD.CONTEXT.UPDATE's names and force keys."""
    if _host_params() is None:
        return None
    try:
        from .options_host import OptionField, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, show_options  # type: ignore[no-redef]  # noqa: PLC0415
    fields = (
        OptionField("names", "References", "text", "", remember=False,
                    help="Reference names, comma separated; empty: every reference of the part"),
        # M7 D-B056-4: the box is CAD.CONTEXT.UPDATE's force, which only a named frozen reference obeys
        OptionField("force", "Update named frozen references too", "bool", False, remember=False,
                    help="On: a frozen reference named under References is updated too. Automatic ones, and manual ones you name, follow without it"),
    )
    return show_options("ContextUpdate", "Update Context References", fields,
                        lambda values: update_links(**update_params(values)) or SimpleNamespace(
                            status="REJECTED", succeeded=False, needs_review=False,
                            message=tr("Start Edit in Context on the part you are editing first."), artifacts=()),
                        # BUG-3494: the reference card's sketch is usually still open; without this the form closed
                        # at once (a non-sketch form closes while a sketch is in edit) and Done did nothing
                        allow_edit=_sketch_in_edit(),
                        instructions=tr("Enter re-reads the siblings (one undo step). Esc closes."),
                        prompt=tr("Enter re-reads the siblings (one undo step). Esc closes."))


def _sketch_in_edit() -> bool:  # pragma: no cover - GUI
    try:
        gui_document = FoamGui.activeDocument()
        return gui_document is not None and gui_document.getInEdit() is not None
    except Exception:  # noqa: BLE001 - a closing document: no edit
        return False


def set_mode(names, mode):  # pragma: no cover - GUI
    return _run("CAD.CONTEXT.UPDATE_MODE", tr("Mode"), names=list(names), mode=mode)


def break_link(name):  # pragma: no cover - GUI
    if not name:
        _status(tr("Select a link first."))
        return None
    return _run("CAD.CONTEXT.REPAIR", tr("Break link"), name=name, action="break")


def select_source(name):  # pragma: no cover - GUI
    session = active()
    if session is None or not name:
        return
    doc = FoamApp.listDocuments()[session["doc"]]
    report = CE.where_used_report(_ctx(), doc, session["assembly"])
    row = next((r for r in report["references"] if r["link"] == name), None)
    if row is None:
        return
    FoamGui.Selection.clearSelection()
    assembly = doc.getObject(session["assembly"])
    sub = row["sibling"] + "." + ".".join(p for p in (row["object"], (row["subelements"] or [""])[0]) if p)
    FoamGui.Selection.addSelection(assembly, sub + ".")
    _status(tr("%s: source %s selected.") % (name, sub))


def show_panel():  # pragma: no cover - GUI
    """Open (or focus) the in-context references dock."""
    QtCore, QtWidgets = assembly_ui.qt()
    dock, body, is_new = _dock(DOCK_NAME, tr("FoamCAD In-Context References"))
    if is_new:
        layout = QtWidgets.QVBoxLayout(body)
        intro = QtWidgets.QLabel(body)
        tool_guidance.set_note(
            intro, tr("Reference a sibling's face; the table lists each reference and its state."),
            tr("A part edited in place sees its siblings only through controlled references. A reference "
            "keeps its last good geometry if the sibling is deleted, loses the face or would form a cycle; "
            "automatic links follow the sibling on Update, manual links only when selected, frozen links "
            "never unless forced."))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        table = QtWidgets.QTableWidget(0, len(_COLUMNS), body)
        table.setObjectName("FoamCADContextLinks")
        table.setHorizontalHeaderLabels([tr(c) for c in _COLUMNS])
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)
        row = QtWidgets.QGridLayout()  # M7 D-B056-1: two rows, so the dock keeps a narrow width beside the view
        buttons = {}
        for key, label, tip in (
                ("reference", "Reference face...", "Reference a face of a sibling (CAD.CONTEXT.REFERENCE)"),
                ("update_all", "Update", "Re-read the siblings; automatic links follow (CAD.CONTEXT.UPDATE)"),
                ("update_selected", "Update Selected", "Update the selected link now, whatever its mode except frozen"),
                ("source", "Select Source", "Select the referenced face in the 3D view"),
                ("break", "Break Link", "Keep the geometry as independent and forget the sibling (CAD.CONTEXT.REPAIR break)"),
                ("refresh", "Refresh", "Re-read the states"),
                ("exit", "Exit Context", "Return to the assembly")):
            button = QtWidgets.QPushButton(tr(label), body)
            button.setObjectName("FoamCADContext_" + key)
            button.setToolTip(tr(tip))
            row.addWidget(button, len(buttons) // 4, len(buttons) % 4)
            buttons[key] = button
        force = QtWidgets.QCheckBox(tr("Include frozen"), body)
        force.setObjectName("FoamCADContext_force")
        force.setToolTip(tr("Let Update Selected also refresh a frozen link (force)"))
        row.addWidget(force, len(buttons) // 4, len(buttons) % 4)
        layout.addLayout(row)
        status = QtWidgets.QLabel("", body)
        status.setObjectName("FoamCADContextStatus")
        status.setWordWrap(True)
        layout.addWidget(status)
        dock._foamcad_table = table
        dock._foamcad_status = status
        dock._foamcad_force = force
        buttons["reference"].clicked.connect(lambda *_: reference_card())
        buttons["update_all"].clicked.connect(lambda *_: update_links())
        buttons["update_selected"].clicked.connect(
            lambda *_: update_links([_selected_link()] if _selected_link() else None, force.isChecked()))
        buttons["source"].clicked.connect(lambda *_: select_source(_selected_link()))
        buttons["break"].clicked.connect(lambda *_: break_link(_selected_link()))
        buttons["refresh"].clicked.connect(lambda *_: refresh())
        buttons["exit"].clicked.connect(lambda *_: exit_context())
        _follow_active_document()
    refresh()
    return dock


_DOC_OBSERVER = []


class _PanelFollowsDocument:
    """M7 D-B056-5: the panel showed the rows of the document used before until Refresh; it re-reads the
    document that becomes active, or closes."""

    def slotActivateDocument(self, _document):  # noqa: N802 - FoamCAD API
        assembly_ui.qt()[0].QTimer.singleShot(0, refresh)

    def slotDeletedDocument(self, document):  # noqa: N802 - FoamCAD API
        if _SESSION and getattr(getattr(document, "Document", document), "Name", None) == _SESSION["doc"]:
            _SESSION.clear()  # BUG-5158: the bar and the Esc hook go with the document being edited
            _remove_bar()
            _remove_escape()
        assembly_ui.qt()[0].QTimer.singleShot(0, refresh)


def _follow_active_document():  # pragma: no cover - GUI
    if not _DOC_OBSERVER:
        _DOC_OBSERVER.append(_PanelFollowsDocument())
        FoamGui.addDocumentObserver(_DOC_OBSERVER[0])


def refresh():  # pragma: no cover - GUI
    """Re-read the table from the document (read-only)."""
    dock = _find_dock(DOCK_NAME)
    if dock is None:
        return None
    _QtCore, QtWidgets = assembly_ui.qt()
    table = dock._foamcad_table
    keep = _selected_link()
    table.setRowCount(0)
    session = active()
    doc = FoamApp.ActiveDocument if session is None else FoamApp.listDocuments()[session["doc"]]
    if doc is None:
        dock._foamcad_status.setText(tr("No active document."))
        return None
    try:
        report = CE.where_used_report(_ctx(), doc, session["assembly"] if session else None)
    except Exception as exc:  # noqa: BLE001 - a broken reference must not break the panel
        dock._foamcad_status.setText(tr("Could not read the references: %s") % kernel_words(exc))
        return None
    for ref in report["references"]:
        if session is not None and ref["host"] != session["host"]:
            continue
        i = table.rowCount()
        table.insertRow(i)
        source = " / ".join(p for p in [ref["object"]] + list(ref["subelements"]) if p)
        cells = (ref["link"], ref["sibling"], source, None, state_label(ref["state"]), (ref["note"] or "")[:_CELL_NOTE])
        for column, text in enumerate(cells):
            if text is None:
                continue
            item = QtWidgets.QTableWidgetItem(text)
            if column == 5:
                item.setToolTip(ref["note"])
            table.setItem(i, column, item)
        combo = QtWidgets.QComboBox(table)
        combo.setObjectName("FoamCADContextMode_" + ref["link"])
        for mode in M.MODES:
            combo.addItem(tr(_MODE_TEXT.get(mode, mode)), mode)
        combo.setCurrentIndex(M.MODES.index(ref["mode"]))
        combo.setToolTip(tr("Update mode: automatic follows the sibling on Update, manual only when selected, "
                         "frozen never until unfrozen or forced"))
        combo.activated.connect(lambda _i, name=ref["link"], box=combo: set_mode([name], box.currentData()))
        table.setCellWidget(i, 3, combo)
        if ref["link"] == keep:
            table.setCurrentCell(i, 0)
    bad = sum(1 for r in report["references"] if r["state"] in ("missing", "cycle"))
    old = sum(1 for r in report["references"] if r["state"] == "stale")
    dock._foamcad_status.setText(
        tr("%d reference(s)%s%s.") % (table.rowCount(), tr("; %d stale") % old if old else "",
                                  tr("; %d missing or cyclic (last geometry kept)") % bad if bad else ""))
    return report


# ------------------------------------------------------------------ the reference card


def reference_card():  # pragma: no cover - GUI
    """Card: reference the picked sibling geometry (optionally with a sketch on it). Stays open on a refusal."""
    base = _host_params()
    if base is None:
        return None
    QtCore, QtWidgets = assembly_ui.qt()
    dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADContextReferenceCard")
    dialog.setWindowTitle(tr("Reference sibling geometry"))
    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    layout = QtWidgets.QVBoxLayout(dialog)
    form = QtWidgets.QFormLayout()
    layout.addLayout(form)
    picked = QtWidgets.QLabel(dialog)
    picked.setObjectName("FoamCADContextPick")
    picked.setWordWrap(True)
    form.addRow(tr("Picked"), picked)
    kind = QtWidgets.QComboBox(dialog)
    kind.setObjectName("FoamCADContextKind")
    for label, value in _KIND_LABELS:
        kind.addItem(tr(label), value)
    form.addRow(tr("Reference as"), kind)
    name = QtWidgets.QLineEdit(dialog)
    name.setObjectName("FoamCADContextName")
    name.setPlaceholderText(tr("automatic"))
    form.addRow(tr("Name"), name)
    mode = QtWidgets.QComboBox(dialog)
    mode.setObjectName("FoamCADContextMode")
    for value in M.MODES:
        mode.addItem(tr(_MODE_TEXT.get(value, value)), value)
    form.addRow(tr("Update mode"), mode)
    sketch = QtWidgets.QCheckBox(tr("Start a sketch on it"), dialog)
    sketch.setObjectName("FoamCADContextSketch")
    sketch.setChecked(True)
    layout.addWidget(sketch)
    status = QtWidgets.QLabel("", dialog)
    status.setObjectName("FoamCADContextCardStatus")
    status.setWordWrap(True)
    layout.addWidget(status)
    box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    box.button(QtWidgets.QDialogButtonBox.Ok).setText(tr("Reference"))
    box.button(QtWidgets.QDialogButtonBox.Ok).setObjectName("FoamCADCardOk")
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    state = {"pick": current_pick()}

    def show_pick():
        picked.setText(pick_text(state["pick"]))
        sub = state["pick"][2] if state["pick"] else ""
        if sub.startswith("Edge"):
            kind.setCurrentIndex(2)
        elif sub.startswith("Face"):
            kind.setCurrentIndex(0)
        elif state["pick"]:
            kind.setCurrentIndex(1)

    def sync_sketch():
        sketch.setEnabled(kind.currentData() != "edge_set")
        if not sketch.isEnabled():
            sketch.setChecked(False)

    def apply():
        pick = current_pick()
        hint = "" if pick else source_pick()
        if hint:  # BUG-2994: a source part's face is refused with a notice (not silence, not the last pick)
            status.setText(hint)
            assembly_ui.warn(hint)
            return
        state["pick"] = pick or state["pick"]
        show_pick()
        if not state["pick"]:
            status.setText(pick_text(None))
            return
        occurrence, obj, sub = state["pick"]
        params = dict(base, sibling=occurrence, kind=kind.currentData(), mode=mode.currentData())
        if obj:
            params["object"] = obj
        if sub and kind.currentData() != "datum_plane":
            params["subelement"] = sub
        if name.text().strip():
            params["name"] = name.text().strip()
        operation = "CAD.CONTEXT.SKETCH" if sketch.isChecked() else "CAD.CONTEXT.REFERENCE"
        doc = FoamApp.ActiveDocument
        invoke(operation, then=lambda result: created(result, doc), **params)   # 2D.2: `created` runs once its worker ends

    def created(result, doc):
        if result is None or not getattr(result, "succeeded", False):
            status.setText(tr("Refused: {outcome_text}").format(outcome_text=outcome_text(result)))
            return
        payload = _payload(result, "context_reference") or {}
        refresh()
        _status(tr("Reference %s created: %s") % (payload.get("local", ""), outcome_text(result)))
        dialog.accept()
        if payload.get("sketch") and doc is FoamApp.ActiveDocument:   # F-17-1
            try:
                from .draw_session import begin
            except ImportError:  # pragma: no cover
                from draw_session import begin
            try:
                begin(doc, payload["sketch"], created=True)
            except Exception as exc:  # noqa: BLE001 - the reference stands; drawing is a follow-up
                _status(tr("Reference created; could not start drawing: %s") % kernel_words(exc))

    # BUG-2988: the C2 host (Enter/Done references one undo step, one Esc closes); kind/mode/name are its keys,
    # sibling/object/subelement come from the pick shown in "Picked"
    from . import assembly_card_host as card_host  # noqa: PLC0415
    card_host.adopt(dialog, status, box.button(QtWidgets.QDialogButtonBox.Ok))
    box.button(QtWidgets.QDialogButtonBox.Ok).clicked.connect(lambda: dialog._foamcad_commit(apply))
    dialog._foamcad_fields = {"kind": kind, "mode": mode, "name": name}
    kind.currentIndexChanged.connect(lambda _i: sync_sketch())

    def refresh_pick():  # PLAN-021 A5-18: "Picked" follows the selection while the card is open
        pick = current_pick()
        if pick:
            state["pick"] = pick
            show_pick()

    class _Follow:
        def addSelection(self, *_args):
            QtCore.QTimer.singleShot(0, refresh_pick)

        def setSelection(self, *_args):
            QtCore.QTimer.singleShot(0, refresh_pick)

        def removeSelection(self, *_args):
            pass

        def clearSelection(self, *_args):
            pass

    follow = _Follow()
    FoamGui.Selection.addObserver(follow)

    def unfollow(*_args):
        try:
            FoamGui.Selection.removeObserver(follow)
        except Exception:  # noqa: BLE001 - already removed
            pass

    dialog.finished.connect(unfollow)
    dialog.destroyed.connect(unfollow)
    show_pick()
    sync_sketch()
    dialog.show()
    dialog.raise_()
    assembly_ui.front(dialog)  # W3-E (D9): the card a menu opened takes the keyboard, one Esc closes it
    return dialog
