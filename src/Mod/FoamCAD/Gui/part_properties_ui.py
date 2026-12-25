# SPDX-License-Identifier: LGPL-2.1-or-later
"""Part properties dialog sections for D6: material library, density, colour, custom property table.

`add_sections` extends the Part properties dialog (commands_assembly.PartProperties) with
  * a material-library picker that fills the Material field and the density,
  * a density field (kg/m^3) and a "show the library colour" switch,
  * the custom property table (name -> text, add and remove rows),
  * the mass the density gives for the selection.
`read()` returns the CAD.PART.PROPERTIES.SET parameters the user changed (empty when nothing in these
sections changed), so one Enter commits one undo step together with the BOM fields.
Qt is imported lazily so the module imports under plain CPython.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]

PREFIX = "FoamCADPartX_"


class Sections:
    def __init__(self, widgets, initial, read):
        self.widgets = widgets
        self.initial = initial
        self.read = read


def shared_state(parts, properties_of, mass_of):
    """Initial values shared by ``parts``: density (None when they differ), custom rows, mass."""
    rows = [properties_of(p) for p in parts]
    densities = {r["density_kg_m3"] for r in rows}
    custom = {}
    if rows:
        keys = set(rows[0]["custom"])
        for r in rows[1:]:
            keys &= set(r["custom"])
        custom = {k: rows[0]["custom"][k] for k in keys
                  if all(r["custom"][k] == rows[0]["custom"][k] for r in rows)}
    masses = [mass_of(p) for p in parts]
    mass = sum(masses) if masses and all(m is not None for m in masses) else None
    return {"density": densities.pop() if len(densities) == 1 else None, "custom": custom, "mass": mass}


def changed_params(initial, density, custom_rows, apply_colour, library_name):
    """The CAD.PART.PROPERTIES.SET keys that differ from ``initial`` (pure; the GUI calls it)."""
    out = {}
    if initial["density"] is None or abs(density - initial["density"]) > 1e-9:
        if not (initial["density"] is None and density == 0.0):
            out["density"] = density
    now = {k.strip(): v.strip() for k, v in custom_rows if k.strip()}
    delta = {k: v for k, v in now.items() if initial["custom"].get(k) != v}
    for k in initial["custom"]:
        if k not in now:
            delta[k] = ""
    if delta:
        out["custom"] = delta
    if apply_colour and library_name:
        out["apply_appearance"] = True
    if library_name:
        out["material"] = library_name
    return out


def add_sections(dialog, form, parts, material_editor):  # pragma: no cover - needs a GUI session
    from PySide import QtCore, QtWidgets  # noqa: PLC0415

    from foamcad.cad import materials  # noqa: PLC0415
    from foamcad.cad.part_properties import part_mass_kg, part_properties  # noqa: PLC0415

    initial = shared_state(parts, part_properties, part_mass_kg)
    widgets = {}

    library = QtWidgets.QComboBox(dialog)
    library.setObjectName(PREFIX + "library")
    library.addItem(tr("(keep the typed material)"), "")
    for name in materials.names():
        library.addItem(tr("%s  (%g kg/m³)") % (name, materials.density_of(name)), name)
    library.setToolTip(tr("Pick a library material: it fills Material, sets the density and can colour the bodies"))
    widgets["library"] = library
    form.addRow(tr("Material library"), library)

    density = number_spin_box(dialog)
    density.setObjectName(PREFIX + "density")
    density.setRange(0.0, 30000.0)
    density.setDecimals(3)
    density.setSuffix(" kg/m³")
    density.setSpecialValueText(tr("(unknown)"))
    density.setValue(initial["density"] or 0.0)
    density.setToolTip(tr("Density the mass figures use; typing one overrides the library value"))
    widgets["density"] = density
    form.addRow(tr("Density"), density)

    colour = QtWidgets.QCheckBox(tr("Show the library colour on the bodies"), dialog)
    colour.setObjectName(PREFIX + "apply_colour")
    colour.setChecked(True)
    colour.setEnabled(False)
    widgets["apply_colour"] = colour
    form.addRow("", colour)

    mass = QtWidgets.QLabel("", dialog)
    mass.setObjectName(PREFIX + "mass")
    widgets["mass"] = mass
    form.addRow(tr("Mass"), mass)

    table = QtWidgets.QTableWidget(0, 2, dialog)
    table.setObjectName(PREFIX + "custom")
    table.setHorizontalHeaderLabels([tr("Property"), tr("Value")])
    table.horizontalHeader().setStretchLastSection(True)
    table.setMinimumHeight(110)
    for key in sorted(initial["custom"]):
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QtWidgets.QTableWidgetItem(key))
        table.setItem(row, 1, QtWidgets.QTableWidgetItem(initial["custom"][key]))
    widgets["custom"] = table
    form.addRow(tr("Custom properties"), table)
    buttons = QtWidgets.QHBoxLayout()
    add = QtWidgets.QPushButton(tr("Add property"), dialog)
    add.setObjectName(PREFIX + "custom_add")
    remove = QtWidgets.QPushButton(tr("Remove selected"), dialog)
    remove.setObjectName(PREFIX + "custom_remove")
    buttons.addWidget(add)
    buttons.addWidget(remove)
    buttons.addStretch(1)
    form.addRow("", buttons)
    widgets["custom_add"], widgets["custom_remove"] = add, remove

    def show_mass():
        if initial["mass"] is None and density.value() <= 0.0:
            mass.setText(tr("unknown: set a material or a density"))
        elif density.value() > 0.0 and initial["mass"] is not None and initial["density"]:
            mass.setText(tr("%.4g kg") % (initial["mass"] * density.value() / initial["density"]))
        elif initial["mass"] is not None:
            mass.setText(tr("%.4g kg") % initial["mass"])
        else:
            mass.setText(tr("%g kg/m³ set; mass is computed from the volume after OK") % density.value())

    def picked(_index=0):
        name = library.currentData()
        colour.setEnabled(bool(name))
        if name:
            material_editor.setText(name)
            material_editor.setModified(True)
            density.setValue(materials.density_of(name))
        show_mass()

    def add_row():
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QtWidgets.QTableWidgetItem(""))
        table.setItem(row, 1, QtWidgets.QTableWidgetItem(""))
        table.setCurrentCell(row, 0)
        table.editItem(table.item(row, 0))

    def remove_rows():
        for row in sorted({i.row() for i in table.selectedIndexes()}, reverse=True):
            table.removeRow(row)

    library.currentIndexChanged.connect(picked)
    density.valueChanged.connect(lambda *_: show_mass())
    add.clicked.connect(add_row)
    remove.clicked.connect(remove_rows)
    show_mass()

    def rows():
        out = []
        for r in range(table.rowCount()):
            k, v = table.item(r, 0), table.item(r, 1)
            out.append((k.text() if k else "", v.text() if v else ""))
        return out

    def read():
        return changed_params(initial, density.value(), rows(), colour.isChecked(),
                              library.currentData() or "")

    return Sections(widgets, initial, read)
