# SPDX-License-Identifier: LGPL-2.1-or-later
"""B2 FT-7: the Fillet panel's tables and in-canvas handles (Qt side of ``fillet_stations``).

Two tables replace the old stations text box:

- *Radius rows* (Constant): one row per rule, ``Edges`` (picked edge numbers, e.g. ``1, 4``) and
  ``Radius``; picked edges no row names take the Radius field;
- *Stations* (Variable): ``At`` (fraction of the edge's length) and ``Radius`` per row, between the
  Start and End radii.

The tables write the text form into the panel's own ``radius_rows`` / ``stations`` text fields (kept
hidden), so the request, the preview and the undo step are the panel's as before; typing into
those fields (scripts, the harness) rebuilds the tables. Station, Start/End and Width values also
get a small chip in the canvas, on the edge at that station, whose labels can be dragged sideways to
change the value and whose title can be dragged out of the way.
"""

from __future__ import annotations

from . import fillet_stations as fs
from .options_host import _qt
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

ROWS_NAME, STATIONS_NAME = "FoamCADFilletRows", "FoamCADFilletStations"


def edge_point(edge, at: float):
    """The point `at` (0..1) of `edge`'s length from its first vertex, as an (x, y, z) tuple."""
    point = edge.valueAt(edge.getParameterByLength(at * edge.Length))
    return (point.x, point.y, point.z)


class FilletTables:  # pragma: no cover - GUI
    """The tables, a header widget for ``show_options``, and the chips; wired up by ``attach``."""

    def __init__(self, shape, edges):
        self.shape, self.edges = shape, list(edges)
        self.dock = None
        self.chips = None
        self.busy = False
        self.widget = None

    # -- construction
    def header(self, body):
        QtCore, _, QtWidgets = _qt()
        self.widget = QtWidgets.QWidget(body)
        layout = QtWidgets.QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.rows_box, self.rows_table = self._table(
            ROWS_NAME, tr("Radius rows"), (tr("Edges"), tr("Radius (mm)")),
            tr("One radius per set of edges (edge numbers, e.g. 1, 4). Picked edges no row names take "
            "the Radius field."), self._add_row, self._remove_row)
        self.stations_box, self.stations_table = self._table(
            STATIONS_NAME, tr("Stations"), (tr("At (0-1)"), tr("Radius (mm)")),
            tr("Radii between the Start and End radius: At is the fraction of the edge's length from "
            "its first vertex."), self._add_station, self._remove_station)
        self.rows_table.itemChanged.connect(lambda *_: self.table_changed())
        layout.addWidget(self.rows_box)
        layout.addWidget(self.stations_box)
        return self.widget

    def _table(self, name, title, headers, tip, add, remove):
        QtCore, _, QtWidgets = _qt()
        box = QtWidgets.QGroupBox(title, self.widget)
        box.setObjectName(name + "Box")
        column = QtWidgets.QVBoxLayout(box)
        column.setContentsMargins(4, 4, 4, 4)
        note = QtWidgets.QLabel(tip, box)
        note.setWordWrap(True)
        column.addWidget(note)
        table = QtWidgets.QTableWidget(0, 2, box)
        table.setObjectName(name)
        table.setHorizontalHeaderLabels(list(headers))
        table.horizontalHeader().setStretchLastSection(True)
        table.verticalHeader().setVisible(False)
        table.setMinimumHeight(90)
        table.setMaximumHeight(150)
        table.setAccessibleName(title)
        column.addWidget(table)
        buttons = QtWidgets.QHBoxLayout()
        plus = QtWidgets.QToolButton(box)
        plus.setText(tr("Add"))
        plus.setObjectName(name + "Add")
        plus.clicked.connect(lambda *_: add())
        minus = QtWidgets.QToolButton(box)
        minus.setText(tr("Remove"))
        minus.setObjectName(name + "Remove")
        minus.clicked.connect(lambda *_: remove())
        buttons.addWidget(plus)
        buttons.addWidget(minus)
        buttons.addStretch(1)
        column.addLayout(buttons)
        return box, table

    def _spin(self, parent, value, low, high, step, decimals):
        _, _, QtWidgets = _qt()
        spin = QtWidgets.QDoubleSpinBox(parent)
        spin.setDecimals(decimals)
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setValue(value)
        spin.setKeyboardTracking(False)
        spin.valueChanged.connect(lambda *_: self.table_changed())
        return spin

    # -- rows
    def _add_row(self, edges=None, radius=None):
        _, _, QtWidgets = _qt()
        table = self.rows_table
        index = table.rowCount()
        table.insertRow(index)
        table.setCellWidget(index, 1, self._spin(
            table, radius if radius is not None else self._radius(), 1e-4, 1e4, 0.5, 4))
        table.setItem(index, 0, QtWidgets.QTableWidgetItem(
            ", ".join(str(e) for e in (edges if edges is not None else self.edges))))
        if not self.busy:
            self.table_changed()

    def _remove_row(self):
        table = self.rows_table
        if table.rowCount():
            table.removeRow(table.currentRow() if table.currentRow() >= 0 else table.rowCount() - 1)
            self.table_changed()

    def _radius(self):
        try:
            return float(self.dock._foamcad_fields["radius"][0].value())
        except Exception:  # noqa: BLE001
            return 1.0

    def rows(self):
        out = []
        for i in range(self.rows_table.rowCount()):
            item, spin = self.rows_table.item(i, 0), self.rows_table.cellWidget(i, 1)
            if spin is None:
                continue
            out.append({"edges": [int(p) for p in item.text().replace(" ", ",").split(",") if p.strip().isdigit()]
                        if item else [], "radius": spin.value()})
        return [r for r in out if r["edges"]]

    # -- stations
    def _add_station(self, at=None, radius=None):
        table = self.stations_table
        rows = self.stations()
        if at is None:
            at, radius = fs.next_station(rows, self._radius())
        index = table.rowCount()
        table.insertRow(index)
        table.setCellWidget(index, 0, self._spin(table, at, 0.0001, 0.9999, 0.05, 4))
        table.setCellWidget(index, 1, self._spin(table, radius, 1e-4, 1e4, 0.5, 4))
        if not self.busy:
            self.table_changed()

    def _remove_station(self):
        table = self.stations_table
        if table.rowCount():
            table.removeRow(table.currentRow() if table.currentRow() >= 0 else table.rowCount() - 1)
            self.table_changed()

    def stations(self):
        return [(self.stations_table.cellWidget(i, 0).value(), self.stations_table.cellWidget(i, 1).value())
                for i in range(self.stations_table.rowCount())]

    # -- text <-> table
    def table_changed(self):
        if self.busy or self.dock is None:
            return
        self.busy = True
        try:
            fields = self.dock._foamcad_fields
            fields["radius_rows"][0].setText(fs.rows_text(self.rows()))
            fields["stations"][0].setText(fs.stations_text(self.stations()))
        finally:
            self.busy = False
        self.refresh_chips()

    def text_changed(self, *_):
        """A script or the harness typed the text: rebuild the tables from it."""
        if self.busy or self.dock is None:
            return
        fields = self.dock._foamcad_fields
        self.busy = True
        try:
            try:
                rows = fs.parse_rows(fields["radius_rows"][0].text())
            except ValueError:
                rows = None
            if rows is not None:
                self.rows_table.setRowCount(0)
                for row in rows:
                    self._add_row(row["edges"], row["radius"])
            try:
                stations = fs.parse_stations(fields["stations"][0].text())
            except ValueError:
                stations = None
            if stations is not None:
                self.stations_table.setRowCount(0)
                for s in stations:
                    self._add_station(s["at"], s["radius"].value)
        finally:
            self.busy = False
        self.refresh_chips()

    # -- panel
    def update_mode(self, *_):
        mode = self.dock._foamcad_fields["radius_mode"][0].currentText()
        shown = fs.shown_fields(mode)
        for name in fs.ALL_FIELDS + ("propagate", "method"):
            self.dock._foamcad_show_field(name, name in shown)
        for name in ("radius_rows", "stations"):
            self.dock._foamcad_show_field(name, False)  # the tables own these
        self.rows_box.setVisible("rows" in fs.shown_tables(mode))
        self.stations_box.setVisible("stations" in fs.shown_tables(mode))
        full = mode in ("Full round", "Face fillet")
        self.dock._foamcad_fields["propagate"][0].setEnabled(not full)
        self.refresh_chips()

    # -- chips
    def refresh_chips(self):
        if self.chips is None or self.dock is None or not self.edges:
            return
        mode = self.dock._foamcad_fields["radius_mode"][0].currentText()
        try:
            edge = self.shape.Edges[self.edges[0] - 1]
        except (IndexError, AttributeError):
            return
        fields = self.dock._foamcad_fields
        specs = []

        def one(name, label, field, at):
            def build(chip):
                spin = fields[field][0]
                chip.scrub(field, label, spin)
            specs.append((name, label, edge_point(edge, at), build))

        if mode == "Constant":
            one("radius", "Radius", "radius", 0.5)
        elif mode == "Chordal width":
            one("width", "Width", "width", 0.5)
        elif mode == "Variable":
            one("start", "Start", "radius_start", 0.0)
            one("end", "End", "radius_end", 1.0)
            for n in range(self.stations_table.rowCount()):
                at_spin, r_spin = (self.stations_table.cellWidget(n, 0), self.stations_table.cellWidget(n, 1))

                def build(chip, at_spin=at_spin, r_spin=r_spin, n=n):
                    chip.scrub("station%d_at" % n, "At", at_spin)
                    chip.scrub("station%d_radius" % n, "R", r_spin)
                specs.append(("station%d" % n, "S%d" % (n + 1), edge_point(edge, at_spin.value()), build))
        self.chips.rebuild(specs)


def close_chips(tables) -> None:
    """Take the canvas chips down once. Their timer lives on the view's viewport, so when the view went first
    (document closed before the form retired) Qt already deleted it: BUG-2417 saw "QTimer already deleted"
    raised inside the dock's Close filter, which broke the retire chain and left a stale dock for Sweep."""
    chips, tables.chips = tables.chips, None
    if chips is None:
        return
    try:
        chips.close()
    except RuntimeError:  # the viewport (and the chips with it) is already gone
        pass


def attach(dock, tables: FilletTables, view) -> None:  # pragma: no cover - GUI
    """Wire `tables` to the shown Fillet `dock`: mode switching, text sync, chips, cleanup."""
    QtCore, _, _ = _qt()
    from . import pick_list as pl  # noqa: PLC0415
    from .options_host import _event_filter  # noqa: PLC0415

    tables.dock = dock
    try:
        tables.chips = pl.Chips(view)
    except Exception:  # noqa: BLE001 - a view without a viewport: the tables still work
        tables.chips = None
    fields = dock._foamcad_fields
    fields["radius_mode"][0].currentIndexChanged.connect(tables.update_mode)
    fields["radius_rows"][0].textChanged.connect(tables.text_changed)
    fields["stations"][0].textChanged.connect(tables.text_changed)
    state = {"closed": False}

    def cleanup(watched, event):
        if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide) and not state["closed"]:
            state["closed"] = True
            close_chips(tables)
        return False

    dock._foamcad_fillet = (tables, _event_filter(cleanup, dock))
    dock.installEventFilter(dock._foamcad_fillet[1])
    tables.update_mode()
