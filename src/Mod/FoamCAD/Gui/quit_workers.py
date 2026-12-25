# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2265: stop every worker process the application owns when it quits.

The per-document scheduler pools (`job_host`) and the Save driver's private pool (`save_driver`) are children of the
GUI process; nothing stopped them at quit, so FoamCAD.exe stayed alive after its window closed. Pure Python (no Qt),
so the plain-CPython tests exercise it."""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback

# (module, holder attribute): the holders are one-element lists that stay None until the subsystem is first used
_HOLDERS = (("Gui.job_host", "_HOST"), ("Gui.save_driver", "_DRIVER"))


def stop_workers(modules=None) -> list:
    """Call `shutdown()` on each subsystem that was started; a fault in one never blocks the others.

    `modules` maps module name to module (default `sys.modules`: an unloaded subsystem has nothing to stop).
    Returns the error strings (empty when all stopped)."""
    modules = sys.modules if modules is None else modules
    errors = []
    saves = getattr(modules.get("Gui.save_driver"), "_DRIVER", None)
    if saves and saves[0] is not None:
        try:
            saves[0].finish_saves()    # BUG-5022: a Save under way needs its worker to the end
        except Exception as exc:  # noqa: BLE001
            errors.append("Gui.save_driver: %s: %s" % (type(exc).__name__, exc))
    for name, attr in _HOLDERS:
        holder = getattr(modules.get(name), attr, None)
        instance = holder[0] if holder else None
        if instance is None:
            continue
        try:
            instance.shutdown()
        except Exception as exc:  # noqa: BLE001 - quitting must not be blocked by one subsystem's fault
            errors.append("%s: %s: %s" % (name, type(exc).__name__, exc))
        finally:
            holder[0] = None
    return errors


def exit_watchdog(seconds: float, exit_now=os._exit, log=None, sleep=time.sleep) -> threading.Thread:
    """BUG-4481: end the process `seconds` from now if it is still alive: app_quit has ended the event loop, so
    only a shutdown step or a thread that never ends can still hold it. Every thread's Python stack goes to
    `log` (default: the fault log Init.py opened) first, so the holder is named. A daemon thread: a process
    that ends in time takes it along."""
    def run():
        sleep(seconds)
        out = log if log is not None else getattr(sys.modules.get("FoamApp"), "__foamcad_fault_log__", None)
        if out is not None:
            try:
                names = {thread.ident: thread.name for thread in threading.enumerate()}
                out.write("=== %s pid %d: still alive %.0f s after app_quit ended the event loop; ending it. "
                          "Python stacks of every thread\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(),
                                                                seconds))
                for ident, frame in sys._current_frames().items():
                    out.write("--- thread %s %s\n%s" % (ident, names.get(ident, ""),
                                                      "".join(traceback.format_stack(frame))))
                out.flush()
            except Exception:  # noqa: BLE001 - the process ends either way
                pass
        exit_now(0)

    thread = threading.Thread(target=run, name="FoamCAD-quit-watchdog", daemon=True)
    thread.start()
    return thread
