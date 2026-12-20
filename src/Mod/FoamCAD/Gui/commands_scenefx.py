# SPDX-License-Identifier: LGPL-2.1-or-later
"""Display › Scene toggles: Shadows, Shadow Catcher, Ambient Occlusion (PLAN-028 A3/A5).

Each is a document setting of the ``FoamCADScene`` object, changed through ``CAD.SCENE.SET`` as one undo
step; turning Shadows on with no light casting adds a Sun in that same step (the operation's warning says so).
The 3D view follows the document (``Gui/scene_fx/rig.py``); the buttons show whether the effect is on for the
active document.
"""

from __future__ import annotations

import FoamApp

from foamcad.scene import fx

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:
    from .icon_map import icon_path
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from icon_map import icon_path  # type: ignore[no-redef]
try:
    from .statusbar import user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_warning  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _invoke(command_id, then=None, **params):
    try:
        from .commands import invoke
    except ImportError:  # pragma: no cover - flat import path
        from commands import invoke  # type: ignore[no-redef]
    return invoke(command_id, then=then, **params)


def _rig():
    try:
        from .scene_fx import rig
    except ImportError:  # pragma: no cover - flat import path
        from scene_fx import rig  # type: ignore[no-redef]
    return rig


def toggle(doc, key: str, then=None) -> dict:
    """Flip the effect ``key`` (a ``fx.TOGGLES`` key) of ``doc`` with one CAD.SCENE.SET; returns its params."""
    settings = fx.read_settings(fx.scene_object(doc))
    params = fx.toggle_params({key: not fx.toggle_state(settings)[key]}, settings)
    if params:
        _invoke(fx.SCENE_SET, then=then, **params)
    return params


class _SceneToggle(_FoamCADCommand):
    key = ""
    menu_text = ""
    tool_tip = ""
    icon_key = "whatsthis"
    operation_id = "CAD.SCENE.SET"  # a literal: the command scrape (test_toolmode) reads source
    needs = "open a document first"

    def GetResources(self):  # noqa: N802 - FoamCAD API
        resources = super().GetResources()
        resources["Pixmap"] = icon_path(self.icon_key)
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def unavailable_reason(self):
        return "" if self.IsActive() else self.needs

    def is_checked(self):
        doc = FoamApp.ActiveDocument
        if doc is None:
            return False
        return fx.toggle_state(fx.read_settings(fx.scene_object(doc)))[self.key]

    def Activated(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        if doc is None:
            return
        key = self.key

        def done(result):
            if result is None:
                return
            try:
                rig = _rig()
                rig.schedule_sync(doc)
                if key == "shadows" and fx.read_settings(fx.scene_object(doc)).shadows:
                    shown = rig.nodes.views_of(doc)
                    reason = rig.shadows.availability(shown[0] if shown else None)
                    if reason:
                        user_warning(tr("[FoamCAD] {reason}\n").format(reason=reason))
            except Exception as exc:  # noqa: BLE001 - the document is set; the view follows on its next sync
                FoamApp.Console.PrintLog(f"[FoamCAD] scene sync: {exc}\n")

        toggle(doc, key, then=done)


class SceneShadows(_SceneToggle):
    key = "shadows"
    menu_text = "Shadows"
    tool_tip = ("Real-time shadows from the sun and spot lights that cast shadows (point lights cannot). "
                "Adds a Sun when no light casts; that Sun stays when Shadows goes off (M7 D-B067-4). Pauses while you orbit. "
                "One undo step")
    icon_key = "sceneshadows"


class SceneShadowCatcher(_SceneToggle):
    key = "shadow_catcher"
    menu_text = "Shadow Catcher"
    tool_tip = ("A soft shadow of the model on an invisible ground at its lowest point; no floor object needed. It works on "
                "its own, also with Shadows off (M7 D-B067-5). One undo step")
    icon_key = "scenecatcher"


class SceneAmbientOcclusion(_SceneToggle):
    key = "ambient_occlusion"
    menu_text = "Ambient Occlusion"
    tool_tip = ("Darkens corners and creases (screen-space ambient occlusion); transparent objects count as "
                "opaque. Pauses while you orbit. One undo step")
    icon_key = "sceneao"


COMMANDS = {
    "FoamCAD_SceneShadows": SceneShadows,
    "FoamCAD_SceneShadowCatcher": SceneShadowCatcher,
    "FoamCAD_SceneAmbientOcclusion": SceneAmbientOcclusion,
}
