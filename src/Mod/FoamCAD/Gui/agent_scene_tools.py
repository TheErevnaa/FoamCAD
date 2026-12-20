# SPDX-License-Identifier: LGPL-2.1-or-later
"""The GUI end of the PLAN-028 MCP tools that act on the GUI only (`foamcad.agent.tool_hooks`, ``ctx.gui``).

Each function is called on the GUI thread as ``function(document, args)`` by the session's GUI bridge
(`Gui/agent_session.py`) and runs the code the GUI's own control runs:

- `range_preview` / `_status` / `_stop`: the Parameters panel's range preview (`param_sliders.RangePreview` with
  the panel's `_SliderOwner`), Esc's stop;
- `scene_preferences`: the Scene rows of the FoamCAD preferences page (`preferences_page.SETTINGS`, the default
  scene with `store_scene_value`, its Use the current scene / Factory defaults buttons);
- `scene_gui`: Turntable (live) (`turntable_live.toggle`'s start / stop), selecting a light
  (`scene_fx.select`, which shows its gizmo and light card) and the light card's Pin button.

Nothing here changes the model: a light, grid or scene setting is a CAD.SCENE.* command on the MCP side.
"""
from __future__ import annotations

from typing import Any

import FoamApp

try:  # pragma: no cover - depends on which import path FoamCAD used
    from . import panel_param, param_sliders, preferences_page
    from .scene_fx import light_card, turntable_live
    from . import scene_fx
    from .view_tools import _view
except ImportError:  # pragma: no cover
    import panel_param  # type: ignore[no-redef]
    import param_sliders  # type: ignore[no-redef]
    import preferences_page  # type: ignore[no-redef]
    import scene_fx  # type: ignore[no-redef]
    from scene_fx import light_card, turntable_live  # type: ignore[no-redef]
    from view_tools import _view  # type: ignore[no-redef]

from foamcad.agent.errors import CadApiError, ErrorCode
from foamcad.scene import model as m
from foamcad.scene import objects as so

_RUN: list = [None]  # the range preview this bridge started last


def _activate(document: Any) -> None:
    """The panels act on the active document; the bridge's caller puts the user's one back afterwards."""
    if FoamApp.ActiveDocument is None or FoamApp.ActiveDocument.Name != document.Name:
        FoamApp.setActiveDocument(document.Name)


# ---------------------------------------------------------------------------------- range preview (PS-1)


class _Recorder:  # pragma: no cover - GUI
    """The panel's slider owner, keeping the status lines the preview writes (the reply names the last one)."""

    def __init__(self, owner: Any) -> None:
        self.owner, self.lines = owner, []

    def status(self, text: str) -> None:
        self.lines.append(str(text))
        self.owner.status(text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.owner, name)


def _preview_state() -> dict:
    run = _RUN[0]
    if run is None:
        return {"running": False, "done": True, "frames": 0, "index": 0, "saved": [], "status": ""}
    lines = getattr(run.owner, "lines", [])
    return {"running": not run.done, "done": bool(run.done), "frames": len(run.frames), "index": run.index,
            "saved": list(run.saved), "status": lines[-1] if lines else ""}


def range_preview(document: Any, args: dict) -> dict:  # pragma: no cover - GUI
    """Preview all / a row's play button: `RangePreview` over the named parameters, through the preview lane."""
    _activate(document)
    running = _RUN[0]
    if running is not None and not running.done:
        raise CadApiError(ErrorCode.INVALID_INPUT, "a range preview is running; preview_stop it first")
    dock = panel_param.show_parameters_panel()
    wanted = list(args["parameters"])
    by_name = {row.get("export_name"): row for row in panel_param.parameter_rows()}
    rows = [by_name[name] for name in wanted if name in by_name]
    run = param_sliders.RangePreview(rows, int(args["steps"]), _Recorder(panel_param._SliderOwner(dock)),
                                     args.get("directory"))
    dock._foamcad_range_preview = run
    _RUN[0] = run
    run.start()
    return _preview_state()


def range_preview_status(document: Any, args: dict) -> dict:  # pragma: no cover - GUI
    return _preview_state()


def range_preview_stop(document: Any, args: dict) -> dict:  # pragma: no cover - GUI
    """Esc during a range preview (`param_sliders._EscapeFilter`): stop it; the overlay goes, the model is as it was."""
    run = _RUN[0]
    stopped = run is not None and not run.done
    if stopped:
        run.stop(param_sliders.tr("Range preview stopped"))
    return {**_preview_state(), "stopped": stopped}


# ------------------------------------------------------------------------------------- Scene preferences

#: The Scene rows of the preferences page: key -> (kind, default).
def _gui_rows() -> dict:
    return {key: (kind, default) for group, key, _label, kind, default, _tip in preferences_page.SETTINGS
            if group == "/Scene"}


def _read(group, key: str, kind: Any, default: Any) -> Any:
    if kind is bool:
        return group.GetBool(key, default)
    if kind is int:
        return group.GetInt(key, default)
    if kind is float:
        return group.GetFloat(key, default)
    return group.GetString(key, default)


def _write(group, key: str, kind: Any, value: Any) -> None:
    if kind is bool:
        group.SetBool(key, bool(value))
    elif kind is int:
        group.SetInt(key, int(value))
    elif kind is float:
        group.SetFloat(key, float(value))
    else:
        group.SetString(key, str(value))


def preference_state() -> dict:  # pragma: no cover - GUI
    from foamcad.scene import handlers

    group = FoamApp.ParamGet(preferences_page.ROOT + "/Scene")
    gui = {key: _read(group, key, kind, default) for key, (kind, default) in _gui_rows().items()}
    return {"gui": gui, "default_scene": handlers.preference_defaults()}


def scene_preferences(document: Any, args: dict) -> dict:  # pragma: no cover - GUI
    """get / set the Scene preferences, or fill the default scene from the document (Use the current scene) or
    FoamCAD's factory values (Factory defaults) and save it, as OK on the page does."""
    action = args["action"]
    group = FoamApp.ParamGet(preferences_page.ROOT + "/Scene")
    rows, fields = _gui_rows(), m.fields_by_name(m.SCENE_FIELDS)
    if action == "set":
        for key, value in args["values"].items():
            if key in rows:
                _write(group, key, rows[key][0], value)
            else:
                preferences_page.store_scene_value(group, fields[key], value)
    elif action in ("use_current", "factory"):
        if action == "factory":
            values = m.defaults(m.SCENE_FIELDS)
        else:
            scene = so.scene_of(document)
            if scene is None:
                raise CadApiError(ErrorCode.MISSING_REFERENCE,
                                  f"{document.Name} has no scene settings yet (scene_set makes them)")
            values = so.read_properties(scene, m.SCENE_FIELDS)
        for name, value in values.items():
            preferences_page.store_scene_value(group, fields[name], value)
    if action != "get":
        scene_fx.schedule(document)  # gizmo size / visibility and the light card follow at once
        light_card.refresh()
    return {"action": action, **preference_state()}


# ---------------------------------------------------------------------------------------- GUI-only scene


def _light(document: Any, name: str) -> Any:
    light = so.find_light(document, name)
    if light is None:
        raise CadApiError(ErrorCode.MISSING_REFERENCE, f"{document.Name} has no light named {name!r}")
    return light


def _name_of(obj: Any) -> Any:
    """D-B067-2: an object's Name, None for none or for one whose document was closed (a hidden card keeps it)."""
    try:
        return obj.Name if obj is not None else None
    except (AttributeError, ReferenceError, RuntimeError):
        return None


def _card_state() -> dict:
    card, pinned = light_card._STATE["card"], light_card._STATE["pinned"]
    return {"shown": bool(card is not None and card.isVisible()),
            "light": _name_of(getattr(card, "light", None)) if card is not None else None,
            "pinned": pinned[1] if pinned else None}


def scene_gui(document: Any, args: dict) -> dict:  # pragma: no cover - GUI
    action = args["action"]
    if action in ("turntable_start", "turntable_stop"):
        _gui_document, view = _view(document)
        if action == "turntable_start" and not turntable_live.running():
            turntable_live.toggle(view, document)
        elif action == "turntable_stop" and turntable_live.running():
            turntable_live.toggle(view, document)
    elif action == "select_light":
        scene_fx.select(document, _light(document, args["light"]).Name)
        light_card.refresh()
    elif action in ("card_pin", "card_unpin"):
        if action == "card_pin":
            scene_fx.select(document, _light(document, args["light"]).Name)
            light_card.refresh()
        card = light_card._STATE["card"]
        if card is None or not card.isVisible():
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              "the floating light card is not shown (preference FloatingLightCard off, or no "
                              "light selected)")
        card.pin.setChecked(action == "card_pin")  # the Pin button's own toggled handler
        light_card.refresh()
    return {"action": action, "turntable": {"running": turntable_live.running(), "frames": turntable_live.frames(),
                                            "period_s": turntable_live.period_of(document)},
            "light_card": _card_state(), "selected_light": _name_of(scene_fx.selected_light(document))}


__all__ = ["preference_state", "range_preview", "range_preview_status", "range_preview_stop", "scene_gui",
           "scene_preferences"]
