# SPDX-License-Identifier: LGPL-2.1-or-later
"""What the two window checks of Pull on an edge, Action Surface, share: real clicks and drags, the live preview's box.

Used by ``pull_edge_surface_gui_check.py`` and ``pull_edge_surface_shapes_gui_check.py``.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import input_tools, options_host, preview  # noqa: E402
from Gui.commands import invoke  # noqa: E402
from foamcad.cad.partdesign import to_world  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

V = App.Vector
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir())
SIZE = "surface_distance"
ROUND = ("distance",)  # the other round options are in the closed Advanced group
SURFACE = (SIZE, "symmetric", "direction", "direction_flip")
failed = []
doc = None


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail != "" else ""), flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=300):
    QtTest.QTest.qWait(ms)


def until(condition, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        settle(50)
    return bool(condition())


def run(sequence):
    end, app = time.time() + 10.0, QtWidgets.QApplication.instance()
    while not sequence._done.is_set() and time.time() < end:
        app.processEvents()
        time.sleep(0.005)
    if sequence.error or sequence.failure:
        print("   input: %s %s" % (sequence.error, sequence.failure), flush=True)
    settle(200)


def pointer(**args):
    run(input_tools._pointer(doc, args))


def keys(*names):
    run(input_tools._keys(doc, {"keys": list(names), "target": "view"}))
    settle()


def panel():
    dock = options_host._find()
    return dock if dock is not None and dock.isVisible() else None


def field(name):
    return panel()._foamcad_fields[name][0]


def shown():
    dock = panel()
    return {n for n, pair in dock._foamcad_fields.items() if pair[0].isVisibleTo(dock.widget())}


def choose(name, text):
    box = field(name)
    box.setCurrentIndex(box.findText(text))
    settle()


def handle(name):
    return next((r for r in input_tools._state(doc, {}).get("handles", []) if r.get("id") == name), None)


def shot(name):
    print("   screenshot: %s" % input_tools._screenshot(doc, str(OUT / (name + ".png")), None)["path"], flush=True)


class PressLog(QtCore.QObject):
    """While it lives: for each press in the 3D view, the point, where the tool's handles are at that moment, which of
    them the press takes and what the view finds there. ``said()`` names it, so a press that misses explains itself."""

    def __init__(self, document):
        super().__init__()
        self.document, self.presses = document, []
        self.view, self.viewport = input_tools._view_widgets(document, front=False)
        self.viewport.installEventFilter(self)

    def eventFilter(self, _watched, event):  # noqa: N802 - Qt API
        if event.type() == QtCore.QEvent.Type.MouseButtonPress:
            at = (event.position().x(), event.position().y())
            found = input_tools._probe(self.document, {"point": list(at)})["view"]
            self.presses.append((at, [(r["id"], r["centre"], r["pixel"], r["grabbable"]) for r in
                                      input_tools._handles(self.document)], found["handle"],
                                 (found["hit"] or found["behind"] or {}).get("sub_element"), found["blocked_by"]))
        return False

    def close(self):
        self.viewport.removeEventFilter(self)

    def said(self):
        return "; ".join("press at %s: handles %s, takes %s, behind it %s, blocked by %s" % p for p in self.presses)


def drag(name, back=False):
    row = handle(name)
    if row is None or not row.get("drag_path"):
        return None
    path = [row["drag_path"][0], row["drag_path"][-1]]
    if back:
        path[1] = [2 * path[0][i] - path[1][i] for i in (0, 1)]
    log = PressLog(doc)
    pointer(action="drag", path=path, steps=8)
    log.close()
    print("   press of %s, read at %s grabbable %s: %s" % (name, row["pixel"], row["grabbable"], log.said()), flush=True)
    check([p[2] for p in log.presses] == [name], "the press takes the handle %s" % name)
    settle(400)
    return row["value"], (handle(name) or {}).get("value")


def box_of(shape):
    b = shape.BoundBox
    return [round(v, 3) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]


def preview_box():
    """The box of what the live preview draws, or None."""
    from pivy import coin
    held = preview._OVERLAY[0]
    if held is None:
        return None
    action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion(800, 600))
    action.apply(held[1])
    box = action.getBoundingBox()
    return [round(v, 3) for v in tuple(box.getMin()) + tuple(box.getMax())]


def near(a, b, tol=0.05):
    return a is not None and b is not None and len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def new_document(name):
    global doc
    if doc is not None:
        App.closeDocument(doc.Name)
    doc = App.newDocument(name)
    doc.UndoMode = 1
    return doc


def finish(title):
    App.closeDocument(doc.Name)
    print("%s: %s failures" % (title, len(failed)), flush=True)
    if failed:
        raise RuntimeError("; ".join(failed))


def frame():
    doc.recompute()
    view = Gui.activeDocument().activeView()
    view.viewIsometric()
    view.fitAll()
    settle(900)
    camera = view.getCameraNode()  # room around the part for the arrow
    camera.height = camera.height.getValue() * 2.0
    settle(300)


def pull_edge(label, point, want, mode="Edge round"):
    """Click the edge at the world *point* and start Pull; whether *want* ('Edge5') is what the click picked."""
    Gui.Selection.clearSelection()
    pointer(action="click", point=list(point))
    until(lambda: Gui.Selection.getSelectionEx(), 5.0)
    picked = [s for e in Gui.Selection.getSelectionEx() for s in e.SubElementNames]
    check(picked == [want], "%s: the click picks the edge" % label, picked)
    Gui.runCommand("FoamCAD_Pull")
    until(panel, 10.0)
    settle(600)
    return edge_card(label, mode)


def says():
    return " ".join(w.text() for w in panel().findChildren(QtWidgets.QLabel) if w.isVisible())


def edge_card(label, mode="Edge round"):
    ok = check(panel() is not None and field("mode").currentText() == mode, "%s: Pull opens at %s" % (label, mode))
    if ok and mode == "Edge round":
        check("from the edge" in says() and "from the face" not in says(),
              "%s: the prompt speaks of the edge" % label, panel()._foamcad_status.text())
    return ok


def surface(label):
    texts = [field("mode").itemText(i) for i in range(field("mode").count())]
    if not check("Surface" in texts, "%s: the Action list offers Surface" % label, texts):
        return False
    choose("mode", "Surface")
    return True


def result(before):
    made = [o for o in doc.Objects if o.Name not in before and hasattr(o, "Shape")]
    return made[0] if len(made) == 1 else None


def commit(label, body, volume, before, undo0):
    """Enter commits (it asks nothing after a changed distance): one step, one separate surface, the body as it was."""
    expected, solids = preview_box(), len(body.Shape.Solids)
    keys("Return")
    until(lambda: doc.UndoCount == undo0 + 1, 20.0)
    settle(500)
    made = result(before)
    if not check(made is not None and doc.UndoCount == undo0 + 1, "%s: one new object, one undo step" % label,
                 ([o.Name for o in doc.Objects if o.Name not in before], doc.UndoCount - undo0)):
        return None
    world = to_world(made, made.Shape)
    check(not made.Shape.Solids and made.Shape.Faces and made.isValid(), "%s: it is a surface, not a solid" % label)
    check(abs(body.Shape.Volume - volume) < 1e-6 and len(body.Shape.Solids) == solids, "%s: the body is unchanged" % label)
    landed = box_of(world)
    check(near(expected, landed), "%s: it lies where the preview showed it" % label, (expected, landed))
    return world


def owner_case(label, body, point, edge, picture, expect):
    before, undo0, volume = {o.Name for o in doc.Objects}, doc.UndoCount, body.Shape.Volume
    if not pull_edge(label, point, edge):
        return
    check(set(ROUND) <= shown() and not set(SURFACE) & shown(), "%s: Edge round shows only its own fields" % label,
          sorted(shown()))
    size0 = field("distance").value()
    round_row = handle("distance")
    if not surface(label):
        keys("Escape")
        return
    check(set(SURFACE) <= shown() and not (set(ROUND) | {"promote"}) & shown(),
          "%s: Surface shows only its own fields" % label, sorted(shown()))
    moved = drag(SIZE)
    check(moved is not None and moved[1] is not None and moved[1] > moved[0] + 0.5,
          "%s: dragging the arrow outward grows the surface" % label, moved)
    until(preview_box, 15.0)
    settle(500)
    height = field(SIZE).value()
    check(near(preview_box(), expect(height)), "%s: the live preview leaves the body at the edge" % label,
          (preview_box(), expect(height)))
    check(not preview._OVERLAY[0][2] and not preview._OVERLAY[0][3],
          "%s: the preview leaves the body itself on screen" % label)
    shot(picture)
    choose("mode", "Edge round")
    row = handle("distance")
    check(field("distance").value() == size0 and row is not None and round_row is not None
          and near(row["drag_path"][-1], round_row["drag_path"][-1], 2.0),
          "%s: back at Edge round the size and the arrow are as before" % label, (size0, field("distance").value()))
    choose("mode", "Surface")
    check(abs(field(SIZE).value() - height) < 1e-6, "%s: Surface keeps its own size" % label)
    until(preview_box, 15.0)
    settle(500)
    world = commit(label, body, volume, before, undo0)
    if world is not None:
        check(near(box_of(world), expect(height)), "%s: the surface stands on the edge" % label, box_of(world))
        shot(picture + "-done")
        while panel() is not None:
            keys("Escape")
        doc.undo()
        settle()
        check({o.Name for o in doc.Objects} == before, "%s: one Undo takes it back" % label)
    while panel() is not None:
        keys("Escape")
