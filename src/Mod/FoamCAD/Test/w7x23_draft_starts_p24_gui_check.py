"""W7-X23 BUG-3119: the Draft Move and Mirror ribbon buttons start their tool on every click.

100 starts by real input (50 Move, 50 Mirror, alternating) with a box selected: each ribbon click must leave the
Draft command running (or its task panel open) within 3 s; Esc then ends it with no undo step. A click that started
nothing is listed with the click's reply (receiver, focus), so a miss shows where the press went.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p24_live as L  # noqa: E402

ROUNDS = int(os.environ.get("W7X23_DRAFT_ROUNDS", "50"))


def scenario(live, lane):
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="MBox", length=live.mm(10), width=live.mm(10),
            height=live.mm(10))
    undo0 = live.undo() or 0
    misses, slow, retried = [], [], 0
    started = {"Draft_Move": 0, "Draft_Mirror": 0}
    for i in range(ROUNDS):
        for action in ("Draft_Move", "Draft_Mirror"):
            live.esc_to_idle()
            live.select("MBox")
            t0 = time.monotonic()
            out, err = live.open_tool(action, wait_ms=1500)
            state = None
            while time.monotonic() - t0 < 4.0:
                t = live.active()
                state = (t.get("draft_command"), t.get("task_dialog"))
                if state[0] or state[1]:
                    break
                time.sleep(0.15)
            took = time.monotonic() - t0
            if state[0] or state[1]:
                started[action] += 1
                if took > 3.0:
                    slow.append((i, action, round(took, 2)))
            else:
                misses.append({"round": i, "action": action, "err": bool(err), "click": str(out)[:300]})
            retried = len(getattr(live, "retries", []))
    live.esc_to_idle()
    undo1 = live.undo() or 0
    lane.note("starts=%s slow=%s input retries=%d" % (started, slow, retried))
    for m in misses:
        lane.note("miss: %s" % m)
    lane.check(started["Draft_Move"] == ROUNDS, "BUG-3119: Draft Move started on %d of %d ribbon clicks"
               % (started["Draft_Move"], ROUNDS))
    lane.check(started["Draft_Mirror"] == ROUNDS, "BUG-3119: Draft Mirror started on %d of %d ribbon clicks"
               % (started["Draft_Mirror"], ROUNDS))
    lane.check(not slow, "every start within 3 s", slow)
    lane.check(undo1 == undo0, "starting and Esc-ending the tools added no undo step", "%d -> %d" % (undo0, undo1))


L.run(scenario, "w7x23_draft_starts_p24_gui_check", timeout=1500)
