# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX-9: user customisation of the ribbon -- show or hide whole groups, persisted.

A group is named ``Tab/Group`` by its labels. The hidden set is stored as one
semicolon-separated preference string (``Layout/HiddenGroups``). Only groups hide:
a tab always keeps at least one visible group, and every command stays reachable
through Find Command, so a hidden group is never lost, only out of the way.

The pure rules are here; ``apply`` and ``show_dialog`` are the Qt part.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]

PREF_PATH = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout"
PREF_KEY = "HiddenGroups"


def key(tab: str, group: str) -> str:
    return f"{tab}/{group}"


def parse(text: str) -> frozenset[str]:
    return frozenset(item.strip() for item in str(text or "").split(";") if "/" in item.strip())


def serialize(hidden) -> str:
    return ";".join(sorted(hidden))


def toggle(hidden, tab: str, group: str, hide: bool, tab_groups) -> frozenset[str]:
    """*hidden* with *group* hidden or shown; refuses to hide the last visible group of *tab*."""
    hidden = set(hidden)
    name = key(tab, group)
    if not hide:
        hidden.discard(name)
        return frozenset(hidden)
    hidden.add(name)
    if all(key(tab, label) in hidden for label in tab_groups):
        raise ValueError(tr("The {tab} tab must keep at least one group visible. Hide the other groups instead, "
                            "or leave {tab} as it is.").format(tab=tab))
    return frozenset(hidden)


def visibility(tab: str, group_labels, hidden) -> tuple[bool, ...]:
    return tuple(key(tab, label) not in hidden for label in group_labels)


def stale(hidden, spec) -> frozenset[str]:
    """Entries of *hidden* that no group of *spec* (the ribbon tabs) has any more."""
    known = {key(tab.label, group.label) for tab in spec for group in tab.groups}
    return frozenset(item for item in hidden if item not in known)


def load():  # pragma: no cover - GUI host
    import FoamApp

    return parse(FoamApp.ParamGet(PREF_PATH).GetString(PREF_KEY, ""))


def save(hidden) -> None:  # pragma: no cover - GUI host
    import FoamApp

    FoamApp.ParamGet(PREF_PATH).SetString(PREF_KEY, serialize(hidden))


def apply(tabs, hidden=None) -> int:  # pragma: no cover - GUI host
    """Show or hide the group widgets of every built-in tab; returns how many are hidden."""
    from PySide import QtWidgets

    from . import ribbon
    from .layout_context import tab_key
    from .ribbon_spec import TAB_BY_LABEL

    hidden = load() if hidden is None else hidden
    # BUG-1094: groups the layout hides for itself (layout_context.auto_hidden_groups); never saved
    user, hidden = frozenset(hidden), frozenset(hidden) | getattr(tabs, "_foamcad_auto_hidden", frozenset())
    count = 0
    for index in range(tabs.count()):
        label = tab_key(tabs, index)
        tab = TAB_BY_LABEL.get(label)
        widget = tabs.widget(index)
        if tab is None or widget is None:
            continue
        if isinstance(widget, QtWidgets.QStackedWidget):  # Design: the full page is the first one
            widget = widget.widget(0)
        if getattr(widget, "_foamcad_pending", None) is not None:
            continue  # BUG-4459: not built yet; `ribbon.build_page` applies this when it builds it
        every = getattr(widget, "_foamcad_all_groups", None)
        if every is None:
            every = widget._foamcad_all_groups = list(widget._foamcad_groups)
        flags = visibility(label, [group.label for group in tab.groups], hidden)
        if not any(flags):  # an automatic hide never empties a tab
            flags = visibility(label, [group.label for group in tab.groups], user)
        if all(flags) and not getattr(widget, "_foamcad_customised", False):
            continue
        layout = widget.widget().layout()
        # Layout order is group, separator, group, separator, ... group, stretch.
        items = [layout.itemAt(i).widget() for i in range(layout.count())
                 if layout.itemAt(i).widget() is not None]
        separators = [w for w in items if w.objectName() == "FoamCADRibbonSeparator"]
        first_shown = flags.index(True) if True in flags else 0
        for number, (box, shown) in enumerate(zip(every, flags)):
            box.setVisible(shown)
            if number:  # the separator in front of this group
                separators[number - 1].setVisible(shown and number > first_shown)
            count += 0 if shown else 1
        widget._foamcad_groups = [box for box, shown in zip(every, flags) if shown]
        widget._foamcad_customised = not all(flags)
        ribbon._fit_page(widget, measure=True)
    return count


def build_dialog(tabs, window=None):  # pragma: no cover - GUI host
    """A tree of tabs and their groups; ticked groups show. OK saves and applies."""
    from PySide import QtCore, QtWidgets

    from .ribbon_spec import RIBBON_SPEC

    dialog = QtWidgets.QDialog(window)
    dialog.setObjectName("FoamCADCustomizeRibbon")
    dialog.setWindowTitle(tr("Customize ribbon"))
    dialog.resize(420, 560)
    layout = QtWidgets.QVBoxLayout(dialog)
    note = QtWidgets.QLabel(dialog)
    tool_guidance.set_note(
        note, tr("Untick a group to hide it."),
        tr("Untick a group to hide it. Hidden tools stay reachable through Find Command "
        "(Ctrl+Shift+P). Each tab keeps at least one group."))
    note.setWordWrap(True)
    tree = QtWidgets.QTreeWidget(dialog)
    tree.setObjectName("FoamCADCustomizeRibbonTree")
    tree.setHeaderHidden(True)
    hidden = set(load())
    items = {}
    for tab in RIBBON_SPEC:
        top = QtWidgets.QTreeWidgetItem(tree, [tab.label])
        top.setExpanded(False)
        for group in tab.groups:
            child = QtWidgets.QTreeWidgetItem(top, [group.label])
            child.setFlags(child.flags() | QtCore.Qt.ItemIsUserCheckable)
            child.setCheckState(0, QtCore.Qt.Unchecked if key(tab.label, group.label) in hidden
                                else QtCore.Qt.Checked)
            items[key(tab.label, group.label)] = (tab, child)
    message = QtWidgets.QLabel("", dialog)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel,
                                         dialog)
    reset = buttons.addButton(tr("Show all groups"), QtWidgets.QDialogButtonBox.ResetRole)
    for widget in (note, tree, message, buttons):
        layout.addWidget(widget)

    def chosen():
        return frozenset(name for name, (_tab, item) in items.items()
                         if item.checkState(0) != QtCore.Qt.Checked)

    def on_reset():
        for _name, (_tab, item) in items.items():
            item.setCheckState(0, QtCore.Qt.Checked)

    def on_accept():
        hide = chosen()
        for tab in RIBBON_SPEC:
            labels = [g.label for g in tab.groups]
            if all(key(tab.label, label) in hide for label in labels):
                message.setText(tr("The {label} tab must keep at least one group visible.").format(label=tab.label))
                return
        save(hide)
        apply(tabs, hide)
        dialog.accept()

    reset.clicked.connect(on_reset)
    buttons.accepted.connect(on_accept)
    buttons.rejected.connect(dialog.reject)
    dialog._foamcad_items = items
    dialog._foamcad_accept = on_accept
    return dialog


def show_dialog(tabs, window=None):  # pragma: no cover - GUI host
    dialog = build_dialog(tabs, window)
    run = getattr(dialog, "exec", None) or dialog.exec_
    run()
    return dialog
