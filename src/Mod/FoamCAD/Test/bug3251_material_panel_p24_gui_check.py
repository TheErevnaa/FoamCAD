# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 OD-A, BUG-3251 (related BUG-3186), live: the Structure tree's Material entry commits CAD.MATERIAL.SET.

Owner decision 2026-11-20. Std_SetMaterial's stock task panel wrote ShapeMaterial outside the facade with no undo
step. The tree's Material entry is now FoamCAD_SetMaterial: an options form (stock combo of the material cards) whose
Done commits CAD.MATERIAL.SET. D9: Done commits one undo step, Esc closes with none, and a request the facade refuses
(a folder, which has no ShapeMaterial) is refused with its reason while the form stays open. route_diff: the command
the GUI sent, replayed over MCP in a fresh document with the same fixture, gives the same document.
Driven through the MCP input tools only (``p24_live``).
Run: Distribution/gui_slot.py --script Test/bug3251_material_panel_p24_gui_check.py
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import panel_fields, route_diff  # noqa: E402

RECORDER = panel_fields.Recorder()
CARD = "Brass"
UNITS = {"mm", "cm", "m", "in", "deg", "rad"}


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


def wait_for(test, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.3)
    return False


def use_doc(live, tag):
    import FoamApp as App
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


def fixture(live):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="MBox", length=mm(20), width=mm(20), height=mm(20))


def material(live, name="MBox"):
    return live.gui(lambda doc: [getattr(doc.getObject(name).ShapeMaterial, "Name", None),
                                 getattr(doc.getObject(name).ShapeMaterial, "UUID", None)])


def undo_count(live):
    return live.gui(lambda doc: doc.UndoCount)


def history_len(live):
    return len(live.c.tool("workflow_state")[0].get("history", []))


def tree_entry(live, obj, text):
    """Right-click *obj* in the Structure tree and click the entry *text*; returns the entry seen (None: not found)."""
    for attempt in range(8):  # a synthetic right-click sometimes brings up no menu
        if attempt:
            time.sleep(1.0)
            live.esc_to_idle()
            live.tree_select(obj)  # the row again (a tree still settling after the last change)
        clicked = live.ptr(action="click", button="right", widget="FoamCADStructure", item=obj, wait_ms=800)
        live.__dict__.setdefault("right_clicks", []).append(str(clicked)[:300])
        entries = []
        for _ in range(10):
            entries = live.menu_entries()
            if entries:
                break
            time.sleep(0.4)
        found = live.entry(entries, text)
        if found is None:
            live.keys("Escape", wait_ms=300)
            continue
        live.ptr(action="click", item=found.get("text"), wait_ms=1500)
        return found, [str(e.get("text", "")).replace("&", "") for e in entries]
    return None, []


def form_open(live):
    return live.active().get("options_tool") == "SetMaterial"


def form_status(live):
    """The options form's status line (read only)."""
    def read(_doc):
        from Gui.options_host import _find
        dock = _find()
        return dock._foamcad_status.text() if dock is not None and hasattr(dock, "_foamcad_status") else None
    return live.gui(read)


def choose(live, key, text):
    """Pick *text* in the choice field *key*: click the combo, then the item in its list (input tools only)."""
    name, f = live.scroll_to(key)
    if f is None:
        return False
    if str(f.get("value")) == text:
        return True
    point = live.inside(f, live.geometry(name).get("width") or 270, dx=40)
    for _ in range(3):  # a list that did not open, or a click that did not take, is tried again
        live.ptr(action="click", widget=name, point=point, wait_ms=800)
        live.ptr(action="click", item=text, wait_ms=900)
        if str((live.field(key) or {}).get("value")) == text:
            return True
    return False


def scenario(live, lane):
    L.on_gui(RECORDER.install)
    try:
        run(live, lane)
    finally:
        L.on_gui(RECORDER.uninstall)


def run(live, lane):
    use_doc(live, "GMat")
    fixture(live)
    live.esc_to_idle()
    start = material(live)
    # --- the entry is ours, once; Esc closes the form with no undo step and no change
    live.tree_select("MBox")
    u0 = undo_count(live)
    found, rows = tree_entry(live, "MBox", "Material")
    lane.check(found is not None and rows.count("Material") == 1,
               "BUG-3251: the tree menu has one Material entry", rows)
    lane.check(wait_for(lambda: form_open(live), 8), "BUG-3251: Material opens the FoamCAD material form",
               live.active().get("options_tool"))
    panel = live.panel()
    live.shot("material-form")
    field = live.field("material", panel) or {}
    lane.check(bool(field) and not live.active().get("task_dialog"),
               "BUG-3251: the form has the Material choice and no stock task panel", str(field)[:200])
    live.keys("Escape", wait_ms=700)
    lane.check(wait_for(lambda: not form_open(live), 5) and undo_count(live) == u0 and material(live) == start,
               "D9: Esc closes the form with 0 undo steps and no change", "%s -> %s" % (u0, undo_count(live)))
    # --- pick a card, Done: one undo step through CAD.MATERIAL.SET
    live.esc_to_idle()
    live.tree_select("MBox")
    u0, mark = undo_count(live), RECORDER.mark()
    tree_entry(live, "MBox", "Material")
    wait_for(lambda: form_open(live), 8)
    lane.check(choose(live, "material", CARD), "BUG-3251: the card is picked in the Material list",
               (live.field("material") or {}).get("value"))
    d9 = live.done(u0)
    sent = [c for c in RECORDER.commits(mark) if c["command_id"] == "CAD.MATERIAL.SET"]
    gui_mat = material(live)
    lane.note("Done: %s; sent %s; ShapeMaterial %s" % (d9, [c["params"] for c in sent], gui_mat))
    lane.check(d9["undo"] == u0 + 1 and d9["undo_esc"] == u0 + 1 and len(sent) == 1,
               "D9: Done commits one undo step through CAD.MATERIAL.SET; Esc after it adds none",
               "undo %s -> %s -> %s, %d commands" % (u0, d9["undo"], d9["undo_esc"], len(sent)))
    lane.check(gui_mat[0] == CARD, "BUG-3251: the picked card is the body's ShapeMaterial", gui_mat)
    if not sent:
        return
    params = sent[-1]["params"]
    gui_cap = live.gui(lambda doc: route_diff.capture_document(doc, undo_steps=d9["undo"] - u0))
    # --- route_diff: the same command over MCP in a fresh document with the same fixture
    use_doc(live, "MMat")
    fixture(live)
    h0 = history_len(live)
    ok, reply = live.ex("CAD.MATERIAL.SET", **unplain(params))
    lane.check(ok, "BUG-3251: the GUI's CAD.MATERIAL.SET commits over MCP", "" if ok else str(reply)[:300])
    h1 = history_len(live)
    mcp_cap = live.gui(lambda doc: route_diff.capture_document(doc, history_steps=h1 - h0))
    result = route_diff.compare(gui_cap, mcp_cap)
    lane.check(material(live) == gui_mat and result["verdict"] == "PASS", "BUG-3251: route_diff GUI vs MCP",
               route_diff.summary(result))
    # --- a request the facade refuses: a folder has no ShapeMaterial. The two documents above are closed first, so
    # the folder's row is in sight in the Structure tree.
    for name in ("MMat", "GMat"):
        live.c.tool("document_close", name=name, discard_unsaved=True)
    use_doc(live, "GMatBad")
    fixture(live)
    live.ex("CAD.GROUP.ASSIGN", group="Folder", objects=["MBox"])
    live.esc_to_idle()
    live.tree_select("Folder")
    u0, mark = undo_count(live), RECORDER.mark()
    found, rows = tree_entry(live, "Folder", "Material")
    opened = wait_for(lambda: form_open(live), 8)
    if lane.check(opened, "BUG-3251: Material opens for a folder too (the facade decides)",
                  "entry %s; menu %s; right clicks %s" % (found, rows, live.__dict__.get("right_clicks", [])[-3:])):
        live.commit("Done", wait_ms=2500)
        time.sleep(1.0)
        said = str(form_status(live))
        lane.check(form_open(live) and undo_count(live) == u0,
                   "D9: the refused request leaves the form open with 0 undo steps",
                   "open=%s undo %s -> %s" % (form_open(live), u0, undo_count(live)))
        lane.check("ShapeMaterial" in said, "D9: the refusal says why (no ShapeMaterial)", said)
        live.keys("Escape", wait_ms=700)
        lane.check(wait_for(lambda: not form_open(live), 5) and undo_count(live) == u0,
                   "D9: Esc after the refusal closes the form with 0 undo steps")
    live.esc_to_idle()


L.run(scenario, "bug3251_material_panel", timeout=500)
