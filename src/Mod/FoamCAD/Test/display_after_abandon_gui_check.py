# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2275: CAD.DISPLAY.SET keeps working after the GUI module left sys.modules.

Run: python Distribution/gui_evidence.py --script Test/display_after_abandon_gui_check.py

Reproduction attempt: remove FoamGui from sys.modules (the one state that makes every DocumentObject.ViewObject
None while the GUI is up) and read ViewObject; then run an agent request through the owner-thread envelope, which
puts the module back, and set the display through the facade. Records whether ViewObject really goes None.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import time
from pathlib import Path

import FoamApp
import FoamGui
import Part
from PySide6 import QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import agent_session  # noqa: E402
from Gui.commands import invoke  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)


def main():
    doc = FoamApp.newDocument("Bug2275")
    box = doc.addObject("Part::Feature", "Box")
    box.Shape = Part.makeBox(20, 20, 20)
    doc.recompute()
    for _ in range(20):
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)
    check("baseline: the view provider exists", box.ViewObject is not None)
    agent_session.ensure_gui_module()  # remembers the module

    saved = sys.modules.pop("FoamGui")
    try:
        gone = box.ViewObject is None
        print("[INFO] ViewObject with FoamGui out of sys.modules: %s" % ("None" if gone else "still present"), flush=True)
        outcome = {}
        envelope = {"callback": lambda: outcome.setdefault("view", box.ViewObject is not None),
                    "done": __import__("threading").Event(), "lock": __import__("threading").Lock()}
        agent_session._run_envelope(envelope)
        check("an owner-thread request restores the module first", outcome.get("view") is True and "FoamGui" in sys.modules)
    finally:
        sys.modules.setdefault("FoamGui", saved)
    receipt = _settled(invoke("CAD.DISPLAY.SET", objects=["Box"], deviation=0.1))
    check("CAD.DISPLAY.SET commits", receipt is not None and getattr(receipt, "succeeded", False),
          getattr(receipt, "message", ""))
    FoamApp.closeDocument(doc.Name)
    print("DISPLAY AFTER ABANDON GUI: %d pass, %d fail" % (passed, failed), flush=True)
    if failed:
        raise RuntimeError("display_after_abandon_gui_check failed")


main()
