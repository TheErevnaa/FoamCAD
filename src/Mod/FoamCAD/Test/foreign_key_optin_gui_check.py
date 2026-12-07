# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2553 round 9: a check that declares real input gets its operating-system keys, and the session can PASS.

Run with ``Distribution/gui_evidence.py --script Test/foreign_key_optin_gui_check.py``. The same real 'q' as
foreign_key_guard_gui_check (SendInput, only while FoamCAD's main window is the foreground window), but this check
declares it, so the key must arrive in the field and the session's ``os_keys`` count it as expected, not foreign.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from os_key_inject import press_into_own_field  # noqa: E402

GUI_EVIDENCE_REAL_KEYS = True


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    return ok


sent, text, detail = press_into_own_field()
check(sent, "one real key press was sent into FoamCAD's own field (%s)" % detail)
check(text == "q", "the declared operating-system key reached the field (field %r)" % text)
