# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# New-document scene ported from ShowRoom SceneFX/autoscene.py and the scene folder's view provider from
# create_scene_config.py, LGPL-2.1-or-later; modified for FoamCAD: one CAD.SCENE.ENSURE facade operation, stock
# icons, the options-panel Scene Settings.
"""PLAN-028 PB: the scene of a new document, the Scene object's tree entry, and the panel font size.

* AutoScene (SC19, PF01-PF05): a new document a person works in (not temporary, has a GUI document, no file
  name, nothing in it but what a "new" command puts there) gets CAD.SCENE.ENSURE ``populate: true`` -- the
  effect defaults, the StartRig rig and, with AutoGrid, the dynamic grid -- one facade operation. An empty
  document is then marked not modified. AutoSceneOnOpen does the same for an opened file without a scene.
* The Scene object (SC15, SC16): the stock folder icon; double click, Edit and the context menu entry
  "Display effects..." open Scene Settings.
* FontScale (PF08): ``scale_font`` sizes the light card and the scene panels.
* The older Display Tools add-on (OT02, PF24): a one-time warning when it is installed beside FoamCAD.
* Settings of the reference add-on (PF29): imported once into FoamCAD's Scene preferences.
"""

from __future__ import annotations

from foamcad.scene import model as m

#: what a command that opens a new document may already have put in it (the reference's STARTERS)
STARTERS = ("PartDesign::Body", "App::Part", "App::Origin", "App::Line", "App::Plane", "App::Point",
            "App::DatumElement", "App::LocalCoordinateSystem")
FONT_SCALE_HARD = (0.5, 2.0)
MENU_TEXT = "Display effects…"
#: the reference add-on's preference group and its keys -> FoamCAD's Scene keys (PF29)
REFERENCE_PATH = "User parameter:BaseApp/Preferences/Mod/ShowRoom"  # where the ported settings come from
IMPORTED_KEY = "ImportedReferenceSettings"
REFERENCE_KEYS = {
    "DefShadows": "Shadows", "DefShadowQuality": "ShadowQuality", "DefShadowDarkness": "ShadowDarkness",
    "DefShadowSoftness": "ShadowSoftness", "DefCatcher": "ShadowCatcher", "DefAO": "AmbientOcclusion",
    "DefAOQuality": "AOQuality", "DefAOIntensity": "AOIntensity", "DefWhileNavigating": "WhileNavigating",
    "InViewPanel": "FloatingLightCard", "ShowGizmos": "ShowGizmos", "GizmoSize": "GizmoSize",
    "SnapTarget": "SnapTarget", "DefTileSize": "TextureTileSize",
    **{key: key for key in m.PB_PREFERENCES},
}
DISPLAY_TOOLS_FOLDERS = ("DisplayTools", "Display-Tools")  # Mod folders of the add-on the ported code replaces
DISPLAY_TOOLS_WARNING = ("[FoamCAD] The older Display Tools add-on is installed in {path}. FoamCAD has the scene "
                         "lights, effects and appearance built in; remove the add-on so the two do not both draw "
                         "lights.\n")
_STATE = {"observer": None}
#: BUG-5117: {name of a document made but not looked at yet (`_new_document`): the file name FoamCAD itself gave it}
_CREATED: dict = {}


# --------------------------------------------------------------------------------------------- pure parts
def new_document_wanted(type_ids, *, file_name="", auto_scene=True, temporary=False, has_gui=True) -> bool:
    """Whether a just-made document gets the AutoScene (the reference's ``_new_document`` rules)."""
    if temporary or not has_gui or file_name or not auto_scene:
        return False
    return all(t in STARTERS for t in type_ids)


#: fix-Q (PF05): Python observers never get slotFinishRestoreDocument (NEW-1), so a created document is looked at
#: again while it is still being read, every RESTORE_RETRY_MS, at most RESTORE_TRIES times
RESTORE_RETRY_MS, RESTORE_TRIES = 100, 600


def created_document_route(*, restoring: bool, file_name: str = "", own_name: str = "") -> str:
    """What a just-created document is, once the event loop runs: 'wait' (still being read), 'opened' (read from
    a file: AutoSceneOnOpen and the Scene tree entry) or 'new' (AutoScene; no file name, or *own_name*)."""
    if restoring:
        return "wait"
    return "opened" if file_name and file_name != own_name else "new"


def file_name_given(name: str, file_name: str) -> None:
    """BUG-5117: FoamCAD chose where the model it has just made will save (`file_tab.place_in_project`). It was not
    read from that file: it is still a new model."""
    if name in _CREATED:
        _CREATED[name] = file_name


def opened_document_wanted(*, has_scene, auto_scene_on_open=False, temporary=False, has_gui=True) -> bool:
    return bool(auto_scene_on_open) and not has_scene and not temporary and has_gui


def font_scale(value) -> float:
    """FontScale clamped to the reference's hard limits 0.5..2 (the page offers 0.8..1.4)."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 1.0
    low, high = FONT_SCALE_HARD
    return min(high, max(low, value))


def reference_values(read) -> dict:
    """{FoamCAD Scene key: value} of the reference add-on's stored settings; `read(key)` -> value or None."""
    out = {}
    for key, ours in REFERENCE_KEYS.items():
        value = read(key)
        if value is None:
            continue
        if ours == "WhileNavigating":
            value = m.canonical_choice(ours, str(value))
        out[ours] = value
    return out


# -------------------------------------------------------------------------------------------------- GUI
def _pref(key):  # pragma: no cover - GUI
    from . import preference

    return preference(key)


def _gui_document(doc):  # pragma: no cover - GUI
    try:
        import FoamGui

        return FoamGui.getDocument(doc.Name)
    except Exception:  # noqa: BLE001
        return None


def _populate(doc, empty: bool) -> None:  # pragma: no cover - GUI
    import FoamApp

    from .. import untouched
    from ..commands import invoke

    if FoamApp.ActiveDocument is not doc:
        FoamApp.setActiveDocument(doc.Name)

    name = doc.Name

    def done(result):
        live = FoamApp.listDocuments().get(name)  # BUG-4229: closed while the command ran
        if not getattr(result, "succeeded", False):
            FoamApp.Console.PrintLog(f"[FoamCAD] AutoScene: {getattr(result, 'message', '')}\n")
        elif live is not None:
            attach_view_providers(live)
        untouched.command_done(name, own=empty)  # a new empty document has nothing to save yet

    untouched.await_command(name)
    invoke(m.OP_ENSURE, populate=True, then=done)


def _new_document(name, tries: int = 0) -> None:  # pragma: no cover - GUI
    import FoamApp

    doc = FoamApp.listDocuments().get(name)
    if doc is None:
        _CREATED.pop(name, None)
        return
    route = created_document_route(restoring=bool(getattr(doc, "Restoring", False)),
                                   file_name=getattr(doc, "FileName", ""), own_name=_CREATED.get(name, ""))
    if route == "wait":
        if tries < RESTORE_TRIES:
            from PySide import QtCore

            QtCore.QTimer.singleShot(RESTORE_RETRY_MS, lambda: _new_document(name, tries + 1))
        return
    _CREATED.pop(name, None)
    if route == "opened":
        _opened_document(name)
        return
    if not new_document_wanted([o.TypeId for o in doc.Objects], auto_scene=bool(_pref("AutoScene")),
                               temporary=bool(getattr(doc, "Temporary", False)),
                               has_gui=_gui_document(doc) is not None):
        return
    _populate(doc, empty=not doc.Objects)


def _opened_document(name) -> None:  # pragma: no cover - GUI
    import FoamApp
    from foamcad.scene import objects as so

    doc = FoamApp.listDocuments().get(name)
    if doc is None:
        return
    attach_view_providers(doc)
    if opened_document_wanted(has_scene=so.scene_of(doc) is not None,
                              auto_scene_on_open=bool(_pref("AutoSceneOnOpen")),
                              temporary=bool(getattr(doc, "Temporary", False)),
                              has_gui=_gui_document(doc) is not None):
        _populate(doc, empty=False)


#: BUG-4721: the scene providers have no ``attach``. Given a Python provider with one, the core calls it and then
#: touches the object's Label (ViewProviderFeaturePythonImp::attach). That touch skips onBeforeChange, so
#: DocumentObject::onChanged re-books the Label from a stale old label: "Key light" was booked twice, and once the
#: light was deleted the name stayed taken (the next rig's lights came out "Key light001"). Every method here takes
#: the view object as an argument, and SceneItemViewProvider is handed its object in __init__ (or, restored from a
#: file, by attach_item_view_providers).


class SceneViewProvider:  # pragma: no cover - GUI
    """The Scene object's tree entry: its own folder icon (PLAN-028 PI, SC15); double click / Edit / menu open Scene Settings."""

    def __init__(self, view_object=None):
        if view_object is not None:
            view_object.Proxy = self

    def getIcon(self):  # noqa: N802 - FoamCAD API
        from ..icon_map import icon_path

        return icon_path("scenefolder")

    def _open(self, view_object):
        from PySide import QtCore

        doc = view_object.Object.Document

        def show():
            import FoamApp
            import FoamGui

            from .panels import open_scene_settings

            if FoamApp.ActiveDocument is not doc:
                FoamApp.setActiveDocument(doc.Name)
            gui = FoamGui.getDocument(doc.Name)
            if gui is not None and gui.getInEdit() is not None:
                gui.resetEdit()
            open_scene_settings(doc)

        QtCore.QTimer.singleShot(0, show)
        return True

    def doubleClicked(self, view_object):  # noqa: N802
        return self._open(view_object)

    def setEdit(self, view_object, mode=0):  # noqa: N802
        return self._open(view_object) if mode == 0 else False

    def unsetEdit(self, view_object, mode=0):  # noqa: N802
        return True

    def setupContextMenu(self, view_object, menu):  # noqa: N802
        from ..i18n import tr
        from ..icon_map import icon_path
        from PySide import QtGui

        action = menu.addAction(QtGui.QIcon(icon_path("scenesettings")), tr(MENU_TEXT))
        action.setObjectName("FoamCADSceneDisplayEffects")
        action.triggered.connect(lambda: self._open(view_object))

    def onDelete(self, view_object, subelements):  # noqa: N802
        from . import schedule

        schedule(view_object.Object.Document)
        return True

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        return None

    dumps, loads = __getstate__, __setstate__


#: BUG-4581: the objectName of the light row's own "Edit light…" entry (the light menu keeps it)
LIGHT_EDIT_ACTION = "FoamCADLightEdit"


class SceneItemViewProvider:
    """BUG-4580: a light's or dynamic grid's tree entry. It draws nothing of its own (``rig`` and ``grid_view`` do),
    so the stock provider had no display mode and the tree's eye read its empty mode switch: always crossed out and
    greyed, whatever the light or grid did. The eye now shows the object's own Visibility (light on, grid shown)."""

    def __init__(self, view_object=None):
        if view_object is not None:
            self.Object = view_object.Object
            view_object.Proxy = self

    def isShow(self):  # noqa: N802 - FoamCAD API
        # a provider restored from a file knows its object once attach_item_view_providers has run (BUG-4721)
        return bool(getattr(getattr(self, "Object", None), "Visibility", True))

    def setupContextMenu(self, view_object, menu):  # noqa: N802  # pragma: no cover - GUI
        if m.scene_type(view_object.Object) != m.TYPE_LIGHT:
            return
        from PySide import QtGui

        from ..i18n import tr
        from ..icon_map import icon_path

        light = view_object.Object
        action = menu.addAction(QtGui.QIcon(icon_path("scenelight")), tr("Edit light…"))
        action.setObjectName(LIGHT_EDIT_ACTION)

        def edit():
            from .panels import open_light_panel

            open_light_panel(light.Document, light)

        action.triggered.connect(edit)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        return None

    dumps, loads = __getstate__, __setstate__


def may_be_scene_item(type_id: str, name: str) -> bool:
    """A newly created object that may be a light or a dynamic grid (their type mark comes after addObject)."""
    return type_id == "App::FeaturePython" and str(name).startswith((m.LIGHT_OBJECT, m.GRID_OBJECT))


def _knows_object(proxy) -> bool:
    return isinstance(proxy, SceneItemViewProvider) and getattr(proxy, "Object", None) is not None


def attach_item_view_providers(doc) -> int:
    """Give `doc`'s lights and dynamic grids the SceneItemViewProvider (BUG-4580; kept off the modified flag).
    Returns how many were attached."""
    from foamcad.scene import objects as so

    views = [view for view in (getattr(obj, "ViewObject", None) for obj in (*so.lights_of(doc), *so.grids_of(doc)))
             if view is not None and not _knows_object(getattr(view, "Proxy", None))]
    if not views:
        return 0
    gui = _gui_document(doc)
    was = bool(getattr(gui, "Modified", False)) if gui is not None else None
    attached = 0
    for view in views:
        try:
            proxy = getattr(view, "Proxy", None)
            if isinstance(proxy, SceneItemViewProvider):  # restored from a file: hand it its object (BUG-4721)
                proxy.Object = view.Object
            else:
                SceneItemViewProvider(view)
            attached += 1
            view.signalChangeIcon()  # the tree re-reads the row's eye (testStatus)
        except Exception as exc:  # noqa: BLE001 - the tree entry is a convenience
            import FoamApp

            FoamApp.Console.PrintLog(f"[FoamCAD] scene item view provider: {exc}\n")
    if gui is not None and was is not None and bool(gui.Modified) != was:
        gui.Modified = was
    return attached


def attach_view_providers(doc) -> None:  # pragma: no cover - GUI
    """Give `doc`'s Scene object the SceneViewProvider, its lights and grids theirs (kept off the modified flag)."""
    from foamcad.scene import objects as so

    attach_item_view_providers(doc)  # BUG-4580
    scene = so.scene_of(doc)
    view = getattr(scene, "ViewObject", None) if scene is not None else None
    if view is None or isinstance(getattr(view, "Proxy", None), SceneViewProvider):
        return
    gui = _gui_document(doc)
    was = bool(getattr(gui, "Modified", False)) if gui is not None else None
    try:
        SceneViewProvider(view)
        view.signalChangeIcon()  # PLAN-028 PI (SC15): the tree drew the item before the provider came
    except Exception as exc:  # noqa: BLE001 - the tree entry is a convenience
        import FoamApp

        FoamApp.Console.PrintLog(f"[FoamCAD] scene view provider: {exc}\n")
    if gui is not None and was is not None and bool(gui.Modified) != was:
        gui.Modified = was


def scale_font(widget) -> None:  # pragma: no cover - GUI
    """PF08: `widget`'s font at FontScale times the application font."""
    from PySide import QtWidgets

    scale = font_scale(_pref("FontScale"))
    if abs(scale - 1.0) < 1e-6:
        return
    font = widget.font()
    base = QtWidgets.QApplication.font().pointSizeF()
    if base > 0:
        font.setPointSizeF(base * scale)
        widget.setFont(font)


def warn_display_tools() -> str | None:  # pragma: no cover - GUI
    """OT02 / PF24: warn once when the older Display Tools add-on is installed; the folder found, or None."""
    import os

    import FoamApp

    group = FoamApp.ParamGet(m.PREFERENCES_PATH)
    if not group.GetBool(m.WARN_ADDON_KEY, True):
        return None
    roots = [os.path.join(FoamApp.getUserAppDataDir(), "Mod")]
    try:
        roots.append(os.path.join(FoamApp.getHomePath(), "Mod"))
    except Exception:  # noqa: BLE001
        pass
    for root in roots:
        for name in DISPLAY_TOOLS_FOLDERS:
            path = os.path.join(root, name)
            if os.path.isdir(path):
                FoamApp.Console.PrintWarning(DISPLAY_TOOLS_WARNING.format(path=path))
                group.SetBool(m.WARN_ADDON_KEY, False)
                return path
    return None


def import_reference_settings() -> dict:  # pragma: no cover - GUI
    """PF29: copy the reference add-on's stored settings into FoamCAD's Scene preferences, once."""
    import FoamApp

    ours = FoamApp.ParamGet(m.PREFERENCES_PATH)
    if ours.GetBool(IMPORTED_KEY, False):
        return {}
    theirs = FoamApp.ParamGet(REFERENCE_PATH)
    stored = set()
    for reader in ("GetBools", "GetInts", "GetFloats", "GetStrings"):
        try:
            stored.update(getattr(theirs, reader)())
        except Exception:  # noqa: BLE001
            pass

    def read(key):
        if key not in stored:
            return None
        for getter in ("GetBool", "GetFloat", "GetInt", "GetString"):
            try:
                if key in getattr(theirs, getter + "s")():
                    return getattr(theirs, getter)(key)
            except Exception:  # noqa: BLE001
                continue
        return None

    values = reference_values(read) if stored else {}
    for key, value in values.items():
        try:
            setter = ("SetBool" if isinstance(value, bool) else "SetFloat" if isinstance(value, float)
                      else "SetInt" if isinstance(value, int) else "SetString")
            getattr(ours, setter)(key, value)
        except Exception:  # noqa: BLE001 - one bad value does not stop the rest
            continue
    ours.SetBool(IMPORTED_KEY, True)
    return values


def attach_named(name: str) -> None:
    """`attach_view_providers` for the document called `name`, if it is still open (BUG-4229: a zero-delay attach
    kept the document proxy, and a document closed before the timer raised ReferenceError into a crash report)."""
    import FoamApp

    doc = FoamApp.listDocuments().get(name)
    if doc is not None:
        attach_view_providers(doc)


def may_be_scene(type_id: str, name: str) -> bool:
    """A newly created object that may be the Scene. Its type mark is set after addObject returns, so the
    created-object slot cannot ask `m.scene_type` yet; the deferred attach checks the mark (PLAN-028 PI, SC15)."""
    return type_id == "App::DocumentObjectGroupPython" and str(name).startswith(m.SCENE_OBJECT)


class _Observer:  # pragma: no cover - GUI
    def slotCreatedDocument(self, doc):  # noqa: N802 - FoamCAD API
        from PySide import QtCore

        name = doc.Name
        _CREATED[name] = ""
        QtCore.QTimer.singleShot(0, lambda: _new_document(name))

    def slotOpenTransaction(self, doc, _label):  # noqa: N802
        from ..untouched import transaction_opened

        transaction_opened(doc.Name)  # BUG-5113

    def slotCreatedObject(self, obj):  # noqa: N802
        type_id, name = getattr(obj, "TypeId", ""), getattr(obj, "Name", "")
        if may_be_scene(type_id, name) or may_be_scene_item(type_id, name):  # BUG-4580: lights and grids too
            from PySide import QtCore

            name = obj.Document.Name  # BUG-4229: by the timer the document may be closed (a preview copy)
            QtCore.QTimer.singleShot(0, lambda: attach_named(name))


def install() -> None:  # pragma: no cover - GUI
    """One document observer for AutoScene and the Scene tree entry; the one-time imports and warning."""
    if _STATE["observer"] is not None:
        return
    import FoamApp

    _STATE["observer"] = _Observer()
    FoamApp.addDocumentObserver(_STATE["observer"])
    for step in (import_reference_settings, warn_display_tools):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - start-up must not fail on a convenience
            FoamApp.Console.PrintLog(f"[FoamCAD] scene start-up: {exc}\n")
    for doc in FoamApp.listDocuments().values():
        attach_view_providers(doc)
