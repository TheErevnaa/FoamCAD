# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2653: read FoamCAD's compiled modules into the OS file cache off the GUI thread, once, at GUI start.

Most ribbon commands import their module on the first click (`commands_context._ui`, `panel_query`, ...). On b8 that
first import read its .pyc files on the GUI thread: `commands_context._ui` took 2007 ms (FileLoader.get_data, disk
99.9 % busy behind another process), QueryCapabilities 935 ms on its first click only. Here a daemon thread with
background I/O priority reads every .pyc and every module source once, so the import on the click finds them in the
cache. The source too (G1 r11): with PySide6 loaded, its import hook (shibokensupport feature_imported ->
inspect.getsource) reads each newly imported module's .py text as well as the .pyc. Nothing is imported or executed here: the thread only reads bytes (the GIL is released while it waits).
No Qt; plain CPython can run it.
"""
from __future__ import annotations

import os
import sys
import threading
import time

#: The package folders whose modules are imported lazily by the GUI (Test and Distribution are not).
FOLDERS = ("Gui", "foamcad", "Host")
#: Evidence: one (files, bytes, seconds) entry per finished prefetch run.
PREFETCHED: list = []
_STARTED = [None]
_CHUNK = 1 << 20


def module_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def module_files(root, tag=None):
    """(source, compiled-or-None) for every .py under `root`'s FOLDERS: the .pyc of this interpreter's cache tag
    when it exists, else None (the source itself is then what an import reads)."""
    tag = tag or sys.implementation.cache_tag
    for folder in FOLDERS:
        for path, dirs, files in os.walk(os.path.join(root, folder)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                if name.endswith(".py"):
                    compiled = os.path.join(path, "__pycache__", "%s.%s.pyc" % (name[:-3], tag))
                    yield os.path.join(path, name), (compiled if os.path.isfile(compiled) else None)


def _background_io():
    """Windows: this thread's I/O at background priority, so the prefetch never queues ahead of the GUI's reads."""
    if os.name != "nt":
        return
    try:
        import ctypes  # noqa: PLC0415

        kernel = ctypes.windll.kernel32
        kernel.SetThreadPriority(kernel.GetCurrentThread(), 0x00010000)   # THREAD_MODE_BACKGROUND_BEGIN
    except Exception:  # noqa: BLE001 - a priority hint only
        pass


def prefetch(root=None) -> tuple:
    """Read every module's .pyc (when there is one) and its source. Returns (files read, bytes, s)."""
    start, files, size = time.monotonic(), 0, 0
    for source, compiled in module_files(root or module_root()):
        for path in (compiled, source):
            if path is None:
                continue
            try:
                with open(path, "rb") as handle:
                    while True:
                        chunk = handle.read(_CHUNK)
                        if not chunk:
                            break
                        size += len(chunk)
                files += 1
            except OSError:
                continue
    result = (files, size, round(time.monotonic() - start, 3))
    PREFETCHED.append(result)
    return result


def start(root=None):
    """Start the prefetch thread once per process; returns it."""
    if _STARTED[0] is None:
        def run():
            _background_io()
            prefetch(root)

        _STARTED[0] = threading.Thread(target=run, name="foamcad-import-prefetch", daemon=True)
        _STARTED[0].start()
    return _STARTED[0]
