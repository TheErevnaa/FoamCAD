# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Wrap Envelope panel body: protected-passage list and the wrap report (CF-5 / CR-13).

The panel renders; it decides nothing. Every number comes from the ``wrap_report`` artifact the
facade returned for a preview or an apply. ``summary_rows`` and ``passage_params`` are plain
functions so the wording and the parameter shape are testable without Qt.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]


def report_from(result) -> dict | None:
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", "") == "wrap_report":
            return artifact.payload
    return None


def passage_params(entries) -> list[dict]:
    """Facade `passages` from panel entries: (name, (x, y, z), half_size); half_size 0 is a point."""
    from foamcad.facade import Quantity  # noqa: PLC0415

    out = []
    for name, (x, y, z), half in entries:
        def q(v):
            return Quantity(float(v), "mm")

        if half and half > 0:
            out.append({"name": name, "min": [q(x - half), q(y - half), q(z - half)],
                        "max": [q(x + half), q(y + half), q(z + half)]})
        else:
            out.append({"name": name, "point": [q(x), q(y), q(z)]})
    return out


def passage_label(name, point, half) -> str:
    x, y, z = point
    where = "(%.4g, %.4g, %.4g)" % (x, y, z)
    return "%s  %s%s" % (name, where, tr("  box +/-%.4g mm") % half if half else tr("  point"))


def summary_rows(report: dict | None) -> list[str]:
    """The CR-13 statement: kind, resolution, deviation, orientation, manifoldness, components, memory."""
    if not report:
        return [tr("Preview wraps the selection and lists what the envelope is.")]
    mesh = report.get("mesh") or {}
    dev = report.get("deviation") or {}
    rows = [tr("Result: faceted envelope, NOT an analytic B-Rep (tessellated)")]
    # M7 D-B032-9: name the kind of object made; a Mesh object is not listed among the bodies with a volume
    kind = {"shell": tr("Made as: a shell of triangles (a shape object)"),
            "mesh": tr("Made as: a Mesh object (more than 6000 triangles); it is not a body with a volume")}
    if report.get("representation") in kind:
        rows.append(kind[report["representation"]])
    if "triangles" in report:
        rows.append(tr("Triangles: %d, resolution %.4g mm, effective gap close %.4g mm")
                    % (report["triangles"], report["resolution_mm"], report["effective_gap_close_mm"]))
        rows.append(tr("Watertight: %s; manifold: %s; normals outward: %s")
                    % tuple(tr("yes") if report.get(k) else tr("NO") for k in ("watertight", "manifold", "oriented")))
        comps = mesh.get("component_list") or []
        if comps:
            rows.append(tr("Components: %d (%s)") % (report.get("components", 0), ", ".join(
                "%.4g mm^3" % c["volume_mm3"] for c in comps[:4])))
        else:
            rows.append(tr("Components: %d") % report.get("components", 0))
        if dev:
            rows.append(tr("Sampled deviation: %.3g mm (input to envelope %.3g, envelope to input %.3g)")
                        % (dev["hausdorff_mm"], dev["input_to_envelope_max_mm"], dev["envelope_to_input_max_mm"]))
            if dev.get("upper_bound_mm") is not None:
                rows.append(tr("Deviation upper bound: %.3g mm (%s)%s") % (
                    dev["upper_bound_mm"],
                    tr("rigorous") if dev.get("bound_rigorous") else tr("estimated, samples thinned"),
                    tr("; ceiling guaranteed") if dev.get("ceiling_guaranteed") else
                    tr("; ceiling met by the sample only")))
        for region in (report.get("closed_regions") or [])[:3]:
            if "bbox_min" in region:
                rows.append(tr("Closed channel/gap: %.3g mm wide, %.3g mm long at (%.4g, %.4g, %.4g)")
                            % (region["width_mm"], region["extent_mm"], *region["bbox_min"]))
        if report.get("closed_regions_total", 0) > 3:
            rows.append(tr("... %d closed regions in all") % report["closed_regions_total"])
        for cav in (report.get("sealed_cavities") or [])[:3]:
            if "bbox_min" in cav:
                rows.append(tr("Sealed cavity filled: about %.4g mm^3 at (%.4g, %.4g, %.4g)")
                            % (cav["volume_mm3"], *cav["bbox_min"]))
        rows.append(tr("Memory: %.1f MB peak of %.0f MB budget; %.2f s")
                    % (report.get("memory_peak_mb", 0.0), report["memory_budget_mb"], report.get("seconds", 0.0)))
    else:
        rows.append(tr("Not wrapped: %s") % (report.get("refusal") or "; ".join(report.get("refused", ()))
                                              or tr("no reason was reported")))
        rows.append(tr("Estimated memory %.0f MB of %.0f MB budget; grid %s")
                    % (report.get("memory_estimate_mb", 0.0), report.get("memory_budget_mb", 0.0),
                       "x".join(str(d) for d in report.get("grid_dims", ()))))
        if report.get("suggested_resolution_mm"):
            rows.append(tr("Suggested resolution: %.3g mm") % report["suggested_resolution_mm"])
    for p in report.get("passages", ()):
        rows.append(tr("Passage %s: %s (clearance %.3g mm)")
                    % (p["name"], tr("OPEN") if p["open"] else tr("WOULD CLOSE"), p["clearance_mm"]))
    return rows


class WrapPanel:  # pragma: no cover - requires a GUI session
    """Header widget for the options dock: passages list, add/remove, report."""

    def __init__(self, body, request_preview):
        from PySide import QtWidgets

        self._request = request_preview
        self.entries: list = []  # (name, (x, y, z), half)
        self.widget = QtWidgets.QWidget(body)
        self.widget._foamcad_open_at_top = True  # M7 D-B032-9: the form opens at this header, not scrolled past it
        layout = QtWidgets.QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)

        title = QtWidgets.QLabel(tr("Protected passages (must stay open):"), self.widget)
        layout.addWidget(title)
        self.passages = QtWidgets.QListWidget(self.widget)
        self.passages.setAccessibleName(tr("Passages"))
        self.passages.setObjectName("FoamCADWrapPassages")
        self.passages.setMaximumHeight(90)
        layout.addWidget(self.passages)

        # BUG-4639: the name and X, Y, Z side by side were 467 px, wider than the Options panel; one per line
        row = QtWidgets.QVBoxLayout()
        self.name = QtWidgets.QLineEdit(self.widget)
        self.name.setObjectName("FoamCADWrapPassageName")
        self.name.setPlaceholderText(tr("name"))
        row.addWidget(self.name)
        self.coords = []
        for axis in "XYZ":
            box = number_spin_box(self.widget)
            box.setObjectName("FoamCADWrapPassage" + axis)
            box.setRange(-1.0e6, 1.0e6)
            box.setDecimals(4)
            box.setPrefix(axis + " ")
            row.addWidget(box)
            self.coords.append(box)
        layout.addLayout(row)
        # BUG-4639: "(0 = point)" as a suffix made the half-size box and its unit 345 px wide; it is a label now
        layout.addWidget(QtWidgets.QLabel(tr("Half-size (0 = point):"), self.widget))
        row2 = QtWidgets.QHBoxLayout()
        self.half = number_spin_box(self.widget)
        self.half.setObjectName("FoamCADWrapPassageHalf")
        self.half.setRange(0.0, 1.0e6)
        self.half.setDecimals(4)
        self.half.setPrefix("+/- ")
        self.half.setToolTip(tr("Half-size of a box around the point that must stay open; 0 tests the point."))
        row2.addWidget(self.half)
        # One unit for the point and the half-size; the stored entries stay in mm (PLAN-015 N9-11a).
        self.units = QtWidgets.QComboBox(self.widget)
        self.units.setObjectName("FoamCADWrapPassageUnits")
        self.units.addItems(["mm", "cm", "m", "in", "ft"])  # i18n-ok: unit symbols, read back
        self.units.setToolTip(tr("Unit of the point and half-size fields; the passage is stored in mm."))
        self._shown = "mm"
        self.units.currentTextChanged.connect(self._show_in)
        row2.addWidget(self.units)
        layout.addLayout(row2)
        row3 = QtWidgets.QGridLayout()  # BUG-4639: two to a row, so the three fit a narrow panel
        for index, (label, slot, oname) in enumerate((("Add passage", self.add, "FoamCADWrapAdd"),
                                                      ("Use picked point", self.use_pick, "FoamCADWrapPick"),
                                                      ("Remove", self.remove, "FoamCADWrapRemove"))):
            button = QtWidgets.QPushButton(tr(label), self.widget)
            button.setObjectName(oname)
            button.clicked.connect(slot)
            row3.addWidget(button, *divmod(index, 2))
        layout.addLayout(row3)

        self.report_list = QtWidgets.QListWidget(self.widget)
        self.report_list.setObjectName("FoamCADWrapReport")
        self.report_list.setMinimumHeight(150)
        layout.addWidget(self.report_list)
        self.show_report(None)

    def _factor(self, unit=None):
        """Millimetres per *unit* (default: the unit now shown)."""
        from . import unit_override  # noqa: PLC0415

        return unit_override.convert(1.0, "length", unit or self.units.currentText(), "mm")

    def _show_in(self, unit):
        """Re-state the typed point and half-size in *unit*, keeping the quantity."""
        scale = self._factor(self._shown) / self._factor(unit)
        self._shown = unit
        for box in (*self.coords, self.half):
            box.setValue(box.value() * scale)

    def passage_entries(self):
        return list(self.entries)

    def _refresh(self):
        self.passages.clear()
        for name, point, half in self.entries:
            self.passages.addItem(passage_label(name, point, half))

    def add(self):
        name = self.name.text().strip() or "passage-%d" % (len(self.entries) + 1)
        if any(e[0] == name for e in self.entries):
            name = "%s-%d" % (name, len(self.entries) + 1)
        scale = self._factor()
        point = tuple(box.value() * scale for box in self.coords)
        self.entries.append((name, point, self.half.value() * scale))
        self.name.clear()
        self._refresh()
        self._request()

    def use_pick(self):
        import FoamGui

        for selected in FoamGui.Selection.getSelectionEx():
            picked = list(getattr(selected, "PickedPoints", ()) or ())
            if picked:
                for box, value in zip(self.coords, (picked[0].x, picked[0].y, picked[0].z)):
                    box.setValue(value / self._factor())
                return

    def remove(self):
        row = self.passages.currentRow()
        if 0 <= row < len(self.entries):
            del self.entries[row]
            self._refresh()
            self._request()

    def show_report(self, result_or_report):
        report = result_or_report if isinstance(result_or_report, dict) or result_or_report is None \
            else report_from(result_or_report)
        self.report_list.clear()
        for line in summary_rows(report):
            self.report_list.addItem(line)
