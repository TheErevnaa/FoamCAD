# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sketch status chip (SK-3): degrees of freedom and defined state while sketching.

A small button in the status bar, visible only while a sketch is in edit:
``Under-defined - 4 DOF`` (blue), ``Fully defined - 0 DOF`` (green),
``Over-defined - 2 constraints in conflict`` (red). Clicking it lists the
constraints the solver blames; each entry removes that constraint through
``CAD.SKETCH.CONSTRAINT.REMOVE`` (one undo step). ``model`` is pure and
unit-tested; the widget code only paints it.
"""

from __future__ import annotations

OBJECT_NAME = "FoamCADSketchStatusChip"
MENU_NAME = OBJECT_NAME + "_Menu"
#: state -> (label, text colour, background). Blue / green / red read in both themes.
LOOK = {
    "under": ("Under-defined", "#ffffff", "#2a6fdb"),
    "fully": ("Fully defined", "#ffffff", "#2e8b57"),
    "over": ("Over-defined", "#ffffff", "#c0392b"),
    "empty": ("Empty sketch", "#ffffff", "#6b7280"),
    "failed": ("Solver failed to converge", "#ffffff", "#c0392b"),  # BUG-4200
}
_TIPS = {
    "under": "Add dimensions or relations until the DOF count reaches 0.",
    "fully": "Every curve is fixed by dimensions and relations.",
    "over": "Click to remove a conflicting or redundant constraint.",
    "empty": "Draw geometry; the degrees of freedom are counted here.",
    "failed": "The last solve did not converge, so no DOF count is shown; undo the last constraint or move "
              "the geometry closer to the shape you want.",
}


def model(status: dict, names: dict | None = None) -> dict:
    """Chip text, tooltip, colours and menu entries for a ``sketch_status`` dict.

    ``names`` maps a 1-based constraint number to its type for the menu.
    Entries are ``(label, constraint_index)`` with the 0-based index the remove
    operation takes.
    """
    names = names or {}
    state = status["state"]
    label, colour, background = LOOK[state]
    dof = status.get("dof")
    blamed = []
    for key in ("conflicting", "malformed", "redundant"):
        for number in status.get(key, ()):
            if number not in [n for n, _ in blamed]:
                blamed.append((number, key))
    if state == "over":
        # BUG-3586: a redundant constraint is not "in conflict"; the two are counted apart.
        clashing = sum(1 for _, why in blamed if why != "redundant")
        spare = len(blamed) - clashing
        parts = [f"{clashing} constraint{'s' if clashing != 1 else ''} in conflict"] if clashing else []
        if spare:
            parts.append(f"{spare} redundant" if clashing else f"{spare} redundant constraint{'s' if spare != 1 else ''}")
        text = f"{label} - {', '.join(parts)}" if parts else label
    elif state == "fully":
        text = f"{label} - 0 DOF"
    elif state in ("empty", "failed"):
        text = label
    else:
        text = f"{label} - {dof} DOF" if dof is not None else label
    entries = [(f"Remove constraint {number} ({names.get(number, 'constraint')}, {why})", number - 1)
               for number, why in blamed]
    return {"state": state, "text": text, "tooltip": _TIPS[state], "colour": colour,
            "background": background, "entries": entries, "dof": dof}


def _chip(window):  # pragma: no cover - GUI
    from PySide import QtWidgets

    chip = window.findChild(QtWidgets.QToolButton, OBJECT_NAME)
    if chip is None:
        chip = QtWidgets.QToolButton(window)
        chip.setObjectName(OBJECT_NAME)
        chip.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        window.statusBar().addPermanentWidget(chip)
        chip.hide()
    return chip


def _menu(chip, QtWidgets):
    """The chip's one menu, emptied for new entries.

    BUG-4525: a new QMenu at every status change stayed a child of the long-lived chip (QToolButton.setMenu
    does not take or free the old one), about 6 hidden top-level windows per sketch edit.
    """
    menu = chip.findChild(QtWidgets.QMenu, MENU_NAME)
    if menu is None:
        menu = QtWidgets.QMenu(chip)
        menu.setObjectName(MENU_NAME)
    menu.clear()
    return menu


def refresh(sketch):  # pragma: no cover - GUI
    """Show, update or hide the chip for the sketch in edit (``None`` hides it)."""
    import FoamGui

    window = FoamGui.getMainWindow()
    if window is None:
        return
    chip = _chip(window)
    if sketch is None:
        if chip.isVisible():
            chip.hide()
        return
    from foamcad.cad.sketch_edit import sketch_status
    from PySide import QtWidgets

    status = sketch_status(sketch)
    names = {}
    try:
        for number, constraint in enumerate(sketch.Constraints, start=1):
            names[number] = constraint.Type
    except Exception:  # noqa: BLE001 - a sketch mid-teardown
        pass
    view = model(status, names)
    key = str((view["text"], tuple(view["entries"]), sketch.Name))
    if chip.property("foamcadKey") != key:
        chip.setProperty("foamcadKey", key)
        chip.setText(view["text"])
        chip.setToolTip(view["tooltip"])
        chip.setStyleSheet(
            f"QToolButton {{ color: {view['colour']}; background: {view['background']}; "
            "border-radius: 3px; padding: 1px 8px; font-weight: bold; }"
            "QToolButton::menu-indicator { image: none; }")
        chip.setProperty("foamcadState", view["state"])
        chip.setProperty("foamcadDof", -1 if view["dof"] is None else int(view["dof"]))
        menu = _menu(chip, QtWidgets)
        for label, index in view["entries"]:
            action = menu.addAction(label)
            action.triggered.connect(lambda _checked=False, i=index, n=sketch.Name: remove(n, i))
        chip.setMenu(menu if view["entries"] else None)
    chip.setVisible(True)


def remove(sketch_name: str, index: int):  # pragma: no cover - GUI
    """Remove one constraint through the facade; the next tick repaints the chip."""
    from .commands import invoke

    return invoke("CAD.SKETCH.CONSTRAINT.REMOVE", sketch=sketch_name, constraint_index=index)
