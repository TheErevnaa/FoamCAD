# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-7: the BIM tab's FoamCAD commands (IFC import and auto-classify).

The tab's modelling buttons are FoamCAD's own BIM/Arch commands (see ``bim_adapter``); these two
are the FoamCAD ones, each a facade operation:

* **IFC Import...** (``PUB.IFC_IMPORT``): choose an .ifc file and it is read at once (Shift+click first opens
  the panel, whose "Group by storey" is remembered; PLAN-021 A5-36): the building elements are read into the
  document as solids that remember their ids, class, storey, properties and classification, so File > Export > IFC (or the IFC Export panel) writes them
  back with the same ids. One undo step. Esc writes nothing.
* **Auto-Classify** (``PUB.IFC_CLASSIFY``): proposes an IFC class for the selected solids (or all of
  them) from label words and proportions and stores it as ``IfcClass``. An existing class is kept
  unless "Replace existing classes" is ticked. One undo step.

The pure helpers take plain values so unit tests run without Qt.
"""

from __future__ import annotations

try:  # the shared "then=" helper (PLAN-019 P3)
    from .family_async import call
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]

from types import SimpleNamespace

import FoamApp
import FoamGui

try:  # pragma: no cover - whichever layout the runtime uses
    from .commands import _FoamCADCommand, invoke
    from .statusbar import user_error, user_message
except ImportError:  # pragma: no cover
    from commands import _FoamCADCommand, invoke  # type: ignore[no-redef]
    from statusbar import user_error, user_message  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr, trn
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]

IMPORT_OP = "PUB.IFC_IMPORT"
CLASSIFY_OP = "PUB.IFC_CLASSIFY"
IMPORT_TOOL_ID = "ImportIfc"
CLASSIFY_TOOL_ID = "IfcClassify"
#: PLAN-021 A5-36: the remembered "Group by storey" choice (IFC Import imports straight after its file dialog).
IFC_PREFS = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Ifc"


# ------------------------------------------------------------------ pure helpers


def import_params(values, path) -> dict:
    """Facade parameters for the import panel. Raises ValueError for what the panel can tell alone."""
    path = str(path or "").strip()
    if not path:
        raise ValueError(tr("choose the .ifc file to import"))
    if not path.lower().endswith(".ifc"):
        raise ValueError(tr("choose an .ifc file (got %s)") % path)
    return {"path": path, "group_by_storey": bool(values.get("group_by_storey", True))}


def classify_params(values, selected_names) -> dict:
    """Facade parameters for Auto-Classify: the selection when asked and there is one, else everything."""
    params = {"apply": True, "overwrite": bool(values.get("overwrite", False))}
    if values.get("selected_only") and selected_names:
        params["objects"] = list(selected_names)
    return params


def import_summary(report) -> str:
    """The line shown after a successful import."""
    c = report["counts"]
    text = tr("{elements} imported as solids in {storeys}").format(
        elements=trn("%d element", "%d elements", c["imported"]) % c["imported"],
        storeys=trn("%d storey", "%d storeys", c["storeys"]) % c["storeys"])
    if c.get("skipped"):
        text += tr(", %d skipped") % c["skipped"]
    if c.get("outside_subset"):
        text += tr(", %d outside the export class subset (proxy on re-export)") % c["outside_subset"]
    return text


def classify_summary(report) -> str:
    """The line shown after Auto-Classify."""
    counts = report["counts"]
    kept = sum(1 for o in report["objects"] if o["source"] == "stored")
    parts = ["%s %d" % (name, n) for name, n in sorted(counts.items())]
    count = len(report["objects"])
    text = tr("{objects} classified ({classes})").format(
        objects=trn("%d object", "%d objects", count) % count, classes=", ".join(parts))
    if report["changed"]:
        text += tr("; %d stored") % report["changed"]
    if kept:
        text += tr("; %d kept their class") % kept
    return text


def selected_object_names() -> list[str]:  # pragma: no cover - requires a GUI session
    names = []
    for obj in FoamGui.Selection.getSelection():
        if getattr(obj, "Shape", None) is not None and obj.Name not in names:
            names.append(obj.Name)
    return names


# ------------------------------------------------------------------ the panels


def group_by_storey():  # pragma: no cover - requires a GUI session
    return FoamApp.ParamGet(IFC_PREFS).GetBool("GroupByStorey", True)


def _import_done(result):  # pragma: no cover - requires a GUI session
    if result is None:
        return
    if not result.succeeded:
        user_error(tr("[FoamCAD] IFC Import refused: %s\n") % kernel_words(result.message or result.status))
        return
    for artifact in result.artifacts:
        if artifact.kind == "ifc_import":
            user_message("[FoamCAD]   %s: %s\n" % (artifact.path, import_summary(artifact.payload)))
            try:
                FoamGui.SendMsgToActiveView("ViewFit")
            except Exception:  # noqa: BLE001 - no 3D view yet
                pass


def show_import_panel(path=""):  # pragma: no cover - requires a GUI session
    """Open the IFC Import panel; ``path`` pre-fills the file. Its "Group by storey" is remembered (A5-36).

    PLAN-024 W3-H (BUG-2873): the file is the panel's own path field (Browse is the one file dialog), so every
    key of PUB.IFC_IMPORT (path, group_by_storey) is a field and the import never asks for the file twice."""
    try:
        from .options_host import OptionField, _qt, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, _qt, show_options  # type: ignore  # noqa: PLC0415

    if FoamApp.ActiveDocument is None:
        user_error(tr("[FoamCAD] IFC Import: open or create a document first\n"))
        return None
    QtCore, QtGui, QtWidgets = _qt()
    state = SimpleNamespace(path=None, note=None)
    fields = (
        OptionField("path", "IFC file", "path", str(path or ""), path_mode="open", filters="IFC (*.ifc)",
                    folder_key="ifc", required=True, remember=False, help="The .ifc file to read"),
        OptionField("group_by_storey", "Group by storey", "bool", group_by_storey(),
                    help="Put the solids of each IfcBuildingStorey in a document group named after it. "
                         "Remembered for the next import"),
    )

    def header(body):
        box = QtWidgets.QWidget(body)
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        state.note = QtWidgets.QLabel(box)
        tool_guidance.set_note(
            state.note, tr("Imports building elements as solids; textures and material layers are not read."),
            tr("Imports every building element with a body as a solid. One colour and one material name per "
            "element are read; textures, per-face styles and layered material sets are not. Quantity sets are "
            "kept as values, not as editable quantities. Bodies the file stores as meshes come back faceted."))
        state.note.setObjectName("FoamCADIfcImportNote")
        state.note.setWordWrap(True)
        layout.addWidget(state.note)
        return box

    def apply(values):
        try:
            params = import_params(values, values.get("path", ""))
        except ValueError as exc:
            user_error(tr("[FoamCAD] IFC Import: %s\n") % kernel_words(exc))
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())
        FoamApp.ParamGet(IFC_PREFS).SetBool("GroupByStorey", params["group_by_storey"])
        return call(invoke, IMPORT_OP, _import_done, **params)

    dock = show_options(
        IMPORT_TOOL_ID, "IFC Import", fields, apply, header=header,
        instructions=(tr("Reads the building elements of an IFC file as solids that keep their ids, class, storey, "
                      "properties and classification, so the IFC Export writes them back with the same ids. "
                      "Enter imports; Esc cancels and imports nothing.")),
        prompt=tr("Choose the IFC file, then Enter."))
    if dock is not None:
        state.path = dock._foamcad_fields["path"][0]
        dock._foamcad_ifc_import_state = state
    return dock


def show_classify_panel():  # pragma: no cover - requires a GUI session
    """Open the Auto-Classify panel."""
    try:
        from .options_host import OptionField, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, show_options  # type: ignore  # noqa: PLC0415

    if FoamApp.ActiveDocument is None:
        user_error(tr("[FoamCAD] Auto-Classify: open or create a document first\n"))
        return None
    names = selected_object_names()
    fields = (
        OptionField("selected_only", "Selected solids only", "bool", bool(names),
                    help="On: classify what is selected. Off: every top-level solid in the document."),
        OptionField("overwrite", "Replace existing classes", "bool", False,
                    help="Off: an object that already has an IfcClass or a stock IfcType keeps it."),
    )

    def apply(values):
        def done(result):
            if result is None:
                return
            if not result.succeeded:
                user_error(tr("[FoamCAD] Auto-Classify refused: %s\n") % kernel_words(result.message or result.status))
                return
            for artifact in result.artifacts:
                if artifact.kind == "ifc_classify":
                    user_message("[FoamCAD]   %s\n" % classify_summary(artifact.payload))

        return call(invoke, CLASSIFY_OP, done, **classify_params(values, selected_object_names()))

    return show_options(
        CLASSIFY_TOOL_ID, "Auto-Classify", fields, apply,
        instructions=(tr("Proposes an IFC class for each solid from its label (wall, slab, column...) and its "
                      "proportions, and stores it for the IFC Export. Solids that fit nothing stay proxies. "
                      "Enter applies; Esc cancels.")),
        prompt=tr("Set the options, then Enter."))


# ------------------------------------------------------------------ commands


class ImportIfc(_FoamCADCommand):
    operation_id = "PUB.IFC_IMPORT"  # literal: the command audit reads it from the source (= IMPORT_OP)
    icon_key = "ifcimport"
    menu_text = "IFC Import..."
    tool_tip = (
        "Read an IFC file into the document: every building element with a body becomes a solid that keeps its "
        "GlobalId, IFC class, storey, property sets and classification, so a re-export writes the same ids. "
        "One colour and one material name per element are read; textures, per-face styles and layered material "
        "sets are not. Quantity sets are kept as values. Bodies the file stores as meshes come back faceted. "
        "Choose the file and Group by storey in the panel; Enter imports."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        # PLAN-024 W3-H (BUG-2873): the panel opens with the file as its path field (Browse is the one file
        # dialog, so A5-36's "asked for the file twice" stays fixed) and Group by storey beside it.
        show_import_panel()


class IfcClassify(_FoamCADCommand):
    operation_id = "PUB.IFC_CLASSIFY"  # literal, as above (= CLASSIFY_OP)
    icon_key = "ifcclassify"
    menu_text = "Auto-Classify"
    tool_tip = (
        "Propose an IFC class (wall, slab, column, beam, roof...) for the selected solids from their label and "
        "proportions and store it for the IFC Export. Solids that fit nothing stay IfcBuildingElementProxy."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        show_classify_panel()


COMMANDS: dict[str, type] = {"FoamCAD_ImportIfc": ImportIfc, "FoamCAD_IfcClassify": IfcClassify}


def _install_bim_adapter():
    # BUG-2874 / BUG-2876: adopted BIM elements get their view providers; the stock BIM commands load at start-up
    try:
        from . import bim_adapter
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import bim_adapter  # type: ignore[no-redef]
    bim_adapter.install()


_install_bim_adapter()
