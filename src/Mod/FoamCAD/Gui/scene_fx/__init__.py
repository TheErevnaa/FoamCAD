# SPDX-License-Identifier: LGPL-2.1-or-later
"""Scene display of the 3D views (PLAN-028): scene lights, shadows, catcher, ambient occlusion, light gizmos,
the light card and the Scene panels.

Built into the Display tab (Display > Scene); there is nothing to enable. ``install`` (from InitGui) is the one
installer: one document observer and one selection observer here, and ``rig``'s sync timer, effect watch and
sketch-edit observer. Every change that can add, remove or bring back a light or change the scene settings (an
operation, undo, redo, opening a file, a new view) schedules one ``sync`` of that document a moment later, on the
GUI thread, done once however many changes came: ``rig`` brings every view's light nodes and effects in line,
then the gizmos and the light card follow. A change of the model marks the one cached scene box dirty
(``scene_box``, measured off the GUI thread); when it lands the gizmos are resized and the effects re-fitted.

The document side (objects, operations, validation) is ``foamcad.scene``; this package only shows it. Textures
(``texture_view``) and the dynamic grid (``grid_view``) have their own installers.
"""

from __future__ import annotations

from foamcad.scene import model as m

_DISPLAYS: dict = {}     # document name -> light_display.SceneDisplay
_STATE = {"observer": None, "selection": None, "views": None}
#: properties of a model object whose change moves the model's box
_MODEL_PROPS = ("Shape", "Placement", "Visibility", "LinkPlacement", "Mesh", "Points")


def display_of(doc, create=True):  # pragma: no cover - GUI
    """The SceneDisplay of `doc` (made on first use when `create`)."""
    from . import light_display as lights

    name = doc.Name if not isinstance(doc, str) else doc
    display = _DISPLAYS.get(name)
    if display is None and create:
        display = _DISPLAYS[name] = lights.SceneDisplay(name)
    return display


def sync_now(doc) -> None:  # pragma: no cover - GUI
    """Sync `doc`'s scene display right away: the views (light nodes and effects), then the gizmos and the card.

    ``rig``'s timer runs this for every scheduled document; a GUI check may call it directly."""
    from foamcad.scene import objects as so

    from . import rig

    rig.sync_document(doc)
    display = display_of(doc, create=bool(so.lights_of(doc)))
    if display is None:
        return
    try:
        display.sync()
        _refresh_selection(doc.Name)
    except Exception as exc:  # noqa: BLE001 - the display must never break the application
        import FoamApp

        FoamApp.Console.PrintLog(f"[FoamCAD] scene display: {exc}\n")
    try:
        from . import light_card

        light_card.refresh()
    except Exception:  # noqa: BLE001
        pass


def schedule(doc=None) -> None:  # pragma: no cover - GUI
    """Sync `doc` (default every open document) shortly, once, on the GUI thread (``rig``'s one timer)."""
    from . import rig

    rig.schedule_sync(doc)


def _forget(name) -> None:  # pragma: no cover - GUI
    from . import scene_box as bounds

    display = _DISPLAYS.pop(name, None)
    if display is not None:
        try:
            display.detach()
        except Exception:  # noqa: BLE001
            pass
    bounds.forget(name)


def _refresh_selection(doc_name=None) -> None:  # pragma: no cover - GUI
    import FoamGui

    for name, display in list(_DISPLAYS.items()):
        if doc_name and name != doc_name:
            continue
        try:
            selected = {o.Name for o in FoamGui.Selection.getSelection(name)}
        except Exception:  # noqa: BLE001
            selected = set()
        display.gizmos.set_selected(selected)
    try:
        from . import light_card

        light_card.refresh()
    except Exception:  # noqa: BLE001
        pass


def lights_of(doc) -> list:  # pragma: no cover - GUI
    from foamcad.scene import objects as so

    return so.lights_of(doc) if doc is not None else []


def _active_view_widget():  # pragma: no cover - GUI
    """The viewport widget of the active 3D view (the light card stands in its corner), or None."""
    import FoamGui

    try:
        return FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()
    except Exception:  # noqa: BLE001 - no 3D view active
        return None


def preference(key):  # pragma: no cover - GUI
    """A GUI preference of the Scene section (model.GUI_PREFERENCES), its default when unset."""
    from .gizmo import _pref

    return _pref(key)


def selected_light(doc=None):  # pragma: no cover - GUI
    """The one light selected in the GUI, or None."""
    import FoamApp
    import FoamGui

    doc = doc or FoamApp.ActiveDocument
    if doc is None:
        return None
    lights = [o for o in FoamGui.Selection.getSelection(doc.Name) if m.scene_type(o) == m.TYPE_LIGHT]
    return lights[0] if len(lights) == 1 else None


def select(doc, name) -> None:  # pragma: no cover - GUI
    import FoamGui

    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, name)


class _Observer:  # pragma: no cover - GUI
    """Anything that can add, remove or bring back a light syncs; a change of the model re-measures its box."""

    def slotCreatedObject(self, obj):  # noqa: N802 - FoamCAD API
        if m.is_scene_object(obj):
            schedule(obj.Document)
        else:
            _dirty(obj.Document)

    def slotDeletedObject(self, obj):  # noqa: N802
        schedule(obj.Document)
        if not m.is_scene_object(obj):
            _dirty(obj.Document)

    def slotChangedObject(self, obj, prop):  # noqa: N802
        if m.is_scene_object(obj):
            schedule(obj.Document)  # debounced: one sync however many properties an operation wrote
        elif prop in _MODEL_PROPS:
            _dirty(obj.Document)

    def slotUndoDocument(self, doc):  # noqa: N802
        schedule(doc)
        _dirty(doc)

    def slotRedoDocument(self, doc):  # noqa: N802
        schedule(doc)
        _dirty(doc)

    def slotCreatedDocument(self, doc):  # noqa: N802 - BUG-4050: no restore-finished slot reaches Python
        from PySide import QtCore

        name = doc.Name
        from . import nodes

        QtCore.QTimer.singleShot(0, lambda: nodes.when_read(name, _read))

    def slotActivateDocument(self, doc):  # noqa: N802
        schedule(doc)
        from . import scene_box as bounds

        if not bounds.measured(doc):
            _dirty(doc)

    def slotDeletedDocument(self, doc):  # noqa: N802
        _forget(doc.Name)


class _ViewObserver:
    """BUG-4506: the Gui document signal comes before its 3D views close, while their GL contexts are alive."""

    def slotDeletedDocument(self, view_document):  # noqa: N802 - FoamCAD API
        from . import rig

        try:
            doc = view_document.Document
        except (AttributeError, RuntimeError, ReferenceError):
            return
        rig.release_document(doc)


def _read(doc) -> None:  # pragma: no cover - GUI
    """A document just created or read from its file (what slotFinishRestoreDocument did)."""
    schedule(doc)
    _dirty(doc)


def _dirty(doc) -> None:  # pragma: no cover - GUI
    from . import scene_box as bounds

    bounds.mark_dirty(doc)


class _SelectionObserver:  # pragma: no cover - GUI
    """BUG-5032: one refresh per burst of selection events; at every add it read the whole selection again."""

    def __init__(self):
        from PySide import QtCore

        from ..coalesce import Coalescer

        self._refresh = Coalescer(_refresh_selection, lambda fn: QtCore.QTimer.singleShot(0, fn))

    def _changed(self, *_args):
        self._refresh.request()

    addSelection = removeSelection = setSelection = clearSelection = _changed  # noqa: N815 - FoamCAD API


def _box_measured(name) -> None:  # pragma: no cover - GUI
    """The scene box landed: the gizmos take the new size, and views with effects re-fit them."""
    display = _DISPLAYS.get(name)
    if display is not None:
        display.gizmos.refresh()
    import FoamApp

    from . import rig

    doc = FoamApp.listDocuments().get(name)
    if doc is not None and rig.settings_of(doc).any:
        schedule(doc)


def install() -> None:  # pragma: no cover - GUI
    """The one installer of the Scene display (InitGui); a second call does nothing."""
    if _STATE["observer"] is not None:
        return
    import FoamApp
    import FoamGui

    from . import rig
    from . import scene_box as bounds
    from . import shadows

    shadows.load_gl_widget_type()  # BUG-4534: before any view's viewport wrapper is made (see shadows.release)
    rig.install()  # the sync timer (a view opened later -- new 3D view, split view -- syncs too), watch, edits
    _STATE["observer"] = _Observer()
    FoamApp.addDocumentObserver(_STATE["observer"])
    _STATE["views"] = _ViewObserver()
    FoamGui.addDocumentObserver(_STATE["views"])
    _STATE["selection"] = _SelectionObserver()
    FoamGui.Selection.addObserver(_STATE["selection"])
    bounds._LISTENERS.append(_box_measured)
    schedule()
    # PLAN-028 PB: AutoScene, the Scene tree entry (SC15, SC16, SC19) and the floating property view (PN22-PN24)
    from . import pb_floating, pb_scene

    pb_scene.install()
    pb_floating.install()
