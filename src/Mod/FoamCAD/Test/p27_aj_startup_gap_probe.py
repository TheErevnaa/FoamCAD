# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AJ (BUG-4100): the longest GUI-thread gap of a FoamCAD start, measured from outside the process.

Host side, plain CPython (Windows). Run it beside a ``gui_evidence`` session of
``Test/p27_aj_stylesheet_once_gui_check.py``::

    python Test/p27_aj_startup_gap_probe.py --exe-dir <build>/bin --out <dir> [--wait 600]

It waits for a new ``FoamCAD.exe`` from ``--exe-dir`` (never one started before it), then sends ``WM_NULL`` to a
top-level window of that process every 10 ms with ``SendMessageTimeoutW``. A sent message is only answered when
the GUI thread services its message queue, so each round trip's length is how long the thread was blocked; nothing
runs inside FoamCAD. Start-up is everything before the check's ``script_start.txt`` stamp. It writes
``<out>/startup_gaps.json``: the longest gap, the five longest with their offsets from the first window, and the
pings in total. With CPython 3.14 it also samples the Python stacks of the process every ~5 ms from outside
(``_remote_debugging``, ReadProcessMemory only, as ``Gui/native_stacks.py`` does) and adds up, per FoamCAD
start-up step, the time the samples spent in it (``in_frames_ms``).
"""
import argparse
import ctypes
import json
import os
import threading
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WM_NULL = 0
SMTO_NORMAL = 0
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.SendMessageTimeoutW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                       wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


def foamcad_pids(exe_dir):
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    found = set()
    ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        if entry.szExeFile.lower() == "foamcad.exe":
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, entry.th32ProcessID)
            if handle:
                size = wintypes.DWORD(1024)
                path = ctypes.create_unicode_buffer(1024)
                if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                    if os.path.normcase(os.path.dirname(path.value)) == os.path.normcase(exe_dir):
                        found.add(entry.th32ProcessID)
                kernel32.CloseHandle(handle)
        ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    kernel32.CloseHandle(snap)
    return found


def windows_of(pid):
    hits = []

    def each(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            hits.append(hwnd)
        return True

    user32.EnumWindows(EnumWindowsProc(each), 0)
    return hits


#: (file name, function) of the start-up steps whose sampled time is reported
WATCH = (("InitGui.py", "install_widgets"), ("ribbon.py", "install_ribbon"), ("accessibility.py", "apply"),
         ("dock_style.py", "install_checkbox_contrast"))


def sample(pid, stop, out):
    """Python stacks of *pid* every ~5 ms until *stop*; ``out`` gets (wall time, [[file, line, func]...]) lists."""
    try:
        import _remote_debugging
        unwinder = _remote_debugging.RemoteUnwinder(pid, all_threads=True)
    except Exception as exc:  # noqa: BLE001 - no sampler on an older Python or a gone process
        out.append(("error", repr(exc)))
        return
    while not stop.is_set():
        try:
            every = unwinder.get_stack_trace()
        except Exception:  # noqa: BLE001 - a read can race a frame push; the next one is fine
            time.sleep(0.002)
            continue
        now = time.time()
        for thread in every:
            frames = [(os.path.basename(f.filename), f.lineno, f.funcname) for f in thread.frame_info]
            if frames:
                out.append((now, frames))
        time.sleep(0.005)


def attribute(samples, until):
    """Sampled ms per WATCH step (a sample counts for each step on its stack), and the busiest innermost
    accessibility/dock_style/ribbon lines."""
    rows = [s for s in samples if s[0] != "error" and (until is None or s[0] < until)]
    totals, lines = {}, {}
    for i, (when, frames) in enumerate(rows):
        step = (rows[i + 1][0] - when) if i + 1 < len(rows) else 0.0
        step = min(step, 0.05) * 1000.0  # a gap in sampling is not time spent in the frame
        for name, func in WATCH:
            if any(f[0] == name and (f[2] == func or f[2].endswith("." + func)) for f in frames):
                totals["%s:%s" % (name, func)] = totals.get("%s:%s" % (name, func), 0.0) + step
        for f in frames:  # innermost first
            if f[0] in ("accessibility.py", "dock_style.py", "ribbon.py"):
                key = "%s:%d %s" % f
                lines[key] = lines.get(key, 0.0) + step
                break
    top = sorted(lines.items(), key=lambda kv: -kv[1])[:12]
    return ({k: round(v, 1) for k, v in totals.items()}, [[k, round(v, 1)] for k, v in top],
            len(rows), [s[1] for s in samples if s[0] == "error"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--wait", type=float, default=600.0)
    args = parser.parse_args()
    exe_dir = os.path.abspath(args.exe_dir)
    stamp_file = os.path.join(args.out, "script_start.txt")
    if os.path.exists(stamp_file):
        os.remove(stamp_file)
    old = foamcad_pids(exe_dir)
    deadline = time.time() + args.wait
    pid = None
    while pid is None and time.time() < deadline:
        new = foamcad_pids(exe_dir) - old
        pid = min(new) if new else None
        time.sleep(0.05)
    if pid is None:
        raise SystemExit("no new FoamCAD.exe from %s" % exe_dir)
    hwnd = None
    while hwnd is None and time.time() < deadline:
        found = windows_of(pid)
        hwnd = found[0] if found else None
        time.sleep(0.005)
    first = time.time()
    stop, samples = threading.Event(), []
    sampler = threading.Thread(target=sample, args=(pid, stop, samples), daemon=True)
    sampler.start()
    pings = []  # (wall start, ms)
    result = ctypes.c_size_t()
    while time.time() < deadline and not os.path.exists(stamp_file):
        start, t0 = time.time(), time.perf_counter()
        if not user32.SendMessageTimeoutW(hwnd, WM_NULL, 0, 0, SMTO_NORMAL, 120000, ctypes.byref(result)):
            found = windows_of(pid)  # the window went away (a splash): ping another one of the process
            if not found:
                break
            hwnd = found[0]
            continue
        took = (time.perf_counter() - t0) * 1000.0
        shown = sum(1 for h in windows_of(pid) if user32.IsWindowVisible(h))
        pings.append((start, took, shown))
        time.sleep(0.01)
    script_start = float(open(stamp_file).read()) if os.path.exists(stamp_file) else None
    stop.set()
    sampler.join(5)
    in_frames, busiest, sampled, errors = attribute(samples, script_start)
    startup = [p for p in pings if script_start is None or p[0] < script_start]
    longest = sorted(startup, key=lambda p: -p[1])[:5]
    report = {
        "pid": pid, "pings": len(startup),
        "startup_s": (script_start - first) if script_start else None,
        "in_frames_ms": in_frames, "busiest_lines_ms": busiest, "samples": sampled, "sampler_error": errors,
        "longest_gap_ms": round(longest[0][1], 1) if longest else None,
        "top5": [{"at_s": round(p[0] - first, 2), "ms": round(p[1], 1), "visible_windows": p[2]} for p in longest],
        # when the number of visible windows of the process changed (splash, main window, dialogs)
        "visible": [{"at_s": round(p[0] - first, 2), "n": p[2]} for i, p in enumerate(startup)
                    if i == 0 or p[2] != startup[i - 1][2]],
    }
    with open(os.path.join(args.out, "startup_gaps.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
