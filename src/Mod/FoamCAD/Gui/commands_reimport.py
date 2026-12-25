# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1884: Update from File -- reimport a STEP part or a DXF sketch and see what happens to its associations first.

The card is a plain Qt dialog over ``DOC.REIMPORT.STEP`` / ``DOC.REIMPORT.DXF`` (nothing here edits a shape).
Preview runs the operation in ``PREVIEW_ONLY`` on the facade's disposable clone, so the table is exactly what
Update would do: every mate, drawing dimension, sketch constraint and feature that hangs on the object is listed
as kept, moved, ambiguous or lost (C3 identity), semantic regions come from the reconciliation report, and the
model is untouched until Update. Update is one undo step; Esc or Close leaves the model as it was.

The pure helpers (``table_rows``, ``summary_text``, ``region_lines``, ``reimport_params``) take plain data so the
unit tests run without Qt.
"""

from __future__ import annotations

import os
import re

import FoamApp
import FoamGui
from foamcad.facade.envelope import ExecutionMode

try:
    from .commands import _FoamCADCommand, invoke, when_done
    from . import assembly_card_host as card_host
except ImportError:  # pragma: no cover - standalone adapter audits
    from commands import _FoamCADCommand, invoke, when_done
    import assembly_card_host as card_host
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]

OP_STEP = "DOC.REIMPORT.STEP"
OP_DXF = "DOC.REIMPORT.DXF"
UNMAPPED = (("Suspend what has no single match", "suspend"), ("Also remove joints without a match", "remove"),
            ("Refuse the update", "refuse"))
UNITS = ("auto", "mm", "cm", "m", "in", "ft")  # i18n-ok: values sent to the facade
ANCHORS = ("origin", "center", "min")  # i18n-ok: values sent to the facade
OPEN_CHAINS = ("construction", "model")  # i18n-ok: values sent to the facade
_STATUS_WORD = {"kept": "Kept", "moved": "Moved", "ambiguous": "Ambiguous", "lost": "Lost"}
_KIND_WORD = {"mate": "Mate", "dimension": "Dimension", "feature": "Feature", "constraint": "Constraint",
              "geometry": "Sketch geometry"}

#: The path the next Browse takes instead of opening the file dialog (BUG-1843 pattern): the native OS dialog
#: cannot be driven by a test harness or an accessibility client.
_INJECTED_PATH: list = []


def inject_path(path: str) -> None:
    """Make the next Browse answer *path*, as if it had been typed in the file dialog."""
    _INJECTED_PATH[:] = [str(path)]


# ------------------------------------------------------------------ pure helpers

def operation_for(path: str, is_sketch: bool):
    """(operation id, problem) for a file and the kind of object chosen."""
    ext = os.path.splitext(str(path))[1].lower()
    if ext in (".step", ".stp"):
        return (OP_STEP, "") if not is_sketch else (None, tr("A STEP file updates an imported solid, not a sketch."))
    if ext in (".dxf", ".dwg"):
        return (OP_DXF, "") if is_sketch else (None, tr("A DXF file updates a sketch, not a solid."))
    return None, tr("Choose a .step/.stp file (for a solid) or a .dxf file (for a sketch).")


def reimport_params(operation, target, path, values):
    """Facade parameters for the card's values (``values`` is the dict ``collect`` builds)."""
    params = {"target": target, "unmapped": values["unmapped"], "tolerance": values["tolerance"]}
    if operation == OP_STEP:
        params["path"] = path
        if values.get("solid"):
            params["solid"] = int(values["solid"])
        if values.get("step_scale") is not None:  # F-9-9: only one that was changed; else that of the last import
            params["scale"] = values["step_scale"]
        return params
    params["file"] = path
    params["units"] = values["units"]
    params["anchor"] = values["anchor"]
    params["open_chains"] = values["open_chains"]
    # BUG-4762: always given, as a setting left out is that of the last import (no layers: all of them)
    params["scale"] = values["scale"]
    if values.get("origin") is not None:
        params["origin"] = list(values["origin"])
    params["layers"] = list(values["layers"])
    params["sync_regions"] = bool(values.get("sync_regions", True))
    return params


def table_rows(report):
    """[(kind word, reference, status word, detail, status)] from a ``reimport_report`` payload."""
    rows = []
    for key in ("mates", "dimensions", "features", "geometry", "constraints"):
        for row in report.get(key, ()):
            status = row["status"]
            detail = row.get("reason") or ""
            if row["kind"] == "mate":
                if status == "moved":
                    detail = tr("connector {connector}: {start} -> {end}").format(
                        connector=row['connector'], start=row['from'], end=row['to'])
                elif status == "ambiguous":
                    names = ", ".join(c["element"] for c in row["candidates"])
                    detail = tr("connector {connector} fits several faces ({names}); the mate is suspended until you "
                                "pick one with Repair joint").format(connector=row['connector'], names=names)
                elif status == "lost":
                    detail = tr("connector {connector} has no match; the mate is suspended").format(
                        connector=row['connector'])
                else:
                    detail = tr("connector {connector}").format(connector=row['connector'])
            elif row["kind"] == "dimension":
                if status == "moved":
                    detail = tr("now follows {target}").format(target=row['to'])
                elif status == "ambiguous":
                    detail = tr("candidates {names}; flagged for review").format(
                        names=", ".join(row.get("candidates") or []))
                elif status == "lost":
                    detail = tr("{reason}; flagged DANGLING").format(reason=row.get("reason") or tr("edge gone"))
            elif row["kind"] == "geometry" and row.get("to"):
                detail = (detail + " " if detail else "") + "-> " + ", ".join(row["to"])
            rows.append((tr(_KIND_WORD[row["kind"]]), row["reference"], tr(_STATUS_WORD[status]), detail, status))
    return rows


def plain_refusal(why) -> str:
    """D-B027-6: the operation's refusal in the card's words: no operation id, the Solid in file field by its label."""
    text = re.sub(r"^[A-Z][A-Z0-9_]*(\.[A-Z0-9_]+)+: ", "", str(why))
    text = re.sub(r"pass solid=1\.\.(\d+)", lambda m: tr("set Solid in file to a number from 1 to {n}").format(
        n=m.group(1)), text)
    return re.sub(r"solid must be 1\.\.(\d+)", lambda m: tr("Solid in file must be a number from 1 to {n}").format(
        n=m.group(1)), text)


def summary_text(report, preview):
    s = report["summary"]
    lead = tr("Preview (the model is not changed): ") if preview else tr("Updated: ")
    old, new = report["old"], report["new"]
    if "volume_mm3" in old:
        geo = tr("volume {volume_mm3:g} -> {volume_mm32:g} mm3, faces {faces} -> {faces2}. ").format(
                  volume_mm3=old['volume_mm3'], volume_mm32=new['volume_mm3'], faces=old['faces'], faces2=new['faces'])
    else:
        geo = tr("entities {geometry} -> {geometry2}. ").format(geometry=old['geometry'], geometry2=new['geometry'])
    return (tr("{lead}{geo}{kept} kept, {moved} moved, {ambiguous} ambiguous, {lost} lost.{value}").format(
                lead=lead,
                geo=geo,
                kept=s['kept'],
                moved=s['moved'],
                ambiguous=s['ambiguous'],
                lost=s['lost'],
                value=tr(" Ambiguous and lost ones are never re-attached by guess.")
                if s["ambiguous"] or s["lost"] else ""))


def region_lines(artifacts):
    """What the facade's reconciliation says about named regions, or one line saying there are none."""
    found = next((a.payload for a in artifacts if a.kind == "reconciliation"), None)
    if not found:
        return [tr("Regions: no named regions are affected.")]
    s = found.get("summary", {})
    lines = [tr("Regions: {get} kept or moved, {get2} need review, {get3} could not be mapped.").format(
                 get=s.get('accepted', 0), get2=s.get('requires_review', 0), get3=s.get('invalidated', 0))]
    for outcome in found.get("outcomes", ()):
        if outcome.get("outcome") != "accepted":
            lines.append(tr("Region {sem_id}: {outcome} ({notes})").format(
                sem_id=outcome.get('sem_id'), outcome=outcome.get('outcome'),
                notes='; '.join(outcome.get('notes', ())) or tr('see the reconciliation report')))
    return lines


def _artifact(result, kind):
    return next((a.payload for a in (result.artifacts if result is not None else ()) if a.kind == kind), None)


# ------------------------------------------------------------------ the card

def _candidates(doc):
    """[(label, name, is_sketch, source file)] of the objects Update from File can act on."""
    found = []
    for obj in doc.Objects:
        if obj.TypeId == "Part::Feature" and getattr(obj, "Shape", None) is not None and not obj.Shape.isNull() \
                and obj.Shape.Faces:
            found.append((tr("{label} (imported solid)").format(label=obj.Label), obj.Name, False,
                          getattr(obj, "ImportSource", "")))
        elif obj.TypeId.startswith("Sketcher::SketchObject"):
            found.append((tr("{label} (sketch)").format(label=obj.Label), obj.Name, True,
                          getattr(obj, "ImportSource", "")))
    return found


def default_target(items) -> int:
    """D-B027-7: with nothing picked, the newest object that remembers its file (the last import), else the first."""
    return next((index for index in range(len(items) - 1, -1, -1) if items[index][3]), 0)


def _choose_file(start):  # pragma: no cover - GUI
    if _INJECTED_PATH:
        return _INJECTED_PATH.pop()
    try:
        from .options_host import file_dialog
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import file_dialog  # type: ignore[no-redef]

    return file_dialog("open", FoamGui.getMainWindow(), tr("Update from file"),
                       "STEP or DXF (*.step *.stp *.dxf *.dwg);;STEP (*.step *.stp);;DXF (*.dxf *.dwg)",
                       key="cad", name=start)


def _dispatch(run, operation, mode, params):
    """Run *operation* through *run* with its id spelled out, so the GUI coverage audit sees both routes."""
    _run = run
    if operation == OP_DXF:
        return _run("DOC.REIMPORT.DXF", mode, params)
    return _run("DOC.REIMPORT.STEP", mode, params)


def reimport_card(document, preselect=None, run=None):
    """Open the card. ``run(operation, mode, params)`` defaults to the GUI facade (``invoke``)."""
    from PySide6 import QtCore, QtWidgets

    from foamcad.publish.reimport import import_settings, step_scale
    try:
        from .options_host import set_exact
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import set_exact  # type: ignore[no-redef]

    run = run or (lambda operation, mode, params: invoke(
        operation, **({"mode": mode} if mode is not None else {}), **params))
    dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADReimportCard")
    dialog.setWindowTitle(tr("Update from file"))
    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    dialog.resize(760, 560)
    layout = QtWidgets.QVBoxLayout(dialog)
    form = QtWidgets.QFormLayout()
    layout.addLayout(form)

    def named(widget, name):
        widget.setObjectName(name)
        widget.setAccessibleName(name)
        return widget

    target = named(QtWidgets.QComboBox(dialog), "FoamCADReimportTarget")
    items = _candidates(document)
    for object_label, name, is_sketch, source in items:
        target.addItem(object_label, (name, is_sketch, source))  # i18n-ok: the object's own label
    for index in range(target.count()):
        if preselect and target.itemData(index)[0] == preselect:
            target.setCurrentIndex(index)
    if not preselect:
        target.setCurrentIndex(default_target(items))  # D-B027-7
    form.addRow(tr("Update"), target)
    file_row = QtWidgets.QHBoxLayout()
    file_edit = named(QtWidgets.QLineEdit(dialog), "FoamCADReimportFile")
    file_edit.setPlaceholderText(tr("The changed .step/.stp (solid) or .dxf (sketch) file"))
    browse = named(QtWidgets.QPushButton(tr("Browse..."), dialog), "FoamCADReimportBrowse")
    file_row.addWidget(file_edit)
    file_row.addWidget(browse)
    form.addRow(tr("From file"), file_row)
    unmapped = named(QtWidgets.QComboBox(dialog), "FoamCADReimportUnmapped")
    for label, value in UNMAPPED:
        unmapped.addItem(tr(label), value)
    form.addRow(tr("Ambiguous or lost"), unmapped)
    tol = named(number_spin_box(dialog), "FoamCADReimportTolerance")
    tol.setRange(0.0, 1000.0)
    tol.setDecimals(4)
    tol.setValue(0.01)
    tol.setSuffix(" mm")
    form.addRow(tr("Match tolerance"), tol)
    # STEP only
    solid = named(QtWidgets.QSpinBox(dialog), "FoamCADReimportSolid")
    solid.setRange(0, 9999)
    solid.setSpecialValueText(tr("the only solid"))
    form.addRow(tr("Solid in file"), solid)
    # DXF only, but for the scale
    units = named(_choice_combo(dialog), "FoamCADReimportUnits")
    units.addItems(UNITS)
    anchor = named(_choice_combo(dialog), "FoamCADReimportAnchor")
    anchor.addItems(ANCHORS)
    chains = named(_choice_combo(dialog), "FoamCADReimportOpenChains")
    chains.addItems(OPEN_CHAINS)
    scale = named(number_spin_box(dialog), "FoamCADReimportScale")
    scale.setRange(1e-9, 1e9)
    scale.setDecimals(6)
    scale.setValue(1.0)
    origin_x = named(number_spin_box(dialog), "FoamCADReimportOriginX")
    origin_y = named(number_spin_box(dialog), "FoamCADReimportOriginY")
    for box in (origin_x, origin_y):
        box.setRange(-1e6, 1e6)
        box.setDecimals(4)
        box.setSuffix(" mm")
    layers = named(QtWidgets.QLineEdit(dialog), "FoamCADReimportLayers")
    layers.setPlaceholderText(tr("Layer names, comma separated (empty: all)"))
    sync = named(QtWidgets.QCheckBox(tr("Refresh the sketch's region object"), dialog), "FoamCADReimportSync")
    sync.setChecked(True)
    dxf_rows = (("Drawing units", units), ("Anchor", anchor), ("Open chains", chains), ("Scale", scale),
                ("Origin X", origin_x), ("Origin Y", origin_y), ("Layers", layers), ("", sync))
    dxf_labels = []
    for label, widget in dxf_rows:
        form.addRow(tr(label), widget)
        dxf_labels.append((form.labelForField(widget), widget))

    summary = QtWidgets.QLabel(tr("Choose what to update and the changed file, then Preview."), dialog)
    summary.setObjectName("FoamCADReimportSummary")
    summary.setWordWrap(True)
    layout.addWidget(summary)
    table = named(QtWidgets.QTableWidget(0, 4, dialog), "FoamCADReimportTable")
    table.setHorizontalHeaderLabels([tr("What"), tr("Reference"), tr("Result"), tr("Detail")])
    table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    table.horizontalHeader().setStretchLastSection(True)
    layout.addWidget(table, 1)
    regions = QtWidgets.QLabel("", dialog)
    regions.setObjectName("FoamCADReimportRegions")
    regions.setWordWrap(True)
    layout.addWidget(regions)

    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    ok.setText(tr("Update"))
    ok.setObjectName("FoamCADReimportUpdate")
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr("Close"))
    preview_button = named(QtWidgets.QPushButton(tr("Preview"), dialog), "FoamCADReimportPreview")
    preview_button.setToolTip(tr("Show what stays, moves, is ambiguous or lost - without changing the model"))
    buttons.addButton(preview_button, QtWidgets.QDialogButtonBox.ActionRole)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    def current():
        return target.currentData() or (None, False, "")

    def fill(last):
        """BUG-4762: the settings the sketch was last (re)imported with; the plain ones when it has none."""
        for combo, word in ((units, last.get("units", "auto")), (anchor, last.get("anchor", "origin")),
                            (chains, last.get("open_chains", "construction"))):
            if combo.findText(word) < 0:
                combo.addItem(word)  # i18n-ok: a unit name given by command
            combo.setCurrentText(word)
        set_exact(tol, last.get("tolerance", 0.01))
        set_exact(scale, last.get("scale", 1.0))
        for box, number in zip((origin_x, origin_y), last.get("origin", (0.0, 0.0))):
            set_exact(box, number)
        layers.setText(", ".join(last.get("layers") or ()))

    def sync_kind():
        name, is_sketch, source = current()
        solid.setVisible(not is_sketch)
        form.labelForField(solid).setVisible(not is_sketch)
        for label, widget in dxf_labels:
            shown = is_sketch or widget is scale
            widget.setVisible(shown)
            if label is not None:
                label.setVisible(shown)
        if source and not file_edit.text():
            file_edit.setText(source)
        body = document.getObject(name) if name and not is_sketch else None
        fill(import_settings(document.getObject(name)) if is_sketch else
             {"scale": step_scale(body)[0]} if body is not None else {})
        dialog._foamcad_scale_shown = scale.value()

    def pick_file():
        name, _s, source = current()
        path = _choose_file(file_edit.text() or source or "")
        if path:
            file_edit.setText(path)

    def collect():
        name, is_sketch, _source = current()
        if name is None:
            dialog._foamcad_set_invalid(tr("There is nothing to update: import a STEP part or a DXF sketch first."))
            return None
        path = file_edit.text().strip()
        if not path:
            dialog._foamcad_set_invalid(tr("Choose the changed file."))
            return None
        operation, problem = operation_for(path, is_sketch)
        if operation is None:
            dialog._foamcad_set_invalid(problem)
            return None
        values = {"unmapped": unmapped.currentData(), "tolerance": _mm(tol.value()),
                  "solid": solid.value(), "step_scale": (
                      scale.value() if scale.value() != dialog._foamcad_scale_shown else None), "units": units.currentText(),
                  "anchor": anchor.currentText(), "open_chains": chains.currentText(), "scale": scale.value(),
                  "origin": (_mm(origin_x.value()), _mm(origin_y.value())),
                  "layers": [n.strip() for n in layers.text().split(",") if n.strip()], "sync_regions": sync.isChecked()}
        return operation, reimport_params(operation, name, path, values)

    def show(result, preview):
        report = _artifact(result, "reimport_report")
        metrics = _artifact(result, "preview_metrics") or {}
        failed = result is None or (preview and not metrics.get("would_succeed", False)) \
            or (not preview and not result.succeeded)
        table.setRowCount(0)
        if report is not None:
            for row in table_rows(report):
                index = table.rowCount()
                table.insertRow(index)
                for column, text in enumerate(row[:4]):
                    item = QtWidgets.QTableWidgetItem(text)
                    if row[4] in ("ambiguous", "lost"):
                        font = item.font()
                        font.setBold(True)
                        item.setFont(font)
                    table.setItem(index, column, item)
            text = " ".join([summary_text(report, preview)] + [note + "." for note in report.get("left_behind", ())])
        else:
            text = ""
        regions.setText("\n".join(region_lines(result.artifacts)) if result is not None else "")
        if failed:
            why = ((metrics.get("message") if preview else getattr(result, "message", ""))
                   or tr("the update was refused"))
            text = ((text + " ") if text else "") + (tr("It would be refused: ") if preview else tr("Refused: ")) \
                + plain_refusal(why)
        summary.setText(text)
        return not failed

    def do_preview():
        built = collect()
        if built is None:
            return
        operation, params = built
        try:
            result = _dispatch(run, operation, ExecutionMode.PREVIEW_ONLY, params)
        except Exception as exc:  # noqa: BLE001 - a refusal stays in the card
            dialog._foamcad_set_invalid(tr("Preview failed: {exc}").format(exc=kernel_words(exc)))
            return
        card_preview.start(result, previewed)   # BUG-4778: shown once its worker ends

    def previewed(result):
        dialog._foamcad_preview_ok = show(result, True)

    def do_update():
        built = collect()
        if built is None:
            return
        operation, params = built
        card_preview.cancel()
        try:
            result = _dispatch(run, operation, None, params)
        except Exception as exc:  # noqa: BLE001
            dialog._foamcad_set_invalid(tr("Update refused: {exc}").format(exc=kernel_words(exc)))
            return
        when_done(result, updated)   # 2D.2: shown once its worker ends

    def updated(result):
        if show(result, False):
            ok.setEnabled(False)
            preview_button.setEnabled(False)

    browse.clicked.connect(pick_file)
    target.currentIndexChanged.connect(lambda *_a: (file_edit.clear(), sync_kind()))
    card_preview = card_host.CardPreview(dialog, preview_button, summary.setText)
    preview_button.clicked.connect(do_preview)
    buttons.accepted.connect(lambda: dialog._foamcad_commit(do_update))
    card_host.adopt(dialog, summary, ok)
    sync_kind()
    dialog.show()
    dialog.raise_()
    return dialog


def _mm(value):
    from foamcad.facade.envelope import Quantity

    return Quantity(float(value), "mm")


class UpdateFromFile(_FoamCADCommand):
    operation_id = "DOC.REIMPORT.STEP"  # a literal: the registry audit reads it statically
    menu_text = "Update from File..."
    tool_tip = ("Re-read the changed STEP part or DXF sketch in place and preview which mates, drawing dimensions, "
                "constraints and regions stay, move, turn ambiguous or are lost, before anything changes")
    icon_key = "drawrefresh"

    def Activated(self):  # pragma: no cover - GUI
        doc = FoamApp.ActiveDocument
        picked = [o.Name for o in FoamGui.Selection.getSelection()]
        reimport_card(doc, picked[0] if picked else None)


COMMANDS = {"FoamCAD_UpdateFromFile": UpdateFromFile}


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
