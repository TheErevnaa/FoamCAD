# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-7 / CR-22: the IFC Export panel (PUB.IFC_EXPORT).

Publish > IFC Export... (and File > Export > IFC) opens the stock options dock:
the output file and a table of the objects to export (include, IFC class,
storey) above the schema, units, storey mode and large-coordinate settings.
Enter or Done writes the file in one facade call (one undo step); Esc closes
the panel and writes nothing. A refusal comes back as the facade's message in
the dock's status line and the status bar.

After a successful export the "IFC Export Report" dock lists every object with its
IFC class, how the class was chosen, its storey and what the export lost
(Pset volume, tessellation, proxies). The same report is in ``<file>.report.json``.

Nothing here writes a file or reads a shape: the candidates come from
``foamcad.publish.ifc_export.candidate_rows`` and the file is written by
``foamcad/publish``. The pure helpers take plain values so unit tests run without Qt.
"""

from __future__ import annotations

try:  # the shared "then=" helper (PLAN-019 P3)
    from .family_async import call
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from family_async import call  # type: ignore[no-redef]

import os
from types import SimpleNamespace

import FoamApp
import FoamGui

try:  # pragma: no cover - whichever layout the runtime uses
    from .commands import _FoamCADCommand, invoke
    from .commands_export import left_out_text
    from .statusbar import user_error, user_message, user_warning
except ImportError:  # pragma: no cover
    from commands import _FoamCADCommand, invoke  # type: ignore[no-redef]
    from commands_export import left_out_text  # type: ignore[no-redef]
    from statusbar import user_error, user_message, user_warning  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]

OP = "PUB.IFC_EXPORT"
TOOL_ID = "PublishIfc"
REPORT_DOCK = "FoamCADIfcReport"
SCHEMAS = ("IFC4", "IFC4X3")
UNITS = ("mm", "m")
STOREY_MODES = ("single", "by_group", "by_elevation")
OFFSET_MODES = ("site_placement", "map_conversion")
#: The first entry of the class column: no BIM class, written as a proxy.
PROXY_CHOICE = "(no class: proxy)"
CLASS_CHOICES = (  # i18n-ok: IFC class names; the proxy choice is compared by text
    PROXY_CHOICE, "IfcWall", "IfcSlab", "IfcColumn", "IfcBeam", "IfcMember", "IfcPlate", "IfcCovering",
    "IfcRoof", "IfcRailing", "IfcFooting", "IfcDoor", "IfcWindow", "IfcBuildingElementProxy",
)


# ------------------------------------------------------------------ pure helpers


def parse_storey_elevations(text) -> dict:
    """``Ground=0; First=3000`` (also newline or comma separated, ``m`` or ``mm`` suffix) -> {name: mm}.

    Raises ValueError, saying how to write it, for anything else.
    """
    out = {}
    for part in str(text or "").replace("\n", ";").replace(",", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        name, sep, value = part.rpartition("=")
        name, value = name.strip(), value.strip().lower()
        scale = 1.0
        if value.endswith("mm"):
            value = value[:-2].strip()
        elif value.endswith("m"):
            value, scale = value[:-1].strip(), 1000.0
        try:
            if not sep or not name:
                raise ValueError
            out[name] = float(value) * scale
        except ValueError:
            raise ValueError(tr(
                    "storey elevation %r: write Name=millimetres, for example Ground=0; First=3000") % part) from None
    return out


def storey_choices(row_storeys, stored_elevations, levels) -> list:
    """PLAN-021 A5-37: the storey names the panel offers -- the model's levels (by elevation), then the storeys an
    earlier import or export remembered, then those the rows already carry. ``levels`` is [(label, elevation_mm)]."""
    names = [label for label, _ in sorted(levels, key=lambda lv: (lv[1], lv[0]))]
    names += sorted(stored_elevations, key=lambda n: (stored_elevations[n], n)) + sorted(row_storeys)
    out = []
    for name in names:
        name = str(name or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def elevation_rows(names, stored_elevations, levels) -> list:
    """(storey, elevation text) per offered storey: the remembered elevation, else the level's, else blank (the
    export computes it)."""
    at = dict(levels)
    at.update(stored_elevations)
    return [(name, "%g" % at[name] if name in at else "") for name in names]


def elevations_text(rows) -> str:
    """The storey-elevation table as ``parse_storey_elevations`` text; blank rows and blank elevations are left out."""
    return "; ".join("%s=%s" % (str(name).strip(), str(mm).strip()) for name, mm in rows
                     if str(name or "").strip() and str(mm or "").strip())


def format_storey_elevations(elevations) -> str:
    """The inverse of ``parse_storey_elevations`` for the panel's text field."""
    return "; ".join("%s=%g" % (name, mm) for name, mm in sorted(elevations.items(), key=lambda kv: (kv[1], kv[0])))


def stored_spatial(document) -> tuple[dict, dict]:
    """(names, elevations_mm) an imported or earlier-exported document remembers, else two empty dicts."""
    import json  # noqa: PLC0415

    try:
        raw = getattr(document, "IfcSpatialIds", "") or ""
        data = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        return {}, {}
    names = data.get("names") if isinstance(data.get("names"), dict) else {}
    elevations = data.get("elevations") if isinstance(data.get("elevations"), dict) else {}
    return dict(names), {str(k): float(v) for k, v in elevations.items() if isinstance(v, (int, float))}


def suggested_classes(report, rows) -> dict:
    """{object name: class} for the table rows still on the proxy choice that the classifier has a class for."""
    wanted = {r["name"] for r in rows if r.get("ifc_class") == PROXY_CHOICE}
    return {o["object"]: o["class"] for o in (report or {}).get("objects", [])
            if o["object"] in wanted and o["class"] in CLASS_CHOICES and o["class"] != PROXY_CHOICE
            and o["class"] != "IfcBuildingElementProxy"}


def _length(value):
    """A dimensional parameter must carry its unit (Contract A.3): keep a Quantity, else millimetres."""
    if hasattr(value, "unit"):
        return value
    from foamcad.facade import Quantity  # noqa: PLC0415

    return Quantity(float(value), "mm")


def export_params(values, path, rows) -> dict:
    """Facade parameters for the panel's values.

    ``rows`` are dicts {name, include, ifc_class, storey, default_class, default_storey}.
    A class or storey is passed only when it differs from what the object already
    resolves to, so an untouched table adds nothing; the proxy choice and a cleared
    storey are passed too, over what the object stores (BUG-4760). Raises ValueError for what the
    panel can tell without the kernel.
    """
    path = str(path or "").strip()
    if not path:
        raise ValueError(tr("choose the .ifc file to write"))
    if not path.lower().endswith(".ifc"):
        path += ".ifc"
    included = [r for r in rows if r["include"]]
    if rows and not included:
        raise ValueError(tr("tick at least one object to export"))
    params = {
        "path": path,
        "schema": values["schema"],
        "units": values["units"],
        "storey_mode": values["storey_mode"],
        "offset_mode": values["offset_mode"],
        "deviation_mm": values["deviation_mm"],
        "persist": bool(values["persist"]),
        "overwrite": bool(values["overwrite"]),
    }
    if values["storey_mode"] == "by_elevation":
        params["storey_height"] = values["storey_height"]
    for key in ("project_name", "site_name", "building_name", "crs_name"):
        text = str(values.get(key) or "").strip()
        if text:
            params[key] = text
    if values.get("custom_site_offset"):
        params["site_offset"] = [_length(values.get("site_offset_" + axis, 0.0)) for axis in "xyz"]
    elevations = parse_storey_elevations(values.get("storey_elevations", ""))
    if elevations:
        params["storey_elevations"] = {name: _length(mm) for name, mm in elevations.items()}
    if len(included) != len(rows):
        params["objects"] = [r["name"] for r in included]
    assignments = {}
    for r in included:
        entry = {}
        cls = r["ifc_class"]
        if cls != r.get("default_class", PROXY_CHOICE):
            entry["class"] = "IfcBuildingElementProxy" if cls == PROXY_CHOICE else cls
        storey = (r.get("storey") or "").strip()
        if storey != (r.get("default_storey") or "").strip():
            entry["storey"] = storey
        if entry:
            assignments[r["name"]] = entry
    if assignments:
        params["assignments"] = assignments
    return params


def report_lines(report) -> list[tuple[str, str, str, str, str]]:
    """(object, class, mapping, storey, losses) per exported object, for the report table."""
    return [(o["object"], o["class"], o["mapping"], o["storey"], "; ".join(o["losses"]))
            for o in report.get("objects", [])]


def result_summary(report) -> str:
    """The line shown after a successful export."""
    c = report["counts"]
    text = tr("{objects} written, {classified} classified, {proxies} as IfcBuildingElementProxy "
              "(no BIM class)").format(objects=trn("%d object", "%d objects", c["objects"]) % c["objects"],
                                       classified=c["classified"], proxies=c["proxies"])
    if c.get("typed_groups"):
        text += trn(", %d shared-geometry group", ", %d shared-geometry groups", c["typed_groups"]) % (
            c["typed_groups"])
    if c.get("excluded"):
        text += tr(", %d left out") % c["excluded"]
    return text


def export_outcome_text(result) -> tuple:
    """BUG-4279: ``(status-line text, failed)`` when an IFC export ends, worded like the other exports:
    "Exported <file>: <summary> (report <file>.report.json)" or "IFC Export refused: <reason>"; ``("", False)``
    when the command never ran."""
    if result is None:
        return "", False
    if not getattr(result, "succeeded", False):
        return tr("[FoamCAD] IFC Export refused: %s\n") % kernel_words(result.message or result.status), True
    for artifact in getattr(result, "artifacts", ()):
        if artifact.kind == "ifc_export":
            if left_out_text(result):
                return tr("[FoamCAD] Exported %s. %s\n") % (os.path.basename(artifact.path), left_out_text(result)), False
            return tr("[FoamCAD] Exported %s: %s (report %s.report.json)\n") % (
                artifact.path, result_summary(artifact.payload), os.path.basename(artifact.path)), False
    return tr("[FoamCAD] Exported the IFC file\n"), False


def default_deviation_mm() -> float:
    try:
        from .commands_publish import default_deviation_mm as default  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from commands_publish import default_deviation_mm as default  # type: ignore  # noqa: PLC0415
    return default()


# ------------------------------------------------------------------ the report dock


class _ReportFollower:  # pragma: no cover - GUI
    """D-B087-7: the report belongs to the document it was exported from: another document in front, or that one
    closed, hides it (the next export shows it again)."""

    @staticmethod
    def _dock():
        window = FoamGui.getMainWindow()
        try:
            from PySide6 import QtWidgets  # noqa: PLC0415
        except ImportError:  # pragma: no cover
            from PySide import QtWidgets  # type: ignore  # noqa: PLC0415
        return window.findChild(QtWidgets.QDockWidget, REPORT_DOCK) if window is not None else None

    def slotActivateDocument(self, view_document):  # noqa: N802 - FoamCAD API
        try:
            dock = self._dock()
            if dock is not None and getattr(dock, "_foamcad_document", None) != view_document.Document.Name:
                dock.hide()
        except (AttributeError, RuntimeError):
            pass

    def slotDeletedDocument(self, view_document):  # noqa: N802 - FoamCAD API
        try:
            dock = self._dock()
            if dock is not None and getattr(dock, "_foamcad_document", None) == view_document.Document.Name:
                dock.hide()
        except (AttributeError, RuntimeError):
            pass


_FOLLOWER = []


def show_ifc_report(report):  # pragma: no cover - requires a GUI session
    """Open (or refresh) the IFC Export Report dock for *report*."""
    try:
        from .options_host import _qt  # noqa: PLC0415
    except ImportError:
        from options_host import _qt  # type: ignore  # noqa: PLC0415
    QtCore, _QtGui, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    dock = window.findChild(QtWidgets.QDockWidget, REPORT_DOCK)
    if dock is None:
        dock = QtWidgets.QDockWidget(tr("IFC Export Report"), window)
        dock.setObjectName(REPORT_DOCK)
        body = QtWidgets.QWidget(dock)
        layout = QtWidgets.QVBoxLayout(body)
        summary = QtWidgets.QLabel("", body)
        summary.setObjectName("FoamCADIfcSummary")
        summary.setWordWrap(True)
        layout.addWidget(summary)
        table = QtWidgets.QTableWidget(0, 5, body)
        table.setObjectName("FoamCADIfcReportTable")
        table.setHorizontalHeaderLabels([tr("Object"), tr("IFC class"), tr("Class chosen by"), tr("Storey"),
                                         tr("Lost")])
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table, 1)
        layout.addWidget(QtWidgets.QLabel(tr("Lost for every object"), body))
        losses = QtWidgets.QPlainTextEdit(body)
        losses.setObjectName("FoamCADIfcGlobalLosses")
        losses.setReadOnly(True)
        losses.setMaximumHeight(120)
        layout.addWidget(losses)
        dock.setWidget(body)
        from .dock_style import add_right_dock  # noqa: PLC0415

        add_right_dock(window, dock)
    dock.findChild(QtWidgets.QLabel, "FoamCADIfcSummary").setText(
        tr("%s.\nFile: %s\nReport: %s.report.json") % (result_summary(report), report.get("file", ""),
                                                  report.get("file", "")))
    table = dock.findChild(QtWidgets.QTableWidget, "FoamCADIfcReportTable")
    lines = report_lines(report)
    table.setRowCount(len(lines))
    for r, row in enumerate(lines):
        for c, text in enumerate(row):
            table.setItem(r, c, QtWidgets.QTableWidgetItem(text))
    for entry in report.get("excluded", []):
        r = table.rowCount()
        table.setRowCount(r + 1)
        for c, text in enumerate((entry["object"], "(not exported)", entry["reason"], "", "")):
            table.setItem(r, c, QtWidgets.QTableWidgetItem(text))
    dock.findChild(QtWidgets.QPlainTextEdit, "FoamCADIfcGlobalLosses").setPlainText(
        "\n".join(report.get("global_losses", [])))
    dock._foamcad_document = getattr(FoamApp.ActiveDocument, "Name", None)
    if not _FOLLOWER:
        _FOLLOWER.append(_ReportFollower())
        FoamGui.addDocumentObserver(_FOLLOWER[0])
    dock.show()
    dock.raise_()
    return dock


# ------------------------------------------------------------------ the options panel


def show_ifc_panel(path=""):  # pragma: no cover - requires a GUI session
    """Open the IFC Export panel; ``path`` pre-fills the file."""
    try:
        from .options_host import OptionField, _qt, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, _qt, show_options  # type: ignore  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    if document is None:
        user_error(tr("[FoamCAD] IFC Export: open or create a document first\n"))
        return None
    if not path:  # W7-R-H-004: a file is named from the start; Browse... or typing changes it
        try:
            from .commands_publish import default_output  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat module path
            from commands_publish import default_output  # type: ignore  # noqa: PLC0415
        path = default_output(document, ".ifc")
    from foamcad.publish.ifc_export import candidate_rows  # noqa: PLC0415

    candidates = candidate_rows(document)
    stored_names, stored_elevations = stored_spatial(document)
    levels = [(o.Label, float(o.Placement.Base.z)) for o in document.Objects
              if getattr(o, "IfcType", "") == "Building Storey"]  # A5-37: the model's levels
    storeys = storey_choices([c["storey"] for c in candidates if c["storey"]], stored_elevations, levels)
    QtCore, QtGui, QtWidgets = _qt()
    state = SimpleNamespace(path=None, table=None, note=None, classes={}, storeys={}, checks={})

    fields = (
        OptionField("schema", "Schema", "choice", SCHEMAS[0], SCHEMAS,
                    help="IFC4, or IFC4X3 (IFC4X3_ADD2). Both carry the same declared subset."),
        OptionField("units", "Length units", "choice", UNITS[0], UNITS,
                    help="The unit written in the file. Placements read back identically either way."),
        OptionField("storey_mode", "Storeys", "choice", STOREY_MODES[0], STOREY_MODES,
                    help="single: one storey. by_group: one storey per containing group or part. "
                         "by_elevation: one storey per storey-height band. A storey typed in the table wins."),
        OptionField("storey_height", "Storey height", default=3000.0, minimum=100.0, maximum=100000.0,
                    help="Band height for the by_elevation mode."),
        OptionField("overwrite", "Replace existing file", "bool", True,
                    help="Without this an existing file is kept and the export is refused."),
        OptionField("project_name", "Project name", "text", stored_names.get("project", ""), group="Project and site",
                    help="Name of the IfcProject. Empty: the name an imported file had, else the document label."),
        OptionField("site_name", "Site name", "text", stored_names.get("site", ""), group="Project and site",
                    help="Name of the IfcSite. Empty: 'Site' (or the imported name)."),
        OptionField("building_name", "Building name", "text", stored_names.get("building", ""), group="Project and site",
                    help="Name of the IfcBuilding. Empty: 'Building' (or the imported name)."),
        OptionField("crs_name", "Coordinate reference", "text", "", group="Project and site",
                    help="Name of the projected CRS written with an IfcMapConversion (used with 'map_conversion'). "
                         "Empty: FoamCAD:local. No datum or projection is defined."),
        OptionField("custom_site_offset", "Set the site offset", "bool", False, group="Project and site",
                    help="Subtract the offset below from every placement (carried by the IfcSite or an IfcMapConversion). "
                         "Off: chosen per axis when a coordinate is beyond 1 km."),
        OptionField("site_offset_x", "Site offset X", default=0.0, minimum=-1.0e12, maximum=1.0e12,
                    group="Project and site", help="mm"),
        OptionField("site_offset_y", "Site offset Y", default=0.0, minimum=-1.0e12, maximum=1.0e12,
                    group="Project and site", help="mm"),
        OptionField("site_offset_z", "Site offset Z", default=0.0, minimum=-1.0e12, maximum=1.0e12,
                    group="Project and site", help="mm"),
        OptionField("offset_mode", "Large coordinates carried by", "choice", OFFSET_MODES[0], OFFSET_MODES,
                    group="Advanced",
                    help="site_placement: the IfcSite placement holds the shift. map_conversion: an "
                         "IfcMapConversion does. Only used when a coordinate is beyond 1 km."),
        OptionField("deviation_mm", "Deviation", default=default_deviation_mm(), minimum=1e-4, maximum=1000.0,
                    group="Advanced",
                    help="Maximum chordal deviation of the tessellated bodies; the default scales with the model."),
        OptionField("persist", "Remember ids and classes on the objects", "bool", True, group="Advanced",
                    help="Stores IfcGlobalId, IfcClass and IfcStorey on each object so a re-export "
                         "keeps the same ids."),
    )

    def header(body):
        box = QtWidgets.QWidget(body)
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QtWidgets.QLabel(tr("IFC file"), box))
        row = QtWidgets.QHBoxLayout()
        state.path = QtWidgets.QLineEdit(path, box)
        state.path.setObjectName("FoamCADIfcPath")
        state.path.setPlaceholderText(tr("where the .ifc file and its .report.json are written"))
        browse = QtWidgets.QPushButton(tr("Browse..."), box)
        browse.setObjectName("FoamCADIfcBrowse")
        row.addWidget(state.path, 1)
        row.addWidget(browse)
        layout.addLayout(row)
        layout.addWidget(QtWidgets.QLabel(tr("Objects"), box))
        table = QtWidgets.QTableWidget(len(candidates), 4, box)
        table.setObjectName("FoamCADIfcObjects")
        table.setHorizontalHeaderLabels([tr("Export"), tr("Object"), tr("IFC class"), tr("Storey")])
        table.setMaximumHeight(170)
        table.horizontalHeader().setStretchLastSection(True)
        for r, cand in enumerate(candidates):
            tick = QtWidgets.QTableWidgetItem()
            tick.setFlags(tick.flags() | QtCore.Qt.ItemIsUserCheckable)
            tick.setCheckState(QtCore.Qt.Checked)
            table.setItem(r, 0, tick)
            name = QtWidgets.QTableWidgetItem(cand["label"])
            name.setFlags(name.flags() & ~QtCore.Qt.ItemIsEditable)
            table.setItem(r, 1, name)
            combo = QtWidgets.QComboBox()
            combo.addItems(CLASS_CHOICES)
            current = cand["ifc_class"] if cand["ifc_class"] in CLASS_CHOICES else PROXY_CHOICE
            combo.setCurrentText(current)
            combo.setToolTip(cand["mapping"])
            table.setCellWidget(r, 2, combo)
            storey = QtWidgets.QComboBox()  # A5-37: the model's levels, still typeable
            storey.setEditable(True)
            storey.addItems([""] + storeys)
            storey.setCurrentText(cand["storey"] or "")
            table.setCellWidget(r, 3, storey)
            state.classes[cand["name"]] = combo
            state.storeys[cand["name"]] = storey
        layout.addWidget(table)
        state.table = table
        layout.addWidget(QtWidgets.QLabel(tr("Storey elevations (mm; blank: computed)"), box))
        rows = elevation_rows(storeys, stored_elevations, levels) + [("", "")] * 2
        elevations = QtWidgets.QTableWidget(len(rows), 2, box)
        elevations.setObjectName("FoamCADIfcStoreyElevations")
        elevations.setHorizontalHeaderLabels([tr("Storey"), tr("Elevation")])
        elevations.setMaximumHeight(130)
        elevations.horizontalHeader().setStretchLastSection(True)
        for r, (name, mm) in enumerate(rows):
            elevations.setItem(r, 0, QtWidgets.QTableWidgetItem(name))
            elevations.setItem(r, 1, QtWidgets.QTableWidgetItem(mm))
        layout.addWidget(elevations)
        state.elevations = elevations
        suggest = QtWidgets.QPushButton(tr("Suggest classes"), box)
        suggest.setObjectName("FoamCADIfcSuggest")
        suggest.setToolTip(tr("Propose a class for every row still on '(no class: proxy)' from its label and "
                           "proportions (IFC Auto-Classify; nothing is stored until Done)"))
        suggest.setEnabled(bool(candidates))
        layout.addWidget(suggest)
        state.note = QtWidgets.QLabel(
            "" if candidates else tr("No solids to export: this document has no top-level shape with faces."), box)
        state.note.setObjectName("FoamCADIfcNote")
        state.note.setWordWrap(True)
        layout.addWidget(state.note)

        def browse_clicked():
            try:
                from .options_host import file_dialog  # noqa: PLC0415
            except ImportError:
                from options_host import file_dialog  # type: ignore  # noqa: PLC0415
            import os  # noqa: PLC0415
            chosen = file_dialog("save", box, tr("IFC file"), "IFC (*.ifc)", key="ifc",
                                 name=os.path.basename(state.path.text()))
            if chosen:
                state.path.setText(chosen)

        def suggest_clicked():
            def done(result):
                report = next((a.payload for a in getattr(result, "artifacts", ()) if a.kind == "ifc_classify"),
                              None)
                picked = suggested_classes(report, table_rows())
                for name, ifc_class in picked.items():
                    state.classes[name].setCurrentText(ifc_class)
                    rule = next((o["rule"] for o in report["objects"] if o["object"] == name), "")
                    state.classes[name].setToolTip(tr("suggested: {rule}").format(rule=rule))
                state.note.setText(
                    (tr("%d class suggested from labels and proportions; change any, then Done.") if len(picked) == 1
                     else tr("%d classes suggested from labels and proportions; change any, then Done."))
                    % len(picked) if picked
                    else tr("No row on the proxy choice fits a building class."))

            call(invoke, "PUB.IFC_CLASSIFY", done, apply=False)

        browse.clicked.connect(browse_clicked)
        suggest.clicked.connect(suggest_clicked)
        state.path.returnPressed.connect(lambda: _dock() and _dock()._foamcad_apply())
        return box

    def _dock():
        return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def table_rows():
        out = []
        for r, cand in enumerate(candidates):
            out.append({
                "name": cand["name"],
                "include": state.table.item(r, 0).checkState() == QtCore.Qt.Checked,
                "ifc_class": state.classes[cand["name"]].currentText(),
                "storey": state.storeys[cand["name"]].currentText(),
                "default_class": cand["ifc_class"] if cand["ifc_class"] in CLASS_CHOICES else PROXY_CHOICE,
                "default_storey": cand["storey"] or "",
            })
        return out

    def refused(message):
        user_error(tr("[FoamCAD] IFC Export: %s\n") % message)
        return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=message,
                               artifacts=())

    def elevation_table():
        table = state.elevations
        return [tuple((table.item(r, c).text() if table.item(r, c) is not None else "") for c in (0, 1))
                for r in range(table.rowCount())]

    def apply(values):
        try:
            values = dict(values, storey_elevations=elevations_text(elevation_table()))
            params = export_params(values, state.path.text(), table_rows())
        except ValueError as exc:
            return refused(str(exc))

        def done(result):
            text, failed = export_outcome_text(result)
            if not text:
                return
            # BUG-4279: after the Options dock has closed and reset the status prompt, as the other exports do.
            say = user_error if failed else user_warning if left_out_text(result) else user_message
            QtCore.QTimer.singleShot(0, lambda: say(text))
            for artifact in result.artifacts if not failed else ():
                if artifact.kind == "ifc_export":
                    QtCore.QTimer.singleShot(0, lambda payload=artifact.payload: show_ifc_report(payload))

        try:
            from .commands_publish import invoke_background  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat module path
            from commands_publish import invoke_background  # type: ignore  # noqa: PLC0415
        return invoke_background(OP, then=done, **params)

    dock = show_options(
        TOOL_ID, "IFC Export", fields, apply, header=header,
        instructions=(tr("Writes the IFC building subset (project, site, building, storeys, elements) with a "
                      "report of what was lost. Pick a class and storey per object; unclassified solids "
                      "become IfcBuildingElementProxy. Enter writes; Esc cancels and writes nothing.")),
        prompt=tr("Pick a class and storey per object, then Enter."))
    if dock is not None:
        dock._foamcad_ifc_state = state
    return dock


class PublishIfc(_FoamCADCommand):
    operation_id = "PUB.IFC_EXPORT"
    menu_text = "IFC Export..."
    tool_tip = (
        "Write the model as an IFC building subset: project, site, building and storeys, elements with "
        "an IFC class, large-coordinate placement, shared geometry for repeated parts, property sets and "
        "classification, stable GlobalIds. Solids without a BIM class are written as "
        "IfcBuildingElementProxy; a report lists every object and what was lost."
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        show_ifc_panel()


COMMANDS: dict[str, type] = {"FoamCAD_PublishIfc": PublishIfc}
