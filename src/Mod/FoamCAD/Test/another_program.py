# SPDX-License-Identifier: LGPL-2.1-or-later
"""Not a check itself: puts another program's window in front of FoamCAD's, for the checks of what FoamCAD does while
its own window is not the active one (BUG-4927, BUG-4975)."""
import contextlib
import os
import subprocess
import sys

import FoamGui as Gui

#: A message box, no Qt window: a second Qt program does not find its platform plugin on every machine. 0x10000 is
#: MB_SETFOREGROUND; it closes itself after a minute.
OTHER = ("import ctypes; ctypes.windll.user32.MessageBoxTimeoutW(None, 'FoamCAD check: other program', "
         "'FoamCAD check', 0x10000, 0, 60000)")


@contextlib.contextmanager
def another_program(check, settle):
    """Another program's window in the foreground; gives the call that puts it there again."""
    import ctypes
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    pythons = [os.path.join(sys.exec_prefix, *part, "python.exe") for part in ((), ("bin",))]
    python = next(p for p in pythons if os.path.exists(p))
    for attempt in range(3):  # a third program in front at that moment keeps Windows from bringing this one forward
        program = subprocess.Popen([python, "-c", OTHER])
        for _ in range(50):
            settle(200)
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(ctypes.c_void_p(user32.GetForegroundWindow()), ctypes.byref(pid))
            if pid.value == program.pid:
                break
        else:
            if attempt < 2:
                program.terminate()  # started above
                program.wait(10)
                Gui.getMainWindow().activateWindow()
                settle(1000)
                continue
        break
    try:
        # Windows lets the box in front only when FoamCAD was there; with a third program in front that one serves
        inactive = pid.value not in (0, os.getpid()) and not Gui.getMainWindow().isActiveWindow()
        if not check(inactive, "set-up: another program is in front (foreground pid %d, program %d, exit %s)"
                     % (pid.value, program.pid, program.poll())):
            raise RuntimeError("no other program in front")
        other = ctypes.c_void_p(user32.GetForegroundWindow())

        def forward():
            user32.SetForegroundWindow(other)
            settle(500)
        yield forward
    finally:
        program.terminate()  # started above
        program.wait(10)
