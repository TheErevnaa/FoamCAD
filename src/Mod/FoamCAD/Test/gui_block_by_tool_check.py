# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2D.1 + 2D.5 + 2D.2a, run in Distribution/gui_evidence.py: the window never blocks.

    python Distribution/gui_evidence.py --script Test/gui_block_by_tool_check.py --timeout 900 --json <out.json>

Part A (2D.2a, first command): for a saved and an unsaved document, 5 runs each, a fresh document is opened, the
application pool's warmer is given until it holds a copy (`FOAMCAD_BLOCK_WARM_S`, default 20 s), and the time from
`invoke` of the first routed command to its committed result is measured, with the receipt's phase timings, the
copy kind the executor used (`sync_log`) and the queue wait. Gate: under 0.5 s in 5 of 5 runs, both kinds. Also
records each worker's idle memory (working set and private bytes, by pid).

Part B (2D.1 / 2D.5, every ribbon tool): each FoamCAD ribbon action (`ribbon_spec.iter_buttons`), on a box and on
the pavilion (`FOAMCAD_BLOCK_PAVILION`, default N:/FoamCAD/Pavilion_Handoff/Pavilion_Shell_vents50.step), is
clicked with a face, a body, an edge or nothing selected (the first that engages it); an Options card is then
committed with Enter. A 25 ms heartbeat timer measures the longest GUI turn from the click until the commit has
ended (undo step, card closed or status changed, and no routed command of the document still queued or running)
plus 0.5 s; the stall monitor's hang records and its stall events (turns over 100 ms, with their stages) in that
window are kept. A routed command still running after `FOAMCAD_BLOCK_COMMIT_S` (default 30) is cancelled, after
which the cancel's own turns are measured too, and the row says so (`routed`: settled / cancelled after N s), so a
long worker job costs the session at most that long and its adoption is either measured or named as not reached
(BUG-2349). Gate: no turn over 0.5 s. `FOAMCAD_BLOCK_CHUNK=k/n` takes every n-th action, `FOAMCAD_BLOCK_ONLY` a comma
list of substrings, `FOAMCAD_BLOCK_FIXTURES` (box,pavilion) the fixtures, `FOAMCAD_BLOCK_PARTS` (A,B) the parts.
`FOAMCAD_BLOCK_MATERIAL=steel` gives each fixture body a stock material card (mass properties, BUG-2658).

Short sessions: part B starts no new row after `FOAMCAD_BLOCK_BUDGET_S` seconds (default 240) and prints how many
rows are left; the next session resumes from the results file, so the GUI lock is held a few minutes at a time.
Run part A once (`FOAMCAD_BLOCK_PARTS=A`), then repeat `FOAMCAD_BLOCK_PARTS=B` until it prints "part B: 0 rows left".
Each session counts only the rows it ran, so it also FAILs on every row an earlier session of the same results
file failed, by name (BUG-3532); rerun such a row with `FOAMCAD_BLOCK_ONLY` and a fresh `FOAMCAD_BLOCK_OUT`.

Attribution (BUG-2349): the rows in `FOAMCAD_BLOCK_ATTRIBUTE` (default FoamCAD_MoveFace|box and
FoamCAD_DirectCombineMerge|pavilion) run with every function of the tool-path modules (`ATTRIBUTE_MODULES`) timed as a
stall-monitor stage ("blockcheck" owner), and the row's five longest stalls are placed in the phase of the click they
began in, by the check's own marks on the stall clock: launch->armed (the command's Activated: selection read, arm,
manipulator, options card built in-line), armed->panel (queued turns until the card shows: first card build, context
summary, first preview / tessellation), panel->enter, enter->entered (the Enter key: in-line commit), entered->settled
(adoption, recompute, save), settled->end (the 0.5 s tail). One line per stall:
    ATTRIBUTION <action>|<fixture> sel=<selection>: <ms> ms in <phase>; stages <stage> <ms>, ...; stack <last frame>
The longest stage on that line is the cause; "stages -" means no timed function was open (then the out-of-process
native stack capture, written into stall events of 2 s or more, is the next instrument; never the in-process sampler,
BUG-2594). Every other row is timed the same way (`FOAMCAD_BLOCK_STAGES`, default on) and gets the lines when its
longest turn is over 500 ms.

Machine or GUI (BUG-2637): every turn over 500 ms and every stall event of a row is matched, on the wall clock, with
the out-of-process watcher's records (`Gui/native_stacks.WatchMeter`: its own late waits and reads, system CPU %,
commit, available memory, disk queue; and its Python-stack read times) and classed by `stall_monitor.classify_turn`:
`machine` when the watcher was itself starved over it (over 1 s late; normal 5-10 ms) or the machine was saturated,
else `gui`. The row keeps them as `turns` [{selection, ms, phase, at_s, class, reasons, watch}] and on each stall.
A row whose turns over the bar are all `machine` is INCONCLUSIVE (to be rerun; never PASS); one `gui` turn over the
bar is a FAIL.

Results: FOAMCAD_BLOCK_OUT (default <TEMP>/foamcad-gui-block, on the local disk; BUG-2620) as first_command.json and
tools-<k>of<n>.jsonl (one line per action and fixture, written as each finishes; a session that died mid-action
records it as `hang` on the next run). A row still running after `FOAMCAD_BLOCK_ROW_S` (default 120) has its dialogs
closed, Qt and native, and is a FAIL (`row_timeout_s`); still running `FOAMCAD_BLOCK_ROW_GRACE_S` (30) later, it is
written at once as a `timeout` FAIL record and the sweep resumes after it (BUG-2640). Native dialogs (`#32770`, the
Windows file dialog of a static QFileDialog call) still up one 150 ms tick after they show are closed with WM_CLOSE
(BUG-2640). The row lines are appended by a writer thread (`RecordWriter`), not the GUI
thread, so their file I/O is never timed as a GUI block; the current-row marker is still written by the GUI thread
before the row drives, so a crash or hang in the row is always recorded. This file is a test: it pumps events while it
waits for the GUI.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import ctypes
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

LIMIT_MS = 500.0
BEAT_MS = 25
COMMIT_WAIT = float(os.environ.get("FOAMCAD_BLOCK_COMMIT_S") or 30.0)
BUDGET_S = float(os.environ.get("FOAMCAD_BLOCK_BUDGET_S") or 240.0)
#: BUG-2349 (open-r3): with untouched defaults the row's Enter only asks for a value (D5), so the sweep measured the
#: open path and almost never a commit (24 of 940 rows changed the document on ERE-3, 2026-12-03). FOAMCAD_BLOCK_COMMIT=1
#: types FOAMCAD_BLOCK_VALUE (default 5) into the card's first enabled text field before Enter, and presses Enter once
#: more when the card is still open with nothing committed; the row records `commit_mode`, `typed` and `second_enter`.
#: Use a fresh FOAMCAD_BLOCK_OUT: rows already in a results file are not run again.
COMMIT_MODE = os.environ.get("FOAMCAD_BLOCK_COMMIT") == "1"
COMMIT_VALUE = os.environ.get("FOAMCAD_BLOCK_VALUE") or "5"
#: BUG-2620: the local temp disk. D: (the shared HDD) took 0.2-2.6 s per append during b8 runs, and the GUI thread's
#: row appends were timed as GUI blocks (BUG-2600). FOAMCAD_BLOCK_OUT still names any folder.
DEFAULT_OUT = os.path.join(tempfile.gettempdir(), "foamcad-gui-block")
DEFAULT_PAVILION = r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"
#: BUG-4482: the pavilion STEP read (ShapeFix, 7 s on ERE-3) and its top-face search (2172 CenterOfMass reads, 2 s) ran
#: on the GUI thread at each session's first pavilion fixture: a hang dump per sweep session. A FoamCADCmd child does
#: both and writes a binary BREP (face order kept); the GUI thread only reads that (0.15-0.3 s). FoamCADCmd runs a
#: script as a module named after the file, so this has no `__main__` guard.
PAVILION_CHILD = """import json, os
import Part
step, out = os.environ["FOAMCAD_BLOCK_STEP_IN"], os.environ["FOAMCAD_BLOCK_STEP_OUT"]
shape = Part.read(step)
faces = shape.Faces
top = max(range(len(faces)), key=lambda i: faces[i].CenterOfMass.z) + 1
u0, u1, v0, v1 = faces[top - 1].ParameterRange
point = faces[top - 1].valueAt((u0 + u1) / 2, (v0 + v1) / 2)
shape.exportBinary(out)
with open(out + ".json", "w", encoding="utf-8") as handle:
    json.dump({"top": top, "point": [point.x, point.y, point.z], "faces": len(faces)}, handle)
"""


def read_pavilion_off_thread(step, exe, workdir, wait, popen=None):
    """BUG-4482: read the STEP file *step* in a FoamCADCmd child (*exe*); *wait(done)* pumps the GUI until done() or
    gives up. Returns (binary BREP path, top face number, top-face point (x, y, z)); RuntimeError when the child
    failed or is still running (it is left to end by itself)."""
    script = os.path.join(workdir, "blockcheck_pavilion_read.py")
    out = os.path.join(workdir, "pavilion.bin")
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(PAVILION_CHILD)
    env = dict(os.environ, FOAMCAD_BLOCK_STEP_IN=str(step), FOAMCAD_BLOCK_STEP_OUT=out)
    log_path = os.path.join(workdir, "pavilion_read.log")
    with open(log_path, "wb") as log:
        proc = (popen or subprocess.Popen)([str(exe), script], env=env, cwd=workdir, stdout=log,
                                           stderr=subprocess.STDOUT,
                                           creationflags=0x08000000 if os.name == "nt" else 0)  # CREATE_NO_WINDOW
        wait(lambda: proc.poll() is not None)
    if proc.poll() is None:
        raise RuntimeError("the STEP read in %s is still running" % exe)
    try:
        with open(out + ".json", encoding="utf-8") as handle:
            info = json.load(handle)
    except (OSError, ValueError):
        with open(log_path, "rb") as handle:
            tail = handle.read()[-400:].decode("utf-8", "replace")
        raise RuntimeError("the STEP read ended with code %s and no result: %s" % (proc.returncode, tail)) from None
    return out, int(info["top"]), tuple(float(c) for c in info["point"])


SKIP = {
    "FoamCAD_CheckForUpdates": "network request",
    "FoamCAD_StartAgentSession": "agent endpoint; covered by the MCP checks",
    "ui:mode-switch": "swaps the workbench under the check",
    "ui:python-console": "interactive console",
}


def memory_of(pid):
    """(working set, private bytes) of process `pid` in MB, or None (Windows only)."""
    try:
        class Counters(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                        ("PrivateUsage", ctypes.c_size_t)]
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000 | 0x0010, False, int(pid))   # QUERY_LIMITED_INFORMATION | VM_READ
        if not handle:
            return None
        try:
            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            if not kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return None
            return round(counters.WorkingSetSize / 2**20, 1), round(counters.PrivateUsage / 2**20, 1)
        finally:
            kernel.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return None


def watch_gc(min_ms=50.0):
    """A list that fills with (start, end, generation) for every garbage-collector pass of at least *min_ms*."""
    import gc

    pauses, started = [], [0.0]

    def callback(phase, info):
        now = time.perf_counter()
        if phase == "start":
            started[0] = now
        elif (now - started[0]) * 1000.0 >= min_ms:
            pauses.append((started[0], now, info.get("generation")))

    gc.callbacks.append(callback)
    return pauses


#: BUG-2612: seconds pumped after a window's last turn before its stall events are read. The stall monitor logs a
#: block on its first tick after it (20 ms interval), so a block in the window's last processEvents was missed.
SETTLE_S = 0.05

#: Qt classes (by name, anywhere in the widget's class chain) whose text a commit-mode row replaces before Enter.
TEXT_FIELDS = ("QAbstractSpinBox", "QLineEdit")


def takes_text(class_names) -> bool:
    """BUG-2349 commit mode: whether a card field whose class chain is *class_names* takes a typed value."""
    return any(name in TEXT_FIELDS for name in class_names)


def commit_field(fields, commit):
    """The card field a row focuses before Enter: *fields* are (widget, class names, enabled) in card order. The
    first enabled one; in commit mode the first enabled spin box (a value), then the first enabled line edit (a line
    edit may be a reference field, e.g. Draft's "Faces to draft"), else the first enabled one."""
    enabled = [(widget, names) for widget, names, on in fields if on]
    if commit:
        for kind in TEXT_FIELDS:
            for widget, names in enabled:
                if kind in names:
                    return widget
    return enabled[0][0] if enabled else None


def second_enter_wanted(commit, committed, card_open, routed, pressed) -> bool:
    """BUG-2349 commit mode: Enter once more when the first one left the card open, committed nothing and started no
    routed command (D5 asked for a value, or the typed value went to a field Enter does not apply); only once."""
    return bool(commit and not committed and card_open and not routed and pressed < 2)


def longest_gap(ticks, outside):
    """(seconds, start, end) of the longest interval between consecutive *ticks*, its length taken by outside(a, b)."""
    return max((outside(a, b), a, b) for a, b in zip(ticks, ticks[1:]))


def phase_of(at, marks):
    """The phase *at* falls in, "<last mark at or before it>-><first mark after it>" (BUG-2612: called with the
    longest turn's end, so a turn that began before a mark and blocked past it is the later phase's)."""
    before = [name for name, t in marks if at is not None and t <= at]
    after = [name for name, t in marks if at is not None and t > at]
    return "%s->%s" % (before[-1] if before else "launch", after[0] if after else "end")


def stall_end(stall):
    """When a stall event's block ended: its ``at_s`` is the last tick before it (BUG-2612)."""
    at = stall.get("at_s")
    return None if at is None else at + (stall.get("blocked_ms") or 0.0) / 1000.0


def newest_at(path):
    """The ``at`` of the last JSON line of *path*, or 0.0 (BUG-2637: has the watcher written past a turn yet)."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - 4096))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return 0.0
    for line in reversed(lines):
        try:
            return float(json.loads(line).get("at") or 0.0)
        except (ValueError, AttributeError, TypeError):
            continue
    return 0.0


def native_dialogs(pid=None):
    """BUG-2640: the visible native dialog windows (class ``#32770``: the Windows file dialog a static QFileDialog
    call opens, a message box) of process *pid* (this one), as [(hwnd, title)]. They are not Qt widgets, so
    ``activeModalWidget`` does not see them once ``QFileDialog.reject`` has lost them."""
    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    pid = os.getpid() if pid is None else pid
    found = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def each(hwnd, _lparam):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(ctypes.c_void_p(hwnd), name, 64)
            if name.value == "#32770":
                title = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(ctypes.c_void_p(hwnd), title, 256)
                found.append((hwnd, title.value))
        return True

    user32.EnumWindows(proto(each), None)
    return found


def close_native(hwnd):
    """WM_CLOSE to a native dialog: its Cancel (BUG-2640)."""
    ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, None, None)


def settled_events(monitor, e0, t1, pump):
    """The stall events from index *e0* that began by *t1*, read after pumping SETTLE_S so the monitor has ticked
    past a block that ended the window (BUG-2612)."""
    if monitor is None:
        return []
    pump(SETTLE_S)
    return [e for e in monitor.events[e0:] if (e.get("at_s") or 0.0) <= t1]


class RecordWriter:
    """BUG-2620: appends lines to files from a thread of its own, in the order given; `close` writes what is queued.

    The GUI thread only queues a line, so the disk time of a row record is never inside a measured turn (BUG-2600:
    a 1.0 s stall at the append line on D:). A failed append is kept in `errors`, not raised on the GUI thread.
    """

    def __init__(self):
        self.errors = []
        self._queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="gui-block-records", daemon=True)
        self._thread.start()

    def append(self, path, line):
        self._queue.put((path, line))

    def close(self):
        self._queue.put(None)
        self._thread.join()

    def _run(self):
        while True:
            item = self._queue.get()
            if item is None:
                return
            path, line = item
            try:
                with open(path, "a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError as exc:
                self.errors.append("%s: %s" % (path, exc))


def docks_to_close(visible, layout):
    """BUG-2588: the FoamCAD docks a tool left open, by objectName: visible now, FoamCAD's, and not part of the
    window's own layout (the docks already visible before the first row)."""
    return sorted(name for name in set(visible) if name and name.startswith("FoamCAD") and name not in set(layout))


#: BUG-2594: every wrapper `instrument` made, kept for the life of the process (see `binding_override`).
_KEPT = []
#: FOAMCAD_BLOCK_UNSAFE_INSTRUMENT=1 restores the old wrapping (Qt overrides too, wrappers freed on restore),
#: only to reproduce BUG-2594.
UNSAFE = os.environ.get("FOAMCAD_BLOCK_UNSAFE_INSTRUMENT") == "1"


def binding_override(cls, name):
    """True when `cls.name` overrides a method of a PySide/shiboken base class (a C++ virtual such as eventFilter
    or resizeEvent). BUG-2594: shiboken keeps the Python override it found without owning a reference, so a
    wrapper put there and later replaced is freed while C++ still calls it; the next event ran freed memory
    (access violation in _PyEval_EvalFrameDefault, "<invalid frame>" on the GUI thread)."""
    return any(name in vars(base) for base in cls.__mro__[1:]
               if base.__module__.split(".", 1)[0] in ("PySide6", "shiboken6", "Shiboken"))


def instrument(modules, stage, undo):
    """Time every function and method defined in `modules` (names in sys.modules) as `stage(name, "blockcheck")`;
    each replaced attribute is appended to `undo` as it is replaced, so `restore(undo)` undoes a partial run too.
    Overrides of Qt's own methods are left alone (BUG-2594, `binding_override`)."""
    import functools  # noqa: PLC0415
    import inspect  # noqa: PLC0415

    log = _call_log()

    def timed(fn, name):
        if log is not None:   # BUG-2594: which wrapped callable is open, on which thread, when the process dies
            enter, leave = ("> %s " % name).encode(), ("< %s " % name).encode()

            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                ident = b"%d\n" % threading.get_ident()
                os.write(log, enter + ident)
                try:
                    with stage(name, "blockcheck"):
                        return fn(*args, **kwargs)
                finally:
                    os.write(log, leave + ident)
            return wrapper

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            with stage(name, "blockcheck"):
                return fn(*args, **kwargs)
        return wrapper

    for modname in modules:
        module = sys.modules.get(modname)
        if module is None:
            continue
        short = modname.rsplit(".", 1)[-1]
        for attr, value in list(vars(module).items()):
            if inspect.isfunction(value) and value.__module__ == modname:
                undo.append((module, attr, value))
                setattr(module, attr, timed(value, "%s.%s" % (short, attr)))
            elif inspect.isclass(value) and value.__module__ == modname:
                for name, member in list(vars(value).items()):
                    if inspect.isfunction(member) and (not name.startswith("__") or name == "__init__") and (
                            UNSAFE or name == "__init__" or not binding_override(value, name)):
                        undo.append((value, name, member))
                        setattr(value, name, timed(member, "%s.%s.%s" % (short, attr, name)))
    return undo


_CALL_LOG = []


def _call_log():
    """BUG-2594: an unbuffered fd for `FOAMCAD_BLOCK_CALLLOG` (enter/leave of each wrapped call, with the thread),
    opened once per process; None when the variable is not set."""
    path = os.environ.get("FOAMCAD_BLOCK_CALLLOG")
    if path and not _CALL_LOG:
        _CALL_LOG.append(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)))
    return _CALL_LOG[0] if _CALL_LOG else None


def restore(undo):
    """Put back what `instrument` replaced (newest first) and empty `undo`. The wrappers stay alive (`_KEPT`): a
    signal or timer connected during the row may still hold one."""
    for owner, name, original in reversed(undo):
        if not UNSAFE:
            _KEPT.append(vars(owner).get(name))
        setattr(owner, name, original)
    del undo[:]


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    if os.environ.get("FOAMCAD_BLOCK_FAULTLOG"):   # BUG-2563: the Python stacks of a native crash, to a file
        import faulthandler
        faulthandler.enable(open(os.environ["FOAMCAD_BLOCK_FAULTLOG"], "a", encoding="utf-8"), all_threads=True)
    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import job_host, stall_monitor
    gc_pauses = watch_gc()   # b7 sweep stalls of 0.7-2.6 s had no open stage and no stack: name a collector pause
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from Gui.ribbon_spec import iter_buttons
    from foamcad.facade import Quantity

    out = Path(os.environ.get("FOAMCAD_BLOCK_OUT") or DEFAULT_OUT)
    out.mkdir(parents=True, exist_ok=True)
    parts = (os.environ.get("FOAMCAD_BLOCK_PARTS") or "A,B").split(",")
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    passed = failed = inconclusive = 0
    wall = time.time() - time.perf_counter()   # BUG-2637: perf_counter + wall = the watcher's epoch seconds

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def verdict(label, result):
        """PASS / FAIL as `check`; INCONCLUSIVE (BUG-2637: only the machine's turns over the bar) is neither."""
        nonlocal inconclusive
        if result == "INCONCLUSIVE":
            inconclusive += 1
            print("[INCONCLUSIVE] %s" % label, flush=True)
        else:
            check(label, result == "PASS")

    def pump(seconds, until=None, step=0.005):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(step)
        return until is None

    # ---- the heartbeat ------------------------------------------------------------------------------------
    beats = []
    heart = QtCore.QTimer()
    heart.setInterval(BEAT_MS)
    heart.timeout.connect(lambda: beats.append(time.perf_counter()))
    heart.start()

    # BUG-2555: the time inside a static QFileDialog call (options_host.file_dialog opens the Windows native dialog,
    # as SpaceClaim and SolidWorks do) is the OS building and running its own modal dialog, not FoamCAD blocking its
    # window: it is recorded per row as "native dialog open N ms" and left out of the turn measure. FoamCAD's work
    # before the call and after it returns is still measured.
    native_spans = []

    def _timed_static(name):
        original = getattr(QtWidgets.QFileDialog, name)

        def timed(*args, **kwargs):
            began = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                native_spans.append((began, time.perf_counter()))
        setattr(QtWidgets.QFileDialog, name, staticmethod(timed))

    for _name in ("getOpenFileName", "getOpenFileNames", "getSaveFileName", "getExistingDirectory"):
        _timed_static(_name)

    def outside_native(a, b):
        """Seconds of [a, b] not inside a native dialog call."""
        inside = sum(max(0.0, min(b, e) - max(a, s)) for s, e in native_spans)
        return (b - a) - inside

    class Window:
        """Longest GUI turn between enter and exit: the largest heartbeat gap, less the interval, outside native
        file dialogs (BUG-2555)."""

        def __enter__(self):
            pump(0.1)
            self.b0 = len(beats)
            monitor = stall_monitor.active()
            self.h0 = len(monitor.hangs) if monitor else 0
            self.e0 = len(monitor.events) if monitor else 0
            self.t0 = time.perf_counter()
            return self

        def __exit__(self, *exc):
            self.t1 = time.perf_counter()
            ticks = [self.t0] + beats[self.b0:] + [self.t1]
            gap, self.max_at, self.max_end = longest_gap(ticks, outside_native)
            self.max_ms = round(gap * 1000.0 - BEAT_MS, 1)   # BUG-2560/2612: placed in the row's phases by its end
            # BUG-2637: every turn over the bar, not only the longest, is classed machine or GUI
            self.over = [(a, b, round(outside_native(a, b) * 1000.0 - BEAT_MS, 1)) for a, b in zip(ticks, ticks[1:])
                         if outside_native(a, b) * 1000.0 - BEAT_MS > LIMIT_MS]
            self.gc_ms = [(gen, round((e - s) * 1000.0, 1)) for s, e, gen in gc_pauses if self.t0 <= s <= self.t1]
            self.native_ms = round(sum(max(0.0, min(self.t1, e) - max(self.t0, s)) for s, e in native_spans) * 1000.0,
                                   1)
            monitor = stall_monitor.active()
            # BUG-2349: the longest stalls in the window with the stages open in them, for attribution on a live run
            events = sorted(settled_events(monitor, self.e0, self.t1, pump), key=lambda e: -e.get("blocked_ms", 0))[:5]
            self.hangs = [{k: h.get(k) for k in ("blocked_ms", "label", "open_stages")}
                          for h in (monitor.hangs[self.h0:] if monitor else [])]
            self.stalls = [{"blocked_ms": e.get("blocked_ms"), "origin": e.get("origin"), "at_s": e.get("at_s"),
                            "in_native_dialog": any(s <= (e.get("at_s") or 0.0) <= t for s, t in native_spans),
                            "stages": [(r.get("owner"), r.get("stage"), r.get("detail"), r.get("overlap_ms"))
                                       for r in e.get("stages", ())][:6],
                            "stack": (e.get("stack") or "").splitlines()[-6:]} for e in events]

    def machine_classes(spans, wait):
        """BUG-2637: `stall_monitor.classify_turn` of each (start, end) perf_counter span, from the watcher's machine
        samples and Python-stack reads. With *wait*, first pumps (up to 3 s) until the watcher has written a sample
        past the last span, so a watcher that was starved over it has reported it."""
        if not spans:
            return []
        read = getattr(stall_monitor, "read_machine_samples", None)
        classify = getattr(stall_monitor, "classify_turn", None)
        if read is None or classify is None:   # a build before BUG-2637: the turn stays a GUI turn
            return [{"class": "unknown", "reasons": ["machine: unknown (no classifier in this build)"], "watch": None}
                    for _span in spans]
        paths = [p for p in (stall_monitor._SHARED.get("machine_out"), stall_monitor._SHARED.get("py_out")) if p]
        end = max(b for _a, b in spans) + wall
        if wait and paths:
            pump(3.0, lambda: newest_at(paths[0]) >= end)
        samples = [r for p in paths for r in read(p, min(a for a, _b in spans) + wall - 1.0, end + 1.0,
                                                   kinds=("machine", "python_stacks"))]
        return [classify(a + wall, b + wall, samples) for a, b in spans]

    # ---- fixtures -------------------------------------------------------------------------------------------
    pavilion = [None]

    layout_docks = set()   # BUG-2588: filled before the first row; every other FoamCAD dock is a tool's

    def visible_docks():
        return {d.objectName() for d in window.findChildren(QtWidgets.QDockWidget) if d.isVisible()}

    harness = {}   # BUG-2600: the harness's own time between rows, by step (ms), kept in the next row

    def lap(step, t):
        now = time.perf_counter()
        harness[step] = round(harness.get(step, 0.0) + (now - t) * 1000.0, 1)
        return now

    def close_all():
        # BUG-2588: every tool dock and task panel, not only FoamCADOptions (the Place dock stayed open and the
        # next rows measured its selection observer)
        t = time.perf_counter()
        try:  # BUG-2588: an armed tool left armed re-showed its guide column on the next fixture's selection
            from Gui import toolmode
            toolmode.disarm("gui_block close_all")
        except Exception:  # noqa: BLE001
            pass
        stale = docks_to_close(visible_docks(), layout_docks)
        t = lap("close_all.visible_docks", t)
        for name in stale:
            dock = window.findChild(QtWidgets.QDockWidget, name)
            try:
                if getattr(dock, "_foamcad_close", None):
                    dock._foamcad_close()
                elif dock is not None:
                    dock.close()
            except Exception:  # noqa: BLE001
                pass
        t = lap("close_all.docks", t)
        try:
            if FoamGui.Control.activeDialog():
                FoamGui.Control.closeDialog()
        except Exception:  # noqa: BLE001
            pass
        t = lap("close_all.dialog", t)
        for name in list(FoamApp.listDocuments()):
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001
                pass
        t = lap("close_all.documents", t)
        pump(0.2)
        t = lap("close_all.pump", t)
        # BUG-2588: a read-only tool's answer that landed while its document was closing reopened Inspect after
        # the dock sweep above (List Relations on pavilion -> Inspect open for Delete Relation on box); sweep again
        late = docks_to_close(visible_docks(), layout_docks)
        if late:
            print("[INFO] close_all: reopened while the documents closed, closed again: %s" % ", ".join(late), flush=True)
        for name in late:
            dock = window.findChild(QtWidgets.QDockWidget, name)
            try:
                if getattr(dock, "_foamcad_close", None):
                    dock._foamcad_close()
                elif dock is not None:
                    dock.close()
            except Exception:  # noqa: BLE001
                pass
        lap("close_all.docks_after", t)

    top_face = {}   # BUG-2621: kind -> (top face number, its centre point); the shape is the same every row

    def fixture(kind, save_to=None):
        close_all()
        # BUG-2621: the fixture's own GUI-thread work (the STEP read, the top-face search) is a stage, so its stall
        # events are tagged "blockcheck:fixture" and not read as GUI blocks; it always runs outside a row's Window
        with stall_monitor.stage("fixture", "blockcheck:fixture", kind):
            t = time.perf_counter()
            doc = FoamApp.newDocument("Blk")
            FoamApp.setActiveDocument(doc.Name)
            if kind == "pavilion":
                if pavilion[0] is None:
                    step = os.environ.get("FOAMCAD_BLOCK_PAVILION") or DEFAULT_PAVILION
                    exe = Path(FoamApp.getHomePath()) / "bin" / ("FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
                    try:   # BUG-4482: the STEP read and the top-face search in a child; only the BREP read here
                        brep, top, point = read_pavilion_off_thread(
                            step, exe, tempfile.mkdtemp(prefix="blockcheck-pav-"), lambda done: pump(600.0, done))
                        shape = Part.Shape()
                        shape.importBinary(brep)
                        top_face[kind] = (top, FoamApp.Vector(*point))
                    except Exception as exc:  # noqa: BLE001 - the old in-process read still gives the fixture
                        print("[INFO] fixture: the pavilion read off the GUI thread failed (%s); reading the STEP "
                              "on the GUI thread" % exc, flush=True)
                        shape = Part.read(step)
                    pavilion[0] = shape
                body = doc.addObject("Part::Feature", "Pavilion")
                body.Shape = pavilion[0]
            else:
                body = doc.addObject("Part::Box", "Box")
                body.Length = body.Width = body.Height = 20
            material = os.environ.get("FOAMCAD_BLOCK_MATERIAL")
            if material:   # BUG-2658: mass from a stock material card, the first with a density whose name holds it
                import Materials
                cards = sorted(Materials.MaterialManager().Materials.values(), key=lambda m: m.Name)
                body.ShapeMaterial = next(c for c in cards if material.lower() in c.Name.lower()
                                          and c.PhysicalProperties.get("Density"))
            doc.recompute()
            t = lap("fixture.build", t)
            if save_to:
                doc.saveAs(save_to)
            session(doc)
            install_history().reconcile(doc, "fixture")
            t = lap("fixture.session", t)
            FoamGui.activeDocument().activeView().viewAxonometric()
            pump(0.3)
            t = lap("fixture.view", t)
            # BUG-2441: one Faces list. `body.Shape.Faces[i]` per key rebuilt all 2172 pavilion faces per key (66-75 s
            # headless, minutes under load) on the GUI thread: the three pavilion "hangs" were this line.
            if kind not in top_face:   # BUG-2621: the 2172 pavilion CenterOfMass reads once per kind, not per row
                faces = body.Shape.Faces
                top = max(range(len(faces)), key=lambda i: faces[i].CenterOfMass.z) + 1
                u0, u1, v0, v1 = faces[top - 1].ParameterRange
                top_face[kind] = (top, faces[top - 1].valueAt((u0 + u1) / 2, (v0 + v1) / 2))
            top, on_top = top_face[kind]
            # "point": a whole-body pick that keeps its click point on the top face (a triple click; BUG-2349)
            lap("fixture.faces", t)
            return doc, body, {"face": [(body.Name, "Face%d" % top)], "body": [(body.Name, "")],
                               "edge": [(body.Name, "Edge1")], "nothing": [],
                               "point": [(body.Name, "", (on_top.x, on_top.y, on_top.z))]}

    def holders(doc):
        entry = job_host.host().entries.get(doc.Name)
        if entry is None:
            return 0
        ex = entry.scheduler.executor
        return sum(1 for n in ex.pool.slots if ex._holding(n))

    # ---- part A: first routed command ---------------------------------------------------------------------
    def part_a():
        if job_host.mode() != "scheduled":
            check("part A needs scheduled mode (FOAMCAD_EXECUTION is not inline)", False)
            return
        pool = job_host.host().start_pool()
        pump(30.0, lambda: all(s.ready for s in pool.slots.values()))
        idle = {name: {"pid": s.pid, "memory_mb": memory_of(s.pid) if s.pid else None}
                for name, s in pool.slots.items()}
        rows = []
        tmp = tempfile.mkdtemp(prefix="foamcad-blk-")
        for kind in ("saved", "unsaved"):
            for run in range(5):
                path = os.path.join(tmp, "first-%s-%d.FCStd" % (kind, run)) if kind == "saved" else None
                doc, body, _sel = fixture("box", path)
                t_open = time.perf_counter()
                warm = pump(float(os.environ.get("FOAMCAD_BLOCK_WARM_S", "20")),
                            lambda: holders(doc) >= min(2, len(pool.usable())), step=0.01)
                warm_s = round(time.perf_counter() - t_open, 3)
                ex = job_host.host().entries[doc.Name].scheduler.executor
                log0 = len(ex.sync_log)
                faces = body.Shape.Faces
                top = max(range(len(faces)), key=lambda i: faces[i].CenterOfMass.z) + 1
                with Window() as w:
                    t0 = time.perf_counter()
                    value = invoke("DIRECT.PULL.PLANAR", base=body.Name, faces=[top],
                                   distance=Quantity(5.0, "mm"), result_policy="modify")
                    receipt = value if hasattr(value, "add_done_callback") else None
                    pump(COMMIT_WAIT, lambda: receipt is None or receipt.done, step=0.001)
                    first_s = time.perf_counter() - t0
                result = receipt.result if receipt is not None else value
                rows.append({"kind": kind, "run": run, "first_s": round(first_s, 3), "warm": warm, "warm_s": warm_s,
                             "holders_before": holders(doc), "routed": receipt is not None,
                             "outcome": getattr(receipt, "outcome", None), "succeeded": bool(getattr(result, "succeeded", False)),
                             "timings": dict(getattr(receipt, "timings", {}) or {}),
                             "sync": [list(s) for s in ex.sync_log[log0:]], "max_turn_ms": w.max_ms,
                             "hangs": w.hangs})
                print("  first command %-7s run %d: %.3f s (warm %s in %.2f s, sync %s)"
                      % (kind, run, first_s, warm, warm_s, rows[-1]["sync"]), flush=True)
        busy_memory = {name: memory_of(s.pid) if s.pid else None for name, s in pool.slots.items()}
        # BUG-2483: the warm-keeper's idle cost on the GUI thread: one `_warm` turn (every 250 ms) with the last
        # fixture open and its copies current, timed 40 times in thread CPU and wall
        turns = []
        for _ in range(40):
            pump(0.01)
            c0, t0 = time.thread_time(), time.perf_counter()
            job_host.host()._warm()  # noqa: SLF001 - the timer's own slot, called directly to time it
            turns.append(((time.perf_counter() - t0) * 1000.0, (time.thread_time() - c0) * 1000.0))
        walls = sorted(t[0] for t in turns)
        warm_turn = {"median_ms": round(walls[len(walls) // 2], 3), "max_ms": round(walls[-1], 3),
                     "cpu_ms_total": round(sum(t[1] for t in turns), 1), "turns": len(turns),
                     "documents": len(FoamApp.listDocuments()), "interval_ms": job_host.WARM_INTERVAL_MS}
        print("  WARMER turn: median %.3f ms, max %.3f ms wall; %.1f ms thread CPU over %d turns; %d document(s); "
              "every %d ms" % (warm_turn["median_ms"], warm_turn["max_ms"], warm_turn["cpu_ms_total"], len(turns),
                               warm_turn["documents"], warm_turn["interval_ms"]), flush=True)
        (out / "first_command.json").write_text(json.dumps(
            {"idle_workers": idle, "workers_after": busy_memory, "pool_size": pool.size, "runs": rows,
             "warm_log": job_host.host().warm_log[-50:], "warm_turn": warm_turn}, indent=1, default=str),
            encoding="utf-8")
        for kind in ("saved", "unsaved"):
            mine = [r for r in rows if r["kind"] == kind]
            check("2D.2a first routed command on a %s document under 0.5 s in 5 of 5 (%s)"
                  % (kind, ", ".join("%.2f" % r["first_s"] for r in mine)),
                  all(r["first_s"] < 0.5 and r["routed"] and r["succeeded"] for r in mine))
        close_all()

    # ---- part B: every ribbon tool ------------------------------------------------------------------------
    def part_b():
        chunk, _, total = (os.environ.get("FOAMCAD_BLOCK_CHUNK") or "0/1").partition("/")
        chunk, total = int(chunk), int(total or 1)
        only = [p for p in (os.environ.get("FOAMCAD_BLOCK_ONLY") or "").split(",") if p]
        fixtures = (os.environ.get("FOAMCAD_BLOCK_FIXTURES") or "box,pavilion").split(",")
        rows = {}
        for tab, group, button in iter_buttons():
            if button.action.startswith("FoamCAD_") and button.action not in SKIP:
                rows.setdefault(button.action, {"action": button.action, "label": button.label,
                                                "place": "%s > %s" % (tab.label, group.label)})
        actions = [r for i, r in enumerate(rows.values()) if i % total == chunk]
        if only:
            # "<name>$" is that action only; a bare name matches as a substring (FoamCAD_Draft would also take
            # FoamCAD_DraftAnalysis)
            actions = [r for r in actions if any(r["action"] == p[:-1] if p.endswith("$") else p in r["action"]
                                                 for p in only)]
        results = out / ("tools-%dof%d.jsonl" % (chunk, total))
        current = out / ("current-%dof%d.txt" % (chunk, total))
        done, prior = set(), []
        if results.exists():
            prior = [r for r in map(json.loads, filter(None, results.read_text("utf-8").splitlines())) if r]
            done = {(r["action"], r["fixture"]) for r in prior}
        # BUG-3532: a resumed session runs only the rows left, so a row an earlier session failed was never shown
        # again (r4 failed SelectTangent|pavilion; the sessions after it said "0 fail"). Every session names them.
        earlier = sorted({"%s|%s" % (r["action"], r["fixture"]) for r in prior
                          if r.get("verdict") == "FAIL" or r.get("outcome") in ("hang", "timeout", "exception")})
        print("part B results file %s: %d rows recorded by earlier sessions, %d of them failed"
              % (results, len(prior), len(earlier)), flush=True)
        if earlier:
            check("part B: no row failed in an earlier session of this sweep (%s)" % ", ".join(earlier), False)
        if current.exists():
            action, _, kind = current.read_text("utf-8").partition("|")
            current.unlink()
            if (action, kind) not in done:
                with results.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"action": action, "fixture": kind, "outcome": "hang"}) + "\n")
                done.add((action, kind))
                check("%s on %s: a previous session died in it" % (action, kind), False)
        print("2D.1: %d FoamCAD ribbon actions, chunk %d/%d takes %d" % (len(rows), chunk, total, len(actions)),
              flush=True)

        answered = []
        writer = RecordWriter()   # BUG-2620: row records leave the GUI thread
        ticker = QtCore.QTimer()
        ticker.setInterval(150)

        seen_native = set()

        def answer():
            popup = app.activePopupWidget()
            if popup is not None:
                answered.append("popup")
                popup.close()
                return
            modal = app.activeModalWidget()
            if modal is not None:
                answered.append("%s %r" % (type(modal).__name__, modal.windowTitle()))
                modal.reject()
            # BUG-2640: sweep1's FoamCAD_Export|box sat 6.5 min in the native Save dialog (the GUI beating, every
            # pump of the row bounded) until the evidence watchdog ended the session with no record: Qt's reject
            # did not reach it. A native dialog still up one tick after it was first seen gets WM_CLOSE (Cancel).
            native = native_dialogs()
            for hwnd, title in native:
                if hwnd in seen_native:
                    answered.append("native %r" % title)
                    close_native(hwnd)
            seen_native.clear()
            seen_native.update(hwnd for hwnd, _title in native)

        ticker.timeout.connect(answer)
        ticker.start()

        # BUG-2640: a row that runs past ROW_S has its dialogs closed (Qt and native) and is marked overdue (FAIL);
        # one still running ROW_GRACE_S later is written as a `timeout` FAIL record at once and its current-row
        # marker removed, so the next session resumes after it even if this one never gets the row back.
        ROW_S = float(os.environ.get("FOAMCAD_BLOCK_ROW_S") or 120.0)
        ROW_GRACE_S = float(os.environ.get("FOAMCAD_BLOCK_ROW_GRACE_S") or 30.0)
        in_row = {}

        def row_overdue():
            if not in_row:
                return
            in_row["overdue_s"] = round(time.perf_counter() - in_row["t"], 1)
            print("ROW TIMEOUT %s|%s: still running after %.0f s; closing its dialogs"
                  % (in_row["row"]["action"], in_row["kind"], in_row["overdue_s"]), flush=True)
            popup = app.activePopupWidget()
            if popup is not None:
                popup.close()
            for widget in _qt_live.top_level_widgets():
                if isinstance(widget, QtWidgets.QDialog) and widget.isVisible():
                    widget.reject()
            for hwnd, _title in native_dialogs():
                close_native(hwnd)
            grace.start()

        def row_abandoned():
            if not in_row:
                return
            in_row["abandoned"] = True
            spent = round(time.perf_counter() - in_row["t"], 1)
            with results.open("a", encoding="utf-8") as handle:   # direct: the session may not get the row back
                handle.write(json.dumps(dict(in_row["row"], fixture=in_row["kind"], outcome="timeout", verdict="FAIL",
                                             error="row still running %.1f s after it started (row limit %.0f s, "
                                                   "dialogs closed at it)" % (spent, ROW_S))) + "\n")
            if current.exists():
                current.unlink()
            check("%s on %s: the row ends within %.0f s (still running after %.1f s)"
                  % (in_row["row"]["action"], in_row["kind"], ROW_S, spent), False)

        overdue = QtCore.QTimer()
        overdue.setSingleShot(True)
        overdue.setInterval(int(ROW_S * 1000))
        overdue.timeout.connect(row_overdue)
        grace = QtCore.QTimer()
        grace.setSingleShot(True)
        grace.setInterval(int(ROW_GRACE_S * 1000))
        grace.timeout.connect(row_abandoned)

        def options_dock():
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            return dock if dock is not None and dock.isVisible() else None

        def scheduler_of(doc):
            entry = job_host.host().entries.get(doc.Name) if doc.Name in FoamApp.listDocuments() else None
            return entry.scheduler if entry is not None else None

        def routed_pending(doc):
            """A routed command of `doc` is queued or running (a preview is not one)."""
            scheduler = scheduler_of(doc)
            return scheduler is not None and not scheduler.idle()

        def status_of(dock):
            try:
                return dock._foamcad_status.text()
            except RuntimeError:  # the card was deleted
                return None

        def notice_text():
            """open-190 G-N4: the text of a visible notification (a command that answers with a message, e.g. a
            refusal that names the selection it needs), else ""."""
            for widget in _qt_live.top_level_widgets():
                if widget.isVisible() and widget.objectName().startswith("NotificationBox"):
                    labels = [widget] if isinstance(widget, QtWidgets.QLabel) else widget.findChildren(QtWidgets.QLabel)
                    text = QtGui.QTextDocument()
                    text.setHtml(" ".join(label.text() for label in labels if label.text()))   # rich text
                    return " ".join(text.toPlainText().split())[:300]
            return ""

        def launch(action):
            button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action.replace(":", "_"))
            if button is not None:
                if not button.isEnabled():
                    return False
                button.click()
                return True
            command = FoamGui.Command.get(action)
            if command is None or not command.isActive():
                return False
            FoamGui.runCommand(action, 0)
            return True

        # Faces the tool is driven on where the fixture's default face is not a case the tool is for
        # (BUG-2449: Fill on the pavilion = the four walls of a 60 mm vent loop, a legitimate heal).
        POINT_ROWS = ("FoamCAD_DirectMoveBody",)
        # BUG-2349: the same click on a body inside an App::Part and on a link (pick_anchor through the pick's path)
        POINT_MODES = ("point", "nested", "linked")
        ATTRIBUTE = {tuple(item.split("|")) for item in (os.environ.get("FOAMCAD_BLOCK_ATTRIBUTE") or
                     "FoamCAD_MoveFace|box,FoamCAD_DirectCombineMerge|pavilion").split(",") if "|" in item}
        ATTRIBUTE_MODULES = ("Gui.options_host", "Gui.manipulator", "Gui.toolmode", "Gui.minibar", "Gui.gestures",
                             "Gui.dimension_edit", "Gui.preview", "Gui.commands", "Gui.commands_direct", "Gui.panel",
                             "Gui.panel_layout", "foamcad.direct.ghost", "foamcad.cad.pick_anchor",
                             "Gui.commands_selecttools", "Gui.selection_tools") + tuple(  # BUG-2560
            m for m in (os.environ.get("FOAMCAD_BLOCK_ATTRIBUTE_EXTRA") or "").split(",") if m)  # BUG-2564/2565

        # BUG-2594: every row's stalls carry the timed stages open in them (in-process timing; no other thread's
        # frames are read), so a row over the bar but under the 2 s native-stack capture is still attributed.
        # FOAMCAD_BLOCK_STAGES=0 turns it off; ATTRIBUTION lines are printed for rows over LIMIT_MS.
        STAGES_ALL = os.environ.get("FOAMCAD_BLOCK_STAGES", "1") != "0"
        FACE_FOR = {("FoamCAD_Fill", "pavilion"): ("Face2012", "Face2013", "Face2014", "Face2015")}

        def drive(action, kind):
            undo = []
            try:
                return drive_row(action, kind, undo)
            finally:
                restore(undo)   # a row that throws does not leave the timing wrappers installed

        def drive_row(action, kind, undo):
            record = {"action": action, "fixture": kind}
            kind, _, mode = kind.partition("@")  # "<fixture>@point": the whole-body click row (POINT_ROWS)
            harness.clear()
            doc, _body, selections = fixture(kind)
            record["harness_ms"] = dict(harness)
            stale = docks_to_close(visible_docks(), layout_docks)
            if stale:   # BUG-2588: measured beside another tool's dock; the row is not the tool's alone
                record["stale_docks"] = stale
            selections["face"] = [(_body.Name, f) for f in FACE_FOR.get((action, kind), ())] or selections["face"]
            on_top = selections["point"][0][2]
            if mode == "nested":     # the body inside an App::Part, picked through the part (sub-name path)
                assembly = doc.addObject("App::Part", "Asm")
                assembly.addObject(_body)
                doc.recompute()
                selections["nested"] = [(assembly.Name, _body.Name + ".", on_top)]
            elif mode == "linked":   # a link to the body drawn where the body was; the body itself hidden
                link = doc.addObject("App::Link", "BodyLink")
                link.LinkedObject = _body
                _body.Visibility = False
                doc.recompute()
                selections["linked"] = [(link.Name, "", on_top)]
            attribute = not mode and (action, kind) in ATTRIBUTE
            if attribute or STAGES_ALL:
                instrument(ATTRIBUTE_MODULES, stall_monitor.stage, undo)
            marks = []
            for label in ((mode,) if mode else ("face", "body", "edge", "nothing")):
                FoamGui.Selection.clearSelection()
                for name, sub, *at in selections[label]:
                    if at:
                        FoamGui.Selection.addSelection(doc.Name, name, sub, *at[0])
                    elif sub:
                        FoamGui.Selection.addSelection(doc.Name, name, sub)
                    else:
                        FoamGui.Selection.addSelection(doc.Name, name)
                pump(0.2)
                undo0, objects0 = doc.UndoCount, len(doc.Objects)
                del answered[:]
                # open-190 G-N4: a tool whose card is its own dock (Place Component, the Inspect dock of every
                # Query row) or that answers with a notification was "noeffect": only FoamCADOptions was looked at
                docks0, notice0 = visible_docks(), notice_text()

                def new_docks():   # FoamCADToolGuides is a companion of a tool's card, not a card of its own
                    return [n for n in docks_to_close(visible_docks(), layout_docks | docks0)
                            if n != "FoamCADToolGuides"]

                with Window() as w:
                    marks[:] = [("launch", time.perf_counter())]
                    engaged = launch(action)
                    marks.append(("armed", time.perf_counter()))
                    if engaged:
                        pump(1.5, lambda: options_dock() is not None or doc.UndoCount != undo0 or bool(answered)
                             or bool(new_docks()))
                        marks.append(("panel", time.perf_counter()))
                        dock = options_dock()
                        opened = [] if dock is not None else new_docks()
                        notice = notice_text()
                        notice = notice if notice and notice != notice0 else ""
                        record["outcome"] = ("panel" if dock is not None else "immediate"
                                             if doc.UndoCount != undo0 or len(doc.Objects) != objects0
                                             else "dialog" if answered else "dock" if opened
                                             else "notice" if notice else "noeffect")
                        if opened:
                            record["docks"] = opened
                        if notice:
                            record.setdefault("notices", []).append((label, notice))
                        if dock is not None:
                            status = dock._foamcad_status.text()
                            widget = commit_field([(wd, [c.__name__ for c in type(wd).__mro__], wd.isEnabled())
                                                   for wd, _u in dock._foamcad_fields.values()], COMMIT_MODE)
                            if widget is not None:
                                widget.setFocus()
                                marks.append(("enter", time.perf_counter()))
                                if COMMIT_MODE:
                                    record["commit_mode"] = True
                                    if takes_text([c.__name__ for c in type(widget).__mro__]):
                                        widget.selectAll()
                                        QtTest.QTest.keyClicks(widget, COMMIT_VALUE)
                                        record["typed"] = COMMIT_VALUE
                                    status = status_of(dock)
                                QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)
                                marks.append(("entered", time.perf_counter()))
                                pending = [False]

                                def ended():
                                    pending[0] = pending[0] or routed_pending(doc)
                                    return ((options_dock() is None or doc.UndoCount != undo0
                                             or status_of(dock) != status) and not routed_pending(doc))
                                waited = time.perf_counter()
                                pump(COMMIT_WAIT, ended)
                                if second_enter_wanted(COMMIT_MODE, doc.UndoCount != undo0, options_dock() is not None,
                                                       pending[0], 1):
                                    status = status_of(dock)
                                    record["second_enter"] = True
                                    try:
                                        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)
                                    except RuntimeError:  # the field went with its card
                                        pass
                                    pump(COMMIT_WAIT, ended)
                                if routed_pending(doc):
                                    # BUG-2349: measured for COMMIT_WAIT; the rest of the job is the worker's, not
                                    # the GUI's. Cancelled, and the cancel's turns stay in the window.
                                    scheduler_of(doc).cancel_all("block check: measured")
                                    record["routed"] = "cancelled after %.1f s" % (time.perf_counter() - waited)
                                elif pending[0]:
                                    record["routed"] = "settled in %.1f s" % (time.perf_counter() - waited)
                                marks.append(("settled", time.perf_counter()))
                        pump(0.5)
                if not engaged:
                    continue
                # BUG-2468: every selection tried is judged, not only the last one (a 380 s turn under the edge
                # selection was overwritten by the 35 ms "nothing" window on b7)
                record.setdefault("windows", []).append((label, w.max_ms, phase_of(w.max_end, marks)))
                timed = [s for s in w.stalls if s.get("at_s") is not None]
                classes = machine_classes([(a, b) for a, b, _ms in w.over]
                                          + [(s["at_s"], stall_end(s)) for s in timed], bool(w.over))
                for (a, b, ms), found in zip(w.over, classes):
                    record.setdefault("turns", []).append(dict(found, selection=label, ms=ms, phase=phase_of(b, marks),
                                                               at_s=round(a - marks[0][1], 3)))
                for stall, found in zip(timed, classes[len(w.over):]):
                    stall.update(found)
                record.update(selection=label, max_turn_ms=max(t for _l, t, _p in record["windows"]),
                              native_dialog_ms=w.native_ms, gc_pauses=record.get("gc_pauses", []) + w.gc_ms,
                              hangs=record.get("hangs", []) + w.hangs,
                              stalls=sorted(record.get("stalls", []) + w.stalls, key=lambda s: -(s["blocked_ms"] or 0))[:5],
                              dialogs=answered[:3], undo_delta=doc.UndoCount - undo0, window_s=round(w.t1 - w.t0, 2))
                if attribute or (STAGES_ALL and w.max_ms > LIMIT_MS):
                    record["marks"] = [(name, round(t - marks[0][1], 3)) for name, t in marks]
                    record["attribution"] = []
                    for stall in w.stalls:
                        top = sorted(stall["stages"], key=lambda r: -(r[3] or 0))[:4]
                        line = "ATTRIBUTION %s|%s sel=%s: %s ms in %s; stages %s; stack %s" % (
                            action, kind, label, stall["blocked_ms"], phase_of(stall_end(stall), marks),
                            ", ".join("%s %s" % (r[1], r[3]) for r in top) or "-",
                            (stall["stack"] or ["-"])[-1].strip())
                        record["attribution"].append(line)
                        print(line, flush=True)
                    if not w.stalls:
                        print("ATTRIBUTION %s|%s sel=%s: no stall over the threshold (max turn %s ms)"
                              % (action, kind, label, w.max_ms), flush=True)
                if record["outcome"] in ("panel", "immediate", "dialog", "dock"):
                    break
                close_all()
                doc, _body, selections = fixture(kind)
                selections["face"] = [(_body.Name, f) for f in FACE_FOR.get((action, kind), ())] or selections["face"]
            record.setdefault("outcome", "inactive")
            if record["outcome"] == "noeffect" and record.get("notices"):
                record["outcome"] = "notice"   # G-N4: an earlier selection got a message; the last one got nothing
            return record

        todo = [(row, kind) for row in actions for kind in fixtures if (row["action"], kind) not in done]
        # BUG-2349: the Move handle anchored on a whole-body click's point (pick_anchor snapped it onto every face)
        todo += [(row, kind + "@" + mode) for row in actions if row["action"] in POINT_ROWS for kind in fixtures
                 for mode in POINT_MODES if (row["action"], kind + "@" + mode) not in done]
        started, ran = time.perf_counter(), 0
        try:
            for row, kind in todo:
                if ran and time.perf_counter() - started > BUDGET_S:
                    break
                current.write_text("%s|%s" % (row["action"], kind), encoding="utf-8")
                in_row.clear()
                in_row.update(row=row, kind=kind, t=time.perf_counter())
                overdue.start()
                try:
                    record = dict(row, **drive(row["action"], kind))
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    record = dict(row, fixture=kind, outcome="exception", error="%s: %s" % (type(exc).__name__, exc))
                finally:
                    overdue.stop()
                    grace.stop()
                    late, abandoned = in_row.get("overdue_s"), in_row.get("abandoned")
                    in_row.clear()
                if abandoned:   # its timeout record is written; the row came back after it
                    print("  %-34s %-8s returned after its timeout record" % (row["action"], kind), flush=True)
                    ran += 1
                    continue
                turn = record.get("max_turn_ms")
                # BUG-2637: a turn over the bar with no class (the same gaps, so not expected) stays a GUI turn
                turns = record.get("turns") or ([{"ms": turn, "class": "gui"}] if turn else [])
                row_verdict = getattr(stall_monitor, "row_verdict", None)   # absent before BUG-2637: PASS / FAIL
                record["verdict"] = ("FAIL" if record["outcome"] == "exception" or late
                                     else row_verdict(turns, LIMIT_MS) if row_verdict
                                     else "PASS" if turn is None or turn <= LIMIT_MS else "FAIL")
                if late:   # BUG-2640: the harness had to close its dialogs at ROW_S
                    record["row_timeout_s"] = late
                    check("%s on %s: the row ends within %.0f s (dialogs closed at %.1f s)"
                          % (row["action"], kind, ROW_S, late), False)
                writer.append(results, json.dumps(record, default=str) + "\n")
                current.unlink()
                machine = sorted({r for t in turns if t.get("class") == "machine" for r in t.get("reasons", ())})
                machine += ["unknown"] if any(t.get("class") == "unknown" for t in turns) else []
                print("  %-34s %-8s %-9s %s ms%s%s" % (row["action"], kind, record["outcome"], turn,
                                                       "; native dialog open %s ms" % record["native_dialog_ms"]
                                                       if record.get("native_dialog_ms") else "",
                                                       "; machine: %s" % ", ".join(machine) if machine else ""),
                      flush=True)
                verdict("%s on %s: no GUI turn over %d ms (%s)" % (row["action"], kind, LIMIT_MS, turn),
                        record["verdict"])
                if record.get("stale_docks"):   # BUG-2588: the close between tools left a dock open
                    check("%s on %s: no other tool's dock open (%s)" % (row["action"], kind,
                                                                        ", ".join(record["stale_docks"])), False)
                ran += 1
            print("part B: %d rows left" % (len(todo) - ran), flush=True)
        finally:
            ticker.stop()
            overdue.stop()
            grace.stop()
            writer.close()
            for error in writer.errors:
                check("row record written: %s" % error, False)
            close_all()

    try:
        layout_docks.update(visible_docks())
        print("layout docks: %s" % ", ".join(sorted(n for n in layout_docks if n)), flush=True)
        if "A" in parts:
            part_a()
        if "B" in parts:
            part_b()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("check completes without exception", False)
    finally:
        heart.stop()
    print("GUI BLOCK BY TOOL: %d pass, %d fail, %d inconclusive" % (passed, failed, inconclusive), flush=True)
    return 1 if failed else 2 if inconclusive else 0


if __name__ in ("__main__", "gui_block_by_tool_check"):
    sys.exit(main())
