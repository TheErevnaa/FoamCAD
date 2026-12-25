# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parameter sliders and the range preview (PLAN-028 Part B), for the Parameters dock.

A ranged parameter (Minimum < Maximum, no formula) gets ``min [slider] max``; an integer one a spin box. The GUI
thread never rebuilds the model while a slider moves: each tick (about 10 Hz, newest value wins) goes to the preview
lane (`preview.lane_for`), which regenerates a private copy of the document on a worker replica and draws the
result as the preview overlay. Release commits the last value as ONE ``PARAM.REGENERATE`` on the scheduler's
normal async path (one undo step), or, with Rebuild on Enter unticked, adds it to the pending design point (Apply
Variant / Discard). Esc during a drag drops the preview and snaps the slider back; nothing was written.

Without a preview backend (inline execution mode, or the PreviewLane preference off) the slider says
"previewing on release" and only the release regenerates.

The range preview steps Minimum..Maximum in N steps through the same lane, one frame after another, optionally
saving each frame, then removes the overlay: the model never changed, so it is back at its start value, with no
undo step. Esc stops it.

The slider maths and the drag bookkeeping are `foamcad.param.slider` (pure, unit-tested).
"""

from __future__ import annotations

import time

import FoamApp

try:  # pragma: no cover - depends on which import path FoamCAD used
    from .i18n import tr
except ImportError:  # pragma: no cover
    from i18n import tr  # type: ignore[no-redef]

from foamcad.param.slider import (  # noqa: E402
    NONE,
    SPIN,
    DragState,
    control_for,
    preview_values,
    slider_scale,
)

PREVIEW_COMMAND = "PARAM.REGENERATE"
YELLOW, RED = "#f7dc6f", "#c0392b"

#: Per tick: GUI-thread milliseconds spent asking for the preview, and the lane's own record when it landed
#: (``compute_ms`` is the worker latency, ``display_ms`` the overlay install). Read by the PS-1 GUI checks.
TELEMETRY = []


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def _gui():
    try:
        from . import preview
        from .commands import invoke, session
        from .commands_param import canonical_unit, value_payload
        from .family_async import call
    except ImportError:  # pragma: no cover
        import preview  # type: ignore[no-redef]
        from commands import invoke, session  # type: ignore[no-redef]
        from commands_param import canonical_unit, value_payload  # type: ignore[no-redef]
        from family_async import call  # type: ignore[no-redef]
    return preview, invoke, session, call, canonical_unit, value_payload


def _text(number) -> str:
    return ("%.10g" % (float(number),))


def _refused(result) -> bool:
    return result is None or (not result.succeeded and not result.needs_review
                              and str(getattr(result.status, "value", result.status)).lower() != "planned")


class _Lane:
    """The document's preview lane, or None (no worker: preview on release)."""

    @staticmethod
    def open():
        preview, _invoke, session, *_ = _gui()
        document = FoamApp.ActiveDocument
        if document is None:
            return None
        facade = session(document)
        backend = preview.backend_for(document, facade)
        if backend is None:
            return None
        return document, facade, preview.lane_for(document, backend)

    @staticmethod
    def ask(lane, values, completed):
        preview = _gui()[0]
        document, facade, lane_ = lane
        began = time.perf_counter()
        seq = lane_.request(document, facade, PREVIEW_COMMAND, {"values": values}, completed,
                            preview._context(document, facade))
        gui_ms = (time.perf_counter() - began) * 1000.0
        TELEMETRY.append({"seq": seq, "gui_ms": gui_ms, "values": dict(values)})
        return seq


def _landed_record(lane):
    """Attach the lane's record of the newest landed request to its TELEMETRY row (worker latency)."""
    if lane is None:
        return
    records = {r["seq"]: r for r in lane[2].telemetry if "seq" in r}
    for row in TELEMETRY[-200:]:  # a slow worker lands a request many ticks back
        record = records.get(row["seq"])
        if record is not None:
            row.update(compute_ms=record.get("compute_ms"), display_ms=record.get("display_ms"),
                       action=record.get("action"))


class SliderCell:  # pragma: no cover - requires a GUI session
    """``min [QSlider] max  [>]`` for one ranged parameter (a QSpinBox for an integer one).

    `owner` is the panel side: ``owner.mark(export, text, state, reason)`` colours the value cell ("pending",
    "ok", "refused"), ``owner.commit(row, payload, text, then)`` applies a released value (one undo step, or the
    pending design point), ``owner.status(text)`` writes the dock's status line.
    """

    def __init__(self, row, parent, owner):
        QtCore, QtGui = _qt()
        self.row, self.owner = row, owner
        self.export = str(row.get("export_name", ""))
        self.kind, _reason = control_for(row)
        self.minimum, self.maximum = float(row["minimum"]), float(row["maximum"])
        self.unit = _gui()[4](row)
        self.drag = None
        self.lane = None
        self.inflight = None    # keyboard / spin box: a committed value whose regenerate has not ended
        self.queued = None      # ... and the newest value typed meanwhile

        widget = self.widget = QtGui.QWidget(parent)
        widget.setObjectName("FoamCADParamSlider_" + self.export)
        layout = QtGui.QHBoxLayout(widget)
        layout.setContentsMargins(2, 0, 2, 0)
        low = QtGui.QLabel(_text(self.minimum), widget)
        high = QtGui.QLabel(_text(self.maximum), widget)
        low.setObjectName("FoamCADParamSlider_%s_min" % self.export)
        high.setObjectName("FoamCADParamSlider_%s_max" % self.export)
        value = float(row.get("value", self.minimum) or 0.0)
        if self.kind == SPIN:
            control = QtGui.QSpinBox(widget)
            control.setRange(int(-(-self.minimum // 1)), int(self.maximum // 1))
            control.setValue(int(round(value)))
            control.setKeyboardTracking(False)  # a typed number commits on Enter or click outside
            control.valueChanged.connect(lambda number: self._stepped(int(number)))
        else:
            self.scale = slider_scale(self.minimum, self.maximum)
            control = QtGui.QSlider(QtCore.Qt.Horizontal, widget)
            control.setRange(0, self.scale.count - 1)
            control.setSingleStep(1)
            control.setPageStep(max(1, self.scale.count // 10))
            control.setValue(self.scale.index_of(value))
            control.setMinimumWidth(140)
            control.sliderPressed.connect(self._pressed)
            control.sliderReleased.connect(self._released)
            control.valueChanged.connect(self._moved)
        control.setObjectName("FoamCADParamSlider_%s_control" % self.export)
        control.setToolTip(tr("Drag to see the model follow; release applies the value as one undo step, "
                              "Esc during the drag puts it back"))
        self.control = control
        preview_button = QtGui.QToolButton(widget)
        preview_button.setObjectName("FoamCADParamRangePreview_" + self.export)
        preview_button.setIcon(widget.style().standardIcon(QtGui.QStyle.SP_MediaPlay))
        preview_button.setToolTip(tr("Range preview: step this parameter from Minimum to Maximum and back, "
                                     "without changing the model (Esc stops)"))
        preview_button.clicked.connect(lambda *_: owner.range_preview([self.row]))
        layout.addWidget(low)
        layout.addWidget(control, 1)
        layout.addWidget(high)
        layout.addWidget(preview_button)
        self.timer = QtCore.QTimer(widget)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._flush)
        control.installEventFilter(_ESCAPE.filter())
        _ESCAPE.cells[control] = self

    # ------------------------------------------------------------------ values

    def value_of(self, index):
        return int(index) if self.kind == SPIN else self.scale.value_at(index)

    def payload(self, value):
        return _gui()[5](self.row, value, self.unit)

    def show_value(self, value):
        """Put the control on `value` without a signal (Esc, refusal, range preview end)."""
        self.control.blockSignals(True)
        self.control.setValue(int(round(value)) if self.kind == SPIN else self.scale.index_of(value))
        self.control.blockSignals(False)

    # ------------------------------------------------------------------ the drag

    def _pressed(self):
        start = float(self.row.get("value", self.minimum) or 0.0)
        self.drag = DragState(start)
        self.lane = _Lane.open()
        if self.lane is None:
            self.owner.status(tr("{name}: previewing on release (no background preview worker)").format(
                name=self.row.get("display_name", self.export)))

    def _moved(self, index):
        value = self.value_of(index)
        if self.drag is None or not self.control.isSliderDown():
            self._stepped(value)  # a key, a click on the groove, the mouse wheel: one step, one undo step
            return
        self.owner.mark(self.export, _text(value), "pending", "")
        send = self.drag.move(value, time.perf_counter())
        if send is not None:
            self._tick(send)
        elif not self.drag.cancelled and not self.timer.isActive():
            self.timer.start(int(self.drag.due_in(time.perf_counter()) * 1000.0) + 1)

    def _flush(self):
        if self.drag is None:
            return
        send = self.drag.flush(time.perf_counter())
        if send is not None:
            self._tick(send)
        elif self.drag.waiting is not None:
            self.timer.start(int(self.drag.due_in(time.perf_counter()) * 1000.0) + 1)

    def _tick(self, value):
        if self.lane is None:
            return
        drag = self.drag

        def completed(result):
            _landed_record(self.lane)
            if drag is not self.drag or drag.cancelled:
                return
            if _refused(result):
                reason = (result.message if result is not None else "") or tr("refused")
                drag.answered(value, False, reason)
                self.owner.mark(self.export, _text(value), "refused", reason)
            else:
                drag.answered(value, True)
                if drag.latest == value:
                    self.owner.mark(self.export, _text(value), "ok", "")

        _Lane.ask(self.lane, {self.export: self.payload(value)}, completed)

    def escape(self) -> bool:
        """Esc: during a drag, drop the preview and put the slider back. True when it did something."""
        if self.drag is None or self.drag.cancelled:
            return False
        start = self.drag.cancel()
        self.timer.stop()
        _gui()[0].clear()
        self.show_value(start)
        self.owner.mark(self.export, _text(start), "ok", "")
        self.owner.status(tr("{name}: back at {value}; nothing changed").format(
            name=self.row.get("display_name", self.export), value=_text(start)))
        return True

    def _released(self):
        drag, self.drag = self.drag, None
        self.timer.stop()
        if drag is None:
            return
        if drag.cancelled:
            self.show_value(drag.start)
            return
        final = drag.release()
        preview = _gui()[0]
        if final is None:
            preview.clear()
            self.owner.mark(self.export, _text(drag.start), "ok", "")
            return
        preview.supersede_lane()  # no late tick may land on top of the committed result
        if drag.refusal and drag.latest != drag.last_good:
            # the model refused the value the slider stopped on: snap back to the newest value it took
            self.show_value(drag.last_good)
            if drag.last_good == drag.start:
                preview.clear()
                self.owner.mark(self.export, _text(final), "refused", drag.refusal)
                return
            self._commit(drag.last_good, drag.start, note=(_text(final), drag.refusal))
            return
        self._commit(final, drag.start)

    # ------------------------------------------------------------------ commit

    def _stepped(self, value):
        """One keyboard / spin-box step: one PARAM.REGENERATE (one undo step); the newest value wins."""
        if self.inflight is not None:
            self.queued = value
            self.owner.mark(self.export, _text(value), "pending", "")
            return
        start = float(self.row.get("value", self.minimum) or 0.0)
        if value == start:
            return
        self._commit(value, start)

    def _commit(self, value, start, note=None):
        """One PARAM.REGENERATE (or the pending design point). `note`: (text, reason) of a refused value the
        slider snapped back from, shown in red once the commit ended."""
        self.inflight = value
        self.owner.mark(self.export, _text(value), "pending", "")

        def then(result):
            _gui()[0].clear()
            self.inflight = None
            queued, self.queued = self.queued, None
            if _refused(result):
                reason = (result.message if result is not None else "") or tr("refused")
                self.show_value(start)
                self.owner.after_commit(self.export, _text(value), reason)
                return
            self.row = dict(self.row, value=value)
            if queued is not None and queued != value:
                self._commit(queued, value)
                return
            self.owner.after_commit(self.export, *(note or (_text(value), "")))

        self.owner.commit(self.row, self.payload(value), _text(value), then)


class _EscapeFilter:
    """One event filter for every slider control and, while it runs, the range preview."""

    def __init__(self):
        self.cells = {}
        self._filter = None
        self.running = None   # the RangePreview in progress

    def filter(self):  # pragma: no cover - requires a GUI session
        if self._filter is None:
            QtCore, _ = _qt()
            owner = self

            class Filter(QtCore.QObject):
                def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                    if event.type() == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape:
                        if owner.running is not None:
                            owner.running.stop(tr("Range preview stopped"))
                            return True
                        cell = owner.cells.get(watched)
                        if cell is not None and cell.escape():
                            return True
                    return False

            self._filter = Filter()
        return self._filter


_ESCAPE = _EscapeFilter()


def _dispatch():
    """BUG-2662: the one shared application event filter."""
    try:
        from . import event_dispatch
    except ImportError:  # pragma: no cover
        import event_dispatch  # type: ignore[no-redef]
    return event_dispatch


def reset():
    """The panel is about to rebuild its slider cells: forget the old controls."""
    _ESCAPE.cells.clear()


def dragging() -> bool:
    """A slider is held down (the panel defers a refresh that would delete it)."""
    return any(cell.drag is not None for cell in _ESCAPE.cells.values())


def _active_name():  # pragma: no cover - requires a GUI session
    import FoamApp  # noqa: PLC0415
    return getattr(FoamApp.ActiveDocument, "Name", None)


class RangePreview:  # pragma: no cover - requires a GUI session
    """Step each row from Minimum to Maximum in `steps` steps through the preview lane, frame after frame, then
    remove the overlay (the model never changed: it is back at its start value; no undo step)."""

    def __init__(self, rows, steps, owner, capture_dir=None):
        self.owner = owner
        self.frames = []
        for row in rows:
            kind, _reason = control_for(row)
            if kind == NONE:
                continue
            for value in preview_values(row["minimum"], row["maximum"], steps, integer=kind == SPIN):
                self.frames.append((row, value))
        self.capture_dir = capture_dir
        self.index = 0
        self.lane = None
        self.done = False
        self.saved = []

    def start(self):
        QtCore, _ = _qt()
        self.lane = _Lane.open()
        if self.lane is None:
            self.stop(tr("Range preview needs the background preview worker (it never rebuilds the model "
                         "itself); none is running"))
            return self
        if not self.frames:
            self.stop(tr("No parameter with a range to preview"))
            return self
        _ESCAPE.running = self
        _dispatch().install(QtCore.QCoreApplication.instance(), _ESCAPE.filter(), (QtCore.QEvent.KeyPress,))
        self.document = _active_name()
        self._watch()
        self._next()
        return self

    def _watch(self):
        """F-12-8: the frames of a document that is no longer the active one never come; end instead of waiting."""
        if self.done:
            return
        if _active_name() != self.document:
            self.stop(tr("Range preview stopped: another document is active. The model is at its start values"))
            return
        QtCore, _ = _qt()
        QtCore.QTimer.singleShot(300, self._watch)

    def _next(self):
        if self.done:
            return
        if self.index >= len(self.frames):
            self.stop(tr("Range preview finished: {count} frame(s); the model is at its start values").format(
                count=len(self.frames)))
            return
        row, value = self.frames[self.index]
        export = str(row.get("export_name", ""))
        unit = _gui()[4](row)
        self.owner.status(tr("Range preview {index}/{count}: {name} = {value}").format(
            index=self.index + 1, count=len(self.frames), name=row.get("display_name", export), value=_text(value)))

        def completed(result):
            _landed_record(self.lane)
            if self.done:
                return
            if self.capture_dir and not _refused(result):
                self._capture(export)
            self.index += 1
            QtCore, _ = _qt()
            QtCore.QTimer.singleShot(0, self._next)

        _Lane.ask(self.lane, {export: _gui()[5](row, value, unit)}, completed)

    def _capture(self, export):
        import os
        try:
            from .commands_views import save_image
        except ImportError:  # pragma: no cover
            from commands_views import save_image  # type: ignore[no-redef]
        path = os.path.join(self.capture_dir, "%s_%03d.png" % (export, self.index))
        try:
            self.saved.append(save_image(path, None, "Current"))
        except (ValueError, RuntimeError, OSError) as exc:
            self.owner.status(tr("Frame not saved: {reason}").format(reason=exc))

    def stop(self, text):
        if self.done:
            return
        self.done = True
        QtCore, _ = _qt()
        if _ESCAPE.running is self:
            _ESCAPE.running = None
            _dispatch().remove(QtCore.QCoreApplication.instance(), _ESCAPE.filter())
        _gui()[0].clear()
        self.owner.status(text)
