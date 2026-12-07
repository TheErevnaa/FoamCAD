# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-A r2, BUG-3104: Sized Rectangle refuses a width or height that is not a length above 0.

AU1 (au1_rect case 4): a width of -5, 'abc' or 0 was clamped by the box to its 0.0001 mm minimum on Tab, so Return
made a 0.0001 mm sketch and no reason was shown. Fixed in Gui/sketch_tools.show_sized_rectangle: the boxes no longer
clamp to a positive minimum and params() raises FieldError, so the options form marks the field with the reason and
Return commits nothing.

Steps (input tools only): Sketch > Sized Rectangle from the ribbon, type the height and the bad width (Ctrl+A, text,
Tab) into the panel, press Return. Read on the GUI thread: the note the form shows under the field
(FoamCADFieldError_<field>), the document's objects and its undo count. A valid 24 x 10 entry afterwards must still
make exactly one sketch in one undo step, so the refusal is not a tool that refuses everything.
Run: python <gui_slot.py> <token> --runtime c --script Test/bug3104_sized_rectangle_invalid_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

BAD = (("width", "negative", "-5 mm"), ("width", "letters", "abc"), ("width", "zero", "0 mm"),
       ("height", "negative", "-3 mm"))


def names(doc):
    return [o.Name for o in doc.Objects]


def note(field):
    def read(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        label = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "FoamCADFieldError_" + field)
        return label.text() if label is not None and label.isVisible() else None
    return read


def size(name):
    def read(doc):
        bb = doc.getObject(name).Shape.BoundBox
        return round(bb.XLength, 4), round(bb.YLength, 4)
    return read


def open_panel(live):
    """Sketch > Sized Rectangle from the ribbon; once more when the first click did not reach the menu entry."""
    for _ in range(2):
        live.open_tool("FoamCAD_SketchConstrain")
        if live.panel().get("objectName") == L.DOCK_NAME:
            return True
        live.esc_to_idle(limit=2)
    return False


def scenario(live, lane):
    live.esc_to_idle()
    for field, label, text in BAD:
        other = "height" if field == "width" else "width"
        tag = "%s %s (%r)" % (field, label, text)
        n0, undo0 = live.gui(names), live.undo()
        open_panel(live)
        if not lane.check(live.panel().get("objectName") == L.DOCK_NAME, "%s: Sized Rectangle panel opens" % tag):
            live.esc_to_idle()
            continue
        live.set_field(other, "10 mm")
        live.set_field(field, text, then="Tab")
        shown = live.gui(note(field))
        lane.note("%s: the field reads %r after Tab" % (tag, (live.field(field) or {}).get("value")))
        live.shot("bad-%s-%s" % (field, label))
        lane.check(bool(shown), "%s: a reason is shown beside the %s field" % (tag, field), shown)
        live.keys("Return", wait_ms=1500)
        made = [n for n in live.gui(names) if n not in n0]
        if made:
            lane.note("%s: made %s" % (tag, live.gui(size(made[0]))))
        lane.check(not made and live.undo() == undo0, "%s: Return creates nothing" % tag,
                   "made %s undo %s -> %s" % (made, undo0, live.undo()))
        lane.check(bool(live.gui(note(field))), "%s: the reason is still shown after Return" % tag)
        live.esc_to_idle()
        if made:  # keep the next case clean
            live.keys("Ctrl+Z", target="view", wait_ms=800)
    # control: a valid size still works
    n0, undo0 = live.gui(names), live.undo()
    open_panel(live)
    live.set_field("width", "24 mm")
    live.set_field("height", "10 mm", then="Tab")
    lane.check(live.gui(note("width")) is None and live.gui(note("height")) is None,
               "valid 24 x 10: no reason is shown")
    live.keys("Return", wait_ms=2000)
    made = [n for n in live.gui(names) if n not in n0]
    lane.check(len(made) == 1 and live.undo() == undo0 + 1, "valid 24 x 10: Return makes one sketch in one undo step",
               "made %s undo %s -> %s" % (made, undo0, live.undo()))
    live.esc_to_idle()


L.run(scenario, "bug3104_sized_rectangle_invalid")
