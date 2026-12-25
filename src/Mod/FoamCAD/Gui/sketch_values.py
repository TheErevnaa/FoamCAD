# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3341: the stock Sketcher draw tools' values in the Options dock (with sketch_tool_settings, which hosts the
tool widget there).

The stock draw tools take numbers only in their on-view parameter boxes (OVPs: Gui::QuantitySpinBox children of
the 3D view, one per value of the current step: X/Y of a point, then length and angle...). The tool widget's
parameterOne..Ten are for a few extra values only (polygon sides...), so the Options dock showed no value box, and
with the stock visibility "dimensional only" the first point had no box anywhere: typed digits reached nothing.
Here the OVPs show from the first point (FoamCAD sets "show all" once) and each visible OVP gets a value
box in the Options dock, under the stock controls. A value typed there goes into its OVP; Tab to the next box only
sets it (BUG-3483), and Enter, Tab out of the last box or a click in the canvas locks every value set so far, as
Enter in the canvas box does (the tool advances once every value of the step is locked). A value the OVP does not
take is refused with the reason, in full under the boxes (BUG-3486).
"""

from __future__ import annotations

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _qt():
    from .options_host import _qt as qt  # noqa: PLC0415

    return qt()


def _alive(obj):
    from .sketch_tool_settings import _alive as alive  # noqa: PLC0415

    return alive(obj)


OVP_GROUP = "User parameter:BaseApp/Preferences/Mod/Sketcher/Tools"
OVP_PREF = "OnViewParameterVisibility"
OVP_SHOW_ALL = 2
OVP_MARK = "FoamCADShowAllApplied"
VALUES_NAME = "FoamCADSketchValues"


def ovp_visibility_to_set(applied):
    """The OVP visibility FoamCAD writes: show all once (*applied* False: FoamCAD never wrote it), else None. The
    stock value is written by the profile and the settings page alike, so a user's own choice cannot be told from
    it; after this one write a choice in the Sketcher settings stays."""
    return None if applied else OVP_SHOW_ALL


def apply_ovp_default(group):
    """Write `ovp_visibility_to_set` into the Sketcher tools parameter *group*; returns what was written or None."""
    value = ovp_visibility_to_set(group.GetBool(OVP_MARK, False))
    if value is not None:
        group.SetInt(OVP_PREF, value)
        group.SetBool(OVP_MARK, True)
    return value


#: The accessible name the view gives an OVP box (EditableDatumLabel, BUG-3341) -> its label here.
OVP_NAMES = {  # i18n-ok: English keys; value_labels shows them through tr()
    "ovp:x": "X", "ovp:y": "Y", "ovp:length": "Length", "ovp:angle": "Angle", "ovp:radius": "Radius",
    "ovp:diameter": "Diameter", "ovp:symmetric": "Distance", "ovp:arc_length": "Arc length",
    # BUG-3888/3595: a rectangle's second step sizes it from the first corner toward the pointer
    "ovp:width": "Width (X, toward pointer)", "ovp:height": "Height (Y, toward pointer)"}


def value_labels(boxes):
    """Labels of the value boxes for the OVPs in order, each ``(accessible name, text)`` (pure): the value the
    view names ("X", "Diameter"), else the unit's kind ("Length", "Angle"); a label used twice is numbered."""
    kinds = []
    for name, text in boxes:
        kind = OVP_NAMES.get(str(name or ""))
        kinds.append(tr(kind) if kind else (tr("Angle") if "°" in str(text) else tr("Length")))
    seen = {}
    labels = []
    for kind in kinds:
        seen[kind] = seen.get(kind, 0) + 1
        labels.append("%s %d" % (kind, seen[kind]) if kinds.count(kind) > 1 else kind)
    return labels


def refusal(text, acceptable):
    """Why a typed value is refused ("" when it is taken) (pure)."""
    if not str(text or "").strip():
        return tr("type a value")
    if not acceptable:
        return tr("'{text}' is not a number with a unit the box takes").format(text=str(text).strip())
    return ""


def nudge_point(pointer, size, last=None):
    """BUG-3428: where the one pointer move goes in a view of *size* (w, h) (pure): the *last* position the view had
    a pointer event at (BUG-4743), else the pointer when it is over the view, else the view's centre."""
    x, y = pointer if last is None else last
    w, h = size
    if 0 <= x < w and 0 <= y < h:
        return float(x), float(y)
    return w / 2.0, h / 2.0


#: BUG-3428: pointer moves sent to the view (one per sync tick) while a step shows no value boxes.
NUDGES = 5

_VALUES = {"mirror": None}


def _key(widget):  # pragma: no cover - GUI
    """The C++ address of *widget*: stable across Python wrappers."""
    import shiboken6  # noqa: PLC0415

    return shiboken6.getCppPointer(widget)[0]


class _ValueMirror:  # pragma: no cover - GUI
    """The value boxes of the hosted tool widget, kept in step with the 3D view's OVPs by a short timer."""

    def __init__(self, widget):
        QtCore, _, QtWidgets = _qt()
        self.QtWidgets = QtWidgets
        self.view = self._view()
        self.group = QtWidgets.QWidget(widget)
        self.group.setObjectName(VALUES_NAME)
        self.form = QtWidgets.QFormLayout(self.group)
        self.form.setContentsMargins(0, 4, 0, 0)
        self.rows = []  # (OVP spin box, value box)
        self.follow = False  # a value was just typed here: the next step's boxes take the focus back
        self.order = {}  # OVP key -> creation number: the view raises the focused OVP, so child order shifts
        self.made = 0  # OVPs created so far: the next one's creation number
        self.nudges = 0  # BUG-3428: pointer moves sent to the view for this run of empty boxes
        self.pointer = None  # BUG-4743: where the view's last pointer event was
        self.entered = None  # the box Enter was pressed in (its editingFinished commits even when untouched)
        self.tabbed = []  # BUG-3483: OVPs whose value Tab set, locked by the next Enter or click
        self.refusal_label, self.refusal_text = None, ""  # BUG-3486: the refusal line under the boxes
        self._watch_creation(QtCore)
        from .options_host import _event_filter  # noqa: PLC0415

        self.escape = _event_filter(self._escape, self.group)
        self._watch_picks(QtCore)
        if widget.layout() is not None:
            widget.layout().addWidget(self.group)
        self.timer = QtCore.QTimer(self.group)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self.sync)
        self.timer.start()
        self.sync()

    @staticmethod
    def _view():
        import FoamGui  # noqa: PLC0415

        _, _, QtWidgets = _qt()
        try:  # BUG-3428: the active document's view, also while no MDI window is active (focus on the ribbon)
            widget = FoamGui.activeDocument().activeView().graphicsView()
        except Exception:  # noqa: BLE001 - no 3D view: the active window's widget, as before
            widget = None
        while widget is not None and not isinstance(widget.parentWidget(), QtWidgets.QMdiSubWindow):
            widget = widget.parentWidget()
        if widget is not None:
            return widget
        area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
        sub = area.activeSubWindow() if area is not None else None
        return sub.widget() if sub is not None else None

    def _watch_creation(self, QtCore):
        """Number each OVP as the view creates it (the Sketcher starts them in parameter order: X before Y,
        length before angle)."""
        from .options_host import _event_filter  # noqa: PLC0415

        def added(_watched, event):
            if event.type() == QtCore.QEvent.ChildAdded:
                # BUG-4692: always a fresh number. A new OVP can take a freed one's address (its key): kept, the old
                # number put a line's Angle box before its Length box, and a typed length set the angle.
                self.order[_key(event.child())] = self.made
                self.made += 1
            return False

        for stack in self.view.findChildren(self.QtWidgets.QStackedWidget) if _alive(self.view) else ():
            stack.installEventFilter(_event_filter(added, self.group))

    def _watch_picks(self, QtCore):
        """BUG-3498: a pick in the view can start a step whose on-view boxes the Sketcher shows only on the next
        pointer move (Extend after its edge); the nudges spent on the pick step would leave the Options dock empty
        until the user moved the pointer. A button release in the view grants the next step fresh nudges.

        BUG-4743: the view's last pointer position is kept for the nudge. Input sent to the view (an agent, a check)
        leaves the system cursor elsewhere: a nudge there took the highlight off the edge about to be clicked, and
        the pick was lost."""
        from .options_host import _event_filter  # noqa: PLC0415

        def released(_watched, event):
            if event.type() in (QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonPress):
                self.pointer = (event.position().x(), event.position().y())
            if event.type() == QtCore.QEvent.MouseButtonRelease and not self.rows:
                self.nudges = 0
            return False

        try:
            import FoamGui  # noqa: PLC0415

            viewport = FoamGui.activeDocument().activeView().graphicsView().viewport()
        except Exception:  # noqa: BLE001 - no 3D view: nothing to watch
            return
        if _alive(viewport):
            viewport.installEventFilter(_event_filter(released, self.group))

    def ovps(self):
        if not _alive(self.view):
            self.view = self._view()
            if not _alive(self.view):
                return []
            self._watch_creation(_qt()[0])
        spins = [s for s in self.view.findChildren(self.QtWidgets.QAbstractSpinBox)
                 if s.metaObject().className() == "Gui::QuantitySpinBox" and s.isVisible()]
        return sorted(spins, key=lambda s: self.order.get(_key(s), self.made))

    def sync(self):
        if not _alive(self.group):
            return
        spins = self.ovps()
        if not spins and not self.rows and self.nudges < NUDGES:
            # BUG-3428: the Sketcher starts a step's OVPs on the first pointer move over the view; a keyboard-only
            # user gets them without one (a few tries: the tool may not take a move before it is set up)
            self.nudges += 1
            self.nudge()
        if any(not _alive(s) for s, _ in self.rows) or [_key(s) for s, _ in self.rows] != [_key(s) for s in spins]:
            self.rebuild(spins)
            return
        for spin, box in self.rows:
            if not box.hasFocus() and not box.isModified() and box.text() != spin.text():
                box.setText(spin.text())

    def rebuild(self, spins):
        was_here = self.follow or any(_alive(b) and b.hasFocus() for _, b in self.rows)
        self.follow = False
        while self.form.rowCount():
            self.form.removeRow(0)
        self.rows = []
        for i, (spin, label) in enumerate(zip(spins, value_labels([(s.accessibleName(), s.text()) for s in spins])), 1):
            box = self.QtWidgets.QLineEdit(self.group)
            box.setObjectName("FoamCADSketchValue%d" % i)
            box.setText(spin.text())
            box.setAccessibleName(label)
            box.returnPressed.connect(lambda b=box: setattr(self, "entered", b))
            box.editingFinished.connect(lambda b=box, s=spin: self.commit_later(b, s))
            box.installEventFilter(self.escape)
            caption = self.QtWidgets.QLabel(label, self.group)
            caption.setBuddy(box)
            self.form.addRow(caption, box)
            self.rows.append((spin, box))
        self.tabbed, self.refusal_text = [], ""  # a new step: its boxes start clean
        if not self.rows:  # the Sketcher starts a step's OVPs on the first pointer move over the view
            self.form.addRow(self.QtWidgets.QLabel(tr("Values: move the pointer into the view"), self.group))
        else:
            self.nudges = 0
        self.refusal_label = self.QtWidgets.QLabel(self.refusal_text, self.group)
        self.refusal_label.setObjectName(VALUES_NAME + "Status")
        self.refusal_label.setWordWrap(True)
        self.refusal_label.setVisible(bool(self.refusal_text))
        self.form.addRow(self.refusal_label)
        if was_here and self.rows:  # the dock had the focus: follow the OVP the tool focused for its next step
            focus = self.QtWidgets.QApplication.focusWidget()
            target = next((b for s, b in self.rows if focus is not None and _key(s) == _key(focus)), self.rows[0][1])
            target.setFocus()
            target.selectAll()

    def nudge(self):
        """BUG-3428: send the 3D view one pointer move, where nudge_point says, so the tool starts the step's on-view
        boxes as a real move would."""
        import FoamGui  # noqa: PLC0415

        QtCore, QtGui, QtWidgets = _qt()
        if not _alive(self.group):
            return
        try:
            viewport = FoamGui.activeDocument().activeView().graphicsView().viewport()
        except Exception:  # noqa: BLE001 - no 3D view: the hint row stays
            return
        if not (_alive(viewport) and viewport.isVisible()):
            return
        local = viewport.mapFromGlobal(QtGui.QCursor.pos())
        point = nudge_point((local.x(), local.y()), (viewport.width(), viewport.height()), self.pointer)
        at = QtCore.QPointF(*point)
        event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, at, viewport.mapToGlobal(at), QtCore.Qt.NoButton,
                                  QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(viewport, event)

    def commit_later(self, box, spin):
        """BUG-3482: commit from the event loop, never inside the focus change that ended the editing. A move over
        the view makes the tool focus its on-view box from inside its mouse handler (afterEnforceControlParameters);
        a commit there that completes the step (the only box of the last step) ends or resets the tool, and the
        handler then runs on freed memory: an access violation."""
        _qt()[0].QTimer.singleShot(0, lambda: self.commit(box, spin))

    def commit(self, box, spin):
        entered, self.entered = self.entered is box, None
        if not (_alive(box) and _alive(spin)):
            return
        QtCore, QtGui, QtWidgets = _qt()
        focus = QtWidgets.QApplication.focusWidget()
        tabbed = focus is not None and focus is not box and any(focus is b for _, b in self.rows)
        if not box.isModified():
            if entered and not tabbed:  # Enter in an untouched box accepts the values set by Tab before it
                self._lock([])
            return
        box.setModified(False)
        text = box.text().strip()
        edit = spin.findChild(QtWidgets.QLineEdit)
        previous = spin.text()
        if edit is not None and text:
            edit.setText(text)
        why = refusal(text, edit is not None and spin.hasAcceptableInput())
        if why:
            if edit is not None:
                edit.setText(previous)
            box.setText(previous)
            self._refused(box, why)
            from .statusbar import user_error  # noqa: PLC0415

            user_error(tr("[FoamCAD] Sketch tool: {why}\n").format(why=why))
            QtCore.QTimer.singleShot(0, lambda: _alive(box) and (box.setFocus(), box.selectAll()))
            return
        self._refused(box, "")
        if tabbed:
            # BUG-3483: Tab to the next box only sets the value (the view's box shows it and the drawing follows
            # it); Enter or a click locks every value set so far. A lock per Tab completed a B-spline's first pole
            # on X alone (its step advances on either value) and opened its transaction.
            if all(_key(s) != _key(spin) for s in self.tabbed):
                self.tabbed.append(spin)
        else:
            self._lock([spin])
        if tabbed:
            QtCore.QTimer.singleShot(0, lambda: _alive(focus) and focus.setFocus())  # Tab to the next box stays

    def _lock(self, spins):
        """Enter in each value set by Tab (in order) and then in *spins*: the view's box locks its value, as Enter
        in the canvas box does; the tool advances once every value of its step is locked. A box of a step the
        tool has left (hidden) is skipped."""
        QtCore, QtGui, QtWidgets = _qt()
        queue, self.tabbed = self.tabbed + [s for s in spins if all(_key(s) != _key(t) for t in self.tabbed)], []
        self.follow = True
        for spin in queue:
            if not (_alive(spin) and spin.isVisible()):
                continue
            for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
                QtWidgets.QApplication.sendEvent(spin, QtGui.QKeyEvent(kind, QtCore.Qt.Key_Return, QtCore.Qt.NoModifier))

    def _refused(self, box, why):
        """BUG-3486: the reason a value was refused, in full under the boxes and as the box's tooltip (the status
        bar elides it to "Sketch t..." when the line is long)."""
        self.refusal_text = why
        if _alive(box):
            box.setToolTip(why)
        if _alive(self.refusal_label):
            self.refusal_label.setText(why)
            self.refusal_label.setVisible(bool(why))

    def _escape(self, _watched, event):
        """Esc in a value box is Esc in the view: the tool cancels its step or ends, as from the canvas."""
        QtCore, QtGui, QtWidgets = _qt()
        if event.type() != QtCore.QEvent.KeyPress or event.key() != QtCore.Qt.Key_Escape:
            return False
        viewer = next((w for w in self.view.findChildren(QtWidgets.QWidget)
                       if w.metaObject().className() == "Gui::View3DInventorViewer"), None) if _alive(self.view) else None
        if viewer is None:
            return False
        viewer.setFocus()
        for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
            QtWidgets.QApplication.sendEvent(viewer, QtGui.QKeyEvent(kind, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier))
        return True

    def stop(self):
        if _alive(self.group):
            self.timer.stop()
            self.group.hide()  # the Sketcher deletes it with its widget


def mirror(widget):  # pragma: no cover - GUI
    stop()
    _VALUES["mirror"] = _ValueMirror(widget)


def show_refusal(why):  # pragma: no cover - GUI
    """BUG-3587: a refusal the tool itself made (a zero line length), shown under the Options value boxes as a
    refusal of a typed value is (BUG-3486)."""
    mirror = _VALUES["mirror"]
    if mirror is None:
        return
    box = next((b for _, b in mirror.rows if _alive(b) and b.hasFocus()), None)
    mirror._refused(box, why)


def stop():  # pragma: no cover - GUI
    old, _VALUES["mirror"] = _VALUES["mirror"], None
    if old is not None:
        old.stop()


