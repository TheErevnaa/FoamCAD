# SPDX-License-Identifier: LGPL-2.1-or-later
"""Display > Scene (PLAN-028 SR-1): Scene Settings and the Lights menu.

Scene Settings opens the options panel of the document's scene (CAD.SCENE.SET). Lights opens the panel of the
selected light, or adds a Sun when the document has none yet; its menu adds a Sun, a Spot or a Point light
(CAD.SCENE.LIGHT.ADD) or a Three-point / Studio / Sun rig placed for the current view (CAD.SCENE.RIG). A new light is
placed round the model's cached box (Gui/scene_fx/scene_box.py, measured off the GUI thread), so adding one never
walks the model on the GUI thread; when the box is not known yet the add waits for the worker to hand it back.
Every command is one facade operation, so one undo step.
"""

from __future__ import annotations

import FoamApp
import FoamGui

from foamcad.scene import model as m

try:
    from .icon_map import icon_path
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from icon_map import icon_path  # type: ignore[no-redef]
try:
    from .statusbar import user_message, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_message, user_warning  # type: ignore[no-redef]
try:
    from Gui.commands import _FoamCADCommand, invoke
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand, invoke  # type: ignore[no-redef]
try:
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
try:
    from . import scene_fx
    from .scene_fx import panels, scene_box as bounds
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import scene_fx  # type: ignore[no-redef]
    from scene_fx import panels, scene_box as bounds  # type: ignore[no-redef]


def _view():
    gui_doc = FoamGui.ActiveDocument
    view = getattr(gui_doc, "ActiveView", None) if gui_doc is not None else None
    return view if view is not None and hasattr(view, "getSceneGraph") else None


def _report(result, done) -> None:
    if getattr(result, "succeeded", False):
        user_message(tr("[FoamCAD] {done}\n").format(done=tr(done)))
    else:
        user_warning(tr("[FoamCAD] {why}\n").format(
            why=kernel_words(getattr(result, "message", "")) or tr("Not changed.")))


def _select_new(doc, before):
    """`then` of an add: select the light the operation made, so its gizmo and card show at once."""
    def then(result):
        if not getattr(result, "succeeded", False):
            _report(result, "")
            return
        scene_fx.sync_now(doc)
        made = [o.Name for o in scene_fx.lights_of(doc) if o.Name not in before]
        if made:
            scene_fx.select(doc, made[-1])
    return then


def add_light(kind: str, label: str | None = None) -> None:
    """CAD.SCENE.LIGHT.ADD of `kind` round the cached model box; selects the new light."""
    doc = FoamApp.ActiveDocument
    if doc is None:
        return
    before = {o.Name for o in scene_fx.lights_of(doc)}
    params = {"kind": kind, "show_manipulator": bool(scene_fx.preference("ShowGizmos"))}
    if label:
        params["label"] = label

    def place(box):
        if FoamApp.ActiveDocument is not doc:
            return  # the user moved to another document while the model was measured
        if box:
            params["scene_box"] = [float(v) for v in box]
        invoke(m.OP_LIGHT_ADD, then=_select_new(doc, before), **params)

    if not bounds.measured(doc):
        user_message(tr("[FoamCAD] Measuring the model to place the light…\n"))
    bounds.when_measured(doc, place)


def add_rig(rig: str) -> None:
    """CAD.SCENE.RIG for the active view's direction (the rig is directional only: no model measure)."""
    doc = FoamApp.ActiveDocument
    view = _view()
    if doc is None:
        return
    params = {"rig": rig}
    if view is not None:
        read = panels.view_read(view)
        params.update(view_direction=read["view_direction"], view_up=read["view_up"])
    invoke(m.OP_RIG, then=lambda result: _report(result, f"{rig} lights replace the scene's lights."), **params)


class _SceneCommand(_FoamCADCommand):
    icon_key = "scenelight"

    def GetResources(self):  # noqa: N802 - FoamCAD API
        resources = super().GetResources()
        resources["Pixmap"] = icon_path(self.icon_key)
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return super().IsActive() and _view() is not None


class SceneSettings(_SceneCommand):
    operation_id = "CAD.SCENE.SET"
    menu_text = "Scene Settings"
    tool_tip = ("Shadows, shadow catcher, ambient occlusion and turntable speed of this document's 3D view; "
                "saved with the file")
    icon_key = "scenesettings"

    def Activated(self):  # noqa: N802 - FoamCAD API
        panels.open_scene_settings(FoamApp.ActiveDocument)


class SceneLights(_SceneCommand):
    operation_id = "CAD.SCENE.LIGHT.SET"
    menu_text = "Lights"
    tool_tip = ("Options of the selected scene light; with no light in the document, adds a Sun. "
                "The menu adds a Sun, Spot or Point light, or a three-point or studio rig")

    def Activated(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        light = scene_fx.selected_light(doc)
        if light is None:
            lights = scene_fx.lights_of(doc)
            if not lights:
                add_light(m.KIND_DIRECTIONAL, "Sun")
                return
            light = lights[0]
            scene_fx.select(doc, light.Name)
        panels.open_light_panel(doc, light)


class AddSunLight(_SceneCommand):
    operation_id = "CAD.SCENE.LIGHT.ADD"
    menu_text = "Sun"
    tool_tip = "Add a directional light, like the sun: parallel rays from a compass direction and height"
    icon_key = "scenesun"

    def Activated(self):  # noqa: N802 - FoamCAD API
        add_light(m.KIND_DIRECTIONAL, "Sun")


class AddSpotLight(_SceneCommand):
    operation_id = "CAD.SCENE.LIGHT.ADD"
    menu_text = "Spot"
    tool_tip = ("Add a spot light: a cone from a point aimed at a target; drag its handles to aim it. It casts no "
                "shadow until Casts shadows is ticked in its card")  # M7 D-B067-7
    icon_key = "scenespot"

    def Activated(self):  # noqa: N802 - FoamCAD API
        add_light(m.KIND_SPOT)  # M7 D-B067-6: "Spot light", as CAD.SCENE.LIGHT.ADD names it


class AddPointLight(_SceneCommand):
    operation_id = "CAD.SCENE.LIGHT.ADD"
    menu_text = "Point"
    tool_tip = "Add a point light: shines every way from one point; drag it to move it"
    icon_key = "scenepoint"

    def Activated(self):  # noqa: N802 - FoamCAD API
        add_light(m.KIND_POINT)  # M7 D-B067-6: "Point light", as CAD.SCENE.LIGHT.ADD names it


class RigThreePoint(_SceneCommand):
    operation_id = "CAD.SCENE.RIG"
    menu_text = "Three-point rig"
    tool_tip = "Replace the scene's lights with key, fill and back lights placed for the current view"
    icon_key = "scenerig"

    def Activated(self):  # noqa: N802 - FoamCAD API
        add_rig(m.RIG_THREE_POINT)


class RigStudio(_SceneCommand):
    operation_id = "CAD.SCENE.RIG"
    menu_text = "Studio rig"
    tool_tip = "Replace the scene's lights with an even studio set round the model, placed for the current view"
    icon_key = "scenestudio"

    def Activated(self):  # noqa: N802 - FoamCAD API
        add_rig(m.RIG_STUDIO)


class RigSun(_SceneCommand):
    operation_id = "CAD.SCENE.RIG"
    menu_text = "Sun rig"
    tool_tip = "Replace the scene's lights with a warm sun for the current view: from the side and above, casting shadows"
    icon_key = "scenesunrig"

    def Activated(self):  # noqa: N802 - FoamCAD API
        add_rig(m.RIG_SUN)


COMMANDS = {
    "FoamCAD_SceneSettings": SceneSettings,
    "FoamCAD_SceneLights": SceneLights,
    "FoamCAD_AddSunLight": AddSunLight,
    "FoamCAD_AddSpotLight": AddSpotLight,
    "FoamCAD_AddPointLight": AddPointLight,
    "FoamCAD_RigThreePoint": RigThreePoint,
    "FoamCAD_RigStudio": RigStudio,
    "FoamCAD_RigSun": RigSun,
}
