# SPDX-License-Identifier: LGPL-2.1-or-later
"""Opt-in local interaction measurement; never enabled at application startup.

Use ``start(output_directory)`` from the FoamCAD Python console. This records
pointer metrics inside FoamCAD only, not typed text, screenshots or other apps.
Human feedback is separate from synthetic event evidence.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


TASKS = (
    ('face_pull', 'Draw on a face, finish, Pull; cancel once, then commit and undo.'),
    ('edge_round', 'Round and chamfer an edge using both a drag and typed value.'),
    ('assembly_insert', 'Insert a part into an explicit assembly; place three instances.'),
    ('assembly_copy', 'Duplicate a linked part, make an independent copy, then reparent.'),
    ('reference_move', 'Move in a selected reference frame; relocate the rotation anchor.'),
    ('joint_repair', 'Repair a broken joint reference; verify motion and undo.'),
    ('fluid_export', 'Cap/name/extract a fluid volume; export STEP and reopen the model.'),
)


class Metrics:
    """Small aggregate, with no raw keyboard content or unbounded event log."""
    def __init__(self, now=time.monotonic):
        self.now = now
        self.started = now()
        self.last = None
        self.zone = None
        self.pressed = False
        self.dragged = False
        self.travel = 0.0
        self.normalized_travel = 0.0
        self.clicks = self.drags = self.transitions = self.events = 0
        self.spontaneous = self.synthetic = 0

    def record(self, kind, x, y, zone, diagonal, spontaneous):
        self.events += 1
        self.spontaneous += int(spontaneous)
        self.synthetic += int(not spontaneous)
        point = (float(x), float(y))
        if self.last is not None:
            distance = math.dist(point, self.last)
            self.travel += distance
            self.normalized_travel += distance / max(1.0, diagonal)
            if self.pressed and distance > 0:
                self.dragged = True
        if self.zone is not None and self.zone != zone:
            self.transitions += 1
        self.zone, self.last = zone, point
        if kind == 'press':
            self.clicks += 1
            self.pressed, self.dragged = True, False
        elif kind == 'release':
            self.drags += int(self.pressed and self.dragged)
            self.pressed = False

    def summary(self):
        return dict(elapsed_seconds=self.now()-self.started, clicks=self.clicks,
                    drags=self.drags, cross_zone_transitions=self.transitions,
                    pointer_travel_logical_pixels=self.travel,
                    pointer_travel_viewport_diagonals=self.normalized_travel,
                    recorded_events=self.events, spontaneous_events=self.spontaneous,
                    synthetic_events=self.synthetic)


_SESSION = None


def start(output_directory, *, evidence_kind='human_session'):
    """Show measurement controls. Outcome/comfort still require a participant."""
    global _SESSION
    if _SESSION is not None:
        raise RuntimeError(tr('Finish and close the current measurement session first'))
    if evidence_kind not in ('human_session', 'synthetic_harness'):
        raise ValueError(tr('Unknown evidence kind'))
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    output = Path(output_directory).resolve()
    output.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()

    class Session(QtWidgets.QDialog):
        def __init__(self):
            super().__init__(window)
            self.setWindowTitle(tr('FoamCAD interaction measurement'))
            self.setModal(False)
            self.setWindowFlag(QtCore.Qt.WindowType.Tool, True)
            self.metrics = None
            self.records = []
            self.task = QtWidgets.QComboBox(self)
            for key, text in TASKS:
                self.task.addItem(tr(text), key)
            self.result = _choice_combo(self)
            self.result.addItems(('Completed', 'Blocked', 'Abandoned'))  # i18n-ok: _choice_combo draws tr(word) and reads back the word (BUG-2459)
            self.errors = QtWidgets.QSpinBox(self)
            self.errors.setRange(0, 999)
            self.comfort = QtWidgets.QComboBox(self)
            self.comfort.addItems((tr('Not rated'), tr('1 — difficult'), '2', '3', '4', tr('5 — easy')))
            self.begin_button = QtWidgets.QPushButton(tr('Start task'), self)
            self.end_button = QtWidgets.QPushButton(tr('Finish task and save'), self)
            self.end_button.setEnabled(False)
            layout = QtWidgets.QFormLayout(self)
            layout.addRow(tr('Task'), self.task)
            layout.addRow(tr('Outcome'), self.result)
            layout.addRow(tr('Corrections/errors (participant count)'), self.errors)
            layout.addRow(tr('Ease (participant rating)'), self.comfort)
            layout.addRow(self.begin_button, self.end_button)
            note = QtWidgets.QLabel(tr('Only FoamCAD pointer metrics are recorded. '
                                   'No typed text or other applications. '
                                   'Physical usability is not inferred from scripted events.'), self)
            note.setWordWrap(True)
            layout.addRow(note)
            self.begin_button.clicked.connect(self.begin)
            self.end_button.clicked.connect(self.finish)
            from . import event_dispatch  # noqa: PLC0415

            event_dispatch.install(QtWidgets.QApplication.instance(), self, (  # BUG-2662
                QtCore.QEvent.Type.MouseMove, QtCore.QEvent.Type.MouseButtonPress,
                QtCore.QEvent.Type.MouseButtonRelease))

        def begin(self):
            self.metrics = Metrics()
            self.task.setEnabled(False)
            self.begin_button.setEnabled(False)
            self.end_button.setEnabled(True)

        def finish(self):
            if self.metrics is None:
                return
            screen = window.screen()
            self.records.append(dict(task=self.task.currentData(),
                metrics=self.metrics.summary(), outcome=self.result.currentText(),
                participant_corrections=self.errors.value(),
                participant_ease=self.comfort.currentIndex() or None,
                logical_dpi=screen.logicalDotsPerInch(),
                device_pixel_ratio=window.devicePixelRatioF(),
                window_size=[window.width(), window.height()]))
            self.metrics = None
            self.save()
            self.task.setEnabled(True)
            self.begin_button.setEnabled(True)
            self.end_button.setEnabled(False)

        def save(self):
            # One unique session file; replace only our own prior checkpoint.
            target = output / self.filename
            temporary = target.with_suffix('.tmp')
            temporary.write_text(json.dumps(dict(schema='foamcad.usability.v1',
                evidence_kind=evidence_kind, records=self.records,
                limitation='Qt event origin and participant reports are recorded separately; '
                           'this file alone does not certify physical input or commercial parity.'),
                indent=2), encoding='utf-8')
            temporary.replace(target)

        def eventFilter(self, watched, event, event_type=None):
            if self.metrics is None or not isinstance(watched, QtWidgets.QWidget):
                return False
            if watched is self or self.isAncestorOf(watched):
                return False
            if watched is not window and not window.isAncestorOf(watched):
                return False
            kinds = {QtCore.QEvent.Type.MouseMove:'move',
                     QtCore.QEvent.Type.MouseButtonPress:'press',
                     QtCore.QEvent.Type.MouseButtonRelease:'release'}
            event_type = event.type() if event_type is None else event_type
            kind = kinds.get(event_type)
            if kind is None:
                return False
            # Mouse propagation can deliver the same event to several parents.
            key = (event.timestamp(), event_type, event.globalPosition().x(),
                   event.globalPosition().y(), event.spontaneous())
            if key == getattr(self, 'last_event', None):
                return False
            self.last_event = key
            zone = 'viewport'
            ancestor = watched
            while ancestor is not None and ancestor is not window:
                if isinstance(ancestor, QtWidgets.QDockWidget):
                    zone = ancestor.objectName() or 'dock'
                    break
                if 'Ribbon' in ancestor.objectName():
                    zone = 'ribbon'
                    break
                ancestor = ancestor.parentWidget()
            mdi = window.findChild(QtWidgets.QMdiArea)
            viewport = mdi.viewport() if mdi else window
            point = window.mapFromGlobal(event.globalPosition().toPoint())
            self.metrics.record(kind, point.x(), point.y(), zone,
                                math.hypot(viewport.width(), viewport.height()),
                                event.spontaneous())
            return False

        def closeEvent(self, event):
            global _SESSION
            if self.metrics is not None:
                self.result.setCurrentText('Abandoned')
                self.finish()
            from . import event_dispatch  # noqa: PLC0415

            event_dispatch.remove(QtWidgets.QApplication.instance(), self)
            _SESSION = None
            super().closeEvent(event)

    import uuid
    _SESSION = Session()
    _SESSION.filename = 'usability-' + uuid.uuid4().hex + '.json'
    _SESSION.show()
    return _SESSION


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
