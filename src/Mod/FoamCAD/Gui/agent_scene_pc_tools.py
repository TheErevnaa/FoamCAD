# SPDX-License-Identifier: LGPL-2.1-or-later
"""The GUI end of the PLAN-028 parity lane PC MCP tools (`foamcad.agent.scene_pc_tools`, ``ctx.gui``).

Called on the GUI thread as ``function(document, args)`` by the session's GUI bridge, it runs what the GUI's own
control runs: `spacemouse` is the SpaceMouse buttons (`spacemouse_services.toggle` / `set_orbit`) and the
SpaceMouse rows of the preferences page (saved, then applied as the page's OK does).

Nothing here changes the model.
"""
from __future__ import annotations

from typing import Any

import FoamApp

try:  # pragma: no cover - depends on which import path FoamCAD used
    from . import spacemouse_services as sm
except ImportError:  # pragma: no cover
    import spacemouse_services as sm  # type: ignore[no-redef]

#: scene_pc_tools.SPACEMOUSE_KEYS -> the axis lock parameter, or the option preference
_LOCKS = {"lock_rotation": sm.ROTATIONS, "lock_translation": sm.TRANSLATIONS, "lock_horizon": sm.ROLL}
_OPTIONS = {"center_selection": sm.CENTER_PARAM, "lock_pan": sm.LOCK_PAN_PARAM,
            "sketch_no_rotation": sm.SKETCH_PARAM}


def spacemouse(_document: Any, args: dict) -> dict:
    """get / set the SpaceMouse switches, as the buttons and the preferences page set them."""
    for key, value in dict(args.get("values") or {}).items():
        if key in _LOCKS:
            if sm.is_locked(_LOCKS[key]) != value:
                sm.toggle(_LOCKS[key])
        elif key == "orbit_selection":
            if sm.orbit_on() != value:
                sm.set_orbit(value)
        else:
            FoamApp.ParamGet(sm.PREFS).SetBool(_OPTIONS[key], bool(value))
    if args.get("values"):
        sm.apply_all()
    return {"spacemouse": sm.state()}
