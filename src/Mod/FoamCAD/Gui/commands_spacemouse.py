# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# Ported from ShowRoom (spaceNav_tools.py), LGPL-2.1-or-later; modified for FoamCAD: FoamCAD commands on the
# Display > Orient ribbon with stock SpaceMouse icons, the on state shown through `is_checked`.
"""SpaceMouse switches on the ribbon (PLAN-028 PC: SM01-SM04): lock rotation, lock translation, lock the horizon,
rotate around the selection. Settings, not model changes: no facade operation and no undo step; the logic is in
`spacemouse_services`. A SpaceMouse button bound to one of them (Customize > Spaceball Buttons) toggles it too.
"""

from __future__ import annotations

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:
    from . import spacemouse_services as services
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import spacemouse_services as services  # type: ignore[no-redef]

NOTE = "\n(Built-in SpaceMouse support only; ignored when the 3Dconnexion driver is in control)"


class _SpaceMouseCommand(_FoamCADCommand):
    operation_id = ""

    def IsActive(self):  # noqa: N802 - FoamCAD API: a setting, no document needed
        return True


class _LockCommand(_SpaceMouseCommand):
    """Checked = the axes are locked."""

    parameter = ""

    def is_checked(self):
        return services.is_locked(self.parameter)

    def Activated(self):  # noqa: N802 - FoamCAD API
        services.toggle(self.parameter)


class SpaceMouseLockRotation(_LockCommand):
    parameter = services.ROTATIONS
    menu_text = "Lock SpaceMouse Rotation"
    tool_tip = "The SpaceMouse only pans and zooms" + NOTE
    icon_key = "spnavlockrot"


class SpaceMouseLockTranslation(_LockCommand):
    parameter = services.TRANSLATIONS
    menu_text = "Lock SpaceMouse Translation"
    tool_tip = "The SpaceMouse only rotates" + NOTE
    icon_key = "spnavlocktrans"


class SpaceMouseLockHorizon(_LockCommand):
    parameter = services.ROLL
    menu_text = "Lock SpaceMouse Horizon"
    tool_tip = "The SpaceMouse does not roll the view: the horizon stays level" + NOTE
    icon_key = "spnavlockhorizon"


class SpaceMouseOrbitSelection(_SpaceMouseCommand):
    """Checked = the SpaceMouse rotates around the selection."""

    menu_text = "Rotate Around Selection"
    tool_tip = ("The SpaceMouse rotates the view around the centre of the selected objects or faces (nothing "
                "selected: as usual); selecting something brings it to the middle of the view and keeps it there "
                "(rotation and zoom only while something is selected). Sets the navigation rotation mode to "
                '"Window center" while on' + NOTE)
    icon_key = "spnavorbitsel"

    def is_checked(self):
        return services.orbit_on()

    def Activated(self):  # noqa: N802 - FoamCAD API
        services.set_orbit(not services.orbit_on())


COMMANDS = {
    "FoamCAD_SpaceMouseLockRotation": SpaceMouseLockRotation,
    "FoamCAD_SpaceMouseLockTranslation": SpaceMouseLockTranslation,
    "FoamCAD_SpaceMouseLockHorizon": SpaceMouseLockHorizon,
    "FoamCAD_SpaceMouseOrbitSelection": SpaceMouseOrbitSelection,
}
