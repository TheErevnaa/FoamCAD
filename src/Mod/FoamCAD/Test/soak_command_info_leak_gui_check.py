# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1674 (PLAN-021 SOAK round 2): Gui.Command.getInfo() must not leak its strings.

CommandPy::getInfo (src/Gui/CommandPyImp.cpp) stored seven new strings with PyDict_SetItemString, which does not
steal the reference, so every call leaked seven str objects.  The ribbon calls it for each button's tooltip on every
document change (~250 calls per new/close cycle, Gui/ribbon.py _rich_tip), and during an airliner open/close the
leaked strings were scattered through the pymalloc arenas the airliner churns, pinning them: the live soak grew
~10 MiB/cycle of 1 MiB python314.dll-owned allocations (SOAK/r2/airliner14/census.json).  tracemalloc located the
survivors at ribbon.py `info = command.getInfo()` (SOAK/r2/newdoc40_tm/output.txt).

Run: python Distribution/gui_evidence.py --script Test/soak_command_info_leak_gui_check.py
"""
import gc
import sys

import FoamGui as Gui

CALLS = 2000
failed = []


def check(label, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + (" -- " + str(detail) if detail else ""), flush=True)
    if not ok:
        failed.append(label)


def main():
    command = Gui.Command.get("Std_New")
    check("Std_New is registered", command is not None)
    if command is None:
        return 1
    info = command.getInfo()
    text = info["menuText"]
    control = {"menuText": "".join(["&New", " Document"])}  # owned the same way: the dict and one local
    ref = control["menuText"]
    check("a returned string is owned by the dict only (same count as a control string)",
          sys.getrefcount(text) == sys.getrefcount(ref),
          "refcount %d, control %d (%r)" % (sys.getrefcount(text), sys.getrefcount(ref), text))
    del info, text, control, ref
    for _ in range(50):  # warm any first-call caches
        command.getInfo()
    gc.collect()
    before = sys.getallocatedblocks()
    for _ in range(CALLS):
        command.getInfo()
    gc.collect()
    grown = sys.getallocatedblocks() - before
    check("%d getInfo() calls leave no Python blocks behind" % CALLS, grown < 100,
          "%+d blocks (%.1f per call)" % (grown, grown / CALLS))
    print("COMMAND INFO LEAK: %d failed" % len(failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "soak_command_info_leak_gui_check"):
    sys.exit(main())
