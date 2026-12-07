# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W2 lane 2-B: in-canvas handles and labels (BUG-2808..2812, 2882, 2883, 3035; contract item C06).

Live, input tools only for every user action (ribbon, panel fields, label clicks, typing, label drag); the GUI thread
is only read (label and pill geometry, handle directions and letters) and the camera is zoomed there (a wheel event
does not move Coin's camera, L7 A03).

- Thicken on a 40 mm sheet at 0.5 / 1 / 2 / 5 mm total, at fit, 2x and 5x zoom: one Qt label per handle, no two
  labels within 4 px of each other, none under the pill, every label inside the view, the stock UI font, a leader
  from each handle, distinct handle letters (BUG-2808, 2809, 2810, 2811, 2883).
- A label is typed into and a click on a panel label accepts it (D9 C06, BUG-3018 in the label), and it is dragged
  aside and stays there (BUG-2810).
- Pull "Both sides" on a 0.5 mm plate: a handle per side along the face normal, distinct letters, labels clear of
  the pill at fit and 3x (BUG-2882).
- Pad Two Sides and Symmetric from a sketch: a handle per side along the profile normal, distinct letters (BUG-2812).
- A burst of digits typed in the 3D view reaches the value box whole (BUG-3035).
Run: python <gui_slot.py> p24-w2-b --runtime b --script Test/p24_w2b_labels_gui_check.py --json <out.json>
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

GAP = 4  # px: the minimum separation two labels keep


def measure(_doc):
    """Labels, pill, handles of the open tool, in the 3D view's widget pixels."""
    import FoamGui
    from PySide6 import QtWidgets
    from Gui import options_host
    dock = options_host._find()
    main = getattr(dock, "_foamcad_handle", None) if dock is not None else None
    main = getattr(main, "active", None) or main  # Move's wrapper
    handles = ([main] + list(getattr(main, "companions", ()) or ())) if main is not None else []
    labels = []
    view_size = None
    for w in QtWidgets.QApplication.allWidgets():
        if not w.objectName().startswith("FoamCADCanvasLabel_") or not w.isVisible():
            continue
        g, p = w.geometry(), w.parentWidget()
        view_size = (p.width(), p.height()) if p is not None else None
        labels.append({"name": w.objectName(), "rect": [g.x(), g.y(), g.width(), g.height()],
                       "font": w.font().family(), "size": view_size,
                       "text": " ".join(c.text() for c in w.findChildren(QtWidgets.QLabel)
                                        + w.findChildren(QtWidgets.QLineEdit))})
    pill = getattr(main, "pill", None)
    pw = getattr(pill, "widget", None)
    pill_rect = None
    if pw is not None and pw.isVisible():
        g = pw.geometry()
        pill_rect = [g.x(), g.y(), g.width(), g.height()]
    layer = getattr(main, "layer", None)
    return {"labels": labels, "pill": pill_rect, "app_font": QtWidgets.QApplication.font().family(),
            "handles": [{"name": getattr(h, "name", None),
                         "direction": [round(float(v), 4) for v in getattr(h, "direction", (0, 0, 0))],
                         "letter": getattr(h, "letter", None), "mirror": bool(getattr(h, "mirror", False)),
                         "share": getattr(h, "share", None), "point": _point(h)} for h in handles],
            "leaders": len(getattr(layer, "leaders", ()) or ()),
            "letters_drawn": len(getattr(layer, "letters", ()) or ())}


def zoom(factor):
    def f(_doc):
        import FoamGui
        v = FoamGui.activeDocument().activeView()
        if factor is None:
            v.viewAxonometric()
            v.fitAll()
        else:
            c = v.getCameraNode()
            c.height.setValue(c.height.getValue() / factor)
        return True
    return f


def overlap(a, b, gap=0):
    return not (a[0] + a[2] + gap <= b[0] or b[0] + b[2] + gap <= a[0]
                or a[1] + a[3] + gap <= b[1] or b[1] + b[3] + gap <= a[1])


def judge(lane, tag, m, want=2):
    labels, n = m["labels"], len(m["handles"])
    n -= bool(m["pill"])  # D8 (BUG-3542): the pill is the main handle's value box
    want -= bool(m["pill"])
    lane.check(n >= want and len(labels) == n, "%s: one Qt label per handle (%d handles, %d labels)"
               % (tag, n, len(labels)), [x["name"] for x in labels])
    pairs = [(a["name"], b["name"]) for i, a in enumerate(labels) for b in labels[i + 1:]
             if overlap(a["rect"], b["rect"], GAP)]
    lane.check(labels and not pairs, "%s: no two labels within %d px" % (tag, GAP), pairs or m["labels"])
    under = [x["name"] for x in labels if m["pill"] and overlap(x["rect"], m["pill"])]
    lane.check(labels and not under, "%s: no label under the pill" % tag, under or m["pill"])
    off = [x["name"] for x in labels if x["size"] and not (
        0 <= x["rect"][0] and x["rect"][0] + x["rect"][2] <= x["size"][0]
        and 0 <= x["rect"][1] and x["rect"][1] + x["rect"][3] <= x["size"][1])]
    lane.check(labels and not off, "%s: every label on screen" % tag, off or [x["rect"] for x in labels])
    lane.check(labels and all(x["font"] == m["app_font"] for x in labels), "%s: labels use the stock UI font (%s)"
               % (tag, m["app_font"]), [x["font"] for x in labels])
    lane.check(m["leaders"] >= len(labels) and len(labels) >= want, "%s: a leader per label (%d)"
               % (tag, m["leaders"]))
    letters = [h["letter"] for h in m["handles"]]
    lane.check(len(letters) >= want and None not in letters and len(set(letters)) == len(letters)
               and m["letters_drawn"] >= len(letters), "%s: distinct handle letters %s" % (tag, letters))


def _point(handle):
    """World point of *handle* (where it stands on its field's value), rounded; None when it has none."""
    try:
        return [round(float(v), 4) for v in handle.handle_point()]
    except Exception:  # noqa: BLE001 - a handle without a point is reported as such
        return None


#: BUG-3287: the handles each Pad end condition shows, by field, mirror flag, share of the field's value and the
#: signed distance along the profile normal (the sketch lies at z = 0, its normal is +z) for the values set below.
PAD_SIDES = {
    "Two Sides": [("length", False, 1.0, 1.0), ("length2", False, 1.0, -2.0)],
    "Symmetric": [("length", False, 0.5, 1.0), ("length", True, 0.5, -1.0)],
}


def pad_sides(end, shown, handles):
    """Why the Pad handles do not show end condition *end* ('' when they do): the End box, the handles' fields,
    mirror flags and shares, and each handle's point on the profile normal at its share of its value."""
    if shown != end:
        return "the End box shows %r" % (shown,)
    want = PAD_SIDES[end]
    got = [(h.get("name"), bool(h.get("mirror")), h.get("share")) for h in handles]
    if sorted(got, key=str) != sorted([w[:3] for w in want], key=str):
        return "handles %s, want %s" % (got, [w[:3] for w in want])
    for name, mirror, _share, z in want:
        h = next(h for h in handles if (h.get("name"), bool(h.get("mirror"))) == (name, mirror))
        p = h.get("point")
        if p is None or abs(p[2] - z) > 1e-3:
            return "%s%s at %s, want z = %g" % (name, " (mirror)" if mirror else "", p, z)
    return ""


def opposite(a, b):
    return sum(x * y for x, y in zip(a, b)) < -0.99


def wait_layout(live, seconds=0.5):
    time.sleep(seconds)
    return live.gui(measure)


def panel_label_point(_doc):
    """The centre of a visible, unfocusable QLabel in the options dock (a click there takes no focus)."""
    from PySide6 import QtCore, QtWidgets
    from Gui import options_host
    dock = options_host._find()
    for w in dock.findChildren(QtWidgets.QLabel):
        if w.isVisible() and w.text().strip() and w.focusPolicy() == QtCore.Qt.NoFocus and w.width() > 30:
            p = w.mapTo(dock, QtCore.QPoint(min(20, w.width() // 2), w.height() // 2))
            return dock.objectName(), [p.x(), p.y()], w.text()[:40]
    return None, None, None


_TRACE = []


def trace_focus(on):
    """Diagnostics: record every focus change while a label is typed into (who takes the focus, from where)."""
    def f(_doc):
        import traceback
        from PySide6 import QtWidgets
        app = QtWidgets.QApplication.instance()
        if on:
            del _TRACE[:]

            def changed(old, new):
                _TRACE.append({"from": (old.metaObject().className(), old.objectName()) if old else None,
                               "to": (new.metaObject().className(), new.objectName()) if new else None,
                               "stack": " < ".join("%s:%d %s" % (Path(f.filename).name, f.lineno, f.name)
                                                   for f in reversed(traceback.extract_stack(limit=9)[:-1]))})
            app.focusChanged.connect(changed)
            app._p24_trace = changed
            return True
        try:
            app.focusChanged.disconnect(app._p24_trace)
        except (AttributeError, RuntimeError, TypeError):
            pass
        return list(_TRACE)
    return f


def label_anchor(key):
    """Where the label's handle is on screen (its leader's start), in view pixels."""
    def f(_doc):
        from Gui import options_host
        main = getattr(options_host._find(), "_foamcad_handle", None)
        anchor = getattr(getattr(main, "layer", None), "_anchors", {}).get(key)
        return list(anchor) if anchor is not None else None
    return f


def label_rect(name):
    def f(_doc):
        from PySide6 import QtWidgets
        for w in QtWidgets.QApplication.allWidgets():
            if w.objectName() == name and w.isVisible():
                return [w.x(), w.y(), w.width(), w.height()]
        return None
    return f


def field_value(live, key):
    f = live.field(key) or {}
    try:
        return float(str(f.get("value")).split()[0].replace(",", "."))
    except (TypeError, ValueError):
        return None


def _said(reply):
    """The parts of an input call's reply that say where the click went (BUG-3266)."""
    value, err = reply if isinstance(reply, tuple) else (reply, None)
    value = value if isinstance(value, dict) else {}
    if err:
        return {"error": value.get("code"), "message": str(value.get("message", ""))[:120]}
    return {k: value.get(k) for k in ("receiver", "popup", "menus_closed_by_activation", "activated_window",
                                      "triggered") if value.get(k) not in (None, [], False)}


def list_state(text):
    """The open popup list (GUI thread, read only): None when none is open, else whether *text* is a visible row in
    it (BUG-3290)."""
    def f(_doc):
        from PySide6 import QtCore, QtWidgets
        pop = QtWidgets.QApplication.activePopupWidget()
        if pop is None or not pop.isVisible():
            return None
        for view in pop.findChildren(QtWidgets.QAbstractItemView):
            model = _qt_live.view_model(view)
            if not view.isVisible() or model is None or not model.rowCount():
                continue
            hits = model.match(model.index(0, 0), QtCore.Qt.ItemDataRole.DisplayRole, text, 1,
                               QtCore.Qt.MatchFlag.MatchFixedString)
            if hits and view.visualRect(hits[0]).isValid():
                return {"row": True}
        return {"row": False, "class": pop.metaObject().className()}
    return f


def wait_list(live, text, seconds=1.5):
    """The state of the list a click opened, once it shows *text* or after *seconds* (BUG-3290)."""
    end = time.monotonic() + seconds
    while True:
        state = live.gui(list_state(text))
        if (state or {}).get("row") or time.monotonic() > end:
            return state
        time.sleep(0.15)


def choose(live, key, text):
    """Pick *text* in the choice box *key*: a click opens its list, a click on the entry picks it.

    BUG-3266: each try finds the box again (a Tab out of the last field can scroll the panel after it was read, and
    a click at the old point opens nothing), and a try that does not take is recorded with the replies of both
    clicks, so a miss says where they went.
    BUG-3290: the entry is clicked only once the list is open and shows it. Windows closes the list when another
    application takes the activation (the input tools report it as ``menus_closed_by_activation``), and a list left
    open by a try that missed is closed with Escape before the box is clicked again."""
    for attempt in range(5):
        name, f = live.scroll_to(key)
        if f is None:
            return False
        if str(f.get("value")) == text:
            return True
        if live.gui(list_state(text)) is not None:
            live.keys("Escape", wait_ms=300)  # a list a missed try left open
        point = live.inside(f, live.geometry(name).get("width") or 270, dx=40)
        opened = live.ptr(action="click", widget=name, point=point, wait_ms=800)
        state = wait_list(live, text)
        picked = live.ptr(action="click", item=text, wait_ms=900) if (state or {}).get("row") else None
        now = str((live.field(key) or {}).get("value"))
        if now == text:
            return True
        live.__dict__.setdefault("retries", []).append(
            "choose %s=%s try %d at %s (rect %s): shows %r; open %s; list %s; pick %s"
            % (key, text, attempt, point, f.get("rect"), now, _said(opened), state,
               "not tried" if picked is None else _said(picked)))
        print("[RETRY] choose %s=%s try %d: shows %r; open %r; list %r; pick %r"
              % (key, text, attempt, now, opened, state, picked), flush=True)
        time.sleep(min(0.4 * (attempt + 1), 2.0))
    return False


def thicken(live, lane):
    live.feature("Sheet", lambda Part, V: Part.makePlane(40, 40))
    live.gui(zoom(None))
    live.select("Sheet.Face1")
    live.open_tool("FoamCAD_SurfaceThicken", wait_ms=2000)
    if not lane.check(live.panel().get("fields"), "Thicken opens its panel"):
        return
    for t in (0.5, 1.0, 2.0, 5.0):
        live.set_field("offset1", "%g" % (t / 2))
        live.set_field("offset2", "%g" % (t / 2))
        live.gui(zoom(None))
        for tag, factor in (("fit", None), ("2x", 2.0), ("5x", 2.5)):
            if factor is not None:
                live.gui(zoom(factor))
            m = wait_layout(live)
            lane.note("thicken %g %s: %s" % (t, tag, m))
            live.shot("thicken_t%s_%s" % (str(t).replace(".", "p"), tag))
            judge(lane, "Thicken %g mm %s" % (t, tag), m)
    live.gui(zoom(None))
    # C06 in the label: type, then click a panel label (takes no focus): the value is accepted
    undo = live.undo()
    shown = [x["name"].rsplit("_", 1)[1] for x in live.gui(measure)["labels"]]
    key = shown[0] if shown else "offset2"  # the other offset is in the pill (D8)
    name = "FoamCADCanvasLabelValue_" + key
    live.gui(trace_focus(True))
    out, err = live.ptr(action="click", widget=name, wait_ms=400)
    for change in live.gui(trace_focus(False)):
        lane.note("focus change on the label click: %r" % (change,))
    time.sleep(0.3)
    lane.note("focus after the click: %r" % (live.gui(lambda _d: (lambda w: w and (w.metaObject().className(),
              w.objectName()))(__import__("PySide6.QtWidgets", fromlist=["QApplication"]).QApplication.focusWidget())),))
    lane.check(not err, "the %s label's value box can be clicked" % key, out)
    live.keys("Ctrl+A", wait_ms=100)
    live.typ("0.8", wait_ms=300)
    dock, point, text = live.gui(panel_label_point)
    live.ptr(action="click", widget=dock, point=point, wait_ms=800)
    lane.check(abs((field_value(live, key) or 0) - 0.8) < 1e-6,
               "typed 0.8 in the label, click on the panel label %r: %s accepts it" % (text, key),
               field_value(live, key))
    lane.check(live.undo() == undo, "accepting the label value makes no undo step", (undo, live.undo()))
    # drag a label aside: it moves and stays there
    before = live.gui(label_rect("FoamCADCanvasLabel_" + key))
    if lane.check(before is not None, "the %s label is shown" % key, before):
        y = before[3] // 2
        live.ptr(action="drag", widget="FoamCADCanvasLabel_" + key, path=[[4, y], [64, y + 50]], steps=10,
                 wait_ms=400)
        after = live.gui(label_rect("FoamCADCanvasLabel_" + key))
        moved = after is not None and abs(after[0] - before[0] - 60) <= 3 and abs(after[1] - before[1] - 50) <= 3
        lane.check(moved, "dragging the label moves it aside", (before, after))
        start = live.gui(label_anchor(key))
        live.set_field(key, "0.4")
        again = wait_layout(live)
        kept = live.gui(label_rect("FoamCADCanvasLabel_" + key))
        end = live.gui(label_anchor(key))
        # it stays where it was put beside its handle: it moves with the handle (the value moved the face), and is
        # not laid out again
        shift = [end[0] - start[0], end[1] - start[1]] if start and end else [0, 0]
        lane.check(moved and kept is not None and abs(kept[0] - after[0] - shift[0]) <= 3
                   and abs(kept[1] - after[1] - shift[1]) <= 3,
                   "the dragged label stays where it was put beside its handle after a value change",
                   (after, kept, "handle moved", shift))
        judge(lane, "Thicken after the label drag", again)
    live.esc_to_idle()


def pull(live, lane):
    live.feature("Plate", lambda Part, V: Part.makeBox(30, 30, 0.5, V(0, 60, 0)))
    live.gui(zoom(None))
    top = live.gui(lambda doc: next(i + 1 for i, f in enumerate(doc.getObject("Plate").Shape.Faces)
                                    if abs(f.CenterOfMass.z - 0.5) < 1e-6))
    live.select("Plate.Face%d" % top)
    live.open_tool("FoamCAD_Pull", wait_ms=1500)
    if not lane.check(live.panel().get("fields"), "Pull opens its panel"):
        return
    lane.check(live.tick("symmetric", True), "Pull: Both sides ticked")
    live.set_field("distance", "0.5")
    for tag, factor in (("fit", None), ("3x", 3.0)):
        live.gui(zoom(factor))
        m = wait_layout(live)
        lane.note("pull %s: %s" % (tag, m))
        live.shot("pull_sym_%s" % tag)
        hs = m["handles"]
        lane.check(len(hs) == 2 and opposite(hs[0]["direction"], hs[1]["direction"])
                   and abs(abs(hs[0]["direction"][2]) - 1) < 1e-3,
                   "Pull Both sides %s: a handle per side along the face normal" % tag, hs)
        judge(lane, "Pull Both sides %s" % tag, m)
    live.esc_to_idle()


def sketch(doc):
    import FoamApp
    import Part
    import Sketcher
    sk = doc.addObject("Sketcher::SketchObject", "PadSk")
    sk.Placement = FoamApp.Placement(FoamApp.Vector(0, -60, 0), FoamApp.Rotation())
    pts = [FoamApp.Vector(0, 0, 0), FoamApp.Vector(20, 0, 0), FoamApp.Vector(20, 20, 0), FoamApp.Vector(0, 20, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
    for i in range(4):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    doc.recompute()
    for o in doc.Objects:
        if o.Name in ("Sheet", "Plate"):
            o.Visibility = False
    return sk.Name


def pad(live, lane):
    live.gui(sketch)
    live.gui(zoom(None))
    live.select("PadSk")
    live.open_tool("FoamCAD_Pad", wait_ms=2000)
    if not lane.check(live.panel().get("fields"), "Pad opens its panel"):
        return
    for end, keys in (("Two Sides", (("length", "1"), ("length2", "2"))), ("Symmetric", (("length", "2"),))):
        lane.check(choose(live, "end_condition", end), "Pad: End = %s" % end)
        for key, text in keys:
            live.set_field(key, text)
        live.gui(zoom(None))
        m = wait_layout(live)
        lane.note("pad %s: %s" % (end, m))
        live.shot("pad_%s" % end.replace(" ", "_"))
        hs = m["handles"]
        lane.check(len(hs) == 2 and opposite(hs[0]["direction"], hs[1]["direction"])
                   and abs(abs(hs[0]["direction"][2]) - 1) < 1e-3,
                   "Pad %s: a handle per side along the profile normal" % end, hs)
        why = pad_sides(end, str((live.field("end_condition") or {}).get("value")), hs)
        lane.check(not why, "Pad %s: the handles are %s, at their share of the value on each side (BUG-3287)"
                   % (end, " and ".join("%s%s" % (n, "'" if mr else "") for n, mr, _s, _z in PAD_SIDES[end])),
                   why or hs)
        judge(lane, "Pad %s" % end, m)
    live.esc_to_idle()


def burst(live, lane):
    """BUG-3035: digits typed fast in the 3D view all reach the value box."""
    live.feature("Burst", lambda Part, V: Part.makeBox(10, 10, 10, V(0, -120, 0)))
    live.gui(zoom(None))
    top = live.gui(lambda doc: next(i + 1 for i, f in enumerate(doc.getObject("Burst").Shape.Faces)
                                    if abs(f.CenterOfMass.z - 10) < 1e-6))
    live.select("Burst.Face%d" % top)
    live.open_tool("FoamCAD_Pull", wait_ms=1500)
    live.c.tool("input_keys", text="12.5", target="view", wait_ms=600)
    shown = live.gui(lambda _d: __import__("Gui.options_host", fromlist=["_find"])._find()
                     ._foamcad_handle.pill.line_edit.text())
    lane.check(shown == "12.5", "a burst of 12.5 typed in the view shows 12.5 in the value box", shown)
    live.esc_to_idle()


def scenario(live, lane):
    live.esc_to_idle()
    for part in (thicken, pull, pad, burst):
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - one part's crash is a failed check, the rest still run
            lane.check(False, "%s ran to its end" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
            live.esc_to_idle()
    lane.note("input retries: %s; missed fields: %s" % (live.__dict__.get("retries"), live.__dict__.get("missed")))


L.run(scenario, "p24_w2b_labels", timeout=880)
