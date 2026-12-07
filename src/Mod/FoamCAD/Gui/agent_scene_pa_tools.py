# SPDX-License-Identifier: LGPL-2.1-or-later
"""The GUI end of the PLAN-028 PA MCP tools (`foamcad.agent.scene_pa_tools`, through ``ctx.gui``).

Each function is called on the GUI thread as ``function(document, args)`` by the session's GUI bridge
(`Gui/agent_session.py`) and runs the code the GUI's own control runs:

- `light_view`: what a light's quick action needs from the live view (camera, looked-at point, the cached model
  box), the same read the scene_light tool uses;
- `light_card`: a double-click on a light's badge or the card's All options (the light panel), the card's Close
  button, and what the card shows.

Nothing here changes the model: a quick action is a CAD.SCENE.LIGHT.SET on the MCP side.
"""
from __future__ import annotations

from typing import Any

try:  # pragma: no cover - depends on which import path FoamCAD used
    from .scene_fx import light_card as _card
    from .view_tools import _scene_read, _view
except ImportError:  # pragma: no cover
    from scene_fx import light_card as _card  # type: ignore[no-redef]
    from view_tools import _scene_read, _view  # type: ignore[no-redef]


def light_view(document: Any, args: dict) -> dict:  # pragma: no cover - GUI
    _gui_document, view = _view(document)
    return _scene_read(document, view, args)


def light_card(document: Any, args: dict) -> dict:  # pragma: no cover - GUI
    return _card.agent_action(document, args)


__all__ = ["light_card", "light_view"]
