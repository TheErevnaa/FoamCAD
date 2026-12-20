# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX-9: per-command help (F1), built from what the ribbon and the facade already say.

Nothing is written twice. The title and place come from ``ribbon_spec``; the
parameters, their units, whether each is required and its default come from the
facade's own parameter table (``param_spec``), so the help cannot drift from what
the operation accepts. A command with no facade operation (a native view command,
a panel) gets its tooltip and place only, never an invented example.

``help_for`` / ``format_text`` are pure. ``install`` binds F1 to the ribbon button
under the pointer (or focused) in the live application.
"""

from __future__ import annotations

from . import tool_guidance
from .ribbon_spec import TOOL_SCHEMAS, iter_buttons
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

MAX_ROWS = 8
#: N9-29: the parameters past MAX_ROWS are still named (compactly), so help never hides an option the
#: operation accepts; the cap only bounds how many get a full description line.
MAX_EXTRA_NAMES = 80


def _locate(action: str):
    for tab, group, button in iter_buttons():
        if button.action == action:
            return tab, group, button
    return None


def _parameters(operation: str) -> list[dict]:
    if not operation:
        return []
    try:
        from foamcad.facade.param_spec import SPEC
    except ImportError:  # pragma: no cover - the headless kernel is always beside Gui
        return []
    rows = [{"name": name, "required": bool(param.required), "description": param.description,
             "default": param.default}
            for name, param in (SPEC.get(operation) or {}).items()]
    return sorted(rows, key=lambda row: (not row["required"], row["name"]))


def shown_parameters(operation: str) -> list[dict]:
    """The parameters the box gives a line each (the translation catalogue lists their texts, BUG-4720)."""
    return _parameters(operation)[:MAX_ROWS]


def _one_of_examples(operation: str, parameters: list[dict]) -> list[str]:
    """The first alternative of each "give one of a / b / c" rule, so the example is a valid call."""
    try:
        from foamcad.facade.param_spec import RULES
    except ImportError:  # pragma: no cover - the headless kernel is always beside Gui
        return []
    known = {row["name"] for row in parameters}
    return [rule.alternatives[0][0] for rule in RULES.get(operation, ())
            if hasattr(rule, "alternatives") and rule.alternatives[0][0] in known
            and not any(key in known and any(row["name"] == key and row["required"] for row in parameters)
                        for key in rule.keys)]


def action_for_tool(tool_id: str):
    """A6-29: the ribbon command an open options panel belongs to. The panel's tool id is a command name or
    the ribbon label it was opened from; None when neither is on the ribbon."""
    tool_id = str(tool_id or "")
    if not tool_id:
        return None
    if _locate(tool_id) is not None:
        return tool_id
    for _tab, _group, button in iter_buttons():
        if button.label == tool_id and button.action:
            return button.action
    return None


def help_for(action: str, tooltip: str = "", shortcut: str = ""):
    """A help record for the ribbon command *action*, or None when it is not on the ribbon."""
    found = _locate(action)
    if found is None:
        return None
    tab, group, button = found
    operation = button.facade or ""
    parameters = _parameters(operation)
    required = [row["name"] for row in parameters if row["required"]] + _one_of_examples(operation, parameters)
    example = f"{operation}({', '.join(name + '=...' for name in required)})" if operation and parameters else ""
    return {"action": action, "title": button.label, "where": f"{tab.label} > {group.label}",
            "summary": (tooltip or "").strip(), "operation": operation, "shortcut": shortcut or "",
            #: PLAN-034 D16 a: the one line the ribbon tip and the panel header show; the box says it first
            "purpose": tool_guidance.purpose(action),
            "parameters": parameters, "example": example,
            #: the tool's option-panel items, from the same data table the options panel is built against
            "options": _options(action)}


def _options(action: str) -> list:
    """The option-panel items of every ribbon button that runs *action* (one command may sit on two tabs
    under different labels, e.g. Design "Move Component" and Assembly "Move")."""
    items = []
    for _tab, _group, button in iter_buttons():
        if button.action == action:
            items += [item for item in TOOL_SCHEMAS.get(button.label, ()) if item not in items]
    return items


def own_text(action: str, tip: str = "") -> str:
    """The longer text the F1 box shows under the purpose line: the ribbon's own fuller text for a ``ui:``
    control, else the command's tooltip *tip*. D16 a: the hover tip shows the purpose line only, so this is
    where the longer text is read."""
    from .ribbon import UI_TOOLTIPS  # noqa: PLC0415 - the ribbon imports this module's users

    return tr(UI_TOOLTIPS[action] if action in UI_TOOLTIPS else tip)  # BUG-4720: a command gives its English tip


def format_text(entry: dict) -> str:
    """Plain text for a message box."""
    # BUG-4720: the title, the place and the parameter texts follow the interface language, as the ribbon does
    lines = [tr(entry["title"]) + "  (" + " > ".join(tr(part) for part in entry["where"].split(" > ")) + ")"]
    purpose = tr(entry["purpose"]) if entry.get("purpose") else ""
    if purpose:
        lines += ["", purpose]
    if entry["summary"] and entry["summary"] != purpose:
        lines += ["", entry["summary"]]
    if entry["shortcut"]:
        lines += ["", tr("Shortcut: {shortcut}").format(shortcut=entry["shortcut"])]
    if entry["operation"]:
        lines += ["", tr("Operation: {operation}").format(operation=entry["operation"])]
    shown = entry["parameters"][:MAX_ROWS]
    if shown:
        lines += ["", tr("Parameters (required first):")]
        for row in shown:
            tail = tr(" [required]") if row["required"] else (
                tr(" [default {default}]").format(default=tr(row['default'])) if row["default"] else "")
            lines.append(f"  {row['name']}: {tr(row['description'])}{tail}")
        rest = [row["name"] for row in entry["parameters"][MAX_ROWS:]]
        if rest:
            names = ", ".join(rest[:MAX_EXTRA_NAMES])
            if len(rest) > MAX_EXTRA_NAMES:
                lines.append(tr("  Also accepts: {names}, and {count} more").format(
                    names=names, count=len(rest) - MAX_EXTRA_NAMES))
            else:
                lines.append(tr("  Also accepts: {names}").format(names=names))
    if entry.get("options"):
        lines += ["", tr("Options panel: {options}").format(options=", ".join(tr(item) for item in entry["options"]))]
    if entry["example"]:
        lines += ["", tr("Example: {example}").format(example=entry["example"])]
    return "\n".join(lines)


# -- live part ---------------------------------------------------------------

def _ribbon_button_at(widget):  # pragma: no cover - GUI host
    while widget is not None:
        if getattr(widget, "_foamcad_action_name", None):
            return widget
        widget = widget.parentWidget()
    return None


def _panel_action(widget):  # pragma: no cover - GUI host
    """A6-29: F1 inside an open options panel, or anywhere while one is open, names that panel's tool."""
    import FoamGui
    from PySide import QtWidgets

    from .options_host import DOCK_NAME  # noqa: PLC0415

    while widget is not None:
        if getattr(widget, "_foamcad_tool_id", None):
            return action_for_tool(widget._foamcad_tool_id)
        widget = widget.parentWidget()
    window = FoamGui.getMainWindow()
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME) if window is not None else None
    if dock is not None and dock.isVisible():
        return action_for_tool(getattr(dock, "_foamcad_tool_id", ""))
    return None


def show_help(action: str, parent=None):  # pragma: no cover - GUI host
    import FoamGui
    from PySide import QtCore, QtWidgets

    tip, shortcut = "", ""
    try:
        info = FoamGui.Command.get(action).getInfo()
        tip = str(info.get("toolTip", "") or "")
        from .shortcuts import spoken
        shortcut = spoken(info.get("shortcut", ""))
    except Exception:  # noqa: BLE001 - ui:/wb: actions are not commands
        pass
    entry = help_for(action, own_text(action, tip), shortcut)
    if entry is None:
        return None
    box = QtWidgets.QMessageBox(parent or FoamGui.getMainWindow())
    box.setObjectName("FoamCADCommandHelp")
    box.setWindowTitle(tr("Help: {title}").format(title=tr(entry["title"])))
    box.setIcon(QtWidgets.QMessageBox.Information)
    box.setText(format_text(entry))
    box.setStandardButtons(QtWidgets.QMessageBox.Close)
    box.setModal(False)
    box.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, True)
    box.show()
    _OPEN[0] = box
    return box


_OPEN = [None]


def _whats_this(obj, event, window):  # pragma: no cover - GUI host
    """D-B090-1: a click in What's This mode. The stock mode hands the text to a Help module FoamCAD does not ship,
    so nothing appeared: a ribbon button (or an open tool's panel) opens the command's help, as F1 does; any other
    control shows its own What's This or tip text where it was clicked."""
    from PySide import QtWidgets

    if not isinstance(obj, QtWidgets.QWidget):
        return False
    button = _ribbon_button_at(obj)
    action = button._foamcad_action_name if button is not None else ""
    widget = obj
    while widget is not None and not (action or widget.whatsThis() or widget.toolTip()):
        action = action_for_tool(getattr(widget, "_foamcad_tool_id", "") or "") or ""
        if not action:
            widget = widget.parentWidget()
    if action and show_help(action, window) is not None:
        event.accept()
        return True
    if widget is None:
        return False
    QtWidgets.QToolTip.showText(event.globalPos(), widget.whatsThis() or widget.toolTip(), widget)
    event.accept()
    return True


def install(window):  # pragma: no cover - GUI host
    """F1 over (or with focus on) a ribbon button opens that command's help; otherwise F1 opens the help
    of the tool whose options panel is open (A6-29)."""
    from PySide import QtCore, QtGui, QtWidgets

    if getattr(window, "_foamcad_help_filter", None) is not None:
        return window._foamcad_help_filter

    class F1Filter(QtCore.QObject):
        def eventFilter(self, _obj, event, kind=None):  # noqa: N802 - Qt API
            if (event.type() if kind is None else kind) == QtCore.QEvent.WhatsThis:
                return _whats_this(_obj, event, window)
            if (event.type() if kind is None else kind) != QtCore.QEvent.KeyPress or event.key() != QtCore.Qt.Key_F1 \
                    or event.modifiers() != QtCore.Qt.NoModifier:
                return False
            app = QtWidgets.QApplication
            button = _ribbon_button_at(app.widgetAt(QtGui.QCursor.pos())) or _ribbon_button_at(app.focusWidget()) \
                or _ribbon_button_at(_obj if isinstance(_obj, QtWidgets.QWidget) else None)  # BUG-2434: the key's own
            # receiver -- a button given the key while the window is not the active one has no focusWidget
            action = button._foamcad_action_name if button is not None else _panel_action(app.focusWidget())
            if not action:
                return False
            return show_help(action, window) is not None

    from . import event_dispatch  # noqa: PLC0415

    window._foamcad_help_filter = F1Filter(window)
    event_dispatch.install(QtWidgets.QApplication.instance(), window._foamcad_help_filter,
                           (QtCore.QEvent.KeyPress, QtCore.QEvent.WhatsThis))  # BUG-2662
    return window._foamcad_help_filter
