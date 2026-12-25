# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD dock panels (Master Plan 5.1-5.4, 12.10; FC3, FC4, FC7).

Four panels live here, and they share one rule: **a panel renders and
interacts, it never decides**. Every number a panel shows comes from a Facade
read model and every mutation it performs goes out through `commands.invoke` --
the same entry point the toolbar uses. 3.5 forbids a second implementation of
FoamCAD logic in the GUI, and a task panel is the most tempting place to start
one, because "just compute the box volume here" always looks local.

    show_feature_browser_panel   FC3 "parametric feature browser"     (7.7)
    show_creation_panel          FC3 "simplified creation task panels" (5.1)
    show_section_panel           FC4 section *view*                    (5.2)
    show_named_regions_panel     FC7 named regions                    (12.10)

Qt is imported lazily and defensively throughout: these modules must be
importable in a GUI-less session (where the panels are simply unavailable), and
a Qt failure must never take the workbench down.

---

The Named Regions panel (Master Plan 12.10, FC7).

12.10 asks for a persistent panel showing every named region with its display
name, export name, role, member count, and validation status, plus the actions
that address a region directly -- rename, classify, resolve a review. The
toolbar cannot carry those: a toolbar button has no way to say *which* region,
and encoding it in the 3D selection would make "rename the inlet" require
finding the inlet's faces first.

The panel is rendering and interaction only (3.5). Its data comes from the
Facade's `named_regions()` read model, and every action goes through
`commands.invoke`, the same entry point the toolbar uses. There is no region
logic in this file and there must never be.

Qt is imported lazily and defensively: this module must be importable in a
GUI-less session (where the panel is simply unavailable), and a Qt failure
must never take the workbench down.
"""

from __future__ import annotations

import FoamApp
import FoamGui
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error, user_message, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_message, user_warning  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr, trn
    from .number_box import number_spin_box
    from . import follow_model, tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]
    import follow_model  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]
try:  # BUG-2459: a role code as drawn
    from .result_text import role_text
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from result_text import role_text  # type: ignore[no-redef]

_PANEL = [None]  # the singleton dock, kept alive against Python GC


def _committed_or_pending_review(result) -> bool:
    """Did the command reach a state that is NOT a failure?

    `CommandResult.succeeded` is `status is COMMITTED`, and using it here would
    be wrong for exactly the operations that most need honest reporting:
    anything marked `human_review_required` lands in `REQUIRES_REVIEW` on
    success, so `succeeded` is False for a section cut that worked perfectly.
    Reporting that as a refusal would teach users to ignore the message.

    So the question asked is the useful one -- did this fail? -- and the two
    outcomes that are not failures are named.
    """
    status = getattr(result, "status", None)
    return status is not None and str(getattr(status, "value", status)) in (
        "COMMITTED", "REQUIRES_REVIEW"
    )


def _outcome_text(result, success_text: str) -> str:
    """What to show the user, from the result the Facade actually returns.

    Both call sites used to branch on `getattr(result, "ok", None) is False`
    and report `getattr(result, "error", "")`. `CommandResult` has neither
    attribute -- it carries `status` and `message` -- so the test was always
    `None is False`, the failure branch was unreachable, and a refused
    primitive creation or a refused section cut was reported to the user as
    success. The comment beside it said the panel "says which way it went
    rather than clearing itself and implying success", which is precisely what
    it then did not do.

    That is a 3.8 failure at the surface where it is least recoverable: the
    user is told the model changed the way they asked, and finds out otherwise
    later, or never.
    """
    status = getattr(result, "status", None)
    label = str(getattr(status, "value", status) or "unknown")  # i18n-ok: status code
    message = (getattr(result, "message", "") or "").strip()

    if not _committed_or_pending_review(result):
        return tr("refused ({label}): {message}").format(label=label, message=message or tr("see the report view"))
    if label == "REQUIRES_REVIEW":
        # Not a failure, and not a clean pass either. 12.16 blocks publication
        # until the queue is resolved, so saying so here is cheaper than
        # discovering it at the publication boundary.
        return tr("{value} - awaiting review before publication").format(value=success_text or tr("done"))
    return success_text or tr("done")


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def _find_dock(name):  # pragma: no cover - requires a GUI session
    """The existing dock called *name*, or None.

    Deliberately a `findChild` rather than a module-level singleton. A dock the
    user (or a check) has closed and `deleteLater`'d leaves its Python wrapper
    alive with a dead C++ object behind it, and reusing that wrapper raises
    "Internal C++ object already deleted" on the next `show()`. Asking Qt each
    time means a destroyed dock is simply absent, and the caller rebuilds.
    """
    _, QtGui = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    return window.findChild(QtGui.QDockWidget, name)


def _dock(name, title, area=None):  # pragma: no cover - requires a GUI session
    """Get or create the dock called *name*; returns (dock, body, is_new).

    `is_new` lets a caller populate a fresh dock and merely refresh an existing
    one, so reopening a panel does not stack a second copy of its widgets.
    """
    QtCore, QtGui = _qt()

    existing = _find_dock(name)
    if existing is not None:
        existing.show()
        existing.raise_()
        return existing, existing.widget(), False

    window = FoamGui.getMainWindow()
    dock = QtGui.QDockWidget(title, window)
    dock.setObjectName(name)
    body = QtGui.QWidget(dock)
    dock.setWidget(body)
    if area is None:
        from .dock_style import add_right_dock  # noqa: PLC0415

        add_right_dock(window, dock)
    else:
        window.addDockWidget(area, dock)
    return dock, body, True


#: D9 (BUG-2869/2993/2967): the docks of this kind that are one tool's panel, not a standing panel. Esc closes
#: them in one press (dropping their preview) and Enter presses their commit button, as in the Options dock.
TOOL_DOCKS = ("FoamCADAssemblyPlace", "FoamCADSketchConstrain", "FoamCADCreationPanel", "FoamCADDefeatureRule",
              "FoamCADRevisionCompare")  # BUG-3320 (W7-X3): Esc closes the comparison as it closes a tool
#: The commit button of a tool dock, by its text, when the dock names none (``_foamcad_commit_button``).
COMMIT_TEXTS = ("Done", "OK", "Create", "Place", "Apply")


def commit_button_text(texts):
    """Index of the commit button among button *texts* (``&`` mnemonics ignored), or None."""
    plain = [str(t).replace("&", "").strip() for t in texts]
    for word in COMMIT_TEXTS:
        if word in plain:
            return plain.index(word)
    return None


def open_tool_dock():  # pragma: no cover - requires a GUI session
    """The visible tool dock (``TOOL_DOCKS``), or None."""
    for name in TOOL_DOCKS:
        dock = _find_dock(name)
        if dock is not None and dock.isVisible():
            return dock
    return None


def escape_tool_dock(dock):  # pragma: no cover - requires a GUI session
    """Esc in a tool dock: its own cancel when it has one, else drop its preview and close it (one press)."""
    cancel = getattr(dock, "_foamcad_cancel", None)
    if cancel is not None:
        cancel()
        return True
    if hasattr(dock, "_foamcad_asked"):
        dock._foamcad_asked = None  # a background preview still running answers nothing now
    try:
        from .preview import clear  # noqa: PLC0415
        clear()
    except Exception:  # noqa: BLE001 - closing must not depend on the preview
        pass
    dock.close()
    return True


def _commit_button(dock):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    button = getattr(dock, "_foamcad_commit_button", None) or getattr(dock, "_foamcad_place", None)
    if button is None:
        buttons = [b for b in dock.findChildren(QtGui.QPushButton) if b.isVisible()]
        index = commit_button_text([b.text() for b in buttons])
        button = buttons[index] if index is not None else None
    return button


def has_commit_button(dock):  # pragma: no cover - requires a GUI session
    """BUG-3320 (W7-X3): whether Enter has anything to press in *dock*; a dock without one (Revision Comparison)
    leaves Enter to whoever has the focus."""
    return _commit_button(dock) is not None


def commit_tool_dock(dock):  # pragma: no cover - requires a GUI session
    """Enter in a tool dock presses its commit button (Done / Create / Place) when it is enabled."""
    button = _commit_button(dock)
    if button is None or not button.isEnabled():
        return False
    button.click()
    return True


def _active_document():
    """The active document, or None. Panels must survive having no document."""
    return FoamApp.ActiveDocument


class RefreshWhileEditing:
    """BUG-2430: a table is never rebuilt under an open cell editor.

    ``run(key, action)`` runs *action* now, unless ``is_editing()`` says a cell editor is open: then the
    action is remembered (the latest one per *key*) and ``editor_closed()`` delivers each once, after the
    commit or cancel. A rebuild would delete the item being edited and close its editor mid-typing.
    Guard added for the suspected cause of BUG-2430 / Generate Variant; to be confirmed live on build 3.
    """

    def __init__(self, is_editing):
        self.is_editing = is_editing
        self.due = {}
        # Build-3 evidence for BUG-2430: how many rebuilds/syncs waited for an editor, and how many ran after.
        self.deferred = 0
        self.delivered = 0

    def run(self, key, action) -> bool:
        """True when *action* ran now, False when it waits for the editor to close."""
        if self.is_editing():
            self.due[key] = action
            self.deferred += 1
            return False
        action()
        return True

    def editor_closed(self) -> int:
        """Deliver the waiting actions (once each) unless an editor is still open; returns how many ran."""
        if self.is_editing() or not self.due:
            return 0
        due, self.due = self.due, {}
        for action in due.values():
            action()
        self.delivered += len(due)
        return len(due)


def table_editing(tables) -> bool:  # pragma: no cover - requires a GUI session
    """Whether any of *tables* has a cell editor open."""
    _, QtGui = _qt()
    for table in tables:
        try:
            if table.state() == QtGui.QAbstractItemView.EditingState:
                return True
        except RuntimeError:  # a deleted table edits nothing
            continue
    return False


def guard_table_edits(owner, tables):  # pragma: no cover - requires a GUI session
    """Give *owner* a `RefreshWhileEditing` for *tables*, delivered when one of their editors closes."""
    QtCore, _ = _qt()
    guard = RefreshWhileEditing(lambda: table_editing(tables))
    owner._foamcad_edit_guard = guard
    for table in tables:
        # After the delegate's commit (itemChanged) and once the view has left the editing state.
        table.itemDelegate().closeEditor.connect(
            lambda *_args: QtCore.QTimer.singleShot(0, guard.editor_closed))
    return guard


def _edit_guarded(dock, key, action) -> bool:  # pragma: no cover - requires a GUI session
    """Run *action* now (True) or once the open cell editor closes (False), see `RefreshWhileEditing`."""
    guard = getattr(dock, "_foamcad_edit_guard", None)
    if guard is None:
        action()
        return True
    return guard.run(key, action)


# A panel filled for one document must not act on another. The observer re-fills each open
# panel when the active document changes or one closes (PLAN-015 N9-11a, BUG-1510).
_FOLLOWERS = {}
_FOLLOWER = [None]


def follow_document(dock_name, refresh):
    """Call ``refresh(dock)`` for the named dock whenever the active document changes."""
    _FOLLOWERS[dock_name] = refresh
    if _FOLLOWER[0] is not None:
        return
    QtCore, _ = _qt()

    class _DocumentFollower:
        def slotActivateDocument(self, _doc):
            QtCore.QTimer.singleShot(0, _run_followers)

        def slotDeletedDocument(self, _doc):
            QtCore.QTimer.singleShot(0, _run_followers)

    _FOLLOWER[0] = _DocumentFollower()
    try:
        FoamGui.addDocumentObserver(_FOLLOWER[0])
    except Exception:  # noqa: BLE001 - no observer: the guards below still refuse a stale row
        pass
    # D-B035-2: an undo / redo puts regions back (a rename undone) without a document switch; the panels follow it
    # once the facade has re-synced, as they follow the rename itself.
    try:
        from .history_observer import after_history  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from history_observer import after_history  # type: ignore[no-redef]  # noqa: PLC0415
    after_history(_follow_history)


def _follow_history(document):  # pragma: no cover - requires a GUI session
    if document is FoamApp.ActiveDocument:
        QtCore, _ = _qt()
        QtCore.QTimer.singleShot(0, _run_followers)


def _run_followers():  # pragma: no cover - requires a GUI session
    # M7 D-B058-1/D-B034-6: a stepped open activates the new, still empty document before its content is
    # restored; a panel read then would build that document's session on nothing. Wait for the restore.
    # BUG-4927: nor while an agent's view call has another document in front for the moment.
    from .native_tasks import in_command  # noqa: PLC0415
    active = FoamApp.ActiveDocument
    if in_command() or active is not None and getattr(active, "Restoring", False):
        QtCore, _ = _qt()
        QtCore.QTimer.singleShot(100, _run_followers)
        return
    for name, refresh in list(_FOLLOWERS.items()):
        dock = _find_dock(name)
        if dock is None or not dock.isVisible():
            continue
        try:
            refresh(dock)
        except Exception as error:  # noqa: BLE001 - one broken panel must not block the rest
            FoamApp.Console.PrintWarning("[FoamCAD] %s did not follow the document: %s\n" % (name, error))


# ==========================================================================
# The shared panel layout (PLAN-015 N9-11a; the contract is panel_contract.py,
# the layout is Plan/artifacts/plan015-W2-20261022/N9-11a/LAYOUT.md)
# ==========================================================================

try:  # pragma: no cover - depends on which import path FoamCAD used
    from . import panel_contract
except ImportError:  # pragma: no cover
    import panel_contract  # type: ignore[no-redef]


#: BUG-2645: (id(style), state, size) -> (style, icon or pixmap). Under the window's style sheet every standardIcon()
#: and pixmap() call resolves the icon again on the GUI thread, once per preview-state change of an open card.
_STATE_ICONS = {}


def _state_cached(style, key, size, make):
    cached = _STATE_ICONS.get((id(style), key, size))
    if cached is None or cached[0] is not style:   # a new style (or a reused id) resolves it once more
        cached = _STATE_ICONS[(id(style), key, size)] = (style, make())
    return cached[1]


def state_icon(key):
    """The stock Qt icon for a preview state. No new assets: QStyle's own standard icons, one per (style, state)."""
    _, QtGui = _qt()
    style = QtGui.QApplication.style()
    name = panel_contract.PREVIEW_STATES[key].icon
    return _state_cached(style, key, None, lambda: style.standardIcon(getattr(QtGui.QStyle, name)))


def state_pixmap(key, size=16):
    """The preview state's icon as a *size* pixmap, made once per (style, state, size) (BUG-2645)."""
    _, QtGui = _qt()
    style = QtGui.QApplication.style()
    return _state_cached(style, key, size, lambda: state_icon(key).pixmap(size, size))


def unit_spin(parent, value=0.0, *, kind="length", minimum=-1.0e6, maximum=1.0e6, decimals=4):
    """A number box and its unit selector in one widget. Returns (pair, spin, units).

    *value* and the limits are in the base unit (mm, deg). Picking another unit converts the shown
    number, so the quantity is kept; a length opens in the document schema's unit.
    """
    _, QtGui = _qt()
    try:
        from . import unit_override  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat module path
        import unit_override  # type: ignore[no-redef]  # noqa: PLC0415

    pair = QtGui.QWidget(parent)
    line = QtGui.QHBoxLayout(pair)
    line.setContentsMargins(0, 0, 0, 0)
    spin = number_spin_box(pair)
    spin.setDecimals(decimals)
    spin.setRange(minimum, maximum)
    spin.setValue(float(value))
    units = QtGui.QComboBox(pair)
    units.addItems(list(panel_contract.unit_choices(kind)))
    line.addWidget(spin)
    line.addWidget(units)
    shown = [unit_override.BASE[kind]]

    def show_in(target):
        old, shown[0] = shown[0], target
        if old == target:
            return
        number = unit_override.convert(spin.value(), kind, old, target)
        low, high = unit_override.rescale_range((minimum, maximum), kind, target)
        spin.blockSignals(True)
        try:
            spin.setRange(low, high)
            spin.setDecimals(max(decimals, 6 if abs(number) < 1.0 else decimals))
            spin.setValue(number)
        finally:
            spin.blockSignals(False)
        spin.valueChanged.emit(spin.value())

    units.currentTextChanged.connect(show_in)
    if kind == "length":
        schema = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Units").GetInt("UserSchema", 0)
        start = unit_override.default_length_unit(schema)
        if start in panel_contract.LENGTH_UNITS:
            units.setCurrentText(start)
    return pair, spin, units


def spin_mm(spin, units):
    """The value in *spin* in millimetres, whatever unit its selector shows."""
    try:
        from . import unit_override  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import unit_override  # type: ignore[no-redef]  # noqa: PLC0415
    return unit_override.convert(spin.value(), "length", units.currentText(), "mm")


def _from_mm(value_mm, units):
    """*value_mm* as it reads in the unit *units* shows."""
    try:
        from . import unit_override  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import unit_override  # type: ignore[no-redef]  # noqa: PLC0415
    return unit_override.convert(value_mm, "length", "mm", units.currentText())


class StateLine:  # pragma: no cover - requires a GUI session
    """An icon and a line of text saying what the panel is doing or why it cannot.

    The state is carried by the word and the icon, so it survives a colour-blind palette and a
    monochrome screenshot. ``set_state`` takes a preview state key; ``set_result`` reports a
    finished command. ``text`` is the label tests and older code read.
    """

    OBJECT_NAME = "FoamCADStateLine"

    def __init__(self, parent):
        QtCore, QtGui = _qt()
        self.widget = QtGui.QWidget(parent)
        self.widget.setObjectName(self.OBJECT_NAME)
        row = QtGui.QHBoxLayout(self.widget)
        row.setContentsMargins(0, 0, 0, 0)
        self.icon = QtGui.QLabel(self.widget)
        self.icon.setObjectName("FoamCADStateIcon")
        self.icon.setFixedSize(16, 16)
        self.text = QtGui.QLabel("", self.widget)
        self.text.setObjectName("FoamCADStateText")
        self.text.setWordWrap(True)
        row.addWidget(self.icon)
        row.addWidget(self.text, 1)
        self.state = ""
        self.widget.setVisible(False)

    def _show(self, key, text, tip):
        self.state = key
        self.icon.setPixmap(state_icon(key).pixmap(16, 16))
        self.text.setText(text)
        self.widget.setToolTip(tip)
        self.widget.setAccessibleName("Status")
        self.widget.setAccessibleDescription(text)
        self.widget.setVisible(bool(text))

    def set_state(self, key, detail=""):
        """Show preview state *key* (pending / ready / approximate / stale / invalid) with *detail*."""
        self._show(key, panel_contract.preview_line(key, detail), tr(panel_contract.PREVIEW_STATES[key].tip))

    def set_result(self, ok, text):
        """Show the outcome of a command: *text* as given, with the ready or invalid icon."""
        self._show("ready" if ok else "invalid", text,
                   tr("The last action finished.") if ok else tr("The last action was refused; nothing changed."))

    def clear(self):
        self.state = ""
        self.icon.clear()
        self.text.setText("")
        self.widget.setVisible(False)


class PanelFrame:  # pragma: no cover - requires a GUI session
    """The one layout of a task panel, top to bottom:

    heading, target line, prompt, essentials form (labels above controls), collapsed advanced
    groups, state line, then the button row (extras, primary, secondary).
    """

    def __init__(self, body, title, prompt=""):
        QtCore, QtGui = _qt()
        self.body = body
        self.layout = QtGui.QVBoxLayout(body)
        self.layout.setContentsMargins(4, 4, 4, 4)
        self.layout.setSpacing(2)
        self.layout.setAlignment(QtCore.Qt.AlignTop)
        self.heading = QtGui.QLabel("<b>%s</b>" % title, body)
        self.heading.setObjectName("FoamCADPanelHeading")
        self.target = QtGui.QLabel("", body)
        self.target.setObjectName("FoamCADPanelTarget")
        self.target.setWordWrap(True)
        self.target.setVisible(False)
        self.prompt = QtGui.QLabel(prompt, body)
        self.prompt.setObjectName("FoamCADPanelPrompt")
        self.prompt.setWordWrap(True)
        self.prompt.setVisible(bool(prompt))
        for widget in (self.heading, self.target, self.prompt):
            self.layout.addWidget(widget)
        self.form = QtGui.QFormLayout()
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setVerticalSpacing(2)
        self.form.setRowWrapPolicy(QtGui.QFormLayout.WrapAllRows)
        self.layout.addLayout(self.form)
        self.state = StateLine(body)
        self.layout.addWidget(self.state.widget)
        self.footer = QtGui.QHBoxLayout()
        self.layout.addLayout(self.footer)
        self._errors = {}

    def set_target(self, text):
        self.target.setText(tr("Target: {text}").format(text=text) if text else "")
        self.target.setVisible(bool(text))

    def set_prompt(self, text):
        self.prompt.setText(text)
        self.prompt.setVisible(bool(text))

    def row(self, label, widget):
        """Add *widget* to the essentials under *label*, with room for an error beside it."""
        _, QtGui = _qt()
        holder = QtGui.QWidget(self.body)
        column = QtGui.QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(widget)
        error = QtGui.QLabel("", holder)
        error.setObjectName("FoamCADFieldError")
        error.setWordWrap(True)
        error.setVisible(False)
        column.addWidget(error)
        self.form.addRow(label, holder)
        self._errors[widget] = error
        return widget

    def length_row(self, label, value=0.0, *, kind="length", minimum=-1.0e6, maximum=1.0e6, decimals=4):
        """A number with its unit selector, the same control everywhere. Returns (spin, units).

        *value* and the limits are in the base unit (mm, deg). Picking another unit converts the
        shown number, so the quantity is kept; a length opens in the document schema's unit.
        """
        pair, spin, units = unit_spin(self.body, value, kind=kind, minimum=minimum, maximum=maximum,
                                      decimals=decimals)
        self.row(label, pair)
        self._errors[spin] = self._errors[pair]
        return spin, units

    def set_error(self, widget, text):
        """Explain a rejected value beside its control, and in the state line."""
        label = self._errors.get(widget)
        if label is not None:
            label.setText(tr("Invalid: {text}").format(text=text))
            label.setVisible(True)
        widget.setToolTip(text)
        widget.setAccessibleDescription("Invalid: " + text)
        self.state.set_state("invalid", text)

    def clear_error(self, widget):
        label = self._errors.get(widget)
        if label is not None:
            label.setText("")
            label.setVisible(False)
        widget.setAccessibleDescription("")

    def advanced(self, title):
        """A collapsed group below the essentials; returns its form layout."""
        _, QtGui = _qt()
        group = QtGui.QGroupBox(tr(title), self.body)  # BUG-2459: shown in the interface language
        group.setCheckable(True)
        group.setChecked(False)
        outer = QtGui.QVBoxLayout(group)
        content = QtGui.QWidget(group)
        content.setVisible(False)
        inner = QtGui.QFormLayout(content)
        inner.setRowWrapPolicy(QtGui.QFormLayout.WrapAllRows)
        outer.addWidget(content)
        group.toggled.connect(content.setVisible)
        self.layout.insertWidget(self.layout.indexOf(self.state.widget), group)
        return inner

    def buttons(self, primary, secondary="Cancel", extras=()):
        """The button row, in the fixed order extras..., primary, secondary. Returns {label: button}."""
        _, QtGui = _qt()
        made = {}
        for label in tuple(extras) + (primary, secondary):
            if not label:
                continue
            button = QtGui.QPushButton(tr(label), self.body)  # BUG-2459: keyed by the source text, shown translated
            self.footer.addWidget(button)
            made[label] = button
        return made


_COLUMNS = (
    "Color",
    "Display name",
    "Export name",
    "Role",
    "Members",
    "Parent volume",
    "Mapping confidence",
    "Validation status",
)

_REGION_TABS = ("Surfaces", "Volumes", "Interfaces", "Selection Sets", "Unassigned", "Invalid", "Usage")

DISPLAY_COLUMN = _COLUMNS.index("Display name")
EXPORT_COLUMN = _COLUMNS.index("Export name")
ROLE_COLUMN = _COLUMNS.index("Role")


def region_refs(row) -> tuple:
    """The faces a list row stands for, as ``Object.FaceN`` (A6-02); an Unassigned row is its own face."""
    members = row.get("members") or ()
    if not members and not row.get("sem_id") and "." in str(row.get("display_name", "")):
        members = (row["display_name"],)
    return tuple(str(member).split("#", 1)[-1] for member in members)


def rows_owning(rows, refs) -> list:
    """Indices of the rows holding any of the picked ``refs`` (a view pick selects its region's row)."""
    picked = set(refs)
    return [index for index, row in enumerate(rows) if picked.intersection(region_refs(row))]


def rename_request(column, sem_id, old, new):
    """``(operation, params)`` for an edited name cell, or None when nothing is to be sent (A6-02, A6-09)."""
    name = str(new).strip()
    if not sem_id or not name or name == str(old).strip():
        return None
    operation = {DISPLAY_COLUMN: "SEM.RENAME.DISPLAY", EXPORT_COLUMN: "SEM.RENAME.EXPORT"}.get(column)
    return (operation, {"region": sem_id, "name": name}) if operation else None


def merge_request(current, selected):
    """``SEM.SURFACE.MERGE`` for the selected rows: the current row survives, the others fold into it (A6-09)."""
    sources = [row["sem_id"] for row in selected if row.get("sem_id") and row["sem_id"] != current.get("sem_id")]
    if not current.get("sem_id") or not sources:
        raise ValueError(tr("select two or more regions to merge (Ctrl+click)"))
    roles = {row.get("role") for row in selected}
    if len(roles) != 1:
        raise ValueError(tr(
                "only regions of the same role merge (%s); reclassify first") % ", ".join(
                    role_text(role) for role in sorted(map(str, roles))))
    return "SEM.SURFACE.MERGE", {"into": current["sem_id"], "regions": sources}


def merge_warning(current, selected) -> str:
    """A6-09: the published export names a list merge retires (12.3), or "" when none is published."""
    gone = [row.get("export_name") or row.get("display_name") for row in selected
            if row.get("published") and row.get("sem_id") != current.get("sem_id")]
    if not gone:
        return ""
    return (tr("Merged: the published export name(s) %s no longer exist; anything downstream keyed on them must be "
            "updated (Ctrl+Z undoes the merge).") % ", ".join(repr(name) for name in gone))


#: A6-09: what the list says when a ribbon region action opens it (the action itself happens in the list).
REGION_ACTION_HINTS = {
    "rename_export": "Select the region's row (or pick one of its faces), then type the new export name in its "
                     "Export cell (F2 or double-click).",
    "merge": "Ctrl+click the regions to merge (or pick their faces), then right-click the one to keep: "
             "Merge selected into this region. The others are deleted; Ctrl+Z undoes it.",
}


def region_action_step(action, selected_count):
    """A6-09: ``"edit"`` when a ribbon region action can act on the list's selection now, else ``"hint"``."""
    if action == "rename_export" and selected_count == 1:
        return "edit"
    return "hint"


def _attach_report_view(tabs):  # pragma: no cover - requires a GUI session
    """Put FoamCAD's Report View in front of the region tables, as tab 0.

    Asked for from review: the report belongs beside Surfaces, Volumes and
    Interfaces rather than in a dock of its own competing for the same bottom
    strip of the window.

    The widget is *moved*, not copied -- FoamCAD builds exactly one report view
    and `MainWindow.cpp` registers its dock with `DockWindowManager` -- so the
    now-empty dock is hidden and the ribbon's Panels > Report View control is
    redirected to select this tab instead of toggling a dock with nothing in it.
    Returns None when the build has no report view, which leaves the panel
    exactly as it was rather than failing to open.
    """
    from .ribbon import DOCK_CONTROLS, find_dock  # noqa: PLC0415

    # Resolved tolerantly, and this is why: the dock is registered as
    # `Std_ReportView` but the widget that reaches the window carries the
    # objectName `Report view`, so looking for the registered name alone found
    # nothing and this silently did not attach.
    source = find_dock(*DOCK_CONTROLS["report-view"])
    view = source.widget() if source is not None else None
    if view is None:
        return None
    tabs.insertTab(0, view, tr("Report"))
    source.hide()
    return view


def show_report_tab():  # pragma: no cover - requires a GUI session
    """Open the panel and bring the Report View tab forward."""
    dock = show_named_regions_panel()
    tabs = getattr(dock, "_foamcad_tabs", None)
    report = getattr(dock, "_foamcad_report", None)
    if tabs is not None and report is not None:
        tabs.setCurrentIndex(tabs.indexOf(report))
    elif report is None:
        return _show_stock_report_dock()
    dock.show()
    dock.raise_()
    return dock


def _show_stock_report_dock():
    """The Report tab failed to attach, so show FoamCAD's own Report dock (row 15)."""
    from .ribbon import DOCK_CONTROLS, find_dock  # noqa: PLC0415

    stock = find_dock(*DOCK_CONTROLS["report-view"])
    if stock is None:
        user_warning(tr("[FoamCAD] Report View: the Report tab is missing and this build has "
                     "no Report dock to fall back to\n"))
        return None
    user_warning(tr("[FoamCAD] Report View: the Report tab is missing from the Named Regions "
                 "panel; showing the stock Report dock instead\n"))
    stock.show()
    stock.raise_()
    return stock


#: D-B034-4: the height (px) the docked Named Regions panel opens at, so its table shows several rows under the
#: tab bar, status, note and button row (it opened about 210 px high: one row).
REGIONS_DOCK_HEIGHT = 340


def _open_tall_enough(dock):  # pragma: no cover - requires a GUI session
    """D-B034-4: a docked, shorter Named Regions panel is raised to ``REGIONS_DOCK_HEIGHT``; a taller one or one
    the person floated keeps its size."""
    QtCore, _QtGui = _qt()
    window = FoamGui.getMainWindow()
    if window is None or dock.isFloating() or dock.height() >= REGIONS_DOCK_HEIGHT:
        return
    window.resizeDocks([dock], [REGIONS_DOCK_HEIGHT], QtCore.Qt.Vertical)


def show_named_regions_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the Named Regions dock panel."""
    QtCore, QtGui = _qt()

    existing = _find_dock("FoamCADNamedRegions")
    if existing is not None:
        existing.show()
        existing.raise_()
        _open_tall_enough(existing)
        _refresh(existing)
        _PANEL[0] = existing
        return existing

    main_window = FoamGui.getMainWindow()
    dock = QtGui.QDockWidget(tr("FoamCAD Named Regions"), main_window)
    dock.setObjectName("FoamCADNamedRegions")

    body = QtGui.QWidget(dock)
    layout = QtGui.QVBoxLayout(body)

    # CF-6: "N regions need review" with an accept-all, shown only while there is a queue.
    banner = QtGui.QWidget(body)
    banner.setObjectName("FoamCADRegionsReviewBanner")
    banner_row = QtGui.QHBoxLayout(banner)
    banner_row.setContentsMargins(0, 0, 0, 0)
    banner_text = QtGui.QLabel("", banner)
    banner_text.setObjectName("FoamCADRegionsReviewText")
    accept_all = QtGui.QPushButton(tr("Accept all"), banner)
    accept_all.setObjectName("FoamCADRegionsAcceptAll")
    accept_all.setToolTip(tr("Record that you reviewed every mapping awaiting review and they are right "
                          "(regions with no members stay in the queue)."))
    accept_all.clicked.connect(lambda: _accept_all(dock))
    banner_row.addWidget(banner_text, 1)
    banner_row.addWidget(accept_all)
    banner.setVisible(False)
    layout.addWidget(banner)

    tabs = QtGui.QTabWidget(body)
    report = _attach_report_view(tabs)
    tables = {}
    for label in _REGION_TABS:
        table = QtGui.QTableWidget(0, len(_COLUMNS), tabs)
        table.setObjectName("FoamCADNamedRegions" + label.replace(" ", ""))
        table.setHorizontalHeaderLabels([tr(c) for c in _COLUMNS])
        table.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
        # A6-02: Ctrl/Shift+click selects several rows (merge, accept, zoom), a row click selects its
        # faces in the view, and the name cells rename in place (F2, double-click, click again).
        table.setSelectionMode(QtGui.QAbstractItemView.ExtendedSelection)
        table.setEditTriggers(QtGui.QAbstractItemView.EditKeyPressed
                              | QtGui.QAbstractItemView.SelectedClicked
                              | QtGui.QAbstractItemView.DoubleClicked)
        table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        table.itemChanged.connect(lambda item, t=table: _cell_edited(dock, t, item))
        table.itemSelectionChanged.connect(lambda t=table: _rows_selected(dock, t))
        table.customContextMenuRequested.connect(lambda pos, t=table: _row_menu(dock, t, pos))
        # A6-08: Del deletes the selected named regions (SEM.REGION.DELETE); while a cell is being
        # edited the editor has the key, so typing in a name never deletes.
        delete_key = QtGui.QShortcut(QtGui.QKeySequence(QtGui.QKeySequence.Delete), table)
        delete_key.setContext(QtCore.Qt.WidgetShortcut)
        delete_key.activated.connect(lambda: _delete_regions(dock))
        table.verticalHeader().setVisible(False)
        tabs.addTab(table, tr(label))
        tables[label] = table
    layout.addWidget(tabs)
    guard_table_edits(dock, list(tables.values()))  # BUG-2430

    status = QtGui.QLabel("", body)
    layout.addWidget(status)

    # A6-09: the reviewer note is typed here, before Accept/Reject, instead of in a prompt after it.
    note = QtGui.QLineEdit(body)
    note.setObjectName("FoamCADRegionsReviewNote")
    note.setPlaceholderText(tr("Reviewer note (optional; recorded in the journal with Accept / Reject)"))
    layout.addWidget(note)

    buttons = QtGui.QHBoxLayout()
    region_actions = []
    for label, slot in (
        ("Refresh", lambda: _refresh(dock)),
        ("Rename", lambda: _rename(dock)),
        ("Classify", lambda: _classify(dock)),
        ("Add Selected Faces", lambda: _add_members(dock)),
        ("Accept Mapping", lambda: _resolve(dock, "accept")),
        ("Reject Mapping", lambda: _resolve(dock, "reject")),
        ("Export CSV...", lambda: _export_csv(dock)),
        ("Import CSV...", lambda: _import_csv(dock)),
    ):
        button = QtGui.QPushButton(tr(label), body)
        button.setObjectName("FoamCADRegions" + label.rstrip(".").replace(" ", ""))
        button.clicked.connect(slot)
        buttons.addWidget(button)
        if label != "Refresh":
            region_actions.append(button)
    layout.addLayout(buttons)

    # None of these act on the report log, so on that tab they are controls
    # that cannot do anything. Refresh is left alone -- it reloads the tables
    # underneath and is meaningful whichever tab is in front.
    def _sync_actions():
        on_region = tabs.currentWidget() in tables.values()
        for button in region_actions:
            button.setEnabled(on_region)

    tabs.currentChanged.connect(lambda _index: _sync_actions())

    # First in the tab bar, but not the tab that opens. Activating the Regions
    # workspace opens this panel, and landing a user on a log when they asked
    # for regions would be the wrong default.
    tabs.setCurrentIndex(tabs.indexOf(tables["Surfaces"]))
    _sync_actions()

    dock.setWidget(body)
    dock._foamcad_region_actions = region_actions
    dock._foamcad_tabs = tabs
    dock._foamcad_report = report
    dock._foamcad_tables = tables
    dock._foamcad_table = tables["Surfaces"]
    dock._foamcad_status = status
    dock._foamcad_note = note
    dock._foamcad_review_banner, dock._foamcad_review_text = banner, banner_text
    dock._foamcad_accept_all = accept_all
    main_window.addDockWidget(QtCore.Qt.BottomDockWidgetArea, dock)
    try:  # D-B033-5: tabbed with an open Pairs / CFD Data panel, not beside it (the window grew past the screen)
        from .panel_pairs import bottom_partner  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from panel_pairs import bottom_partner  # type: ignore[no-redef]  # noqa: PLC0415
    partner = bottom_partner(main_window, dock)
    if partner is not None:
        main_window.tabifyDockWidget(partner, dock)
        QtCore.QTimer.singleShot(0, dock.raise_)  # the tab just made comes to the front once the layout settles
    _open_tall_enough(dock)
    _PANEL[0] = dock
    _refresh(dock)
    follow_document("FoamCADNamedRegions", _refresh)
    _follow_view_picks()
    return dock


def _facade():
    doc = FoamApp.ActiveDocument
    if doc is None:
        return None
    from .commands import session  # noqa: PLC0415

    return session(doc)


def _refresh(dock):  # pragma: no cover - requires a GUI session
    # BUG-2430: never rebuild the rows under an open name editor; refresh once it closes.
    _edit_guarded(dock, "refresh", lambda: _refresh_now(dock))


def _refresh_now(dock):  # pragma: no cover - requires a GUI session
    QtCore, QtGui = _qt()
    dock._foamcad_document = FoamApp.ActiveDocument
    from .commands import session_if_ready  # noqa: PLC0415

    # A stepped open exposes the document before its saved region table has loaded (BUG-4615).
    document = dock._foamcad_document
    facade = session_if_ready(document, then=lambda: _refresh(dock)) if document is not None else None
    rows = facade.named_regions() if facade is not None else []
    selection_rows = facade.selection_sets() if facade is not None else []
    unassigned = facade.unassigned_faces() if facade is not None else []

    categorized = {name: [] for name in _REGION_TABS}
    categorized["Selection Sets"].extend(selection_rows)
    categorized["Unassigned"].extend(
        {
            "sem_id": "",
            "display_name": reference,
            "export_name": "—",
            "role": "unassigned face",  # i18n-ok: a role code, drawn through role_text
            "member_count": 1,
            "review_state": "invalid",
            "locked": False,
            "color": None,
            "parent_volume": "—",
            "mapping_confidence": "—",
        }
        for reference in unassigned
    )
    pending = 0
    for row in rows:
        review = row["review_state"]
        if review in ("pending_review", "invalidated"):
            pending += 1
        kind = str(row.get("kind", ""))
        if "surface" in kind or "surfreg" in kind:
            categorized["Surfaces"].append(row)
        elif "volume" in kind or "volreg" in kind:
            categorized["Volumes"].append(row)
        else:
            categorized["Interfaces"].append(row)
        if review in ("pending_review", "invalidated") or row.get("membership_status") not in ("valid", "current"):
            categorized["Invalid"].append(row)
        categorized["Usage"].append(row)

    for label in _REGION_TABS:
        table = dock._foamcad_tables[label]
        tab_rows = categorized[label]
        table.blockSignals(True)   # filling is not an edit or a pick (A6-02)
        table._foamcad_rows = tab_rows
        table.setRowCount(len(tab_rows))
        for index, row in enumerate(tab_rows):
            renamable = label not in ("Selection Sets", "Unassigned") and bool(row.get("sem_id"))
            review = row.get("review_state", "current")
            color = row.get("color")
            role_cell = (tr("{role} [critical]").format(role=role_text(row["role"])) if row.get("critical")
                         else role_text(row["role"]))
            if row.get("patch_type"):   # BUG-4664: the patch type the person set, not the role's own
                role_cell = "%s (%s)" % (role_cell, row["patch_type"])  # i18n-ok: an OpenFOAM keyword
            values = (
                "" if color else "—",
                row["display_name"],
                row["export_name"],
                role_cell,
                str(row["member_count"]),
                str(row.get("parent_volume") or "—"),
                str(row.get("mapping_confidence") or "—"),
                review + (" [locked]" if row.get("locked") else ""),
            )
            for column, value in enumerate(values):
                item = QtGui.QTableWidgetItem(str(value))
                if column == 0 and color:
                    try:
                        channels = [float(channel) for channel in color[:3]]
                        if any(channel > 1.0 for channel in channels):
                            channels = [channel / 255.0 for channel in channels]
                        item.setBackground(QtGui.QColor.fromRgbF(*channels))
                        item.setToolTip(tr("Region color: {tuple}").format(tuple=str(tuple(color))))
                    except Exception:  # noqa: BLE001 - unknown colors show no fake swatch
                        item.setText("—")
                if column == 1 and row.get("sem_id"):
                    item.setData(QtCore.Qt.UserRole, row["sem_id"])
                if not (renamable and column in (DISPLAY_COLUMN, EXPORT_COLUMN)):
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                table.setItem(index, column, item)
        table.blockSignals(False)
        table.resizeColumnsToContents()
        count = len(tab_rows)
        # Looked up rather than counted from _REGION_TABS: the Report View sits
        # in front of these tables, so a table's position in that tuple is no
        # longer its position in the tab bar and renaming by index renamed the
        # wrong tab.
        dock._foamcad_tabs.setTabText(
            dock._foamcad_tabs.indexOf(table),
            "%s (%d)" % (tr(label), count) if label in ("Unassigned", "Invalid") else tr(label),  # i18n-ok: layout
        )

    banner = getattr(dock, "_foamcad_review_banner", None)
    if banner is not None:
        banner.setVisible(pending > 0)
        dock._foamcad_review_text.setText(
            trn("%d region needs review", "%d regions need review", pending) % pending
        )
    dock._foamcad_status.setText(
        tr("%d region(s), %d selection set(s), %d unassigned, %d awaiting review")
        % (len(rows), len(selection_rows), len(unassigned), pending)
        if rows or selection_rows or unassigned
        else tr("no named regions, selection sets, or unassigned geometry in the active document")
    )


def _selected_sem_id(dock):  # pragma: no cover - requires a GUI session
    QtCore, _ = _qt()
    table = dock._foamcad_tabs.currentWidget()
    # The Report View is a tab here too, and it is not a region table. Asking it
    # for a current row raises, so a user on that tab pressing Rename would have
    # got a traceback instead of the instruction below.
    if table not in dock._foamcad_tables.values():
        user_error(
            tr("[FoamCAD] open a region tab (Surfaces, Volumes, ...) and select a row first\n")
        )
        return None
    row = table.currentRow()
    if row < 0:
        user_error(tr("[FoamCAD] select a region row first\n"))
        return None
    if FoamApp.ActiveDocument is not getattr(dock, "_foamcad_document", FoamApp.ActiveDocument):
        _refresh(dock)
        user_error(tr("[FoamCAD] the active document changed; the table was refreshed, select the row again\n"))
        return None
    return table.item(row, 1).data(QtCore.Qt.UserRole)


def _invoke_and_refresh(dock, operation_id, **params):  # pragma: no cover
    from .commands import invoke  # noqa: PLC0415

    return invoke(operation_id, then=lambda _result: _refresh(dock), **params)   # 2D.2: refresh once it ended


def _region_table(dock):  # pragma: no cover - requires a GUI session
    table = dock._foamcad_tabs.currentWidget()
    return table if table in dock._foamcad_tables.values() else None


def _row_record(table, index):  # pragma: no cover - requires a GUI session
    rows = getattr(table, "_foamcad_rows", ())
    return rows[index] if 0 <= index < len(rows) else None


def _selected_records(table):  # pragma: no cover - requires a GUI session
    picked = sorted({index.row() for index in table.selectedIndexes()})
    return [record for record in (_row_record(table, index) for index in picked) if record is not None]


def _menu_action(menu, text, slot, enabled=True):  # pragma: no cover - requires a GUI session
    action = menu.addAction(text)
    action.triggered.connect(lambda *_args: slot())
    action.setEnabled(bool(enabled))
    return action


def _cell_edited(dock, table, item):  # pragma: no cover - requires a GUI session
    """A6-02: an edited Display/Export name cell renames the region; anything else is put back."""
    record = _row_record(table, item.row())
    if record is None:
        return
    column = item.column()
    old = record.get("display_name" if column == DISPLAY_COLUMN else "export_name", "")
    request = rename_request(column, record.get("sem_id"), old, item.text())
    if request is None:
        table.blockSignals(True)
        item.setText(str(old))
        table.blockSignals(False)
        return
    _invoke_and_refresh(dock, request[0], **request[1])


def _show_rows_in_view(dock, records, frame):  # pragma: no cover - requires a GUI session
    from .issue_list import show_refs  # noqa: PLC0415

    refs = [ref for record in records for ref in region_refs(record)]
    dock._foamcad_syncing = True
    try:
        return show_refs(refs, frame=frame) if refs else 0
    finally:
        dock._foamcad_syncing = False


def _rows_selected(dock, table):  # pragma: no cover - requires a GUI session
    """A6-02: selecting rows selects (and highlights) their faces in the view."""
    if getattr(dock, "_foamcad_syncing", False):
        return
    records = _selected_records(table)
    if records:
        _show_rows_in_view(dock, records, frame=False)


def _zoom_to(dock):  # pragma: no cover - requires a GUI session
    table = _region_table(dock)
    if table is not None and not _show_rows_in_view(dock, _selected_records(table), frame=True):
        user_error(tr("[FoamCAD] select a region row with members first\n"))


_REGION_PICKS = [None]


def _follow_view_picks():  # pragma: no cover - requires a GUI session
    """A6-02: a face picked in the view selects the row(s) of the region(s) that own it."""
    if _REGION_PICKS[0] is not None:
        return
    QtCore, _ = _qt()

    class _RegionPickFollower:
        def _changed(self, *_args):
            dock = _PANEL[0]
            if dock is None or getattr(dock, "_foamcad_syncing", False):
                return
            # BUG-2430: the row sync waits for an open name editor to close.
            QtCore.QTimer.singleShot(0, lambda: _edit_guarded(dock, "rows", lambda: _select_owning_rows(dock)))

        addSelection = removeSelection = setSelection = clearSelection = _changed

    _REGION_PICKS[0] = _RegionPickFollower()
    FoamGui.Selection.addObserver(_REGION_PICKS[0])


def _select_owning_rows(dock):  # pragma: no cover - requires a GUI session
    QtCore, _ = _qt()
    try:
        if not dock.isVisible():
            return
    except RuntimeError:   # the dock was deleted
        return
    table = _region_table(dock)
    if table is None:
        return
    refs = [
        "%s.%s" % (pick.ObjectName, sub) if sub else pick.ObjectName
        for pick in FoamGui.Selection.getSelectionEx()
        for sub in (pick.SubElementNames or ("",))
    ]
    owning = rows_owning(getattr(table, "_foamcad_rows", ()), refs)
    if not owning:
        # Faces no region owns yet (about to be added with "Add selected faces"): the row stays selected.
        return
    model = table.selectionModel()
    flags = QtCore.QItemSelectionModel.Select | QtCore.QItemSelectionModel.Rows
    dock._foamcad_syncing = True
    table.blockSignals(True)
    try:
        table.clearSelection()
        for index in owning:
            model.select(table.model().index(index, 0), flags)
    finally:
        table.blockSignals(False)
        dock._foamcad_syncing = False
    if owning:
        table.scrollToItem(table.item(owning[0], DISPLAY_COLUMN))


def _row_menu(dock, table, pos):  # pragma: no cover - requires a GUI session
    """A6-02: right-click on a row; ``popup`` (not ``exec``), so nothing waits on the menu."""
    QtCore, QtGui = _qt()
    row = table.rowAt(pos.y())
    if row >= 0 and row not in {index.row() for index in table.selectedIndexes()}:
        table.selectRow(row)
    if row >= 0:   # the clicked row is the one the others merge into; the multi-row selection stays
        table.setCurrentCell(row, DISPLAY_COLUMN, QtCore.QItemSelectionModel.NoUpdate)
    record = _row_record(table, table.currentRow()) or {}
    sem_id = record.get("sem_id")
    renamable = bool(sem_id) and table not in (dock._foamcad_tables["Selection Sets"],
                                               dock._foamcad_tables["Unassigned"])
    menu = QtGui.QMenu(table)
    menu.setObjectName("FoamCADRegionsMenu")
    menu.setAttribute(QtCore.Qt.WA_DeleteOnClose)
    _menu_action(menu, tr("Rename"), lambda: _rename(dock), renamable)
    _menu_action(menu, tr("Rename export name"), lambda: _rename(dock, EXPORT_COLUMN), renamable)
    roles = menu.addMenu(tr("Classify"))
    roles.setEnabled(renamable)
    if renamable:
        _fill_roles(roles, dock, sem_id)
        _fill_patch_types(menu, dock, record)
    _menu_action(menu, tr("Add selected faces"), lambda: _add_members(dock), renamable)
    _menu_action(menu, tr("Remove selected faces"), lambda: _remove_members(dock),
                 renamable and str(sem_id).startswith("surfreg_"))
    _menu_action(menu, tr("Create one region per selected face"), lambda: _region_per_face(dock), True)
    _menu_action(menu, tr("Merge selected into this region"), lambda: _merge_selected(dock),
                 renamable and len(_selected_records(table)) > 1)
    _menu_action(menu, tr("Color..."), lambda: _pick_color(dock), renamable)
    _menu_action(menu, tr("Default color"), lambda: _set_color(dock, None), renamable)
    menu.addSeparator()
    _menu_action(menu, tr("Delete"), lambda: _delete_regions(dock), renamable)
    forced = getattr(dock, "_foamcad_force_delete", None)
    if renamable and forced and forced == _named_selection(table):
        _menu_action(menu, tr("Delete anyway (drop the references)"), lambda: _delete_regions(dock, force=True))
    menu.addSeparator()
    _menu_action(menu, tr("Accept mapping"), lambda: _resolve(dock, "accept"), bool(sem_id))
    _menu_action(menu, tr("Reject mapping"), lambda: _resolve(dock, "reject"), bool(sem_id))
    menu.addSeparator()
    _menu_action(menu, tr("Zoom to"), lambda: _zoom_to(dock), bool(_selected_records(table)))
    menu.popup(table.viewport().mapToGlobal(pos))
    return menu


def _merge_selected(dock):  # pragma: no cover - requires a GUI session
    table = _region_table(dock)
    if table is None:
        user_error(tr("[FoamCAD] open a region tab and select the regions to merge\n"))
        return None
    current, selected = _row_record(table, table.currentRow()) or {}, _selected_records(table)
    try:
        operation, params = merge_request(current, selected)
    except ValueError as exc:
        user_error(tr("[FoamCAD] Merge: %s\n") % kernel_words(exc))
        return None
    warning = merge_warning(current, selected)
    from .commands import invoke  # noqa: PLC0415

    def merged(result):   # 2D.2: once it ended; the warning only for a merge that landed
        _refresh(dock)
        if warning and result is not None and (getattr(result, "succeeded", False)
                                               or getattr(result, "needs_review", False)):
            user_warning("[FoamCAD] %s\n" % warning)

    return invoke(operation, then=merged, **params)


def start_region_action(action):  # pragma: no cover - requires a GUI session
    """A6-09: Rename Export Name / Merge Regions from the ribbon open the Regions list on the picked regions.

    One picked region and Rename Export: its Export cell opens for typing. Otherwise the list says how to do
    it there; no dialog chain.
    """
    QtCore, _ = _qt()
    dock = show_named_regions_panel()
    table = dock._foamcad_tables["Surfaces"]
    dock._foamcad_tabs.setCurrentWidget(table)
    _select_owning_rows(dock)
    rows = sorted({index.row() for index in table.selectedIndexes()})
    if rows:
        table.setCurrentCell(rows[0], DISPLAY_COLUMN, QtCore.QItemSelectionModel.NoUpdate)
    if region_action_step(action, len(rows)) == "edit":
        _rename(dock, EXPORT_COLUMN)
    else:
        user_message("[FoamCAD] %s\n" % tr(REGION_ACTION_HINTS[action]))
    return dock


def _rename(dock, column=DISPLAY_COLUMN):  # pragma: no cover - requires a GUI session
    """A6-02: open the name cell for typing in place (Enter renames, Esc keeps the old name)."""
    sem_id = _selected_sem_id(dock)
    if sem_id is None:
        return
    table = _region_table(dock)
    if not sem_id or table in (dock._foamcad_tables["Selection Sets"], dock._foamcad_tables["Unassigned"]):
        user_error(tr("[FoamCAD] only a named region is renamed here; select a region row\n"))
        return
    item = table.item(table.currentRow(), column)
    table.setCurrentItem(item)
    table.editItem(item)


def _fill_roles(menu, dock, sem_id):  # pragma: no cover - requires a GUI session
    from foamcad.naming.handlers import SURFACE_ROLES, VOLUME_ROLES  # noqa: PLC0415

    # BUG-1863: a surface region (an extracted opening, a capped end) is classified inlet/outlet/wall
    # here too; the role is picked by the user, never read from the region's name.
    surface = str(sem_id).startswith("surfreg_")
    operation = "SEM.SURFACE.CLASSIFY" if surface else "SEM.VOLUME.CLASSIFY"
    for role in sorted(r.value for r in (SURFACE_ROLES if surface else VOLUME_ROLES)):
        _menu_action(menu, role_text(role),
                     lambda role=role: _invoke_and_refresh(dock, operation, region=sem_id, role=role))


def _fill_patch_types(menu, dock, record):  # pragma: no cover - requires a GUI session
    if not str(record.get("sem_id")).startswith("surfreg_"):
        return
    from .foammesh_model import patch_type_choices  # noqa: PLC0415

    choices, sem_id = patch_type_choices(record), record["sem_id"]
    sub = menu.addMenu(tr("Patch type") if choices else tr("Patch type (set by its pair)"))
    sub.setObjectName("FoamCADRegionsPatchTypeMenu")
    sub.setEnabled(bool(choices))
    for value, checked in choices:
        action = _menu_action(sub, value or tr("Default for its role"),
                              lambda value=value: _invoke_and_refresh(dock, "SEM.SURFACE.SET_PATCH_TYPE",
                                                                      region=sem_id, patch_type=value))
        action.setCheckable(True)
        action.setChecked(checked)


def _classify(dock):  # pragma: no cover - requires a GUI session
    """A6-09: the roles drop down as a menu under the pointer; a click classifies, nothing to confirm."""
    QtCore, QtGui = _qt()
    sem_id = _selected_sem_id(dock)
    if not sem_id:
        if sem_id is not None:
            user_error(tr("[FoamCAD] select a named region row to classify\n"))
        return None
    menu = QtGui.QMenu(dock)
    menu.setObjectName("FoamCADRegionsRoleMenu")
    menu.setAttribute(QtCore.Qt.WA_DeleteOnClose)
    _fill_roles(menu, dock, sem_id)
    table = _region_table(dock)
    _fill_patch_types(menu, dock, _row_record(table, table.currentRow()) or {})
    menu.popup(QtGui.QCursor.pos())
    return menu


def _add_members(dock):  # pragma: no cover - requires a GUI session
    sem_id = _selected_sem_id(dock)
    if sem_id is None:
        return
    from .commands import _selected_face_refs  # noqa: PLC0415

    refs = _selected_face_refs()
    if not refs:
        user_error(tr("[FoamCAD] select faces in the 3D view first\n"))
        return
    _invoke_and_refresh(dock, "SEM.SURFACE.ADD_MEMBER", region=sem_id, members=refs)


def region_edit_message(operation_id, result) -> str:
    """A6-08: the line the Regions panel shows after a list edit; a refusal's own reason, else what changed."""
    if result is None:
        return ""
    if not getattr(result, "succeeded", False):
        return tr("%s refused: %s") % (tr(_EDIT_VERBS.get(operation_id, operation_id)),
                                   kernel_words(getattr(result, "message", "")) or getattr(result, "status", ""))
    payload = {}
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", "") in _EDIT_ARTIFACTS.values():
            payload = getattr(artifact, "payload", {}) or {}
    if operation_id == "SEM.REGION.DELETE":
        return tr("deleted %d region(s); %d face(s) are unassigned again") % (
            len(payload.get("deleted", ())), len(payload.get("released_faces", ())))
    if operation_id == "SEM.SURFACE.REMOVE_MEMBER":
        return tr("removed %d face(s); %s remain") % (len(payload.get("removed", ())), payload.get("remaining", "?"))
    if operation_id == "SEM.SURFACE.CREATE.BATCH":
        return tr("created %d region(s) in one step") % len(payload.get("created", ()))
    if operation_id == "SEM.REGION.SET_COLOR":
        return tr("colour cleared") if payload.get("color") is None else tr("colour set")
    return ""


#: A6-08: the list edits and the artifact each reports.
_EDIT_ARTIFACTS = {
    "SEM.REGION.DELETE": "semantic_regions_deleted",
    "SEM.SURFACE.REMOVE_MEMBER": "semantic_members_removed",
    "SEM.REGION.SET_COLOR": "semantic_region_color",
    "SEM.SURFACE.CREATE.BATCH": "semantic_regions_created",
}
_EDIT_VERBS = {
    "SEM.REGION.DELETE": "Delete", "SEM.SURFACE.REMOVE_MEMBER": "Remove faces",
    "SEM.REGION.SET_COLOR": "Color", "SEM.SURFACE.CREATE.BATCH": "Create regions",
}


def faces_as_regions(refs) -> list:
    """SEM.SURFACE.CREATE.BATCH entries, one region per picked face, named after the face."""
    seen, entries = set(), []
    for ref in refs:
        ref = str(ref).strip()
        if ref and ref not in seen:
            seen.add(ref)
            entries.append({"name": ref.replace(".", " "), "members": [ref]})
    return entries


def _named_selection(table):  # pragma: no cover - requires a GUI session
    return [record["sem_id"] for record in _selected_records(table) if record.get("sem_id")]


def _edit_done(dock, operation_id, after=None):  # pragma: no cover - requires a GUI session
    """A6-08: the `then=` of one list edit; the panel refreshes and its status line says what happened or why not."""
    def done(result):
        _refresh(dock)
        text = region_edit_message(operation_id, result)
        if text:
            dock._foamcad_status.setText(text)
        if after is not None:
            after(result)

    return done


def _delete_regions(dock, force=False):  # pragma: no cover - requires a GUI session
    table = _region_table(dock)
    if table is None or table in (dock._foamcad_tables["Selection Sets"], dock._foamcad_tables["Unassigned"]):
        return None
    regions = _named_selection(table)
    if not regions:
        dock._foamcad_status.setText(tr("select the named regions to delete"))
        return None
    dock._foamcad_force_delete = None

    def after(result):
        # A reference refusal (not a lock) may be overridden, only as a second, explicit action.
        if result is not None and not getattr(result, "succeeded", False) and not force \
                and "lock" not in str(getattr(result, "message", "")).lower():
            dock._foamcad_force_delete = regions
            dock._foamcad_status.setText(tr("{text} -- right-click > Delete anyway removes it with its "
                                            "references").format(
                                             text=dock._foamcad_status.text()))

    params = {"regions": regions}
    if force:
        params["force"] = True
    from .commands import invoke  # noqa: PLC0415

    return invoke("SEM.REGION.DELETE", then=_edit_done(dock, "SEM.REGION.DELETE", after), **params)


def _remove_members(dock):  # pragma: no cover - requires a GUI session
    sem_id = _selected_sem_id(dock)
    if sem_id is None:
        return None
    from .commands import _selected_face_refs  # noqa: PLC0415

    refs = _selected_face_refs()
    if not refs:
        dock._foamcad_status.setText(tr("pick the faces to remove from the region in the 3D view first"))
        return None
    from .commands import invoke  # noqa: PLC0415

    return invoke("SEM.SURFACE.REMOVE_MEMBER", then=_edit_done(dock, "SEM.SURFACE.REMOVE_MEMBER"),
                  region=sem_id, members=refs)


def _region_per_face(dock):  # pragma: no cover - requires a GUI session
    from .commands import _selected_face_refs  # noqa: PLC0415

    entries = faces_as_regions(_selected_face_refs())
    if not entries:
        dock._foamcad_status.setText(tr("pick the faces in the 3D view first; each becomes one region"))
        return None
    from .commands import invoke  # noqa: PLC0415

    return invoke("SEM.SURFACE.CREATE.BATCH", then=_edit_done(dock, "SEM.SURFACE.CREATE.BATCH"), regions=entries)


def _set_color(dock, color):  # pragma: no cover - requires a GUI session
    table = _region_table(dock)
    regions = _named_selection(table) if table is not None else []
    if not regions:
        dock._foamcad_status.setText(tr("select the named regions to colour"))
        return None
    params = {"regions": regions}
    if color is not None:
        params["color"] = [round(float(c), 6) for c in color]
    from .commands import invoke  # noqa: PLC0415

    return invoke("SEM.REGION.SET_COLOR", then=_edit_done(dock, "SEM.REGION.SET_COLOR"), **params)


def _pick_color(dock):  # pragma: no cover - requires a GUI session
    """The stock colour dialog, opened with open() (no exec); a chosen colour recolours the selected rows."""
    _, QtGui = _qt()
    dialog = QtGui.QColorDialog(dock)
    dialog.setAttribute(_qt()[0].Qt.WA_DeleteOnClose)
    dialog.setWindowTitle(tr("Region colour"))
    dialog.colorSelected.connect(lambda colour: _set_color(dock, (colour.redF(), colour.greenF(), colour.blueF())))
    dialog.open()
    return dialog


def _resolve(dock, decision):  # pragma: no cover - requires a GUI session
    """Accept or reject every selected row's mapping; the note comes from the panel's note field (A6-09)."""
    table = _region_table(dock)
    if _selected_sem_id(dock) is None or table is None:
        return
    regions = [record["sem_id"] for record in _selected_records(table) if record.get("sem_id")]
    if not regions:
        user_error(tr("[FoamCAD] select a named region row first\n"))
        return
    note = _take_note(dock)
    for region in regions:
        _invoke_and_refresh(dock, "SEM.REVIEW.RESOLVE", region=region, decision=decision, note=note)


def _take_note(dock):  # pragma: no cover - requires a GUI session
    """The reviewer note typed in the panel (recorded in the journal, 12.15), cleared once used."""
    field = getattr(dock, "_foamcad_note", None)
    if field is None:
        return ""
    note = str(field.text()).strip()
    field.clear()
    return note


def _accept_all(dock):  # pragma: no cover - requires a GUI session
    """The reviewer accepts every mapping awaiting review (SEM.REVIEW.ACCEPT_ALL, a human decision)."""
    return _invoke_and_refresh(dock, "SEM.REVIEW.ACCEPT_ALL", note=_take_note(dock))


def _export_csv(dock, path=None):  # pragma: no cover - requires a GUI session
    """Write the region names to a CSV file (SEM.REGIONS.EXPORT_CSV)."""
    from .commands import invoke  # noqa: PLC0415

    try:
        from .commands_document import artifact  # noqa: PLC0415
    except ImportError:
        from commands_document import artifact  # type: ignore[no-redef]
    from .options_host import file_dialog  # noqa: PLC0415

    if path is None:
        path = file_dialog("save", dock, tr("Export region names"), "CSV (*.csv)", key="csv", name="regions.csv")
    if not path:
        return None
    def done(result):   # 2D.2: written once its worker ends
        if result is None or not result.succeeded:
            dock._foamcad_status.setText(kernel_words(getattr(result, "message", "")) or tr("export failed"))
            return
        payload = artifact(result, "regions_csv")
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(payload["csv"])
        dock._foamcad_status.setText(tr("exported %d region name(s) to %s") % (payload["count"], path))

    if invoke("SEM.REGIONS.EXPORT_CSV", then=done) is None:
        return None
    return path


def _import_csv(dock, path=None):  # pragma: no cover - requires a GUI session
    """Rename regions from a CSV file (SEM.REGIONS.IMPORT_CSV); all rows apply or none do."""
    from .options_host import file_dialog  # noqa: PLC0415

    if path is None:
        path = file_dialog("open", dock, tr("Import region names"), "CSV (*.csv)", key="csv")
    if not path:
        return None
    with open(path, encoding="utf-8-sig", newline="") as handle:
        text = handle.read()
    return _invoke_and_refresh(dock, "SEM.REGIONS.IMPORT_CSV", csv=text)


# ==========================================================================
# The parametric feature browser (FC3 deliverable, 7.7)
# ==========================================================================
#
# 7.7 sets the requirement:
#
#     The simplified UI need not expose every internal FoamCAD feature node,
#     but advanced users must be able to inspect the underlying history.
#
# The *query* half of this has existed since WP-B6: `foamcad/cad/browser.py`
# returns the tree as plain data and `Facade.feature_tree()` serves it, which
# is what the CLI and an agent read. What was missing was only the rendering,
# and `Gui/commands.FeatureBrowser` said so in as many words -- it printed the
# read model to the console and noted that "a Qt dock panel is the natural next
# step and would render exactly this data".
#
# So this panel adds no logic. It walks `FeatureTree` and puts it in a tree
# widget. Every judgement it displays -- which features are parametric, which
# parameters are expression-driven, which nodes failed to recompute -- was made
# behind the Facade, because a browser that recomputed those judgements from
# `doc.Objects` would be the second implementation 3.5 forbids.

#: Feature browser columns. `Driven by` is not cosmetic: 14.1 makes an
#: expression-bound parameter one the user must not edit directly, and a
#: browser that showed the value without the binding would invite exactly that.
_FEATURE_COLUMNS = ("Feature", "Type", "Value", "Unit", "Driven by", "Status")

_PRIMARY_PARAMETERS = {'Length', 'LengthFwd', 'LengthRev', 'Width', 'Height',
                       'Radius', 'Radius1', 'Radius2', 'Angle', 'Angle1', 'Angle2',
                       'Angle3', 'Distance', 'Thickness', 'Offset', 'Solid',
                       'Reversed', 'Midplane', 'Occurrences', 'Size', 'Diameter',
                       'Depth', 'TipAngle', 'CounterboreDiameter', 'CounterboreDepth',
                       'CountersinkDiameter', 'CountersinkAngle', 'Value',
                       'Ruled', 'MaxDegree',  # Part::Loft (ISSUE-31)
                       'UpToOffset', 'FollowBody',  # a pad that ends at a body (PLAN-038 F-3-10)
                       'ShellThickness'}  # closed shell (ISSUE-35)
#: Internal tool objects whose dimensions belong to the feature that owns them
#: (TI-B-013): the user edits the Hole's diameter, not a "HoleTool" node.
_INTERNAL_TOOL_PREFIXES = ('HoleTool', 'PocketTool')
_DIMENSION_UNITS = {'App::PropertyLength': 'mm', 'App::PropertyDistance': 'mm',
                    'App::PropertyAngle': 'deg'}  # i18n-ok: unit symbols
_SCALAR_TYPES = {'App::PropertyFloat', 'App::PropertyInteger', 'App::PropertyBool',
                 'App::PropertyIntegerConstraint'}  # Part::Loft MaxDegree (ISSUE-31)
_INTEGER_TYPES = ('App::PropertyInteger', 'App::PropertyIntegerConstraint')


def _dimension_unit(parameter):
    """The unit a parameter's shown value is in, or None if it is not a dimension.

    A PropertyQuantity (Part::Thickness `Value`, BUG-011) carries no fixed
    unit; the browser reports its internal value (mm or deg) and the unit of
    its user string, which tells length from angle.
    """
    if parameter.type_id in _DIMENSION_UNITS:
        return _DIMENSION_UNITS[parameter.type_id]
    if parameter.type_id == 'App::PropertyQuantity':
        from foamcad.cad.units import _ANGLE_TO_DEG, _LENGTH_TO_MM
        unit = (parameter.unit or '').strip()
        if unit in _LENGTH_TO_MM or unit.lower() in _LENGTH_TO_MM:
            return 'mm'  # i18n-ok: unit symbol
        if unit in _ANGLE_TO_DEG or unit.lower() in _ANGLE_TO_DEG:
            return 'deg'  # i18n-ok: unit symbol
    return None


def feature_parameters(parameters, advanced=False):
    """Essential dimensions first; retain every underlying field on demand."""
    # PLAN-038 F-3-3: Size2 is the second distance of a Part chamfer; PartDesign's has a property of that name that
    # is not always in use, so it stays under the advanced fields.
    return sorted((p for p in parameters if advanced or p.name in _PRIMARY_PARAMETERS
                   or (p.name, p.type_id) == ('Size2', 'App::PropertyLength')),
                  key=lambda p: (p.name not in _PRIMARY_PARAMETERS, p.name))


def feature_rows(model, advanced=False):
    """[(node, [(object_name, parameter), ...])] for the Feature Browser.

    An internal tool node (HoleTool, PocketTool) lends its parameters to the
    feature that consumes it and is hidden from the top level unless
    `advanced` is on, so a hole shows its Diameter where the user looks.
    """
    def internal(name):
        return name.startswith(_INTERNAL_TOOL_PREFIXES)

    rows = []
    for node in model.nodes:
        if internal(node.name) and not advanced:
            continue
        params = [(node.name, p) for p in feature_parameters(node.parameters, advanced)]
        for child in node.children:
            tool = model.get(child) if internal(child) and not advanced else None
            if tool is not None:
                params += [(tool.name, p) for p in feature_parameters(tool.parameters, advanced)]
        rows.append((node, params))
    return rows


def edit_feature_parameter(object_name, parameter, value, invoke):
    """All edits use the governed command; driven values are never overwritten."""
    from foamcad.facade import Quantity
    if parameter.is_driven:
        raise ValueError(tr('This dimension is controlled by an expression. Edit its driving parameter.'))
    unit = _dimension_unit(parameter)
    if unit is not None:
        value = Quantity(float(value), unit)
    elif parameter.type_id in _INTEGER_TYPES:
        value = int(value)
    elif parameter.type_id == 'App::PropertyBool':
        value = bool(value)
    elif parameter.type_id == 'App::PropertyFloat':
        value = float(value)
    else:
        raise ValueError(tr('This property is available for inspection only.'))
    return invoke('CAD.FEATURE.SET', object=object_name, property=parameter.name, value=value)


def show_feature_browser_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the parametric Feature Browser dock (FC3, 7.7)."""
    QtCore, QtGui = _qt()

    dock, body, is_new = _dock("FoamCADFeatureBrowser", tr("FoamCAD Feature Browser"))
    if is_new:
        layout = QtGui.QVBoxLayout(body)

        tree = QtGui.QTreeWidget(body)
        tree.setColumnCount(len(_FEATURE_COLUMNS))
        tree.setHeaderLabels([tr(c) for c in _FEATURE_COLUMNS])
        tree.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
        tree.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
        layout.addWidget(tree)
        advanced = QtGui.QCheckBox(tr('Show advanced properties'), body)
        layout.addWidget(advanced)
        dock._foamcad_advanced = advanced
        advanced.toggled.connect(lambda *_: _refresh_features(dock))

        # PM-1/2/3 options every history command takes: what a rebuild failure does, and what Suppress does
        # with the features built on the suppressed one (CAD.FEATURE.SUPPRESS dependents / on_failure).
        from . import commands_history, tree_state  # noqa: PLC0415

        on_failure = QtGui.QComboBox(body)
        on_failure.setObjectName("FoamCADFeatureOnFailure")
        on_failure.setToolTip(tr(tree_state.ON_FAILURE_TIP))
        for value, label in tree_state.ON_FAILURE_CHOICES:
            on_failure.addItem(tr(label), value)
        on_failure.setCurrentIndex(max(0, on_failure.findData(commands_history.get_on_failure())))
        on_failure.currentIndexChanged.connect(
            lambda *_: commands_history.set_on_failure(on_failure.currentData()))
        dependents = QtGui.QComboBox(body)
        dependents.setObjectName("FoamCADFeatureDependents")
        dependents.setToolTip(tr("Suppressing a feature also suppresses the features built from it. 'Refuse' stops "
                              "instead when it has any, naming them."))
        dependents.addItem(tr("Suppress dependents with it"), "suppress")
        dependents.addItem(tr("Refuse when it has dependents"), "refuse")
        dependents.setCurrentIndex(max(0, dependents.findData(commands_history.get_dependents())))
        dependents.currentIndexChanged.connect(
            lambda *_: commands_history.set_dependents(dependents.currentData()))
        form = QtGui.QFormLayout()
        form.addRow(tr("If a feature cannot rebuild"), on_failure)
        form.addRow(tr("Suppress"), dependents)
        layout.addLayout(form)
        dock._foamcad_on_failure = on_failure
        dock._foamcad_dependents = dependents

        status = QtGui.QLabel("", body)
        layout.addWidget(status)

        buttons = QtGui.QHBoxLayout()
        for label, slot in (
            ("Refresh", lambda: _refresh_features(dock)),
            ("Select in 3D", lambda: _select_feature(dock)),
            ("Edit dimension", lambda: _edit_feature(dock)),
        ):
            button = QtGui.QPushButton(tr(label), body)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        layout.addLayout(buttons)

        dock._foamcad_tree = tree
        dock._foamcad_status = status
        # Double-click selects too: the tree is the natural place to go looking
        # for a feature you cannot find in the 3D view.
        tree.itemDoubleClicked.connect(lambda *_: _edit_feature(dock))
        tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        tree.customContextMenuRequested.connect(lambda position: _feature_menu(dock, position))

    _refresh_features(dock)
    follow_document("FoamCADFeatureBrowser", _refresh_features)
    return dock


def _refresh_features(dock):  # pragma: no cover - requires a GUI session
    """Render `Facade.feature_tree()` into the dock's tree widget."""
    QtCore, QtGui = _qt()
    tree = dock._foamcad_tree

    document = _active_document()
    from .commands import session, session_if_ready  # noqa: PLC0415

    # BUG-4523: a just-opened document's history restores in slices; the tree is rendered once it is there
    if document is not None and session_if_ready(document, then=lambda: _refresh_features(dock)) is None:
        return
    tree.clear()
    dock._foamcad_document = document
    if document is None:
        dock._foamcad_status.setText(tr("no active document"))
        return

    try:
        model = session(document).feature_tree()
    except Exception as exc:  # noqa: BLE001
        # 3.10: report the failure, do not render an empty tree that reads as
        # "this document has no features".
        dock._foamcad_status.setText(tr("feature tree unavailable: %s") % (exc,))
        return

    from foamcad.cad.solid_edit import length_follows  # noqa: PLC0415

    from .i18n import kernel_words  # noqa: PLC0415
    from . import tree_state  # noqa: PLC0415
    from . import icon_cache as _icon_cache  # noqa: PLC0415

    bar_after = tree_state.bar_row_index(model, model.bar)
    if bar_after == -1:
        _add_bar_row(tree, QtGui, tree_state.bar_text(model.bar, model))
    positions = {n.name: i for i, n in enumerate(model.nodes)}
    folders = {}
    for node, parameters in feature_rows(model, dock._foamcad_advanced.isChecked()):
        item = QtGui.QTreeWidgetItem([node.label, node.type_id, "", "", "", tree_state.status_text(node, model)])
        # The FoamCAD internal name rides along invisibly: selection addresses
        # objects by name, never by label, because labels are not unique.
        item.setData(0, QtCore.Qt.UserRole, node.name)
        key = tree_state.state_icon_key(node.state)
        if key:
            item.setIcon(0, _icon_cache.get(key))
            tip = tree_state.tooltip(node, model)
            for column in range(len(_FEATURE_COLUMNS)):
                item.setToolTip(column, tip)
        _folder_parent(tree, QtCore, QtGui, folders, node.folder).addChild(item) if node.folder \
            else tree.addTopLevelItem(item)

        for owner, parameter in parameters:
            row = QtGui.QTreeWidgetItem(
                item,
                [
                    parameter.name,
                    parameter.type_id.replace("App::Property", ""),
                    str(parameter.value),
                    _dimension_unit(parameter) or parameter.unit,
                    str(parameter.expression or ""),
                    tr("driven") if parameter.is_driven else "",
                ],
            )
            row.setData(0, QtCore.Qt.UserRole, parameter)
            row.setData(1, QtCore.Qt.UserRole, owner)
            if parameter.name == "Length":
                row.setToolTip(2, kernel_words(length_follows(document.getObject(owner))))
        item.setExpanded(True)
        if bar_after is not None and positions.get(node.name) == bar_after:
            _add_bar_row(tree, QtGui, tree_state.bar_text(model.bar, model))

    for column in range(len(_FEATURE_COLUMNS)):
        tree.resizeColumnToContents(column)
    tree.setColumnHidden(1, not dock._foamcad_advanced.isChecked())

    dock._foamcad_status.setText(tree_state.summary(model))


def _feature_item(item):  # pragma: no cover - requires a GUI session
    """The feature row an item belongs to: a parameter row climbs to its feature, never past it into a folder."""
    while item.parent() is not None and not isinstance(item.data(0, 0x0100), str):
        item = item.parent()
    return item


def _folder_parent(tree, QtCore, QtGui, folders, path):  # pragma: no cover - requires a GUI session
    """The tree item of folder `path` (BUG-1074), made with its ancestors on first use."""
    from foamcad.cad.feature_folders import ancestors  # noqa: PLC0415

    parent = None
    for level in ancestors(path):
        item = folders.get(level)
        if item is None:
            item = QtGui.QTreeWidgetItem([level.rsplit("/", 1)[-1]])
            item.setData(0, QtCore.Qt.UserRole + 2, level)
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            item.setFlags(item.flags() & ~QtCore.Qt.ItemIsSelectable)
            (parent.addChild if parent is not None else tree.addTopLevelItem)(item)
            item.setExpanded(True)
            folders[level] = item
        parent = item
    return parent


def _add_bar_row(tree, QtGui, text):  # pragma: no cover - requires a GUI session
    """The rollback bar, drawn as a row between the last computed feature and the first held one."""
    if not text:
        return
    from . import icon_cache as _icon_cache  # noqa: PLC0415

    row = QtGui.QTreeWidgetItem([text])
    row.setIcon(0, _icon_cache.get("tree_rolled_back"))
    row.setFlags(row.flags() & ~_item_selectable())
    row.setData(0, 0x0100 + 1, "rollback-bar")
    font = row.font(0)
    font.setBold(True)
    row.setFont(0, font)
    row.setToolTip(0, "Features below this row are not computed. Add a feature here to insert it at the bar; "
                      "right-click a feature and choose Roll forward to compute everything again.")
    tree.addTopLevelItem(row)


def _item_selectable():  # pragma: no cover - requires a GUI session
    QtCore, _ = _qt()
    return QtCore.Qt.ItemIsSelectable


def _feature_menu(dock, position):  # pragma: no cover - requires a GUI session
    """Right-click menu of the Feature Browser: roll back, suppress, fix (PM-1/2/3)."""
    QtCore, QtGui = _qt()
    tree = dock._foamcad_tree
    item = tree.itemAt(position)
    if item is None:
        return
    item = _feature_item(item)
    name = item.data(0, QtCore.Qt.UserRole)
    document = _active_document()
    if not name or document is None or document is not getattr(dock, "_foamcad_document", None):
        return
    from . import tree_state  # noqa: PLC0415
    from .commands import invoke, session  # noqa: PLC0415

    model = session(document).feature_tree()
    node = model.get(str(name))
    if node is None:
        return
    menu = QtGui.QMenu(tree)
    taken = {}
    for action in [*tree_state.actions_for(node, model.bar), *tree_state.EXTRA_ACTIONS]:
        taken[menu.addAction(tree_state.ACTION_TEXT[action])] = action
    menu.addSeparator()
    to_folder = menu.addAction(tr("Move to folder..."))
    from_folder = menu.addAction(tr("Remove from folder")) if node.folder else None
    picked = menu.exec(tree.viewport().mapToGlobal(position))

    def reported(what):   # 2D.2: the tree and the status follow once the command ended
        def done(result):
            _refresh_features(dock)
            dock._foamcad_status.setText(_outcome_text(result, what))
        return done

    if picked is not None and picked is to_folder:
        from .options_host import document_left  # noqa: PLC0415

        before = FoamApp.ActiveDocument  # BUG-5047
        text, accepted = QtGui.QInputDialog.getText(
            tree, tr("Move to folder"), tr("Folder (Parent/Child, up to 4 levels):"), text=node.folder)
        if accepted and not document_left(before):
            invoke("CAD.BODY.FEATURE_FOLDER", features=[node.name], folder=text, then=reported("Move to folder"))
        return
    if picked is not None and picked is from_folder:
        invoke("CAD.BODY.FEATURE_FOLDER", features=[node.name], folder="", then=reported("Remove from folder"))
        return
    chosen = taken.get(picked)
    if chosen is None:
        return
    from . import commands_history  # noqa: PLC0415

    on_failure = commands_history.get_on_failure()
    done = reported(tree_state.ACTION_TEXT[chosen])
    if chosen == "rollback":
        invoke("CAD.HISTORY.ROLLBACK", to=node.name, on_failure=on_failure, then=done)
    elif chosen == "rollback_before":
        invoke("CAD.HISTORY.ROLLBACK", to=node.name, position="before", on_failure=on_failure, then=done)
    elif chosen == "roll_forward":
        invoke("CAD.HISTORY.ROLLBACK", roll_forward=True, on_failure=on_failure, then=done)
    elif chosen == "suppress":
        invoke("CAD.FEATURE.SUPPRESS", object=node.name, suppressed=True,
               dependents=commands_history.get_dependents(), on_failure=on_failure, then=done)
    elif chosen == "unsuppress":
        invoke("CAD.FEATURE.SUPPRESS", object=node.name, suppressed=False, on_failure=on_failure, then=done)
    elif chosen == "insert":
        commands_history.insert_feature(dock)
        _refresh_features(dock)
    else:
        from .commands_history import fix_feature  # noqa: PLC0415

        fix_feature(dock, node.name)
        _refresh_features(dock)


def _select_feature(dock):  # pragma: no cover - requires a GUI session
    """Select the highlighted feature in the 3D view."""
    QtCore, _ = _qt()
    item = dock._foamcad_tree.currentItem()
    if item is None:
        return
    # A parameter row selects its owning feature, which is what a user
    # double-clicking "Length" almost certainly meant.
    item = _feature_item(item)
    name = item.data(0, QtCore.Qt.UserRole)
    document = _active_document()
    if not name or document is None:
        return
    if document is not getattr(dock, '_foamcad_document', document):
        dock._foamcad_status.setText(tr('Document changed. Refresh before selecting.'))
        return
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(document.Name, str(name))


def _edit_feature(dock):  # pragma: no cover - requires a GUI session
    QtCore, QtGui = _qt()
    item = dock._foamcad_tree.currentItem()
    if item is None:
        return
    if _feature_item(item) is item or item.data(0, 0x0100 + 2) is not None:
        return _select_feature(dock)
    document = _active_document()
    if document is not getattr(dock, '_foamcad_document', None):
        dock._foamcad_status.setText(tr('Document changed. Refresh before editing.'))
        return
    parameter = item.data(0, QtCore.Qt.UserRole)
    if item.toolTip(2):  # PLAN-038 F-3-10: the length of a pad that ends at a body
        dock._foamcad_status.setText(item.toolTip(2))
        return
    if parameter.is_driven:
        dock._foamcad_status.setText(tr("Expression-controlled: {expression}").format(
                                         expression=str(parameter.expression)))
        return
    unit = _dimension_unit(parameter)
    if unit is None and parameter.type_id not in _SCALAR_TYPES:
        dock._foamcad_status.setText(tr('This property is available for inspection only.'))
        return
    name = str(item.data(1, QtCore.Qt.UserRole) or item.parent().data(0, QtCore.Qt.UserRole))
    label = parameter.name + (' (' + unit + ')' if unit else '')
    if parameter.type_id == 'App::PropertyBool':
        value, accepted = QtGui.QInputDialog.getItem(dock, tr('Edit dimension'), label,
                                                    ['False', 'True'], int(bool(parameter.value)), False)
        value = value == 'True'
    elif parameter.type_id in _INTEGER_TYPES:
        value, accepted = QtGui.QInputDialog.getInt(dock, tr('Edit dimension'), label,
                                                   int(parameter.value), -2147483647, 2147483647)
    else:
        from .number_box import ask_number  # noqa: PLC0415

        value, accepted = ask_number(dock, tr('Edit dimension'), label, float(parameter.value))
    from .options_host import document_left  # noqa: PLC0415

    if not accepted or document_left(document):  # BUG-5047
        return
    from .commands import invoke, when_done

    def done(result):   # 2D.2: once its worker ends
        _refresh_features(dock)
        dock._foamcad_status.setText(_outcome_text(result, 'Dimension updated'))

    try:
        when_done(edit_feature_parameter(name, parameter, value, invoke), done)
    except Exception as exc:
        dock._foamcad_status.setText(kernel_words(exc))


# ==========================================================================
# The simplified creation task panel (FC3 deliverable, 5.1)
# ==========================================================================
#
# FC3 asks for "simplified creation task panels" and "consistent units and
# exact entry" in the same breath, and the second is why the first is more than
# cosmetic. `Gui/commands.CreateBox` creates a 10x10x10 mm box, always; a user
# who wants 40 mm makes one and then edits three properties. That is neither
# simplified nor exact entry -- it is a default with a correction workflow.
#
# This panel collects the dimensions *before* the command runs and sends them
# through `commands.invoke`, so it is the same `CAD.PRIMITIVE.CREATE` the
# toolbar button, the CLI, and an agent call. It contributes no geometry: the
# unit conversion is `foamcad.cad.units.to_mm`'s (which is why the unit box can
# offer inches without this file knowing what an inch is) and the construction
# is `create_primitive`'s.

#: kind -> ((param, label, default), ...). Mirrors the parameter names
#: `foamcad.cad.handlers._PRIMITIVES` accepts. It has to be stated here because
#: a panel needs labels and defaults that a handler table does not carry; it is
#: kept to *names and presentation only*, so a divergence shows up as a handler
#: rejecting an unknown parameter rather than as a silently wrong dimension.
_PRIMITIVE_FIELDS = {
    "box": (
        ("length", "Length", 10.0),
        ("width", "Width", 10.0),
        ("height", "Height", 10.0),
    ),
    "cylinder": (
        ("radius", "Radius", 5.0),
        ("height", "Height", 20.0),
    ),
    "sphere": (("radius", "Radius", 5.0),),
    "cone": (
        ("radius1", "Bottom radius", 5.0),
        ("radius2", "Top radius", 0.0),
        ("height", "Height", 20.0),
    ),
    "torus": (
        ("radius1", "Ring radius", 10.0),
        ("radius2", "Tube radius", 2.0),
    ),
}

def show_creation_panel(kind="box"):  # pragma: no cover - requires a GUI session
    """Open the exact-entry creation panel for a primitive (FC3, 5.1, 6.3).

    `kind` is one of `_PRIMITIVE_FIELDS`. An unknown kind raises rather than
    quietly falling back to a box: creating the wrong solid silently is worse
    than not creating one.
    """
    QtCore, QtGui = _qt()

    kind = str(kind).lower()
    if kind not in _PRIMITIVE_FIELDS:
        raise ValueError(
            tr("unknown primitive %r; supported: %s") % (kind, sorted(_PRIMITIVE_FIELDS))
        )

    # Reopening for a different primitive rebuilds: the fields differ per kind,
    # and a stale "Ring radius" spin box driving a box would be a lie.
    existing = _find_dock("FoamCADCreationPanel")
    if existing is not None:
        existing.close()
        existing.setParent(None)
        existing.deleteLater()

    dock, body, _ = _dock(
        "FoamCADCreationPanel", tr("FoamCAD Create %s") % kind.capitalize()
    )
    frame = PanelFrame(body, tr("Create %s") % kind, tr("Type exact dimensions; each has its own unit."))

    fields, units = {}, {}
    for param, label, default in _PRIMITIVE_FIELDS[kind]:
        # Wide range and four decimals: 6.3 dimensions are exact entry, and a
        # spin box that silently clamps or rounds is not exact.
        fields[param], units[param] = frame.length_row(label, default)

    # Placement. `create_primitive` accepts `position` as three Quantities, so
    # this costs nothing beyond the widgets and saves the "create then drag"
    # round trip that exact entry exists to remove.
    position, position_units = {}, {}
    for axis in ("x", "y", "z"):
        position[axis], position_units[axis] = frame.length_row("Position %s" % axis.upper(), 0.0)

    name = QtGui.QLineEdit(body)
    name.setPlaceholderText(kind.capitalize())
    frame.row("Name", name)

    buttons = frame.buttons("Done", "Cancel")  # D9: Done (left), Cancel (right)
    create, close = buttons["Done"], buttons["Cancel"]
    create.setToolTip(tr("Create the %s") % kind)
    create.setDefault(True)
    from .doc_scoped import belong  # noqa: PLC0415

    left = belong(dock, dock.close)  # F-12-16
    create.clicked.connect(
        lambda: None if left() else _create_primitive(kind, fields, units, position, position_units, name, frame)
    )
    close.clicked.connect(dock.close)

    dock._foamcad_frame = frame
    dock._foamcad_status = frame.state.text
    dock._foamcad_fields = fields
    dock._foamcad_units = units
    return dock


def _create_primitive(kind, fields, units, position, position_units, name, frame):
    # pragma: no cover - requires a GUI session
    """Send the panel's exact values through the Facade.

    Note what is absent: no millimetre arithmetic. Each unit string goes into its
    Quantity and `foamcad.cad.units` resolves it, so "1 in" becomes 25.4 mm in
    the one place that knows the conversion factor.
    """
    from foamcad.facade import Quantity  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415

    params = {param: Quantity(float(spin.value()), units[param].currentText())
              for param, spin in fields.items()}
    params["kind"] = kind
    params["position"] = [
        Quantity(float(position[axis].value()), position_units[axis].currentText())
        for axis in ("x", "y", "z")
    ]
    label = name.text().strip()
    if label:
        params["name"] = label

    def done(result):   # 2D.2: once its worker ends
        # `invoke` already reported the outcome through the console; the panel
        # repeats it where the user is looking, and says which way it went rather
        # than clearing itself and implying success.
        frame.state.set_result(_committed_or_pending_review(result),
                               _outcome_text(result, "created %s" % (label or kind)))

    result = invoke("CAD.PRIMITIVE.CREATE", then=done, **params)
    if result is None:
        frame.state.set_result(False, "no active document")
    return result


# ==========================================================================
# The Section view panel (FC4, 5.2 "Section Edit")
# ==========================================================================
#
# 5.2 lists "Section Edit" among the Direct Edit workspace's primary tools, and
# FC4's deliverables list "Section editing". The panel does both halves, and the
# line between them is what 3.5 is about:
#
#   * **Section view** -- clipping the rendering so the user can see inside a
#     solid -- is rendering and interaction. It mutates no geometry, needs no
#     Facade command, and is exactly what the GUI is permitted to own. Apply and
#     Clear do that, locally, with a Coin clip plane.
#
#   * **Section editing** -- modifying geometry through the section plane -- is
#     `DIRECT.SECTION_EDIT`, and the GUI does not implement it. "Cut here" hands
#     the panel's own plane to the Facade and lets the committed operation do
#     the geometry, so there is exactly one implementation of that cut and the
#     GUI is not it.
#
# **This panel used to disclose that no such command existed.** It said so in
# the UI rather than shipping a dead button, which was right while
# `DIRECT.SECTION_EDIT` was `facade=not_committed`: offering an edit control for
# an uncommitted capability is 3.10's specific prohibition. The command is now
# committed and certified against corpus/direct/section, so that disclosure has
# become false -- and a stale disclosure is the same 3.10 problem pointing the
# other way, a product understating what it can do until nobody trusts the
# disclosures at all. It is replaced below by one that is true: the clip is a
# view, the cut is an edit, and the edit enters review.
#
# The row's declared limitation, "Inherently interactive", is unchanged and is
# the reason both controls live here: the plane is chosen by dragging and
# looking, which is interaction the Facade has no opinion about, and only the
# committed cut crosses over.

_AXES = (
    ("X", (1.0, 0.0, 0.0)),
    ("Y", (0.0, 1.0, 0.0)),
    ("Z", (0.0, 0.0, 1.0)),
)


#: PLAN-021 A4-06: the Normal combo's entry for a plane that is not a global axis (an oblique picked face,
#: or the plane rotated with the in-canvas dragger).
_CUSTOM = "Face normal"  # i18n-ok: choice text compared in code


def _section_seed():  # pragma: no cover - requires a GUI session
    """`plane_of` the first selected planar face (any orientation, A4-06), else None (BUG-1251)."""
    import FoamGui

    for entry in FoamGui.Selection.getSelectionEx("", 0):
        for sub in getattr(entry, "SubObjects", ()) or ():
            if getattr(sub, "ShapeType", "") != "Face" or type(sub.Surface).__name__ != "Plane":
                continue
            normal, point = sub.normalAt(0, 0), sub.CenterOfMass
            from foamcad.cad.section_cap import plane_of  # noqa: PLC0415

            return plane_of((normal.x, normal.y, normal.z), (point.x, point.y, point.z))
    return None


def _seed_section(dock, seed):  # pragma: no cover - requires a GUI session
    """Put a `plane_of` result into the panel's Normal and Offset."""
    index, normal, offset = seed
    if index is None:
        dock._foamcad_custom = normal
        index = len(_AXES)
    dock._foamcad_axis.setCurrentIndex(index)
    dock._foamcad_offset.setValue(_from_mm(offset, dock._foamcad_offset_units))


def _section_plane(dock):
    """(normal, offset) of the clip: the panel's plane, with Flip keeping the plane and swapping the side."""
    reference = getattr(dock, "_foamcad_reference", None)
    if reference is not None:
        from foamcad.cad.section_cap import reference_plane  # noqa: PLC0415

        return reference_plane(reference[1], reference[2], _offset_mm(dock), dock._foamcad_flip.isChecked())
    text = dock._foamcad_axis.currentText()
    normal = dict(_AXES).get(text) or dock._foamcad_custom
    offset = _offset_mm(dock)
    if dock._foamcad_flip.isChecked():
        return tuple(-c for c in normal), -offset
    return tuple(normal), offset


def show_section_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the Section view dock (FC4, 5.2)."""
    QtCore, QtGui = _qt()

    dock, body, is_new = _dock("FoamCADSectionEdit", tr("FoamCAD Section View"))
    if not is_new:
        if _section_document(dock) is None or _section_document(dock) is not FoamApp.ActiveDocument:
            _apply_section(dock)  # PLAN-038 N2: it was closed, or it clips another document: the tool clips this one
        return dock

    _watch_section_planes(dock)
    layout = QtGui.QVBoxLayout(body)
    from .options_host import _check_class  # noqa: PLC0415 - BUG-4071: rows that take a click anywhere on them

    row_check = _check_class()
    enabled = row_check(tr("Clip the view at the section plane"), body)
    layout.addWidget(enabled)
    cap = row_check(tr("Fill the cut face (cap)"), body)
    cap.setObjectName("FoamCADSectionCap")
    cap.setChecked(True)
    cap.setToolTip(tr("Draw a solid cross-section where the plane cuts a body, so it does not look hollow. "
                   "Display only."))
    layout.addWidget(cap)

    form = QtGui.QFormLayout()
    axis = _choice_combo(body)
    axis.addItems([label for label, _ in _AXES] + [_CUSTOM])
    axis.setToolTip(tr("X, Y or Z, or the normal of a picked planar face (any orientation). In the view, drag "
                    "the dragger's arrow to move the plane and its ring to tilt it."))
    form.addRow(tr("Normal"), axis)
    from_face = QtGui.QPushButton(tr("From selected face"), body)
    from_face.setObjectName("FoamCADSectionFromFace")
    from_face.setToolTip(tr("Put the plane on the selected planar face, whatever its orientation"))
    form.addRow("", from_face)

    # PLAN-021 A2-25: a plane reference, as the 2B pick boxes show it (box, Pick, Clear). A picked planar
    # face or datum plane gives the point and normal; Offset and Flip then act along that normal.
    plane_row = QtGui.QHBoxLayout()
    plane_box = QtGui.QLineEdit(body)
    plane_box.setObjectName("FoamCADPickBox_plane")
    plane_box.setReadOnly(True)
    plane_box.setPlaceholderText(tr("X, Y or Z above"))
    plane_box.setToolTip(tr("A planar face or datum plane the section lies on. With nothing picked the "
                         "Normal above is used."))
    plane_pick = QtGui.QPushButton(tr("Pick"), body)
    plane_pick.setObjectName("FoamCADPickButton_plane")
    plane_pick.setCheckable(True)
    plane_pick.setToolTip(tr("Then click a planar face or a datum plane in the view or the tree"))
    plane_clear = QtGui.QPushButton(tr("Clear"), body)
    plane_clear.setObjectName("FoamCADPickClear_plane")
    plane_clear.setToolTip(tr("Forget the picked plane; the Normal above is used again"))
    for widget in (plane_box, plane_pick, plane_clear):
        plane_row.addWidget(widget)
    form.addRow(tr("Plane"), plane_row)

    offset_row, offset, offset_units = unit_spin(body, 0.0, decimals=3)
    form.addRow(tr("Offset"), offset_row)

    flip = row_check(tr("Flip which side is kept"), body)
    form.addRow("", flip)

    # The cut's kept side is its own control, not read off the clip's `flip`.
    #
    # `flip` used to negate only the clip plane's *normal*, which under Coin's
    # convention moved the plane as well as swapping the side (PLAN-021 A4-06
    # now negates the distance too, so the plane stays put). Deriving the cut
    # from the view would still be a guess about which half, and a guess about
    # which half of a part to delete is not a guess worth making.
    # An explicit control costs one combo box and means the cut does exactly
    # what its own label says.
    keep = QtGui.QComboBox(body)
    keep.addItems([tr("below the plane"), tr("above the plane")])
    keep.setToolTip(
        tr("Which half 'Cut here' keeps. Independent of the view clip above.")
    )
    form.addRow(tr("Cut keeps"), keep)
    layout.addLayout(form)

    status = QtGui.QLabel("", body)
    status.setWordWrap(True)
    layout.addWidget(status)

    # 3.10, in the UI rather than only in a comment. See the module note above:
    # this text replaced one that said section editing was not committed, which
    # stopped being true when DIRECT.SECTION_EDIT was committed and certified.
    disclosure = QtGui.QLabel(body)
    tool_guidance.set_note(
        disclosure, tr("Apply and Clear change the view only; \"Cut here\" is a real edit."),
        tr("Apply and Clear change the view only -- they clip the display and "
        "leave the model alone. \"Cut here\" is a real edit: it cuts "
        "the selected body at the plane, removes the half named "
        "under \"Cut keeps\" for good, and lands in review before it can be "
        "published."))
    disclosure.setWordWrap(True)
    layout.addWidget(disclosure)

    buttons = QtGui.QHBoxLayout()
    apply_button = QtGui.QPushButton(tr("Apply"), body)
    clear_button = QtGui.QPushButton(tr("Clear"), body)
    cut_button = QtGui.QPushButton(tr("Cut here"), body)
    # BUG-4240: named, as the plane box's own Clear (FoamCADPickClear_plane) is; the two Clears share a label
    apply_button.setObjectName("FoamCADSectionApply")
    clear_button.setObjectName("FoamCADSectionClear")
    clear_button.setToolTip(tr("End the section: remove the clip plane and its handle from the view"))
    cut_button.setObjectName("FoamCADSectionCut")
    cut_button.setToolTip(
        tr("Remove the material on the hidden side of the plane "
        "(a section edit). Creates a Direct Edit Stack node, so it can be "
        "suppressed, edited and undone like any other edit.")
    )
    buttons.addWidget(apply_button)
    buttons.addWidget(clear_button)
    buttons.addWidget(cut_button)
    layout.addLayout(buttons)

    dock._foamcad_status = status
    dock._foamcad_enabled = enabled
    dock._foamcad_axis = axis
    dock._foamcad_offset = offset
    dock._foamcad_offset_units = offset_units
    dock._foamcad_flip = flip
    dock._foamcad_keep = keep
    dock._foamcad_clip = None
    dock._foamcad_clip_document = ""
    dock._foamcad_cap = cap
    dock._foamcad_cap_nodes = []
    dock._foamcad_custom = (0.0, 0.0, 1.0)
    dock._foamcad_sensor = None
    dock._foamcad_plane_set = None
    dock._foamcad_reference = None   # A2-25: (label, normal, point) of a picked plane, or None
    dock._foamcad_plane_box = plane_box
    dock._foamcad_plane_pick = plane_pick
    seed = _section_seed()
    if seed is not None:  # before the signals: seeding applies nothing
        _seed_section(dock, seed)

    def seed_from_face():
        picked = _section_seed()
        if picked is None:
            status.setText(tr("select a planar face first"))
            return
        _drop_section_reference(dock)  # the seeded Normal/Offset take over from a picked plane
        for widget in (axis, offset):
            widget.blockSignals(True)
        try:
            _seed_section(dock, picked)
        finally:
            for widget in (axis, offset):
                widget.blockSignals(False)
        _section_changed(dock)

    from_face.clicked.connect(seed_from_face)
    plane_clear.clicked.connect(lambda: _set_section_reference(dock, None))
    _SectionPlanePicks(dock).attach()
    cap.toggled.connect(lambda on: setattr(dock, "_foamcad_cap_ticked", bool(on)))  # the user's own tick
    cap.toggled.connect(lambda *_: _section_changed(dock))
    apply_button.clicked.connect(lambda: _apply_section(dock))
    clear_button.clicked.connect(lambda: _clear_section(dock))
    cut_button.clicked.connect(lambda: _cut_section(dock))
    enabled.toggled.connect(
        lambda checked: _apply_section(dock) if checked else _clear_section(dock)
    )

    def closing(_watched, event):  # BUG-4350: the dock's X ends the section, as Clear does
        if event.type() == QtCore.QEvent.Close:
            _clear_section(dock)
        return False
    from .options_host import _event_filter  # noqa: PLC0415

    dock._foamcad_lifetime = _event_filter(closing, dock)
    dock.installEventFilter(dock._foamcad_lifetime)
    # Live preview (TD-L3-006): a plane change moves the clip while clipping
    # is on, and restates the plane either way.
    axis.currentIndexChanged.connect(lambda *_: _section_changed(dock))
    offset.valueChanged.connect(lambda *_: _section_changed(dock))
    flip.toggled.connect(lambda *_: _section_changed(dock))

    # PLAN-021 A4-06: the tool opens clipping, with the plane's dragger in the view.
    enabled.setChecked(True)
    _describe_section(dock)
    return dock


def _set_section_reference(dock, reference):  # pragma: no cover - requires a GUI session
    """Put a picked plane (label, normal, point) on the panel, or clear it (None); the plane is redrawn."""
    dock._foamcad_reference = reference
    dock._foamcad_plane_box.setText(reference[0] if reference else "")
    dock._foamcad_plane_pick.setChecked(False)
    dock._foamcad_axis.setEnabled(reference is None)
    dock._foamcad_offset.blockSignals(True)
    try:  # Offset now counts from the picked plane (or, cleared, from the origin along the axis)
        dock._foamcad_offset.setValue(0.0)
    finally:
        dock._foamcad_offset.blockSignals(False)
    _section_changed(dock)


def _drop_section_reference(dock):  # pragma: no cover - requires a GUI session
    """The dragger tilted the plane off the picked one: forget the reference, keep the plane."""
    dock._foamcad_reference = None
    dock._foamcad_plane_box.setText("")
    dock._foamcad_axis.setEnabled(True)


class _SectionPlanePicks:  # pragma: no cover - requires a GUI session
    """While Pick is down, the next planar face or datum plane picked becomes the section's plane."""

    def __init__(self, dock):
        self.dock = dock

    def attach(self):
        FoamGui.Selection.addObserver(self)
        self.dock.destroyed.connect(lambda *_: self.detach())

    def detach(self):
        try:
            FoamGui.Selection.removeObserver(self)
        except Exception:  # noqa: BLE001 - the application may be closing
            pass

    def addSelection(self, doc, name, sub, _point=None):  # noqa: N802 - FoamCAD API
        if not self.dock._foamcad_plane_pick.isChecked():
            return
        obj = FoamApp.getDocument(doc).getObject(name)
        if obj is None:
            return
        face = obj.getSubObject(sub) if sub else None
        if face is not None:  # the name is the object's own: the containers above it place the face
            from foamcad.cad.partdesign import container_frame  # noqa: PLC0415

            face = face.transformed(container_frame(obj).toMatrix())
        placement = None
        if not sub:
            p = obj.getGlobalPlacement()
            placement = (lambda v: p.Rotation.multVec(FoamApp.Vector(*v)), p.Base)
        from foamcad.cad.section_cap import section_reference  # noqa: PLC0415

        found = section_reference(getattr(obj, "TypeId", ""), sub, face, placement)
        if found is None:
            self.dock._foamcad_status.setText(tr("pick a planar face or a datum plane"))
            return
        label = "%s.%s" % (obj.Label, sub) if sub else obj.Label
        _set_section_reference(self.dock, (label,) + found)


def _offset_mm(dock):
    """The section offset in millimetres: the field shows it in the unit chosen beside it."""
    return float(spin_mm(dock._foamcad_offset, dock._foamcad_offset_units))


def _section_changed(dock):  # pragma: no cover - requires a GUI session
    if dock._foamcad_enabled.isChecked():
        _apply_section(dock, _section_graph(dock) if _section_document(dock) is not None else None)
    else:
        _describe_section(dock)


def section_status(plane, cap=""):
    """The Section panel's status: the plane readout, then what the cap is doing (BUG-2609).

    The cap text never replaces the plane: "plane: +X at 7.000 mm — Capped 1 of 1 bodies".
    """
    return "%s — %s" % (plane, cap) if cap else plane


def _plane_text(dock):  # pragma: no cover - requires a GUI session
    sign = "-" if dock._foamcad_flip.isChecked() else "+"
    reference = getattr(dock, "_foamcad_reference", None)
    if reference is not None:
        return tr("plane: %s%s offset %.3f mm along its normal") % (sign, reference[0], _offset_mm(dock))
    name = dock._foamcad_axis.currentText()
    if name == _CUSTOM:
        name = "(%.4f, %.4f, %.4f)" % tuple(dock._foamcad_custom)
    return tr("plane: %s%s at %.3f mm") % (sign, name, _offset_mm(dock))


def _describe_section(dock):  # pragma: no cover - requires a GUI session
    dock._foamcad_status.setText(_plane_text(dock))


def _cap_status(dock, cap):  # pragma: no cover - requires a GUI session
    """BUG-2609: the cap's progress after the plane readout, which stays."""
    dock._foamcad_status.setText(section_status(_plane_text(dock), cap))


def _scene_graph():  # pragma: no cover - requires a GUI session
    """The active 3D view's Coin scene graph, or None.

    None is a legitimate answer -- a document can be open with no view, and a
    panel must not raise because the user closed the 3D window.
    """
    document = FoamGui.ActiveDocument
    if document is None:
        return None
    view = getattr(document, "ActiveView", None)
    if view is None or not hasattr(view, "getSceneGraph"):
        return None
    return view.getSceneGraph()


def _section_document(dock):
    """F-10-6: the document whose view the section clips, or None; another one may be active meanwhile."""
    if getattr(dock, "_foamcad_clip", None) is None:
        return None
    return FoamApp.listDocuments().get(getattr(dock, "_foamcad_clip_document", ""))


def _section_effects(dock):  # pragma: no cover - requires a GUI session
    """BUG-4710: the section's clip or caps changed: the scene effects follow at once (shadows step aside, the
    ambient-occlusion depth pass is clipped and capped as the view is), not at the rig's next poll."""
    try:
        from .scene_fx import rig  # noqa: PLC0415

        rig.schedule_sync(_section_document(dock) or FoamApp.ActiveDocument)  # OD-6: the sectioned document, not every open one
    except Exception as exc:  # noqa: BLE001 - a display helper never breaks the section
        FoamApp.Console.PrintLog("[FoamCAD] section: scene effects not updated: %s\n" % exc)


def _apply_section(dock, graph=None):  # pragma: no cover - requires a GUI session
    """Insert (or move) the clip plane at the panel's plane, with its dragger (PLAN-021 A4-06); in the active view, or
    in the one of *graph*."""
    graph = _scene_graph() if graph is None else graph
    if graph is None:
        _clear_section(dock)
        dock._foamcad_status.setText(tr("no active 3D view to clip"))
        return None

    try:
        from pivy import coin  # noqa: PLC0415
    except ImportError as exc:  # noqa: BLE001
        dock._foamcad_status.setText(tr("Coin bindings unavailable: %s") % (exc,))
        return None

    normal, offset = _section_plane(dock)
    clip = dock._foamcad_clip
    if clip is None or graph.findChild(clip) < 0:
        _clear_section(dock)
        # The stock Coin clip-plane manipulator: a clip plane carrying a jack dragger whose arrow moves the
        # plane along its normal and whose ring tilts it, placed at the centre of what is shown.
        clip = coin.SoClipPlaneManip()
        dock._foamcad_manip_box = _scene_box(graph)  # read before the manipulator joins the scene
        dock._foamcad_plane_set = (tuple(normal), offset)
        _place_section_manip(clip, dock._foamcad_manip_box, normal, offset)
        # Index 0: a clip plane affects the nodes that follow it in traversal
        # order, so it has to precede the geometry rather than be appended after it.
        graph.insertChild(clip, 0)
        unpickable_plane_handles(clip)
        slim_section_jack(clip)
        dock._foamcad_clip = clip
        dock._foamcad_clip_graph = graph  # BUG-4350: removed from this view's graph, whichever view is active then
        dock._foamcad_clip_document = FoamGui.ActiveDocument.Document.Name
        follow_model.watch("section", dock._foamcad_clip_document, lambda: _schedule_section_caps(dock))  # F-10-6
        sensor = coin.SoFieldSensor(lambda *_: _section_dragged(dock), None)
        sensor.attach(clip.plane)
        dock._foamcad_sensor = sensor
        # BUG-2589: no dragger callback here. Coin calls a pivy dragger callback from C++ without the interpreter
        # lock (LIVE-001), so a finish callback faulted in PyObject_Malloc on a real release. The sensor above
        # restarts the cap timer on every plane move, so the caps land _CAP_DELAY_MS after the last move.
        _section_effects(dock)
    else:
        _remove_section_caps(dock, graph)
    dock._foamcad_plane_set = (tuple(normal), offset)
    # BUG-2404: never write clip.plane here -- the Coin manipulator answers a plane written into its field by
    # moving its dragger the wrong way along the normal, so the clip lands mirrored about the dragger (typed 5
    # read back -5). Placing it with setValue (its box centred on the plane) puts plane and dragger together.
    _place_section_manip(clip, dock._foamcad_manip_box, normal, offset)
    clip.on.setValue(True)
    _show_clipping(dock, True)
    # The clip moves at once; the caps (a boolean per body) wait until the typing or clicking stops.
    _schedule_section_caps(dock)
    _describe_section(dock)
    return clip


def _scene_box(graph):  # pragma: no cover - requires a GUI session
    """(half size, centre) of what the view shows, for the manipulator's box."""
    from pivy import coin  # noqa: PLC0415

    box_action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion())
    box_action.apply(graph)
    scene = box_action.getBoundingBox()
    if scene.isEmpty():
        return 10.0, (0.0, 0.0, 0.0)
    return 0.5 * max(scene.getSize().getValue()), tuple(scene.getCenter().getValue())


def _place_section_manip(clip, scene_box, normal, offset):  # pragma: no cover - requires a GUI session
    """Put the clip-plane manipulator on the plane ``normal . x = offset`` with its dragger on it (BUG-2404).

    BUG-1251: the manipulator's plane goes through the centre of the box it is given; that box is the scene's
    (read once, before the manipulator joined it), centred on the panel's plane, so the dragger never sits on
    (and writes back) another plane.
    """
    from pivy import coin  # noqa: PLC0415

    from foamcad.cad.section_cap import manip_centre  # noqa: PLC0415

    half, centre = scene_box
    x, y, z = manip_centre(centre, normal, offset)
    clip.setValue(coin.SbBox3f(x - half, y - half, z - half, x + half, y + half, z + half),
                  coin.SbVec3f(*normal), SECTION_DRAGGER_SCALE)


#: The jack's in-plane translators (SoDragPointDragger's planar Translate2Draggers), as kit part names.
_PLANE_HANDLE_PARTS = tuple("%s.%s" % (plane, part) for plane in ("xyTranslator", "yzTranslator", "xzTranslator")
                            for part in ("translator", "translatorActive"))


def unpickable_plane_handles(clip):
    """BUG-4323: draw the clip jack's in-plane translator, but let picks pass through it.

    That translator is a wireframe slab as wide as the scene box lying on the section plane. A wireframe cube is
    still a solid box to a ray pick, so every face seen through the cut (behind the plane) was covered by it: the
    click landed on the dragger and selected nothing, while the probe (getObjectsInfo skips nodes outside a view
    provider) named the face. Moving the plane within itself does not change the clip, so the slab is drawn as
    before under an UNPICKABLE pick style; the normal arrow, the ring and the scale cubes still take a press
    (BUG-2610)."""
    from pivy import coin  # noqa: PLC0415

    translator = clip.getDragger().getPart("translator", False)
    if translator is None:
        return
    for name in _PLANE_HANDLE_PARTS:
        part = translator.getPart(name, False)
        if part is None:
            continue
        wrapped = coin.SoSeparator()
        style = coin.SoPickStyle()
        style.style = coin.SoPickStyle.UNPICKABLE
        wrapped.addChild(style)
        wrapped.addChild(part)
        translator.setPart(name, wrapped)


#: BUG-4240: the section jack's handle sizes, in jack units (one unit is half the scene box). Coin's stock jack draws
#: its normal bar 0.1 thick and its scale cubes 0.1 wide in a near-white material (diffuse and emissive 0.5), so on
#: the clipped side, where nothing hides it, the bar read as a white square beam along the part.
SECTION_JACK_BAR = 0.04
SECTION_JACK_MARKER = 0.06
#: The handles' resting material: mid grey instead of the stock near-white (the dragged handle keeps Coin's yellow).
SECTION_JACK_DIFFUSE = (0.45, 0.45, 0.45)
SECTION_JACK_EMISSIVE = (0.15, 0.15, 0.15)


def slim_section_jack(clip):
    """BUG-4240: draw the clip jack's normal bar and scale cubes thinner and grey, on this jack only.

    The stock parts are shared resource nodes (every SoJackDragger uses them), so they are replaced on this
    dragger instead of edited. The bar keeps its length (past the scene box, where BUG-2610 needs a free end to
    grab) and stays pickable, as do the cubes; only the cross-section and the resting colour change."""
    from pivy import coin  # noqa: PLC0415

    dragger = clip.getDragger()
    resting = coin.SoMaterial()
    resting.diffuseColor = SECTION_JACK_DIFFUSE
    resting.emissiveColor = SECTION_JACK_EMISSIVE

    def material_of(kit, name):  # the stock part's own material for the active (dragged) look
        part = kit.getPart(name, False)
        if part is not None and part.getNumChildren() and part.getChild(0).isOfType(coin.SoMaterial.getClassTypeId()):
            return part.getChild(0)
        return resting

    def bar(material):
        node = coin.SoSeparator()
        cube = coin.SoCube()
        cube.width, cube.height, cube.depth = 2.2, SECTION_JACK_BAR, SECTION_JACK_BAR  # stock length 2.2
        node.addChild(material)
        node.addChild(cube)
        return node

    def markers(material):  # the stock six cubes at +-1.5 on each axis
        node = coin.SoSeparator()
        node.addChild(material)
        cube = coin.SoCube()
        cube.width = cube.height = cube.depth = SECTION_JACK_MARKER
        for axis in range(3):
            for sign in (-1.5, 1.5):
                place = coin.SoSeparator()
                move = coin.SoTranslation()
                offset = [0.0, 0.0, 0.0]
                offset[axis] = sign
                move.translation = offset
                place.addChild(move)
                place.addChild(cube)
                node.addChild(place)
        return node

    translator = dragger.getPart("translator", False)
    if translator is not None:
        for axis in "xyz":
            active = material_of(translator, "%sTranslator.translatorActive" % axis)
            translator.setPart("%sTranslator.translator" % axis, bar(resting))
            translator.setPart("%sTranslator.translatorActive" % axis, bar(active))
    scaler = dragger.getPart("scaler", False)
    if scaler is not None:
        active = material_of(scaler, "scalerActive")
        scaler.setPart("scaler", markers(resting))
        scaler.setPart("scalerActive", markers(active))


#: BUG-2610: the clip manipulator's jack size, as a fraction of the scene box (the stock clip plane's 1.0). The
#: jack sits at the middle of what is shown; at 0.15 it reached 0.116 of the box each way, wholly inside the
#: body, and the kept half's faces in front of it took every click (a ray pick does not pass through them), so
#: the plane could not be dragged. At 1.0 its arms reach past the scene box, where nothing covers them.
SECTION_DRAGGER_SCALE = 1.0


#: How long the section waits after the last plane change before it caps (ms).
_CAP_DELAY_MS = 400


def _schedule_section_caps(dock):  # pragma: no cover - requires a GUI session
    """(Re)start the one-shot timer that caps the section once the plane has stopped changing."""
    timer = getattr(dock, "_foamcad_cap_timer", None)
    if timer is None:
        QtCore, _QtGui = _qt()
        timer = QtCore.QTimer(dock)
        timer.setSingleShot(True)
        timer.setInterval(_CAP_DELAY_MS)
        timer.timeout.connect(lambda: _section_drag_done(dock, sliced=True))
        dock._foamcad_cap_timer = timer
    timer.start()


def _flush_section_caps(dock):  # pragma: no cover - requires a GUI session
    """Cap now if a cap is waiting (checks; closing the panel)."""
    timer = getattr(dock, "_foamcad_cap_timer", None)
    if timer is not None and timer.isActive():
        timer.stop()
        _section_drag_done(dock)


def _section_dragged(dock):  # pragma: no cover - requires a GUI session
    """The dragger moved the plane: the panel follows; the caps wait for the release.

    Nothing proportional to the model runs here: the fields change with their signals blocked and the caps
    (a boolean per body) are removed now and rebuilt once in `_section_drag_done`.
    """
    clip = getattr(dock, "_foamcad_clip", None)
    if clip is None:
        return
    plane = clip.plane.getValue()
    normal = tuple(plane.getNormal().getValue())
    distance = plane.getDistanceFromOrigin()
    from foamcad.cad.section_cap import plane_from_coin, reference_offset, usable_plane  # noqa: PLC0415

    if not usable_plane(normal, distance):
        return  # BUG-3511: a degenerate dragger state (zero normal); the panel keeps the last valid plane
    last = dock._foamcad_plane_set
    tolerance = 1e-5 * max(1.0, abs(distance))  # the clip stores single precision
    if last is not None and max(abs(a - b) for a, b in zip(normal + (distance,), last[0] + (last[1],))) < tolerance:
        return  # the panel's own setValue echoing back

    reference = getattr(dock, "_foamcad_reference", None)
    if reference is not None:
        along = reference_offset(reference[1], reference[2], normal, distance, dock._foamcad_flip.isChecked())
        if along is not None:  # moved along the picked normal: the reference stays, the offset follows
            dock._foamcad_plane_set = (normal, distance)
            dock._foamcad_offset.blockSignals(True)
            try:
                dock._foamcad_offset.setValue(_from_mm(along, dock._foamcad_offset_units))
            finally:
                dock._foamcad_offset.blockSignals(False)
            _drop_section_caps_later(dock)
            _schedule_section_caps(dock)  # BUG-2404: a plane moved without a dragger release still caps once it stops
            _describe_section(dock)
            return
        _drop_section_reference(dock)  # tilted off it: the plane is now the dragger's own

    index, panel_normal, offset, flip = plane_from_coin(normal, distance, dock._foamcad_flip.isChecked())
    dock._foamcad_plane_set = (normal, distance)
    widgets = (dock._foamcad_axis, dock._foamcad_offset, dock._foamcad_flip)
    for widget in widgets:
        widget.blockSignals(True)
    try:
        if index is None:
            dock._foamcad_custom = panel_normal
            index = len(_AXES)
        dock._foamcad_axis.setCurrentIndex(index)
        dock._foamcad_offset.setValue(_from_mm(offset, dock._foamcad_offset_units))
        dock._foamcad_flip.setChecked(flip)  # BUG-3207: the panel shows the side the clip keeps
    finally:
        for widget in widgets:
            widget.blockSignals(False)
    _drop_section_caps_later(dock)
    _schedule_section_caps(dock)  # BUG-2404: a plane moved without a dragger release still caps once it stops
    _describe_section(dock)


def _drop_section_caps_later(dock):  # pragma: no cover - requires a GUI session
    """Remove the caps on the next event-loop turn (BUG-2589).

    The plane's field sensor fires inside Coin's event traversal while the dragger moves; removing scene
    nodes there frees what the traversal still walks (a crash once a cap exists)."""
    def drop():
        graph = _section_graph(dock)
        if graph is not None:
            _remove_section_caps(dock, graph)

    _qt()[0].QTimer.singleShot(0, drop)


def _section_drag_done(dock, sliced=False):  # pragma: no cover - requires a GUI session
    """The dragger was released: cap the section once, at its final place.

    *sliced* (BUG-2377): one body per event-loop turn, so the window stays live while a large model caps;
    the timer and the dragger release use it, a check's flush caps at once.
    """
    timer = getattr(dock, "_foamcad_cap_timer", None)
    if timer is not None:
        timer.stop()  # the release caps now; the wait started by the last move would cap the same plane again
    graph = _section_graph(dock)
    if graph is None or getattr(dock, "_foamcad_clip", None) is None:
        return
    normal, offset = _section_plane(dock)
    _remove_section_caps(dock, graph)
    _add_section_caps(dock, graph, normal, offset, sliced)


def _remove_section_caps(dock, graph):  # pragma: no cover - requires a GUI session
    dock._foamcad_cap_run = getattr(dock, "_foamcad_cap_run", 0) + 1  # BUG-2377: a sliced cap still running stops
    if getattr(dock, "_foamcad_cap_job", False):  # BUG-2377: and the worker's job for the old plane is dropped
        from . import section_cap_jobs  # noqa: PLC0415

        section_cap_jobs.cancel()
        dock._foamcad_cap_job = False
    for node in getattr(dock, "_foamcad_cap_nodes", ()):
        try:
            graph.removeChild(node)
        except Exception:  # noqa: BLE001 - the view may already be gone
            pass
    if getattr(dock, "_foamcad_cap_nodes", ()):
        _section_effects(dock)
    dock._foamcad_cap_nodes = []


def _each_body_once(objects):
    """PLAN-038 F-10-2: *objects* without those another one shows as well: an App::Part whose members are listed (its
    Shape is their copy), and the features of a Body that is listed (the Body shows its last one)."""
    listed, repeated = {o.Name for o in objects}, set()
    for obj in objects:
        holder = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
        while holder is not None:
            if holder.Name in listed:
                repeated.add(obj.Name if holder.isDerivedFrom("PartDesign::Body") else holder.Name)
            holder = holder.getParentGeoFeatureGroup()
    return [o for o in objects if o.Name not in repeated]


def _insert_cap(graph, node):  # pragma: no cover - requires a GUI session
    """Put a cap ahead of the section's clip plane, so that one does not eat it. The planes of the Section Planes
    dialog stand further back; the cap holds them as well, so they cut it like the body (F-10-16)."""
    from pivy import coin  # noqa: PLC0415

    for index in range(graph.getNumChildren()):
        plane = graph.getChild(index)
        if plane.getTypeId() == coin.SoClipPlane.getClassTypeId():  # not the section's own, a manipulator
            node.insertChild(plane, node.getNumChildren() - 1)
    graph.insertChild(node, 0)


def _watch_section_planes(dock):  # pragma: no cover - requires a GUI session
    """The caps are made again when the Section Planes dialog opens or closes: it brings its planes and takes them."""
    from .view_tools import _clipping_dialogs  # noqa: PLC0415

    QtCore, QtGui = _qt()

    def again(*_args):
        try:
            if dock._foamcad_clip is not None:
                _schedule_section_caps(dock)
        except RuntimeError:  # the window is closing
            pass

    def toggled(*_args):
        for dialog in _clipping_dialogs(FoamGui.getMainWindow(), QtGui):
            dialog.destroyed.connect(again)
        again()

    for action in FoamGui.Command.get("Std_ToggleClipPlane").getAction():
        action.triggered.connect(lambda *_args: QtCore.QTimer.singleShot(0, toggled))


def _add_section_caps(dock, graph, normal, offset, sliced=False):  # pragma: no cover - requires a GUI session
    """D8 (UX-8): fill the cut face of the selected (else every visible) solid, unclipped.

    BUG-2377: bodies the plane misses are not sliced (their box). With *sliced* (the dragger release and the
    settle timer) the caps are computed in a preview worker (`section_cap_jobs`): the section shows uncapped at
    once with "Capping..." and the caps appear when the job lands; a plane change in between
    (`_remove_section_caps`) cancels the job and its answer is dropped by generation. Without a worker the
    bodies are capped one per event-loop turn; a check's flush caps at once.
    """
    dock._foamcad_cap_nodes = []
    if not dock._foamcad_cap.isChecked():
        return
    from . import section_cap  # noqa: PLC0415
    from .commands_selecttools import _deleted, visible_solids  # noqa: PLC0415
    from .placed_picks import placed_shape  # noqa: PLC0415 - F-10-2: capped where the view shows the body

    from foamcad.cad.section_cap import CAP_FACE_LIMIT, plane_misses  # noqa: PLC0415

    document = _section_document(dock)
    if document is None:  # closed meanwhile
        return
    chosen = [o for o in FoamGui.Selection.getSelection(document.Name) if getattr(o, "Shape", None) is not None]
    bodies = [o for o in _each_body_once(chosen or visible_solids(document))
              if not plane_misses(placed_shape(o).BoundBox, normal, offset)]
    if not getattr(dock, "_foamcad_cap_ticked", False):  # BUG-2404: no cap compute on a large body unasked
        large = [o for o in bodies if len(o.Shape.Faces) > CAP_FACE_LIMIT]
        bodies = [o for o in bodies if o not in large]
        if large:
            _cap_status(dock, tr("not capped: %s (over %d faces; untick and tick 'Fill the cut face' "
                                 "to cap them)") % (", ".join(o.Label for o in large), CAP_FACE_LIMIT))
    run = getattr(dock, "_foamcad_cap_run", 0)

    def cap(index):
        if getattr(dock, "_foamcad_cap_run", 0) != run or index >= len(bodies):
            return
        obj = bodies[index]
        if _deleted(obj):  # BUG-5119: since the turn before
            if sliced:
                cap(index + 1)
            return
        try:
            faces = section_cap.cap_faces(placed_shape(obj), normal, offset)
            view = getattr(obj, "ViewObject", None)
            rgb = section_cap.cap_colour(getattr(view, "ShapeColor", (0.85, 0.45, 0.35)))  # BUG-3653
            node = section_cap.cap_node(faces, rgb) if faces else None
        except Exception as exc:  # noqa: BLE001 - a body that cannot be capped is still clipped
            FoamApp.Console.PrintLog("[FoamCAD] section cap skipped for %s: %s\n" % (obj.Name, exc))
            node = None
        if node is not None:
            _insert_cap(graph, node)
            dock._foamcad_cap_nodes.append(node)
            _section_effects(dock)
        if sliced:
            _qt()[0].QTimer.singleShot(0, lambda: cap(index + 1))

    def landed(generation, payload):
        if getattr(dock, "_foamcad_cap_run", 0) != generation or not dock._foamcad_cap.isChecked():
            return  # BUG-2377: an answer for a plane the section has left
        dock._foamcad_cap_job = False
        if payload.get("status") != "PLANNED":
            _cap_status(dock, tr("Cap not computed: %s") % payload.get("message", ""))
            return
        from foamcad.cad.section_cap import faces_from_brep  # noqa: PLC0415 - geometry stays in the kernel

        left = [o for o in bodies if not _deleted(o)]  # BUG-5119: deleted, or the document closed, meanwhile
        made = 0
        for obj in left:
            text = payload.get("caps", {}).get(obj.Name)
            if not text:
                continue
            view = getattr(obj, "ViewObject", None)
            rgb = section_cap.cap_colour(getattr(view, "ShapeColor", (0.85, 0.45, 0.35)))  # BUG-3653
            node = section_cap.cap_node(faces_from_brep(text), rgb)
            if node is not None:
                _insert_cap(graph, node)
                dock._foamcad_cap_nodes.append(node)
                made += 1
                _section_effects(dock)
        for name, error in payload.get("errors", {}).items():
            FoamApp.Console.PrintLog("[FoamCAD] section cap skipped for %s: %s\n" % (name, error))
        _cap_status(dock, tr("Capped %d of %d bodies") % (made, len(left)) if left else "")

    if sliced and bodies:
        try:
            from . import section_cap_jobs  # noqa: PLC0415

            section_cap_jobs.submit([(o.Name, placed_shape(o)) for o in bodies], normal, offset, run, landed)
        except Exception as exc:  # noqa: BLE001 - no worker: cap in the GUI, one body per turn
            FoamApp.Console.PrintLog("[FoamCAD] section cap worker unavailable: %s\n" % exc)
        else:
            dock._foamcad_cap_job = True
            _cap_status(dock, tr("capping…"))
            return
    if sliced:
        cap(0)
    else:
        for index in range(len(bodies)):
            cap(index)


def _cut_section(dock):  # pragma: no cover - requires a GUI session
    """Commit the panel's plane as a real edit, through the Facade.

    The GUI computes no geometry here. It reads its own widgets, turns the
    offset into a Quantity, and hands them to `DIRECT.SECTION_EDIT` -- which is
    the only implementation of the cut (3.5).

    Two things are read rather than inferred, for the same reason. Which body
    is cut comes from the selection, because sectioning "whatever happens to be
    first in the tree" is the kind of helpfulness that edits the wrong part.
    Which half is kept comes from the panel's own "Cut keeps" control, because
    deriving it from the view clip would be a guess about Coin's plane
    convention, and the cost of that guess being wrong is the user's other half.
    """
    from foamcad.facade import Quantity  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415

    selection = [
        obj for obj in FoamGui.Selection.getSelection()
        if hasattr(obj, "Shape") and obj.Shape is not None and not obj.Shape.isNull()
    ]
    if len(selection) != 1:
        dock._foamcad_status.setText(
            tr("select exactly one body to section (%d selected)") % (len(selection),)
        )
        return None

    keep_positive = dock._foamcad_keep.currentIndex() == 1
    axis, offset = dock._foamcad_axis.currentText(), _offset_mm(dock)
    reference = getattr(dock, "_foamcad_reference", None)
    if reference is not None:  # an axis-aligned picked plane cuts as that axis
        from foamcad.cad.section_cap import plane_of, reference_plane  # noqa: PLC0415

        normal, distance = reference_plane(reference[1], reference[2], offset)
        index, _normal, offset = plane_of(normal, tuple(c * distance for c in normal))
        axis = _AXES[index][0] if index is not None else _CUSTOM
    if axis == _CUSTOM:  # a tilted plane: DIRECT.SECTION_EDIT's point + normal form (keep: the normal's side)
        from foamcad.cad.section_cap import oblique_cut  # noqa: PLC0415

        cut = oblique_cut(*_section_plane(dock))
        plane = {"point": [Quantity(c, "mm") for c in cut["point"]], "normal": cut["normal"]}
    else:
        plane = {"axis": axis, "offset": Quantity(offset, "mm")}

    def done(result):   # 2D.2: once its worker ends
        if not _committed_or_pending_review(result):
            dock._foamcad_status.setText(_outcome_text(result, ""))
            return
        # The clip was a preview of a cut that has now happened; leaving it on
        # would hide the result of the very edit the user just made.
        _clear_section(dock)
        dock._foamcad_status.setText(
            tr("sectioned %s at %s, kept the %s half -- the revision is in review")
            % (selection[0].Label, tr("%s = %.3f mm") % (axis, offset) if axis != _CUSTOM else tr("the tilted plane"),
               tr("upper") if keep_positive else tr("lower"))
        )

    result = invoke(
        "DIRECT.SECTION_EDIT",
        base=selection[0].Name,
        keep_positive=keep_positive,
        **plane,
        then=done,
    )
    if result is None:
        dock._foamcad_status.setText(tr("no active document"))
    return result


def _show_clipping(dock, on):
    """BUG-3645/BUG-3646: 'Clip the view' shows whether a clip is on, whichever button made or removed it.

    Apply left it unticked while clipping and the bottom Clear left it ticked with no clip, so a later Offset
    or Flip change was applied to the wrong state (only described, or the clip came back). Signals are blocked:
    the box mirrors the state here, it does not drive it.
    """
    box = getattr(dock, "_foamcad_enabled", None)
    if box is None or box.isChecked() == bool(on):
        return
    box.blockSignals(True)
    try:
        box.setChecked(bool(on))
    finally:
        box.blockSignals(False)


def _section_graph(dock):
    """BUG-4350: the scene graph the section's clip was put in, else the active view's.

    The active view at Clear time may be another view (a drawing page, a second document): removing the clip
    from that graph failed silently and the panel dropped its clip, so the view stayed clipped with nothing
    left to clear it (closing the dock, Clear and view_section enabled=false all did nothing)."""
    graph = getattr(dock, "_foamcad_clip_graph", None)
    return graph if graph is not None else _scene_graph()


def _clear_section(dock):  # pragma: no cover - requires a GUI session
    """Remove the clip plane, leaving the view as it was."""
    _show_clipping(dock, False)
    clip = getattr(dock, "_foamcad_clip", None)
    if clip is None:
        return
    follow_model.unwatch("section")
    timer = getattr(dock, "_foamcad_cap_timer", None)
    if timer is not None:
        timer.stop()
    sensor = getattr(dock, "_foamcad_sensor", None)
    if sensor is not None:
        sensor.detach()
        dock._foamcad_sensor = None
    graph = _section_graph(dock)
    if graph is not None:
        _remove_section_caps(dock, graph)
        try:
            graph.removeChild(clip)
        except Exception:  # noqa: BLE001 - the view may already be gone
            pass
        _section_effects(dock)
    dock._foamcad_cap_nodes = []
    dock._foamcad_clip = None
    dock._foamcad_clip_graph = None
    dock._foamcad_status.setText(tr("section view cleared"))


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
