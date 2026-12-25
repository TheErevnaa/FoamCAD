# SPDX-License-Identifier: LGPL-2.1-or-later
"""IO-2: the Export DXF dialog (Sketch tab New Sketch menu).

One panel in the Options dock (PLAN-021 A3-13): the output file (with a Browse button), the unit written, how construction geometry is
treated, the DXF release and the curve tolerance. OK runs ``SKETCH.EXPORT.DXF`` through ``commands.invoke``:
one command, nothing in the document changes. Enter commits, Esc cancels.

The pure helpers (``export_params``) take plain values so the unit tests can run them without Qt.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]

OP = "SKETCH.EXPORT.DXF"
TOOL_ID = "FoamCAD_ExportDxf"
UNIT_CHOICES = ("mm", "cm", "m", "in", "ft")  # i18n-ok: unit symbols
CONSTRUCTION_CHOICES = (("On a CONSTRUCTION layer", "layer"), ("Leave out", "skip"), ("With the rest", "include"))
VERSION_CHOICES = (("R12 (ellipses and splines as polylines)", "R12"), ("R2000 (true ELLIPSE and SPLINE)", "R2000"))
DEFAULT_TOLERANCE = 0.01


def export_params(values, sketch_name):
    """Facade parameters for the dialog's values."""
    from foamcad.facade import Quantity  # noqa: PLC0415

    path = str(values["file"]).strip()
    if not path:
        raise ValueError(tr("Choose the file to write."))
    if not path.lower().endswith(".dxf"):
        path += ".dxf"
    tolerance = float(values["tolerance"])
    if not tolerance > 0:
        raise ValueError(tr("The curve tolerance must be greater than zero."))
    return {"sketch": sketch_name, "file": path, "units": values["units"], "construction": values["construction"],
            "version": values["version"], "overwrite": bool(values["overwrite"]),
            "curve_tolerance": Quantity(tolerance, "mm")}


def open_dialog(sketch):  # pragma: no cover - GUI
    """Show the dialog for ``sketch``; returns the dialog (modal=False callers drive it by object name)."""
    from PySide import QtWidgets  # noqa: PLC0415

    from .commands import invoke  # noqa: PLC0415
    from .commands_drafting import host_dialog  # noqa: PLC0415
    from .statusbar import user_error, user_message  # noqa: PLC0415

    dialog = QtWidgets.QDialog()  # PLAN-021 A3-13: parentless, shown in the Options dock
    dialog.setObjectName("FoamCADExportDxfDialog")
    dialog.setWindowTitle(tr("Export DXF"))
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.addWidget(QtWidgets.QLabel(tr("<b>Export sketch %s as DXF</b>") % sketch.Label, dialog))
    form = QtWidgets.QFormLayout()
    row = QtWidgets.QHBoxLayout()
    path = QtWidgets.QLineEdit(dialog)
    path.setObjectName("FoamCADExportDxfFile")
    path.setPlaceholderText(tr("C:/path/drawing.dxf"))
    browse = QtWidgets.QPushButton(tr("Browse..."), dialog)
    browse.setObjectName("FoamCADExportDxfBrowse")
    row.addWidget(path)
    row.addWidget(browse)
    form.addRow(tr("File"), row)
    units = QtWidgets.QComboBox(dialog)
    units.setObjectName("FoamCADExportDxfUnits")
    units.addItems(UNIT_CHOICES)
    form.addRow(tr("Units"), units)
    construction = QtWidgets.QComboBox(dialog)
    construction.setObjectName("FoamCADExportDxfConstruction")
    for label, value in CONSTRUCTION_CHOICES:
        construction.addItem(tr(label), value)
    form.addRow(tr("Construction geometry"), construction)
    version = QtWidgets.QComboBox(dialog)
    version.setObjectName("FoamCADExportDxfVersion")
    for label, value in VERSION_CHOICES:
        version.addItem(tr(label), value)
    form.addRow(tr("DXF release"), version)
    tolerance = number_spin_box(dialog)
    tolerance.setObjectName("FoamCADExportDxfTolerance")
    tolerance.setDecimals(4)
    tolerance.setRange(0.0001, 10.0)
    tolerance.setSuffix(" mm")
    tolerance.setValue(DEFAULT_TOLERANCE)
    form.addRow(tr("Curve tolerance"), tolerance)
    overwrite = QtWidgets.QCheckBox(tr("Replace the file if it exists"), dialog)
    overwrite.setObjectName("FoamCADExportDxfOverwrite")
    form.addRow("", overwrite)
    layout.addLayout(form)
    status = QtWidgets.QLabel("", dialog)
    status.setObjectName("FoamCADExportDxfStatus")
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    buttons.setObjectName("FoamCADExportDxfButtons")
    layout.addWidget(buttons)

    def pick():
        import os  # noqa: PLC0415

        from .options_host import file_dialog  # noqa: PLC0415 - PLAN-021 2C.5: the remembered DXF folder

        name = file_dialog("save", dialog, tr("Export DXF"), "DXF (*.dxf)", key="dxf",
                           name=os.path.basename(path.text()))
        if name:
            path.setText(name)
            overwrite.setChecked(True)  # the file dialog already asked about replacing it

    def commit():
        try:
            params = export_params({"file": path.text(), "units": units.currentText(),
                                    "construction": construction.currentData(), "version": version.currentData(),
                                    "overwrite": overwrite.isChecked(), "tolerance": tolerance.value()},
                                   sketch.Name)
        except ValueError as exc:
            status.setText(kernel_words(exc))
            return
        def written(result):   # 2D.2: once its worker ends
            if result.succeeded:
                user_message(tr("[FoamCAD] Export DXF: wrote %s\n") % params["file"])
                dialog.accept()
            else:
                status.setText(kernel_words(result.message))
                user_error(tr("[FoamCAD] Export DXF: %s\n") % kernel_words(result.message))

        if invoke(OP, then=written, **params) is None:
            status.setText(tr("no active document"))

    browse.clicked.connect(pick)
    buttons.accepted.connect(commit)
    buttons.rejected.connect(dialog.reject)
    host_dialog(TOOL_ID, tr("Export DXF"), dialog)  # OK, Cancel or Esc release (and delete) it
    return dialog
