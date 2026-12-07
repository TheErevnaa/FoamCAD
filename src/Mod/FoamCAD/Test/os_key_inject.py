# SPDX-License-Identifier: LGPL-2.1-or-later
"""Helpers for the gui_evidence foreign-key checks (BUG-2553 round 9): one real key press into this session only.

`press_into_own_field` puts a line edit in front inside FoamCAD's own main window, confirms that the operating
system's foreground window IS this process's main window, and only then sends one key with ``SendInput`` (a real
operating-system key event with a scan code). If FoamCAD is not in front, nothing is sent: input must never reach
another window. Not a check itself (imported by foreign_key_guard_gui_check / foreign_key_optin_gui_check).
"""
import ctypes
import time
from ctypes import wintypes

VK_Q = 0x51


class _KeyInput(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _MouseInput(ctypes.Structure):  # sizes the union as Windows does (MOUSEINPUT is the largest member)
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _Union(ctypes.Union):
    _fields_ = [("ki", _KeyInput), ("mi", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _Union)]


def _pump(app, ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.01)


def _send_key(vk):
    user32 = ctypes.windll.user32
    scan = user32.MapVirtualKeyW(vk, 0)
    events = (_Input * 2)()
    for i, flags in enumerate((0, 2)):  # key down, KEYEVENTF_KEYUP
        events[i].type = 1  # INPUT_KEYBOARD
        events[i].u.ki = _KeyInput(vk, scan, flags, 0, 0)
    return user32.SendInput(2, events, ctypes.sizeof(_Input))


def press_into_own_field(vk=VK_Q):
    """``(sent, field_text, detail)``: one real key press while a line edit of FoamCAD's own window has focus."""
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    window.raise_()
    window.activateWindow()
    dock = QtWidgets.QDockWidget("Key guard probe", window)
    dock.setObjectName("FoamCADKeyGuardProbe")
    field = QtWidgets.QLineEdit(dock)
    dock.setWidget(field)
    window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
    dock.show()
    _pump(app, 300)
    field.setFocus(QtCore.Qt.OtherFocusReason)
    _pump(app, 300)
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    ours = int(window.winId())
    front = int(user32.GetForegroundWindow() or 0)
    detail = {"foreground_is_ours": front == ours, "focus_is_field": app.focusWidget() is field}
    sent = 0
    if detail["foreground_is_ours"] and detail["focus_is_field"]:
        sent = _send_key(vk)  # the foreground window is this process's main window: the key can only come here
    _pump(app, 800)
    text = field.text()
    dock.close()
    dock.deleteLater()
    _pump(app, 100)
    detail["sent_events"] = sent
    return bool(sent), text, detail
