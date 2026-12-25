# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5068: closing a document gives back the scene nodes of its sketches and PartDesign previews.

Every sketch kept one SoBrepEdgeSet and one SoBrepPointSet, every PartDesign preview one SoBrepPointSet for the rest
of the session: SoFCShape makes them with `new`, and its subclasses never put them in a scene. They are counted here
on the process heap by the address of their class table.

Run: python Distribution/gui_evidence.py --script Test/bug5068_kept_nodes_gui_check.py
"""
import collections
import ctypes
import gc
import os
import sys
from ctypes import wintypes

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import FoamApp as App
import FoamGui as Gui
import Part
import _heapblocks
import _qt_live  # noqa: F401
from PySide6 import QtTest

SKETCHES = 10
CYCLES = 3
NODES = {"SoBrepEdgeSet": "??_7SoBrepEdgeSet@PartGui@@6B@", "SoBrepPointSet": "??_7SoBrepPointSet@PartGui@@6B@"}
failed = []


def check(ok, what, detail=""):
    print("[%s] %s -- %s" % ("PASS" if ok else "FAIL", what, detail), flush=True)
    if not ok:
        failed.append(what)


def tables():
    """{address of the class table: class name}"""
    win = ctypes.WinDLL("kernel32", use_last_error=True)
    win.GetModuleHandleW.restype = wintypes.HMODULE
    win.GetProcAddress.argtypes, win.GetProcAddress.restype = [wintypes.HMODULE, ctypes.c_char_p], ctypes.c_void_p
    module = win.GetModuleHandleW("PartGui.pyd")
    return {win.GetProcAddress(module, symbol.encode()): name for name, symbol in NODES.items()}


def living(table):
    """How many nodes of each class the process heap holds.

    No other Python thread may run while the heap is locked: it would wait for the heap with the GIL in hand, and
    this thread for the GIL. So the switch interval is raised first, and the pause lets a waiting thread see it."""
    k = _heapblocks.k
    heap = (wintypes.HANDLE * 1)()
    k.GetProcessHeaps(1, heap)
    out = collections.Counter()
    entry = _heapblocks.PHE()
    read = ctypes.c_uint64.from_address
    with _heapblocks.no_switch():
        k.HeapLock(heap[0])
        try:
            while k.HeapWalk(heap[0], ctypes.byref(entry)):
                if entry.wFlags & 0x4 and entry.cbData >= 8:
                    name = table.get(read(entry.lpData).value)
                    if name:
                        out[name] += 1
        finally:
            k.HeapUnlock(heap[0])
    return out


def cycle():
    doc = App.newDocument("KeptNodes")
    for k in range(SKETCHES):
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        at = [App.Vector(20 * k + x, y, 0) for x, y in ((0, 0), (10, 0), (10, 10), (0, 10), (0, 0))]
        sketch.addGeometry([Part.LineSegment(a, b) for a, b in zip(at, at[1:])], False)
    body = doc.addObject("PartDesign::Body", "Body")
    body.newObject("PartDesign::AdditiveBox", "Box")
    doc.recompute()
    Gui.SendMsgToActiveView("ViewFit")
    QtTest.QTest.qWait(500)
    App.closeDocument(doc.Name)
    QtTest.QTest.qWait(500)
    gc.collect()


try:
    cycle()  # the first one also makes what stays for the session
    table = tables()
    check(len(table) == len(NODES) and all(table), "the class tables are found", sorted(table.values()))
    before = living(table)
    for _ in range(CYCLES):
        cycle()
    after = living(table)
    for name, what in (("SoBrepEdgeSet", "edge sets of %d sketches" % SKETCHES),
                       ("SoBrepPointSet", "point sets of %d sketches and a PartDesign box" % SKETCHES)):
        check(after[name] <= before[name], "the %s go when the document closes" % what,
              "%s: %d -> %d after %d more documents" % (name, before[name], after[name], CYCLES))
except Exception:  # noqa: BLE001
    import traceback
    check(False, "the check ran to its end", traceback.format_exc())
print("SUMMARY bug5068_kept_nodes_gui_check: %s" % ("%d failed" % len(failed) if failed else "all passed"), flush=True)
