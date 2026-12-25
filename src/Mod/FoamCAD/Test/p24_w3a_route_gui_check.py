# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-A (live): GUI vs MCP for the Direct tool keys the lane added, and the D9 cells of the new panels.

route_diff: each tool is opened from its ribbon control in a fresh document, the new fields are set with the MCP
input tools (input_pointer / input_keys), Done commits; the command the GUI sent is replayed through MCP
``session_execute`` in a second fresh document with the same fixture, and the two documents are compared.
- Pull (Name typed, Keep relations unticked: BUG-2762), Move Face (Name), Replace (Name, Keep relations unticked;
  T088), Move Body (Rotate from current orientation unticked), Move Component, Imprint (Cutter face from a face
  picked on a plate through the body, Name: BUG-2759), Split Face, Patch Loop (Name), Fill (Name: BUG-2759), Fill Holes, Fill Round
  (Grow selection Tangent chain sends seed + intent), Fill Round with Grow selection "Picked faces" (faces).
D9 (INTERACTION-CONTRACT): on Fill Holes, Fill Round and Patch Loop (the panels the lane added): Tab only accepts,
Esc closes in one press with no undo step, Enter commits one undo step, a click on empty canvas commits the typed
Name (one undo step; Fill Holes, Fill Round). Invalid input is refused with the reason and no undo step: Patch Loop
with method Filling and no boundaries on an open shell (a click on empty canvas), Pull with an unknown relation id.
Run: python <gui_slot.py> p24-w3-a --runtime g --script Test/p24_w3a_route_gui_check.py --timeout 900 --json <out.json>
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import w3a_live as W  # noqa: E402
from p24_live import on_gui  # noqa: E402
from harness import panel_fields, route_diff  # noqa: E402
import FoamApp as App  # noqa: E402

RECORDER = panel_fields.Recorder()
UNITS = {"mm", "deg", "rad", "m", "cm", "in"}
SAID = []


def unplain(value):
    from foamcad.facade import Quantity
    if isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], (int, float)) and not isinstance(value[0], bool) \
                and value[1] in UNITS:
            return Quantity(value[0], value[1])
        return [unplain(v) for v in value]
    if isinstance(value, dict):
        return {k: unplain(v) for k, v in value.items()}
    return value


def listen():
    """Record what the GUI tells the user (statusbar.notify is behind user_message/warning/error; read only)."""
    for mod in ("Gui.statusbar", "statusbar"):
        m = sys.modules.get(mod)
        if m is None or getattr(m, "_l_wrapped", False):
            continue
        real = m.notify
        m.notify = lambda text, level="message", *rest, real=real: (SAID.append((level, str(text).strip())),
                                                                     real(text, level, *rest))[1]
        m._l_wrapped = True
    return True


# ---- fixtures (Part features built on the GUI thread, shapes from w3a_live)
def _feature(doc, name, shape):
    doc.addObject("Part::Feature", name).Shape = shape


def fx_block(doc):
    import Part
    _feature(doc, "Block", W.block(Part, App.Vector))


def fx_two(doc):
    import Part
    _feature(doc, "Base", Part.makeBox(20, 20, 10, App.Vector(100, 0, 0)))
    _feature(doc, "Tool", Part.makeBox(5, 5, 5, App.Vector(105, 5, 7)))


def fx_plate(doc):
    """Base with a thin plate through it: the plate's bottom face (Face5, z 4) crosses the whole Base."""
    import Part
    _feature(doc, "Base", Part.makeBox(20, 20, 10, App.Vector(100, 0, 0)))
    _feature(doc, "Tool", Part.makeBox(40, 40, 1, App.Vector(90, -10, 4)))


def fx_open(doc):
    import Part
    _feature(doc, "Open", W.open_box(Part, App.Vector))


def fx_comp(doc):
    W.component(doc)


def block_face(test):
    """A pick of the Block face *test* finds, looked up in the document of the run."""
    return lambda doc: ("Block", W.face_of("Block", test)(doc).partition(".")[2])


class Run:
    def __init__(self, live, lane):
        self.live, self.lane, self.c = live, lane, live.c
        self.doc, self.n, self.rows = None, 0, []

    def fresh(self, tag, fixture):
        self.close_doc()
        self.n += 1
        made, err = self.c.tool("document_create", name="W3A%s%d" % (tag, self.n), pid=os.getpid())
        if err:
            raise RuntimeError("document_create: %s" % made)
        self.doc = made["document"]
        self.c.tool("session_attach", session_id=made["session_id"])

        def build():
            import FoamGui
            App.setActiveDocument(self.doc)
            FoamGui.setActiveDocument(self.doc)
            doc = App.getDocument(self.doc)
            fixture(doc)
            doc.recompute()
            return [o.Name for o in doc.Objects]
        names = on_gui(build)
        self.c.tool("view_set", camera="iso", fit="all")
        return names

    def close_doc(self):
        if self.doc:
            name = self.doc
            self.c.tool("session_detach")
            on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)
            self.doc = None

    def select(self, picks):
        doc_name = self.doc

        def sel():
            import FoamGui
            doc = App.getDocument(doc_name)
            FoamGui.Selection.clearSelection()
            for pick in picks:
                obj, sub = pick(doc) if callable(pick) else pick
                FoamGui.Selection.addSelection(doc_name, obj, sub)
        on_gui(sel)

    def undo(self):
        return on_gui(lambda: App.getDocument(self.doc).UndoCount)

    def objects(self):
        return on_gui(lambda: [o.Name for o in App.getDocument(self.doc).Objects])

    def wait_undo(self, undo0, seconds=20.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.undo() == undo0:
            time.sleep(0.25)
        time.sleep(0.6)
        return self.undo()

    @staticmethod
    def settle(quiet=1.5, seconds=15.0):
        end = time.monotonic() + seconds
        count, since = len(RECORDER.calls), time.monotonic()
        while time.monotonic() < end:
            time.sleep(0.25)
            if len(RECORDER.calls) != count:
                count, since = len(RECORDER.calls), time.monotonic()
            elif time.monotonic() - since >= quiet:
                return

    def open(self, label, fixture, picks, action):
        self.live.esc_to_idle()
        self.fresh("G", fixture)
        # a tool kept open (Keep tool open) re-arms once its commit has landed; it must not take this selection
        self.live.esc_to_idle()
        self.select(picks)
        self.live.open_tool(action, wait_ms=2000)
        end = time.monotonic() + 8.0
        while not self.live.panel().get("fields") and time.monotonic() < end:
            time.sleep(0.4)
        return self.lane.check(bool(self.live.panel().get("fields")), "%s: the tool opens its panel" % label,
                               self.live.active())

    def choose(self, key, text):
        """Pick *text* in the choice box *key*: a click opens its list, a click on the entry picks it."""
        live = self.live
        name, f = live.scroll_to(key)
        if f is None:
            return False
        point = live.inside(f, live.geometry(name).get("width") or 270, dx=40)
        for _ in range(3):
            if str((live.field(key) or {}).get("value")) == text:
                return True
            live.ptr(action="click", widget=name, point=point, wait_ms=800)
            live.ptr(action="click", item=text, wait_ms=900)
        return str((live.field(key) or {}).get("value")) == text

    @staticmethod
    def panel_text():
        """Every text the options dock shows in a label (its header, status line and field notes), for a refusal's
        reason (read only)."""
        def read():
            import FoamGui
            from PySide6 import QtWidgets
            dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            if dock is None:
                return ""
            return " | ".join(lab.text() for lab in dock.findChildren(QtWidgets.QLabel)
                              if lab.isVisible() and lab.text().strip() and "<b>" not in lab.text())
        return on_gui(read)

    def setup_fields(self, label, setup):
        for key, value in setup:
            if isinstance(value, bool):
                ok = self.live.tick(key, value)
            elif (self.live.field(key) or {}).get("kind") == "combo":
                ok = self.choose(key, value)
            else:
                ok = not self.live.set_field(key, value, then="Tab")[1]
            self.lane.check(ok, "%s: field '%s' set to %r from the GUI" % (label, key, value), self.live.field(key))

    def route(self, label, fixture, picks, action, setup=(), expect=None):
        if not self.open(label, fixture, picks, action):
            return
        self.setup_fields(label, setup)
        self.settle()  # a live preview runs its command on a clone: let it land before the mark
        undo0, objects0 = self.undo(), self.objects()
        mark = RECORDER.mark()
        self.live.commit("Done", wait_ms=2500)
        undo1 = self.wait_undo(undo0)
        self.live.wait_closed(20)
        self.live.shot(label.replace(" ", "_") + "-after")
        previews = {c["seq"] for c in RECORDER.since(mark, via="preview")}
        commits = [c for c in RECORDER.commits(mark) if c["seq"] - 1 not in previews]
        self.lane.check(undo1 - undo0 == 1 and len(commits) == 1, "%s: Done commits one undo step" % label,
                        {"undo": [undo0, undo1], "commits": [(c["seq"], c["command_id"], c["params"]) for c in commits],
                         "new": [o for o in self.objects() if o not in objects0], "said": SAID[-3:]})
        if not commits:
            return
        sent = commits[0]["params"]
        self.lane.note("%s: GUI sent %s %s" % (label, commits[0]["command_id"], json.dumps(sent, default=str)))
        if expect is not None:
            self.lane.check(expect(sent), "%s: the GUI sends the key the row asks for" % label, sent)
        gui_doc = self.doc
        gui_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))
        self.live.esc_to_idle()
        self.fresh("M", fixture)
        from foamcad.agent.codec import encode
        params = {k: unplain(v) for k, v in sent.items()}
        rev = self.c.tool("session_status")[0]["revision"]
        value, err = self.c.tool("session_execute", operation_id=commits[0]["command_id"], expected_revision=rev,
                                 params=encode(params))
        ok = not err and value.get("ok", True) is not False and value.get("succeeded", True) is not False
        mcp_doc = self.doc
        mcp_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(mcp_doc), gui=True))
        result = route_diff.compare(gui_cap, mcp_cap)
        summary = route_diff.summary(result)
        self.lane.check(ok and summary.endswith("PASS"), "%s: GUI and MCP give the same objects (route_diff)" % label,
                        summary if ok else json.dumps(value, default=str)[:300])
        self.rows.append({"case": label, "command": commits[0]["command_id"], "params": sent, "summary": summary,
                          "diff": result})

    # ---- D9 cells of a panel
    def empty_point(self):
        view = self.c.tool("ui_state")[0].get("view") or {}
        w, h = view.get("width", 800), view.get("height", 600)
        for p in ([20, 20], [w - 30, 30], [30, h - 30], [w - 30, h - 30]):
            if not (self.c.tool("input_probe", point=p)[0].get("view") or {}).get("hit"):
                return p
        return None

    def contract(self, label, fixture, picks, action, canvas=("name", "w3a_canvas"), refused=None):
        live = self.live
        # Tab only accepts (the Name field), Esc: one press, no undo step
        if self.open(label + " Tab/Esc", fixture, picks, action):
            undo0 = self.undo()
            live.set_field("name", "w3a_tab", then="Tab")
            time.sleep(1.0)
            self.lane.check(self.undo() == undo0 and bool(live.active().get("options_tool")),
                            "%s: Tab only accepts the Name (no commit, panel open)" % label)
            presses = live.esc_to_idle()
            self.lane.check(presses == 1 and self.undo() == undo0, "%s: Esc closes in one press, no undo step" % label,
                            {"presses": presses, "undo": [undo0, self.undo()]})
        # Enter commits one undo step; with nothing typed the first Enter only asks for a value (D5, BUG-4221)
        if self.open(label + " Enter", fixture, picks, action):
            self.settle()
            undo0 = self.undo()
            live.keys("Return", wait_ms=1500)
            time.sleep(2.0)
            asked = self.panel_text()
            self.lane.check(self.undo() == undo0 and "press Enter again" in asked,
                            "%s: the first Enter with nothing typed asks once, no undo step (D5)" % label, asked[-300:])
            live.keys("Return", wait_ms=1500)
            undo1 = self.wait_undo(undo0)
            self.lane.check(undo1 - undo0 == 1, "%s: Enter commits one undo step" % label, [undo0, undo1])
        # a click on empty canvas commits the value typed (one undo step); an invalid one is refused with the reason
        if self.open(label + " canvas", fixture, picks, action):
            if (live.field(canvas[0]) or {}).get("kind") == "combo":  # AFU: a choice box is picked, not typed
                self.choose(*canvas)
            else:
                live.set_field(canvas[0], canvas[1], then="Tab")
            self.settle()
            undo0, said0 = self.undo(), len(SAID)
            point = self.empty_point()
            if point:
                live.ptr(action="click", point=point, wait_ms=1500)
            if refused is None:
                undo1 = self.wait_undo(undo0)
                self.lane.check(point is not None and undo1 - undo0 == 1,
                                "%s: a click on empty canvas commits the typed %s (one undo step)" % (label, canvas[0]),
                                {"point": point, "undo": [undo0, undo1]})
            else:
                time.sleep(3.0)
                live.shot(label.replace(" ", "_") + "-refused")
                said = [t for _l, t in SAID[said0:]] + [self.panel_text()]
                self.lane.check(point is not None and self.undo() == undo0 and refused in " ".join(said)
                                and bool(live.active().get("options_tool")),
                                "%s: %s=%s is refused with the reason (no undo step, panel open)" % (label, *canvas),
                                {"point": point, "undo": [undo0, self.undo()], "said": [t[-700:] for t in said[-3:]],
                                 "field": live.field(canvas[0])})
        live.esc_to_idle()

    def refused(self):
        live, label = self.live, "Pull"
        if not self.open("Pull unknown relation", fx_block, [block_face(W.top)], "FoamCAD_Pull"):
            return
        live.set_field("distance", "4", then="Tab")
        live.tick("maintain_relations", True)
        live.set_field("relations", "bogus:1", then="Tab")
        self.settle()
        undo0, said0 = self.undo(), len(SAID)
        live.keys("Return", wait_ms=2500)
        time.sleep(2.0)
        said = [t for _l, t in SAID[said0:]]
        status = self.panel_text()
        reason = [t for t in said + [status] if "unknown relation" in t.lower()]
        self.lane.check(self.undo() == undo0 and bool(reason),
                        "%s: an unknown relation id is refused with the reason, no undo step" % label,
                        {"undo": [undo0, self.undo()], "said": said[-3:], "status": status[-200:]})
        live.esc_to_idle()


def scenario(live, lane):
    RECORDER.install()
    on_gui(listen)
    run = Run(live, lane)
    top, hole, rnd = block_face(W.top), block_face(W.hole), block_face(W.round_face)
    routes = (
        ("Pull", fx_block, [top], "FoamCAD_Pull", (("distance", "4"), ("name", "Lifted"), ("maintain_relations", False)),
         lambda p: p.get("name") == "Lifted" and p.get("maintain_relations") is False),
        ("Move Face", fx_block, [top], "FoamCAD_MoveFace", (("distance", "3"), ("name", "Moved")),
         lambda p: p.get("name") == "Moved"),
        ("Replace", fx_block, [top], "FoamCAD_DirectReplaceFace",
         (("offset", "2"), ("name", "Replaced"), ("maintain_relations", False)),
         lambda p: p.get("name") == "Replaced" and p.get("maintain_relations") is False),
        ("Move Body", fx_block, [("Block", "")], "FoamCAD_DirectMoveBody",
         (("position_x", "5"), ("relative_rotation", False)), lambda p: p.get("relative_rotation") is False),
        # the pivot (the box centre) stands at X 5: another value, or nothing is committed (BUG-4232)
        ("Move Component", fx_comp, [("Comp", "")], "FoamCAD_DirectMoveComponent", (("position_x", "15"),), None),
        ("Imprint", fx_plate, [("Base", ""), ("Tool", "Face5")], "FoamCAD_DirectImprint", (("name", "Marked"),),
         lambda p: p.get("tool_face") == "Face5" and p.get("name") == "Marked"),
        ("Split Face", fx_two, [("Base", ""), ("Tool", "")], "FoamCAD_DirectSplitFace", (), None),
        ("Patch Loop", fx_open, [("Open", "")], "FoamCAD_DirectFillLoopPatch", (("name", "Lid"),),
         lambda p: p.get("name") == "Lid"),
        ("Fill", fx_block, [hole], "FoamCAD_Fill", (("name", "Plugged"),), lambda p: p.get("name") == "Plugged"),
        ("Fill Holes", fx_block, [hole], "FoamCAD_FillHole", (), lambda p: p.get("faces")),
        ("Fill Round", fx_block, [rnd], "FoamCAD_FillRound", (),
         lambda p: p.get("intent") == "tangent_chain" and isinstance(p.get("seed"), int)),
        ("Fill Round picked faces", fx_block, [rnd], "FoamCAD_FillRound", (("intent", "Picked faces"),),
         lambda p: "intent" not in p and p.get("faces")),
    )
    contracts = (
        ("Fill Holes", fx_block, [hole], "FoamCAD_FillHole"),
        ("Fill Round", fx_block, [rnd], "FoamCAD_FillRound"),
        # AFU (BUG-3191): Degree is shown only under Filling, so the invalid input is Filling with no boundaries
        ("Patch Loop", fx_open, [("Open", "")], "FoamCAD_DirectFillLoopPatch", ("method", "Filling"), "boundaries"),
    )
    try:
        for case in routes:
            try:
                run.route(*case)
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "%s ran to its end" % case[0], "%s: %s" % (type(exc).__name__, exc))
        for case in contracts:
            try:
                run.contract(*case)
            except Exception as exc:  # noqa: BLE001
                lane.check(False, "%s D9 ran to its end" % case[0], "%s: %s" % (type(exc).__name__, exc))
        try:
            run.refused()
        except Exception as exc:  # noqa: BLE001
            lane.check(False, "Pull unknown relation ran to its end", "%s: %s" % (type(exc).__name__, exc))
    finally:
        RECORDER.uninstall()
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        (Path(live.folder) / "rows.json").write_text(json.dumps(run.rows, indent=1, default=str), encoding="utf-8")
        seen = live.__dict__.get("retries") or []
        lane.note("input retries: %d %s" % (len(seen), seen[:10]))


L.run(scenario, "p24_w3a_route", timeout=860)
