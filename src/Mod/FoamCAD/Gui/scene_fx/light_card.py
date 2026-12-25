# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2025-2026 OficineRobotica -- floating light editor (ShowRoom dtpanels/overlay.py), modified for
# FoamCAD (PLAN-028 SR-1, PA)
"""The floating light card: the everyday options of the one selected light, in the corner of its 3D view.

On, intensity, colour (five swatches and a colour dialog), shadows and what the light's kind adds -- the cone of
a spot, the compass direction, height and Morning / Noon / Evening of a sun (the one it stands on is checked),
the height of a point light -- the kind's quick actions (spot: Aim at the model, From the view; sun: From the
view; point: Above the model, At the camera), Pin (the card stays on that light when the selection moves on),
Close (the card stays away until another light is selected), All options (the light panel) and the hint that a
double-click on the light opens it too. Its off switch is the preference Scene > Floating light card.

A slider shows its value live on the light (Coin only, ``SceneDisplay.live``) while it moves and writes the
document once, one CAD.SCENE.LIGHT.SET, when it is let go; a step from the keyboard or the wheel commits after
``COMMIT_MS`` of quiet, so a run of steps is one undo step too.

PLAN-028 PB (PN11-PN19): the reference card's width and place (below the navigation cube), its 700 ms burst, a
typed intensity beside the slider, a compass dial, the spot's soft edge, the quick actions of each kind (Aim at
the model, From the view, Above the model, At the camera), Close (hidden until another light is selected), the
hint line and double click for every option; it steps aside while a task dialog is open and keeps clear of a
floating property view.
"""

from __future__ import annotations

from foamcad.scene import model as m

COMMIT_MS = 700  # PLAN-028 PB (PN12): the reference's burst
CARD_NAME = "FoamCADLightCard"
_STATE = {"card": None, "pinned": None, "closed": None}  # pinned / closed: (document name, light name)
HINT = "Double click for every option"


def closed_for(closed, target):
    """(still closed, keep) for the card's Close: it stays away from the light it was closed on; any other target
    clears it (upstream overlay.py: hidden until another light is selected)."""
    if closed is None:
        return False, None
    if target == closed:
        return True, closed
    return False, None


# PLAN-028 PB (PN11, PN14, PN18) ------------------------------------------------------------------ pure parts
WIDTH, TOP, MARGIN = 330, 150, 14  # the reference card: below the navigation cube
TASK_POLL_MS = 400


def card_origin(view_width: int, card_width: int = WIDTH) -> tuple[int, int]:
    """Top-left corner of the card in its view: MARGIN from the right edge, TOP from the top."""
    return max(MARGIN, int(view_width) - int(card_width) - MARGIN), TOP


def step_aside(card, panel):
    """x of a card (x, y, w, h) moved left of a floating panel (x, y, w, h) it overlaps, else its own x."""
    cx, cy, cw, ch = card
    px, py, pw, ph = panel
    if cx < px + pw and px < cx + cw and cy < py + ph and py < cy + ch:
        return max(0, px - cw - MARGIN)
    return cx


def dial_value(azimuth: float) -> int:
    """QDial position of a compass azimuth: a wrapping dial starts at the bottom, north is drawn at the top."""
    return int(round(azimuth + 180.0)) % 360


def dial_azimuth(value: int) -> float:
    return float((int(value) + 180) % 360)


def height_range(extent) -> tuple[float, float]:
    """(lowest, highest) height the point light's slider offers round a model of `extent` (gizmo_math)."""
    _centre, zmin, radius = extent
    return zmin, zmin + 4.0 * radius


def _target():  # pragma: no cover - GUI
    """(document, light) the card is for, or (None, None)."""
    import FoamApp

    from . import selected_light

    pinned = _STATE["pinned"]
    if pinned is not None:
        doc = FoamApp.listDocuments().get(pinned[0])
        light = doc.getObject(pinned[1]) if doc is not None else None
        if light is not None:
            return doc, light
        _STATE["pinned"] = None
    doc = FoamApp.ActiveDocument
    return (doc, selected_light(doc)) if doc is not None else (None, None)


def refresh() -> None:  # pragma: no cover - GUI
    """Show the card for the selected (or pinned) light, filled from the document; hide it otherwise."""
    from . import display_of, preference

    card = _STATE["card"]
    doc, light = _target()
    hidden, _STATE["closed"] = closed_for(_STATE["closed"], (doc.Name, light.Name) if light is not None else None)
    if not preference("FloatingLightCard") or light is None or hidden or _task_open():
        if card is not None:
            card.hide()
        return
    display = display_of(doc, create=False)
    if display is None or light.Name not in display.values:
        if card is not None:
            card.hide()
        return
    if card is None:
        card = _STATE["card"] = LightCard()
    card.show_for(doc, light, display)


def _task_open() -> bool:  # pragma: no cover - GUI
    """PN18: a task dialog is open (the card steps aside for it)."""
    try:
        import FoamGui

        return bool(FoamGui.Control.activeDialog())
    except Exception:  # noqa: BLE001
        return False


def _qt():  # pragma: no cover - GUI
    from PySide import QtCore, QtGui, QtWidgets

    return QtCore, QtGui, QtWidgets


def _make_card_class():  # pragma: no cover - GUI
    QtCore, QtGui, QtWidgets = _qt()

    from foamcad.scene import light_actions as la

    from ..commands import invoke
    from ..i18n import tr
    from ..number_box import number_spin_box
    from . import gizmo_math as gm

    class _LightCard(QtWidgets.QFrame):
        def __init__(self):
            import FoamGui

            super().__init__(FoamGui.getMainWindow())
            self.setObjectName(CARD_NAME)
            self.setWindowFlags(QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint)
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
            self.setFrameShape(QtWidgets.QFrame.StyledPanel)
            self.doc = self.light = self.display = None
            self.kind = ""
            self.pending: dict = {}
            self.timer = QtCore.QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.setInterval(COMMIT_MS)
            self.timer.timeout.connect(self.commit)
            layout = QtWidgets.QVBoxLayout(self)
            layout.setContentsMargins(8, 6, 8, 8)
            top = QtWidgets.QHBoxLayout()
            self.title = QtWidgets.QLabel(self)
            self.title.setObjectName(CARD_NAME + "Title")
            self.on = self._check(tr("On"), "On", "on")
            self.pin = QtWidgets.QToolButton(self)
            self.pin.setObjectName(CARD_NAME + "Pin")
            self.pin.setText(tr("Pin"))
            self.pin.setCheckable(True)
            self.pin.setToolTip(tr("Keep the card on this light when the selection changes"))
            self.pin.toggled.connect(self._pinned)
            self.close_button = QtWidgets.QToolButton(self)
            self.close_button.setObjectName(CARD_NAME + "Close")
            self.close_button.setIcon(self.style().standardIcon(QtWidgets.QStyle.SP_TitleBarCloseButton))
            self.close_button.setAutoRaise(True)
            self.close_button.setToolTip(tr("Close the card until another light is selected"))
            self.close_button.clicked.connect(self._close)
            top.addWidget(self.title, 1)
            top.addWidget(self.on)
            top.addWidget(self.pin)
            top.addWidget(self.close_button)
            layout.addLayout(top)
            self.setFixedWidth(WIDTH)  # PN11
            self.form = QtWidgets.QFormLayout()
            layout.addLayout(self.form)
            self.rows: dict = {}
            self.intensity = self._slider("Intensity", tr("Intensity"), 0, 100)
            self.intensity_box = number_spin_box(self)  # PN13: the typed value beside the slider
            self.intensity_box.setObjectName(CARD_NAME + "IntensityValue")
            self.intensity_box.setRange(0.0, 1.0)
            self.intensity_box.setSingleStep(0.05)
            self.intensity_box.setDecimals(2)
            self.intensity_box.setToolTip(tr("Intensity of the light, 0..1"))
            self.intensity_box.editingFinished.connect(self._typed_intensity)
            self._pair("Intensity", self.intensity_box)
            self.colour = QtWidgets.QPushButton(self)
            self.colour.setObjectName(CARD_NAME + "Color")
            self.colour.setToolTip(tr("Colour of the light"))
            self.colour.clicked.connect(self._pick_colour)
            self._row("Color", tr("Colour"), self.colour)
            swatches = QtWidgets.QHBoxLayout()
            self.swatches = QtWidgets.QWidget(self)
            self.swatches.setLayout(swatches)
            swatches.setContentsMargins(0, 0, 0, 0)
            for index, colour in enumerate(m.LIGHT_COLORS):
                swatch = QtWidgets.QToolButton(self.swatches)
                swatch.setObjectName(CARD_NAME + "Swatch%d" % index)
                swatch.setToolTip(colour)
                swatch.setFixedSize(22, 22)
                swatch.setStyleSheet("background-color: %s; border: 1px solid #9aa0a6; border-radius: 4px" % colour)
                swatch.clicked.connect(lambda _c=False, c=colour: self._commit_now({"color": c}))
                swatches.addWidget(swatch)
            swatches.addStretch(1)
            self._row("Swatches", "", self.swatches)
            self.shadows = self._check(tr("Casts shadows"), "Shadows", "cast_shadows")
            self._row("CastShadows", "", self.shadows)
            self.cone = self._slider("CutOffAngle", tr("Cone half angle"), 1, min(89, int(gm.CONE_MAX)))
            self.soft = self._slider("DropOffRate", tr("Soft edge"), 0, 100)  # PN15
            self.azimuth = QtWidgets.QDial(self)  # PN14: a compass dial, north at the top
            self.azimuth.setObjectName(CARD_NAME + "Azimuth")
            self.azimuth.setRange(0, 359)
            self.azimuth.setWrapping(True)
            self.azimuth.setNotchesVisible(True)
            self.azimuth.setNotchTarget(15.0)
            self.azimuth.setFixedHeight(72)
            self.azimuth.setToolTip(tr("Compass direction the light comes from: 0 = from +Y, 90 = from +X"))
            self.azimuth.valueChanged.connect(lambda v: self._moved("Azimuth", v, self.azimuth))
            self.azimuth.sliderReleased.connect(self.commit)
            self._row("Azimuth", tr("Comes from"), self.azimuth)
            self.elevation = self._slider("Elevation", tr("Height above horizon"), 0, 90)
            presets = QtWidgets.QHBoxLayout()
            self.presets = QtWidgets.QWidget(self)
            self.presets.setLayout(presets)
            presets.setContentsMargins(0, 0, 0, 0)
            self.preset_buttons = {}
            for name in m.SUN_PRESETS:
                button = QtWidgets.QPushButton(tr(name), self.presets)
                button.setObjectName(CARD_NAME + name)
                button.setCheckable(True)
                button.clicked.connect(lambda _c=False, n=name: self._preset(n))
                presets.addWidget(button)
                self.preset_buttons[name] = button
            self._row("Presets", "", self.presets)
            self.height = self._slider("Height", tr("Height over the model"), 0, 1000)
            actions = QtWidgets.QHBoxLayout()
            self.actions = QtWidgets.QWidget(self)
            self.actions.setLayout(actions)
            actions.setContentsMargins(0, 0, 0, 0)
            self.action_buttons = {}
            for action in (la.AIM_AT_MODEL, la.FROM_VIEW, la.ABOVE_MODEL, la.AT_CAMERA):
                button = QtWidgets.QPushButton(tr(la.ACTION_LABELS[action]), self.actions)
                button.setObjectName(CARD_NAME + "Action_" + action)
                button.clicked.connect(lambda _c=False, a=action: self._action(a))
                actions.addWidget(button)
                self.action_buttons[action] = button
            layout.addWidget(self.actions)
            bottom = QtWidgets.QHBoxLayout()
            self.hint = QtWidgets.QLabel(tr(HINT), self)
            self.hint.setObjectName(CARD_NAME + "Hint")
            self.hint.setEnabled(False)  # the palette's dimmed text: a hint, not a control
            more = QtWidgets.QPushButton(tr("All options…"), self)
            more.setObjectName(CARD_NAME + "AllOptions")
            more.clicked.connect(self._all_options)
            bottom.addWidget(self.hint, 1)
            bottom.addWidget(more)
            layout.addLayout(bottom)
            try:
                from .pb_scene import scale_font  # PF08: FontScale

                scale_font(self)
            except Exception:  # noqa: BLE001 - cosmetic only
                pass
            self.task_timer = QtCore.QTimer(self)  # PN18: step aside while a task dialog is open
            self.task_timer.setInterval(TASK_POLL_MS)
            self.task_timer.timeout.connect(self._watch_task)

        # ---------------------------------------------------------------------------------- parts
        def _row(self, key, label, widget):
            caption = QtWidgets.QLabel(label, self) if label else None
            self.form.addRow(caption, widget)
            self.rows[key] = (caption, widget)

        def _check(self, text, name, key):
            box = QtWidgets.QCheckBox(text, self)
            box.setObjectName(CARD_NAME + name)
            box.toggled.connect(lambda state, k=key: self._commit_now({k: bool(state)}))
            return box

        def _slider(self, prop, label, low, high):
            slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, self)
            slider.setObjectName(CARD_NAME + prop)
            slider.setRange(low, high)
            slider.valueChanged.connect(lambda value, p=prop, s=slider: self._moved(p, value, s))
            slider.sliderReleased.connect(self.commit)
            self._row(prop, label, slider)
            return slider

        def _pair(self, key, widget):
            """Put `widget` beside the row `key`'s widget (PN13)."""
            caption, slider = self.rows[key]
            index, _role = self.form.getWidgetPosition(slider)
            self.form.removeWidget(slider)
            holder = QtWidgets.QWidget(self)
            pair = QtWidgets.QHBoxLayout(holder)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.addWidget(slider, 1)
            pair.addWidget(widget)
            self.form.setWidget(index, QtWidgets.QFormLayout.FieldRole, holder)
            self.rows[key] = (caption, holder)

        def _show_row(self, key, shown):
            caption, widget = self.rows[key]
            widget.setVisible(shown)
            if caption is not None:
                caption.setVisible(shown)

        # ---------------------------------------------------------------------------------- filling
        def show_for(self, doc, light, display):
            self.doc, self.light, self.display = doc, light, display
            self.kind = display.kinds[light.Name]
            values = display.values[light.Name]
            widgets = (self.on, self.shadows, self.intensity, self.cone, self.azimuth, self.elevation,
                       self.height, self.pin, self.intensity_box, self.soft, *self.preset_buttons.values())
            for widget in widgets:
                widget.blockSignals(True)
            try:
                self.title.setText(display.labels.get(light.Name, light.Name))
                self.on.setChecked(bool(values.get("on", True)))
                self.pin.setChecked(_STATE["pinned"] == (doc.Name, light.Name))
                self.intensity.setValue(round(100 * float(values.get("Intensity", m.DEFAULT_INTENSITY))))
                self.intensity_box.setValue(float(values.get("Intensity", m.DEFAULT_INTENSITY)))
                self.soft.setValue(round(100 * float(values.get("DropOffRate", 0.0))))
                self.shadows.setChecked(bool(values.get("CastShadows")))
                self.cone.setValue(round(float(values.get("CutOffAngle", 45.0))))
                self.azimuth.setValue(dial_value(float(values.get("Azimuth", 0.0))))
                self.elevation.setValue(max(0, round(float(values.get("Elevation", 45.0)))))
                low, high = height_range(display.gizmos.extent())
                self.height_span = (low, high)
                z = float(values.get("Location", (0.0, 0.0, 0.0))[2])
                self.height.setValue(round(1000 * (z - low) / max(high - low, 1e-9)))
                active = la.active_presets(values.get("Azimuth", 0.0), values.get("Elevation", 45.0))
                for name, button in self.preset_buttons.items():
                    button.setChecked(name in active)
            finally:
                for widget in widgets:
                    widget.blockSignals(False)
            colour = values.get("Color", m.DEFAULT_LIGHT_COLOR)
            self.colour.setStyleSheet("background-color: rgb(%d,%d,%d)" % tuple(round(255 * c) for c in colour))
            self._show_row("CastShadows", self.kind in m.CASTING_KINDS)
            self._show_row("CutOffAngle", self.kind == m.KIND_SPOT)
            self._show_row("DropOffRate", self.kind == m.KIND_SPOT)
            for key in ("Azimuth", "Elevation", "Presets"):
                self._show_row(key, self.kind == m.KIND_DIRECTIONAL)
            self._show_row("Height", self.kind == m.KIND_POINT)
            shown = la.KIND_ACTIONS.get(self.kind, ())
            for action, button in self.action_buttons.items():
                button.setVisible(action in shown)
            self.adjustSize()
            self._place()
            self.show()
            self.task_timer.start()

        def _place(self):
            from . import _active_view_widget

            widget = _active_view_widget()
            if widget is None:
                return
            corner = widget.mapToGlobal(QtCore.QPoint(*card_origin(widget.width(), self.width())))
            panel = _floating_rect()  # PN18: keep clear of a floating property view
            if panel is not None:
                corner.setX(step_aside((corner.x(), corner.y(), self.width(), self.height()), panel))
            self.move(corner)

        def _watch_task(self):
            if _task_open():
                if self.isVisible():
                    self.hide()
            elif not self.isVisible():
                self.task_timer.stop()
                refresh()

        def _typed_intensity(self):
            if self.light is not None:
                value = float(self.intensity_box.value())
                if abs(value - float(self.display.values[self.light.Name].get("Intensity", -1))) > 1e-9:
                    self._commit_now({"intensity": value})

        def mouseDoubleClickEvent(self, event):  # noqa: N802 - Qt API (PN19)
            self._all_options()
            event.accept()

        # ---------------------------------------------------------------------------------- editing
        def _changes(self, prop, value):
            values = self.display.values[self.light.Name]
            if prop == "Intensity":
                return {"Intensity": value / 100.0}
            if prop == "Azimuth":
                return {"Azimuth": dial_azimuth(value)}
            if prop == "DropOffRate":
                return {"DropOffRate": value / 100.0}
            if prop in ("CutOffAngle", "Elevation"):
                return {prop: float(value)}
            if prop == "Height":
                low, high = self.height_span
                x, y, _z = values["Location"]
                return {"Location": (x, y, low + (high - low) * value / 1000.0)}
            return {}

        def _moved(self, prop, value, slider):
            if self.light is None:
                return
            changes = self._changes(prop, value)
            self.pending.update(changes)
            if prop == "Intensity":  # PN13: the typed value follows the slider
                self.intensity_box.blockSignals(True)
                self.intensity_box.setValue(value / 100.0)
                self.intensity_box.blockSignals(False)
            try:  # Coin only: a sun's direction follows its compass and height, a spot stays aimed
                shown = m.link_light(self.kind, self.display.values[self.light.Name], self.pending)
            except m.SceneError:
                return
            self.display.live(self.light.Name, shown)
            if not slider.isSliderDown():
                self.timer.start()

        def commit(self):
            self.timer.stop()
            if not self.pending or self.light is None:
                return
            from . import gizmo_math

            params = gizmo_math.drag_params(self.light.Name, self.pending)
            if "Intensity" in self.pending:
                params["intensity"] = float(self.pending["Intensity"])
            if "DropOffRate" in self.pending:
                params["drop_off_rate"] = float(self.pending["DropOffRate"])
            self.pending = {}
            invoke(m.OP_LIGHT_SET, **params)

        def _commit_now(self, params):
            if self.light is not None:
                invoke(m.OP_LIGHT_SET, light=self.light.Name, **params)

        def _preset(self, name):
            azimuth, elevation = m.SUN_PRESETS[name]
            self.preset_buttons[name].setChecked(name in la.active_presets(
                *(self.display.values[self.light.Name].get(k, 0.0) for k in ("Azimuth", "Elevation"))))
            self._commit_now({"azimuth": azimuth, "elevation": elevation})

        def _pick_colour(self):
            if self.light is None:
                return
            rgb = self.display.values[self.light.Name].get("Color", m.DEFAULT_LIGHT_COLOR)
            start = QtGui.QColor.fromRgbF(*[float(c) for c in rgb])
            colour = QtWidgets.QColorDialog.getColor(start, self, tr("Light colour"))
            if colour.isValid() and self.light is not None:  # BUG-5047: the light can go under the dialog
                self._commit_now({"color": [colour.redF(), colour.greenF(), colour.blueF()]})

        def _action(self, action):
            from . import panels

            if self.light is not None:
                panels.run_action(self.doc, self.light, action)

        def _close(self):
            if self.light is not None:
                _STATE["closed"] = (self.doc.Name, self.light.Name)
                _STATE["pinned"] = None
            self.task_timer.stop()
            self.hide()

        def _pinned(self, state):
            _STATE["pinned"] = (self.doc.Name, self.light.Name) if state and self.light is not None else None

        def _all_options(self):
            from . import panels

            if self.light is not None:
                panels.open_light_panel(self.doc, self.light)

        def keyPressEvent(self, event):  # noqa: N802 - Qt API
            if event.key() == QtCore.Qt.Key_Escape and self.pending:
                self.timer.stop()
                self.pending = {}
                self.display.show_stored(self.light.Name)
                refresh()
                return
            super().keyPressEvent(event)

    return _LightCard


def _floating_rect():  # pragma: no cover - GUI
    """(x, y, w, h) in screen pixels of the property view when it floats over the window (PN18), else None."""
    from . import pb_floating

    rect = pb_floating.occupied()
    if rect is not None:
        return rect
    try:
        import FoamGui
        from PySide import QtWidgets

        for name in ("FoamCADProperties", "Property view"):
            dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, name)
            if dock is not None and dock.isFloating() and dock.isVisible():
                top_left = dock.mapToGlobal(dock.rect().topLeft())
                return top_left.x(), top_left.y(), dock.width(), dock.height()
    except Exception:  # noqa: BLE001
        pass
    return None


_CLASS = []


def LightCard():  # noqa: N802 - a class made on first use (Qt is not importable headless)  # pragma: no cover
    if not _CLASS:
        _CLASS.append(_make_card_class())
    return _CLASS[0]()


#: what the MCP tool scene_light_card does (foamcad/agent/scene_pa_tools.py), each the light card's own code;
#: selecting a light and Pin are scene_gui's select_light / card_pin / card_unpin (foamcad/agent/scene_tools.py)
CARD_ACTIONS = ("open_panel", "close", "state")


def card_state() -> dict:  # pragma: no cover - GUI
    """What the card shows: the light, pinned / closed, the checked presets and the shown action buttons."""
    card = _STATE["card"]
    shown = bool(card is not None and card.isVisible())
    out = {"shown": shown, "light": card.light.Name if shown and card.light is not None else None,
           "pinned": list(_STATE["pinned"]) if _STATE["pinned"] else None,
           "closed": list(_STATE["closed"]) if _STATE["closed"] else None}
    if shown:
        out["presets"] = [n for n, b in card.preset_buttons.items() if b.isChecked() and b.isVisible()]
        out["actions"] = [a for a, b in card.action_buttons.items() if not b.isHidden()]
        out["hint"] = card.hint.text()
    return out


def agent_action(document, args: dict) -> dict:  # pragma: no cover - GUI
    """The GUI bridge of scene_light_card (Gui/agent_scene_pa_tools.light_card): the same calls as a
    double-click on the light's badge or All options (open_panel) and the card's Close button."""
    from foamcad.agent.errors import CadApiError, ErrorCode
    from foamcad.scene import objects as so

    from . import panels

    action = args["action"]
    light = so.find_light(document, args["light"]) if args.get("light") else None
    if action != "state" and light is None:
        raise CadApiError(ErrorCode.MISSING_REFERENCE, f"{document.Name} has no light named {args.get('light')!r}")
    if action == "open_panel":
        panels.open_light_panel(document, light)
    elif action == "close":
        _STATE["closed"], _STATE["pinned"] = (document.Name, light.Name), None
    refresh()
    return {"action": action, "card": card_state()}
