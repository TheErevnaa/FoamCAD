# SPDX-License-Identifier: LGPL-2.1-or-later
"""Commands of the FoamMesh hand-off panels (F14 pairs, F24 CFD data; 2026-12-06).

``_FoamMeshCommand`` is the shared gate: a command whose facade operations are not registered yet (lanes A and B
land in parallel) is disabled, and the ribbon's disabled tooltip says which operation is missing
(``unavailable_reason``). Discovered by ``Gui.commands.discover_family_commands``.
"""

from __future__ import annotations

import FoamApp

try:
    from . import foammesh_model as model
    from .commands import _FoamCADCommand
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import foammesh_model as model  # type: ignore[no-redef]
    from commands import _FoamCADCommand  # type: ignore[no-redef]
    from i18n import tr  # type: ignore[no-redef]


def missing_operation(needs) -> str:
    """Why a command needing ``needs`` cannot run now, translated; "" when it can."""
    doc = FoamApp.ActiveDocument
    if doc is None:
        return tr("open a document first")
    registry = getattr(FoamApp, "__foamcad_capabilities__", None)
    facade = None
    try:
        from .commands import session_if_ready  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from commands import session_if_ready  # type: ignore[no-redef]  # noqa: PLC0415
    try:
        facade = session_if_ready(doc)
    except Exception:  # noqa: BLE001 - no session yet: the matrix still answers
        facade = None
    for operation_id in needs:
        if (registry is None or operation_id not in registry
                or (facade is not None and not model.registered(facade, operation_id))):
            return tr("{op} is not available in this build yet: its operation is not registered").format(
                op=operation_id)
    return ""


class _FoamMeshCommand(_FoamCADCommand):
    """A command that needs every operation in ``needs`` registered."""

    needs: tuple = ()

    def IsActive(self):
        return FoamApp.ActiveDocument is not None and not missing_operation(self.needs)

    def unavailable_reason(self):
        return missing_operation(self.needs)


class PairsPanel(_FoamMeshCommand):
    operation_id = "SEM.INTERFACE.CREATE"
    icon_key = "pairspanel"
    menu_text = "Pairs Panel"
    tool_tip = ("Show every interface pair: kind, both sides, transform, tolerance and check state. Failed or "
                "stale pairs stop Publish to FoamMesh; fix them here.")

    def Activated(self):  # pragma: no cover - requires a GUI session
        try:
            from .panel_pairs import show_pairs_panel  # noqa: PLC0415
        except ImportError:  # pragma: no cover
            from panel_pairs import show_pairs_panel  # type: ignore[no-redef]  # noqa: PLC0415
        show_pairs_panel()


class CfdDataPanel(_FoamMeshCommand):
    operation_id = "PUB.FOAMMESH_MEASURE"   # model.MEASURE, spelled out for the command audit
    needs = (model.MEASURE,)
    icon_key = "cfddata"
    menu_text = "CFD Data"
    tool_tip = ("Show the CAD data FoamMesh receives: rotating parts, domain, surfaces, regions and datums, "
                "measured from the model. Select a row to see it in the 3D view.")

    def Activated(self):  # pragma: no cover - requires a GUI session
        try:
            from .panel_cfd_data import show_cfd_data_panel  # noqa: PLC0415
        except ImportError:  # pragma: no cover
            from panel_cfd_data import show_cfd_data_panel  # type: ignore[no-redef]  # noqa: PLC0415
        show_cfd_data_panel()


COMMANDS: dict[str, type] = {
    "FoamCAD_PairsPanel": PairsPanel,
    "FoamCAD_CfdDataPanel": CfdDataPanel,
}
