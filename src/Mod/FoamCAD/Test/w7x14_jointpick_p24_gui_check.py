# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X14 live check: the Joint card's Pick 2 takes a view click on a face (BUG-3465).

bug2988_assembly_keys_p24_gui_check clicked the first grid pixel whose getObjectInfo named a face of LC; the click
there gave connector 2 'PartC.Edge9' (W7-X12 e-bug2988). This check records, for the same fixture and sequence,
what the view reports around the pixel the old harness chose and what the click selects, then clicks a pixel deep
inside the face (every pixel within the pick radius names the same face) and checks the connector is filled with
LC's face, and Enter creates the joint in one undo step.

Run: python Distribution/gui_slot.py <lane> --runtime p24-x14 --script Test/w7x14_jointpick_p24_gui_check.py --json <out>
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p24_live as L  # noqa: E402

CARD = "FoamCADAssemblyJointCard"


def text(v, n=600):
    return json.dumps(v, ensure_ascii=False, default=str)[:n]


def fixture(live, lane):
    mm = live.mm
    ok = True
    for name, z in (("PartA", 10), ("PartB", 10), ("PartC", 5), ("PartE", 6)):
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
             ("CAD.ASSEMBLY.GROUND", dict(assembly="Asm", target="LA", mode="fix"))]
    bad = [(op, str(r)[:200]) for op, p in steps for good, r in [live.ex(op, **p)] if not good]
    lane.check(ok and not bad, "fixture: Asm with LA (fixed), LB, LC (component of PartC), LE", bad)


def info_at(doc, device):
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    info = view.getObjectInfo(tuple(device)) or {}
    return "%s/%s/%s/%s" % (getattr(info.get("ParentObject"), "Name", ""), info.get("Object", ""),
                            info.get("SubName", ""), info.get("Component", ""))


def pick_radius(_doc):
    import FoamApp
    return FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetFloat("PickRadius", 5.0)


def face_pixels(doc, occurrence, margin):
    """(first, deep): the first grid pixel (device, origin bottom-left) whose pick is a face of *occurrence* (what
    bug2988 clicked), and the first one whose every neighbour within *margin* device px names that same face."""
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    width, height = view.getSize()
    link = doc.getObject(occurrence)
    names = {occurrence} | {o.Name for o in getattr(link, "OutListRecursive", ())}

    def hit(x, y):
        info = view.getObjectInfo((x, y)) or {}
        sub, obj = str(info.get("Component", "")), info.get("Object")
        if (obj in names or ("." + occurrence + ".") in "." + str(info.get("SubName", ""))) \
                and sub.startswith("Face"):
            return "%s|%s" % (info.get("SubName", ""), sub)
        return None

    first = deep = None
    for step in (12, 5):
        for y in range(4, height - 4, step):
            for x in range(4, width - 4, step):
                got = hit(x, y)
                if not got:
                    continue
                first = first or (x, y)
                ring = [(x + dx, y + dy) for dx in (-margin, 0, margin) for dy in (-margin, 0, margin)]
                if all(hit(px, py) == got for px, py in ring):
                    return first, (x, y)
    return first, deep


def logical(doc, device):
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    ratio = view.graphicsView().viewport().devicePixelRatioF()
    return [round(device[0] / ratio), round((view.getSize()[1] - device[1] - 1) / ratio)]


def selection(_doc):
    import FoamGui
    return [(s.Object.Name, list(s.SubElementNames)) for s in FoamGui.Selection.getSelectionEx("", 0)]


def connector(live):
    panel = live.panel(CARD)
    return next((f.get("value") for f in panel.get("fields") or [] if f.get("objectName") == "FoamCADJointReference2"),
                None)


def close_all(live):
    for _ in range(5):
        if not any(str(d.get("objectName", "")).startswith("FoamCAD") for d in live.ui().get("dialogs") or []):
            return
        live.keys("Escape", wait_ms=500)


def open_card(live):
    close_all(live)
    live.select("Asm.LC.")
    live.gui(lambda _doc: __import__("FoamGui").SendMsgToActiveView("ViewSelection"))
    time.sleep(1.0)  # the camera animates to the selection; pixels read before it settles move (pick-run1)
    live.select("Asm.LA.Face6", "Asm.LE.Face6")
    live.open_tool("FoamCAD_AssemblyJointCreate")
    end = time.monotonic() + 6
    while time.monotonic() < end and not live.panel(CARD).get("fields"):
        time.sleep(0.4)
    live.ptr(action="click", widget="FoamCADJointReference2", wait_ms=300)
    live.keys("Ctrl+A", widget="FoamCADJointReference2", wait_ms=100)
    live.keys("Delete", widget="FoamCADJointReference2", wait_ms=200)
    live.ptr(action="click", widget="FoamCADJointPick2", wait_ms=400)


def click_and_read(live, point):
    live.ptr(action="click", point=point, wait_ms=2500)
    end, filled = time.monotonic() + 5.0, ""
    while time.monotonic() < end and "LC" not in filled:
        filled = str(connector(live) or "")
        time.sleep(0.3)
    return filled, live.gui(selection)


def pick(live, lane, label):
    """One Pick 2 + view click round on LC: what the old harness pixel gives, then a deep face pixel."""
    live.gui(lambda doc: (lambda v: (v.viewIsometric(), v.fitAll()))(
        __import__("FoamGui").getDocument(doc.Name).activeView()))
    open_card(live)
    radius = live.gui(pick_radius)
    margin = int(radius) + 3
    first, deep = live.gui(lambda doc: face_pixels(doc, "LC", margin))
    if first is not None:
        ring = live.gui(lambda doc: {"%+d,%+d" % (dx, dy): info_at(doc, (first[0] + dx, first[1] + dy))
                                     for dx in (-margin, 0, margin) for dy in (-margin, 0, margin)})
        point = live.gui(lambda doc: logical(doc, first))
        filled, sel = click_and_read(live, point)
        lane.note("%s: old harness pixel device %s / logical %s (pick radius %s px); view around it %s; click gave "
                  "connector 2 %r, selection %s" % (label, first, point, radius, text(ring, 900), filled, sel))
        close_all(live)
        open_card(live)
        first, deep = live.gui(lambda doc: face_pixels(doc, "LC", margin))  # the view re-framed: read it again
    if deep is None:
        lane.check(False, "%s: a pixel deep inside a face of LC exists" % label, "first %s" % (first,))
        return
    point = live.gui(lambda doc: logical(doc, deep))
    seen = live.gui(lambda doc: info_at(doc, deep))
    filled, sel = click_and_read(live, point)
    live.shot("3465_%s" % label)
    lane.check("LC" in filled and ".Face" in filled,
               "BUG-3465 %s: Pick 2, then a view click inside LC's face fills connector 2 with that face" % label,
               "device %s logical %s (%s), connector 2 %r, selection %s" % (deep, point, seen, filled, sel))
    live.ptr(action="click", widget="FoamCADJointName", wait_ms=300)
    live.typ("J_" + label, widget="FoamCADJointName", wait_ms=300)
    undo0 = live.undo() or 0
    live.keys("Return", widget="FoamCADJointName", wait_ms=1500)
    end = time.monotonic() + 30
    while time.monotonic() < end and (live.undo() or 0) < undo0 + 1:
        time.sleep(0.5)
    made = live.gui(lambda doc: doc.getObject("J_" + label) is not None)
    lane.check(made and (live.undo() or 0) == undo0 + 1,
               "BUG-3465 %s: Enter creates the joint on the picked face in one undo step" % label,
               "made %s, undo %s -> %s" % (made, undo0, live.undo()))
    close_all(live)


def scenario(live, lane):
    fixture(live, lane)
    pick(live, lane, "plain")
    live.gui(lambda doc: doc.undo())  # two faces of LC on one face of LA contradict each other, refused since BUG-4991
    # bug2988 runs its commits after Edit in Context on LC and a second press that returns to the assembly
    live.select("LC")
    live.open_tool("FoamCAD_ContextEdit")
    time.sleep(1.0)
    close_all(live)
    live.select("LC")
    live.open_tool("FoamCAD_ContextEdit")
    time.sleep(1.0)
    pick(live, lane, "after_context")
    lane.note("input retries: %s" % (getattr(live, "retries", [])[:10],))


L.run(scenario, "w7x14_jointpick", timeout=900)
