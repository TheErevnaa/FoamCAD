# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2533: getMainWindow() must not leave objects behind on each call.

Run with ``Distribution/gui_evidence.py --script Test/main_window_wrapper_gui_check.py``.

MainWindowPy::createWrapper used to copy its 8 methods onto the window's wrapper on every call, so a caller
that asks for the main window often (ribbon.py does) grew by tuples and bound methods each time. This check:

1. Behaviour: the window is a QMainWindow, the same object on every call, with the 8 methods callable
   (getWindows, getWindowsOfType, setActiveWindow, getActiveWindow, addWindow, removeWindow, showHint, hideHint).
2. Flat counts: over a second batch of 1000 calls (the first batch is reported), gc.get_objects() counts by type, the methods' own names,
   sys.getallocatedblocks() and (on a debug Python) sys.gettotalrefcount() have not grown.
"""
import gc
import sys
import types
from collections import Counter

CALLS = 1000
METHODS = ("getWindows", "getWindowsOfType", "setActiveWindow", "getActiveWindow",
           "addWindow", "removeWindow", "showHint", "hideHint")
WATCHED = ("tuple", "builtin_function_or_method", "MainWindowPy", "PyCapsule", "method", "dict")
TYPE_SLACK = 5            # objects of one type that may appear once in 1000 calls (noise, not growth)
BLOCK_SLACK = 200         # allocated blocks: a leak of one block per call would be 1000


def main():
    import FoamGui
    from PySide6 import QtWidgets

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    first = FoamGui.getMainWindow()
    check("getMainWindow() is a QMainWindow", isinstance(first, QtWidgets.QMainWindow))
    check("getMainWindow() is the same object on every call", FoamGui.getMainWindow() is first)
    missing = [name for name in METHODS if not callable(getattr(first, name, None))]
    check("all 8 window methods are callable (missing %s)" % missing, not missing)
    windows = first.getWindows()
    check("getWindows() returns a list (%d views)" % len(windows), isinstance(windows, list))
    first.getActiveWindow()
    first.showHint(types.SimpleNamespace(message="BUG-2533 check", sequences=[]))  # an InputHint: message + sequences
    first.hideHint()
    held = first.getWindows
    del first

    def snapshot():
        gc.collect()
        objects = gc.get_objects()
        by_type = Counter(type(o).__name__ for o in objects)
        by_name = Counter("%s.%s" % (type(getattr(o, "__self__", None)).__name__, getattr(o, "__name__", None))
                          for o in objects if type(o).__name__ == "builtin_function_or_method")
        del objects
        refs = sys.gettotalrefcount() if hasattr(sys, "gettotalrefcount") else None
        return by_type, by_name, sys.getallocatedblocks(), refs

    for _ in range(20):                      # warm-up: first-call caches are not a per-call leak
        FoamGui.getMainWindow()
    def calls():
        for _ in range(CALLS):
            window = FoamGui.getMainWindow()
            del window

    # Two batches of 1000: one-off objects (b7 run: 13 weakref callbacks 'ReferenceType._destroy', made once by
    # something in the session, not per call) show in the first batch only; a per-call leak shows in both, 1000x.
    start = snapshot()
    calls()
    before = snapshot()
    first_batch = dict((before[0] - start[0]) + (before[1] - start[1]))
    print("[INFO] first batch of %d calls, new objects: %s, allocated blocks grew %d"
          % (CALLS, first_batch, before[2] - start[2]), flush=True)
    calls()
    after = snapshot()

    for name in WATCHED:
        grew = after[0][name] - before[0][name]
        check("%s objects after %d calls: %d -> %d (grew %d)" % (name, CALLS, before[0][name], after[0][name], grew),
              grew <= TYPE_SLACK)
    print("[INFO] builtin methods new after the calls: %s" % dict(after[1] - before[1]), flush=True)
    for name in METHODS:
        grew = sum(count for key, count in after[1].items() if key.endswith("." + name))             - sum(count for key, count in before[1].items() if key.endswith("." + name))
        check("%s bound methods after %d calls: grew %d" % (name, CALLS, grew),
              grew <= TYPE_SLACK)
    blocks = after[2] - before[2]
    check("allocated blocks after %d calls: %d -> %d (grew %d)" % (CALLS, before[2], after[2], blocks),
          blocks <= BLOCK_SLACK)
    if before[3] is None:
        print("[INFO] sys.gettotalrefcount is not available (release Python)", flush=True)
    else:
        refs = after[3] - before[3]
        check("total refcount after %d calls: grew %d" % (CALLS, refs), refs <= BLOCK_SLACK)

    check("a method taken before the calls still works", isinstance(held(), list))
    print("MAIN WINDOW WRAPPER GUI CHECK: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "main_window_wrapper_gui_check"):
    sys.exit(main())
