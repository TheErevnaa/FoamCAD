# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A4-04: Measure reads every pick at once, in its own panel and in the view.

The Measure card used to be a form: tick the quantities, press Done, read a
tree in the Inspect dock on the other side of the window. Now the card's top
shows the values of the current selection as soon as it changes (distance,
X/Y/Z deltas, centre distance, angle, length, area, radius; totals for three
or more picks), each with a copy button, and the view shows the dimension
line. Done still writes the full report (projection, mass, section) to
Inspect.

The numbers come from `foamcad.cad.measure_ext.quick_reading`, bounded so a
selection change never stalls the GUI thread: a pair too large to read at
once shows "computing…" and the exact minimum comes from CAD.MEASURE in a
worker, filled in when it ends. Nothing here changes the model.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from . import follow_model, gestures, measure_overlay, measure_zone, placed_picks
except ImportError:  # pragma: no cover - flat import path
    import follow_model  # type: ignore[no-redef]
    import gestures  # type: ignore[no-redef]
    import measure_overlay  # type: ignore[no-redef]
    import measure_zone  # type: ignore[no-redef]
    import placed_picks  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


def selection_picks(whole_body=False):  # pragma: no cover - GUI
    """(refs, shapes) of the selection: picked sub-elements, else whole objects, where the view shows them.
    ``whole_body`` (BUG-4250): every pick reads as the whole object it is on, once per object."""
    refs, shapes = [], []
    for item in placed_picks.placed_items(FoamGui.Selection.getSelectionEx()):
        names = tuple(item.SubElementNames or ())
        if whole_body:
            names = ()
            if item.ObjectName in refs:
                continue
        if names:
            for name, sub in zip(names, item.SubObjects):
                refs.append("%s.%s" % (item.ObjectName, name))
                shapes.append(sub)
        else:
            shape = getattr(item, "PlacedShape", None) or getattr(item.Object, "Shape", None)
            if shape is not None and not shape.isNull():
                refs.append(item.ObjectName)
                shapes.append(shape)
    return refs, shapes


def body_density(document, ref):  # pragma: no cover - needs the application
    """P29-199: kg/m³ of the object `ref` names (its ShapeMaterial, as CAD.MEASURE reads it), else None."""
    try:
        from foamcad.cad.handlers import density_kg_m3  # noqa: PLC0415 - read-only helper

        return density_kg_m3(None, document.getObject(str(ref).split(".", 1)[0]))
    except Exception:  # noqa: BLE001 - no material: the panel shows the volume moment instead
        return None


def done_refs(items, whole_body=False) -> list:
    """What Measure's Done measures, from ``Selection.getSelectionEx()`` `items`.

    The picked sub-elements ("Box.Face3"), and a whole body where none of its elements is picked, so two picked
    bodies are both measured, the same request as MCP's ``entities=[A, B]`` (BUG-2787: only the first was). One
    whole body alone gives [] -- Done then asks for that body's report (``target=``).
    ``whole_body`` (BUG-4250, "Measure the whole body"): a picked face, edge or vertex stands for its body.
    """
    refs = []
    for item in items:
        if whole_body:
            if item.Object.Name not in refs:
                refs.append(item.Object.Name)
            continue
        subs = [sub for sub in (item.SubElementNames or ()) if sub]
        refs += ["%s.%s" % (item.Object.Name, sub) for sub in subs] or [item.Object.Name]
    return [] if len(refs) == 1 and "." not in refs[0] else refs


# ------------------------------------------------------------------ Select behind (BUG-3742, owner D34)
#: Overlay channel of the face Select behind picked: on top, so a face behind the front one shows.
BEHIND_CHANNEL = "measure_behind"
#: (key, added, status text) of the last Select behind step: the face's selection key and whether that step added it.
_BEHIND = [None]


def ref_key(obj_name, subname) -> str:
    """``Object.Sub`` of a pick without the mapped (``;...``) parts, so a view pick and a selection entry compare."""
    parts = [part for part in str(subname or "").split(".") if part and not part.startswith(";")]
    return ".".join([str(obj_name)] + parts)


def face_ref(info):
    """(document, object, subname) of a ``getObjectsInfo`` row that is a face, else None.

    A pick inside a container carries the top object as ``ParentObject`` and the path as ``SubName``; a plain one
    has the element in ``Component``.
    """
    element = str(info.get("Component") or "")
    if not element.startswith("Face"):
        return None
    parent = info.get("ParentObject")
    if parent is not None and info.get("SubName"):
        return str(info.get("Document", "")), str(getattr(parent, "Name", parent)), str(info["SubName"])
    return str(info.get("Document", "")), str(info.get("Object", "")), element


def behind_step(candidates, selected, last):
    """The next Select behind step, or None when no face is under the pointer.

    *candidates*: selection keys of the faces under the pointer, nearest first. *selected*: keys selected now.
    *last*: `_BEHIND`'s (key, added, ...). Returns {key, remove, added, index, count}: deselect *remove* (the face the
    previous step added, never one the user picked), then select *key*; *added* says whether this step added it.
    The first Alt+click after picking the front face goes to the face behind it, so a wall is click, Alt+click.
    """
    keys = list(dict.fromkeys(str(k) for k in candidates or () if str(k)))
    if not keys:
        return None
    selected = set(selected or ())
    remove = None
    if last is not None and last[0] in keys and last[0] in selected:
        current = last[0]
        remove = last[0] if last[1] else None
    else:
        current = next((k for k in keys if k in selected), None)
    key = keys[(keys.index(current) + 1) % len(keys)] if current is not None else keys[0]
    if key == remove:
        remove = None
    added = key not in selected or (last is not None and last[0] == key and bool(last[1]))
    return {"key": key, "remove": remove, "added": added, "index": keys.index(key), "count": len(keys)}


def behind_status(index, count) -> str:
    return tr("Face %d of %d (Alt+click for the next)") % (index + 1, count)


def _selection_keys():  # pragma: no cover - GUI
    return [ref_key(item.ObjectName, sub) for item in FoamGui.Selection.getSelectionEx()
            for sub in (item.SubElementNames or ()) if sub]


def _highlight_face(document_name, obj_name, subname) -> bool:  # pragma: no cover - GUI
    """Draw the face's edges on top of everything, so a face hidden behind the front one shows."""
    try:
        from . import analysis_overlay as overlay  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat import path
        import analysis_overlay as overlay  # type: ignore[no-redef]  # noqa: PLC0415
    overlay.clear(document_name, BEHIND_CHANNEL)
    gui = FoamGui.getDocument(document_name)
    view = getattr(gui, "ActiveView", None) if gui is not None else None
    if view is None or not hasattr(view, "getSceneGraph"):
        return False
    face = FoamApp.getDocument(document_name).getObject(obj_name).getSubObject(subname)
    points, counts = [], []
    for edge in getattr(face, "Edges", ()) or ():
        line = edge.discretize(Number=32) if edge.Length > 0 else []
        if len(line) >= 2:
            points += line
            counts.append(len(line))
    if not counts:
        return False
    overlay.start(document_name, BEHIND_CHANNEL)._lines(view.getSceneGraph(), points, counts, measure_overlay.RGB, 4.0)
    return True


def clear_behind(document_name=None):  # pragma: no cover - GUI
    _BEHIND[0] = None
    if document_name:
        try:
            from .analysis_overlay import clear as clear_channel  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat import path
            from analysis_overlay import clear as clear_channel  # type: ignore[no-redef]  # noqa: PLC0415
        clear_channel(document_name, BEHIND_CHANNEL)


def select_behind(view, at=None):  # pragma: no cover - GUI
    """Measure's Alt+click: select the next face under the pointer, front to back, keeping the other picks.
    ``at``: the press's own Coin point (BUG-4134), else the cursor."""
    refs = {}
    for info in view.getObjectsInfo(view.getCursorPos() if at is None else at) or ():
        ref = face_ref(info)
        if ref is not None:
            refs.setdefault(ref_key(ref[1], ref[2]), ref)
    step = behind_step(list(refs), _selection_keys(), _BEHIND[0])
    if step is None:
        return False
    if step["remove"]:
        FoamGui.Selection.removeSelection(*refs[step["remove"]])
    document, obj, sub = refs[step["key"]]
    FoamGui.Selection.addSelection(document, obj, sub)
    text = behind_status(step["index"], step["count"])
    _BEHIND[0] = (step["key"], step["added"], text)
    try:
        _highlight_face(document, obj, sub)
    except Exception as exc:  # noqa: BLE001 - the pick stands; the highlight is a view aid
        FoamApp.Console.PrintLog("[FoamCAD] Select behind highlight: %s\n" % exc)
    from .statusbar import say  # noqa: PLC0415

    say(text, 8000)
    return True


class _Observer:  # pragma: no cover - GUI
    """Selection observer: every change schedules one refresh on the next turn."""

    def __init__(self, schedule):
        self._schedule = schedule

    def addSelection(self, *_args):  # noqa: N802 - FoamCAD API
        self._schedule()

    def removeSelection(self, *_args):  # noqa: N802
        self._schedule()

    def setSelection(self, *_args):  # noqa: N802
        self._schedule()

    def clearSelection(self, *_args):  # noqa: N802
        self._schedule()


def panel(body, whole_body=None):  # pragma: no cover - GUI
    """The live result block placed above Measure's fields (`show_options(header=...)`).
    ``whole_body``: a one-item list holding the form's "Measure the whole body" switch (BUG-4250)."""
    whole_body = [False] if whole_body is None else whole_body
    from PySide import QtCore, QtGui

    box = QtGui.QGroupBox(tr("Reading"), body)
    box.setObjectName("FoamCADMeasureReading")
    form = QtGui.QGridLayout(box)
    hint = QtGui.QLabel(tr("Pick faces, edges, vertices or bodies."), box)
    hint.setObjectName("FoamCADMeasureHint")
    hint.setWordWrap(True)
    form.addWidget(hint, 0, 0, 1, 3)
    rows = []  # widgets of the current rows
    state = {"key": None, "document": None, "edits": 0}
    timer = QtCore.QTimer(box)
    timer.setSingleShot(True)
    timer.setInterval(0)
    watched = ("measure_live", id(box))

    def copy(text):
        QtGui.QApplication.clipboard().setText(text)
        from .statusbar import say  # noqa: PLC0415

        say(tr("Copied %s") % text, 2000)

    def show_rows(pairs):
        for widget in rows:
            form.removeWidget(widget)
            widget.deleteLater()
        rows.clear()
        copy_icon = box.style().standardIcon(QtGui.QStyle.SP_FileDialogContentsView)
        for index, (label, value) in enumerate(pairs, start=1):
            name = QtGui.QLabel(measure_zone.shown_label(label), box)
            text = QtGui.QLabel(measure_zone.shown_value(value), box)
            text.setObjectName("FoamCADMeasureValue_%s" % label.replace(" ", ""))
            text.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            button = QtGui.QToolButton(box)
            button.setIcon(copy_icon)
            button.setToolTip(tr("Copy %s") % value)
            button.setAutoRaise(True)
            button.clicked.connect(lambda _checked=False, v=value: copy(v))
            button.setEnabled(value != measure_zone.PENDING)
            for column, widget in enumerate((name, text, button)):
                form.addWidget(widget, index, column)
                rows.append(widget)

    def finish_pending(key, reading, result):
        if state["key"] != key or result is None or not getattr(result, "succeeded", False):
            if state["key"] == key:
                show_rows(measure_zone.reading_rows({k: v for k, v in reading.items() if k != "min_pending"}))
            return
        payload = next((a.payload for a in getattr(result, "artifacts", ())
                        if isinstance(getattr(a, "payload", None), dict)), {})
        if "min_distance_mm" not in payload:
            return
        reading = dict(reading, min_pending=False, min_distance_mm=payload["min_distance_mm"],
                       delta_mm=tuple(payload.get("closest_delta_mm", (0.0, 0.0, 0.0))),
                       closest_points_mm=(tuple(payload["closest_points_mm"]["first"]),
                                          tuple(payload["closest_points_mm"]["second"])))
        show_rows(measure_zone.reading_rows(reading))
        draw(reading)

    def finish_total(key, reading, result):
        # BUG-2598: the total of more than measure_ext.QUICK_MANY picks, read by CAD.MEASURE in a worker.
        if state["key"] != key:
            return
        ok = result is not None and getattr(result, "succeeded", False)
        payload = next((a.payload for a in getattr(result, "artifacts", ())
                        if isinstance(getattr(a, "payload", None), dict)), {}) if ok else {}
        totals = {k: payload[k] for k in ("total_length_mm", "total_area_mm2") if k in payload}
        show_rows(measure_zone.reading_rows(dict({k: v for k, v in reading.items() if k != "total_pending"},
                                                 **totals)))

    def draw(reading):
        document = state["document"]
        if document is not None:
            measure_overlay.show(document, measure_overlay.label_lines(reading, measure_zone.quantity))

    def refresh():
        document = FoamApp.ActiveDocument
        try:
            refs, shapes = selection_picks(bool(whole_body[0]))
        except Exception:  # noqa: BLE001 - a deleted object mid-change reads as nothing
            refs, shapes = [], []
        key = (getattr(document, "Name", ""), tuple(refs), bool(whole_body[0]), state["edits"])
        if key == state["key"]:
            return
        if _BEHIND[0] is not None and _BEHIND[0][0] not in {ref_key(*ref.split(".", 1)) for ref in refs if "." in ref}:
            clear_behind(state["document"])  # the face Select behind picked left the selection
        state["key"] = key
        if state["document"] is not None:
            measure_overlay.clear(state["document"])
        state["document"] = getattr(document, "Name", None)
        if document is not None:
            follow_model.watch(watched, document.Name, model_changed)
        measure_zone._use_user_units()
        try:
            from foamcad.cad.measure_ext import quick_reading  # noqa: PLC0415

            reading = quick_reading(shapes)
        except Exception as exc:  # noqa: BLE001 - say why rather than show a stale value
            hint.setText(tr("Cannot measure this selection: %s") % kernel_words(exc))
            show_rows(())
            return
        hint.setText({"none": "Pick faces, edges, vertices or bodies. Alt+click picks the face behind.",
                      "one": "Ctrl+click a second pick for the distance and angle, or Alt+click the face behind.",
                      "pair": ("Ctrl+click the pattern centre for the angle of the two about it." if reading.get("centres")
                               else "Done writes the full report (projection, mass, section) to Inspect."),
                      "many": ("Angle of the first two picks about the third." if "angle_about_deg" in reading
                               else "Totals of the picks.")}.get(reading["kind"], ""))
        if _BEHIND[0] is not None:  # BUG-3742: the Select behind step stays readable after the status line moves on
            hint.setText("%s  %s" % (_BEHIND[0][2], hint.text()))
        if "inertia_body" in reading:  # P29-199: the inertia about a picked line in kg·mm² when the body has a density
            reading["density_kg_m3"] = body_density(document, refs[reading["inertia_body"]])
        show_rows(measure_zone.reading_rows(reading))
        draw(reading)
        if reading.get("min_pending") and len(refs) == 2:
            from .commands import invoke  # noqa: PLC0415 - read-only; runs in a worker in scheduled mode

            invoke("CAD.MEASURE", entities=list(refs), quantities=["distance"],
                   then=lambda result, k=key, r=reading: finish_pending(k, r, result))
        elif reading.get("total_pending") and reading.get("type"):
            from .commands import invoke  # noqa: PLC0415 - read-only; runs in a worker in scheduled mode

            invoke("CAD.MEASURE", entities=list(refs),
                   quantities=["area" if reading["type"] == "Face" else "distance"],
                   then=lambda result, k=key, r=reading: finish_total(k, r, result))

    def model_changed():  # F-10-8: the same picks, other bodies
        state["edits"] += 1
        timer.start()

    timer.timeout.connect(refresh)
    observer = _Observer(timer.start)
    FoamGui.Selection.addObserver(observer)
    clear_behind(getattr(FoamApp.ActiveDocument, "Name", None))

    def behind(view, at=None):  # the panel's own handler: a late close releases only its own (REV-G BUG-3988)
        return select_behind(view, at)

    gestures.ALT_PICK[0] = behind  # BUG-3742 (owner D34): Alt+click is Select behind while Measure is open

    def closed(*_args):
        follow_model.unwatch(watched)
        try:
            FoamGui.Selection.removeObserver(observer)
        except Exception:  # noqa: BLE001 - the application may be closing
            pass
        if gestures.ALT_PICK[0] is behind:  # a newer Measure panel keeps its Alt+click and Select-behind step
            gestures.ALT_PICK[0] = None
            try:
                clear_behind(state["document"])
            except Exception:  # noqa: BLE001 - the application may be closing
                pass
        if state["document"] is not None:
            try:
                measure_overlay.clear(state["document"])
            except Exception:  # noqa: BLE001
                pass

    box.destroyed.connect(closed)
    box._foamcad_observer = observer  # keeps the observer alive with the panel
    box._foamcad_refresh = refresh
    refresh()
    return box


__all__ = ["behind_status", "behind_step", "done_refs", "face_ref", "panel", "ref_key", "select_behind",
           "selection_picks"]
