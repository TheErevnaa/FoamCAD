# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1731 (W4 H-9): make the FoamCAD main window the foreground application before OS-level input.

A check that sends real input (``keybd_event`` Esc, ``mouse_event`` clicks) or reads the global key state is only
meaningful while FoamCAD is the active application. ``QWidget.activateWindow`` alone is refused by Windows when
another process owns the foreground (the foreground lock), which is what made the real-input cancel and undo checks
fail whenever a terminal or another window was in front. ``bring_to_front`` tries, in order: Qt activation, the
Alt key tap that lifts the lock, ``AttachThreadInput`` to the foreground thread plus ``SetForegroundWindow``, and
minimise/restore. It returns ``(ok, detail)``; ``ok`` is read back from ``QGuiApplication.applicationState()`` and
``GetForegroundWindow``, never assumed. A caller that gets ``False`` must say so and not run a real-input step.

The Alt tap is an operating-system key press. Under Distribution/gui_evidence.py a check that uses this module (or
sends any real key) declares ``GUI_EVIDENCE_REAL_KEYS = True`` at module level; otherwise the session drops such keys
and its verdict is INCONCLUSIVE (BUG-2553 round 9).
"""
from __future__ import annotations

import time


def _pump(app, ms: int) -> None:
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.01)


def foreground_state(window) -> dict:
    """The facts: Qt's application state, whether the window is active, and the OS foreground window id."""
    from PySide6 import QtCore, QtGui

    state = {"app_active": QtGui.QGuiApplication.applicationState() == QtCore.Qt.ApplicationActive,
             "window_active": bool(window.isActiveWindow()), "os_foreground_is_window": None}
    try:
        import ctypes

        ctypes.windll.user32.GetForegroundWindow.restype = ctypes.c_void_p
        state["os_foreground_hwnd"] = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        state["window_hwnd"] = int(window.winId())
        state["os_foreground_is_window"] = state["os_foreground_hwnd"] == state["window_hwnd"]
    except (AttributeError, OSError, ImportError):
        pass
    return state


def bring_to_front(window, timeout_s: float = 4.0) -> tuple[bool, dict]:
    """Bring ``window`` to the front and verify it; returns (active, state + the steps that were needed)."""
    from PySide6 import QtCore, QtWidgets

    app = QtWidgets.QApplication.instance()
    steps = []
    state = foreground_state(window)
    deadline = time.perf_counter() + timeout_s
    attempt = 0
    while time.perf_counter() < deadline:
        if state["app_active"] and state["window_active"] and state["os_foreground_is_window"] is not False:
            break
        attempt += 1
        if window.isMinimized():
            window.setWindowState(window.windowState() & ~QtCore.Qt.WindowMinimized)
            steps.append("restore")
        window.show()
        window.raise_()
        window.activateWindow()
        steps.append("qt")
        _pump(app, 150)
        state = foreground_state(window)
        if state["app_active"] and state["window_active"] and state["os_foreground_is_window"] is not False:
            break
        try:
            import ctypes

            user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
            user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            hwnd = int(window.winId())
            user32.keybd_event(0x12, 0, 0, 0)  # an Alt tap lifts the foreground lock for this process
            user32.keybd_event(0x12, 0, 2, 0)
            steps.append("alt-tap")
            front = user32.GetForegroundWindow()
            front_thread = user32.GetWindowThreadProcessId(front, None) if front else 0
            ours = kernel32.GetCurrentThreadId()
            attached = bool(front_thread and front_thread != ours and user32.AttachThreadInput(front_thread, ours, True))
            try:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                steps.append("attach+SetForegroundWindow" if attached else "SetForegroundWindow")
            finally:
                if attached:
                    user32.AttachThreadInput(front_thread, ours, False)
        except (AttributeError, OSError, ImportError) as exc:
            steps.append("win32 unavailable: %s" % exc)
        _pump(app, 250)
        state = foreground_state(window)
        if attempt == 3 and not (state["app_active"] and state["window_active"]):
            window.showMinimized()
            _pump(app, 200)
            window.showNormal()
            steps.append("minimise+restore")
            _pump(app, 300)
            state = foreground_state(window)
    state = dict(state, steps=steps, attempts=attempt)
    return bool(state["app_active"] and state["window_active"] and state["os_foreground_is_window"] is not False), state
