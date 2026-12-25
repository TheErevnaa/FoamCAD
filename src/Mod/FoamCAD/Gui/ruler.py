# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bottom-right exact-entry ruler for Direct Edit ``Distance`` properties."""

from __future__ import annotations

import FoamApp
import FoamGui
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]


DOCK_NAME = "FoamCADRuler"
_OBSERVER = [None]


def _qt():
    try:
        from PySide import QtCore, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtWidgets


def _target():  # pragma: no cover - GUI
    selected = FoamGui.Selection.getSelection()
    return selected[0] if len(selected) == 1 and hasattr(selected[0], "Distance") else None


def _sync(dock):  # pragma: no cover - GUI
    try:
        show_ruler = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").GetBool("ShowRuler", False)
    except Exception:
        show_ruler = False
    option = getattr(dock, "_foamcad_option_widget", None)
    if not show_ruler and option is None:
        dock.hide()
        return

    target = _target()
    dock._foamcad_target = target
    if option is not None:
        try:
            value = float(option.value())
        except RuntimeError:  # deleted Options dock
            dock._foamcad_option_widget = None
            option = None
    elif target is not None:
        value = float(target.Distance.Value)
    else:
        dock.hide()
        return
    dock._foamcad_distance.blockSignals(True)
    dock._foamcad_distance.setValue(value)
    dock._foamcad_distance.blockSignals(False)
    dock._foamcad_promote.setEnabled(target is not None)
    dock.show()


def _set_distance(dock, value):  # pragma: no cover - GUI
    option = getattr(dock, "_foamcad_option_widget", None)
    if option is not None:
        try:
            option.setValue(float(value))
            return
        except RuntimeError:  # deleted Options dock
            dock._foamcad_option_widget = None
    target = getattr(dock, "_foamcad_target", None)
    if target is None:
        return
    try:
        if target.Document is not FoamApp.ActiveDocument:  # F-12-16: the command would take a namesake there
            return
    except ReferenceError:  # deleted
        return
    # PLAN-019 P7-NAT (NF-026): one facade command, so the write, the dependents' recompute and the journal entry
    # happen together, in the pool. The facade checks the value; the dragger's write is no longer repeated here.
    try:
        from .commands import invoke_scheduled
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands import invoke_scheduled  # type: ignore[no-redef]
    invoke_scheduled("CAD.FEATURE.SET", object=target.Name, property="Distance", value=float(value))


def install_ruler():  # pragma: no cover - GUI
    QtCore, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    if dock is None:
        dock = QtWidgets.QDockWidget(tr("Exact Distance"), window)
        dock.setObjectName(DOCK_NAME)
        body = QtWidgets.QWidget(dock)
        layout = QtWidgets.QHBoxLayout(body)
        distance = number_spin_box(body)
        distance.setDecimals(4)
        distance.setRange(-1.0e6, 1.0e6)
        distance.setSuffix(" mm")
        promote = QtWidgets.QPushButton(tr("Promote to parameter"), body)
        layout.addWidget(distance)
        layout.addWidget(promote)
        dock.setWidget(body)
        dock._foamcad_distance = distance
        dock._foamcad_promote = promote
        dock._foamcad_option_widget = None
        distance.valueChanged.connect(lambda value: _set_distance(dock, value))
        promote.clicked.connect(lambda: FoamGui.runCommand("FoamCAD_ParamBindDirectEdit"))
        window.addDockWidget(QtCore.Qt.BottomDockWidgetArea, dock)
        dock.hide()

    if _OBSERVER[0] is None:
        # BUG-3163: a native burst (2172 adds) read the preference and the selection once per add; sync once a turn
        sync_timer = QtCore.QTimer(dock)
        sync_timer.setSingleShot(True)
        sync_timer.setInterval(0)
        sync_timer.timeout.connect(lambda: _sync(dock))

        def schedule():
            if not sync_timer.isActive():
                sync_timer.start()

        class Observer:
            def addSelection(self, *_args): schedule()
            def removeSelection(self, *_args): schedule()
            def clearSelection(self, *_args): schedule()
            def setSelection(self, *_args): schedule()

        _OBSERVER[0] = Observer()
        FoamGui.Selection.addObserver(_OBSERVER[0])
    _sync(dock)
    return dock


def activate_ruler(tool_id="", options_dock=None):  # pragma: no cover - GUI
    """Bind the ruler to a Pull/Move exact-entry field, or to a selected record."""
    dock = install_ruler()
    if dock is None:
        return None
    option = None
    if tool_id in ("Pull", "Move") and options_dock is not None:
        pair = getattr(options_dock, "_foamcad_fields", {}).get("distance")
        if pair is not None:
            option = pair[0]
    dock._foamcad_option_widget = option
    dock._foamcad_tool_id = tool_id if option is not None else ""
    _sync(dock)
    if option is not None:
        # Raised, not merely shown: Qt tabifies docks sharing the bottom area,
        # and a dock that is not the current tab reports `isVisible() == False`.
        # A ruler bound to the active tool's distance but parked behind another
        # tab is exactly the affordance the user came looking for and cannot
        # see.
        dock.show()
        dock.raise_()
    return dock


__all__ = ["DOCK_NAME", "activate_ruler", "install_ruler"]
