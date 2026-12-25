# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-B2: the Drafting cells routed to lane 1-B, GUI against MCP with route_diff (live).

Each diff cell builds the same fixture in two fresh documents of this window: the GUI one is driven from the ribbon
with the MCP input tools (points typed into the Draft point panel, panel fields clicked and typed), the MCP one gets
the facade twin through ``session_execute``. ``harness/route_diff`` then compares the two documents object by object
(objects, type, key properties, placement, visibility, shape) and the steps (one GUI undo step, one MCP commit).

Cells and rows: Arc by 3 Points (T214, BUG-2937), Stretch (T226), Upgrade and Downgrade (T235/T236, BUG-2939),
Label (T240), Hatch started while Draft Edit runs (T242, BUG-2938), Fillet with its default radius (BUG-2774).
The snap cells (T249, T252-T254) toggle each snap from the ribbon menu and read the snapped point of a pointer move
in a running Draft Point tool, with the snap on and off.
Run: python <gui_slot.py> <token> --runtime d --script Test/draft_cells_p24_gui_check.py --json ...
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import route_diff  # noqa: E402

import FoamApp as App  # noqa: E402


def keep_progress(lane, folder):
    """Every check and note also goes to progress.txt at once (a crashed session leaves no record)."""
    path = Path(folder) / "progress.txt"
    check, note = lane.check, lane.note

    def write(line):
        with path.open("a", encoding="utf-8") as out:
            out.write(line + "\n")

    def checked(ok, label, detail=""):
        write(("[PASS] " if ok else "[FAIL] ") + label + (" -- %s" % detail if detail not in ("", None) else ""))
        return check(ok, label, detail)

    def noted(text):
        write("[INFO] " + str(text))
        return note(text)

    lane.check, lane.note = checked, noted


def hold_input_sequences():
    """Harness guard for proposed row P24-W1B2-001, not a product fix: each input-tools Sequence is freed on the GUI
    thread (see draft_lifecycle_p24_gui_check.hold_input_sequences)."""
    for name in ("Gui.input_tools", "input_tools"):
        seq = getattr(sys.modules.get(name), "Sequence", None)
        if seq is None or getattr(seq.report, "_p24_hold", False):
            continue
        kept = []

        def report(self, _original=seq.report, _kept=kept):
            _kept[:] = [self]
            return _original(self)
        report._p24_hold = True
        seq.report = report


def errors_seen():
    """Chain sys.excepthook and Draft's queue error printer; returns the list of errors seen so far."""
    from draftutils import todo
    hook = sys.excepthook
    if getattr(hook, "_p24_all", None) is None:
        seen, previous = [], hook

        def counting(kind, value, tb):
            seen.append("%s: %s" % (kind.__name__, value))
            return previous(kind, value, tb)
        counting._p24_all = seen
        sys.excepthook = counting
        err = todo._err

        def queue_error(text, *a, **k):
            seen.append("ToDo: " + str(text).strip().splitlines()[-1])
            return err(text, *a, **k)
        todo._err = queue_error
        hook = counting
    return list(hook._p24_all)


# ------------------------------------------------------------------------------------------------ fixtures


def lines(doc):
    import Draft
    V = App.Vector
    Draft.make_line(V(0, 40, 0), V(20, 40, 0)).Label = "L1"
    Draft.make_line(V(20, 40, 0), V(20, 60, 0)).Label = "L2"


def rectangle(doc):
    import Draft
    Draft.make_rectangle(40, 30, placement=App.Placement(App.Vector(60, 0, 0), App.Rotation())).Label = "R"


def wire(doc):
    import Draft
    V = App.Vector
    Draft.make_wire([V(20, 120, 0), V(60, 120, 0), V(60, 160, 0)], closed=False).Label = "W"


def segment(doc):
    import Draft
    Draft.make_line(App.Vector(20, 80, 0), App.Vector(80, 80, 0)).Label = "S"


def nothing(doc):
    return None


INPUT_MS = 5000  # BUG-3087: an input call's upper bound; it returns once its events were handled


def completed(reply):
    """Whether an input_keys / input_pointer *reply* ((value, error) from the client) says its events were all
    handled (BUG-3087)."""
    out, err = reply
    return not err and isinstance(out, dict) and out.get("completed") is True


def field_text(reply):
    """The focused field's text in an input reply ((value, error) from the client), or None when it names none."""
    out, _err = reply
    focus = out.get("focus") if isinstance(out, dict) else None
    return focus.get("text") if isinstance(focus, dict) else None


def select_and_type(lane, keys, typ, text, field="xValue", tries=3):
    """[Ctrl+A reply, typing reply] for *text* typed over the whole of *field*; the lifecycle check's helper.

    W1-B4 (lifeB-2 in verify-ecb46e4c85): another session's window took the activation between the Ctrl+A and the
    typing, the selection was gone and the field read '-27.15 mm80,80'. That is input the tool never got, so it is
    typed again, only when a reply shows that foreign activation, and noted."""
    for attempt in range(tries):
        replies = [keys("Ctrl+A", widget=field, wait_ms=INPUT_MS), typ(text, widget=field, wait_ms=INPUT_MS)]
        now = field_text(replies[1])
        if now in (None, text):
            return replies
        if not any(isinstance(r[0], dict) and r[0].get("activated_window") for r in replies):
            lane.note("%s typed %r reads %r, with no foreign activation in between" % (field, text, now))
            return replies
        lane.note("INPUT-INTERFERENCE: %s typed %r reads %r; another window took the activation between Ctrl+A and "
                  "the typing (attempt %d), typed again" % (field, text, now, attempt + 1))
    return replies


class Cells:
    def __init__(self, live, lane):
        self.live, self.lane = live, lane
        self.g = self.m = None

    # ---- documents
    def pair(self, tag, build):
        """A fresh MCP document and a fresh GUI document (active, its session attached), both built by *build*.
        Both are made by document_create: the input tools send view input to the attached session's document."""
        sessions = {}
        for side in ("M", "G"):
            made, err = self.live.c.tool("document_create", name=side + tag, pid=__import__("os").getpid())
            if not self.lane.check(not err, "%s: document_create for the %s document" % (tag, side),
                                   str(made)[:300] if err else ""):
                return False
            sessions[side] = (made["session_id"], made["document"])
        (self.m_session, self.m), (self.g_session, self.g) = sessions["M"], sessions["G"]

        def both():
            import FoamGui
            from draftutils import params
            params.set_param("RelativeMode", False)  # typed points are absolute
            App.setActiveDocument(self.m)  # Draft's make_* functions add to the active document
            build(App.getDocument(self.m))
            App.getDocument(self.m).recompute()
            g = App.getDocument(self.g)
            App.setActiveDocument(g.Name)
            build(g)
            g.recompute()
            FoamGui.setActiveDocument(g.Name)
            show_view(g)
            FoamGui.ActiveDocument.ActiveView.viewTop()
            FoamGui.SendMsgToActiveView("ViewFit")
            return g.Name
        L.on_gui(both)
        self.live.c.tool("session_attach", session_id=self.g_session)
        self.lane.note("%s: MCP document %s, GUI document %s" % (tag, self.names(self.m), self.names(self.g)))
        return True

    def ex(self, op, **params):
        """The MCP twin: *op* through session_execute on the MCP document, then the GUI document attached again."""
        self.live.c.tool("session_attach", session_id=self.m_session)
        try:
            return self.live.ex(op, **params)
        finally:
            self.live.c.tool("session_attach", session_id=self.g_session)

    def window(self):
        """The title of the active MDI window and the active Gui document (where view input goes)."""
        def read():
            import FoamGui
            from PySide6 import QtWidgets
            area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
            sub = area.activeSubWindow() if area is not None else None
            win = sub.widget() if sub is not None else None
            return {"window": win.windowTitle() if win is not None else None,
                    "document": FoamGui.ActiveDocument.Document.Name if FoamGui.ActiveDocument else None}
        return L.on_gui(read)

    def names(self, doc_name):
        return L.on_gui(lambda: {o.Label: o.Name for o in App.getDocument(doc_name).Objects})

    def undo_count(self):
        return L.on_gui(lambda: App.getDocument(self.g).UndoCount)

    def close(self):
        # the session stays attached to the twin's document; closed under it, the next document_create fails on
        # the removed session file (cells-1), so the base session is attached again first
        self.live.c.tool("session_attach", session_id=self.live.made["session_id"])

        def gone():
            for name in (self.g, self.m):
                if name in App.listDocuments():
                    App.closeDocument(name)
        L.on_gui(gone)

    # ---- GUI input (selection is fixture set-up, as p24_live.select)
    def select(self, *subs):
        def sel():
            import FoamGui
            FoamGui.Selection.clearSelection()
            names = {o.Label: o.Name for o in App.getDocument(self.g).Objects}
            for s in subs:
                label, _, sub = s.partition(".")
                FoamGui.Selection.addSelection(self.g, names[label], sub)
        L.on_gui(sel)

    def start(self, action):
        out, err = self.live.open_tool(action, wait_ms=1500)
        if isinstance(out, dict) and (out.get("popup") or (out.get("details") or {}).get("reason") == "press_lifted"):
            # BUG-2931 (ribbon): the small split buttons open their menu on a centre click; click the face strip
            for _ in range(3):
                if not self.live.ui().get("menus"):
                    break
                self.live.keys("Escape", wait_ms=300)
            for _ in range(3):
                out, err = self.live.ptr(action="click", widget="FoamCADRibbon_" + action, point=[4, 16],
                                         wait_ms=1500)
                if not (err and isinstance(out, dict) and out.get("retryable")):
                    break
                time.sleep(0.3)
        self.opened = (out, err)  # what the ribbon click returned, for a tool that did not start
        return self.live.active().get("draft_command")

    def point(self, text):
        """*text* typed into Draft's point panel and entered. BUG-3087: each call waits for its reply's `completed`
        (`INPUT_MS` is only an upper bound; the reply comes as soon as the events were handled), so the next call's
        events never start while this one's are still being delivered. Returns whether all three completed."""
        replies = select_and_type(self.lane, self.live.keys, self.live.typ, text)
        replies.append(self.live.keys("Enter", widget="xValue", wait_ms=INPUT_MS))
        late = [i for i, reply in enumerate(replies) if not completed(reply)]
        if late:
            self.lane.note("point %r: input not completed (step %s): %s" % (text, late, str(replies[late[0]])[:300]))
        return not late

    # ---- the comparison
    def diff(self, label, ok, reply, undo_before):
        for _ in range(20):  # a GUI tool routed through the facade (Stretch) commits after its last input
            if self.undo_count() > undo_before:
                break
            time.sleep(0.25)
        L.on_gui(lambda: App.getDocument(self.g).recompute())
        undo = self.undo_count() - undo_before
        gui = L.on_gui(lambda: route_diff.capture_document(App.getDocument(self.g), undo_steps=undo))
        mcp = L.on_gui(lambda: route_diff.capture_document(App.getDocument(self.m), history_steps=1 if ok else 0))
        # the two documents' own names differ, nothing else may
        # AttacherEngine is an index derived from AttacherType when a document is loaded: an object made in memory
        # keeps the default index (KNOWN_ISSUES "AttacherEngine is derived from AttacherType"; replica digest and
        # changeset_canon skip it). AttacherType, the string it is derived from (not a captured type), is compared.
        for side, name in ((gui, self.g), (mcp, self.m)):
            types = L.on_gui(lambda n=name: {o.Name: getattr(o, "AttacherType", None)
                                             for o in App.getDocument(n).Objects})
            for obj, rec in (side.get("objects") or {}).items():
                props = rec.get("properties")
                if props is not None:
                    props.pop("AttacherEngine", None)
                    props["AttacherType"] = types.get(obj)
        result = route_diff.compare(gui, mcp)
        folder = self.live.folder
        (folder / ("route_diff-%s.json" % label.replace(" ", "_"))).write_text(
            json.dumps({"gui": gui, "mcp": mcp, "diff": result}, indent=1, default=str), "utf-8")
        self.lane.check(ok, "%s: the MCP twin commits" % label, "" if ok else str(reply)[:300])
        self.lane.check(result["verdict"] == "PASS", "%s: route_diff GUI vs MCP" % label,
                        route_diff.summary(result) + " gui undo steps=%s" % undo)
        return result


def show_view(doc):
    """Bring *doc*'s 3D view to the front of the MDI area (setActiveDocument does not), so the ribbon tools and the
    person's view are the GUI document's; the input tools' view input follows the attached session (pair)."""
    import FoamGui
    from PySide6 import QtWidgets
    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    view = FoamGui.getDocument(doc.Name).ActiveView
    for sub in (area.subWindowList() if area is not None else []):
        if sub.widget() is not None and sub.widget().windowTitle().startswith(doc.Label + " "):
            area.setActiveSubWindow(sub)
            break
    return view


# ------------------------------------------------------------------------------------------------ diff cells


def arc3(c):
    """T214 / BUG-2937: Arc by 3 Points from three typed points equals DRAFT.DRAW arc through the same points."""
    pts = [(50, 30), (30, 50), (44.142136, 44.142136)]
    if not c.pair("Arc3", nothing):
        return
    ok, reply = c.ex("DRAFT.DRAW", kind="arc", points=[[c.live.mm(x), c.live.mm(y)] for x, y in pts])
    before = c.undo_count()
    cmd = c.start("Draft_Arc_3Points")
    for x, y in pts:
        c.point("%s,%s" % (x, y))
    c.lane.check(cmd == "Arc_3Points", "Arc by 3 Points runs from the ribbon", cmd)
    c.diff("Arc by 3 Points", ok, reply, before)
    c.live.esc_to_idle()
    c.close()


def stretch(c):
    """T226: Stretch of W's corner (50,110)-(70,170) by (10,0) equals DRAFT.MODIFY stretch."""
    if not c.pair("Stretch", wire):
        return
    w = c.names(c.m)["W"]
    ok, reply = c.ex("DRAFT.MODIFY", action="stretch", objects=[w],
                          region=[[c.live.mm(50), c.live.mm(110)], [c.live.mm(70), c.live.mm(170)]],
                          delta=[c.live.mm(10), c.live.mm(0)])
    c.select("W")
    before = c.undo_count()
    cmd = c.start("Draft_Stretch")
    for p in ("50,110", "70,170", "60,140", "70,140"):
        c.point(p)
    c.lane.check(cmd == "Stretch", "Stretch runs from the ribbon", cmd)
    c.diff("Stretch", ok, reply, before)
    c.live.esc_to_idle()
    c.close()


def upgrade(c, action, build, labels, tag):
    """T235/T236 / BUG-2939: Upgrade of two lines and Downgrade of a rectangle equal DRAFT.MODIFY (sources go)."""
    if not c.pair(tag, build):
        return
    names = c.names(c.m)
    ok, reply = c.ex("DRAFT.MODIFY", action=action, objects=[names[x] for x in labels])
    c.select(*labels)
    before = c.undo_count()
    c.start("Draft_" + action.capitalize())
    time.sleep(1.0)
    c.diff(action.capitalize(), ok, reply, before)
    c.live.esc_to_idle()
    c.close()


def label(c):
    """T240: Label on S picked before the tool (Draft takes its target from the selection), typed target, leader end
    and text position, type Label, equals DRAFT.DRAW label with target S. The text position is 10 mm to the right of
    the leader end: Draft's Horizontal direction and distance -10, the make_label defaults the facade uses."""
    if not c.pair("Label", segment):
        return
    s = c.names(c.m)["S"]
    # the stock Label panel's type combo has no objectName to click; its value is the labeltype preference, set here
    # as fixture set-up (the type the facade picks for a target without custom text)
    L.on_gui(lambda: __import__("draftutils.params", fromlist=["params"]).set_param("labeltype", "Label"))
    ok, reply = c.ex("DRAFT.DRAW", kind="label", target=s,
                          points=[[c.live.mm(50), c.live.mm(80)], [c.live.mm(70), c.live.mm(100)]])
    c.select("S")
    before = c.undo_count()
    cmd = c.start("Draft_Label")
    if c.lane.check(cmd == "Label", "Label runs from the ribbon", cmd):
        for p in ("50,80", "60,100", "70,100"):
            c.point(p)
    c.diff("Label", ok, reply, before)
    c.live.esc_to_idle()
    c.close()


def hatch_after_edit(c):
    """T242 / BUG-2938: Hatch started while Draft Edit runs shows its panel; Diagonal4 at scale 1 equals DRAFT.HATCH
    diagonal at scale 1."""
    if not c.pair("Hatch", rectangle):
        return
    r = c.names(c.m)["R"]
    ok, reply = c.ex("DRAFT.HATCH", object=r, pattern="diagonal", scale=1)
    c.select("R")
    edit = c.start("Draft_Edit")
    before = c.undo_count()
    c.select("R")  # Hatch needs a selection (its ribbon button is disabled without one); Edit does not keep it
    hatch = c.start("Draft_Hatch")
    c.lane.note("Hatch start: draft_command=%s, ribbon click=%s, view input to %s" % (
        hatch, str(c.opened)[:300], c.window()))
    panel = c.live.panel()
    fields = {f.get("objectName"): f for f in panel.get("fields") or []}
    c.lane.note("Edit=%s; Hatch panel: %s" % (edit, sorted(fields)))
    if c.lane.check("Pattern" in fields and "Scale" in fields, "Hatch shows its panel while Edit ran (BUG-2938)",
                    sorted(fields)):
        c.live.ptr(action="click", widget="Pattern", wait_ms=400)
        c.live.ptr(action="click", item="Diagonal4", wait_ms=600)
        c.live.ptr(action="click", widget="Scale", wait_ms=200)
        c.live.keys("Ctrl+A", wait_ms=100)
        c.live.typ("1", wait_ms=100)
        c.live.keys("Tab", wait_ms=300)
        spot = L.on_gui(lambda: task_anchor())
        if spot:
            c.live.ptr(action="click", widget=spot, item="OK", wait_ms=2000)
    c.diff("Hatch after Edit", ok, reply, before)
    c.live.esc_to_idle()
    c.close()


def fillet(c):
    """BUG-2774: the Fillet card's default radius on two 20 mm lines is 5 mm and Done equals DRAFT.MODIFY fillet r=5
    that removes the two lines: the card starts with "Delete original objects" on (BUG-4682), the operation without."""
    if not c.pair("Fillet", lines):
        return
    names = c.names(c.m)
    ok, reply = c.ex("DRAFT.MODIFY", action="fillet", objects=[names["L1"], names["L2"]], radius=c.live.mm(5), delete=True)
    c.select("L1.Edge1", "L2.Edge1")
    before = c.undo_count()
    c.live.open_tool("Draft_Fillet")
    radius = (c.live.field("radius") or {}).get("value")
    c.lane.check(radius is not None and str(radius).replace(" ", "").startswith("5") and
                 not str(radius).startswith("50"), "Fillet: the radius default on two 20 mm lines is 5 mm (BUG-2774)",
                 "radius field=%s" % radius)
    c.live.commit("Done")
    time.sleep(0.5)
    result = c.diff("Fillet", ok, reply, before)
    if result["verdict"] != "PASS":
        c.lane.note("Fillet: the status bar and the Report view after Done: %s" % L.on_gui(messages))
    c.live.esc_to_idle()
    c.close()


def messages():
    """The status bar labels (text and tool tip) and the Report view's last lines: why a GUI step did not commit."""
    import FoamGui
    from PySide6 import QtWidgets
    win = FoamGui.getMainWindow()
    bar = [(w.text(), w.toolTip()) for w in win.statusBar().findChildren(QtWidgets.QLabel) if w.text()]
    report = win.findChild(QtWidgets.QDockWidget, "Report view")
    edit = report.findChild(QtWidgets.QTextEdit) if report is not None else None
    tail = edit.toPlainText().splitlines()[-8:] if edit is not None else []
    return {"status": bar, "report": tail}


def task_anchor():
    """objectName of the nearest named ancestor of the visible task view (its OK button is clicked by text)."""
    import FoamGui
    from PySide6 import QtWidgets
    win = FoamGui.getMainWindow()
    views = [w for w in win.findChildren(QtWidgets.QWidget) if w.inherits("Gui::TaskView::TaskView") and w.isVisible()]
    anchor = views[0] if views else None
    while anchor is not None and not anchor.objectName():
        anchor = anchor.parentWidget()
    return anchor.objectName() if anchor is not None else None


# ------------------------------------------------------------------------------------------------ snap cells


SNAPS = (("Draft_Snap_Angle", "Angle", "T249"), ("Draft_Snap_Special", "Special", "T252"),
         ("Draft_Snap_Dimensions", "Dimensions", "T253"), ("Draft_Snap_WorkingPlane", "WorkingPlane", "T254"))


def snaps(c):
    """T249, T252-T254: each snap toggled from its ribbon menu entry changes Snapper.active_snaps, and its effect is
    seen on a pointer move in a running Draft Line (first point typed, so the snapper has a last point), with the
    snap on and then off. Fixture set-up (stated): the active snaps start as Lock + Endpoint only, so each effect is
    the snap's own; they are put back at the end. Effects: Angle snaps a hover at 46.5 degrees on a circle r=20 to
    its 45 degree point; Special snaps a hover on a wall to its base line's vertex; Dimensions shows the dimension
    trackers on a snapped hover; Working Plane projects a snapped endpoint at z=10 onto z=0."""
    def build(doc):
        import Arch
        import Draft
        V = App.Vector
        Draft.make_circle(20).Label = "C"
        Draft.make_line(V(40, -20, 10), V(80, -20, 10)).Label = "Z"
        base = Draft.make_line(V(-60, -40, 0), V(-20, -40, 0))
        base.Label = "B"
        Arch.makeWall(base, width=10, height=30, align="Center").Label = "Wall"
    if not c.pair("Snaps", build):
        return

    def active():
        import FoamGui
        return list(FoamGui.Snapper.active_snaps)

    def set_snaps(names):
        import FoamGui
        FoamGui.Snapper.active_snaps[:] = list(names)
        return list(FoamGui.Snapper.active_snaps)

    def hover(x, y, z):
        """Move away, then onto (x, y, z) mm (input_pointer projects a 3D point onto the attached document's view);
        returns the snapper's point and whether its dimension trackers show."""
        view = c.live.ui().get("view") or {}
        c.live.ptr(action="move", point=[int(view.get("width", 800)) // 2, 10], wait_ms=150)
        sent, err = c.live.ptr(action="move", point=[x, y, z], wait_ms=300)
        sent = sent if isinstance(sent, dict) else {}

        def read():
            import FoamGui
            s = FoamGui.Snapper
            dims = [bool(d is not None and d.switch.whichChild.getValue() == 0) for d in (s.dim1, s.dim2)]
            spoint = getattr(s, "spoint", None)  # set by the snapper's first snap() only
            return {"point": [round(v, 4) for v in spoint] if spoint else None, "dims": dims,
                    "tool": type(getattr(App, "activeDraftCommand", None)).__name__}
        got = L.on_gui(read)
        got["sent"] = {"at": [x, y, z], "view": [view.get("width"), view.get("height")], "error": err,
                       "receiver": (sent.get("receiver") or {}).get("class"), "pixels": sent.get("view_pixels")}
        return got

    def near(point, target, tol=1e-3):
        return point is not None and all(abs(a - b) <= tol for a, b in zip(point, target))

    r45 = 20 * 0.7071067811865476
    a = __import__("math").radians(46.5)
    effects = {
        "Angle": ((20 * __import__("math").cos(a), 20 * __import__("math").sin(a), 0),
                  lambda r: near(r["point"][:2] if r["point"] else None, (r45, r45)),
                  "the hover at 46.5 degrees snaps to the 45 degree point (%.4f, %.4f)" % (r45, r45)),
        "Special": ((-59.0, -40.0, 30.0), lambda r: near(r["point"][:2] if r["point"] else None, (-60, -40)),
                    "the hover on the wall snaps to its base line's vertex (-60, -40)"),
        "Dimensions": ((40.0, -20.0, 10.0), lambda r: any(r["dims"]), "the snapped hover shows dimension trackers"),
        "WorkingPlane": ((40.0, -20.0, 10.0), lambda r: near(r["point"], (40, -20, 0)),
                         "the endpoint at z=10 is projected onto the working plane z=0"),
    }
    saved = L.on_gui(active)
    c.lane.note("snaps before the fixture set-up: %s" % saved)
    L.on_gui(lambda: set_snaps(["Lock", "Endpoint"]))
    c.lane.note("snap cells: the view input goes to %s; the GUI document is %s" % (c.window(), c.g))
    cmd = c.start("Draft_Line")
    c.point("0,-70")
    c.lane.check(cmd == "Line", "snap cells: Draft Line runs with its first point typed", "draft_command=%s" % cmd)
    try:
        for action, name, cell in SNAPS:
            target, effect, text = effects[name]
            before = L.on_gui(active)
            c.live.open_tool(action, wait_ms=600)
            on = L.on_gui(active)
            c.lane.check(name not in before and name in on, "%s %s: the ribbon menu entry turns the snap on"
                         % (cell, name), "before=%s after=%s" % (before, on))
            got_on = hover(*target)
            c.live.open_tool(action, wait_ms=600)
            off = L.on_gui(active)
            c.lane.check(name not in off, "%s %s: the ribbon menu entry turns the snap off" % (cell, name),
                         "after=%s" % off)
            got_off = hover(*target)
            c.lane.note("%s %s: on %s, off %s, Line still runs: %s" % (cell, name, got_on, got_off,
                                                                     c.live.active().get("draft_command")))
            c.lane.check(effect(got_on) and not effect(got_off), "%s %s: on, %s; off, it does not" % (cell, name, text),
                         "on=%s off=%s" % (got_on, got_off))
    finally:
        c.live.esc_to_idle()
        L.on_gui(lambda: set_snaps(saved))
        c.close()
    errors_seen()


# ------------------------------------------------------------------------------------------------ scenario


def scenario(live, lane):
    keep_progress(lane, live.folder)
    L.on_gui(hold_input_sequences)
    first = len(L.on_gui(errors_seen))
    c = Cells(live, lane)
    only = [x for x in __import__("os").environ.get("P24_CELLS_ONLY", "").split(",") if x]  # isolation runs
    if only:
        lane.note("cells run: %s (P24_CELLS_ONLY); the others NOT RUN" % only)
    for case in (arc3, stretch, lambda c: upgrade(c, "upgrade", lines, ("L1", "L2"), "Up"),
                 lambda c: upgrade(c, "downgrade", rectangle, ("R",), "Down"), label, hatch_after_edit, fillet,
                 snaps):
        if only and getattr(case, "__name__", "upgrade") not in only:
            continue
        try:
            case(c)
        except Exception as exc:  # noqa: BLE001 - one cell's harness fault must not hide the next cell
            lane.check(False, "cell %s ran to its end" % getattr(case, "__name__", "upgrade"),
                       "%s: %s" % (type(exc).__name__, exc))
            c.live.esc_to_idle()
            c.close()
    seen = L.on_gui(errors_seen)[first:]
    lane.check(not seen, "no error was raised in any cell", seen[-3:])


L.run(scenario, "draft_cells_p24_gui_check", timeout=880)
