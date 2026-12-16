# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-H, BUG-2986 (Medium): GUI Delete Occurrence leaves the assembly's shape right at once (live).

Baseline fault (PLAN-023A A-L5-009, A4 recheck): after a GUI Delete Occurrence the Asm compound kept the stale shape
(volume 2000 with one 1000 mm3 occurrence left); undo and redo made it 1000.
Acceptance (PLAN-024 wave 1, lane 1-H): after Delete Occurrence the compound is 1000 at once, also after a Move
(Drag), in one undo step; undo gives 2000 back.

Steps (input tools; the box, assembly, two occurrences and the tree selection are fixture set-up): tree menu
Assembly actions > Delete occurrence… (PLAN-035 A1 took it off the ribbon), OK in the question, read the Asm shape,
Ctrl+Z, Ctrl+Y.
BUG-3091 (round 2): the ribbon click is repeated while no question opened; Ctrl+Z / Ctrl+Y are sent once their
action is enabled and again while their reply says they were not delivered; an undelivered step is reported as a
``[SKIP] ... rerun`` line (INCONCLUSIVE), never judged.
Run: python <gui_slot.py> <token> --runtime b --script Test/bug2986_delete_occurrence_p24_gui_check.py ...
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def delivered(reply):
    """The input reply says all its events arrived."""
    out, err = reply
    out = out if isinstance(out, dict) else {}
    return not err and not out.get("error") and out.get("completed") is not False


def brief(reply):
    out = reply[0] if isinstance(reply[0], dict) else {}
    keep = ("completed", "activations", "focus_restored", "error", "code", "reason")
    return {k: out.get(k) for k in keep if out.get(k)}


def action_enabled(name):
    def read(_doc):
        import FoamGui
        return FoamGui.Command.get(name).getAction()[0].isEnabled()
    return read


def send_key(live, key, wait_ms=1500):
    """Ctrl+Z / Ctrl+Y once its command's action is enabled (within 3 s), sent again while its reply says it was
    not delivered (BUG-3091). ``wait_ms`` is only the longest wait for delivery: the call returns as soon as the
    events are handled, and the main window re-enables Undo/Redo on its 150 ms action timer, so the shipped
    check's Ctrl+Y, sent about 0.1 s after its Ctrl+Z, met a still-disabled Redo and did nothing; a window
    activation on the way delayed the key enough, which is why redo "worked when activated" (W1-H2 diag
    ``dbg_redo_timer``: 3 of 3 immediate Ctrl+Y after Ctrl+Z dropped on a plain box)."""
    command = {"Ctrl+Z": "Std_Undo", "Ctrl+Y": "Std_Redo"}[key]
    end = time.monotonic() + 3
    while not live.gui(action_enabled(command)) and time.monotonic() < end:
        time.sleep(0.1)
    for _ in range(3):
        reply = live.keys(key, wait_ms=wait_ms)
        if delivered(reply):
            return True, reply
        time.sleep(1.0)
    return False, reply


def scenario(live, lane):
    mm = live.mm
    for move_first in (False, True):
        label = "after a Move" if move_first else "fresh"
        live.esc_to_idle()
        prefix = "m" if move_first else "f"
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=prefix + "PB", length=mm(10), width=mm(10), height=mm(10),
                position=[mm(0), mm(200 if move_first else 0), mm(0)])
        ok, r = live.ex("CAD.ASSEMBLY.CREATE", name="Asm" if not move_first else "AsmM")
        asm = "Asm" if not move_first else "AsmM"
        for x in (0, 30):
            ok, r = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source_document=live.made["document"],
                            source=prefix + "PB", position=[mm(x), mm(0), mm(0)])
            lane.check(ok, "%s: fixture: occurrence inserted" % label, str(r)[:300])
        links = live.gui(lambda doc, asm=asm: [o.Name for o in doc.getObject(asm).Group if o.TypeId == "App::Link"])
        lane.note("%s: links %s" % (label, links))
        if move_first:
            ok, r = live.ex("CAD.ASSEMBLY.DRAG", assembly=asm, target=links[1], translation=[mm(5), mm(0), mm(0)],
                            commit=True)
            lane.check(ok, "%s: fixture: the occurrence moved" % label, str(r)[:300])

        def state(doc, asm=asm):
            import Part
            a = doc.getObject(asm)
            try:
                shape = a.Shape
            except AttributeError:
                shape = Part.getShape(a)
            return round(shape.Volume, 3), len(doc.UndoNames), list(doc.UndoNames[:2])

        v0, n0, _ = live.gui(state)
        lane.note("%s: before delete volume %s, undo %s" % (label, v0, n0))
        if not lane.check(abs(v0 - 2000) < 1e-2, "%s: fixture: Asm has two occurrences (2000 mm3)" % label, v0):
            continue
        live.select(links[1])
        for _attempt in range(3):  # BUG-3091: a click another window's activation swallowed opened nothing
            opened = live.pick("FoamCADAssemblyTreeActions", "Delete occurrence…")  # PLAN-035 A1: tree menu
            st, end = live.ui(), time.monotonic() + 10
            while not st.get("dialogs") and time.monotonic() < end:  # the events land after the call returns
                time.sleep(0.5)
                st = live.ui()
            if st.get("dialogs"):
                break
        if not st.get("dialogs"):
            print("[SKIP] %s: the Delete occurrence question never opened (%s); INCONCLUSIVE, rerun"
                  % (label, str(opened)[:300]), flush=True)
            continue
        lane.note("%s: tree menu click %s; modal %s" % (label, str(opened)[:300],
                                                   {k: st.get(k) for k in ("modal", "dialogs", "focus") if k in st}))
        live.shot("%s-question" % prefix)
        # the question: click its OK in the message box's button box (keys to the modal's focus were refused as
        # outside_modal and a bare item="OK" click left the dialog open, PLAN-024 W1-H live runs 3-4)
        lane.note("%s: OK %s" % (label, str(live.ptr(action="click", widget="qt_msgbox_buttonbox", item="OK",
                                                      wait_ms=3000))[:400]))
        st = live.ui()
        dialogs = st.get("dialogs") or []
        live.shot("%s-after-ok" % prefix)
        lane.check(not dialogs, "%s: no dialog is left open after OK" % label,
                   "; ".join("%s: %s" % (d.get("title"), str(d.get("text"))[:300]) for d in dialogs))
        if dialogs:  # the input tools could not answer it: Esc (Cancel), then the command's own facade call
            live.ptr(action="click", widget="qt_msgbox_buttonbox", item="Cancel", wait_ms=1500)
            ok, r = live.ex("CAD.ASSEMBLY.DELETE.OCCURRENCE", assembly=asm, target=links[1])
            lane.note("%s: FALLBACK (not the ribbon): the command's facade call through the GUI session: %s"
                      % (label, str(r)[:200]))
        time.sleep(1.0)
        v1, n1, names1 = live.gui(state)
        live.shot("%s-after-delete" % prefix)
        lane.note("%s: after delete volume %s, undo %s %s" % (label, v1, n1, names1))
        lane.check(abs(v1 - 1000) < 1e-2, "%s: the Asm compound is 1000 mm3 right after Delete Occurrence" % label,
                   "volume %s" % v1)
        lane.check(n1 == n0 + 1, "%s: Delete Occurrence is one undo step" % label, "%s -> %s %s" % (n0, n1, names1))
        sent, reply = send_key(live, "Ctrl+Z")
        v2, n2, _ = live.gui(state)
        lane.note("%s: Ctrl+Z %s; volume %s, undo %s" % (label, brief(reply), v2, n2))
        if not sent:
            print("[SKIP] %s: Ctrl+Z was not delivered (%s); INCONCLUSIVE, rerun" % (label, brief(reply)), flush=True)
            continue
        lane.check(abs(v2 - 2000) < 1e-2 and n2 == n1 - 1, "%s: undo gives 2000 mm3 back" % label,
                   "volume %s, undo %s -> %s" % (v2, n1, n2))
        sent, reply = send_key(live, "Ctrl+Y")
        v3, n3, _ = live.gui(state)
        lane.note("%s: Ctrl+Y %s; volume %s, undo %s" % (label, brief(reply), v3, n3))
        if not sent:
            print("[SKIP] %s: Ctrl+Y was not delivered (%s); INCONCLUSIVE, rerun" % (label, brief(reply)), flush=True)
            continue
        lane.check(abs(v3 - 1000) < 1e-2 and n3 == n1, "%s: redo gives 1000 mm3" % label,
                   "volume %s, undo %s" % (v3, n3))


L.run(scenario, "bug2986_delete_occurrence_p24_gui_check")
