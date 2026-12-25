# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2813: the sketch grid from the ribbon (Sketch > Grid menu).

Show Grid, Auto Spacing and Grid Spacing set the sketch's own view properties
(``ShowGrid``, ``GridAuto``, ``GridSize``) through ``CAD.DISPLAY.SET``, so each
change is one undo step and an agent sets the same properties the same way.
Snap to Grid is the Sketcher snap preference (one switch for every sketch, as
the stock Snap menu has it): a preference, not a model change, so it records no
undo step and has no facade route.
"""

from __future__ import annotations

import FoamApp

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: The Sketcher snap preferences (read live by the sketch snap manager).
SNAP_GROUP = "User parameter:BaseApp/Preferences/Mod/Sketcher/Snap"


def _sketch():
    """The sketch in edit, else None."""
    try:
        from .sketch_fillet import sketch_in_edit
    except ImportError:  # pragma: no cover - flat import path
        from sketch_fillet import sketch_in_edit  # type: ignore[no-redef]
    return sketch_in_edit()


def _view_value(name, default):
    sketch = _sketch()
    view = getattr(sketch, "ViewObject", None)
    return getattr(view, name, default) if view is not None else default


def grid_params(sketch, **properties) -> dict:
    """The ``CAD.DISPLAY.SET`` parameters that set ``properties`` on ``sketch``'s view."""
    return {"objects": [sketch.Name], "properties": dict(properties)}


def spacing_params(sketch, values) -> dict:
    """``CAD.DISPLAY.SET`` parameters for the Grid Spacing form; ValueError when the spacing is not positive."""
    spacing = float(values["spacing"])  # a length field's Quantity is mm
    if spacing <= 0:
        raise ValueError(tr("the grid spacing must be more than 0 mm"))
    from foamcad.facade import Quantity  # noqa: PLC0415 - contract A.3: a length carries its unit

    return grid_params(sketch, GridSize=Quantity(spacing, "mm"), GridAuto=bool(values["auto"]))


def snap_to_grid_on() -> bool:
    """Whether the Sketcher snaps to the grid (FoamCAD seeds it on, see support/defaults.py)."""
    return bool(FoamApp.ParamGet(SNAP_GROUP).GetBool("SnapToGrid", False))


def _invoke(command_id, **params):
    try:
        from .commands import invoke
    except ImportError:  # pragma: no cover - flat import path
        from commands import invoke  # type: ignore[no-redef]
    return invoke(command_id, **params)


class _SketchGridCommand(_FoamCADCommand):
    operation_id = "CAD.DISPLAY.SET"

    def GetResources(self):  # noqa: N802 - FoamCAD API
        resources = super().GetResources()
        resources["CmdType"] = "ForEdit"
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - FoamCAD GUI state
        return _sketch() is not None and super().IsActive()


class _GridToggle(_SketchGridCommand):
    prop = ""

    def is_checked(self):
        return bool(_view_value(self.prop, False))

    def Activated(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - GUI
        sketch = _sketch()
        if sketch is not None:
            _invoke("CAD.DISPLAY.SET", **grid_params(sketch, **{self.prop: not self.is_checked()}))


class SketchGridShow(_GridToggle):
    prop = "ShowGrid"
    menu_text = "Show Grid"
    tool_tip = "Show or hide the grid of the sketch being edited; one undo step"
    icon_key = "bimgrid"


class SketchGridAuto(_GridToggle):
    prop = "GridAuto"
    menu_text = "Auto Spacing"
    tool_tip = ("Let the grid spacing follow the zoom (multiples of the set spacing), or keep the set "
                "spacing at every zoom; one undo step")
    icon_key = "dfscale"


class SketchGridSpacing(_SketchGridCommand):
    menu_text = "Grid Spacing..."
    tool_tip = "Type the grid spacing of the sketch being edited and whether it follows the zoom; Enter applies"
    icon_key = "dfdim"

    def Activated(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - GUI
        from types import SimpleNamespace

        from .options_host import OptionField, show_options

        sketch = _sketch()
        if sketch is None:
            return
        view = sketch.ViewObject
        fields = (
            OptionField("spacing", "Spacing", "length", float(getattr(view.GridSize, "Value", view.GridSize)),
                        minimum=0.0, axis="X", remember=False,  # 0 reaches apply, which refuses it with a reason
                        help="Distance between grid lines, mm. With Auto spacing on, the grid shows multiples "
                             "of it that suit the zoom."),
            OptionField("auto", "Auto spacing", "bool", bool(view.GridAuto), remember=False,
                        help="Grid lines follow the zoom (multiples of the spacing); off keeps the spacing."),
        )

        def apply(values):
            try:
                params = spacing_params(sketch, values)
            except ValueError as exc:
                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                       message=str(exc), artifacts=())
            return _invoke("CAD.DISPLAY.SET", **params)

        show_options("SketchGridSpacing", "Grid Spacing", fields, apply, allow_edit=True,
                     instructions=tr("Type the grid spacing, press Enter. Esc cancels."),
                     prompt=tr("Type the grid spacing, press Enter. Esc cancels."))


class SketchSnapToGrid(_SketchGridCommand):
    """The Sketcher's snap-to-grid preference: a setting, so no facade operation and no undo step."""

    operation_id = ""
    menu_text = "Snap to Grid"
    tool_tip = "Let sketch points snap to the grid when the cursor is near a grid line or crossing"
    icon_key = "dfsnapgrid"

    def IsActive(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - FoamCAD GUI state
        return _sketch() is not None

    def is_checked(self):
        return snap_to_grid_on()

    def Activated(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - GUI
        from .statusbar import user_message

        turn_on = not snap_to_grid_on()
        FoamApp.ParamGet(SNAP_GROUP).SetBool("SnapToGrid", turn_on)
        user_message(tr("[FoamCAD] Snap to Grid: on\n") if turn_on else tr("[FoamCAD] Snap to Grid: off\n"))


COMMANDS = {"FoamCAD_SketchGridShow": SketchGridShow, "FoamCAD_SketchGridAuto": SketchGridAuto,
            "FoamCAD_SketchGridSpacing": SketchGridSpacing, "FoamCAD_SketchSnapToGrid": SketchSnapToGrid}
