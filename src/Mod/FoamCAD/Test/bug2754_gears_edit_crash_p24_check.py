# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2754 (High; lane report only, never independently verified): JOINT.EDIT on a Gears joint.

Lane fault (PLAN-023 L5-022, pass 2): CAD.ASSEMBLY.JOINT.EDIT distance2=4 mm on a Gears joint crashes the process
(SEH 0xC0000005 at AssemblyApp.pyd+0x86763; evidence/p2/crash/edit_GR_distance2/server.log).
Acceptance (PLAN-024 wave 2, lane 2-E): JOINT.EDIT on a Gears joint cannot crash: the edit commits (distance2 is
honoured) or is refused with a reason, and the server answers afterwards.
W2-E diagnosis (W2/E/diag/gears*.log): the fault needs the two gear connectors on one axis (the orbit angle the
native gear coupling drives is then undefined); gears on separate axes take distance2 at create and on edit. The
guard refuses coaxial gear connectors at JOINT.CREATE and JOINT.EDIT before anything reaches the solver.

Crash row: ONE attempt per run, in a private stdio MCP server (the server dies, not this process); never looped.
The server log (and any crash text the handler writes there) is kept in $P24_CHECK_EVIDENCE/bug2754 when set.
Steps as the lane's p2_crash_repro.py case edit_GR_distance2, one step per workflow so the crashing step is named.
Run: python Distribution/run_checks.py --filter bug2754_gears_edit_crash_p24_check
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("bug2754_gears_edit_crash_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-2754-")) / "bug2754"
mm, S = J.mm, J.step
deg = lambda v: J.codec()[3](float(v), "deg")  # noqa: E731
t, A = "Q01", "AsmQ01"
STEPS = [
    S("CAD.PRIMITIVE.CREATE", "PA", kind="box", name="PartA", length=mm(10), width=mm(10), height=mm(10)),
    S("CAD.PRIMITIVE.CREATE", "PB", kind="box", name="PartB", length=mm(10), width=mm(10), height=mm(10)),
    S("CAD.PRIMITIVE.CREATE", "PC", kind="box", name="PartC", length=mm(10), width=mm(10), height=mm(20)),
    S("CAD.PRIMITIVE.CREATE", "PD", kind="cylinder", name="PartD", radius=mm(3), height=mm(10)),
    S("CAD.ASSEMBLY.CREATE", "A" + t, name=A),
    S("CAD.ASSEMBLY.INSERT", "LA" + t, fix_first=False, assembly=A, source="PartA", name="LA" + t),
    S("CAD.ASSEMBLY.INSERT", "LB" + t, fix_first=False, assembly=A, source="PartB", name="LB" + t),
    S("CAD.ASSEMBLY.INSERT", "LD" + t, fix_first=False, assembly=A, source="PartD", name="LD" + t),
    S("CAD.ASSEMBLY.PLACE", "PlB" + t, target="LB" + t, position=[mm(37), mm(12), mm(4)]),
    S("CAD.ASSEMBLY.PLACE", "PlD" + t, target="LD" + t, position=[mm(-20), mm(0), mm(0)]),
    S("CAD.ASSEMBLY.GROUND", "G" + t, assembly=A, target="LA" + t),
    S("CAD.ASSEMBLY.JOINT.CREATE", "J" + t, assembly=A, joint_type="Distance", name="J" + t,
      reference1=f"{A}.LA{t}.Face2", reference2=f"{A}.LB{t}.Face1"),
    S("CAD.ASSEMBLY.JOINT.CREATE", "R" + t, assembly=A, joint_type="Revolute", name="R" + t,
      reference1=f"{A}.LA{t}.Face6", reference2=f"{A}.LD{t}.Face2"),
]
# The audit's gears joint: LD.Face1's axis runs through LA.Face6's centre, where R stands LD (coaxial connectors).
GR = S("CAD.ASSEMBLY.JOINT.CREATE", "GR" + t, assembly=A, joint_type="Gears", name="GR" + t, distance=mm(3),
       reference1=f"{A}.LA{t}.Face6", reference2=f"{A}.LD{t}.Face1")
# W2-E: after the guard GR cannot be made, so the audit's edit is driven on a working joint moved onto those refs.
EDIT = S("CAD.ASSEMBLY.JOINT.EDIT", "E" + t, assembly=A, suppressed=False, joint="GS" + t, distance2=mm(4),
         reference1=f"{A}.LA{t}.Face6", reference2=f"{A}.LD{t}.Face1")
# W2-E: the fault needs the two gear connectors on one axis. Gears on separate axes must still take distance2:
# LE turns on a second grounded base.
SEPARATE = [
    S("CAD.PRIMITIVE.CREATE", "PE", kind="cylinder", name="PartE", radius=mm(4), height=mm(10)),
    S("CAD.ASSEMBLY.INSERT", "LC" + t, fix_first=False, assembly=A, source="PartC", name="LC" + t),
    S("CAD.ASSEMBLY.INSERT", "LE" + t, fix_first=False, assembly=A, source="PartE", name="LE" + t),
    S("CAD.ASSEMBLY.PLACE", "PlC" + t, target="LC" + t, position=[mm(30), mm(-20), mm(0)]),
    S("CAD.ASSEMBLY.PLACE", "PlE" + t, target="LE" + t, position=[mm(-20), mm(20), mm(0)]),
    S("CAD.ASSEMBLY.GROUND", "GC" + t, assembly=A, target="LC" + t),
    S("CAD.ASSEMBLY.JOINT.CREATE", "RE" + t, assembly=A, joint_type="Revolute", name="RE" + t,
      reference1=f"{A}.LC{t}.Face6", reference2=f"{A}.LE{t}.Face2"),
    S("CAD.ASSEMBLY.JOINT.CREATE", "GS" + t, assembly=A, joint_type="Gears", name="GS" + t, distance=mm(3),
      reference1=f"{A}.LD{t}.Face1", reference2=f"{A}.LE{t}.Face1"),
    S("CAD.ASSEMBLY.JOINT.EDIT", "ES" + t, assembly=A, joint="GS" + t, distance2=mm(4)),
]

c = J.Client(OUT, checkpoints=False, reply_timeout=120)
log = []


def attempt(st, name):
    """One step in its own workflow: (ok, refusal text, alive). A dead server gives no reply."""
    rev = c.revision()
    c.tool("workflow_put", name=name, steps=[st], expected_revision=rev)
    try:
        out, err = c.tool("workflow_run", name=name, expected_revision=rev)
        text = json.dumps(out, default=str)
    except AssertionError as exc:  # no reply: the server died
        out, err, text = None, True, f"no reply: {exc}"
    ok = bool(isinstance(out, dict) and out.get("ok") and not err)
    alive = c.alive()
    log.append({"step": st["step_id"], "ok": ok, "alive": alive, "reply": text[:400]})
    print(f"    {st['step_id']}: ok={ok} alive={alive} {'' if ok else text[:300]}", flush=True)
    return ok, ("" if ok else text), alive


try:
    fixture_ok = all(attempt(st, f"s{i}")[0] for i, st in enumerate(STEPS))
    lane.check(fixture_ok, "fixture: parts, assembly, distance and revolute joints commit")
    if fixture_ok:
        ok, text, alive = attempt(GR, "gr")
        lane.check(alive, "the server survives the audit's coaxial Gears joint", f"exit code {c.process.poll()}")
        lane.check(not ok and "share an axis" in text, "the coaxial Gears joint is refused with the reason", text[:200])
    if fixture_ok and c.alive():
        sep_ok = all(attempt(st, f"sep{i}")[0] for i, st in enumerate(SEPARATE))
        lane.check(sep_ok and c.alive(), "Gears on separate axes: create, then JOINT.EDIT distance2=4 mm commits")
        ok, text, alive = attempt(EDIT, "edit")
        lane.check(alive, "the server survives JOINT.EDIT distance2=4 mm onto the coaxial references",
                   f"exit code {c.process.poll()}")
        if alive:
            lane.check(not ok and "share an axis" in text, "that edit is refused with the reason", text[:200])
            lane.check(bool(c.tool("session_status")[0]), "the server answers session_status afterwards")
finally:
    try:
        c.close()
    except Exception as exc:  # noqa: BLE001 - a dead server cannot be closed cleanly
        print(f"    close: {exc!r}", flush=True)
    srv = OUT / "server.log"
    tail = srv.read_text(errors="replace")[-800:] if srv.exists() else ""
    print("    server.log tail: " + tail.replace("\n", " | ")[-600:], flush=True)
    (OUT / "steps.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
