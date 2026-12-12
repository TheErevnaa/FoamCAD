# SPDX-License-Identifier: LGPL-2.1-or-later
"""Find-command with synonyms, word-start ranking and recent commands (D-03).

The ranking half is pure Python so it is unit-tested without Qt. Results are
the ribbon's own routes: activating one dispatches exactly as the ribbon does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

RECENT_LIMIT = 8
_WORD = re.compile(r"[a-z0-9]+")
# The 2D Drafting tab repeats 3D names (Fillet, Offset, Mirror...): its entries rank below the 3D tool on a shared word.
_SECONDARY_TABS = ("Drafting /",)
_SECONDARY_PENALTY = 40


@dataclass(frozen=True)
class Entry:
    label: str
    action: str
    where: str
    keywords: tuple[str, ...] = ()
    description: str = ""


def _words(text: str) -> tuple[str, ...]:
    return tuple(_WORD.findall(str(text or "").casefold()))


def catalog(policy=None) -> tuple[Entry, ...]:
    """One entry per distinct ribbon action, in ribbon order: the built-ins,
    then admitted extension tabs from the live registry (ADR-EXT-001)."""
    from itertools import chain
    try:
        from .ribbon_extensions import iter_extension_buttons
        from .ribbon_spec import SEARCH_KEYWORDS, iter_buttons
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from ribbon_extensions import iter_extension_buttons  # type: ignore[no-redef]
        from ribbon_spec import SEARCH_KEYWORDS, iter_buttons  # type: ignore[no-redef]
    seen, entries = set(), []
    for tab, group, button in chain(iter_buttons(), iter_extension_buttons(policy)):
        if button.action in seen or button.status == "proposed":
            continue
        seen.add(button.action)
        entries.append(Entry(button.label, button.action, f"{tab.label} / {group.label}",
                             _words(SEARCH_KEYWORDS.get(button.action, ""))))
    return tuple(entries)


def _one_edit(a: str, b: str) -> bool:
    """True for one substitution, insertion or deletion (typos like "filet")."""
    if abs(len(a) - len(b)) > 1 or a == b:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + (len(a) == len(b)):] == b[i + 1:]


def _token_score(token: str, entry: Entry) -> int:
    label_words = _words(entry.label)
    variants = {token, token[:-1]} if len(token) > 3 and token.endswith("s") else {token}
    best = 0
    for tok in variants:
        if tok in label_words:
            best = max(best, 100)
        elif any(word.startswith(tok) for word in label_words):
            best = max(best, 80)
        elif tok in entry.keywords:
            best = max(best, 70)
        elif len(tok) >= 3 and any(word.startswith(tok) for word in entry.keywords):
            best = max(best, 50)
        elif tok in entry.label.casefold():
            best = max(best, 40)
        elif len(tok) >= 4 and any(len(word) >= 5 and _one_edit(tok, word) for word in label_words):
            best = max(best, 30)
        elif len(tok) >= 4 and any(_one_edit(tok, word) for word in entry.keywords):
            best = max(best, 25)
        elif tok in entry.where.casefold() or tok in entry.action.casefold():
            best = max(best, 20)
        elif len(tok) >= 3 and tok in entry.description.casefold():
            best = max(best, 10)
    return best


def _primary() -> dict:
    try:
        from .ribbon_spec import SEARCH_PRIMARY
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from ribbon_spec import SEARCH_PRIMARY  # type: ignore[no-redef]
    return SEARCH_PRIMARY


def rank(query: str, entries, recent=()) -> list[Entry]:
    """Entries matching every word of *query*, best first; recent ones lead ties.

    An empty query lists the recent commands first, then the rest in order.
    """
    tokens = _words(query)
    order = {action: index for index, action in enumerate(recent)}
    scored = []
    for position, entry in enumerate(entries):
        scores = [_token_score(token, entry) + (30 if _primary().get(token) == entry.action else 0)
                  for token in tokens]
        if scores and min(scores) == 0:
            continue
        bonus = (5 if entry.action in order else 0) - (_SECONDARY_PENALTY if entry.where.startswith(_SECONDARY_TABS) else 0)
        scored.append((-(sum(scores) + bonus), order.get(entry.action, len(order)), position, entry))
    scored.sort(key=lambda row: row[:3])
    return [row[3] for row in scored]


def remember(recent, action: str, limit: int = RECENT_LIMIT) -> list[str]:
    """Most-recent-first list with *action* moved to the front."""
    return ([action] + [name for name in recent if name != action])[:limit]


# ---------------------------------------------------------------- runtime


def _preferences():  # pragma: no cover - GUI
    import FoamApp
    return FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Search")


def recent_actions() -> list[str]:  # pragma: no cover - GUI
    return [name for name in _preferences().GetString("Recent", "").split(",") if name]


def note_used(action: str) -> None:  # pragma: no cover - GUI
    _preferences().SetString("Recent", ",".join(remember(recent_actions(), action)))


def command_info(action: str) -> tuple[str, str]:  # pragma: no cover - GUI
    """(tooltip, shortcut) of a registered command; empty for ui:/wb: routes."""
    try:
        from .toolmode import key_table, viewport_keys_enabled
    except ImportError:  # pragma: no cover - flat path
        from toolmode import key_table, viewport_keys_enabled  # type: ignore[no-redef]
    key = next((k for k, name in key_table().items() if name == action), "")
    tip, shortcut = "", ""
    if not action.startswith(("ui:", "wb:")):
        import FoamGui
        try:
            command = FoamGui.Command.get(action)
            info = command.getInfo() if command is not None else {}
            tip = str(info.get("toolTip", "") or "")
            from .shortcuts import spoken  # noqa: PLC0415
            shortcut = spoken(info.get("shortcut", ""))
        except Exception:  # noqa: BLE001 - an unloaded workbench command
            pass
    if key and viewport_keys_enabled():
        shortcut = ", ".join(filter(None, (f"{key} (3D view)", shortcut)))
    return re.sub(r"<[^>]+>", "", tip), shortcut


_DESCRIBED = [None, None]


def described_catalog():  # pragma: no cover - GUI
    """The catalog with tooltips attached, resolved again only when the
    extension registry or mode policy changes, so removed tabs drop out."""
    from foamcad import ribbon as public
    try:
        from .ribbon_extensions import current_policy
    except ImportError:  # pragma: no cover - flat path
        from ribbon_extensions import current_policy  # type: ignore[no-redef]
    policy = current_policy()
    stamp = (public.revision(), id(policy), getattr(getattr(policy, "mode", None), "value", None))
    if _DESCRIBED[0] is None or _DESCRIBED[1] != stamp:
        _DESCRIBED[0] = tuple(Entry(e.label, e.action, e.where, e.keywords, command_info(e.action)[0])
                              for e in catalog(policy))
        _DESCRIBED[1] = stamp
    return _DESCRIBED[0]


def run_action(action: str):  # pragma: no cover - GUI
    """Dispatch like the ribbon, and remember it for search and Repeat."""
    try:
        from .ribbon import _trigger_menu_action
        from .toolmode import note_tool
    except ImportError:  # pragma: no cover - flat path
        from ribbon import _trigger_menu_action  # type: ignore[no-redef]
        from toolmode import note_tool  # type: ignore[no-redef]
    note_used(action)
    note_tool(action)
    return _trigger_menu_action(action)


#: BUG-2898: the one open Find command window (non-modal).
_OPEN = [None]


def _raise_open():  # pragma: no cover - GUI
    """Bring an open Find command window forward with its text selected; False when none is open."""
    dialog = _OPEN[0]
    try:
        if dialog is None or not dialog.isVisible():
            return False
    except RuntimeError:  # its C++ side is gone
        _OPEN[0] = None
        return False
    dialog.raise_()
    dialog.activateWindow()
    query = getattr(dialog, "_foamcad_query", None)
    if query is not None:
        query.setFocus()
        query.selectAll()
    return True


def show_dialog(window=None):  # pragma: no cover - GUI
    """Find command (D-03). BUG-2898: a non-modal window; the application stays usable while it is open."""
    from PySide import QtCore, QtWidgets
    import FoamGui
    if _raise_open():
        return _OPEN[0]
    window = window or FoamGui.getMainWindow()
    entries = described_catalog()
    dialog = QtWidgets.QDialog(window)
    dialog.setObjectName("FoamCADFindCommand")
    dialog.setModal(False)
    dialog.setWindowTitle(tr("Find command"))
    dialog.resize(640, 420)
    layout = QtWidgets.QVBoxLayout(dialog)
    query = QtWidgets.QLineEdit(dialog)
    query.setObjectName("FoamCADFindCommandQuery")  # BUG-3322: findable by name for input aimed at the field
    query.setPlaceholderText(tr("Search tools — try extrude, fillet, boolean, export stl"))
    query.setAccessibleName("Search commands")
    query.setClearButtonEnabled(True)
    results = QtWidgets.QTreeWidget(dialog)
    results.setAccessibleName("Matching commands")
    results.setRootIsDecorated(False)
    results.setHeaderLabels((tr("Command"), tr("Shortcut"), tr("Where")))
    results.setColumnWidth(0, 260)
    results.setColumnWidth(1, 120)
    layout.addWidget(query)
    layout.addWidget(results)
    recent = recent_actions()

    def refresh(value=""):
        results.clear()
        for entry in rank(value, entries, recent)[:60]:
            _tip, shortcut = command_info(entry.action)
            label = entry.label + (tr("  (recent)") if entry.action in recent and not value else "")
            item = QtWidgets.QTreeWidgetItem(results, (label, shortcut, entry.where))
            item.setToolTip(0, entry.description or entry.label)
            item.setData(0, QtCore.Qt.UserRole, entry.action)
        if results.topLevelItemCount():
            results.setCurrentItem(results.topLevelItem(0))

    def activate(item=None, _column=0):
        item = item or results.currentItem()
        if item is not None:
            action = item.data(0, QtCore.Qt.UserRole)
            dialog.accept()
            run_action(action)

    class _Keys(QtCore.QObject):
        """Up/Down in the field move through the results."""

        def eventFilter(self, _watched, event):  # noqa: N802 - Qt API
            if event.type() == QtCore.QEvent.KeyPress and event.key() in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down):
                QtWidgets.QApplication.sendEvent(results, event)
                return True
            return False

    keys = _Keys(dialog)
    query.installEventFilter(keys)
    query.textChanged.connect(refresh)
    query.returnPressed.connect(activate)
    results.itemActivated.connect(activate)
    refresh()
    dialog._foamcad_refresh = refresh
    dialog._foamcad_query = query

    def finished(_result=0):
        if _OPEN[0] is dialog:
            _OPEN[0] = None
        dialog.deleteLater()

    dialog.finished.connect(finished)  # Esc, the close button and a chosen command all end here
    _OPEN[0] = dialog
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    query.setFocus()
    return dialog


__all__ = ["Entry", "catalog", "rank", "remember", "show_dialog", "run_action"]
