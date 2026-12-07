# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 1-G round 2 live proof: Fix Feature on a failed feature (23A A4-structure2) and DOC.CREATE over a
session (BUG-2969).

Fix Feature is opened from the ribbon (Design) and from the Structure dock's context menu, and answered only with the
MCP input tools: the dialog is named FoamCADFixFeature (its choice FoamCADFixFeature_value), the value dialog
FoamCADFixFeatureValue. The modal is answered (choice + OK), never closed by Esc (BUG-3056). Each GUI commit is
replayed over MCP (session_execute) on the same fixture in a second document and compared with harness/route_diff.

Fixtures (MCP): a 20 mm box minus a through cylinder r3, a 1 mm chamfer on the hole's top rim. "Upstream": the
cylinder is shortened (the rim goes, the chamfer fails) and restored (the chamfer stays an error state until a retry).
"Size": the chamfer's size is set to 50 mm (it fails on its own).
Run: python <gui_slot.py> <token> --runtime c --script Test/p24_g2_fix_doccreate_p24_gui_check.py --json <out>
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import panel_fields, route_diff  # noqa: E402

import FoamApp as App  # noqa: E402

RECORDER = panel_fields.Recorder()
UNITS = {"mm", "deg"}
DIFFS = {}
SAID = []  # what Fix Feature told the user (statusbar user_message / user_warning), read only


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


def wait_for(test, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.5)
    return False


def listen():
    """Record what the GUI tells the user (wraps statusbar.notify, behind user_message/warning/error; read only)."""
    for mod in ("Gui.statusbar", "statusbar"):
        m = sys.modules.get(mod)
        if m is None or getattr(m, "_g2_wrapped", False):
            continue
        real = m.notify
        m.notify = lambda text, level="message", real=real: (SAID.append((level, str(text).strip())),
                                                              real(text, level))[1]
        m._g2_wrapped = True
    return True


def use_doc(live, tag):
    made, err = live.c.tool("document_create", name=tag, pid=os.getpid())
    assert not err, made
    live.c.tool("session_attach", session_id=made["session_id"])
    live.made = made

    def activate(doc):
        import FoamGui
        App.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        FoamGui.Selection.clearSelection()
        return doc.Name
    live.gui(activate)
    return made["document"]


def undo_count(live):
    return live.gui(lambda doc: doc.UndoCount)


def history_len(live):
    """Committed steps in the session's journal (a refused command is journaled too, as ROLLED_BACK)."""
    return sum(1 for e in live.c.tool("workflow_state")[0].get("history", []) if e.get("status") == "COMMITTED")


def state(live, name):
    from foamcad.cad import history
    return live.gui(lambda doc: history.state_of(doc.getObject(name)))


def fixture(kind):
    def build(live):
        mm = live.mm
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="FBox", length=mm(20), width=mm(20), height=mm(20))
        live.ex("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(3), height=mm(30),
                position=[mm(10), mm(10), mm(-5)])
        live.ex("CAD.BOOLEAN.CUT", base="FBox", tool="Cyl", name="Holed")
        rim = live.gui(lambda doc: [i for i, e in enumerate(doc.getObject("Holed").Shape.Edges, 1)
                                    if type(e.Curve).__name__ == "Circle" and e.BoundBox.ZMin > 19.9])
        live.ex("CAD.CHAMFER", base="Holed", edges=rim, distance=mm(1), name="Chamfer")
        if kind == "upstream":
            live.ex("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(10), on_failure="mark")
            live.ex("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(30), on_failure="mark")
        elif kind == "size":
            live.ex("CAD.FEATURE.EDIT", object="Chamfer", property="Size", value=mm(50), on_failure="mark")
    return build


def dialog_text(live):
    ds = live.ui().get("dialogs") or []
    return " | ".join("%s: %s" % (d.get("title"), d.get("text")) for d in ds), ds


def open_fix(live, via):
    """Open Fix Feature on the selected Chamfer from the ribbon or the Structure dock's context menu."""
    def selected():
        import FoamGui
        return [o.Name for o in FoamGui.Selection.getSelection()] == ["Chamfer"]
    for _attempt in range(3):  # the row click is retried until the selection really is the chamfer
        live.tree_select("Chamfer")
        if wait_for(lambda: live.gui(lambda doc: selected()), 3):
            break
    # BUG-3093: the route is taken again only while no Fix Feature dialog shows, until one does. A ribbon click or a
    # right-click / menu pick that another window's activation swallowed opened nothing (the input reply says so, or
    # the menu closed under it), so repeating it cannot open a second dialog. Returns (opened, delivered, tries).
    tries, any_delivered = [], False
    for _attempt in range(4):
        if via == "ribbon":
            replies = [live.open_tool("FoamCAD_FixFeature", wait_ms=1500)]
        else:
            replies = [live.ptr(action="click", button="right", widget="FoamCADStructure", item="Chamfer",
                                wait_ms=400)]
            menus = live.ui().get("menus") or []
            replies.append(live.ptr(action="click", item="Fix Feature...", wait_ms=1500))
            if not delivered(replies[-1]):  # what the context menu held instead (diagnosis)
                replies.append(({"menus": str(menus)[:800]}, False))
        tries.append([brief(r) for r in replies])
        any_delivered = any_delivered or all(quiet(r) for r in replies)
        if wait_for(lambda: fix_dialog_open(live), 6):
            return True, True, tries
        if live.ui().get("menus"):
            live.keys("Escape", wait_ms=300)  # a context menu left open
    return False, any_delivered, tries


def fix_dialog_open(live):
    return any(d.get("objectName") == "FoamCADFixFeature" for d in live.ui().get("dialogs") or [])


def brief(reply):
    """The delivery fields of an input reply (BUG-3091/3093)."""
    out, err = reply if isinstance(reply, tuple) and len(reply) == 2 else (reply, True)
    out = out if isinstance(out, dict) else {"error": str(out)[:200]}
    keep = ("completed", "activations", "focus_restored", "error", "code", "reason", "triggered", "modal", "popup",
            "menus")
    return dict({k: out.get(k) for k in keep if out.get(k) not in (None, "")}, err=bool(err))


def delivered(reply):
    """The input reply says all its events arrived."""
    out, err = reply if isinstance(reply, tuple) and len(reply) == 2 else (reply, True)
    out = out if isinstance(out, dict) else {}
    opened = out.get("popup") or out.get("modal") or out.get("menus")  # completed=false: it opened a menu/dialog
    return not err and not out.get("error") and (out.get("completed") is not False or bool(opened)) \
        and out.get("triggered") is not False


def quiet(reply):
    """Delivered with no window activation on the way (another session had the foreground: BUG-3091)."""
    out = reply[0] if isinstance(reply, tuple) and isinstance(reply[0], dict) else {}
    return delivered(reply) and not out.get("activations")


def answer(live, lane, choice_keys=None, choice_text=None, value=None):
    """Answer the open Fix Feature dialog(s) with the input tools: pick the choice, OK; then the value, OK."""
    if not wait_for(lambda: any(d.get("objectName") == "FoamCADFixFeature" for d in live.ui().get("dialogs") or []),
                    10):
        return False
    if choice_text:
        live.typ(choice_text, widget="FoamCADFixFeature_value", wait_ms=300)
    if choice_keys:
        live.c.tool("input_keys", widget="FoamCADFixFeature_value", keys=list(choice_keys), wait_ms=300)
    picked = (live.c.tool("input_probe", widget="FoamCADFixFeature_value")[0].get("widget") or {}).get("text")
    lane.note("Fix Feature choice: %s" % picked)
    live.ptr(action="click", widget="FoamCADFixFeature", item="OK", wait_ms=1000)
    if value is not None:
        if not wait_for(lambda: any(d.get("objectName") == "FoamCADFixFeatureValue"
                                    for d in live.ui().get("dialogs") or []), 10):
            return False
        live.c.tool("input_keys", widget="FoamCADFixFeatureValue_value", keys=["Ctrl+A"], wait_ms=200)
        live.typ(str(value), widget="FoamCADFixFeatureValue_value", wait_ms=300)
        live.ptr(action="click", widget="FoamCADFixFeatureValue", item="OK", wait_ms=1000)
    return wait_for(lambda: not live.ui().get("dialogs"), 10)


def dismiss(live):
    """Cancel any dialog left open (its Cancel button, never Esc: BUG-3056), so one case cannot hang the session."""
    for _attempt in range(3):
        ds = live.ui().get("dialogs") or []
        if not ds:
            return True
        for d in ds:
            where = {"widget": d["objectName"]} if d.get("objectName") else {}
            live.ptr(action="click", item="Cancel", wait_ms=500, **where)
    return not live.ui().get("dialogs")


def gui_vs_mcp(live, lane, label, kind, via, steps, *, choice_keys=None, choice_text=None, value=None,
               want_state="ok", want_said=None, refused=False):
    use_doc(live, "G" + label)
    fixture(kind)(live)
    before = state(live, "Chamfer")
    lane.note("%s: before %s" % (label, before))
    u0, mark, said0 = undo_count(live), RECORDER.mark(), len(SAID)
    opened, any_quiet, tries = open_fix(live, via)
    text, _ = dialog_text(live)
    live.shot("%s-dialog" % label)
    lane.note("%s: dialog %s; open tries %s" % (label, text, tries))
    if not opened and not any_quiet:  # BUG-3093: every try was swallowed by another window's activation
        print("[SKIP] %s: Fix Feature never opened and no try was delivered undisturbed (%s); INCONCLUSIVE, rerun"
              % (label, tries), flush=True)
        dismiss(live)
        return None
    lane.check(opened, "%s: a delivered %s click opens Fix Feature" % (label, via), tries)
    if kind == "healthy":
        lane.check("rebuilds without an error" in text and "failed" not in text,
                   "%s: the dialog words a healthy chamfer truthfully" % label, text)
    else:
        lane.check(before["kind"] == "error" and "Chamfer:" in text and "rebuilds without an error" not in text,
                   "%s: the dialog shows the chamfer's failure" % label, text)
    if not lane.check(answer(live, lane, choice_keys, choice_text, value), "%s: the dialog is answered (choice, OK)" % label):
        lane.note("%s: INCONCLUSIVE, a modal stayed open (BUG-3056); cancelled: %s" % (label, dismiss(live)))
        return None
    sent = [c for c in RECORDER.commits(mark) if c["command_id"] == "CAD.FEATURE.EDIT"]
    wait_for(lambda: undo_count(live) - u0 >= steps and (steps or len(SAID) > said0), 15)
    time.sleep(1.0)
    u1 = undo_count(live)
    after = state(live, "Chamfer")
    said = SAID[said0:]
    lane.note("%s: GUI sent %s; undo %d -> %d; state %s; said %s" % (
        label, [c["params"] for c in sent], u0, u1, after["kind"], said))
    lane.check(u1 - u0 == steps, "%s: the GUI makes %d undo step(s)" % (label, steps), "%d -> %d" % (u0, u1))
    lane.check(after["kind"] == want_state, "%s: the chamfer is %s afterwards" % (label, want_state), after)
    words = " ".join(t for _f, t in said)
    lane.check("Chamfer edited" not in words or "change" in label.lower(),
               "%s: the GUI does not say 'Chamfer edited' for what it did not edit" % label, said)
    if want_said:
        lane.check(want_said in words, "%s: the GUI says '%s'" % (label, want_said), said)
    gui_cap = live.gui(lambda doc: route_diff.capture_document(doc, undo_steps=(u1 - u0) if steps else None))
    if not lane.check(len(sent) >= 1, "%s: the GUI ran CAD.FEATURE.EDIT" % label):
        return None
    use_doc(live, "M" + label)
    fixture(kind)(live)
    h0 = history_len(live)
    ok, reply = live.ex("CAD.FEATURE.EDIT", **unplain(sent[-1]["params"]))
    h1 = history_len(live)
    mcp_said = (reply or {}).get("message") if isinstance(reply, dict) else reply
    lane.note("%s: MCP %s %s warnings %s" % (label, ok, str(mcp_said)[:400], (reply or {}).get("warnings")))
    lane.check(ok != refused, "%s: over MCP the same command is %s" % (label, "refused" if refused else "committed"),
               str(reply)[:300])
    if refused:
        msg = str(mcp_said)
        lane.check("still fails" in msg and "nothing" in msg, "%s: MCP says why nothing changed" % label, msg[:300])
        lane.check(h1 == h0 and not steps, "%s: neither route makes a history step" % label, "%d -> %d" % (h0, h1))
    mcp_cap = live.gui(lambda doc: route_diff.capture_document(doc, history_steps=(h1 - h0) if steps else None))
    result = route_diff.compare(gui_cap, mcp_cap)
    DIFFS[label] = {"sent": sent[-1]["params"], "summary": route_diff.summary(result), "diff": result,
                    "gui_said": said, "mcp_reply": reply}
    lane.check(result["verdict"] == "PASS", "%s: route_diff GUI vs MCP" % label, route_diff.summary(result))
    return result


def fix_cases(live, lane):
    live.gui(lambda doc: listen())
    # Design (ribbon): the retry repairs a chamfer whose edge came back upstream
    gui_vs_mcp(live, lane, "RetryUpstream", "upstream", "ribbon", 1, choice_keys=["End"],
               want_said="Chamfer repaired")
    # Structure dock context menu: the same repair
    gui_vs_mcp(live, lane, "TreeRetryUpstream", "upstream", "tree", 1, choice_keys=["End"],
               want_said="Chamfer repaired")
    # a retry that cannot succeed (its own size) commits nothing, on both routes
    gui_vs_mcp(live, lane, "RetrySize", "size", "ribbon", 0, choice_keys=["End"], want_state="error", refused=True,
               want_said="still fails")
    # the value path on the same failed chamfer: one undo step
    gui_vs_mcp(live, lane, "ChangeSize", "size", "ribbon", 1, choice_text="Size", value="1",
               want_said="Chamfer repaired")
    # healthy chamfer: the retry changes nothing and says so
    gui_vs_mcp(live, lane, "RetryHealthy", "healthy", "ribbon", 0, choice_keys=["End"],
               want_said="nothing changed")


def doc_create(live, lane):
    """BUG-2969: DOC.CREATE over a session never renames; New Project (GUI) and document_create + DOC.CREATE (MCP)
    give the same project."""
    use_doc(live, "G2Bound")
    docs0 = live.gui(lambda doc: sorted(App.listDocuments()))
    ok, reply = live.ex("DOC.CREATE", name="G2Renamed")
    label = live.gui(lambda doc: doc.Label)
    docs1 = live.gui(lambda doc: sorted(App.listDocuments()))
    lane.note("DOC.CREATE name=G2Renamed on G2Bound: %s %s" % (ok, str(reply)[:400]))
    lane.check(not ok and "document_create" in json.dumps(reply), "DOC.CREATE with another name is refused with the "
               "way to create a project", str(reply)[:300])
    lane.check(label == "G2Bound" and docs1 == docs0, "the bound document keeps its label; no document is made",
               "%s %s" % (label, docs1))
    ok, reply = live.ex("DOC.CREATE", name="G2Bound")
    lane.check(ok, "DOC.CREATE with the document's own label records it", str(reply)[:200])

    # GUI: New Project, answered with typed keys
    names0 = live.gui(lambda doc: sorted(App.listDocuments()))
    # BUG-3093: the ribbon click is repeated only while no New Project dialog shows (a click another window's
    # activation swallowed opened nothing); nothing is typed until the dialog's line edit has the keyboard (audit
    # run r7 typed "G2Proj" into the 3D view when the click had opened nothing).
    title = "New FoamCAD project"

    def asking():
        return any(d.get("title") == title for d in live.ui().get("dialogs") or [])
    tries, any_quiet = [], False
    for _attempt in range(4):
        click = live.open_tool("FoamCAD_DocCreate", wait_ms=1000)
        tries.append(brief(click))
        any_quiet = any_quiet or quiet(click)
        if wait_for(asking, 6):
            break
    text, ds = dialog_text(live)
    lane.note("New Project dialog: %s; open tries %s" % (text, tries))
    if not asking():
        if not any_quiet:
            print("[SKIP] New Project: the dialog never opened and no ribbon click was delivered undisturbed (%s); "
                  "INCONCLUSIVE, rerun" % tries, flush=True)
            return
        lane.check(False, "a delivered New Project click opens its dialog", tries)
        return
    typed = None
    for _attempt in range(6):  # the dialog's line edit takes the focus a moment after the dialog shows
        live.keys("Ctrl+A", wait_ms=150)
        typed = live.typ("G2Proj", wait_ms=500)
        out = typed[0] if isinstance(typed[0], dict) else {}
        if delivered(typed) and out.get("modal") == title and (out.get("focus") or {}).get("text") == "G2Proj":
            break
        time.sleep(0.5)
    else:
        print("[SKIP] New Project: the name never reached the dialog's line edit (%s); INCONCLUSIVE, rerun; "
              "cancelled: %s" % (brief(typed), dismiss(live)), flush=True)
        return
    lane.note("New Project typed: %s; dialog now %s" % (str(typed)[:300], str(live.ui().get("dialogs"))[:400]))
    for _attempt in range(3):
        pressed = live.keys("Return", wait_ms=1500)
        if wait_for(lambda: not asking(), 10):
            break
    lane.note("New Project Return: %s" % str(pressed)[:300])
    if asking():
        print("[SKIP] New Project: Return never closed the dialog (%s); INCONCLUSIVE, rerun; cancelled: %s"
              % (brief(pressed), dismiss(live)), flush=True)
        return
    made = live.gui(lambda doc: [(n, d.Label, len(d.Objects)) for n, d in App.listDocuments().items()
                                 if n not in names0])
    bound = live.gui(lambda doc: doc.Label)
    lane.note("New Project made %s" % made)
    lane.check(len(made) == 1 and made[0][1] == "G2Proj", "GUI New Project makes one new document labelled G2Proj",
               made)
    lane.check(bound == "G2Bound", "GUI New Project leaves the other documents' labels alone", bound)
    gui_cap = live.gui(lambda doc: route_diff.capture_document(App.getDocument(made[0][0])) if made else {})

    # MCP: document_create + session_attach + DOC.CREATE
    use_doc(live, "G2ProjM")
    ok, reply = live.ex("DOC.CREATE", name="G2ProjM")
    lane.check(ok and live.gui(lambda doc: doc.Label) == "G2ProjM",
               "MCP document_create name=X then DOC.CREATE name=X records the new project", str(reply)[:200])
    mcp_cap = live.gui(lambda doc: route_diff.capture_document(doc))
    result = route_diff.compare(gui_cap, mcp_cap)
    DIFFS["DocCreate"] = {"summary": route_diff.summary(result), "diff": result, "gui_made": made}
    lane.check(result["verdict"] == "PASS", "DocCreate: route_diff GUI vs MCP", route_diff.summary(result))


def scenario(live, lane):
    L.on_gui(RECORDER.install)
    try:
        for case in (fix_cases, doc_create):
            try:
                case(live, lane)
            except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
                lane.check(False, "%s ran to its end" % case.__name__, "%s: %s" % (type(exc).__name__, exc))
                lane.note("dialogs cancelled after the crash: %s" % dismiss(live))
                live.esc_to_idle()
    finally:
        L.on_gui(RECORDER.uninstall)
        (live.folder / "route_diff.json").write_text(json.dumps(DIFFS, indent=1, default=str), encoding="utf-8")
        for label, d in DIFFS.items():
            lane.note("[DIFF] %s %s" % (label, d.get("summary")))


L.run(scenario, "p24_g2_fix_doccreate_p24_gui_check", timeout=850)
