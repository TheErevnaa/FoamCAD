# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX-0.8 / P0.3: an in-product frame-time sampler, off until the status bar toggles it.

Frame time is the gap between two consecutive renders of the 3D view. A gap longer
than ``idle_gap_s`` means the view sat idle (Coin renders on demand), which is not
a slow frame, so it is left out. ``FrameSampler`` holds the maths and takes the
clock as an argument; ``FrameProbe`` hooks a live view with a ``SoCallback`` at the
head of its scene graph, so the sampler costs nothing while it is off.
"""

from __future__ import annotations

import time
import hashlib
import os
from collections import deque
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: BUG-902: whether the chip is shown is remembered per saved document under this group.
CHIP_PREF = "User parameter:BaseApp/Preferences/Mod/FoamCAD/FrameChip"


def document_key(file_name) -> str | None:
    """The parameter name that remembers the chip for the document saved at *file_name*.

    None for a document that was never saved: it has no identity to remember it under,
    so its chip lasts the session only.
    """
    if not file_name:
        return None
    normal = os.path.normcase(os.path.abspath(str(file_name)))
    return hashlib.sha1(normal.encode("utf-8")).hexdigest()[:16]


class FrameSampler:
    def __init__(self, window: int = 600, idle_gap_s: float = 0.5, merge_gap_s: float = 0.004):
        self.window = int(window)
        self.idle_gap_s = float(idle_gap_s)
        #: BUG-2243: render passes closer than this (extra passes, the nav cube's own action) are one frame.
        self.merge_gap_s = float(merge_gap_s)
        self._last: float | None = None
        self._gaps: deque[float] = deque(maxlen=self.window)

    def frame(self, now: float) -> None:
        """Note that a frame was rendered at monotonic time *now*."""
        if self._last is not None:
            gap = now - self._last
            if 0.0 <= gap < self.merge_gap_s:
                return
            if 0.0 < gap <= self.idle_gap_s:
                self._gaps.append(gap)
        self._last = now

    def reset(self) -> None:
        self._last = None
        self._gaps.clear()

    def stats(self) -> dict:
        gaps = sorted(self._gaps)
        if not gaps:
            return {"frames": 0, "mean_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0,
                    "max_ms": 0.0, "fps": 0.0}

        def percentile(fraction: float) -> float:
            return gaps[min(len(gaps) - 1, int(round(fraction * (len(gaps) - 1))))] * 1000.0

        mean = sum(gaps) / len(gaps) * 1000.0
        return {"frames": len(gaps), "mean_ms": round(mean, 3), "p50_ms": round(percentile(0.50), 3),
                "p95_ms": round(percentile(0.95), 3), "p99_ms": round(percentile(0.99), 3),
                "max_ms": round(gaps[-1] * 1000.0, 3), "fps": round(1000.0 / mean, 3)}

    def chip_text(self) -> str:
        stats = self.stats()
        if not stats["frames"]:
            return tr("frames: waiting")
        return tr("{fps:.0f} fps | p95 {p95_ms:.0f} ms | max {max_ms:.0f} ms").format(
                   fps=stats['fps'], p95_ms=stats['p95_ms'], max_ms=stats['max_ms'])


class FrameProbe:  # pragma: no cover - needs a live Coin view
    """Counts renders of one 3D view into a ``FrameSampler``."""

    def __init__(self, sampler: FrameSampler | None = None):
        self.sampler = sampler or FrameSampler()
        self._view = None
        self._node = None
        self._root = None

    @property
    def attached(self) -> bool:
        return self._node is not None

    def attach(self, view) -> bool:
        if self._node is not None and view is self._view:
            return True
        self.detach()
        try:
            from pivy import coin

            root = view.getSceneGraph()
            node = coin.SoCallback()
            node.setCallback(self._render)
            root.insertChild(node, 0)
        except Exception:  # noqa: BLE001 - no pivy / a view without a scene graph
            return False
        self._view, self._node, self._root = view, node, root
        return True

    def detach(self) -> None:
        if self._node is not None:
            try:
                self._root.removeChild(self._node)
            except Exception:  # noqa: BLE001 - the view closed first
                pass
        self._view = self._node = self._root = None

    def _render(self, _data, action) -> None:
        from pivy import coin

        if action.isOfType(coin.SoGLRenderAction.getClassTypeId()):
            self.sampler.frame(time.monotonic())


class PaintProbe:  # pragma: no cover - needs a live Qt view
    """Counts paints of a non-3D view (sketch sheet, drawing page, spreadsheet) into a ``FrameSampler``.

    Those views have no Coin scene graph to hook, so the widget's own paint events stand in for frames.
    """

    def __init__(self, sampler: FrameSampler | None = None):
        self.sampler = sampler or FrameSampler()
        self._widget = None
        self._filter = None

    @property
    def attached(self) -> bool:
        return self._filter is not None

    def attach(self, widget) -> bool:
        if self._filter is not None and widget is self._widget:
            return True
        self.detach()
        try:
            from PySide import QtCore

            sampler = self.sampler

            class _Filter(QtCore.QObject):
                def eventFilter(self, _obj, event):  # noqa: N802 - Qt override
                    if event.type() == QtCore.QEvent.Paint:
                        sampler.frame(time.monotonic())
                    return False

            self._filter = _Filter(widget)
            widget.installEventFilter(self._filter)
        except Exception:  # noqa: BLE001 - no widget / Qt object already gone
            self._filter = None
            return False
        self._widget = widget
        return True

    def detach(self) -> None:
        if self._filter is not None and self._widget is not None:
            try:
                self._widget.removeEventFilter(self._filter)
            except Exception:  # noqa: BLE001 - the view closed first
                pass
        self._widget = self._filter = None


_CONTROL = {}


def install_status_toggle(body, layout, before, menu):  # pragma: no cover - GUI host
    """A checkable "Frame time" entry in the status bar's More menu and a chip that shows the reading.

    Off for a document never switched on; the tick is remembered per saved document (BUG-902) and
    follows the active document. The 3D view is sampled through a Coin callback, any other view
    (sketch sheet, drawing page, spreadsheet) through its widget's paint events; nothing is hooked
    while the chip is off.
    """
    import FoamApp
    import FoamGui
    from PySide import QtCore, QtWidgets

    chip = QtWidgets.QLabel(tr("frames: waiting"), body)
    chip.setObjectName("FoamCADFrameTime")
    chip.setToolTip(tr("Frame time of the active view: frames per second, 95th-percentile and worst frame "
                    "over the last 600 frames. Idle gaps are not counted."))
    chip.setStyleSheet("QLabel#FoamCADFrameTime { border: 1px solid palette(mid); border-radius: 3px; "
                       "padding: 1px 8px; }")
    chip.hide()
    layout.insertWidget(layout.indexOf(before), chip)
    probe = FrameProbe()
    paint_probe = PaintProbe(probe.sampler)  # shares the sampler: one reading, whichever view is active
    timer = QtCore.QTimer(body)
    timer.setInterval(1000)
    action = menu.addAction(tr("Frame time"))
    action.setCheckable(True)
    action.setToolTip(tr("Show the active view's frame rate in the status bar (remembered per saved document)"))
    state = {"restoring": False, "view": None, "session": {}}

    def active_widget():
        mdi = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
        # currentSubWindow, not activeSubWindow: the latter is None while another application is in front
        sub = mdi.currentSubWindow() if mdi is not None else None
        return sub.widget() if sub is not None else None

    def refresh():
        view = FoamGui.activeView()
        key = (id(view), id(active_widget()))
        if state["view"] != key:
            state["view"] = key
            probe.sampler.reset()  # a different view: its gaps are not this one's
        if view is not None and hasattr(view, "getSceneGraph"):
            paint_probe.detach()
            probe.attach(view)
            chip.setText(probe.sampler.chip_text())
            return
        probe.detach()
        widget = active_widget()
        if widget is not None and paint_probe.attach(widget):
            chip.setText(probe.sampler.chip_text())
        else:
            paint_probe.detach()
            chip.setText(tr("frames: no view"))

    def remember(checked):
        doc = FoamApp.ActiveDocument
        key = document_key(getattr(doc, "FileName", "") if doc is not None else "")
        if key:
            FoamApp.ParamGet(CHIP_PREF).SetBool(key, bool(checked))
        elif doc is not None:
            state["session"][doc.Name] = bool(checked)  # never saved: this session only

    def toggled(checked):
        if checked:
            probe.sampler.reset()
            state["view"] = None
            refresh()
            chip.show()
            timer.start()
        else:
            timer.stop()
            probe.detach()
            paint_probe.detach()
            probe.sampler.reset()
            chip.hide()
        if not state["restoring"]:
            remember(checked)

    def follow_document(*_args):
        """The chip's state is the active document's: switch it when another document comes forward."""
        doc = FoamApp.ActiveDocument
        key = document_key(getattr(doc, "FileName", "") if doc is not None else "")
        if key:
            want = FoamApp.ParamGet(CHIP_PREF).GetBool(key, False)
        else:
            want = state["session"].get(doc.Name if doc is not None else "", False)
        if want != action.isChecked():
            state["restoring"] = True
            try:
                action.setChecked(want)
            finally:
                state["restoring"] = False

    timer.timeout.connect(refresh)
    action.toggled.connect(toggled)
    mdi = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    if mdi is not None:
        mdi.subWindowActivated.connect(follow_document)
    _CONTROL.update(chip=chip, action=action, probe=probe, paint_probe=paint_probe, timer=timer,
                    refresh=refresh, follow_document=follow_document)
    body._foamcad_frame_chip = chip
    return chip
