# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: Delete on a grounded or mated assembly part takes its grounding and joints along (BUG-5008, PLAN-037 d2).

The Delete key, Delete on the ribbon and Delete occurrence in the tree menu (OK, and Esc in its question): the part goes with
its own groundings and joints, one undo step, Notices names them, one Undo brings all back.
Run: Distribution/gui_evidence.py --script Test/bug5008_delete_part_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # that module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402


def scenario(live, lane):
    run = R.Run(live, lane)
    mm = live.mm

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def fixture(doc):
        for name in ("SrcA", "SrcB"):
            obj = doc.addObject("Part::Box", name)
            obj.Length = obj.Width = 20
            obj.Placement.Base = App.Vector(300, 0, 0)

    def state(doc):
        return {o.Name: [round(v, 6) for v in o.Placement.toMatrix().A] if hasattr(o, "Placement") else
                getattr(getattr(o, "ObjectToGround", None), "Name", None) for o in doc.Objects}

    def undo(doc):
        return doc.UndoCount

    def wait(test, seconds=15.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not test():
            time.sleep(0.2)
        return test()

    def notices():
        def read():
            from Gui import notices as module
            from Gui.result_text import plain_message
            return [plain_message(" ".join(entry.text.split())) for entry in module.NOTICES.entries()]
        return L.on_gui(read)

    def tree_menu():
        for _attempt in range(3):  # a click another window's activation swallowed opened nothing (BUG-3091)
            live.pick("FoamCADAssemblyTreeActions", "Delete occurrence\u2026")
            if wait(lambda: bool(live.ui().get("dialogs")), 8):
                return True
        return False

    def ok():
        lane.check(tree_menu(), "Delete occurrence asks first", live.ui().get("dialogs"))
        live.shot("question")
        live.ptr(action="click", widget="qt_msgbox_buttonbox", item="OK", wait_ms=1500)

    ways = (("the Delete key", lambda: live.keys("Delete", wait_ms=800)),
            ("Delete on the ribbon", lambda: live.open_tool("FoamCAD_Delete", wait_ms=1000)),
            ("Delete occurrence in the tree menu", ok))
    try:
        run.fresh("Deleted", fixture)
        live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
        for source, name, at in (("SrcA", "LA", (0, 0, 0)), ("SrcB", "LB", (3, 5, 37))):
            live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, name=name, fix_first=False)
            live.ex("CAD.ASSEMBLY.PLACE", target=name, position=[mm(v) for v in at])
        live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target="LA")
        done, reply = live.ex("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Distance", reference1="LA.Face6",
                              reference2="LB.Face5", distance=mm(5), name="Gap")
        lane.check(done, "fixture: LA grounded, LB 5 above it", "" if done else reply)
        before, steps = ask(state), ask(undo)
        ground = next(n for n, v in before.items() if v == "LA")
        ground_label = ask(lambda doc: doc.getObject(ground).Label)
        gap = ask(lambda doc: next(o.Name for o in doc.Objects if o.Label == "Gap"))
        for part, own, said in (("LA", {ground, gap}, (ground_label, "Gap")), ("LB", {gap}, ("Gap",))):
            for how, press in ways:
                live.esc_to_idle()
                live.tree_select(part)
                time.sleep(0.5)
                heard = len(notices())
                press()
                wait(lambda: part not in ask(state), 10)
                now = ask(state)
                lane.check(set(before) - set(now) == {part} | own and all(now[n] == before[n] for n in now),
                           "BUG-5008 %s on %s: it goes with %s" % (how, part, " and ".join(said)), sorted(set(before) - set(now)))
                lane.check(ask(undo) == steps + 1, "  one undo step", ask(undo))
                entries = notices()
                lane.check(any("also deleted the groundings and joints" in text and all(word in text for word in said)
                               for text in entries[:3]), "  Notices names them", (heard, entries[:3]))
                if part == "LA":
                    live.shot("deleted")
                live.esc_to_idle()
                live.keys("Ctrl+Z", target="view", wait_ms=800)
                wait(lambda: ask(state) == before, 8)
                lane.check(ask(state) == before, "  one Undo brings all back, in place", sorted(set(before) - set(ask(state))))
        live.esc_to_idle()
        live.tree_select("LA")
        lane.check(tree_menu(), "Delete occurrence asks again", live.ui().get("dialogs"))
        live.keys("Escape", target="modal", wait_ms=800)
        lane.check(ask(state) == before and not live.ui().get("dialogs"), "Esc in its question deletes nothing", sorted(ask(state)))
    finally:
        live.esc_to_idle()
        run.close_doc()


L.run(scenario, "bug5008_delete_part_gui_check", timeout=400)
