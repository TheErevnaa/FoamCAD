# SPDX-License-Identifier: LGPL-2.1-or-later
"""P2.1 / IO-1: the Import DXF command (Sketch tab New Sketch menu and File tab Import group).

The panel is ``dxf_import_dialog``; the work is ``SKETCH.IMPORT.DXF`` through the facade.
"""

from __future__ import annotations

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


class ImportDxf(_FoamCADCommand):
    operation_id = "SKETCH.IMPORT.DXF"
    menu_text = "Import DXF..."
    tool_tip = ("Import a DXF drawing (or a DWG through a configured converter) into a sketch on a plane or "
                "face; closed outlines become regions you can extrude in the same step")
    icon_key = "importdxf"

    def Activated(self):  # pragma: no cover - GUI
        try:
            from . import dxf_import_dialog
        except ImportError:
            import dxf_import_dialog  # type: ignore[no-redef]
        dxf_import_dialog.open_dialog()


class ExportDxf(_FoamCADCommand):
    """IO-2: SKETCH.EXPORT.DXF for the sketch in edit or selected."""

    operation_id = "SKETCH.EXPORT.DXF"
    menu_text = "Export DXF..."
    tool_tip = ("Write the sketch in edit (or the selected sketch) to a DXF drawing: choose the file, unit, "
                "construction geometry handling and DXF release")
    icon_key = "export"

    def IsActive(self):  # pragma: no cover - FoamCAD GUI state
        # BUG-2845: off without a sketch in edit or selected; BUG-1572's explanation stays reachable as the
        # ribbon's disabled reason (`unavailable_reason`) instead of a click that only refuses.
        return not self.unavailable_reason() and super().IsActive()

    def unavailable_reason(self):
        """Why Export DXF cannot run now, or "" when a sketch is in edit or selected."""
        from .commands_sketch import target_sketch

        try:
            sketch = target_sketch()
        except Exception:  # noqa: BLE001 - no document or view: nothing to export
            sketch = None
        return "" if sketch is not None else tr("select a sketch, or open one for editing, first")

    def Activated(self):  # pragma: no cover - GUI
        from .commands_sketch import target_sketch

        sketch = target_sketch()
        if sketch is None:
            from .statusbar import user_error

            user_error(tr("[FoamCAD] Export DXF: select a sketch first\n"))
            return
        from . import dxf_export_dialog

        dxf_export_dialog.open_dialog(sketch)


COMMANDS = {"FoamCAD_ImportDxf": ImportDxf, "FoamCAD_ExportDxf": ExportDxf}
