# SPDX-License-Identifier: LGPL-2.1-or-later
"""Keyboard cheat sheet (D-04), built from stock Qt widgets.

Shortcuts are read live from FoamCAD, so what the sheet lists is what the keys
do. Editing them is FoamCAD's own Customize dialog (Std_DlgCustomize); the
single-key 3D-view tools can be switched off here so the stock and user
shortcuts on those letters apply again.
"""

from __future__ import annotations

import re
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _menu_text(name: str) -> str:
    import FoamGui
    try:
        command = FoamGui.Command.get(name)
        info = command.getInfo() if command is not None else {}
    except Exception:  # noqa: BLE001 - a command of an unloaded workbench
        info = {}
    return re.sub(r"&(?!&)", "", str(info.get("menuText", "") or name)).rstrip("…. ")


def rows():
    """(section, keys, command label, command name) for every bound shortcut."""
    import FoamGui
    try:
        from .toolmode import key_table, viewport_keys_enabled
    except ImportError:  # pragma: no cover - flat path
        from toolmode import key_table, viewport_keys_enabled  # type: ignore[no-redef]
    result = []
    if viewport_keys_enabled():
        result += [("3D view (single key)", key, _menu_text(name), name)
                   for key, name in sorted(key_table(include_select=True).items())]
    claimed = _claimed_keys(FoamGui.getMainWindow())
    for name in sorted(FoamGui.Command.listAll()):
        if not in_foamcad(name):
            continue
        try:
            shortcut = str(FoamGui.Command.get(name).getInfo().get("shortcut", "") or "") or claimed.get(name, "")
        except Exception:  # noqa: BLE001
            continue
        if name.startswith("FoamCAD_") and name not in claimed and shortcut in claimed.values():
            continue  # D-B028-1: the key is the window action's, listed once under the stock command it stands for
        if shortcut:
            section = "FoamCAD" if name.startswith("FoamCAD_") else name.split("_", 1)[0]
            result.append((section, shortcut, _menu_text(name), name))
    return result


_RIBBON_ACTIONS = []


def in_foamcad(name: str) -> bool:
    """D-B028-1: a command FoamCAD's own window offers: FoamCAD's, the stock Std ones, or one on the ribbon. The
    stock Customize dialog loads every workbench, whose commands (Arch, BIM...) and keys then filled the sheet and
    its Conflicts line, though no FoamCAD control runs them."""
    if name.startswith(("FoamCAD_", "Std_")):
        return True
    if not _RIBBON_ACTIONS:
        try:
            from .ribbon_spec import iter_buttons
        except ImportError:  # pragma: no cover - flat path
            from ribbon_spec import iter_buttons  # type: ignore[no-redef]
        _RIBBON_ACTIONS.append(frozenset(button.action for _tab, _group, button in iter_buttons()))
    return name in _RIBBON_ACTIONS[0]


def _claimed_keys(window) -> dict:
    """BUG-4697: {stock command: key} for the keys a window action holds for it (Ctrl+C, Ctrl+X, Ctrl+V run
    FoamCAD's Copy, Cut and Paste); the stock command itself has no shortcut then."""
    found = {}
    for action in (window.actions() if window is not None else ()):
        name = action.property("foamcadShortcutFor")  # commands_display.CLAIMED_FOR
        if name and not action.shortcut().isEmpty():
            found[str(name)] = action.shortcut().toString()
    return found


_MODIFIERS = ("Ctrl", "Alt", "Shift", "Meta")
_VIEWPORT = "3D view (single key)"


def _chords(text: str) -> list[str]:
    """Split a sequence into chords. BUG-2893: a comma right after "+" (or opening a chord) is the comma key."""
    chords, current = [], ""
    for char in text:
        if char == "," and current and not current.endswith("+"):
            chords.append(current)
            current = ""
        else:
            current += char
    return chords + ([current] if current else [])


def spoken(keys: str) -> str:
    """BUG-4659: how a shortcut is shown: keys pressed in turn read "V then O" ("V, O" was not understood)."""
    return tr(" then ").join(chord.strip() for chord in _chords(str(keys or "")))


def normalize(keys: str) -> str:
    """One spelling for a key sequence: modifiers in Ctrl, Alt, Shift, Meta order, then the key.

    BUG-2893: "Ctrl+," and "Ctrl++" keep their comma and plus keys (they used to collapse to "Ctrl").
    """
    out = []
    for chord in _chords(str(keys or "").replace(" ", "")):
        if chord == "+" or chord.endswith("++"):
            mods, last = chord[:-2].split("+") if len(chord) > 1 else [], "+"
        else:
            parts = chord.split("+")
            mods, last = parts[:-1], parts[-1]
        mods = sorted((part.capitalize() for part in mods if part),
                      key=lambda m: _MODIFIERS.index(m) if m in _MODIFIERS else len(_MODIFIERS))
        if last:
            out.append("+".join(mods + [last.upper() if len(last) == 1 else last.capitalize()]))
    return ", ".join(out)


#: BUG-2893: commands that share a key but are never live together, so they are no conflict. Esc is "Select"
#: (back to no tool) outside edit mode; Std_ToggleNavigation acts only inside an edit mode.
DISJOINT = (frozenset({"Select", "Std_ToggleNavigation"}),)

#: BUG-2893: a built-in clash moved at start-up, {command: (its default key, the key it gets)}. F11 is both
#: Std_ViewFullscreen and Std_MacroStepInto; the macro debugger step moves to Ctrl+F11 (free among the stock keys).
BUILTIN_REASSIGN = {"Std_MacroStepInto": ("F11", "Ctrl+F11")}


def find_conflicts(shortcut_rows) -> dict[str, list[tuple[str, str]]]:
    """UX-9: {keys: [(label, command)...]} for every key sequence two or more commands claim.

    *shortcut_rows* is what ``rows()`` returns. The single-key 3D-view tools count: they are
    live whenever the 3D view has focus.
    """
    claims: dict[str, dict[str, str]] = {}
    for _section, keys, label, name in shortcut_rows:
        if keys:
            claims.setdefault(normalize(keys), {})[name] = label
    return {keys: sorted(((label, name) for name, label in owners.items()), key=lambda item: item[1])
            for keys, owners in sorted(claims.items())
            if len(owners) > 1 and frozenset(owners) not in DISJOINT and _same_context(owners)}


def _same_context(owners) -> bool:
    """D-B028-1: a Sketcher key acts only while a sketch is edited, where the single-key tools and the window's
    own keys step aside (toolmode.TOOL_KEYS); it clashes only with another Sketcher key."""
    sketch = [name for name in owners if name.startswith("Sketcher_")]
    return len(sketch) > 1 or len(owners) - len(sketch) > 1


def taken_sequences(shortcut_rows) -> list[str]:
    """PLAN-038 F-19-10: the keys pressed in turn whose first key is a single-key tool of the 3D view, which takes it
    there. The Sketcher's stay out: the single-key tools step aside in a sketch."""
    single = {normalize(keys) for section, keys, _label, _name in shortcut_rows if section == _VIEWPORT}
    out = []
    for section, keys, _label, name in shortcut_rows:
        chords = [chord.strip() for chord in _chords(normalize(keys))]
        if section != _VIEWPORT and not name.startswith("Sketcher_") and len(chords) > 1 and chords[0] in single:
            out.append(spoken(keys))
    return sorted(set(out))


def conflicts_text(clashes, taken=()) -> str:
    """The shortcut dialog's Conflicts line for what ``find_conflicts`` returned; keys pressed in turn read
    "G then A", as in the list and the menus (PLAN-034 item 4). *taken*: what ``taken_sequences`` returned."""
    if taken:
        return conflicts_text(clashes) + " " + tr(
            "Not in the 3D view, where the first key already starts a tool: {items}.").format(items=", ".join(taken))
    if not clashes:
        return tr("No shortcut conflicts.")
    return tr("Conflicts: {items}").format(items="; ".join(
        spoken(keys) + " = " + ", ".join(label for label, _name in owners) for keys, owners in clashes.items()))


def reassign_plan(shortcut_rows, stored=()) -> list[tuple[str, str]]:
    """BUG-2893: [(command, new keys)] of `BUILTIN_REASSIGN` still to apply.

    A command the user gave a shortcut of their own (*stored*: names with an entry in the user's shortcut
    preferences) is left alone, and so is one whose new key someone else already holds.
    """
    current = {name: normalize(keys) for _section, keys, _label, name in shortcut_rows}
    plan = []
    for command, (old, new) in sorted(BUILTIN_REASSIGN.items()):
        # no row yet: the command's action is made on first use, and until then it holds its stock key
        if command in stored or current.get(command, normalize(old)) != normalize(old):
            continue
        if not check_assignment(shortcut_rows, command, new):
            plan.append((command, new))
    return plan


#: What the last `resolve_builtin_conflicts` saw per command: (its keys, holders of the new keys, user-set).
LAST_RESOLVE = []


def resolve_builtin_conflicts():  # pragma: no cover - GUI
    """Apply `reassign_plan` to the live commands; returns what was moved."""
    import FoamApp
    import FoamGui
    stored = set(FoamApp.ParamGet("User parameter:BaseApp/Preferences/Shortcut").GetStrings())
    moved = []
    table = rows()
    held = {name: keys for _section, keys, _label, name in table}
    LAST_RESOLVE[:] = [{command: (held.get(command), check_assignment(table, command, new), command in stored)
                        for command, (_old, new) in BUILTIN_REASSIGN.items()}]
    for command, keys in reassign_plan(table, stored):
        try:
            FoamGui.Command.get(command).setShortcut(keys)
            moved.append((command, keys))
        except Exception as exc:  # noqa: BLE001 - the command's workbench is not loaded
            moved.append((command, "not moved: %r" % (exc,)))
    return moved


def check_assignment(shortcut_rows, command: str, keys: str) -> list[tuple[str, str]]:
    """The other commands already using *keys* if *command* were given it ([] when it is free)."""
    wanted = normalize(keys)
    if not wanted:
        return []
    return sorted(((label, name) for _section, held, label, name in shortcut_rows
                   if name != command and normalize(held) == wanted), key=lambda item: item[1])


def is_fixed_viewport_key(shortcut_rows, command: str) -> bool:
    """True for the built-in single-key 3D-view tools, which are changed by switching them off."""
    return any(section == _VIEWPORT and name == command for section, _keys, _label, name in shortcut_rows)


def build_assign_dialog(window=None, command: str = "", on_done=None):  # pragma: no cover - GUI
    """Give *command* a new shortcut, refusing a clash unless the user reassigns it explicitly."""
    from PySide import QtGui, QtWidgets
    import FoamGui
    window = window or FoamGui.getMainWindow()
    dialog = QtWidgets.QDialog(window)
    dialog.setObjectName("FoamCADAssignShortcut")
    dialog.setWindowTitle(tr("Assign shortcut: {menu_text}").format(menu_text=_menu_text(command)))
    layout = QtWidgets.QVBoxLayout(dialog)
    editor = QtWidgets.QKeySequenceEdit(dialog)
    editor.setObjectName("FoamCADAssignShortcutKeys")
    status = QtWidgets.QLabel("", dialog)
    status.setObjectName("FoamCADAssignShortcutStatus")
    status.setWordWrap(True)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    reassign = QtWidgets.QCheckBox(tr("Take the shortcut from the other command"), dialog)
    reassign.setObjectName("FoamCADAssignShortcutTake")
    reassign.hide()
    clear = buttons.addButton(tr("Clear"), QtWidgets.QDialogButtonBox.ResetRole)
    for widget in (editor, status, reassign, buttons):
        layout.addWidget(widget)

    def clashes():
        return check_assignment(rows(), command, editor.keySequence().toString())

    def refresh(*_):
        others = clashes()
        if not others:
            status.setText(tr("Free.") if editor.keySequence().toString() else tr("No shortcut."))
            reassign.hide()
            reassign.setChecked(False)
            return
        fixed = [name for _label, name in others if is_fixed_viewport_key(rows(), name)]
        used = ", ".join(f"{label} ({name})" for label, name in others)
        if fixed:
            status.setText(tr("Already used by: {items}. A built-in single-key 3D-view tool cannot be reassigned "
                              "here; switch the single-key tools off first, or pick another key.").format(items=used))
        else:
            status.setText(tr("Already used by: {items}.").format(items=used))
        reassign.setVisible(not fixed)

    def accept():
        keys = editor.keySequence().toString()
        others = clashes()
        if others:
            if any(is_fixed_viewport_key(rows(), name) for _label, name in others) or not reassign.isChecked():
                refresh()
                return
            for _label, name in others:
                FoamGui.Command.get(name).setShortcut("")
        FoamGui.Command.get(command).setShortcut(keys)
        dialog.accept()
        if on_done:
            on_done()

    editor.keySequenceChanged.connect(refresh)
    clear.clicked.connect(editor.clear)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    try:
        editor.setKeySequence(QtGui.QKeySequence(FoamGui.Command.get(command).getShortcut()))
    except Exception:  # noqa: BLE001
        pass
    refresh()
    dialog._foamcad_accept = accept
    dialog._foamcad_editor = editor
    dialog._foamcad_status = status
    return dialog


#: The stock Customize dialog's class and the name FoamCAD gives its Close button.
CUSTOMIZE_CLASS = "Gui::Dialog::DlgCustomizeImp"
CUSTOMIZE_CLOSE = "FoamCADCustomizeClose"


def close_index(texts) -> int:
    """M7 D-B028-2: which of the Customize dialog's own buttons (Help, Close) is Close: by its text, in English or
    the interface language, else the last one."""
    words = {"close", str(tr("Close")).lower()}
    for index, text in enumerate(texts):
        if str(text).replace("&", "").strip().lower() in words:
            return index
    return len(texts) - 1


def open_stock_customize():  # pragma: no cover - GUI
    """BUG-3487: open the stock Customize dialog as a dialog that takes the keys. Std_DlgCustomize shows it
    non-modal and leaves the focus where it was, so Esc went to the 3D view and the dialog stayed; it is made
    application-modal (as Customize is in SolidWorks), its Close button is named and takes the focus, so Esc
    (QDialog's reject) and Close each close it in one press."""
    from PySide import QtCore, QtWidgets
    import FoamGui
    FoamGui.runCommand("Std_DlgCustomize")
    for top in QtWidgets.QApplication.topLevelWidgets():
        if top.metaObject().className() != CUSTOMIZE_CLASS or not top.isVisible():
            continue
        if top.windowModality() != QtCore.Qt.ApplicationModal:
            top.hide()  # modality is read when the window is shown
            top.setWindowModality(QtCore.Qt.ApplicationModal)
            top.show()
        own = [b for b in top.findChildren(QtWidgets.QPushButton) if b.parent() is top]  # Help, Close
        if own:
            close = own[close_index([b.text() for b in own])]  # M7 D-B028-2: the name went to Help
            close.setObjectName(CUSTOMIZE_CLOSE)
            close.setDefault(True)
            close.setFocus()
        _tidy_keyboard_page(top)
        top.raise_()
        top.activateWindow()
        return top
    return None


def _tidy_keyboard_page(top):  # pragma: no cover - GUI
    """D-B090-5: the Current shortcut field only shows the keys (the .ui's readOnly never reaches the
    QKeySequenceEdit), so it takes no focus and no keys; New shortcut is the field for Assign.
    D-B090-7: the Command column shows whole names."""
    from PySide import QtCore, QtWidgets
    current = top.findChild(QtWidgets.QWidget, "accelLineEditShortcut")
    if current is not None:
        for widget in [current, *current.findChildren(QtWidgets.QWidget)]:
            widget.setFocusPolicy(QtCore.Qt.NoFocus)
        for edit in current.findChildren(QtWidgets.QLineEdit):
            edit.setReadOnly(True)
            edit.setClearButtonEnabled(False)

        class KeyBlock(QtCore.QObject):  # keys sent to the field change nothing
            def eventFilter(self, _obj, event):
                return event.type() in (QtCore.QEvent.KeyPress, QtCore.QEvent.ShortcutOverride)

        if current.findChild(QtCore.QObject, "FoamCADKeyBlock") is None:  # the dialog is kept between opens
            block = KeyBlock(current)
            block.setObjectName("FoamCADKeyBlock")
            current.installEventFilter(block)
    for tree in top.findChildren(QtWidgets.QTreeWidget, "commandTreeWidget"):  # the Keyboard and Toolbars pages
        if tree.columnCount() > 1:
            tree.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)


def show_dialog(window=None):  # pragma: no cover - GUI
    from PySide import QtCore, QtWidgets
    import FoamApp
    import FoamGui
    window = window or FoamGui.getMainWindow()
    dialog = QtWidgets.QDialog(window)
    dialog.setObjectName("FoamCADKeyboardShortcuts")
    dialog.setWindowTitle(tr("Keyboard shortcuts"))
    dialog.resize(620, 520)
    layout = QtWidgets.QVBoxLayout(dialog)
    query = QtWidgets.QLineEdit(dialog)
    query.setPlaceholderText(tr("Filter by key or command"))
    query.setClearButtonEnabled(True)
    tree = QtWidgets.QTreeWidget(dialog)
    tree.setHeaderLabels((tr("Keys"), tr("Command"), tr("Group")))
    tree.setRootIsDecorated(False)
    tree.setColumnWidth(0, 130)
    tree.setColumnWidth(1, 300)
    single = QtWidgets.QCheckBox(tr("Single-key tools in the 3D view (P Pull, M Move, S Find…)"), dialog)
    group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    single.setChecked(group.GetBool("ViewportKeys", True))
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, dialog)
    customize = buttons.addButton(tr("Customize…"), QtWidgets.QDialogButtonBox.ActionRole)
    assign = buttons.addButton(tr("Assign shortcut…"), QtWidgets.QDialogButtonBox.ActionRole)
    assign.setObjectName("FoamCADShortcutAssign")
    conflicts = QtWidgets.QLabel("", dialog)
    conflicts.setObjectName("FoamCADShortcutConflicts")
    conflicts.setWordWrap(True)
    for widget in (query, tree, conflicts, single, buttons):
        layout.addWidget(widget)

    def refresh(text=""):
        tree.clear()
        needle = query.text().casefold()
        for section, keys, label, name in rows():
            if needle and needle not in f"{keys} {spoken(keys)} {label} {name} {section}".casefold():
                continue
            item = QtWidgets.QTreeWidgetItem(tree, (spoken(keys), label, section))
            if spoken(keys) != keys:
                item.setToolTip(0, tr("Press one key after the other"))
            item.setToolTip(1, name)
            item.setData(0, QtCore.Qt.UserRole, name)
        bound = rows()
        conflicts.setText(conflicts_text(find_conflicts(bound), taken_sequences(bound)))

    def toggle(on):
        group.SetBool("ViewportKeys", bool(on))
        refresh()

    def open_customize():
        dialog.accept()
        open_stock_customize()

    def open_assign():
        item = tree.currentItem()
        name = item.data(0, QtCore.Qt.UserRole) if item is not None else None
        if not name:
            conflicts.setText(tr("Select a command in the list first."))
            return
        run_assign = getattr(build_assign_dialog(dialog, name, refresh), "exec", None)
        if run_assign:
            run_assign()

    query.textChanged.connect(refresh)
    assign.clicked.connect(open_assign)
    single.toggled.connect(toggle)
    customize.clicked.connect(open_customize)
    buttons.rejected.connect(dialog.reject)
    refresh()
    query.setFocus()
    dialog._foamcad_refresh = refresh
    run = getattr(dialog, "exec", None) or dialog.exec_
    run()
    return dialog


__all__ = ["rows", "show_dialog", "normalize", "find_conflicts", "check_assignment",
           "is_fixed_viewport_key", "build_assign_dialog"]
