# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Auto-Prep panel body: protected-set picker and the step preview list.

The panel renders; it decides nothing. Every number in the list comes from the
``autoprep_report`` artifact the facade returned for a preview or an apply, so
what the user reads before pressing Enter is what the operation computed, not
a second GUI estimate. ``step_rows`` and ``verdict_text`` are plain functions
so the wording is testable without Qt.
"""

from __future__ import annotations

import re
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_STAGE_LABELS = {
    "check": "Check geometry",
    "heal": "Heal",
    "sew": "Sew / stitch",
    "duplicates": "Remove duplicates",
    "holes": "Remove small holes",
    "rounds": "Remove small rounds",
    "small_faces": "Remove sliver faces",
}


def step_rows(report: dict | None) -> list[str]:
    """One line per stage: status plus the counts the review reported."""
    if not report:
        return []
    rows = []
    for stage in report.get("stages", ()):
        label = tr(_STAGE_LABELS.get(stage.get("stage"), str(stage.get("stage"))))
        status = str(stage.get("status", ""))
        parts = [status.replace("_", " ")]
        if status == "applied" and stage.get("stage") != "check":
            before, after = stage.get("faces_before"), stage.get("faces_after")
            if before is not None and after is not None:
                parts.append(tr("faces %d -> %d") % (before, after))
            if stage.get("max_deviation_mm") is not None:
                parts.append(tr("max deviation %.4g mm") % stage["max_deviation_mm"])
            if stage.get("volume_change_mm3") is not None:
                parts.append(tr("volume %+.4g mm^3") % stage["volume_change_mm3"])
        elif stage.get("message"):
            parts.append(str(stage["message"]).splitlines()[0][:110])
        rows.append("%s: %s" % (label, "; ".join(parts)))
    return rows


#: A6-16: the stages a user can skip, and the PREP.AUTO switch that skips each.
STAGE_SWITCHES = {"holes": "fill_holes", "rounds": "remove_rounds", "small_faces": "remove_small_faces"}


def switch_rows(report: dict | None, switched_on) -> list:
    """(stage, PREP.AUTO switch or None, ticked) per row of `step_rows`, then a row for each skippable
    stage that is switched off and so absent from the report. `switched_on(flag)` reads the form."""
    stages = [stage.get("stage") for stage in (report or {}).get("stages", ())]
    rows = [(stage, STAGE_SWITCHES.get(stage), bool(switched_on(STAGE_SWITCHES[stage]))
             if stage in STAGE_SWITCHES else True) for stage in stages]
    for stage, flag in STAGE_SWITCHES.items():
        if stage not in stages and not switched_on(flag):
            rows.append((stage, flag, False))
    return rows


def verdict_text(report: dict | None) -> str:
    if not report:
        return tr("Preview shows each step with its deviation and volume change.")
    protected = report.get("protected", {})
    keep = tr(" Protected faces intact.") if protected.get("intact", True) and protected.get("entries") else ""
    if report.get("ready"):
        return tr("Ready: no blocking or warning findings remain.{keep}").format(keep=keep)
    reasons = report.get("not_ready_because") or []
    first = reasons[0].split(":")[0] if reasons else tr("unresolved findings")
    more = tr(" (+%d more)") % (len(reasons) - 1) if len(reasons) > 1 else ""
    return tr("NOT ready: %s%s remain unresolved.%s") % (first, more, keep)


def report_from(result) -> dict | None:
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", "") == "autoprep_report":
            return artifact.payload
    return None


def _checkable_item(list_widget, text):  # pragma: no cover - requires a GUI session
    from PySide import QtCore, QtWidgets

    item = QtWidgets.QListWidgetItem(text, list_widget)
    item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
    item.setCheckState(QtCore.Qt.Unchecked)
    return item


class AutoPrepPanel:  # pragma: no cover - requires a GUI session
    """Header widget for the options dock: protected-set picker + step list."""

    def __init__(self, body, target_name, picked_faces, request_preview, switches=None):
        from PySide import QtCore, QtWidgets

        # A6-16: (read(flag) -> bool, write(flag, bool)) over the form's stage switches; None = display only.
        self._switches = switches
        self._target = target_name
        self.faces = list(picked_faces)
        self._request = request_preview
        self.widget = QtWidgets.QWidget(body)
        self.widget._foamcad_open_at_top = True  # M7 D-B032-6: the form opens at this header, not scrolled past it
        layout = QtWidgets.QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.protect_label = QtWidgets.QLabel(self.widget)
        self.protect_label.setObjectName("FoamCADAutoPrepProtected")
        self.protect_label.setWordWrap(True)
        layout.addWidget(self.protect_label)
        row = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton(tr("Protect selected faces"), self.widget)
        add.setObjectName("FoamCADAutoPrepProtect")
        add.setToolTip(tr("Keep the faces selected in the 3D view exactly as they are "
                       "(a thin passage, a sealing surface)."))
        add.clicked.connect(self.add_selected)
        clear = QtWidgets.QPushButton(tr("Clear picks"), self.widget)
        clear.setObjectName("FoamCADAutoPrepClearPicks")
        clear.clicked.connect(self.clear_picks)
        row.addWidget(add)
        row.addWidget(clear)
        layout.addLayout(row)

        self.regions = QtWidgets.QListWidget(self.widget)
        self.regions.setObjectName("FoamCADAutoPrepRegions")
        self.regions.setMaximumHeight(96)
        self.regions.setToolTip(tr("Named regions on this body whose faces every stage keeps unchanged."))
        self._region_note = QtWidgets.QLabel(self.widget)
        self._region_note.setObjectName("FoamCADAutoPrepRegionNote")
        self._region_note.setWordWrap(True)
        layout.addWidget(QtWidgets.QLabel(tr("Protect named regions:"), self.widget))
        layout.addWidget(self.regions)
        layout.addWidget(self._region_note)
        self.fill_regions()
        self.regions.itemChanged.connect(self._regions_changed)
        QtCore.QTimer.singleShot(0, self._hide_text_field)

        self.steps = QtWidgets.QListWidget(self.widget)
        self.steps.setObjectName("FoamCADAutoPrepSteps")
        self.steps.setMinimumHeight(170)
        self.steps.setToolTip(tr("Untick a hole, round or sliver step to skip it; the preview reruns without it."))
        self.steps.itemChanged.connect(self._step_toggled)
        layout.addWidget(self.steps)
        self.verdict = QtWidgets.QLabel(self.widget)
        self.verdict.setObjectName("FoamCADAutoPrepVerdict")
        self.verdict.setWordWrap(True)
        layout.addWidget(self.verdict)
        self.refresh_protection()
        self.show_report(None)

    def fill_regions(self):
        """One check box per named surface region that has faces on this body."""
        from PySide import QtCore

        self.regions.blockSignals(True)
        self.regions.clear()
        try:
            from . import panel_regions
        except ImportError:  # pragma: no cover - flat import path
            import panel_regions  # type: ignore
        try:
            rows = panel_regions.region_rows(kind="surfreg")
        except Exception:  # noqa: BLE001 - an unreadable region table must not block Auto-Prep
            rows = []
        on_body = re.compile(r"(?:^|#)%s\.Face\d+$" % re.escape(self._target))
        for row in rows:
            members = row.get("members", ())
            count = sum(1 for member in members if on_body.search(str(member)))  # "Doc#Body.FaceN"
            if members and not count:
                continue  # the region lies on other bodies only
            name = row["display_name"]
            # A region the current revision holds no members for (an edit since it was named)
            # is still offered; the operation says plainly if it covers no face of this body.
            label = (tr("%s  (%d face(s) here)") % (name, count)) if count else \
                (tr("%s  (faces not listed for this revision)") % name)
            item = _checkable_item(self.regions, label)
            # The operation addresses a region by its stable ID, never by name.
            sem_id = str(row["sem_id"])
            item.setData(QtCore.Qt.UserRole, sem_id)
            if "," in sem_id:
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEnabled)
                item.setToolTip(tr("This region's ID contains a comma and cannot be protected from here."))
        self.regions.blockSignals(False)
        self._region_note.setText("" if self.regions.count() else
                                  tr("No named region lies on this body; name faces first to protect them by region."))

    def checked_regions(self) -> list[str]:
        from PySide import QtCore

        names = []
        for index in range(self.regions.count()):
            item = self.regions.item(index)
            if item.checkState() == QtCore.Qt.Checked:
                names.append(str(item.data(QtCore.Qt.UserRole)))
        return names

    def _dock_fields(self):
        widget = self.widget
        while widget is not None and not hasattr(widget, "_foamcad_fields"):
            widget = widget.parentWidget()
        return getattr(widget, "_foamcad_fields", {}) if widget is not None else {}

    def _hide_text_field(self):
        """The comma-separated field stays only as the transport; the checklist is the control."""
        entry = self._dock_fields().get("protect_regions")
        if not entry:
            return
        edit = entry[0]
        edit.hide()
        parent = edit.parentWidget()
        layout = parent.layout() if parent is not None else None
        label = layout.labelForField(edit) if layout is not None and hasattr(layout, "labelForField") else None
        if label is not None:
            label.hide()

    def _regions_changed(self, _item=None):
        entry = self._dock_fields().get("protect_regions")
        if entry:
            entry[0].setText(", ".join(self.checked_regions()))
        self._request()

    def _existing(self) -> int:
        try:
            import FoamApp
            from foamcad.prep import protect

            return len(protect.read(FoamApp.ActiveDocument.getObject(self._target)))
        except Exception:  # noqa: BLE001 - the count is informational
            return 0

    def refresh_protection(self):
        text = tr("Protected faces: %d picked now") % len(self.faces)
        existing = self._existing()
        if existing:
            text += tr(", %d already protected on this body") % existing
        self.protect_label.setText(text + ".")

    def add_selected(self):
        import FoamGui

        added = 0
        for selected in FoamGui.Selection.getSelectionEx():
            if selected.Object.Name != self._target:
                continue
            for sub in selected.SubElementNames:
                if sub.startswith("Face") and sub[4:].isdigit() and int(sub[4:]) not in self.faces:
                    self.faces.append(int(sub[4:]))
                    added += 1
        self.refresh_protection()
        if added:
            self._request()

    def clear_picks(self):
        self.faces.clear()
        self.refresh_protection()
        self._request()

    def show_report(self, result_or_report):
        report = result_or_report if isinstance(result_or_report, dict) or result_or_report is None \
            else report_from(result_or_report)
        from PySide import QtCore

        self.steps.blockSignals(True)
        self.steps.clear()
        lines = step_rows(report)
        rows = switch_rows(report, self._switches[0]) if self._switches is not None else []
        for index, line in enumerate(lines):
            self.steps.addItem(line)
        for index, (stage, flag, ticked) in enumerate(rows):
            if flag is None:
                continue
            if index >= len(lines):
                self.steps.addItem(tr("%s: skipped (unticked)") % tr(_STAGE_LABELS.get(stage, stage)))
            item = self.steps.item(index)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if ticked else QtCore.Qt.Unchecked)
            item.setData(QtCore.Qt.UserRole, flag)
        self.steps.blockSignals(False)
        self.verdict.setText(verdict_text(report))

    def _step_toggled(self, item):
        from PySide import QtCore

        flag = item.data(QtCore.Qt.UserRole)
        if flag and self._switches is not None:
            self._switches[1](flag, item.checkState() == QtCore.Qt.Checked)
