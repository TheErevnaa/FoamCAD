# SPDX-License-Identifier: LGPL-2.1-or-later
"""Viewport-edge tool guides for the active Direct Edit tool (GP5)."""

from __future__ import annotations

import FoamGui

from . import icon_cache as _icon_cache
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


DOCK_NAME = "FoamCADToolGuides"


def guides_enabled() -> bool:
    """Whether the user turned the guide column on (Preferences "Show tool guides", off by default).

    BUG-4416: arming a tool showed the column whatever this said, so the right dock area opened and the 3D view
    lost its width between the arm and the first click (the model moved under the pointer)."""
    import FoamApp  # noqa: PLC0415

    return bool(FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").GetBool("ShowToolGuides", False))


def next_guide(buttons, focused, backwards=False):
    """The guide Tab should move to, wrapping at either end.

    Separated from the event filter so the cycling rule can be checked without
    an activated window: keyboard focus only exists inside the OS-active
    window, which an automated session cannot always obtain, and a rule this
    small should not be evidenced only where the desktop cooperates.
    """
    if not buttons:
        return None
    try:
        index = buttons.index(focused)
    except ValueError:
        index = -1
    return buttons[(index - 1 if backwards else index + 1) % len(buttons)]

# One column per modal tool, one row per sub-mode that tool can be armed in
# (R5 P7).  Both halves of that sentence are asserted in
# `Test/test_toolmode.py`: a column exists for every id in
# `toolmode.modal_tools()`, and the rows of a column are exactly the modes
# whose `tool_id` is that column -- so a sub-mode added to `TOOL_MODES`
# without a guide, or a guide row naming a command nothing registers, is a
# test failure rather than a dead button.
#
# Labels are hand-written rather than derived: the dock is narrow and
# text-under-icon, so "Sketch Region" reads where "Pull Sketch Region" would
# elide.  Icons come from `ICON_MAP` -- stock FoamCAD artwork, reused.
# BUG-4724: each row shows the icon of its tool's ribbon button (one tool, one icon).
GUIDES = {
    "Pull": (
        ("Planar", "FoamCAD_Pull", "pull", "wired"),
        ("Radius", "FoamCAD_PullRadius", "pullradius", "wired"),
        ("Sketch Region", "FoamCAD_DirectPullSketchRegion", "pullregion", "wired"),
        ("Edge Round", "FoamCAD_DirectPullEdgeRound", "roundedge", "wired"),
        ("Revolve", "FoamCAD_DirectPullRevolve", "pullrevolve", "wired"),
        ("Sweep", "FoamCAD_DirectPullSweep", "pullsweep", "wired"),
        ("Conical", "FoamCAD_DirectPullConical", "pullconical", "wired"),
        ("Up To", "FoamCAD_DirectPullUpTo", "upto", "wired"),
    ),
    "Move": (
        ("Face", "FoamCAD_MoveFace", "move", "wired"),
        ("Body", "FoamCAD_DirectMoveBody", "movebody", "wired"),
        ("Component", "FoamCAD_DirectMoveComponent", "movecomp", "wired"),
    ),
    "Offset": (
        ("Face", "FoamCAD_OffsetFace", "offset", "wired"),
    ),
    "Fill": (
        ("Faces", "FoamCAD_Fill", "fill", "wired"),
        ("Holes", "FoamCAD_FillHole", "removeholes", "wired"),
        ("Round", "FoamCAD_FillRound", "removerounds", "wired"),
        ("Loop Patch", "FoamCAD_DirectFillLoopPatch", "cap", "wired"),
    ),
    "Combine": (
        ("Merge", "FoamCAD_DirectCombineMerge", "combine", "wired"),
        ("Subtract", "FoamCAD_DirectCombineSubtract", "combinesubtract", "wired"),
        ("Intersect", "FoamCAD_DirectCombineIntersect", "combineintersect", "wired"),
    ),
    "Split": (
        ("Body", "FoamCAD_DirectSplitBody", "splitbody", "wired"),
        ("Face", "FoamCAD_DirectSplitFace", "splitface", "wired"),
        ("Imprint", "FoamCAD_DirectImprint", "project", "wired"),
    ),
    "Replace": (
        ("Analytic", "FoamCAD_DirectReplaceFace", "replace", "wired"),
        ("NURBS", "FoamCAD_DirectReplaceFaceNurbs", "replacenurbs", "wired"),
    ),
    "Shell": (
        ("Hollow", "FoamCAD_DirectShell", "shell", "wired"),
    ),
    "Draft": (
        ("Angle", "FoamCAD_Draft", "draftangle", "wired"),
    ),
    "Fillet": (
        ("Edges", "FoamCAD_Fillet", "fillet", "wired"),
    ),
    "Chamfer": (
        ("Edges", "FoamCAD_Chamfer", "chamfer", "wired"),
    ),
    "Pad": (
        ("Sketch", "FoamCAD_Pad", "pad", "wired"),
    ),
    "Pocket": (
        ("Sketch", "FoamCAD_Pocket", "pocket", "wired"),
    ),
    "Repair": (
        ("Fill Holes", "FoamCAD_PrepFillHoles", "removeholes", "wired"),
        ("Topology", "FoamCAD_PrepFixTopology", "meshevaluate", "wired"),
        ("Fix All", "FoamCAD_RepairFixAll", "fixall", "wired"),
    ),
    "Volume": (
        ("Extract", "FoamCAD_VolumeExtract", "volext", "wired"),
    ),
}


def _qt():
    try:
        from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtGui, QtWidgets


def show_tool_guides(tool="Pull"):  # pragma: no cover - requires GUI
    QtCore, QtGui, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    if dock is None:
        dock = QtWidgets.QDockWidget(tr("Tool Guides"), window)
        dock.setObjectName(DOCK_NAME)
        dock.setFeatures(QtWidgets.QDockWidget.NoDockWidgetFeatures)
        body = QtWidgets.QWidget(dock)
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(3, 3, 3, 3)
        dock.setWidget(body)
        dock._foamcad_layout = layout
        dock._foamcad_buttons = []
        window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)

        from .options_host import _event_filter  # noqa: PLC0415
        from . import event_dispatch  # noqa: PLC0415

        def cycle(watched, event):
            try:
                visible = dock.isVisible()
            except RuntimeError:  # the application is tearing the dock down
                event_dispatch.remove(QtWidgets.QApplication.instance(), cycle_filter)
                return False
            if (
                event.type() == QtCore.QEvent.KeyPress
                and event.key() == QtCore.Qt.Key_Tab
            ):
                focus = QtWidgets.QApplication.focusWidget()
                if isinstance(
                    focus,
                    (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox),
                ):
                    return False
                buttons = [button for button in dock._foamcad_buttons if button.isEnabled()]
                if not buttons:
                    return False
                # Cycle when the guides are on screen, or whenever focus is
                # already on one of them.  Visibility alone was too narrow:
                # Qt tabifies docks that share an area, so another panel
                # taking the right-hand tab left the focused guides
                # keyboard-inert while the user was looking straight at the
                # focus ring.
                if not visible and focus not in buttons:
                    return False
                target = next_guide(
                    buttons, focus,
                    bool(event.modifiers() & QtCore.Qt.ShiftModifier),
                )
                if target is None:
                    return False
                target.setFocus(QtCore.Qt.TabFocusReason)
                return True
            # Not super().eventFilter: as an application-wide filter this
            # sees objects PySide wraps as non-QObjects (QWidgetItem while
            # Sketcher tools run), and the base call then raises TypeError.
            # QObject.eventFilter returns False anyway.
            return False

        cycle_filter = _event_filter(cycle, dock)  # BUG-215
        event_dispatch.install(QtWidgets.QApplication.instance(), cycle_filter,
                               (QtCore.QEvent.KeyPress,))  # BUG-2662
        dock._foamcad_cycle_filter = cycle_filter
    layout = dock._foamcad_layout
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
    dock._foamcad_buttons = []
    from .options_host import run_once  # noqa: PLC0415 - OD-1: one use

    for label, command, icon, status in GUIDES.get(tool, ()):
        button = QtWidgets.QToolButton(dock.widget())
        button.setText(tr(label))
        button.setIcon(_icon_cache.get(icon))
        button.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon)
        # QToolButton defaults to Qt::NoFocus, which silently made the whole
        # Tab-cycling contract unreachable: `setFocus()` did nothing, so the
        # cycle filter never found the focused guide and Tab fell through to
        # the ordinary focus chain.
        button.setFocusPolicy(QtCore.Qt.StrongFocus)
        button.setEnabled(bool(command) and status == "wired")
        button.setToolTip(
            tr(label) if status == "wired" else
            tr("{label}: handler is registered; review the exact-entry options").format(label=tr(label))
            if command else tr("{label}: proposed and hidden until implemented").format(label=tr(label))
        )
        if command:
            button.clicked.connect(lambda _checked=False, name=command: run_once(name))
        layout.addWidget(button)
        dock._foamcad_buttons.append(button)
    layout.addStretch(1)
    dock.setWindowTitle(tr("{tool} Guides").format(tool=tr(tool)))
    dock.show()
    # Raised for the same reason the Structure dock is: a dock tabbed behind a
    # sibling reports `isVisible() == False`, and the Tab-cycling event filter
    # deliberately stands down when the guides are not on screen.  Showing
    # without raising left the guides present, keyboard-inert, and invisible.
    dock.raise_()
    return dock


def hide_tool_guides():  # pragma: no cover - GUI
    """Take the guide column off screen (P4's Esc closes the whole tool)."""
    _, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    if dock is not None:
        dock.hide()
    return dock


def install_tool_guides():  # pragma: no cover - GUI
    dock = show_tool_guides("Pull")
    if dock is not None:
        dock.hide()
    return dock


__all__ = [
    "DOCK_NAME", "GUIDES", "guides_enabled", "hide_tool_guides", "install_tool_guides",
    "next_guide", "show_tool_guides",
]
