# SPDX-License-Identifier: LGPL-2.1-or-later
"""The GUI end of the PLAN-028 PB MCP tools (`foamcad/agent/scene_pb_tools.py`, ``ctx.gui``).

Each function is called on the GUI thread as ``function(document, args)`` by the session's GUI bridge
(`Gui/agent_session.py`) and runs the code the GUI's own control runs:

- `scene_pb_preferences`: the PB rows of the FoamCAD preferences page (`preferences_page._pb_settings`), written
  as OK on the page writes them; the floating property view follows (`pb_floating.apply_prefs`).
- `scene_pb_gui`: the floating property view (`pb_floating`), the Scene Settings panel
  (`panels.open_scene_settings`, its chips) and the one-time import of the reference add-on's settings
  (`pb_scene.import_reference_settings`).
"""
from __future__ import annotations

from typing import Any

import FoamApp

try:  # pragma: no cover - depends on which import path FoamCAD used
    from . import preferences_page
    from .scene_fx import light_card, panels, pb_floating, pb_scene
except ImportError:  # pragma: no cover
    import preferences_page  # type: ignore[no-redef]
    from scene_fx import light_card, panels, pb_floating, pb_scene  # type: ignore[no-redef]

from foamcad.agent.errors import CadApiError, ErrorCode
from foamcad.scene import model as m

_PANEL = [None]  # the Scene Settings dock this bridge opened


def _rows() -> dict:
    return {key: (kind, default) for _group, key, _label, kind, default, _tip in preferences_page._pb_settings()}


def _read(group, key, kind, default):
    if kind is bool:
        return group.GetBool(key, default)
    if kind is int:
        return group.GetInt(key, default)
    if kind is float:
        return group.GetFloat(key, default)
    return group.GetString(key, default)


def _write(group, key, kind, value) -> None:
    if kind is bool:
        group.SetBool(key, bool(value))
    elif kind is int:
        group.SetInt(key, int(value))
    elif kind is float:
        group.SetFloat(key, float(value))
    else:
        group.SetString(key, str(value))


def preference_state() -> dict:  # pragma: no cover - GUI
    group = FoamApp.ParamGet(m.PREFERENCES_PATH)
    rows = _rows()
    values = {key: _read(group, key, kind, default) for key, (kind, default) in rows.items()}
    values["PanelGeometry"] = group.GetString("PanelGeometry", "")
    return {"values": values}


def scene_pb_preferences(document: Any, args: dict) -> dict:  # pragma: no cover - GUI
    action = args["action"]
    group = FoamApp.ParamGet(m.PREFERENCES_PATH)
    rows = _rows()
    if action == "set":
        for key, value in args["values"].items():
            kind = rows[key][0] if key in rows else str
            _write(group, key, kind, value)
    elif action == "factory":
        for key, (kind, default) in rows.items():
            _write(group, key, kind, default)
    if action != "get":
        pb_floating.apply_prefs()
        light_card.refresh()
    return {"action": action, **preference_state()}


def _scene_panel_state(document: Any) -> dict:  # pragma: no cover - GUI
    dock = _PANEL[0]
    try:
        shown = dock is not None and dock.isVisible()
    except RuntimeError:  # deleted
        shown, _PANEL[0] = False, None
    state = {"shown": bool(shown)}
    if shown:
        from PySide import QtWidgets

        state["chips"] = [label.text() for label in dock.findChildren(QtWidgets.QLabel)
                          if label.objectName().startswith("FoamCADSceneChip")]
        state["hidden_fields"] = sorted(k for k, (w, _u) in dock._foamcad_fields.items() if not w.isVisible())
    return state


def scene_pb_gui(document: Any, args: dict) -> dict:  # pragma: no cover - GUI
    action = args["action"]
    out: dict = {"action": action}
    if action in ("floating_on", "floating_off"):
        out["started"] = pb_floating.set_enabled(action == "floating_on")
    elif action == "floating_mode":
        panel = pb_floating._PANEL[0]
        if panel is None:
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION, "the floating property view is off (floating_on)")
        panel.set_mode(args["mode"])
    elif action == "scene_panel_open":
        _PANEL[0] = panels.open_scene_settings(document)
    elif action == "scene_panel_close":
        dock = _PANEL[0]
        if dock is not None:
            close = getattr(dock, "_foamcad_close", None)
            close() if callable(close) else dock.close()
            _PANEL[0] = None
    elif action == "import_reference":
        out["imported"] = pb_scene.import_reference_settings()
    out["floating"] = pb_floating.state()
    out["scene_panel"] = _scene_panel_state(document)
    card = light_card._STATE["card"]
    out["light_card"] = {"shown": bool(card is not None and card.isVisible()),
                         "closed": light_card._STATE["closed"][1] if light_card._STATE["closed"] else None}
    return out


__all__ = ["preference_state", "scene_pb_gui", "scene_pb_preferences"]
