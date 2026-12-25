# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-8: the CFD Geometry export panel (PUB.CFD_GEOMETRY).

One button in the Publish tab opens the stock options dock: the output folder
and the region checklist above, then preset, format, units, deviation and the
combined-file switch. Enter or Done writes the whole set in one facade call
(one command, nothing in the model changes); Esc closes the panel and writes
nothing. A refusal comes back as the facade's located message (the face, body or
region it names) in the dock's status line and the status bar.

Nothing here writes a file or measures a face (3.5): the regions listed come from
``Facade.named_regions()`` and the set is written by ``foamcad/publish``.

The pure helpers take plain values so the unit tests run without Qt.
"""

from __future__ import annotations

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
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]

OP = "PUB.CFD_GEOMETRY"
TOOL_ID = "PublishCfdGeometry"
PRESETS = ("openfoam_snappy", "per_patch")
FORMATS = ("ascii", "binary")
UNITS = ("mm", "cm", "m", "in")
#: What each preset sets for format and units (mirrors foamcad.publish.cfd_geometry.PRESETS).
PRESET_DEFAULTS = {"openfoam_snappy": ("ascii", "m"), "per_patch": ("ascii", "mm")}


# ------------------------------------------------------------------ pure helpers


def region_label(row) -> str:
    """One checklist line for a ``named_regions()`` row."""
    return "%s  (%s)" % (row["export_name"],  # i18n-ok: layout around a name and a counted phrase
                         trn("%d face", "%d faces", row["member_count"]) % row["member_count"])


def export_params(values, directory, ticked, available) -> dict:
    """Facade parameters for the panel's values.

    ``ticked`` and ``available`` are export names; every region ticked means no
    ``regions`` key, so a region added later is still in the set. Raises
    ValueError for what the panel can tell without the kernel.
    """
    directory = str(directory or "").strip()
    if not directory:
        raise ValueError(tr("choose the folder the geometry set is written into"))
    ticked = list(ticked)
    if not ticked:
        raise ValueError(tr("tick at least one region to export"))
    params = {
        "output_dir": directory,
        "preset": values["preset"],
        "format": values["format"],
        "units": values["units"],
        "deviation_mm": values["deviation_mm"],
        "combined": bool(values["combined"]),
    }
    # PLAN-024 W3-H (BUG-2759): the Advanced keys; an empty name keeps the preset's own stem.
    name = str(values.get("combined_name", "") or "").strip()
    if name:
        params["combined_name"] = name
    if "require_fluid_volume" in values:
        params["require_fluid_volume"] = bool(values["require_fluid_volume"])
    if sorted(ticked) != sorted(available):
        params["regions"] = ticked
    return params


def result_summary(payload) -> str:
    """The line shown after a successful export."""
    regions = payload.get("regions", {})
    triangles = sum(r["triangle_count"] for r in regions.values())
    return tr("wrote {files}{combined} ({triangles} triangles, {format}, {units}) and {manifest}").format(
        files=trn("%d region file", "%d region files", len(regions)) % len(regions),
        combined=tr(" plus the combined file") if payload.get("combined") else "",
        triangles=triangles, format=payload.get("format", ""), units=payload.get("units", ""),
        manifest="cfd_geometry.json")  # i18n-ok: file name


def default_deviation_mm() -> float:
    try:
        from .commands_publish import default_deviation_mm as default  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from commands_publish import default_deviation_mm as default  # type: ignore  # noqa: PLC0415
    return default()


# ------------------------------------------------------------------ the panel


def _regions():
    try:
        from .panel_regions import region_rows  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from panel_regions import region_rows  # type: ignore  # noqa: PLC0415
    return region_rows(kind="surfreg", published_only=True)


def show_cfd_geometry_panel(directory=""):  # pragma: no cover - requires a GUI session
    """Open the CFD Geometry panel; ``directory`` pre-fills the folder."""
    try:
        from .options_host import OptionField, _qt, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, _qt, show_options  # type: ignore  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    if document is None:
        user_error(tr("[FoamCAD] CFD Geometry: open or create a document first\n"))
        return None
    if not directory:  # W7-R-H-004: a folder is named from the start; Browse... or typing changes it
        try:
            from .commands_publish import default_output  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat module path
            from commands_publish import default_output  # type: ignore  # noqa: PLC0415
        directory = default_output(document, "_cfd_geometry")
    rows = _regions()
    available = [row["export_name"] for row in rows]
    QtCore, QtGui, QtWidgets = _qt()
    state = SimpleNamespace(folder=None, regions=None, note=None)

    fields = (
        OptionField("preset", "Preset", "choice", PRESETS[0], PRESETS,
                    help="openfoam_snappy: constant/triSurface/<region>.stl in metres. "
                         "per_patch: a flat folder of <region>.stl in millimetres."),
        OptionField("format", "Format", "choice", "ascii", FORMATS,
                    help="ASCII STL, or binary (about a fifth the size; regions travel as the facet attribute)"),
        OptionField("units", "Units", "choice", "m", UNITS, help="Length unit of the written coordinates"),
        OptionField("deviation_mm", "Deviation", default=default_deviation_mm(), minimum=1e-4, maximum=1000.0,
                    help="Maximum chordal deviation of the triangles. An upper bound: curved faces may be finer. "
                         "The default scales with the model."),
        OptionField("combined", "Also write one combined file", "bool", True,
                    help="One STL holding every written region as its own solid"),
        # PLAN-024 W3-H (BUG-2759): the remaining PUB.CFD_GEOMETRY keys, rarely changed.
        OptionField("combined_name", "Combined file name", "text", "", group="Advanced",
                    help="File stem of the combined STL; empty keeps the preset's (geometry or combined)"),
        OptionField("require_fluid_volume", "Require a fluid volume", "bool", True, group="Advanced",
                    help="The set passes the publication gates only with at least one published fluid volume"),
    )

    def header(body):
        box = QtWidgets.QWidget(body)
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QtWidgets.QLabel(tr("Output folder"), box))
        row = QtWidgets.QHBoxLayout()
        state.folder = QtWidgets.QLineEdit(directory, box)
        state.folder.setObjectName("FoamCADCfdGeometryFolder")
        state.folder.setPlaceholderText(tr("where the set and cfd_geometry.json are written"))
        browse = QtWidgets.QPushButton(tr("Browse..."), box)
        browse.setObjectName("FoamCADCfdGeometryBrowse")
        row.addWidget(state.folder, 1)
        row.addWidget(browse)
        layout.addLayout(row)
        layout.addWidget(QtWidgets.QLabel(tr("Regions"), box))
        state.regions = QtWidgets.QListWidget(box)
        state.regions.setObjectName("FoamCADCfdGeometryRegions")
        state.regions.setMaximumHeight(120)
        for row_data in rows:
            item = QtWidgets.QListWidgetItem(region_label(row_data))
            item.setData(QtCore.Qt.UserRole, row_data["export_name"])
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked)
            state.regions.addItem(item)
        layout.addWidget(state.regions)
        state.note = QtWidgets.QLabel(
            "" if rows else tr("No published surface regions: name the boundary faces first (Regions tab)."), box)
        state.note.setObjectName("FoamCADCfdGeometryNote")
        state.note.setWordWrap(True)
        layout.addWidget(state.note)

        def browse_clicked():
            try:
                from .options_host import file_dialog  # noqa: PLC0415
            except ImportError:  # pragma: no cover - FoamCAD's flat module path
                from options_host import file_dialog  # type: ignore  # noqa: PLC0415

            chosen = file_dialog("folder", box, tr("CFD geometry output folder"), key="publish",
                                 name=state.folder.text())
            if chosen:
                state.folder.setText(chosen)

        browse.clicked.connect(browse_clicked)
        state.folder.returnPressed.connect(lambda: _dock() and _dock()._foamcad_apply())
        # D-B036-7: the folder and regions are the panel's work, so it opens at its top (as Volume Extract,
        # BUG-3607) and the first Enter's "press Enter again" line is in view, not scrolled off above Preset
        box._foamcad_picking = lambda: True
        return box

    def _dock():
        return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def ticked():
        return [state.regions.item(i).data(QtCore.Qt.UserRole) for i in range(state.regions.count())
                if state.regions.item(i).checkState() == QtCore.Qt.Checked]

    def refused(message):
        user_error(tr("[FoamCAD] CFD Geometry: %s\n") % message)
        return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=message,
                               artifacts=())

    def apply(values):
        try:
            params = export_params(values, state.folder.text(), ticked(), available)
        except ValueError as exc:
            return refused(str(exc))

        def done(result):
            if result is None:
                return
            if not result.succeeded:
                user_error(tr("[FoamCAD] CFD Geometry refused: %s\n") % kernel_words(result.message or result.status))
                return
            for artifact in result.artifacts:
                if artifact.kind == "cfd_geometry":
                    user_message("[FoamCAD]   %s: %s\n" % (artifact.path, result_summary(artifact.payload)))

        try:
            from .commands_publish import invoke_background  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat module path
            from commands_publish import invoke_background  # type: ignore  # noqa: PLC0415
        return invoke_background(OP, then=done, **params)

    dock = show_options(
        TOOL_ID, "CFD Geometry", fields, apply, header=header,
        instructions=(tr("Writes one STL per region, a combined file and cfd_geometry.json in one step. "
                      "Untick a region to leave it out. Enter writes; Esc cancels and writes nothing.")),
        prompt=tr("Tick the regions to write, choose the folder, then Enter."))
    if dock is not None:
        dock._foamcad_cfd_state = state
        preset_box = dock._foamcad_fields["preset"][0]

        def preset_changed(*_):
            fmt, units = PRESET_DEFAULTS[preset_box.currentText()]
            dock._foamcad_fields["format"][0].setCurrentText(fmt)
            dock._foamcad_fields["units"][0].setCurrentText(units)

        preset_box.currentIndexChanged.connect(preset_changed)
        preset_changed()
        # D-B036-7: the keyboard starts in the folder, whose Enter writes (as Export for Solver), not in the Preset
        # list below the fold, where the first Enter only asked for a second one out of view
        state.folder.setFocus(QtCore.Qt.OtherFocusReason)
    return dock


class PublishCfdGeometry(_FoamCADCommand):
    operation_id = "PUB.CFD_GEOMETRY"
    menu_text = "CFD Geometry..."
    tool_tip = (
        "Write the named regions as a CFD geometry set in one step: one STL per region, a combined "
        "file and cfd_geometry.json (region, file, faces, area, triangles, deviation, body hash). "
        "Presets: OpenFOAM snappyHexMesh (constant/triSurface, metres) or a flat per-patch folder. "
        "Refuses, naming the face or body, on an unnamed face, a duplicate name or an open shell."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        show_cfd_geometry_panel()


COMMANDS: dict[str, type] = {"FoamCAD_PublishCfdGeometry": PublishCfdGeometry}
