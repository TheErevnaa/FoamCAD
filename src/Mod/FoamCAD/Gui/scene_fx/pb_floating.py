# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# Floating properties panel ported from ShowRoom dtpanels/floating.py, LGPL-2.1-or-later; modified for FoamCAD:
# the stock property view and task view in a plain QFrame (no QML editor, no blurred backdrop, no section
# styles), stock QTabBar / QToolButton / QSizeGrip widgets, FoamCAD's Scene preferences.
"""PLAN-028 PB (PN22, PN23, PF34): the property view and the task view in a panel over the 3D view.

With the FloatingPanel preference on, the stock property editor and task view move into a frameless panel in
the corner of the 3D view, with Properties / Task tabs. The panel is Fixed (always open), Rolled up (only its
tab row until the mouse is over it) or Autohide (slides off to its side; the mouse at that screen edge brings
it back). A selection opens it (ShowOnSelection), a task dialog shows the Task tab (AutoTask) and keeps it open
(KeepOpenOnTask). Dragging the tab row moves it, the corner grip resizes it; the place is remembered
(PanelGeometry). Turning the preference off puts both widgets back where they came from.

The decisions (``tick``, ``placed``, ``parse_geometry`` ...) are pure so the unit tests read them without a GUI.
"""

from __future__ import annotations

from foamcad.scene import model as m

PANEL_NAME = "FoamCADFloatingPanel"
TABS = ("Properties", "Task")
HIDE_DELAY_MS = 1500   # outside the panel this long before it rolls up / slides away
GRACE_MS = 3000        # a panel shown by a selection or a task stays this long
TICK_MS = 100
EDGE_PX = 4            # the mouse this close to the screen edge brings an autohidden panel back
DEFAULT_GEOMETRY = (-16, 16, 340, 560)
MIN_SIZE = (220, 160)
MODE_TIPS = {"Fixed": "Fixed: always open", "Rolled up": "Rolled up: opens when the mouse is over it",
             "Autohide": "Autohide: slides away, touch the screen edge to bring it back"}


# ---------------------------------------------------------------------------------------------- pure parts
def mode_of(value) -> str:
    return value if value in m.PANEL_VISIBILITIES else "Fixed"


def next_mode(mode) -> str:
    modes = m.PANEL_VISIBILITIES
    return modes[(modes.index(mode_of(mode)) + 1) % len(modes)]


def easing_of(name) -> str:
    return name if name in m.PANEL_EASINGS else "OutQuart"


def anim_ms(value) -> int:
    try:
        return max(0, min(2000, int(value)))
    except (TypeError, ValueError):
        return 200


def parse_geometry(text) -> tuple:
    """(x, y, w, h) of a stored "x,y,w,h", the default when it does not read."""
    try:
        values = tuple(int(v) for v in str(text).split(","))
    except ValueError:
        return DEFAULT_GEOMETRY
    return values if len(values) == 4 else DEFAULT_GEOMETRY


def geometry_text(x, y, w, h, host_w) -> str:
    """The stored form: a panel on the right half keeps its distance from the right edge (negative x)."""
    if x + w / 2.0 > host_w / 2.0:
        x = -(host_w - (x + w - 1))
    return "%d,%d,%d,%d" % (int(x), int(y), int(w), int(h))


def placed(wanted, host_w, host_h) -> tuple:
    """Where the remembered (x, y, w, h) falls in a view area of host_w x host_h."""
    x, y, w, h = wanted
    w = max(MIN_SIZE[0], min(w, host_w))
    h = max(MIN_SIZE[1], min(h, host_h))
    if x < 0:
        x = host_w + x - w + 1
    return max(0, min(x, host_w - w)), max(0, min(y, host_h - h)), w, h


def side_of(x, w, host_w) -> str:
    return "left" if x + w / 2.0 < host_w / 2.0 else "right"


def tick(mode, *, inside: bool, busy: bool, outside_ms: int, step_ms: int = TICK_MS):
    """(action, outside_ms) of one timer step: action None, "roll" (Rolled up) or "slide" (Autohide)."""
    mode = mode_of(mode)
    if mode == "Fixed" or inside or busy:
        return None, 0
    outside_ms += step_ms
    if outside_ms < HIDE_DELAY_MS:
        return None, outside_ms
    return ("roll" if mode == "Rolled up" else "slide"), 0


def at_edge(side, x, host_w) -> bool:
    return x <= EDGE_PX - 1 if side == "left" else x >= host_w - EDGE_PX


def reveal_on_selection(mode, show_on_selection: bool, task_open: bool) -> bool:
    """A new selection opens the panel: always when Fixed, else with ShowOnSelection; never over a task."""
    return not task_open and (mode_of(mode) == "Fixed" or bool(show_on_selection))


def task_tab(auto_task: bool, dialog: bool, had_dialog: bool):
    """The tab to show when a task dialog opens or closes, or None (AutoTask off, or nothing changed)."""
    if not auto_task or dialog == had_dialog:
        return None
    return "Task" if dialog else "Properties"


# ---------------------------------------------------------------------------------------------- GUI
_PANEL = [None]
_OBSERVER = [None]


def _pref(key):  # pragma: no cover - GUI
    from . import preference

    return preference(key)


def _set_pref(key, value):  # pragma: no cover - GUI
    import FoamApp

    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Scene")
    if isinstance(value, bool):
        params.SetBool(key, value)
    elif isinstance(value, int):
        params.SetInt(key, value)
    else:
        params.SetString(key, str(value))


def _now_ms() -> int:  # pragma: no cover - GUI
    import time

    return int(time.monotonic() * 1000)


def _cursor_pos():  # pragma: no cover - GUI
    """The mouse in screen pixels (a GUI check puts a fixed point here, away from the desktop's real mouse)."""
    from PySide import QtGui

    return QtGui.QCursor.pos()


def _buttons_down() -> bool:  # pragma: no cover - GUI
    from PySide import QtCore, QtWidgets

    return QtWidgets.QApplication.mouseButtons() != QtCore.Qt.NoButton


def _find(class_name):  # pragma: no cover - GUI
    import FoamGui
    from PySide import QtWidgets

    found = [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QWidget)
             if w.metaObject().className() == class_name]
    visible = [w for w in found if w.isVisible()]
    return (visible or found or [None])[0]


def _host():  # pragma: no cover - GUI
    import FoamGui
    from PySide import QtWidgets

    window = FoamGui.getMainWindow()
    return window.findChild(QtWidgets.QMdiArea) or window.centralWidget()


class _Borrowed:  # pragma: no cover - GUI
    """A stock widget taken from its place, and how to give it back (a dock moves along with its widget)."""

    def __init__(self, widget):
        import FoamGui
        from PySide import QtCore, QtWidgets

        dock = widget.parentWidget()
        if isinstance(dock, QtWidgets.QDockWidget):
            window = FoamGui.getMainWindow()
            self.widget, self.parent, self.kind = dock, window, "dock"
            area = window.dockWidgetArea(dock)
            self.area = area if area != QtCore.Qt.NoDockWidgetArea else QtCore.Qt.RightDockWidgetArea
            self.floating, self.visible, self.title = dock.isFloating(), dock.isVisible(), dock.titleBarWidget()
            dock.setTitleBarWidget(QtWidgets.QWidget(dock))
            return
        self.widget, self.parent, self.kind, self.index, self.label = widget, widget.parentWidget(), "layout", 0, ""
        parent = self.parent
        tabs = parent.parentWidget() if isinstance(parent, QtWidgets.QStackedWidget) else None
        if isinstance(tabs, QtWidgets.QTabWidget):
            self.kind, self.parent, self.index = "tab", tabs, tabs.indexOf(widget)
            self.label, self.icon = tabs.tabText(self.index), tabs.tabIcon(self.index)
        elif isinstance(parent, QtWidgets.QSplitter):
            self.kind, self.index = "splitter", parent.indexOf(widget)
        elif parent is not None and parent.layout() is not None:
            self.index = parent.layout().indexOf(widget)

    def give_back(self):
        try:
            if self.kind == "dock":
                dock = self.widget
                dock.setParent(self.parent)
                dock.setTitleBarWidget(self.title)
                self.parent.addDockWidget(self.area, dock)
                dock.setFloating(self.floating)
                dock.setVisible(self.visible)
            elif self.kind == "tab":
                self.parent.insertTab(self.index, self.widget, self.icon, self.label)
            elif self.kind == "splitter":
                self.parent.insertWidget(self.index, self.widget)
            elif self.parent is not None:
                self.widget.setParent(self.parent)
                if self.parent.layout() is not None:
                    self.parent.layout().insertWidget(max(self.index, 0), self.widget)
            self.widget.show()
        except RuntimeError:  # the main window is closing
            pass


def _panel_class():  # pragma: no cover - GUI
    from PySide import QtCore, QtWidgets

    from ..i18n import tr

    class FloatingPanel(QtWidgets.QFrame):
        def __init__(self, host):
            super().__init__(host)
            self.setObjectName(PANEL_NAME)
            self.setFrameShape(QtWidgets.QFrame.StyledPanel)
            self.setAutoFillBackground(True)
            self.host = host
            self.borrowed = {}
            self.rolled, self.hidden_side = False, ""
            self.outside, self.shown_until, self.had_dialog, self.drag = 0, 0, False, None
            self.full_height, self.wanted = 0, DEFAULT_GEOMETRY
            column = QtWidgets.QVBoxLayout(self)
            column.setContentsMargins(4, 4, 4, 4)
            column.setSpacing(2)
            self.header = QtWidgets.QWidget(self)
            self.header.setObjectName(PANEL_NAME + "Header")
            row = QtWidgets.QHBoxLayout(self.header)
            row.setContentsMargins(0, 0, 0, 0)
            self.tabs = QtWidgets.QTabBar(self.header)
            self.tabs.setObjectName(PANEL_NAME + "Tabs")
            for name in TABS:
                self.tabs.addTab(tr(name))
            self.tabs.tabBarClicked.connect(self._clicked_tab)
            row.addWidget(self.tabs)
            row.addStretch(1)
            self.mode_button = QtWidgets.QToolButton(self.header)
            self.mode_button.setObjectName(PANEL_NAME + "Mode")
            self.mode_button.clicked.connect(lambda: self.set_mode(next_mode(self.mode())))
            self.select_button = self._toggle("Selection", "On selection", "ShowOnSelection")
            self.pin_button = self._toggle("Pin", "Keep open in a task", "KeepOpenOnTask")
            for button in (self.mode_button, self.select_button, self.pin_button):
                row.addWidget(button)
            column.addWidget(self.header)
            self.stack = QtWidgets.QStackedWidget(self)
            self.stack.setObjectName(PANEL_NAME + "Body")
            column.addWidget(self.stack, 1)
            grip = QtWidgets.QSizeGrip(self)
            grip.setObjectName(PANEL_NAME + "Grip")
            column.addWidget(grip, 0, QtCore.Qt.AlignRight | QtCore.Qt.AlignBottom)
            self.header.installEventFilter(self)
            self.anim = QtCore.QPropertyAnimation(self, b"geometry", self)
            self.timer = QtCore.QTimer(self)
            self.timer.setInterval(TICK_MS)
            self.timer.timeout.connect(self._tick)
            try:
                from .pb_scene import scale_font

                scale_font(self)
            except Exception:  # noqa: BLE001 - cosmetic only
                pass

        def _toggle(self, name, text, key):
            button = QtWidgets.QToolButton(self.header)
            button.setObjectName(PANEL_NAME + name)
            button.setText(tr(text))
            button.setCheckable(True)
            button.setChecked(bool(_pref(key)))
            button.toggled.connect(lambda on, k=key: _set_pref(k, bool(on)))
            return button

        # ----------------------------------------------------------------- widgets
        def adopt(self) -> bool:
            for tab, class_name in zip(TABS, ("Gui::PropertyView", "Gui::TaskView::TaskView")):
                widget = _find(class_name)
                if widget is None:
                    continue
                borrowed = _Borrowed(widget)
                self.borrowed[tab] = borrowed
                self.stack.addWidget(borrowed.widget)
                borrowed.widget.show()
            return "Properties" in self.borrowed

        def release(self):
            for borrowed in self.borrowed.values():
                self.stack.removeWidget(borrowed.widget)
                borrowed.give_back()
            self.borrowed.clear()

        def show_tab(self, name):
            borrowed = self.borrowed.get(name)
            if borrowed is not None:
                if self.stack.indexOf(borrowed.widget) < 0:  # taken back by the dock manager
                    self.stack.addWidget(borrowed.widget)
                self.stack.setCurrentWidget(borrowed.widget)
                self.tabs.setCurrentIndex(TABS.index(name))

        def _clicked_tab(self, index):
            name = TABS[index] if 0 <= index < len(TABS) else TABS[0]
            if self.mode() == "Rolled up" and not self.rolled and self.tabs.currentIndex() == index:
                self.roll(True)
            else:
                self.roll(False)
                self.show_tab(name)

        # ----------------------------------------------------------------- modes
        def mode(self):
            return mode_of(_pref("PanelVisibility"))

        def set_mode(self, mode):
            _set_pref("PanelVisibility", mode)
            self.apply_mode()

        def apply_mode(self):
            mode = self.mode()
            self.mode_button.setText(tr(mode))
            self.mode_button.setToolTip(tr(MODE_TIPS[mode]) + " (" + tr(next_mode(mode)) + ")")
            self.select_button.setEnabled(mode != "Fixed")
            curve = getattr(QtCore.QEasingCurve, easing_of(_pref("PanelEasing")))
            self.anim.setEasingCurve(curve)
            self.anim.setDuration(anim_ms(_pref("PanelAnimMs")))
            if mode != "Autohide" and self.hidden_side:
                self.slide(False)
            self.roll(mode == "Rolled up" and not self._busy())
            self.timer.start()

        def _animate(self, rect):
            self.anim.stop()
            if self.anim.duration() <= 0:
                self.setGeometry(rect)
                return
            self.anim.setStartValue(self.geometry())
            self.anim.setEndValue(rect)
            self.anim.start()

        def roll(self, rolled):
            if rolled == self.rolled:
                return
            rect = self.geometry()
            if rolled:
                self.full_height = rect.height()
                rect.setHeight(self.header.sizeHint().height() + 10)
            else:
                rect.setHeight(self.full_height or rect.height())
            self.rolled = rolled
            self.stack.setVisible(not rolled)
            self._animate(rect)

        def slide(self, away):
            x, y, w, h = placed(self.wanted, self.host.width(), self.host.height())
            if away:
                self.hidden_side = side_of(x, w, self.host.width())
                x = -w - 2 if self.hidden_side == "left" else self.host.width() + 2
            else:
                self.hidden_side = ""
            self._animate(QtCore.QRect(x, y, w, self.height()))

        def reveal(self, tab=None):
            self.shown_until = _now_ms() + GRACE_MS
            if self.hidden_side:
                self.slide(False)
            self.roll(False)
            if tab:
                self.show_tab(tab)
            self.raise_()

        def _busy(self):
            import FoamGui

            return (QtWidgets.QApplication.activePopupWidget() is not None
                    or _buttons_down()
                    or _now_ms() < self.shown_until or self.drag is not None
                    or (bool(_pref("KeepOpenOnTask")) and bool(FoamGui.Control.activeDialog())))

        def _tick(self):
            import FoamGui

            dialog = bool(FoamGui.Control.activeDialog())
            tab = task_tab(bool(_pref("AutoTask")), dialog, self.had_dialog)
            self.had_dialog = dialog
            if tab == "Task":
                self.reveal("Task")
            elif tab:
                self.show_tab(tab)
            mode = self.mode()
            if mode == "Fixed":
                return
            pos = self.host.mapFromGlobal(_cursor_pos())
            if mode == "Autohide" and self.hidden_side:
                if self.host.rect().contains(pos) and at_edge(self.hidden_side, pos.x(), self.host.width()):
                    self.reveal()
                return
            inside = self.geometry().adjusted(-4, -4, 4, 4).contains(pos)
            action, self.outside = tick(mode, inside=inside, busy=self._busy(), outside_ms=self.outside)
            if action == "roll":
                self.roll(True)
            elif action == "slide":
                self.slide(True)

        # ----------------------------------------------------------------- geometry
        def restore_geometry(self):
            self.wanted = parse_geometry(_pref("PanelGeometry"))
            self.setGeometry(*placed(self.wanted, self.host.width(), self.host.height()))

        def save_geometry(self):
            if self.hidden_side:
                return
            g = self.geometry()
            height = self.full_height if self.rolled else g.height()
            text = geometry_text(g.x(), g.y(), g.width(), height, self.host.width())
            self.wanted = parse_geometry(text)
            _set_pref("PanelGeometry", text)

        def resizeEvent(self, event):  # noqa: N802 - Qt API
            super().resizeEvent(event)
            if self.anim.state() != QtCore.QAbstractAnimation.Running and not self.rolled and self.isVisible():
                self.save_geometry()

        def eventFilter(self, watched, event):  # noqa: N802 - Qt API
            kind = event.type()
            if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
                self.drag = event.globalPos() - self.pos()
                return True
            if kind == QtCore.QEvent.MouseMove and self.drag is not None:
                p = event.globalPos() - self.drag
                self.move(max(0, min(p.x(), self.host.width() - self.width())),
                          max(0, min(p.y(), self.host.height() - self.height())))
                return True
            if kind == QtCore.QEvent.MouseButtonRelease and self.drag is not None:
                self.drag = None
                self.save_geometry()
                return True
            return False

    return FloatingPanel


class _Selection:  # pragma: no cover - GUI
    def _shown(self, *_args):
        import FoamGui

        panel = _PANEL[0]
        if panel is None:
            return
        if reveal_on_selection(panel.mode(), bool(_pref("ShowOnSelection")), bool(FoamGui.Control.activeDialog())):
            panel.reveal("Properties")

    def _cleared(self, *_args):
        pass

    addSelection = setSelection = _shown  # noqa: N815 - FoamCAD API
    removeSelection = clearSelection = _cleared  # noqa: N815


def occupied():  # pragma: no cover - GUI
    """(x, y, w, h) in screen pixels of the floating panel while it shows, else None (the light card avoids it)."""
    panel = _PANEL[0]
    try:
        if panel is None or panel.isHidden() or panel.hidden_side:
            return None
        top_left = panel.mapToGlobal(panel.rect().topLeft())
        return top_left.x(), top_left.y(), panel.width(), panel.height()
    except RuntimeError:
        return None


def start():  # pragma: no cover - GUI
    import FoamApp
    import FoamGui

    if _PANEL[0] is not None:
        _PANEL[0].apply_mode()
        return _PANEL[0]
    host = _host()
    if host is None:
        return None
    panel = _panel_class()(host)
    if not panel.adopt():
        panel.release()
        panel.deleteLater()
        FoamApp.Console.PrintWarning("[FoamCAD] the property view was not found; the floating panel needs it.\n")
        return None
    _PANEL[0] = panel
    panel.restore_geometry()
    panel.show_tab("Properties")
    panel.show()
    panel.raise_()
    panel.apply_mode()
    if _OBSERVER[0] is None:
        _OBSERVER[0] = _Selection()
        FoamGui.Selection.addObserver(_OBSERVER[0])
    return panel


def stop():  # pragma: no cover - GUI
    import FoamGui

    if _OBSERVER[0] is not None:
        FoamGui.Selection.removeObserver(_OBSERVER[0])
        _OBSERVER[0] = None
    panel, _PANEL[0] = _PANEL[0], None
    if panel is not None:
        panel.timer.stop()
        panel.save_geometry()
        panel.release()
        panel.hide()
        panel.deleteLater()


def apply_prefs():  # pragma: no cover - GUI
    """Start or stop the panel after the FloatingPanel preference changed (the Preferences page calls it)."""
    if _pref("FloatingPanel"):
        start()
    else:
        stop()


def set_enabled(on: bool):  # pragma: no cover - GUI
    _set_pref("FloatingPanel", bool(on))
    apply_prefs()
    return _PANEL[0] is not None


def state() -> dict:  # pragma: no cover - GUI
    """What the GUI bridge reports about the panel."""
    panel = _PANEL[0]
    if panel is None:
        return {"enabled": bool(_pref("FloatingPanel")), "shown": False}
    return {"enabled": True, "shown": not panel.isHidden() and not panel.hidden_side, "mode": panel.mode(),
            "rolled": panel.rolled, "hidden_side": panel.hidden_side,
            "tab": TABS[max(0, panel.tabs.currentIndex())], "tabs": sorted(panel.borrowed)}


def install() -> None:  # pragma: no cover - GUI
    """At startup: open the panel once the main window is complete."""
    try:
        if _pref("FloatingPanel"):
            from PySide import QtCore

            QtCore.QTimer.singleShot(1500, apply_prefs)
    except Exception:  # noqa: BLE001 - never block the start
        pass
