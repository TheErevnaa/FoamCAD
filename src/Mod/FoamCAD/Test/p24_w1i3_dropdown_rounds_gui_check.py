# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 1-I round 3, BUG-3071 + BUG-3097 + BUG-3073: the Focus and Isolate drop-downs open every time, 20 rounds
each, with other live sessions on the machine (live).

Each Focus round: select a face of FA, click Display > Focus on faces (focus on), clear the selection; a click on the
button face opens the drop-down (only Exit Focus is live) with Exit Focus enabled, and clicking it ends the focus.
Each Isolate round: select FB, click Display > Isolate (FA hidden), clear the selection; the arrow opens the drop-down
with Exit Isolation enabled, clicking it shows FA again: the visibility is the one before the isolate, as MCP's
CAD.VISIBILITY.SET isolate followed by a show of what it hid leaves it.

Windows closes an application's open menus when another application comes to the front (another session starting);
the input tools say so in their reply and the shared helper opens the menu again. Those retries are listed, not
hidden. Run: python <gui_slot.py> <token> --runtime a --script Test/p24_w1i3_dropdown_rounds_gui_check.py --json <path>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_real_run = L.run
L.run = lambda *a, **k: None  # import the round 2 check's helpers without running it
import p24_w1i2_menu_isolate_gui_check as M  # noqa: E402
L.run = _real_run

ROUNDS = 20


def round_detail(i, found, last, result, live, mark):
    """P24 1-I r4: what one round did, so a miss names its round, the entry the menu showed, the last arrow click's
    reply (menus another application closed, activation) and the input retries it took (verify-ecb46e4c85
    dropdown-3 reported 19/20 with no way to find the round)."""
    reply = last[0] if isinstance(last, tuple) and isinstance(last[0], dict) else {}
    ok = found is not None and found.get("enabled") is True and all(
        v for k, v in result.items() if k in ("focus_ended", "restored", "one_step"))
    return {"round": i, "ok": ok, "entry": found, **result,
            "arrow": {k: reply.get(k) for k in ("completed", "note", "activated_window", "menus_closed_by_activation")},
            "retries": list(getattr(live, "retries", [])[mark:])}


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="FA", length=mm(31), width=mm(19), height=mm(11))
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="FB", length=mm(8), width=mm(8), height=mm(8),
            position=[mm(60), mm(0), mm(0)])
    live.esc_to_idle()
    opened = ended = 0
    rounds = []
    for i in range(ROUNDS):
        mark = len(getattr(live, "retries", []))
        live.select("FA.Face%d" % (i % 6 + 1))
        M.click_face(live, M.FOCUS, wait_ms=1000)
        if not M.focus_on(live):
            lane.check(False, "focus round %d: fixture: Focus on faces turned focus on" % i)
            live.esc_to_idle()
            continue
        live.select()
        state = M.button_state(live, M.FOCUS)
        for _ in range(20):  # the ribbon refresh tick sees the empty selection
            if state.get("primary_on") is False:
                break
            live.ui()
            state = M.button_state(live, M.FOCUS)
        geo = M.probe(live, M.FOCUS).get("geometry") or {}
        face = [min(20, geo.get("width", 60) // 3), geo.get("height", 60) // 2]
        found = M.entry(M.open_menu(live, M.FOCUS, point=face, want="Exit Focus"), "Exit Focus")
        last = getattr(M.open_menu, "last", None)
        if found is not None and found.get("enabled") is True:
            opened += 1
            M.click_entry(live, M.FOCUS, found.get("text"), point=face, wait_ms=1000)
        else:
            live.keys("Escape", wait_ms=300)
        off = not M.focus_on(live)
        ended += off
        rounds.append(round_detail(i, found, last, {"focus_ended": off}, live, mark))
        live.esc_to_idle()
    misses = [r for r in rounds if not r["ok"]]
    lane.note("focus rounds: %s" % rounds)
    lane.check(opened == ROUNDS, "the Focus drop-down opened with Exit Focus enabled %d/%d times" % (opened, ROUNDS),
               str(misses)[:1500])
    lane.check(ended == ROUNDS, "Exit Focus ended the focus %d/%d times" % (ended, ROUNDS), str(misses)[:1500])

    opened = restored = steps = 0
    rounds = []
    before = M.visibility(live, "FA", "FB")
    for i in range(ROUNDS):
        mark = len(getattr(live, "retries", []))
        live.select("FB")
        M.click_face(live, M.ISOLATE, wait_ms=1200)
        if M.visibility(live, "FA", "FB") != {"FA": False, "FB": True}:
            lane.check(False, "isolate round %d: fixture: Isolate hid FA" % i)
            live.esc_to_idle()
            continue
        live.select()
        undo0 = live.undo() or 0
        found = M.entry(M.open_menu(live, M.ISOLATE, want="Exit Isolation"), "Exit Isolation")
        last = getattr(M.open_menu, "last", None)
        if found is not None and found.get("enabled") is True:
            opened += 1
            M.click_entry(live, M.ISOLATE, "Exit Isolation", wait_ms=1200)
        else:
            live.keys("Escape", wait_ms=300)
        vis = M.visibility(live, "FA", "FB")
        undo1 = live.undo() or 0
        restored += vis == before
        steps += undo1 == undo0 + 1
        rounds.append(round_detail(i, found, last, {"visibility": vis, "undo": [undo0, undo1],
                                                    "restored": vis == before, "one_step": undo1 == undo0 + 1},
                                   live, mark))
        live.esc_to_idle()
    misses = [r for r in rounds if not r["ok"]]
    lane.note("isolate rounds: %s" % rounds)
    lane.check(opened == ROUNDS, "the Isolate drop-down opened with Exit Isolation enabled %d/%d times"
               % (opened, ROUNDS), str(misses)[:1500])
    lane.check(restored == ROUNDS, "Exit Isolation restored the visibility %d/%d times" % (restored, ROUNDS),
               str(misses)[:1500])
    lane.check(steps == ROUNDS, "Exit Isolation was one undo step %d/%d times" % (steps, ROUNDS), str(misses)[:1500])

    # MCP route: isolate FB, then show what it hid, gives the same visibility
    ok, _v = live.ex("CAD.VISIBILITY.SET", objects=["FB"], visible=True, isolate=True)
    hidden = [n for n, shown in M.visibility(live, "FA", "FB").items() if not shown]
    ok2, _v = live.ex("CAD.VISIBILITY.SET", objects=hidden, visible=True) if hidden else (True, None)
    mcp = M.visibility(live, "FA", "FB")
    lane.check(ok and ok2 and hidden == ["FA"] and mcp == before,
               "route diff: MCP isolate + show of what it hid leaves the visibility the GUI exit leaves",
               "mcp hid %s, after %s, gui %s" % (hidden, mcp, before))
    retries = getattr(live, "retries", [])
    lane.note("input retries under load (%d): %s" % (len(retries), retries))
    live.esc_to_idle()


L.run(scenario, "p24_w1i3_dropdown_rounds_gui_check")
