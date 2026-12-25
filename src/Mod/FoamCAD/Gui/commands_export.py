# SPDX-License-Identifier: LGPL-2.1-or-later
"""File > Export: the DOC.EXPORT.* operations from the GUI.

The file dialog picks the path and, through its extension, the format; the
Options dock then offers what that format's handler takes (STEP schema, mesh
deviation, per-patch files, feature edges, selection only). Everything is
written by the facade op through `invoke`, which also writes the receipt
(``<file>.json``) beside the file.
"""

from __future__ import annotations

import os

import FoamApp
import FoamGui

try:
    from .icon_map import icon_path
    from .statusbar import user_error, user_message, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from icon_map import icon_path  # type: ignore[no-redef]
    from statusbar import user_error, user_message, user_warning  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

# (operation, filter name, extensions) in dialog order; mirrors EXPORT_FORMATS.
FORMATS = (  # i18n-ok: file format names
    ("DOC.EXPORT.STEP", "STEP", (".step", ".stp")),
    ("DOC.EXPORT.IGES", "IGES", (".iges", ".igs")),
    ("DOC.EXPORT.BREP", "OpenCASCADE BREP", (".brep", ".brp")),
    ("DOC.EXPORT.STL", "STL, one solid per surface region", (".stl",)),
    ("DOC.EXPORT.OBJ", "OBJ, one group per surface region", (".obj",)),
    ("DOC.EXPORT.3MF", "3MF", (".3mf",)),
    ("DOC.EXPORT.PLY", "PLY", (".ply",)),
    ("DOC.EXPORT.GLTF", "glTF", (".glb", ".gltf")),
    ("PUB.IFC_EXPORT", "IFC building subset", (".ifc",)),
)
MESH_FORMATS = ("DOC.EXPORT.STL", "DOC.EXPORT.OBJ", "DOC.EXPORT.3MF", "DOC.EXPORT.PLY")
#: Units the mesh formats can be written in (R1-B47): label -> scale factor on the millimetre model.
MESH_UNITS = {"mm": 1.0, "cm": 0.1, "m": 0.001, "inch": 1.0 / 25.4}
UP_AXES = ("Z", "Y")
STEP_SCHEMAS = ("AP242", "AP214", "AP203")
#: Units STEP and IGES are written in, converted (BUG-1070): label -> facade `unit`.
EXCHANGE_UNITS = {"mm": "MM", "cm": "CM", "m": "M", "inch": "INCH", "ft": "FT"}
#: Formats that can be written in another coordinate system (BUG-1071).
FRAME_FORMATS = ("DOC.EXPORT.STEP", "DOC.EXPORT.IGES", "DOC.EXPORT.BREP", "DOC.EXPORT.GLTF")
DOCUMENT_FRAME = "Document origin"


def frame_choices(document) -> tuple:
    """The placed objects an export can be written relative to: coordinate systems and datums first."""
    if document is None:
        return ()
    kinds = ("PartDesign::CoordinateSystem", "Part::LocalCoordinateSystem", "App::LocalCoordinateSystem",
             "PartDesign::Plane", "Part::DatumPlane", "App::Part")
    return tuple(o.Name for kind in kinds for o in document.Objects if o.TypeId == kind)


def filters() -> str:
    return ";;".join(f"{name} ({' '.join('*' + e for e in exts)})" for _op, name, exts in FORMATS)


def operation_for(path: str, selected_filter: str = "") -> tuple[str | None, str]:
    """(operation, path) for a chosen file; a missing extension takes the filter's."""
    ext = os.path.splitext(path)[1].lower()
    for op, _name, exts in FORMATS:
        if ext in exts:
            return op, path
    if not ext:
        for op, name, exts in FORMATS:
            if selected_filter.startswith(name + " ("):
                return op, path + exts[0]
    return None, path


def option_fields(operation_id: str, *, has_selection: bool, exists: bool,
                  deviation: float = 0.1, frames: tuple = ()) -> tuple:
    try:
        from .options_host import OptionField
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import OptionField  # type: ignore[no-redef]

    fields = []
    if operation_id == "DOC.EXPORT.STEP":
        fields.append(OptionField(
            "schema", "STEP schema", "choice", STEP_SCHEMAS[0], STEP_SCHEMAS,
            help="AP242 carries the most (names, colours); AP214 and AP203 for older readers.",
        ))
        fields.append(OptionField(
            "verify_roundtrip", "Verify by reading the file back", "bool", False,
            help="Reads the written file with two readers and compares occurrences, names, "
                 "placements, colours, layers and volumes with the model; the verdict is in "
                 "the receipt and a mismatch is a warning.",
        ))
    if operation_id in ("DOC.EXPORT.STEP", "DOC.EXPORT.IGES"):
        fields.append(OptionField(
            "exchange_unit", "Write in units", "choice", "mm", tuple(EXCHANGE_UNITS),
            help="Converts the coordinates from the model's millimetres and declares that unit in the "
                 "file; the export reads the file back and checks its size.",
        ))
    if operation_id in FRAME_FORMATS:
        fields.append(OptionField(
            "frame", "Coordinate system", "choice", DOCUMENT_FRAME, (DOCUMENT_FRAME,) + tuple(frames),
            help="Writes the coordinates relative to this coordinate system, datum or part. Another "
                 "system than the document origin writes each placed body as its own product.", remember=False,
        ))
    if operation_id == "DOC.EXPORT.GLTF":
        fields.append(OptionField(
            "gltf_up_axis", "Up axis", "choice", "Y", ("Y", "Z"),
            help="Y is the glTF convention (the model's Z turned to Y); Z keeps the numbers as drawn.",
        ))
    if operation_id in MESH_FORMATS:
        fields.append(OptionField(
            "deviation", "Surface deviation", "length", deviation, minimum=0.0001, maximum=100.0,
            help="Largest distance the triangles may stray from the true surface; "
                 "the default scales with the model's size.",
        ))
    if operation_id == "DOC.EXPORT.STL":
        fields.append(OptionField(
            "binary", "Binary STL (5x smaller, drops region names)", "bool", False,
            help="ASCII writes one 'solid <region>' per surface region, so a mesher reads the "
                 "names. Binary STL cannot hold names: regions travel as each facet's "
                 "attribute number, listed in the receipt (<file>.json).",
        ))
    if operation_id in ("DOC.EXPORT.STL", "DOC.EXPORT.OBJ"):
        fields.append(OptionField(
            "per_patch_files", "Also one STL per surface region", "bool", False,
            help="Writes <name>_<region>.stl beside the file for each named region.",
        ))
        fields.append(OptionField(
            "feature_angle", "Feature edges from angle (0 = none)", "angle", 0.0,
            minimum=0.0, maximum=179.0,
            help="Also writes <name>_features.obj with the edges sharper than this angle.",
        ))
    if operation_id in MESH_FORMATS:
        fields.append(OptionField(
            "mesh_units", "Write in units", "choice", "mm", tuple(MESH_UNITS),
            help="Scales the coordinates from the model's millimetres: m writes a model 1000 times "
                 "smaller numerically. The receipt records the scale.",
        ))
        fields.append(OptionField(
            "up_axis", "Up axis", "choice", "Z", UP_AXES,
            help="Z keeps the model as drawn; Y turns it so the model's Z points along Y "
                 "(game engines, viewers).",
        ))
    fields.append(OptionField(
        "selection_only", "Selected objects only", "bool", has_selection, enabled=has_selection,
        help="Otherwise every top-level shape in the document is exported.",
    ))
    fields.append(OptionField(
        "overwrite", "Replace existing files", "bool", exists,
        help="Without this, an existing file is kept and the export is refused.",
    ))
    return tuple(fields)


def _quantity(value, unit: str):
    """`value` as a Quantity: a plain number (an option field's default) is taken in `unit`."""
    if type(value).__name__ == "Quantity":
        return value
    from foamcad.facade import Quantity

    return Quantity(float(value), unit)


def export_params(operation_id: str, values: dict, selection: list) -> dict:
    """Facade parameters for the Export options values; defaults are omitted."""
    params = {"overwrite": bool(values.get("overwrite"))}
    if operation_id == "DOC.EXPORT.STEP":
        params["schema"] = values.get("schema", STEP_SCHEMAS[0])
        if values.get("verify_roundtrip"):
            params["verify_roundtrip"] = True
    if "deviation" in values:
        # BUG-2741: a Save with fresh tool memory has the field default, a plain number in mm.
        params["deviation_mm"] = _quantity(values["deviation"], "mm")
    if values.get("mesh_units") in MESH_UNITS and MESH_UNITS[values["mesh_units"]] != 1.0:
        params["scale"] = MESH_UNITS[values["mesh_units"]]
    if str(values.get("up_axis", "Z")).upper() == "Y":
        params["up_axis"] = "Y"
    if EXCHANGE_UNITS.get(values.get("exchange_unit"), "MM") != "MM":
        params["unit"] = EXCHANGE_UNITS[values["exchange_unit"]]
    if values.get("frame") and values["frame"] != DOCUMENT_FRAME:
        params["frame"] = values["frame"]
    if values.get("gltf_up_axis") == "Z":
        params["up_axis"] = "Z"
    if values.get("per_patch_files"):
        params["per_patch_files"] = True
    if values.get("binary"):
        params["binary"] = True
    angle = values.get("feature_angle")
    if angle is not None and float(getattr(angle, "value", angle)) > 0.0:
        params["feature_angle"] = _quantity(angle, "deg")
    if values.get("selection_only") and selection:
        params["objects"] = list(selection)
    return params


def _close_export_options():  # pragma: no cover - GUI
    """Close the Options dock if it is the Export one (BUG-355)."""
    try:
        from .options_host import _find, active_tool
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import _find, active_tool  # type: ignore[no-redef]
    dock = _find()
    if dock is not None and active_tool() == "Export" and hasattr(dock, "request_cancel"):
        dock.request_cancel()


#: The path the next Export takes instead of opening the file dialog (BUG-1843). The native OS dialog cannot be
#: driven by a test harness or an accessibility client; `inject_path` hands the command the answer.
_INJECTED_PATH: list = []


def inject_path(path: str, selected_filter: str = "") -> None:
    """Make the next Export use *path* (and file-type filter text) as if it had been typed in the file dialog."""
    _INJECTED_PATH[:] = [(str(path), str(selected_filter))]


def _choose_path(start: str) -> tuple:  # pragma: no cover - GUI
    if _INJECTED_PATH:
        return _INJECTED_PATH.pop()
    try:
        from .options_host import dialog_folder, file_dialog
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import dialog_folder, file_dialog  # type: ignore[no-redef]

    # 2C.5: opens in the folder the last export went to, else beside the document.
    name = os.path.basename(start) if dialog_folder("export") else start
    # A6-23: the chosen filter comes back too, so a name typed without an extension takes that format.
    return file_dialog("save", FoamGui.getMainWindow(), tr("Export"), filters(), key="export", name=name,
                       with_filter=True, known_only=True)  # D28 (BUG-3751): an unknown extension is refused


def extension_hint(path: str) -> str:
    """A6-23: the refusal for a file name with no known extension, naming the extensions to type."""
    name = os.path.basename(str(path)) or "part"
    listed = ", ".join("%s %s" % (label.split(",")[0], exts[0]) for _op, label, exts in FORMATS)
    return tr("type the file name with its extension, e.g. %s.step (%s)") % (os.path.splitext(name)[0], listed)


def quick_values(fields, memory) -> dict:
    """A6-23: the options a Save in the file dialog writes with: each field's default, or the value
    Export was last applied with (`options_host.recalled_options`). The dialog has already asked
    before replacing a file, so the export overwrites."""
    try:
        from .options_host import recalled_options
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import recalled_options  # type: ignore[no-redef]
    from foamcad.facade import Quantity

    before = (memory or {}).get("before", {})
    now = {}
    for field in fields:
        if field.kind in ("length", "angle"):
            prior = before.get(field.name)
            unit = prior[1] if isinstance(prior, (list, tuple)) and len(prior) == 2 else None
            now[field.name] = (float(field.default), unit)
        else:
            now[field.name] = field.default
    values = {field.name: field.default for field in fields}
    for name, raw in recalled_options(memory, fields, now).items():
        if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[1], str) and raw[1]:
            values[name] = Quantity(raw[0], raw[1])
        elif isinstance(raw, tuple) and len(raw) == 2:
            values[name] = raw[0]
        else:
            values[name] = raw
    values["overwrite"] = True
    return values


class Export:
    """One command for every DOC.EXPORT.* format, chosen in the file dialog.

    A6-23: Save in the file dialog writes the file, with the options Export was last applied with;
    Export with Options… (`with_options`) opens the Options dock first."""

    with_options = False

    def GetResources(self):  # noqa: N802 - FoamCAD API
        return {"MenuText": tr("Export…"),
                "ToolTip": tr("Export the model to STEP, IGES, BREP, STL, OBJ, 3MF, PLY or glTF, "
                           "with a receipt (<file>.json) of what was written; Save writes the file "
                           "with the last-used options"),
                "Pixmap": icon_path("export")}

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - GUI
        doc = FoamApp.ActiveDocument
        if doc is None:
            user_error(tr("[FoamCAD] Export: no active document\n"))
            return
        start = os.path.splitext(doc.FileName)[0] if doc.FileName else doc.Label
        path, selected = _choose_path(start)
        if not path:
            _close_export_options()  # BUG-355: a cancelled dialog leaves nothing open
            return
        operation_id, path = operation_for(str(path), str(selected))
        if operation_id is None:
            _close_export_options()
            user_error(tr("[FoamCAD] Export: %s\n") % extension_hint(path))
            return
        if operation_id == "PUB.IFC_EXPORT":
            from .commands_publish_ifc import show_ifc_panel

            show_ifc_panel(path)
            return
        selection = [obj.Name for obj in FoamGui.Selection.getSelection(doc.Name)]
        from foamcad.publish.patches import model_diagonal_mm, suggested_deviation_mm

        shaped = [o for o in (FoamGui.Selection.getSelection(doc.Name) or doc.Objects)
                  if getattr(o, "Shape", None) is not None and not o.Shape.isNull()]
        deviation = suggested_deviation_mm(model_diagonal_mm(shaped))
        try:
            from .options_host import load_options, show_options
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from options_host import load_options, show_options  # type: ignore[no-redef]
        fields = option_fields(operation_id, has_selection=bool(selection),
                               exists=os.path.exists(path), deviation=deviation, frames=frame_choices(doc))
        if not self.with_options:
            _close_export_options()
            self.export(operation_id, path, quick_values(fields, load_options("Export")), selection)
            return
        show_options(
            "Export",
            tr("Export: %s") % os.path.basename(path),
            fields,
            lambda values: self.export(operation_id, path, values, selection),
            instructions=tr("Choose how the file is written, then Done. Export… without options writes "
                         "with these values next time."),
            prompt=tr("Choose how the file is written, then Done."),
        )

    @staticmethod
    def export(operation_id, path, values, selection):  # pragma: no cover - GUI
        try:
            from .commands import invoke
            from .family_async import call
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from commands import invoke  # type: ignore[no-redef]
            from family_async import call  # type: ignore[no-redef]

        def exported(result):
            from PySide import QtCore

            text, failed = export_outcome_text(path, result)
            if text:  # BUG-3750: a failed export says so too, not only a finished one
                # After the Options dock has closed and reset the status prompt.
                say = user_error if failed else user_warning if left_out_text(result) else user_message
                QtCore.QTimer.singleShot(0, lambda: say(text))

        return call(invoke, operation_id, exported, path=path, **export_params(operation_id, values, selection))


def left_out_text(result) -> str:
    """What the file does not hold, or holds although it is hidden, in the user's words; "" for neither (F-9-12)."""
    return " ".join(kernel_words(text) for text in map(str, getattr(result, "warnings", None) or ())
                    if text.startswith(("Not written: ", "Written although hidden: ")))


def export_outcome_text(path, result) -> tuple:
    """BUG-3750: ``(status-line text, failed)`` when an export ends: "Exported <path>" or "Export of <file> failed:
    <reason>"; ``("", False)`` for no result (the command never ran)."""
    if result is None:
        return "", False
    if getattr(result, "succeeded", False):
        if left_out_text(result):  # the line for the file covers the warnings, so it says them
            return tr("[FoamCAD] Exported %s. %s\n") % (os.path.basename(path), left_out_text(result)), False
        # D-B026-6: the file name leads, so a status bar that cuts the line keeps it
        return tr("[FoamCAD] Exported %s to %s (receipt %s.json)\n") % (
            os.path.basename(path), os.path.dirname(path) or path, os.path.basename(path)), False
    from foamcad.facade.messages import result_user_text  # noqa: PLC0415

    reason = kernel_words(result_user_text(result)) or tr("the file was not written")
    return tr("[FoamCAD] Export of %s failed: %s\n") % (os.path.basename(path), reason), True


def revert_unavailable_reason(document) -> str:
    """Why File > Revert is disabled for ``document``; "" when it can revert (BUG-355)."""
    if document is None:
        return tr("open a document first")
    if not getattr(document, "FileName", ""):
        return tr("this document has never been saved, so there is no saved version to revert to")
    return ""


def clear_modified_after_revert(name: str, result) -> None:
    """BUG-3749: a reverted document equals its file; the reload's touched objects left the window's mark set."""
    if result is None or not getattr(result, "succeeded", False):
        return
    gui_document = FoamGui.getDocument(name) if name in FoamApp.listDocuments() else None
    if gui_document is not None:
        gui_document.Modified = False


class Revert:
    """Std_Revert, active only for a document that has a file to revert to."""

    def GetResources(self):  # noqa: N802 - FoamCAD API
        return {"MenuText": tr("Revert"),
                "ToolTip": tr("Discard all changes since the last save. Available only for a "
                           "document that has been saved to a file."),
                "Pixmap": icon_path("revert")}

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return not revert_unavailable_reason(FoamApp.ActiveDocument)

    def Activated(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - GUI
        reason = revert_unavailable_reason(FoamApp.ActiveDocument)
        if reason:
            user_error(tr("[FoamCAD] Revert: %s\n") % reason)
            return
        # BUG-274: stock Std_Revert reloads the file with a bare Document.restore(), whose delete-then-new
        # signals stop the attached agent session and drop the facade. DOC.REVERT does the same reload
        # inside the facade (marking it as a reload), so the session and the revision history survive.
        from PySide import QtWidgets

        document = FoamApp.ActiveDocument
        answer = QtWidgets.QMessageBox.question(
            FoamGui.getMainWindow(), tr("Revert"),
            tr("This will discard all the changes since the last file save. Do you want to continue?"),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
        if answer != QtWidgets.QMessageBox.Yes or FoamApp.ActiveDocument is not document:
            return
        try:
            from .commands import invoke
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from commands import invoke  # type: ignore[no-redef]
        name = document.Name
        invoke("DOC.REVERT", discard_unsaved=True, then=lambda result: clear_modified_after_revert(name, result))


class ExportWithOptions(Export):
    """A6-23: File > Export with the Options dock before the file is written."""

    with_options = True

    def GetResources(self):  # noqa: N802 - FoamCAD API
        return {"MenuText": tr("Export with Options…"),
                "ToolTip": tr("Export, choosing how the file is written (schema, units, deviation, "
                           "coordinate system…) before it is written"),
                "Pixmap": icon_path("optionsdock")}


COMMANDS = {"FoamCAD_Export": Export, "FoamCAD_ExportWithOptions": ExportWithOptions, "FoamCAD_Revert": Revert}
