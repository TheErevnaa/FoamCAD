# SPDX-License-Identifier: LGPL-2.1-or-later
"""Does every ribbon control resolve to a real command in a running FoamCAD?

This is the only place that question can be answered truthfully.

`ribbon_coverage_check.py` reads the source and can tell you a name appears
somewhere in the tree. It cannot tell you the application will bind it, and the
gap between those two facts is not academic -- it hid four controls that could
never work in any build:

  * `Std_ReportView`, `Std_SelectionView` and `Std_PythonView` are **dock
    windows**. `MainWindow.cpp` hands them to `DockWindowManager::registerDock-
    Window`, which makes the string a QDockWidget objectName, not a command.
    Python Console had been on the ribbon as a command since the first revision.
  * `Assembly_ExplodedView` is a **Pixmap name** in `CommandCreateView.py`. The
    command is `Assembly_CreateView`.

Every one of those is a plausible-looking string that appears in FoamCAD's
sources, so a static check accepted all four. Only the running application knows
the difference.

The inverse subtlety matters too, and is why this asks `_command_action` rather
than only `listCommands()`: several stock controls -- the seven `Std_DrawStyle*`
styles among them -- are not registered commands at all but QAction object names
inside a group command. They are perfectly clickable, the ribbon resolves them
through its findChildren fallback, and a check that only consulted the command
registry would have called all seven dead and argued for deleting them.

Workbenches register their commands lazily, on first activation, so every
retained workbench is loaded before anything is asserted. Skipping that step
makes the whole probe pass vacuously at startup and fail once a user does any
real work -- which is the wrong way round for a check.

Run through the GUI evidence driver::

    python Distribution/gui_evidence.py --script Test/live_wiring_probe.py
"""

from __future__ import annotations

import FoamGui

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
DETAIL = "     ->"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


#: Every workbench Standard mode retains.  Loaded up front so their commands are
#: registered before anything is asserted about them.
_RETAINED = (
    "PartWorkbench", "PartDesignWorkbench", "SketcherWorkbench",
    "SurfaceWorkbench", "MeshWorkbench", "SpreadsheetWorkbench",
    "AssemblyWorkbench", "DraftWorkbench", "MeasureWorkbench",
    "ImportWorkbench",
)


def _load_retained_workbenches() -> int:
    available = set(FoamGui.listWorkbenches())
    loaded = 0
    for name in _RETAINED:
        if name not in available:
            print(f"{INFO} {name} is not in this build")
            continue
        try:
            FoamGui.activateWorkbench(name)
        except Exception as exc:  # noqa: BLE001 - reported, never fatal
            print(f"{INFO} {name} would not activate: {exc}")
        else:
            loaded += 1
    FoamGui.activateWorkbench("FoamCADModel")
    return loaded


def main() -> None:
    print("=" * 72)
    print("FoamCAD live ribbon wiring probe")
    print("=" * 72)

    from Gui.ribbon import _command_action
    from Gui.ribbon_spec import iter_buttons

    loaded = _load_retained_workbenches()
    registered = set(FoamGui.listCommands())
    print(f"{INFO} {loaded} retained workbenches loaded; {len(registered)} commands registered")

    # Anti-vacuity: if the workbenches did not load, every assertion below is
    # about an empty world and would pass while proving nothing.
    check(loaded >= 6, f"the retained workbenches actually loaded ({loaded})")
    check(len(registered) > 400, f"their commands actually registered ({len(registered)})")

    dead: list[str] = []
    audited = 0
    for tab, group, button in iter_buttons():
        action = button.action
        if action.startswith(("ui:", "wb:")):
            continue  # presentation controls; ribbon._custom owns them
        audited += 1
        if action in registered or _command_action(action) is not None:
            continue
        dead.append(f"{tab.label} > {group.label} > {button.label} -> {action}")

    for item in dead:
        print(f"{DETAIL} {item} does not resolve in this build")
    check(
        not dead,
        f"every ribbon control resolves to a live command ({audited - len(dead)}/{audited})",
    )

    # A `ui:` control has to reach a branch of the ribbon's own dispatcher, or
    # it warns at click time and the user finds out by clicking it.
    from Gui import ribbon
    from PySide6 import QtCore, QtWidgets

    # Some of these controls are *supposed* to open a dialog -- FoamCAD Options
    # raises FoamCAD's Preferences, Mode raises a QInputDialog -- and
    # `runCommand` spins a nested event loop that does not return until someone
    # answers it. Simply calling them hangs the session: this probe stopped dead
    # on the first one, `ui:preferences`, and the driver killed it 900s later
    # having recorded nothing at all. A QTimer still fires inside that nested
    # loop, so arming one lets each dialog open, be counted, and be dismissed --
    # which keeps the control genuinely exercised rather than skipped.
    dismissed = []

    def dismiss_modal():
        modal = QtWidgets.QApplication.activeModalWidget()
        if modal is None:
            return
        dismissed.append(modal.objectName() or type(modal).__name__)
        if hasattr(modal, "reject"):
            modal.reject()
        else:
            modal.close()

    closer = QtCore.QTimer()
    closer.setInterval(150)
    closer.timeout.connect(dismiss_modal)
    closer.start()

    unhandled = []
    for tab, group, button in iter_buttons():
        if not button.action.startswith("ui:"):
            continue
        # Exercised rather than pattern-matched: a branch that exists but raises
        # is not a working control either.
        try:
            ribbon._custom(button.action)
        except Exception as exc:  # noqa: BLE001
            unhandled.append(f"{tab.label} > {group.label} > {button.label}: {exc}")
    closer.stop()
    for item in unhandled:
        print(f"{DETAIL} {item}")
    print(f"{INFO} {len(dismissed)} modal dialogs opened and dismissed: "
          f"{sorted(set(dismissed))}")
    check(not unhandled, f"every ui: control runs without raising ({len(unhandled)} raised)")

    # "Did not raise" is a weak claim for a control whose entire job is to show
    # a dock. `_toggle_dock` returns None when it finds nothing, so Report View,
    # Selection View and Python Console all passed the check above while doing
    # nothing at all -- the report view answers to the objectName "Report view",
    # and the other two docks are not built in this distribution. Resolve them.
    from Gui.ribbon import DOCK_CONTROLS, find_dock

    on_ribbon = {
        button.action.partition(":")[2]
        for _tab, _group, button in iter_buttons()
        if button.action.startswith("ui:")
    }
    absent = sorted(
        f"{key} -> tried {DOCK_CONTROLS[key]}"
        for key in DOCK_CONTROLS
        if key in on_ribbon and find_dock(*DOCK_CONTROLS[key]) is None
    )
    for item in absent:
        print(f"{DETAIL} {item} resolves to no dock in this build")
    check(
        not absent,
        f"every dock-backed control finds its dock "
        f"({len([k for k in DOCK_CONTROLS if k in on_ribbon]) - len(absent)}"
        f"/{len([k for k in DOCK_CONTROLS if k in on_ribbon])})",
    )

    window = FoamGui.getMainWindow()
    buttons = [
        widget for widget in window.findChildren(QtWidgets.QToolButton)
        if widget.objectName().startswith("FoamCADRibbon_")
    ]
    blank = sorted(
        getattr(button, "_foamcad_action_name", button.text())
        for button in buttons if button.icon().isNull()
    )
    check(not blank, f"every ribbon button renders a stock icon ({blank})")
    check(len(buttons) > 200, f"the ribbon was actually built ({len(buttons)} buttons)")

    # ---- does the ribbon follow the application, or only its own tabs? -----
    # Opening a sketch for edit switches FoamCAD to SketcherWorkbench, which
    # owns no ribbon tab, so `WORKBENCH_TO_TAB` missed and every branch of
    # `_sync_active_tab` returned before enablement was re-read. Line, Arc,
    # Trim and the dimension constraints drew grey for the whole editing
    # session while the commands behind them were enabled -- a user cannot
    # draw, and nothing in the wiring is wrong, so no resolution check sees it.
    import time

    import FoamApp

    document = FoamApp.newDocument("WiringProbe")
    sketch = document.addObject("Sketcher::SketchObject", "Sketch")
    document.recompute()
    FoamGui.activeDocument().setEdit(sketch.Name)
    # Real elapsed time: the installed sync timer runs at 350ms, and a bare
    # processEvents loop can spin without ever letting it fire -- which would
    # make this pass or fail on how fast the machine is.
    deadline = time.time() + 2.0
    while time.time() < deadline:
        QtWidgets.QApplication.processEvents()

    watched, stale = 0, []
    for button in buttons:
        name = getattr(button, "_foamcad_action_name", "")
        if not name.startswith("Sketcher_"):
            continue
        action = _command_action(name)
        if action is None:
            continue
        watched += 1
        if action.isEnabled() != button.isEnabled():
            stale.append(f"{name}: command={action.isEnabled()} ribbon={button.isEnabled()}")
    for item in stale[:8]:
        print(f"{DETAIL} {item}")
    # Anti-vacuity: with no sketch commands examined this proves nothing.
    check(watched >= 10, f"sketch controls were actually examined ({watched})")
    check(
        not stale,
        f"ribbon enablement follows the application in sketch edit "
        f"({watched - len(stale)}/{watched} agree)",
    )

    FoamGui.activeDocument().resetEdit()
    FoamApp.closeDocument(document.Name)

    if _failures:
        raise SystemExit(1)
    print(f"{PASS} live ribbon wiring probe complete")


# The evidence driver executes this with __name__ set to the module stem, so a
# __main__ guard would run nothing at all and report a pass that proved nothing.
main()
