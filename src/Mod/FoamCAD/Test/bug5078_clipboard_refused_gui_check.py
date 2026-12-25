# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5078: "can Paste be used" is asked at every update of the commands; it must not wait for the clipboard.

    python Distribution/gui_evidence.py --script Test/bug5078_clipboard_refused_gui_check.py

A thread of this check puts a text (or the copied box again) on the clipboard and keeps the clipboard open for a few
seconds, as a remote-desktop tool may: Windows then refuses it to everybody else, as it does while the session is
locked. Measured meanwhile: the question itself, and the longest standstill of the window while the selection changes
and a new document opens. Without a refusal: Paste is on after a copy of an object, off for a text.
"""
import ctypes
import sys
import threading
import time
import traceback
from ctypes import wintypes as W

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets

ASK_MS = 50.0       # one question; 0.6 s before the fix
STANDSTILL_MS = 400.0
u32, k32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
u32.OpenClipboard.argtypes = (W.HWND,)
u32.CreateWindowExW.restype = W.HWND
u32.CreateWindowExW.argtypes = (W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
u32.SetClipboardData.argtypes = (W.UINT, ctypes.c_void_p)
k32.GlobalAlloc.restype = k32.GlobalLock.restype = ctypes.c_void_p
k32.GlobalAlloc.argtypes = (W.UINT, ctypes.c_size_t)
k32.GlobalLock.argtypes = k32.GlobalUnlock.argtypes = (ctypes.c_void_p,)
counts = {"pass": 0, "fail": 0}


def check(label, ok, detail=""):
    counts["pass" if ok else "fail"] += 1
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def pump(ms):
    """Let the window work for ``ms``; the longest single turn in ms."""
    end, longest = time.perf_counter() + ms / 1000.0, 0.0
    while time.perf_counter() < end:
        began = time.perf_counter()
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 20)
        longest = max(longest, time.perf_counter() - began)
        time.sleep(0.005)
    return longest * 1000.0


class Held:
    """The clipboard kept open by another thread; ``formats``: put these (name or number) on it first."""

    def __init__(self, formats):
        self.formats, self.ready, self.end = formats, threading.Event(), threading.Event()
        self.opened = False
        self.thread = threading.Thread(target=self._hold, daemon=True)

    def _hold(self):
        # opened for a window of its own (never shown): without one Windows lets every thread of the process in
        window = u32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, W.HWND(-3), None, None, None)
        for _ in range(100):
            if window and u32.OpenClipboard(window):
                self.opened = True
                break
            time.sleep(0.05)
        if self.opened:
            u32.EmptyClipboard()
            for form in self.formats:
                memory = k32.GlobalAlloc(0x0042, 16)
                ctypes.memmove(k32.GlobalLock(memory), "text\0".encode("utf-16-le"), 10)
                k32.GlobalUnlock(memory)
                u32.SetClipboardData(form if isinstance(form, int) else u32.RegisterClipboardFormatW(form), memory)
        self.ready.set()
        self.end.wait(30)
        if self.opened:
            u32.CloseClipboard()

    def __enter__(self):
        self.thread.start()
        end = time.perf_counter() + 10
        while not self.ready.is_set() and time.perf_counter() < end:
            pump(20)  # the owner until now is this thread's window: emptying the clipboard asks it
        return self

    def __exit__(self, *_):
        self.end.set()
        self.thread.join(5)


def refused():
    if u32.OpenClipboard(None):
        u32.CloseClipboard()
        return False
    return True


def ask():
    """(answer, longest of five questions in ms)."""
    times = []
    for _ in range(5):
        began = time.perf_counter()
        answer = bool(FoamGui.Command.get("Std_Paste").isActive())
        times.append((time.perf_counter() - began) * 1000.0)
    return answer, max(times)


def run():
    doc = FoamApp.newDocument("Bug5078")
    box, other = doc.addObject("Part::Box", "Box"), doc.addObject("Part::Box", "Other")
    doc.recompute()
    pump(3000)
    QtWidgets.QApplication.clipboard().setText("a text")
    pump(300)
    check("a text on the clipboard: Paste is off", ask()[0] is False)
    FoamGui.Selection.addSelection(box)
    FoamGui.runCommand("Std_Copy")
    pump(1000)
    answer, _ = ask()
    check("a copied object: Paste is on", answer is True)
    if u32.OpenClipboard(None):
        there = [bool(u32.IsClipboardFormatAvailable(u32.RegisterClipboardFormatW(name))) for name in (
            "application/x-documentobject", "application/x-documentobject-x", "application/x-documentobject-file",
            "application/x-documentobject-x-file")]
        u32.CloseClipboard()
        check("Windows lists the copied object under its MIME name", any(there), str(there))
    count = len(doc.Objects)
    FoamGui.runCommand("Std_Paste")
    pump(1500)
    check("Paste makes the copy", len(doc.Objects) == count + 1, "%d objects, then %d" % (count, len(doc.Objects)))

    calm = []
    for i in range(4):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection((box, other)[i % 2])
        calm.append(pump(700))
    for what, formats, expected in (("a text", [13], False), ("an object", ["application/x-documentobject"], True)):
        with Held(formats) as held:
            check("%s, the clipboard kept open by another thread: Windows refuses it" % what, held.opened and refused())
            answer, longest = ask()
            check("%s, clipboard refused: the answer is right (%s)" % (what, expected), answer is expected, str(answer))
            check("%s, clipboard refused: the question does not wait" % what, longest < ASK_MS,
                  "%.1f ms, limit %g" % (longest, ASK_MS))
            turns = []
            for i in range(4):
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection((box, other)[i % 2])
                turns.append(pump(700))
            check("%s, clipboard refused: a selection change does not stop the window" % what,
                  max(turns) < STANDSTILL_MS + max(calm),
                  "longest turns %s ms, before %s" % ([round(t) for t in turns], [round(t) for t in calm]))
            check("%s: refused to the end" % what, refused())
        pump(500)
    QtWidgets.QApplication.clipboard().setText("a text")
    pump(500)
    FoamGui.Selection.addSelection(box)
    FoamGui.runCommand("Std_Copy")
    pump(1000)
    check("a new copy after the refusal: Paste is on", ask()[0] is True)
    FoamApp.closeDocument(doc.Name)


try:
    run()
except Exception:  # noqa: BLE001 - the record says so
    check("the check ran to its end\n" + traceback.format_exc(), False)
print("BUG5078 %d pass, %d fail" % (counts["pass"], counts["fail"]))
sys.stdout.flush()
