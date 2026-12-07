# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2553 round 9: an operating-system key that no check declared is dropped and recorded by gui_evidence.

Run with ``Distribution/gui_evidence.py --script Test/foreign_key_guard_gui_check.py``. This check does NOT declare
``GUI_EVIDENCE_REAL_KEYS``. It sends one real 'q' (SendInput, only after confirming FoamCAD's main window is the
operating system's foreground window) into a line edit of its own. The key must not reach the field, so this check
passes, and the session's verdict must be INCONCLUSIVE (rerun required) with the key in ``os_keys``: that verdict,
read from the evidence JSON, is the proof, not this check's PASS lines.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from os_key_inject import press_into_own_field  # noqa: E402


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    return ok


sent, text, detail = press_into_own_field()
check(sent, "one real key press was sent into FoamCAD's own field (%s)" % detail)
check(sent and text == "", "the undeclared operating-system key never reached the field (field %r)" % text)
print("FOREIGN KEY GUARD: expect the session verdict INCONCLUSIVE with 1 foreign key", flush=True)
