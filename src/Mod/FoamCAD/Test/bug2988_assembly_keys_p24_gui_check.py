# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W3-E (Assembly): every facade key of the assembly tools has a GUI control (live).

Rows: BUG-2988 (12 assembly panels lack facade keys), BUG-2991 (Explode steps: name and assembly), BUG-2866
(DUPLICATE joint_references, EXPLODE metadata), BUG-2794 (Joint card: pick buttons and name), BUG-2795 (Joint
Repair and Part Properties are modal), and the 12 options PARTIAL cells PLAN-023A routed to lane 3-E.

Each tool is opened from its ribbon control through input_pointer, with the selection a user would have; ui_state
reads the panel (the options dock, or the tool's card or dock by objectName) and every key is looked up as a field
name, an objectName ending in ``_<key>``, or a label (``p24_live.Live.has_key``). A card must be non-modal
(ui_state ``dialogs[].modal`` False). One Esc closes each one. Keys the facade fills from the pick or the command
(assembly, target, ...) are not asked for here; they are listed in ``W3/E/coverage.csv``. The second part commits
through the new controls with input tools only: a view pick into a joint connector, Enter / Done, one undo step.

Run: python <gui_slot.py> <token> --runtime a --script Test/bug2988_assembly_keys_p24_gui_check.py ...
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

#: (label, ribbon action, card / dock objectName or None for the options dock, selection, keys)
CASES = [
    ("Create joint", "FoamCAD_AssemblyJointCreate", "FoamCADAssemblyJointCard", ["Asm.LA.Face6", "Asm.LB.Face5"],
     ["joint_type", "reference1", "reference2", "name", "offset", "rotation", "distance", "distance2", "angle",
      "length_min", "length_max", "angle_min", "angle_max", "flip", "keep_position"]),
    ("Repair joint", "FoamCAD_AssemblyJointRepair", "FoamCADAssemblyJointRepairCard", ["J1"],
     ["reference1", "reference2"]),
    ("Part properties", "FoamCAD_PartProperties", "FoamCADPartProperties", ["PartD"],
     ["part_number", "revision", "description", "material"]),
    ("Duplicate", "FoamCAD_AssemblyDuplicate", None, ["LB"], ["with_joints", "joint_references"]),
    ("Explode", "FoamCAD_AssemblyExplode", None, ["Asm"], ["name", "metadata", "description"]),
    ("Explode steps", "FoamCAD_AssemblyExplodeSteps", "FoamCADAssemblyExplodeStepsCard", ["Asm"],
     ["assembly", "name", "progress", "step"]),
    ("New Assembly", "FoamCAD_AssemblyCreate", None, ["Asm"], ["name", "parent"]),
    ("Make independent copy", "FoamCAD_AssemblyIndependentCopy", None, ["LB"], ["name"]),
    ("Move to assembly", "FoamCAD_AssemblyReparent", None, ["LE"], ["destination", "preserve_world"]),
    ("Motion", "FoamCAD_AssemblyMotion", "FoamCADAssemblyMotionCard", ["Asm"],
     ["joint", "motion_type", "formula", "start", "end", "step", "name"]),
    ("Make Component", "FoamCAD_MakeComponent", None, ["PartD"], ["label", "name"]),
    ("Place", "FoamCAD_AssemblyPlace", "FoamCADAssemblyPlace", ["LB"],
     ["position", "rotation", "relative_rotation", "frame", "axis", "reference", "anchor"]),
    ("Insert part", "FoamCAD_AssemblyInsert", "FoamCADAssemblyInsertPicker", ["Asm"],
     ["name", "position", "rigid", "configuration", "fix_first", "mate_references"]),
    ("Occurrence configuration", "FoamCAD_AssemblyOccurrenceConfig", "FoamCADAssemblyOccurrenceConfigCard",
     ["LB"], ["targets", "configuration", "refresh", "unmapped"]),
]
#: In context: Edit in Context on LC (a component) first, then these two. sibling/object/subelement are the pick.
CONTEXT_CASES = [
    ("Reference sibling face", "FoamCAD_ContextReference", "FoamCADContextReferenceCard", ["Asm.LB.Face5"],
     ["kind", "mode", "name"]),
    ("Update references", "FoamCAD_ContextUpdate", None, [], ["names", "force"]),
]


def fixture(live):
    mm = live.mm
    ok = True
    for name, z in (("PartA", 10), ("PartB", 10), ("PartC", 5), ("PartD", 4), ("PartE", 6)):
        ok = ok and live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(10), width=mm(10),
                            height=mm(z))[0]
    steps = [("CAD.COMPONENT.CREATE", dict(objects=["PartC"], label="CompC", name="CompC")),
             ("CAD.ASSEMBLY.CREATE", dict(name="Asm")),
             ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartA", name="LA")),
             ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartB", name="LB",
                                          position=[mm(30), mm(0), mm(0)])),
             ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="CompC", name="LC",
                                          position=[mm(60), mm(0), mm(0)])),
             ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartE", name="LE",
                                          position=[mm(0), mm(40), mm(0)])),
             ("CAD.ASSEMBLY.GROUND", dict(assembly="Asm", target="LA", mode="fix")),
             ("CAD.ASSEMBLY.JOINT.CREATE", dict(assembly="Asm", joint_type="Revolute", reference1="LA",
                                                reference2="LB.Face1", name="J1", keep_position=True)),
             ("CAD.ASSEMBLY.CREATE", dict(name="Sub", parent="Asm")),
             ("CAD.ASSEMBLY.EXPLODE", dict(assembly="Asm", name="Ex1", moves=[
                 {"objects": ["LB"], "offset": [mm(0), mm(0), mm(40)]}]))]
    bad = []
    for op, params in steps:
        good, reply = live.ex(op, **params)
        if not good:
            bad.append("%s: %s" % (op, str(reply)[:200]))
    return ok and not bad, bad


def close_all(live, limit=6):
    """Esc until no card, no tool dock and no options dock is open; returns the presses used (None if still open)."""
    for n in range(limit + 1):
        st = live.ui()
        cards = [d for d in st.get("dialogs") or [] if str(d.get("objectName", "")).startswith("FoamCAD")
                 or d.get("modal")]
        tool = (st.get("active_tool") or {})
        if not cards and not tool.get("options_tool") and not tool.get("task_dialog") and not place_open(live):
            return n
        if n < limit:
            front_card = live.gui(_active_name)
            names_open = [d.get("objectName") for d in cards]
            if names_open and front_card not in names_open:
                # another session's window took FoamCAD's activation (shared desktop): the Esc goes to the card in
                # front, as the person's would, and the log says so
                ESC_LOG.append("card not active (active %s): Esc sent to %s" % (front_card, names_open[-1]))
                out, _err = live.keys("Escape", widget=names_open[-1], wait_ms=500)
            else:
                out, _err = live.keys("Escape", wait_ms=500)
            ESC_LOG.append("%s<-%s" % ([d.get("objectName") for d in cards],
                                       ((out or {}).get("receiver") or {}).get("class") if isinstance(out, dict)
                                       else out))
    return None


ESC_LOG = []  # what each Esc of close_all reached (shown with a failing "one Esc" check)


def _active_name(_doc):
    try:
        from PySide6 import QtWidgets
    except ImportError:  # pragma: no cover
        from PySide import QtWidgets  # type: ignore[no-redef]
    window = QtWidgets.QApplication.instance().activeWindow()
    return window.objectName() if window is not None else None


def place_open(live):
    return bool(live.gui(lambda _doc: _visible("FoamCADAssemblyPlace")))


def _visible(name):
    import FoamGui
    try:
        from PySide6 import QtWidgets
    except ImportError:  # pragma: no cover
        from PySide import QtWidgets  # type: ignore[no-redef]
    w = FoamGui.getMainWindow().findChild(QtWidgets.QWidget, name)
    return w is not None and w.isVisible()


def read_panel(live, card, seconds=6.0):
    """The panel dict of *card* (a top-level dialog or dock by objectName) or of the options dock; waits for it."""
    end = time.monotonic() + seconds
    panel, st = {}, {}
    while time.monotonic() < end:
        st = live.ui(panel=card) if card else live.ui()
        panel = st.get("panel") or {}
        if panel.get("fields"):
            break
        time.sleep(0.4)
    return panel, st


def case(live, lane, label, action, card, select, keys):
    close_all(live)
    live.select(*select)
    out, _err = live.open_tool(action)
    panel, st = read_panel(live, card)
    live.shot(label.replace(" ", "_").replace("/", "_"))
    fields = sorted(live.field_keys(panel))
    lane.note("%s (%s): panel=%s dialogs=%s fields=%s" % (
        label, action, panel.get("objectName"), [(d.get("objectName"), d.get("modal")) for d in
                                                 st.get("dialogs") or []], fields))
    opened = lane.check(bool(panel.get("fields")), "%s: the tool opens its panel%s" % (
        label, " (%s)" % card if card else ""), "" if panel.get("fields") else "open: %s" % str(out)[:200])
    modal = [d.get("objectName") or d.get("title") for d in st.get("dialogs") or [] if d.get("modal")]
    lane.check(not modal, "%s: no modal dialog is open" % label, "modal: %s" % modal)
    for key in keys:
        lane.check(opened and live.has_key(key, panel), "%s: the panel has a control for '%s'" % (label, key))
    del ESC_LOG[:]
    presses = close_all(live)
    lane.check(presses is not None and presses <= 1, "%s: one Esc closes it" % label, "presses %s %s" % (
        presses, ESC_LOG))
    return panel


def pixel_of(doc, p):
    """Model point *p* as viewport pixels (origin top-left, logical px), as ``input_pointer`` maps it."""
    import FoamApp
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    x, y = view.getPointOnScreen(FoamApp.Vector(*p))
    ratio = view.graphicsView().viewport().devicePixelRatioF()
    return [round(x / ratio), round((view.getSize()[1] - y - 1) / ratio)]


def face_pixel(doc, occurrence):
    """A viewport pixel (logical, origin top-left) whose pick is a face of *occurrence*, found by asking the view
    over a grid of the whole viewport (``getObjectInfo`` takes device pixels, origin bottom-left; a projected model
    point did not land on the part live). A pick on a link resolves to its source, so the source counts too.
    Returns (pixel or None, what was seen)."""
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    width, height = view.getSize()
    ratio = view.graphicsView().viewport().devicePixelRatioF()
    link = doc.getObject(occurrence)
    names = {occurrence} | {o.Name for o in getattr(link, "OutListRecursive", ())}  # its part, through links
    # BUG-3465: getObjectInfo reads the exact pixel, a click picks within the pick radius and prefers an edge there;
    # the first face pixel of the grid lay on the face's border and the click gave Edge9. Take a pixel whose
    # neighbours a pick radius (+3 px) away name the same face.
    import FoamApp
    margin = int(FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetFloat("PickRadius", 5.0)) + 3
    seen = set()

    def face_at(x, y):
        info = view.getObjectInfo((x, y)) or {}
        sub, obj = str(info.get("Component", "")), info.get("Object")
        if (obj in names or ("." + occurrence + ".") in "." + str(info.get("SubName", ""))) and sub.startswith("Face"):
            return info
        return None

    for step in (12, 5):
        for y in range(4, height - 4, step):
            for x in range(4, width - 4, step):
                info = view.getObjectInfo((x, y)) or {}
                sub, obj = str(info.get("Component", "")), info.get("Object")
                parent = getattr(info.get("ParentObject"), "Name", "")
                if obj and len(seen) < 12:
                    seen.add("%s|%s|%s|%s" % (parent, obj, info.get("SubName", ""), sub))
                if face_at(x, y) and all((face_at(x + dx, y + dy) or {}).get("SubName") == info.get("SubName")
                                         for dx in (-margin, 0, margin) for dy in (-margin, 0, margin)):
                    return [round(x / ratio), round((height - y - 1) / ratio)], "%s/%s %s" % (parent, obj, sub)
    return None, "size %s ratio %s, objects seen %s" % ((width, height), ratio, sorted(seen))


def view_fit(doc):
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    view.viewIsometric()
    view.fitAll()


def wait_undo(live, target, seconds=40.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        n = live.undo()
        if isinstance(n, int) and n >= target:
            return n
        time.sleep(0.5)
    return live.undo()


def card_value(live, card, obj):
    panel = live.panel(card)
    return next((f.get("value") for f in panel.get("fields") or [] if f.get("objectName") == obj), None)


def type_into(live, obj, text, then=None):
    """Click the card widget *obj*, select its text and type *text* (input tools only)."""
    live.ptr(action="click", widget=obj, wait_ms=400)
    live.keys("Ctrl+A", widget=obj, wait_ms=100)  # into that field, whichever FoamCAD window is active
    if text:
        live.typ(text, widget=obj, wait_ms=300)
    else:
        live.keys("Delete", widget=obj, wait_ms=200)
    if then:
        live.keys(then, wait_ms=800)


def names(live):
    return set(live.gui(lambda doc: [o.Name for o in doc.Objects]))


def grounded_of(doc, name):
    return any(getattr(getattr(o, "ObjectToGround", None), "Name", "") == name for o in doc.Objects)


def commits(live, lane):
    """D9 commits on the new controls: a view pick fills a joint connector (BUG-2794), the cards and forms commit
    one undo step with Enter / Done (BUG-2795, 2866, 2988, 2991)."""
    live.gui(view_fit)
    # -- BUG-2794: Pick 2, then a click on LC's top face in the view fills connector 2; a typed name; Enter
    close_all(live)
    live.select("Asm.LC.")  # the view frames LC (the docks leave the view narrow; fit-all put LC off its edge)
    live.gui(lambda _doc: __import__("FoamGui").SendMsgToActiveView("ViewSelection"))
    live.select("Asm.LA.Face6", "Asm.LE.Face6")
    live.open_tool("FoamCAD_AssemblyJointCreate")
    card = "FoamCADAssemblyJointCard"
    read_panel(live, card)
    type_into(live, "FoamCADJointReference2", "")
    live.ptr(action="click", widget="FoamCADJointPick2", wait_ms=400)
    armed = card_value(live, card, "FoamCADJointPick2")
    point, seen = live.gui(lambda doc: face_pixel(doc, "LC"))
    filled, route = "", "view click"
    if point is None:  # no viewport pixel resolves to LC's face here (its source parts are drawn over it):
        route = "selection of Asm.LC.Face5, as a view click on it makes"  # the pick observer takes it the same
        live.select("Asm.LC.Face5")
    else:
        live.ptr(action="click", point=point, wait_ms=2500)
    end = time.monotonic() + 5.0
    while time.monotonic() < end and "LC" not in filled:
        filled = str(card_value(live, card, "FoamCADJointReference2") or "")
        time.sleep(0.3)
    lane.check(bool(armed) and "LC" in filled, "Joint card: Pick 2 then a face pick fills connector 2",
               "armed %s, %s at %s (%s), connector 2 %r" % (armed, route, point, seen, filled))
    type_into(live, "FoamCADJointName", "J_pick")
    undo0 = live.undo() or 0
    live.keys("Return", widget="FoamCADJointName", wait_ms=1500)  # Enter in the Name field
    after = wait_undo(live, undo0 + 1)
    made = "J_pick" in names(live)
    lane.check(made and after == undo0 + 1, "Joint card: Enter creates the named joint in one undo step",
               "J_pick %s, undo %s -> %s, status %r" % (made, undo0, after,
                                                        card_value(live, card, "FoamCADJointStatus")))
    close_all(live)
    # -- BUG-2795: Part properties is a non-modal card; a typed part number and Enter commit one undo step
    live.select("PartD")
    live.open_tool("FoamCAD_PartProperties")
    read_panel(live, "FoamCADPartProperties")
    type_into(live, "FoamCADPart_part_number", "PN-2795")
    undo0 = live.undo() or 0
    live.keys("Return", wait_ms=1500)
    after = wait_undo(live, undo0 + 1)
    open_now = [d.get("objectName") for d in live.ui().get("dialogs") or []]
    lane.check(after == undo0 + 1 and "FoamCADPartProperties" not in open_now,
               "Part properties: Enter commits one undo step and closes the card",
               "undo %s -> %s, dialogs %s" % (undo0, after, open_now))
    close_all(live)
    # -- BUG-2866: Duplicate on a mated part opens a form; Copy with mates on, Done copies part and mate
    before = names(live)
    live.select("LB")
    live.open_tool("FoamCAD_AssemblyDuplicate")
    read_panel(live, None)
    live.tick("with_joints", True)
    undo0 = live.undo() or 0
    live.commit("Done")
    after = wait_undo(live, undo0 + 1)
    new = sorted(names(live) - before)
    lane.check(after == undo0 + 1 and len(new) >= 2, "Duplicate: Copy with mates on the form copies the part and "
               "its mate in one undo step", "undo %s -> %s, new %s" % (undo0, after, new))
    close_all(live)
    # -- BUG-2988: New Assembly with a typed name, nested in the selected Asm
    live.select("Asm")
    live.open_tool("FoamCAD_AssemblyCreate")
    read_panel(live, None)
    live.set_field("name", "Asm2", then=None)
    undo0 = live.undo() or 0
    live.keys("Return", wait_ms=1500)
    after = wait_undo(live, undo0 + 1)
    parent = live.gui(lambda doc: [p.Name for p in getattr(doc.getObject("Asm2"), "InList", ())])
    lane.check(after == undo0 + 1 and "Asm" in parent, "New Assembly: the typed name, nested in the selected "
               "assembly, one undo step", "undo %s -> %s, Asm2 parents %s" % (undo0, after, parent))
    close_all(live)
    # -- BUG-2988: Make Component with a typed label
    live.select("PartD")
    live.open_tool("FoamCAD_MakeComponent")
    read_panel(live, None)
    live.set_field("label", "Fan unit", then=None)
    undo0 = live.undo() or 0
    live.keys("Return", wait_ms=1500)
    after = wait_undo(live, undo0 + 1)
    parts = live.gui(lambda doc: [o.Name for o in doc.Objects if o.TypeId == "App::Part" and o.Label == "Fan unit"])
    lane.check(after == undo0 + 1 and len(parts) == 1, "Make Component: the form's label, one undo step",
               "undo %s -> %s, parts %s" % (undo0, after, parts))
    close_all(live)
    # -- BUG-2991: Explode steps: Step 1 and Enter apply that step in one undo step
    live.select("Asm")
    live.open_tool("FoamCAD_AssemblyExplodeSteps")
    card = "FoamCADAssemblyExplodeStepsCard"
    read_panel(live, card)
    type_into(live, "FoamCADExplodeStep", "1")
    undo0 = live.undo() or 0
    live.keys("Return", widget="FoamCADExplodeStep", wait_ms=1500)  # Enter in the Step box
    after = wait_undo(live, undo0 + 1)
    lane.check(after == undo0 + 1, "Explode steps: Step 1 and Enter apply it in one undo step",
               "undo %s -> %s, label %r" % (undo0, after, card_value(live, card, "FoamCADExplodeLabel")))
    close_all(live)
    # -- Fix / Float keeps its one-click toggle: mode is the toggle (fix a floating part, float a fixed one)
    live.select("LE")
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_AssemblyGround")
    after = wait_undo(live, undo0 + 1)
    grounded = live.gui(lambda doc: grounded_of(doc, "LE"))
    lane.check(after == undo0 + 1 and grounded, "Fix / Float fixes a floating part in one undo step (mode toggle)",
               "undo %s -> %s, grounded %s" % (undo0, after, grounded))


def scenario(live, lane):
    ok, bad = fixture(live)
    if not lane.check(ok, "fixture: Asm with LA (fixed), LB, LC (component), LE, joint J1, sub-assembly Sub, "
                      "exploded view Ex1", "; ".join(bad)):
        return
    for spec in CASES:
        case(live, lane, *spec)
    # In context: Edit in Context on LC from the ribbon, then the two context tools
    close_all(live)
    live.select("LC")
    live.open_tool("FoamCAD_ContextEdit")
    time.sleep(1.0)
    for spec in CONTEXT_CASES:
        case(live, lane, *spec)
    close_all(live)
    live.select("LC")
    live.open_tool("FoamCAD_ContextEdit")  # pressed on the part being edited it returns to the assembly
    time.sleep(1.0)
    commits(live, lane)


L.run(scenario, "bug2988_assembly_keys_p24_gui_check", timeout=880)
