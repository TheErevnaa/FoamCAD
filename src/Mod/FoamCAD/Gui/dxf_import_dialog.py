# SPDX-License-Identifier: LGPL-2.1-or-later
"""P2.1 / IO-1: the Import DXF options panel.

One panel (the stock options dock): a file row, the layer list, a live "N closed regions, M open chains"
summary with the closed regions listed (untick one to leave it out of the extrusion), then the plane, offset,
sketch name, units and the optional extrusion (with its name); the merge tolerance, scale, anchor, open-chain
handling, sketch position and region object are in the Advanced drawer. The summary comes from ``foamcad.cad.dxf_import.preview_dxf`` (pure; the document is not
touched while the panel is open). Done runs ``SKETCH.IMPORT.DXF`` through ``commands.invoke``: one command,
one undo step. Enter commits, Esc cancels (the options host owns both).

The pure helpers (``summary_text``, ``import_params``) take plain values so the unit tests can run them
without Qt.
"""

from __future__ import annotations

from types import SimpleNamespace
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr, trn
    from .drafting_panels import FieldRefusal, name_problem
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]
    from drafting_panels import FieldRefusal, name_problem  # type: ignore[no-redef]

OP = "SKETCH.IMPORT.DXF"
TOOL_ID = "ImportDXF"
UNIT_CHOICES = ("auto", "mm", "cm", "m", "in", "ft")
PLANES = ("XY", "XZ", "YZ")
FACE = "Selected face"
#: P24 lane 3-C (BUG-2769): the "Region object" choices; auto keeps the operation's default (a region object
#: without an extrusion, none with one).
SYNC_CHOICES = ("auto", "yes", "no")


# ------------------------------------------------------------------ pure helpers


def summary_text(report):
    """The line under the file row, from a ``preview_dxf`` report."""
    if report.get("error"):
        return report["error"]
    regions, chains = report["closed_regions"], report["open_chains"]
    text = tr("{regions}, {chains}").format(regions=trn("%d closed region", "%d closed regions", regions) % regions,
                                         chains=trn("%d open chain", "%d open chains", chains) % chains)
    if chains and report.get("open_gap_mm") and report.get("open_chains_as", "construction") == "construction":
        # BUG-3874: open chains import as construction lines (hidden outside sketch edit); say what closes them
        text += tr(" (construction lines; gap {gap:.4g} mm: a merge tolerance of {tol:.4g} mm closes it)").format(
            gap=report["open_gap_mm"], tol=report["open_gap_mm"] * 1.01)
    if report.get("holes"):
        text += trn(" (%d hole)", " (%d holes)", report["holes"]) % report["holes"]
    if report.get("healed_gaps"):
        text += trn("; %d gap healed", "; %d gaps healed", report["healed_gaps"]) % report["healed_gaps"]
    if report.get("overlapping_loops"):
        # BUG-472: crossing or touching outlines are cut into the cells they make.
        text += trn("; %d overlapping outline split into regions", "; %d overlapping outlines split into regions",
                    report["overlapping_loops"]) % report["overlapping_loops"]
    return text


def unsupported_text(report):
    """What was counted but not imported and what the reader noted (BUG-4864), or ''."""
    items = report.get("unsupported") or {}
    lines = list(report.get("notes") or ())
    if items:
        lines.insert(0, tr("Not imported: {items}").format(
            items=", ".join("%d %s" % (n, k) for k, n in sorted(items.items()))))  # i18n-ok: count + DXF entity type
    return "\n".join(lines)


def layer_label(name, count, hidden):
    return "%s (%d)" % (name, count) + (tr(", off in the drawing") if hidden else "")


def region_label(row):
    holes = row["holes"]
    text = tr("Region %d: %.6g mm²%s") % (row["index"] + 1, row["area"],
                                         (trn(", %d hole", ", %d holes", holes) % holes) if holes else "")
    # BUG-4829: equal regions are told apart by where their middle is in the drawing
    return text + tr(", centre {x:.5g}, {y:.5g}").format(x=row["center"][0] + 0.0, y=row["center"][1] + 0.0)


def _mm(value):
    from foamcad.facade import Quantity  # noqa: PLC0415

    return value if isinstance(value, Quantity) else Quantity(float(value), "mm")


def import_params(values, path, layers=None, regions=None, support=None, document=None):
    """Facade parameters for the panel's values.

    ``layers`` is the ticked layer names (None = all), ``regions`` the ticked region indices (None = all),
    ``support`` (object name, 1-based face) for the "Selected face" plane, ``document`` the name of the document
    the face is in (it names the face in ``support_ref``). A name the document would change is refused
    (``FieldRefusal``, shown beside its field); an empty name takes the operation's default.
    """
    params = {"file": path, "units": values["units"]}
    for key in ("name", "extrude_name"):
        text = str(values.get(key) or "").strip()
        problem = name_problem(text)
        if problem:
            raise FieldRefusal(key, problem)
        if text and (key == "name" or values["extrude"]):
            params[key] = text
    if values["plane"] == FACE:
        if support is None:
            raise ValueError(tr("Select a planar face first, or choose XY, XZ or YZ."))
        params["support"], params["support_face"] = support
        if document:
            params["support_ref"] = {"schema": "foamcad.support-reference.v1", "document": document,
                                     "object": support[0], "subelement": "Face%d" % support[1]}
    else:
        params["plane"] = values["plane"]
        position = values.get("position") or (0.0, 0.0, 0.0)
        if any(abs(float(c)) > 1e-12 for c in position):
            params["position"] = [_mm(c) for c in position]
    offset = values.get("offset") or 0.0
    if float(getattr(offset, "value", offset)):
        params["offset"] = _mm(offset)
    if layers is not None:
        params["layers"] = list(layers)
    params["tolerance"] = values["tolerance"]
    if values["scale"] != 1.0:
        params["scale"] = values["scale"]
    params["anchor"] = values["anchor"]
    if values["anchor"] != "origin" or values["origin_x"] or values["origin_y"]:
        params["origin"] = [values["origin_x"], values["origin_y"]]
    params["open_chains"] = values["open_chains"]
    sync = values.get("sync_regions", "auto")
    if sync in ("yes", "no"):
        params["sync_regions"] = sync == "yes"
    if values["extrude"]:
        if regions is not None and not regions:
            raise ValueError(tr("Tick at least one closed region to extrude."))
        params.update(extrude=True, extrude_distance=values["distance"],
                      extrude_operation=values["operation"], extrude_direction=values["direction"],
                      extrude_symmetric=bool(values["symmetric"]))
        if regions is not None:
            params["extrude_regions"] = list(regions)
        if values["operation"] == "cut" and values.get("target") not in (None, "", "(support)"):
            params["extrude_target"] = values["target"]
    return params


# ------------------------------------------------------------------ Qt side (needs a GUI session)


def choose_file(parent=None):  # pragma: no cover - GUI
    from .options_host import file_dialog  # noqa: PLC0415 - PLAN-021 2C.5: opens where the last DXF was

    path = file_dialog("open", parent, tr("Import DXF"),
                       "AutoCAD drawings (*.dxf *.DXF *.dwg *.DWG);;All files (*)", key="dxf")
    return path or None


def selected_planar_face():  # pragma: no cover - GUI
    """(object name, 1-based face index) of the single selected planar face, else None."""
    import FoamGui  # noqa: PLC0415

    picks = [(item.Object, sub) for item in FoamGui.Selection.getSelectionEx() for sub in item.SubElementNames
             if sub.startswith("Face")]
    if len(picks) != 1:
        return None
    obj, sub = picks[0]
    try:
        face = obj.Shape.getElement(sub)
        if type(face.Surface).__name__ != "Plane":
            return None
        return obj.Name, int(sub[4:])
    except Exception:  # noqa: BLE001 - a non-shape object is simply not a face pick
        return None


def solid_names(document):  # pragma: no cover - GUI
    return [o.Name for o in document.Objects if hasattr(o, "Shape") and o.Shape.Solids
            and not o.InList and o.TypeId != "Part::Feature" or (hasattr(o, "Shape") and o.Shape.Solids
                                                                 and o.TypeId.startswith("Part::Box"))]


def _checked(item):  # pragma: no cover - GUI
    from PySide import QtCore  # noqa: PLC0415

    return item.checkState() == QtCore.Qt.Checked


class _State:
    """What the header widget holds between previews."""

    def __init__(self, path):
        self.path = path
        self.report = {}
        self.layer_list = None
        self.region_list = None
        self.summary = None
        self.unsupported = None
        self.file_edit = None
        self.layers_seen = False

    def ticked_layers(self):
        if self.layer_list is None or self.layer_list.count() == 0:
            return None
        names = [self.layer_list.item(i).data(0x0100) for i in range(self.layer_list.count())
                 if _checked(self.layer_list.item(i))]
        total = self.layer_list.count()
        return None if len(names) == total else names

    def ticked_regions(self):
        if self.region_list is None or self.region_list.count() == 0:
            return None
        ticked = [i for i in range(self.region_list.count()) if _checked(self.region_list.item(i))]
        return None if len(ticked) == self.region_list.count() else ticked


def _fill(state, report):  # pragma: no cover - GUI
    from PySide import QtCore  # noqa: PLC0415

    state.report = report
    state.summary.setText(summary_text(report))
    state.unsupported.setText(unsupported_text(report))
    state.unsupported.setVisible(bool(state.unsupported.text()))
    if not state.layers_seen and report.get("layers"):
        state.layers_seen = True
        state.layer_list.blockSignals(True)
        state.layer_list.clear()
        from PySide import QtWidgets  # noqa: PLC0415
        for name, count in sorted(report["layers"].items()):
            hidden = name in report.get("hidden_layers", ())  # BUG-4864: off or frozen starts unticked
            item = QtWidgets.QListWidgetItem(layer_label(name, count, hidden))
            item.setData(0x0100, name)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Unchecked if hidden else QtCore.Qt.Checked)
            state.layer_list.addItem(item)
        state.layer_list.blockSignals(False)
    ticked = {i for i in range(state.region_list.count()) if _checked(state.region_list.item(i))}
    previous = state.region_list.count()
    state.region_list.blockSignals(True)
    state.region_list.clear()
    from PySide import QtWidgets  # noqa: PLC0415
    for row in report.get("regions", []):
        item = QtWidgets.QListWidgetItem(region_label(row))
        item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
        keep = (row["index"] in ticked) if previous == len(report["regions"]) and previous else True
        item.setCheckState(QtCore.Qt.Checked if keep else QtCore.Qt.Unchecked)
        state.region_list.addItem(item)
    state.region_list.blockSignals(False)


def open_dialog(path=None):  # pragma: no cover - GUI
    """Open the Import DXF panel; ``path`` skips the file chooser."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    from foamcad.cad.dxf_import import preview_dxf  # noqa: PLC0415
    from foamcad.cad.units import to_mm  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415
    from .options_host import OptionField, _qt, show_options  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    if document is None:
        user_error(tr("[FoamCAD] Import DXF: open or create a document first\n"))
        return None
    path = path or choose_file(FoamGui.getMainWindow())
    if not path:
        return None
    support = selected_planar_face()
    solids = ["(support)"] + [o.Name for o in document.Objects
                              if hasattr(o, "Shape") and getattr(o.Shape, "Solids", None) and not o.InList]
    state = _State(path)
    QtCore, QtGui, QtWidgets = _qt()

    fields = (
        OptionField("plane", "Sketch plane", "choice", FACE if support else "XY",
                    ((FACE,) if support else ()) + PLANES,
                    help="Global plane, or the planar face selected when the panel was opened", remember=False),
        OptionField("offset", "Offset", default=0.0, remember=False,
                    help="Stand the sketch off its plane or face along the normal, mm"),
        OptionField("name", "Sketch name", "text", "DXFSketch", remember=False,
                    help="Letters, digits and _; empty takes DXFSketch"),
        OptionField("units", "Units", "choice", "auto", UNIT_CHOICES,
                    help="auto reads the file's $INSUNITS; a file with no units needs an explicit choice"),
        OptionField("extrude", "Extrude closed regions", "bool", False,
                    help="Extrude the ticked regions in the same step"),
        OptionField("distance", "Distance", default=10.0, minimum=0.001, maximum=1.0e6),
        OptionField("operation", "Operation", "choice", "cut" if support else "add", ("add", "cut"),
                    help="add makes a new solid; cut removes it from the target solid"),
        OptionField("direction", "Direction", "choice", "auto", ("auto", "normal", "reverse"),
                    help="auto: along the sketch normal for add, into the material for cut", remember=False),
        OptionField("symmetric", "Both sides", "bool", False, help="Extrude both sides; Distance is the total"),
        OptionField("target", "Cut target", "choice", "(support)", tuple(solids),
                    help="Solid a cut removes material from", remember=False),
        OptionField("extrude_name", "Extrusion name", "text", "", remember=False,
                    help="Name of the extrusion (or the cut); empty takes DXFExtrude (DXFCut)"),
        OptionField("tolerance", "Merge tolerance", default=0.01, minimum=1e-6, maximum=1000.0, group="Advanced",
                    help="Endpoints closer than this are joined; shorter entities are dropped; gaps up to it heal"),
        OptionField("scale", "Extra scale", "number", 1.0, minimum=1e-6, maximum=1e6, group="Advanced",
                    help="Applied on top of the unit conversion"),
        OptionField("anchor", "Anchor", "choice", "origin", ("origin", "center", "min"), group="Advanced",
                    help="Which drawing point lands on the origin offset below"),
        OptionField("origin_x", "Origin X", default=0.0, minimum=-1.0e6, group="Advanced"),
        OptionField("origin_y", "Origin Y", default=0.0, minimum=-1.0e6, group="Advanced"),
        OptionField("open_chains", "Open chains", "choice", "construction", ("construction", "model"),
                    group="Advanced", help="construction keeps open chains out of the regions"),
        OptionField("position", "Sketch position", "pick", (0.0, 0.0, 0.0), kinds=("Point",), group="Advanced",
                    remember=False, help="Where the sketch's origin sits, mm (XY, XZ or YZ plane only)"),
        OptionField("sync_regions", "Region object", "choice", "auto", SYNC_CHOICES, group="Advanced",
                    remember=False,
                    help="A region object of the closed outlines: auto makes one only when nothing is extruded"),
    )

    def header(body):
        box = QtWidgets.QWidget(body)
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        state.file_edit = QtWidgets.QLineEdit(path, box)
        state.file_edit.setReadOnly(True)
        state.file_edit.setObjectName("FoamCADDxfFile")
        state.file_edit.setAccessibleName(tr("File"))
        browse = QtWidgets.QPushButton(tr("Browse..."), box)
        browse.setObjectName("FoamCADDxfBrowse")
        row.addWidget(state.file_edit, 1)
        row.addWidget(browse)
        layout.addLayout(row)
        state.summary = QtWidgets.QLabel("", box)
        state.summary.setObjectName("FoamCADDxfSummary")
        state.summary.setWordWrap(True)
        state.unsupported = QtWidgets.QLabel("", box)
        state.unsupported.setObjectName("FoamCADDxfUnsupported")
        state.unsupported.setWordWrap(True)
        layout.addWidget(state.summary)
        layout.addWidget(state.unsupported)
        layout.addWidget(QtWidgets.QLabel(tr("Layers"), box))
        state.layer_list = QtWidgets.QListWidget(box)
        state.layer_list.setObjectName("FoamCADDxfLayers")
        state.layer_list.setAccessibleName(tr("Layers"))
        state.layer_list.setMaximumHeight(90)
        layout.addWidget(state.layer_list)
        layout.addWidget(QtWidgets.QLabel(tr("Closed regions"), box))
        state.region_list = QtWidgets.QListWidget(box)
        state.region_list.setObjectName("FoamCADDxfRegions")
        state.region_list.setAccessibleName(tr("Closed regions"))
        state.region_list.setMaximumHeight(90)
        layout.addWidget(state.region_list)

        def browse_clicked():
            chosen = choose_file(box)
            if chosen:
                state.path = chosen
                state.file_edit.setText(chosen)
                state.layers_seen = False
                dock = _dock()
                if dock is not None and dock._foamcad_request_preview is not None:
                    dock._foamcad_request_preview()

        browse.clicked.connect(browse_clicked)
        for widget in (state.layer_list, state.region_list):
            widget.itemChanged.connect(lambda *_: (_dock() or SimpleNamespace(_foamcad_request_preview=lambda: None))
                                       ._foamcad_request_preview())
        return box

    def _dock():
        return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def plan_options(values):
        return dict(units=values["units"], scale=values["scale"], tolerance=to_mm(values["tolerance"]),
                    layers=state.ticked_layers(), origin=(to_mm(values["origin_x"]), to_mm(values["origin_y"])),
                    anchor=values["anchor"], open_chains=values["open_chains"])

    def preview(values):
        first = not state.layers_seen
        report = preview_dxf(state.path, **plan_options(values))
        _fill(state, report)
        if first and report.get("hidden_layers"):  # read again without the layers just listed unticked
            report = preview_dxf(state.path, **plan_options(values))
            _fill(state, report)
        ok = not report.get("error")
        return SimpleNamespace(status="PLANNED" if ok else "REJECTED", succeeded=ok, needs_review=False,
                               message=summary_text(report), artifacts=())

    def apply(values):
        try:
            params = import_params(values, state.path, state.ticked_layers(), state.ticked_regions(), support,
                                   document.Name)
        except FieldRefusal as exc:
            from .options_host import FieldError  # noqa: PLC0415

            raise FieldError(exc.field, exc.text) from exc  # D9: refused beside its field
        except ValueError as exc:
            user_error(tr("[FoamCAD] Import DXF: %s\n") % kernel_words(exc))
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())
        def done(result):   # 2D.2: once its worker ends
            if result is not None and result.succeeded:
                try:
                    FoamGui.SendMsgToActiveView("ViewFit")
                except Exception:  # noqa: BLE001 - no view is not a failed import
                    pass

        return invoke(OP, then=done, **params)

    dock = show_options(
        TOOL_ID, "Import DXF", fields, apply, preview=preview, header=header,
        instructions=tr("Imports the drawing as a sketch. Closed outlines become regions (a loop inside a loop "
                        "is a hole); Done adds one undo step, Esc cancels."),
        prompt=tr("Set the options, check the preview, then Done."))
    if dock is not None:
        dock._foamcad_dxf_state = state
        dock._foamcad_preview()
    return dock
