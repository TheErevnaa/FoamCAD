# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 2, lane 2-E live check: the lane's Assembly and Drawing rows through the GUI.

Every tool is opened from its ribbon button with the MCP input tools; fields are typed, cards clicked and Done / OK
pressed through input_pointer / input_keys. Each commit is replayed over MCP in a fresh document with the same
fixture and compared with ``harness/route_diff``.

- BUG-2752 Apply Mate References: every MATEREF.APPLY key on the panel; an invalid name is refused with its reason;
  Tab only accepts; Done commits one undo step and seats LB on LA; Esc closes in one press with no undo step.
- BUG-2802 Note on the selected sheet, BUG-2989 Datum on the selected view, BUG-2987 Crop on the selected view:
  the panel opens on the selection and Done commits one undo step.
- BUG-2803 Broken View, then Auto Dimension and Hatch with the sheet open: one undo step each and no
  "TopoDS::Edge" exception in the Report view.
- BUG-2985 Occurrence configuration: a configuration added with PARAM.CONFIG.ADD is listed and applies.
- BUG-2995 Motion: the card's default driver is 90*time and its Name names the motion object.
- BUG-2994 Context Reference: a pick on the source part (not its occurrence) gives a notice and changes nothing.

Run: python Distribution/gui_slot.py <token> --runtime <letter> --script Test/p24_w2e_lane_gui_check.py --json ...
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["P24_W1C_IMPORT_ONLY"] = "1"  # test-hygiene-ok: only selects the import-only mode of the W1-C module
import p24_live  # noqa: E402
import p24_w1c_surface_gui_check as W1C  # noqa: E402
from p24_live import on_gui  # noqa: E402
from harness import route_diff  # noqa: E402
import FoamApp as App  # noqa: E402

RECORDER = W1C.RECORDER


def Q(v, unit="mm"):
    from foamcad.facade import Quantity
    return Quantity(float(v), unit)


def box(name, h=10):
    return ("CAD.PRIMITIVE.CREATE", dict(kind="box", name=name, length=Q(10), width=Q(10), height=Q(h)))


ASM_MR = [box("PartA"), box("PartB"),
          ("CAD.ASSEMBLY.MATEREF.SET", dict(part="PartA", name="seat", element="Face6", mate_type="Coincident")),
          ("CAD.ASSEMBLY.MATEREF.SET", dict(part="PartB", name="seat", element="Face5", mate_type="Coincident")),
          ("CAD.ASSEMBLY.CREATE", dict(name="AsmM")),
          ("CAD.ASSEMBLY.INSERT", dict(assembly="AsmM", source="PartA", name="LA")),
          ("CAD.ASSEMBLY.GROUND", dict(assembly="AsmM", target="LA")),
          ("CAD.ASSEMBLY.INSERT", dict(assembly="AsmM", source="PartB", name="LB",
                                       position=[Q(30), Q(30), Q(30)]))]
DRW = [box("PartC", 20), ("DRAWING.NEW_SHEET", dict(name="S1")),
       ("DRAWING.VIEW.BASE", dict(sheet="S1", source=["PartC"], direction="front", scale=5.0, name="VB"))]
ASM_CFG = [box("PartA"), box("PartB"),
           ("PARAM.REGISTER", dict(name="width", value=10, dimension="length")),
           ("PARAM.CONFIG.ADD", dict(name="Mcp2", properties={"part_number": "Z"})),
           ("CAD.ASSEMBLY.CREATE", dict(name="Asm")),
           ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartA", name="LA")),
           ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartB", name="LB", position=[Q(30), Q(0), Q(0)])),
           ("CAD.ASSEMBLY.GROUND", dict(assembly="Asm", target="LA"))]
ASM_REV = [box("PartA"), ("CAD.PRIMITIVE.CREATE", dict(kind="cylinder", name="PartD", radius=Q(3), height=Q(10))),
           ("CAD.ASSEMBLY.CREATE", dict(name="Asm")),
           ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartA", name="LA")),
           ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartD", name="LD", position=[Q(-20), Q(0), Q(0)])),
           ("CAD.ASSEMBLY.GROUND", dict(assembly="Asm", target="LA")),
           ("CAD.ASSEMBLY.JOINT.CREATE", dict(assembly="Asm", joint_type="Revolute", name="R",
                                              reference1="Asm.LA.Face6", reference2="Asm.LD.Face2"))]


# Edit in Context needs the host to link a component (App::Part); PartD stays a loose source part.
ASM_CTX = [box("PartA"), ("CAD.PRIMITIVE.CREATE", dict(kind="cylinder", name="PartD", radius=Q(3), height=Q(10))),
           ("CAD.COMPONENT.CREATE", dict(label="CompA", name="CompA", objects=["PartA"])),
           ("CAD.ASSEMBLY.CREATE", dict(name="Asm")),
           ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="CompA", name="LA")),
           ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartD", name="LD", position=[Q(-20), Q(0), Q(0)])),
           ("CAD.ASSEMBLY.GROUND", dict(assembly="Asm", target="LA"))]

# BUG-2798: PartA carries part number P-001; LA is made lightweight (it then links a bounding-box stand-in).
ASM_LW = [box("PartA"), box("PartB"),
          ("CAD.PART.METADATA.SET", dict(objects=["PartA"], part_number="P-001")),
          ("CAD.ASSEMBLY.CREATE", dict(name="Asm")),
          ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartA", name="LA")),
          ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartB", name="LB", position=[Q(30), Q(0), Q(0)])),
          ("CAD.ASSEMBLY.GROUND", dict(assembly="Asm", target="LA")),
          ("CAD.ASSEMBLY.LIGHTWEIGHT", dict(assembly="Asm", targets=["LA"]))]

class Run(W1C.Run):
    def fresh_ops(self, tag, steps):
        self.fresh(tag, [])
        self.live.made = dict(self.live.made, document=self.doc)
        for op, params in steps:
            ok, v = self.live.ex(op, **params)
            if not ok:
                raise RuntimeError("fixture %s: %s" % (op, json.dumps(v, default=str)[:300]))
        on_gui(lambda: App.getDocument(self.doc).recompute())
        self.steps = steps

    def capture(self):
        gui_doc = self.doc
        return on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))

    def route_ops(self, label, commits, gui_cap=None):
        if not commits:
            self.lane.check(False, "%s: GUI vs MCP (no commit recorded)" % label)
            return
        steps = self.steps
        gui_cap = gui_cap or self.capture()
        self.esc_presses()
        self.close_cards()
        self.fresh_ops("R", steps)
        from foamcad.agent.codec import encode
        params = {k: W1C.unplain(v) for k, v in commits[-1]["params"].items()}
        rev = self.c.tool("session_status")[0]["revision"]
        value, err = self.c.tool("session_execute", operation_id=commits[-1]["command_id"], expected_revision=rev,
                                 params=encode(params))
        ok = not err and value.get("ok", True) is not False and value.get("succeeded", True) is not False
        mcp_doc = self.doc
        mcp_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(mcp_doc), gui=True))
        result = route_diff.compare(gui_cap, mcp_cap)
        summary = route_diff.summary(result)
        self.lane.check(ok and summary.endswith("PASS"), "%s: GUI and MCP give the same objects (route_diff)" % label,
                        summary if ok else json.dumps(value, default=str)[:300])
        self.rows.append({"case": label + " route_diff", "summary": summary, "diff": result})

    # ---- cards (QDialogs) and the Report view
    @staticmethod
    def widget(name):
        def find():
            from PySide6 import QtWidgets
            for top in _qt_live.top_level_widgets():
                if top.objectName() == name and top.isVisible():
                    return top
                w = top.findChild(QtWidgets.QWidget, name)
                if w is not None and w.isVisible():
                    return w
            return None
        return find

    def read(self, name, what):
        find = self.widget(name)

        def get():
            w = find()
            if w is None:
                return None
            if what == "text":
                return w.currentText() if hasattr(w, "currentText") else w.text()
            if what == "items":
                return [w.itemText(i) for i in range(w.count())]
            if what == "table":
                return [[(w.item(r, c).text() if w.item(r, c) else "") for c in range(w.columnCount())]
                        for r in range(w.rowCount())]
            return True
        return on_gui(get)

    def wait_widget(self, name, seconds=10.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.read(name, "exists"):
                return True
            time.sleep(0.3)
        return False

    def close_cards(self):
        def close():
            from PySide6 import QtWidgets
            n = 0
            for top in _qt_live.top_level_widgets():
                if isinstance(top, QtWidgets.QDialog) and top.isVisible() and top.objectName().startswith("FoamCAD"):
                    top.reject()
                    n += 1
            return n
        return on_gui(close)

    def type_into(self, name, text):
        self.live.ptr(action="click", widget=name, wait_ms=300)
        self.live.keys("Ctrl+A", wait_ms=100)
        self.live.typ(text, wait_ms=300)
        return self.read(name, "text")

    @staticmethod
    def report():
        def read():
            import FoamGui
            from PySide6 import QtWidgets
            w = FoamGui.getMainWindow().findChild(QtWidgets.QTextEdit, "Report view")
            return w.toPlainText() if w is not None else ""
        return on_gui(read)

    def field_value(self, key):
        return (self.live.field(key) or {}).get("value")

    def open_panel(self, action):
        """Open an options-dock tool; a ribbon click that opened no panel was not delivered and is retried."""
        self.open_tool(action)
        for attempt in range(3):
            if self.live.panel().get("objectName") == "FoamCADOptions":
                return True
            print("[INFO] %s: no options panel after the ribbon click (attempt %d); clicking again"
                  % (action, attempt + 1), flush=True)
            self.live.open_tool(action)
            time.sleep(0.8)
        return self.live.panel().get("objectName") == "FoamCADOptions"

    def done(self, label):
        """Done on the options dock: one undo step. Returns the commits recorded."""
        before = self.state()
        mark = RECORDER.mark()
        self.live.commit("Done")
        after = self.wait_undo(before["undo"])
        delta = after["undo"] - before["undo"]
        self.lane.check(delta == 1, "%s: Done commits exactly one undo step" % label,
                        "undo %d -> %d, status %r" % (before["undo"], after["undo"], after["status"]))
        self.rows.append({"case": label, "undo_delta": delta, "status": after["status"],
                          "new": [o for o in after["objects"] if o not in before["objects"]]})
        return RECORDER.commits(mark), after


# ------------------------------------------------------------------------------------------------- cases

def materef_case(run, lane):  # BUG-2752
    live = run.live
    run.fresh_ops("M", ASM_MR)
    live.select("AsmM.LB.")
    run.open_panel("FoamCAD_MateReferenceApply")
    panel = live.panel()
    for key in ("targets", "others", "names", "all_matches"):
        lane.check(live.has_key(key, panel), "Apply Mate References: the panel has a control for '%s'" % key)
    lane.check("LB" in str(run.field_value("targets")), "Apply Mate References: the selected occurrence is the target",
               str(run.field_value("targets")))
    undo0 = run.state()["undo"]
    live.set_field("names", "a.b", then="Tab")
    st = run.state()
    lane.check(st["undo"] == undo0 and st["open"], "Apply Mate References: Tab only accepts the value (no commit)",
               "undo %d -> %d" % (undo0, st["undo"]))
    live.commit("Done")
    time.sleep(1.5)
    st = run.state()
    lane.check(st["undo"] == undo0 and st["open"] and "no '.'" in str(st["status"]),
               "Apply Mate References: an invalid name is refused with the reason beside the panel",
               "undo %d -> %d, status %r" % (undo0, st["undo"], st["status"]))
    live.set_field("names", "seat", then="Tab")
    commits, _after = run.done("Apply Mate References")

    def seat():
        doc = App.getDocument(run.doc)
        return doc.getObject("LB").Shape.BoundBox.ZMin, doc.getObject("LA").Shape.BoundBox.ZMax
    lb, la = on_gui(seat)
    lane.check(abs(lb - la) < 1e-3, "Apply Mate References: LB is seated on LA's top face", "%s vs %s" % (lb, la))
    run.route_ops("Apply Mate References", commits)
    # Esc: one press, nothing committed
    run.fresh_ops("ME", ASM_MR)
    live.select("AsmM.LB.")
    run.open_panel("FoamCAD_MateReferenceApply")
    st = run.state()
    presses = run.esc_presses()
    lane.check(presses == 1 and run.state()["undo"] == st["undo"],
               "Apply Mate References: Esc closes in one press with no undo step", "presses %s" % presses)


def drawing_case(run, lane, label, action, select, key, want, typed=None):  # BUG-2802 / 2989 / 2987
    live = run.live
    run.fresh_ops(label[:2].upper(), DRW)
    live.select(select)
    run.open_panel(action)
    value = run.field_value(key)
    lane.check(want in str(value), "%s: the panel opens on the selected %s" % (label, select), "%s=%r" % (key, value))
    for k, text in (typed or {}).items():
        live.set_field(k, text, then="Tab")
    commits, after = run.done(label)
    run.route_ops(label, commits)


def broken_case(run, lane):  # BUG-2803
    live = run.live
    run.fresh_ops("B", DRW)

    def open_sheet():
        import FoamGui
        FoamGui.getDocument(run.doc).getObject("S1").doubleClicked()
    on_gui(open_sheet)
    time.sleep(1.5)
    commits_broken = cap_broken = None
    for label, action, typed in (("Broken View", "FoamCAD_DrawingBroken", {"start": "3", "end": "7"}),
                                 ("Auto Dimension", "FoamCAD_DrawingAutoDimension", {}),
                                 ("Hatch", "FoamCAD_DrawingHatch", {})):
        live.select("VB")
        run.open_panel(action)
        for k, text in typed.items():
            live.set_field(k, text, then="Tab")
        mark = len(run.report())
        commits, _after = run.done(label)
        time.sleep(1.5)
        if commits_broken is None:  # route_diff compares the Broken commit alone, before Auto and Hatch
            commits_broken, cap_broken = commits, run.capture()
        text = run.report()[mark:]
        lane.check("TopoDS::Edge" not in text, "%s: no TopoDS::Edge exception in the Report view after the commit"
                   % label, text.replace("\n", " | ")[-300:])
        live.shot(label.replace(" ", "_") + "-sheet")
        run.esc_presses()
    run.route_ops("Broken View", commits_broken, cap_broken)


def choose_config(run, lane, label):
    """Pick *label* in the occurrence configuration box: a click opens its list, a click on the entry picks it.

    BUG-3245: another window taking the activation closes the list just opened; the entry click then finds none
    open and the box keeps "The part as it is". The list is opened again, up to four times."""
    live = run.live
    for _attempt in range(4):
        if run.read("FoamCADOccConfigChoice", "text") == label:
            return True
        live.ptr(action="click", widget="FoamCADOccConfigChoice", wait_ms=400)
        v, err = live.ptr(action="click", item=label, wait_ms=600)
        if err:
            lane.note("Occurrence configuration: entry %s not clicked (%s); opening the list again"
                      % (label, (v or {}).get("message", v) if isinstance(v, dict) else v))
            time.sleep(0.3)
    return run.read("FoamCADOccConfigChoice", "text") == label


def occconfig_case(run, lane):  # BUG-2985
    live = run.live
    run.fresh_ops("O", ASM_CFG)
    live.select("Asm.LB.")
    run.open_tool("FoamCAD_AssemblyOccurrenceConfig")
    lane.check(run.wait_widget("FoamCADOccConfigTable"), "Occurrence configuration: the card opens")
    live.ptr(action="click", widget="FoamCADOccConfigTable", item="LB", wait_ms=500)
    items = run.read("FoamCADOccConfigChoice", "items") or []
    lane.check("Mcp2" in items, "Occurrence configuration: the card lists Mcp2", str(items))
    choose_config(run, lane, "Mcp2")
    lane.check(run.read("FoamCADOccConfigChoice", "text") == "Mcp2", "Occurrence configuration: Mcp2 is chosen",
               str(run.read("FoamCADOccConfigChoice", "text")))
    before = run.state()
    mark = RECORDER.mark()
    live.ptr(action="click", widget="FoamCADCardOk", wait_ms=1500)
    after = run.wait_undo(before["undo"], 20.0)
    status = run.read("FoamCADOccConfigStatus", "text")
    lane.check(after["undo"] - before["undo"] == 1 and "Mcp2" in str(status),
               "Occurrence configuration: Apply pins Mcp2 on LB in one undo step",
               "undo %d -> %d, status %r" % (before["undo"], after["undo"], status))
    commits = RECORDER.commits(mark)
    run.close_cards()
    run.route_ops("Occurrence configuration", commits)


def motion_case(run, lane):  # BUG-2995
    live = run.live
    run.fresh_ops("V", ASM_REV)
    live.select("Asm")
    run.open_tool("FoamCAD_AssemblyMotion")
    lane.check(run.wait_widget("FoamCADMotionFormula"), "Motion: the card opens")
    formula = run.read("FoamCADMotionFormula", "text")
    lane.check(formula == "90*time", "Motion: the card's default driver is 90*time (the operation's)", repr(formula))
    shown = run.type_into("FoamCADMotionName", "Spin")
    lane.check(shown == "Spin", "Motion: the Name field takes typed text", repr(shown))
    before = run.state()
    mark = RECORDER.mark()
    live.ptr(action="click", widget="FoamCADMotionRun", wait_ms=1500)
    run.wait_undo(before["undo"], 20.0)
    time.sleep(2.0)

    def labels():
        return [o.Label for o in App.getDocument(run.doc).Objects]
    lane.check("Spin" in on_gui(labels), "Motion: the motion object is named from the card", str(on_gui(labels))[:300])
    commits = [c for c in RECORDER.commits(mark) if c["command_id"] == "CAD.ASSEMBLY.MOTION.CREATE"]
    run.close_cards()
    run.route_ops("Motion", commits)


def context_case(run, lane):  # BUG-2994
    live = run.live
    run.fresh_ops("C", ASM_CTX)
    run.esc_presses()  # run.open_tool's Esc presses would clear the occurrence selection Edit in Context needs
    live.select("Asm.LA.")
    live.open_tool("FoamCAD_ContextEdit")
    time.sleep(1.5)
    def context_active():
        from Gui import context_edit
        return context_edit.active() is not None
    lane.check(bool(on_gui(context_active)),
               "Edit in Context starts on the selected occurrence LA")
    live.select("PartD.Face1")  # the source part's face, not the occurrence LD's
    opened = False
    for attempt in range(3):  # a click whose press lost the activation (the context dock opening) is retried
        # not run.open_tool: its Esc presses would leave context edit. With the context dock open the ribbon
        # compacts this split button; its action half is the left part (a centre click lands on the menu arrow).
        live.tab("Assembly")
        probe = live.c.tool("input_probe", widget="FoamCADRibbon_FoamCAD_ContextReference")[0]
        geo = (probe.get("widget") or {}).get("geometry") or {}
        v, _err = live.ptr(action="click", widget="FoamCADRibbon_FoamCAD_ContextReference",
                           point=[max(4, geo.get("width", 40) // 4), geo.get("height", 40) // 2], wait_ms=1500)
        if (v or {}).get("popup"):
            live.keys("Escape")
        opened = run.wait_widget("FoamCADContextReferenceCard")
        if opened:
            break
        print("[INFO] Context Reference: no card after the ribbon click (attempt %d)" % (attempt + 1), flush=True)
    lane.check(opened, "Context Reference: the card opens in context edit")
    before = run.state()
    live.ptr(action="click", widget="FoamCADCardOk", wait_ms=1000)
    time.sleep(1.0)
    status = run.read("FoamCADContextCardStatus", "text")
    lane.check(run.state()["undo"] == before["undo"] and "source part" in str(status),
               "Context Reference: a pick on the source part gives a notice and changes nothing",
               "undo %d -> %d, status %r" % (before["undo"], run.state()["undo"], status))
    live.shot("context_reference_notice")
    run.close_cards()
    run.esc_presses()


def bom_case(run, lane):  # BUG-2798
    live = run.live
    run.fresh_ops("W", ASM_LW)
    proxy = on_gui(lambda: getattr(App.getDocument(run.doc).getObject("LA").LinkedObject, "Label", ""))
    lane.check("lightweight" in str(proxy), "BOM: LA is lightweight (links the stand-in)", str(proxy))
    run.esc_presses()
    live.select("Asm")
    live.open_tool("FoamCAD_AssemblyBom")
    lane.check(run.wait_widget("FoamCADBomTable"), "BOM: the card opens")
    time.sleep(1.0)
    rows = run.read("FoamCADBomTable", "table") or []
    by_name = {r[1].strip(): r for r in rows if len(r) > 5}
    lane.check(by_name.get("PartA", [""] * 6)[5] == "P-001" and not any("lightweight" in n for n in by_name),
               "BOM card: the lightweight LA is listed as PartA with part number P-001", str(rows))
    live.shot("bom_lightweight")
    run.close_cards()
    ok, reply = live.ex("CAD.ASSEMBLY.BOM", assembly="Asm", mode="flat")
    text = json.dumps(reply, default=str)
    lane.check(ok and "P-001" in text and "lightweight box" not in text,
               "BOM over MCP: the lightweight row keeps PartA and P-001", text[-400:])


def tolerance_case(run, lane):  # BUG-2800 (MCP and scripts; the GUI panel sends both sides)
    live = run.live
    run.fresh_ops("T", DRW)
    for side in ("tol_plus", "tol_minus"):
        before = run.state()
        ok, reply = live.ex("DRAWING.DIMENSION", view="VB", edge="VB.Edge0", **{side: Q(0.1)})
        after = run.state()
        lane.check(ok and after["undo"] == before["undo"] + 1,
                   "DRAWING.DIMENSION with only %s commits one undo step" % side,
                   "undo %d -> %d; %s" % (before["undo"], after["undo"], json.dumps(reply, default=str)[-300:]))
        new = [o for o in after["objects"] if o not in before["objects"]]

        def tol():
            doc = App.getDocument(run.doc)
            return [(float(o.OverTolerance), float(o.UnderTolerance)) for o in map(doc.getObject, new)
                    if o is not None and hasattr(o, "OverTolerance")]
        got = on_gui(tol)
        over, under = (got or [(None, None)])[0]
        want_over, want_under = (0.1, 0.0) if side == "tol_plus" else (0.0, 0.1)
        lane.check(over is not None and abs(over - want_over) < 1e-6 and abs(abs(under) - want_under) < 1e-6,
                   "only %s: the dimension carries 0.1 mm on that side and 0 on the other" % side, str(got))


def scenario(live, lane):
    RECORDER.install()
    run = Run(live, lane)
    cases = [
        lambda: materef_case(run, lane),
        lambda: drawing_case(run, lane, "Note", "FoamCAD_DrawingNote", "S1", "sheet", "S1", {"text": "P24 note"}),
        lambda: drawing_case(run, lane, "Datum", "FoamCAD_DrawingDatum", "VB", "view", "VB"),
        lambda: drawing_case(run, lane, "Crop", "FoamCAD_DrawingCrop", "VB", "views", "VB"),
        lambda: broken_case(run, lane),
        lambda: occconfig_case(run, lane),
        lambda: motion_case(run, lane),
        lambda: context_case(run, lane),
        lambda: bom_case(run, lane),
        lambda: tolerance_case(run, lane),
    ]
    only = [c for c in os.environ.get("P24_W2E_CASES", "").split(",") if c]
    try:
        for index, step in enumerate(cases):
            if only and str(index) not in only:
                continue
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "case %d ran to its end" % index, "%s: %s" % (type(exc).__name__, exc))
                try:
                    run.close_cards()
                    run.esc_presses()
                except Exception:  # noqa: BLE001
                    pass
    finally:
        RECORDER.uninstall()
        try:
            run.close_cards()
            run.esc_presses()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        retries = live.__dict__.get("retries", [])
        (Path(live.folder) / "rows.json").write_text(json.dumps({"rows": run.rows, "retries": retries}, indent=1,
                                                                default=str), encoding="utf-8")


if not os.environ.get("P24_W2E_IMPORT_ONLY"):  # BUG-3245: W6/E2/diag reproducer imports choose_config() from here
    p24_live.run(scenario, "p24_w2e_lane_gui_check", timeout=1500)
