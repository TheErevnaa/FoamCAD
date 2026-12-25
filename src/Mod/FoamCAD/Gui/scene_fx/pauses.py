# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (sketch pause, modified for FoamCAD)
"""The sketch pause: shadows and ambient occlusion step aside for the sketcher (PLAN-028 PC, parity row SH09).

Real-time shadows and AO leave the scene while a sketch is being created, is selected or is in edit, and while
the plane choice of a new sketch (``TaskFeaturePick``) or an attachment panel (``TaskAttacher``) is open: Coin's
shadow pass fails on the nodes the sketcher adds and removes, and AO makes the origin planes hard to pick. The
pause starts at once (``navigation.editing(True)`` and a resync of every document) and is checked every
``RESUME_CHECK_MS``; it ends at the first check where none of these holds.

``rig.install`` calls ``install(resync_all)`` once and ``poll()`` from its effect watch (a pick panel opening).
Deviation from upstream: the "feature panel" half of the upstream module (the catcher waiting for another
tool's task panel) is not part of this row and is not ported here.
"""

from __future__ import annotations

from . import navigation

PICK_PANELS = ("TaskFeaturePick", "TaskAttacher")
RESUME_CHECK_MS = 500
SKETCH_TYPE = "Sketcher::SketchObject"

_STATE: dict = {"resync": None, "timer": None, "observers": None}


def is_sketch(obj) -> bool:
    try:
        return bool(obj.isDerivedFrom(SKETCH_TYPE))
    except Exception:  # noqa: BLE001 - None, a deleted object
        return False


def busy(in_edit, panels, selection) -> bool:
    """Pure rule: a sketch is in edit, a pick panel is on screen, or a sketch is selected."""
    return (any(is_sketch(o) for o in in_edit) or any(p in PICK_PANELS for p in panels)
            or any(is_sketch(o) for o in selection))


def _in_edit() -> list:  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    out = []
    for name in FoamApp.listDocuments():
        gdoc = FoamGui.getDocument(name)
        vp = gdoc.getInEdit() if gdoc is not None else None
        if vp is not None:
            out.append(getattr(vp, "Object", None))
    return out


def _open_panels() -> list:  # pragma: no cover - GUI
    """Class names of the visible pick panels (only looked for while a task dialog is open)."""
    import FoamGui  # noqa: PLC0415
    from PySide import QtWidgets  # noqa: PLC0415

    if not FoamGui.Control.activeDialog():
        return []
    out = []
    for widget in FoamGui.getMainWindow().findChildren(QtWidgets.QWidget):
        name = widget.metaObject().className().split("::")[-1]
        if name in PICK_PANELS and widget.isVisible():
            out.append(name)
    return out


def sketch_busy() -> bool:  # pragma: no cover - GUI
    try:
        import FoamGui  # noqa: PLC0415

        return busy(_in_edit(), _open_panels(), FoamGui.Selection.getSelection())
    except Exception:  # noqa: BLE001
        return False


def _bring_in_line() -> None:  # pragma: no cover - GUI
    if _STATE["resync"] is not None:
        _STATE["resync"]()


def pause() -> None:  # pragma: no cover - GUI
    """Start the pause now, then check every ``RESUME_CHECK_MS`` whether it can end."""
    if not navigation.is_editing():
        navigation.editing(True)
        _bring_in_line()
    timer = _STATE["timer"]
    if timer is None:
        import FoamGui  # noqa: PLC0415
        from PySide import QtCore  # noqa: PLC0415

        timer = _STATE["timer"] = QtCore.QTimer(FoamGui.getMainWindow())
        timer.setInterval(RESUME_CHECK_MS)
        timer.timeout.connect(_resume_if_idle)
    timer.start()


def _resume_if_idle() -> None:  # pragma: no cover - GUI
    if not sketch_busy():
        _STATE["timer"].stop()
        if navigation.is_editing():
            navigation.editing(False)
            _bring_in_line()


def poll() -> None:  # pragma: no cover - GUI
    """From rig's effect watch: a plane-pick or attachment panel opened."""
    try:
        if not navigation.is_editing() and _open_panels():
            pause()
    except Exception:  # noqa: BLE001 - a periodic helper never raises into Qt
        pass


class _EditObserver:  # pragma: no cover - GUI
    """Edit mode starts and ends (a Gui document observer)."""

    def slotInEdit(self, vobj):  # noqa: N802 - FoamCAD API
        if is_sketch(getattr(vobj, "Object", None)):
            pause()

    def slotResetEdit(self, _vobj):  # noqa: N802
        if navigation.is_editing():
            pause()  # ends at the next check if nothing else holds it


class _Created:  # pragma: no cover - GUI
    """A new sketch pauses before the sketcher opens it (an App document observer).

    BUG-5042: not one in the hidden copy of a preview or a dry run, which nothing on screen shows: the shadows of the
    user's own view went out for half a second at each."""

    def slotCreatedObject(self, obj):  # noqa: N802 - FoamCAD API
        if is_sketch(obj) and not obj.Document.Temporary:
            pause()


class _SketchSelection:  # pragma: no cover - GUI
    """BUG-5032: looked at once per burst of selection events; at every add it read the whole selection again."""

    def __init__(self):
        from PySide import QtCore  # noqa: PLC0415

        from ..coalesce import Coalescer  # noqa: PLC0415

        self._look = Coalescer(self._check, lambda fn: QtCore.QTimer.singleShot(0, fn))

    def _changed(self, *_args):
        self._look.request()

    @staticmethod
    def _check():
        import FoamGui  # noqa: PLC0415

        try:
            if any(is_sketch(o) for o in FoamGui.Selection.getSelection()):
                pause()
        except Exception:  # noqa: BLE001
            pass

    addSelection = setSelection = _changed  # noqa: N815 - FoamCAD API


def install(resync) -> None:  # pragma: no cover - GUI
    """Once, from ``rig.install``: ``resync`` brings every document's effects in line."""
    _STATE["resync"] = resync
    if _STATE["observers"] is not None:
        return
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    observers = _STATE["observers"] = (_EditObserver(), _Created(), _SketchSelection())
    FoamGui.addDocumentObserver(observers[0])
    FoamApp.addDocumentObserver(observers[1])
    FoamGui.Selection.addObserver(observers[2])
