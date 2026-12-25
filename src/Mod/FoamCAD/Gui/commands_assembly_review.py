# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly review tools (D3): drag-solve with collision, mass roll-up, flexible sub-assembly.

Cards are plain Qt dialogs over facade operations (CAD.ASSEMBLY.DRAG / MASS / FLEXIBLE); nothing here
edits a shape. The Drag card previews the move in a DRY_RUN on every change, shows what it hits, OK
commits one undo step, Cancel/Esc commits nothing. In the view, a left drag moves a ghost of the component
on the screen plane and the release commits that move as one undo step (PLAN-021 A5-05); the card stays
open for the next drag.
"""

from __future__ import annotations

import FoamApp
import FoamGui
from foamcad.cad import assembly_couplings as couplings
from foamcad.facade import ExecutionMode
from foamcad.facade.envelope import Quantity

try:
    from .commands import invoke
    from .commands_assembly import (_AssemblyCommand, _execute, _selection, flexible_member_reason, refusal,
                                   resolve_assembly, when_done)
    from .commands_assembly_mates import _card, _combo, _show, _spin, _status
    from .assembly_context import display_name, is_occurrence
    from . import assembly_card_host as card_host
    from .options_host import stays_open
    from . import assembly_ui
except ImportError:  # pragma: no cover - standalone adapter audits
    from commands import invoke
    from commands_assembly import (_AssemblyCommand, _execute, _selection, flexible_member_reason, refusal,
                                  resolve_assembly, when_done)
    from commands_assembly_mates import _card, _combo, _show, _spin, _status
    from assembly_context import display_name, is_occurrence
    import assembly_card_host as card_host
    from options_host import stays_open
    import assembly_ui
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from .number_box import cell_text
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    from number_box import cell_text  # type: ignore[no-redef]

AXES = {"X": [1, 0, 0], "Y": [0, 1, 0], "Z": [0, 0, 1]}


def drag_params(target, values):
    """Facade params for the Drag card's field values (pure; unit-testable)."""
    params = {"target": target,
              "translation": [Quantity(float(values.get(k, 0.0)), "mm") for k in ("dx", "dy", "dz")],
              "collision": bool(values.get("collision", True)),
              "stop_at_collision": bool(values.get("stop", False))}
    if abs(float(values.get("angle", 0.0))) > 0.0:
        params["rotation"] = Quantity(float(values["angle"]), "deg")
        params["axis"] = list(AXES[values.get("axis", "Z")])
    return params


def drag_summary(payload):
    """One status line for a drag preview/commit payload (pure)."""
    hits = payload.get("collisions") or []
    # BUG-3922: "Moves to" gave the placement origin, which is not where the part's centre lands
    if payload.get("centre_mm"):
        text = tr("Centre moves to (%.3f, %.3f, %.3f) mm") % tuple(payload["centre_mm"])
    else:
        text = tr("Placement origin moves to (%.3f, %.3f, %.3f) mm") % tuple(payload.get("position_mm") or (0, 0, 0))
    if payload.get("reached", 1.0) < 1.0:
        text += tr(", stopped at %.0f%% of the move") % (payload["reached"] * 100.0)
    text += tr("; moves %d part(s)") % len(payload.get("would_move") or [])
    if hits:
        text += tr("; COLLIDES with {parts}").format(parts=", ".join(
            "%s (%.4g mm3)" % (h.get("other"), h["common_volume_mm3"]) if h.get("common_volume_mm3") is not None else
            tr("{part}, not compared: {why}").format(part=h.get("other"), why=kernel_words(h.get("comparison_failed") or ""))
            for h in hits[:4]))
    else:
        text += tr("; no collision")
    for note in payload.get("notes") or []:
        text += ". " + kernel_words(note)
    return text


def drag_delta(press, now):
    """World-space move between the focal-plane points under the press and the cursor (pure)."""
    return tuple(round(float(b) - float(a), 6) for a, b in zip(press, now))


def within_room(delta, room):
    """(the part of a dragged ``delta`` the joints' limits leave, [(joint, limit in mm)] where one stops it) (pure).
    ``room``: rows (label, unit direction, least, most, limit there, limit there) in mm; None for no limit."""
    out, stops = list(delta), []
    for label, axis, least, most, low, high in room:
        along = sum(a * b for a, b in zip(out, axis))
        kept, limit = (least, low) if least is not None and along < least else \
            (most, high) if most is not None and along > most else (along, None)
        if limit is not None:
            out = [a + (kept - along) * b for a, b in zip(out, axis)]
            stops.append((label, limit))
    return tuple(out), stops


def drag_started(press_px, now_px, slop=4):
    """True once the cursor left the press by more than ``slop`` pixels (pure): a click is not a drag."""
    return max(abs(now_px[0] - press_px[0]), abs(now_px[1] - press_px[1])) > slop


def view_drag_values(values, delta):
    """The card's values for an in-view drag: the dragged translation, no rotation (pure)."""
    merged = dict(values)
    merged.update(dx=delta[0], dy=delta[1], dz=delta[2], angle=0.0)
    return merged


class ViewDrag:  # pragma: no cover - requires a GUI session
    """Left drag in the active 3D view moves a ghost of ``target``; the release hands the move to
    ``commit(delta_in_assembly)``. Only the ghost's transform changes while the mouse moves: no solve,
    no DRY_RUN. Esc in the view drops a drag in progress."""

    def __init__(self, assembly, target, commit, status, click=None):
        self.assembly, self.target, self.commit, self.status = assembly, target, commit, status
        self.click = click  # BUG-3381: a press and release that did not drag is a click on the canvas (D9 C03)
        self.viewport = self.filter = None
        self.press = None   # [pixel, focal point, ghost transform, base placement]
        self.busy = False
        try:
            from .assembly_guidance import GuideOverlay
        except ImportError:
            from assembly_guidance import GuideOverlay
        self.overlay = GuideOverlay()

    def start(self):
        from PySide6 import QtCore

        self.stop()
        try:
            self.viewport = FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()
        except Exception:  # noqa: BLE001 - no 3D view: typed numbers only
            self.status("Open a 3D view to drag in it; typed moves still work.")
            return False
        outer = self

        class _Filter(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                try:
                    return outer._event(watched, event)
                except RuntimeError:  # the card or view closed under the event
                    outer.stop()
                    return False

        self.filter = _Filter()
        self.viewport.installEventFilter(self.filter)

        # BUG-2419 (build 5 live): Esc's ShortcutOverride and KeyPress go to the focus widget (the view or the
        # card), never to the viewport, so a window shortcut took Esc and the drag committed on release. While a
        # press is active, Esc is taken application-wide by `_event`'s key branches; every other event passes.
        class _EscFilter(QtCore.QObject):
            def eventFilter(self, watched, event, kind=None):  # noqa: N802 - Qt API
                kind = event.type() if kind is None else kind
                if outer.press is None or kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
                    return False
                try:
                    return outer._event(watched, event)
                except RuntimeError:
                    return False

        from . import event_dispatch  # noqa: PLC0415

        self.esc_filter = _EscFilter()
        event_dispatch.install(QtCore.QCoreApplication.instance(), self.esc_filter,
                               (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress))  # BUG-2662
        return True

    def stop(self):
        self.cancel()
        esc, self.esc_filter = getattr(self, "esc_filter", None), None
        if esc is not None:
            from PySide6 import QtCore

            from . import event_dispatch  # noqa: PLC0415

            event_dispatch.remove(QtCore.QCoreApplication.instance(), esc)
        viewport, flt = self.viewport, self.filter
        self.viewport = self.filter = None
        if viewport is not None and flt is not None:
            try:
                viewport.removeEventFilter(flt)
            except RuntimeError:  # the view closed first
                pass

    @property
    def active(self):
        return self.viewport is not None

    def cancel(self):
        self.press = None
        self.overlay.clear()

    def _focal(self, widget, event):
        try:
            from .statusbar import _to_coin
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from statusbar import _to_coin  # type: ignore[no-redef]
        view = FoamGui.ActiveDocument.ActiveView
        target = view.graphicsView()
        pos = target.mapFromGlobal(widget.mapToGlobal(event.position().toPoint()))
        x, y = _to_coin(view, target, pos.x(), pos.y())  # BUG-3048: Coin pixels, y up
        point = view.getPointOnFocalPlane(int(x), int(y))
        return (int(pos.x()), int(pos.y())), (point.x, point.y, point.z)

    def _ghost(self):
        obj = self.assembly.Document.getObject(self.target)
        shape = obj.getSubObject("", retType=0, transform=False)  # its own frame; the pose comes next
        if shape is None or shape.isNull():
            raise ValueError(tr("%s has no shape to drag") % self.target)
        base = obj.getGlobalPlacement() if hasattr(obj, "getGlobalPlacement") else obj.Placement
        self.room = [(row[0], tuple(row[1]), *row[2:]) for row in couplings.room(self.assembly, obj)]
        return self.overlay.show_ghost(self.assembly.Document, shape, base), base

    def _event(self, watched, event):
        from PySide6 import QtCore

        kind = event.type()
        if kind == QtCore.QEvent.ShortcutOverride and event.key() == QtCore.Qt.Key_Escape \
                and self.press is not None:
            # Round B (live): a window shortcut claimed Esc before its KeyPress reached the view, so the drag
            # committed on release. Accepting the override delivers the KeyPress below.
            event.accept()
            return True
        if kind == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape and self.press is not None:
            self.cancel()
            self.status("Drag dropped; nothing moved.")
            return True
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            if self.busy:
                self.status("The last move is still committing.")
                return True
            pixel, focal = self._focal(watched, event)
            self.press = [pixel, focal, None, None]
            return True  # the press starts a drag, not a selection pick
        if kind == QtCore.QEvent.MouseMove and self.press is not None:
            pixel, focal = self._focal(watched, event)
            if self.press[2] is None:
                if not drag_started(self.press[0], pixel):
                    return True
                try:
                    self.press[2], self.press[3] = self._ghost()
                except Exception as exc:  # noqa: BLE001 - say why, keep the card
                    self.press = None
                    self.status("Cannot drag: %s" % kernel_words(exc))
                    return True
            delta, stops = within_room(drag_delta(self.press[1], focal), self.room)
            base = self.press[3].Base
            self.press[2].translation.setValue(base.x + delta[0], base.y + delta[1], base.z + delta[2])
            self.status("Dragging by (%.3f, %.3f, %.3f) mm; release to move, Esc to drop." % delta + "".join(
                " " + tr("At the limit of {joint}: {limit} mm.").format(joint=label, limit="%.4g" % limit)
                for label, limit in stops))
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton \
                and self.press is not None:
            pixel, focal = self._focal(watched, event)
            dragged = self.press[2] is not None
            delta = drag_delta(self.press[1], focal)
            self.cancel()
            if dragged and any(abs(v) > 0 for v in delta):
                rotation = (self.assembly.getGlobalPlacement().Rotation
                            if hasattr(self.assembly, "getGlobalPlacement") else FoamApp.Rotation())
                local = rotation.inverted().multVec(FoamApp.Vector(*delta))
                self.commit((round(local.x, 6), round(local.y, 6), round(local.z, 6)))
            elif not dragged and self.click is not None:
                self.click()
            return True
        return False


def drag_card(assembly, target, run):
    """``run(params, False)`` -> drag payload; ``run(params, True, then)`` commits and calls ``then(payload, why)``
    once it ended (None and the reason after a refusal). Live preview on every change."""
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyDragCard",
                                      tr("Drag %s") % target)  # M7 D-B052-9: no document and object ids
    dialog.resize(460, 330)
    layout = QtWidgets.QVBoxLayout(dialog)
    form = QtWidgets.QFormLayout()
    layout.addLayout(form)
    spins = {k: _spin(QtWidgets, dialog, "FoamCADDrag" + k.upper(), 0.0) for k in ("dx", "dy", "dz")}
    form.addRow(tr("Move X"), spins["dx"])
    form.addRow(tr("Move Y"), spins["dy"])
    form.addRow(tr("Move Z"), spins["dz"])
    angle = _spin(QtWidgets, dialog, "FoamCADDragAngle", 0.0, -360.0, 360.0, " deg", 2)
    axis = _combo(QtWidgets, dialog, "FoamCADDragAxis", ("X", "Y", "Z"))
    axis.setCurrentText("Z")
    form.addRow(tr("Rotate"), angle)
    form.addRow(tr("About axis"), axis)
    collision = QtWidgets.QCheckBox(tr("Report collisions"), dialog)
    collision.setObjectName("FoamCADDragCollision")
    collision.setChecked(True)
    stop = QtWidgets.QCheckBox(tr("Stop at the first collision"), dialog)
    stop.setObjectName("FoamCADDragStop")
    form.addRow("", collision)
    form.addRow("", stop)
    in_view = QtWidgets.QPushButton(tr("Drag in the view"), dialog)
    in_view.setObjectName("FoamCADDragInView")
    in_view.setCheckable(True)
    in_view.setToolTip(tr("Left-drag in the 3D view moves a ghost of the component; the release moves it "
                       "(one undo step). Esc in the view drops the drag."))
    form.addRow("", in_view)
    status = _status(QtWidgets, dialog, "FoamCADDragStatus", tr("Set a move; the result previews here."))
    layout.addWidget(status)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    ok.setText(tr("Move"))
    ok.setObjectName("FoamCADCardOk")
    ok.setDefault(True)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    card_host.adopt(dialog, status, ok)

    def values():
        return {"dx": spins["dx"].value(), "dy": spins["dy"].value(), "dz": spins["dz"].value(),
                "angle": angle.value(), "axis": axis.currentText(),
                "collision": collision.isChecked(), "stop": stop.isChecked()}

    def moving():
        v = values()
        return any(abs(v[k]) > 0 for k in ("dx", "dy", "dz", "angle"))

    def preview():
        if not moving():
            status.setText(tr("Set a move; the result previews here."))
            ok.setEnabled(False)
            return None
        try:
            payload = run(drag_params(target, values()), False)
        except Exception as exc:  # a refusal stays in the card
            dialog._foamcad_set_invalid(tr("Cannot move: {exc}").format(exc=kernel_words(exc)))
            return None
        dialog._foamcad_clear_invalid()
        status.setText(drag_summary(payload))
        ok.setEnabled(True)
        return payload

    def commit():
        if not moving():
            return
        try:
            run(drag_params(target, values()), True, committed)   # 2D.2: `committed` runs once its worker ends
        except Exception as exc:
            dialog._foamcad_set_invalid(tr("Cannot move: {exc}").format(exc=kernel_words(exc)))

    def refused(why):
        dialog._foamcad_set_invalid(tr("Cannot move: {exc}").format(exc=kernel_words(why)) if why
                                    else tr("Cannot move: the move was refused"))

    def committed(payload, why=""):
        if payload is None:
            refused(why)
            return
        status.setText(drag_summary(payload))
        dialog.accept()

    def view_commit(delta):   # A5-05: one release, one CAD.ASSEMBLY.DRAG commit on its worker
        merged = view_drag_values(values(), delta)
        for key in ("dx", "dy", "dz"):
            spins[key].blockSignals(True)   # show the move without a DRY_RUN per value
            spins[key].setValue(merged[key])
            spins[key].blockSignals(False)
        drag.busy = True
        status.setText(tr("Moving by (%.3f, %.3f, %.3f) mm...") % delta)
        try:
            run(drag_params(target, merged), True, view_committed)
        except Exception as exc:
            drag.busy = False
            dialog._foamcad_set_invalid(tr("Cannot move: {exc}").format(exc=kernel_words(exc)))

    def view_committed(payload, why=""):
        drag.busy = False
        for box in list(spins.values()) + [angle]:
            box.blockSignals(True)
            box.setValue(0.0)
            box.blockSignals(False)
        ok.setEnabled(False)
        if payload is None:
            refused(why)
            return
        dialog._foamcad_clear_invalid()
        if not stays_open():  # OD-1: a single click moves once
            dialog.accept()
            return
        status.setText(tr("{drag_summary}. Drag again, or Close.").format(drag_summary=drag_summary(payload)))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr("Close"))

    def after_stay():  # BUG-3381: a typed move committed by a canvas click; the card waits for the next one
        for box in list(spins.values()) + [angle]:
            box.blockSignals(True)
            box.setValue(0.0)
            box.blockSignals(False)
        ok.setEnabled(False)

    dialog._foamcad_after_stay = after_stay
    drag = ViewDrag(assembly, target, view_commit, status.setText,
                    click=lambda: card_host.canvas_commit_card(dialog) if moving() else None)

    def toggle_view(on):
        if not on:
            drag.stop()
        elif drag.start():
            status.setText(tr("Left-drag the component in the view; release to move it."))
        else:
            in_view.setChecked(False)

    in_view.toggled.connect(toggle_view)
    dialog.finished.connect(lambda _r: drag.stop())
    dialog._foamcad_view_drag = drag

    for box in list(spins.values()) + [angle]:
        box.valueChanged.connect(lambda _v: preview())
    for box in (collision, stop):
        box.toggled.connect(lambda _v: preview())
    axis.currentIndexChanged.connect(lambda _i: preview())
    ok.clicked.connect(lambda: dialog._foamcad_commit(commit))
    ok.setEnabled(False)
    dialog._foamcad_preview = preview
    shown = _show(dialog)
    in_view.setChecked(True)   # A5-05: the view drag is the default; typed moves still preview
    return shown


class AssemblyDrag(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.DRAG"
    menu_text = "Drag component…"
    tool_tip = ("Move one component, re-solve its joints and see what it hits; stop at the first "
                "collision, then commit one undo step")
    icon_key = "asmdrag"  # PLAN-035 A3: its own icon

    def unavailable_reason(self):
        return super().unavailable_reason() or flexible_member_reason()

    def Activated(self):
        selection = _selection()
        assembly = resolve_assembly(selection)
        picks = [o for o in selection if is_occurrence(o)]
        if assembly is None or len(picks) != 1:
            assembly_ui.warn(tr("Select one component to drag."))
            return
        name = picks[0].Name

        def payload(result):
            return next((a.payload for a in getattr(result, "artifacts", ())
                         if a.payload.get("operation") == "drag"), None)

        def run(params, commit, then=None):
            if commit:   # 2D.2: `then` once its worker ends; None if it did not succeed
                sent = _execute(self.operation_id, assembly=assembly.Name, commit=True, **params)
                when_done(sent, lambda result: then(payload(result), "" if result is not None else refusal(sent)))
                return None
            result = invoke(self.operation_id, mode=ExecutionMode.DRY_RUN, assembly=assembly.Name,
                            commit=False, **params)
            found = payload(result)
            if found is None:  # a DRY_RUN reports "plan produced" as not succeeded; only a refusal has no payload
                raise RuntimeError(getattr(result, "message", "the move was refused"))
            return found

        drag_card(assembly, name, run)


def mass_rows_text(row):
    """Table cells for one mass row (pure)."""
    mass = row.get("mass_kg")
    return (row.get("label", ""), row.get("density_source") or tr("unweighted"),
            "" if row.get("density_kg_m3") is None else "%.6g" % row["density_kg_m3"],
            "%.4f" % row.get("volume_mm3", 0.0), "" if mass is None else "%.6g" % mass)


def mass_overrides(rows, texts, kept):
    """The per-occurrence density overrides after the user edited the kg/m³ column (pure, PLAN-021 A5-17).

    ``rows``: the payload rows shown; ``texts``: the column's cells now, in row order; ``kept``: the overrides so
    far ({occurrence: kg/m³}). An unchanged cell keeps what it had, a typed number (> 0) overrides that occurrence,
    a cleared cell drops its override. A cell that is not a positive number raises ValueError naming the part."""
    out = dict(kept)
    for row, text in zip(rows, texts):
        text = (text or "").strip()
        shown = "" if row.get("density_kg_m3") is None else "%.6g" % row["density_kg_m3"]
        name = row.get("occurrence") or row.get("label", "")
        if text == shown:
            continue
        if not text:
            out.pop(name, None)
            continue
        why = ""
        try:
            value = float(cell_text(text))
        except ValueError as exc:
            value, why = 0.0, f" ({exc})"  # why it is unclear (F-14-1)
        if not value > 0:
            raise ValueError(tr("density of %s must be a positive number of kg/m³, not %r")
                             % (row.get("label", name), text) + why)
        out[name] = value
    return out


def mass_card(assembly, run):
    """``run(params, then)`` calls ``then(assembly_mass payload)``, for a large assembly when its worker ends
    (BUG-4812; None after a refusal). The kg/m³ column is editable: a typed density overrides that occurrence
    (``densities``) on the next Recalculate (PLAN-021 A5-17)."""
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyMassCard", tr("Mass of {display_name}").format(
                                                                     display_name=display_name(assembly)))
    dialog.resize(640, 460)
    layout = QtWidgets.QVBoxLayout(dialog)
    form = QtWidgets.QFormLayout()
    layout.addLayout(form)
    default = _spin(QtWidgets, dialog, "FoamCADMassDefaultDensity", 0.0, 0.0, 30000.0, " kg/m³", 2)
    default.setToolTip(tr("Used only for parts with no density or material; 0 leaves them unweighted"))
    form.addRow(tr("Density for parts without one"), default)
    summary = _status(QtWidgets, dialog, "FoamCADMassSummary", "")
    layout.addWidget(summary)
    table = QtWidgets.QTableWidget(0, 5, dialog)
    table.setObjectName("FoamCADMassTable")
    table.setHorizontalHeaderLabels([tr("Part"), tr("Density from"), tr("kg/m³"), tr("Volume mm³"), tr("Mass kg")])
    table.setEditTriggers(QtWidgets.QAbstractItemView.DoubleClicked | QtWidgets.QAbstractItemView.EditKeyPressed
                          | QtWidgets.QAbstractItemView.AnyKeyPressed)  # only the kg/m³ cells are editable
    table.setToolTip(tr("Type a density in a part's kg/m³ cell to override it, clear it to go back; then Recalculate"))
    table.horizontalHeader().setStretchLastSection(True)
    layout.addWidget(table)
    note = QtWidgets.QLabel(tr("Each part counts in full: where parts overlap, the shared volume and its mass count "
                               "in each. Assembly interference finds overlaps."), dialog)  # M7 D-B054-11
    note.setObjectName("FoamCADMassOverlapNote")
    note.setWordWrap(True)
    layout.addWidget(note)
    row_buttons = QtWidgets.QHBoxLayout()
    calc = QtWidgets.QPushButton(tr("Recalculate"), dialog)
    calc.setObjectName("FoamCADMassCalculate")
    close = QtWidgets.QPushButton(tr("Close"), dialog)
    close.clicked.connect(dialog.close)
    row_buttons.addWidget(calc)
    row_buttons.addWidget(close)
    layout.addLayout(row_buttons)

    shown, overrides = [], {}

    def recalc():
        params = {}
        if default.value() > 0:
            params["density"] = Quantity(default.value(), "kg/m3")
        try:
            texts = [table.item(i, 2).text() if table.item(i, 2) else "" for i in range(table.rowCount())]
            now = mass_overrides(shown, texts, overrides)
        except ValueError as exc:
            summary.setText(tr("Mass not recalculated: {exc}").format(exc=kernel_words(exc)))
            return
        overrides.clear()
        overrides.update(now)
        if overrides:
            params["densities"] = {name: Quantity(value, "kg/m3") for name, value in overrides.items()}
        calc.setEnabled(False)
        summary.setText(tr("Working in the background..."))
        try:
            run(params, weighed)
        except Exception as exc:
            calc.setEnabled(True)
            summary.setText(tr("Mass failed: {exc}").format(exc=kernel_words(exc)))

    def weighed(payload):
        if closed:
            return
        calc.setEnabled(True)
        if payload is None:
            summary.setText(tr("Mass failed: {exc}").format(exc=tr("see the status bar")))
            return
        shown[:] = payload["rows"]
        table.setRowCount(0)
        for row in payload["rows"]:
            index = table.rowCount()
            table.insertRow(index)
            for column, text in enumerate(mass_rows_text(row)):
                item = QtWidgets.QTableWidgetItem(text)
                if column != 2:
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                table.setItem(index, column, item)
        centre = payload.get("center_of_mass_mm")
        text = tr("Total %.6g kg, volume %.6g mm³") % (payload["total_mass_kg"], payload["total_volume_mm3"])
        if centre:
            text += tr(", centre of mass (%.3f, %.3f, %.3f) mm") % tuple(centre)
        if payload.get("unweighted"):
            text += tr(". No density for: {parts}").format(parts=", ".join(payload["unweighted"]))
        summary.setText(text)

    calc.clicked.connect(recalc)
    closed = []
    dialog.finished.connect(closed.append)
    recalc()
    return _show(dialog)


class AssemblyMass(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.MASS"
    menu_text = "Assembly mass…"
    tool_tip = ("Mass, volume and centre of mass of the assembly from each part's density or material "
                "(part, material library, stock FoamCAD card); parts without one stay unweighted")
    icon_key = "asmmass"  # PLAN-035 A3: its own icon

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Weigh"))
        if assembly is None:
            return

        def run(params, then):
            when_done(_execute(self.operation_id, assembly=assembly.Name, **params), lambda result: then(
                None if result is None else next(a.payload for a in result.artifacts if a.kind == "assembly_mass")))

        mass_card(assembly, run)


_RIGID_WANTED = {}  # BUG-2422: (document, occurrence) -> the Rigid a still-running toggle will set


def rigid_now(obj) -> bool:
    """The occurrence's Rigid as the user last asked for it: a toggle still running in a worker counts."""
    wanted = _RIGID_WANTED.get((obj.Document.Name, obj.Name))
    return bool(obj.Rigid) if wanted is None else wanted[0]


class AssemblyFlexible(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.FLEXIBLE"
    menu_text = "Flexible / Rigid sub-assembly"
    tool_tip = ("Toggle selected sub-assembly occurrences between one rigid body and flexible "
                "(their parts move on their own joints)")
    icon_key = "asmflexible"  # PLAN-035 A3: its own icon

    def Activated(self):
        selection = _selection()
        assembly = resolve_assembly(selection)
        links = [o for o in selection if hasattr(o, "Rigid")]
        if assembly is None or not links:
            assembly_ui.warn(tr("Select a sub-assembly occurrence to make flexible or rigid."))
            return
        flexible = all(rigid_now(o) for o in links)  # all rigid -> free them; otherwise lock them
        keys = [(o.Document.Name, o.Name) for o in links]
        try:
            result = _execute(self.operation_id, assembly=assembly.Name, targets=[o.Name for o in links],
                              flexible=flexible)
        except Exception as exc:
            assembly_ui.warn(kernel_words(exc))
            return
        if hasattr(result, "add_done_callback"):  # BUG-2422: a quick second press sees this one's intent
            token = object()
            for key in keys:
                _RIGID_WANTED[key] = (not flexible, token)

            def ended(_done):  # forget only this press's intent, not a later press's
                for key in keys:
                    if _RIGID_WANTED.get(key, (None, None))[1] is token:
                        del _RIGID_WANTED[key]

            result.add_done_callback(ended)


COMMANDS = {
    "FoamCAD_AssemblyDrag": AssemblyDrag,
    "FoamCAD_AssemblyMass": AssemblyMass,
    "FoamCAD_AssemblyFlexible": AssemblyFlexible,
}
