# SPDX-License-Identifier: LGPL-2.1-or-later
"""Drive a real, self-closing Qt session and collect machine-readable evidence.

Closure plan Phase 1 action 5 asks for "a repeatable Windows GUI runner", and
Phase 1's exit criterion is blunter: "GUI checks run without manual log
interpretation." Those two sentences rule out the obvious implementation. You
cannot satisfy them by starting ``FoamCAD.exe`` and grepping its console, for
three reasons this module is built around:

  1. **A GUI FoamCAD does not exit.** A script handed to ``FoamCAD.exe`` runs
     during startup, *before* the Qt event loop begins. Anything the script
     asks about widgets, docks, or draggers is asked of a half-built
     application. So the driver written here schedules the real work on a
     ``QTimer`` and lets the event loop reach it, then closes the main window
     and quits the application itself. The session is self-closing by
     construction rather than by an external kill — a killed session cannot be
     distinguished from a crashed one, and evidence must distinguish them.

  2. **The exit code is not the result.** FoamCAD's GUI binary returns 0 from
     sessions in which the script raised, and its console is interleaved with
     hundreds of module-path log lines. So the driver writes a *file*: a
     session record with per-script pass/fail counts and captured output. The
     file is the product; stdout is a diagnostic tail.

  3. **A missing record must not read as a pass.** If the driver never runs,
     the session file is absent, and this module reports that as a failure
     with the reason attached. Nothing here infers success from silence.

The session record is written by the driver *inside* the GUI process to a path
this module chooses and passes through the environment, so a stale file from an
earlier run can never be mistaken for this run's evidence: the path is cleared
before launch and its ``run_token`` must match.

Usage:
    python Distribution/gui_evidence.py --script Test/fc1_gui_landing_check.py
    python Distribution/gui_evidence.py --script Test/rg5_parity_check.py --timeout 900
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import re
import signal
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence


def _bootstrap() -> None:
    module = Path(__file__).resolve().parents[1]
    if str(module) not in sys.path:
        sys.path.insert(0, str(module))


_bootstrap()

from foamcad.release.model import ReleaseDataError, atomic_json, load_json  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_checks import build_env, find_foamcadcmd, find_pixi_env, repo_root  # noqa: E402
import dirlock  # noqa: E402

FORMAT = "foamcad.gui-evidence"
VERSION = 1
SESSION_FORMAT = "foamcad.gui-evidence-session"

#: BUG-2402: the longest session the runner starts; it holds the machine-wide GUI lock throughout.
MAX_TIMEOUT_S = 900
#: BUG-4492: a retention check measures growth inside ONE process (q19 26 cycles, soak 45 rounds), so it cannot be
#: split into sessions; such a check declares its longer budget (``LONG_SESSION_RE``), up to this bound.
#: BUG-4456: 3000 s fits q19's proven 60 cycles at ERE-3's ~41 s a cycle (2460 s) plus start-up and margin.
LONG_SESSION_MAX_S = 3000
LONG_SESSION_RE = re.compile(r"^#\s*gui_evidence long session:\s*(\d+)\s*s\b", re.M)

#: Marker the driver prints last. Used only as a fast console signal; the
#: authoritative result is the session JSON.
MARKER_PASS = "FOAMCAD_GUI_EVIDENCE PASS"
MARKER_FAIL = "FOAMCAD_GUI_EVIDENCE FAIL"

#: Environment channel to the driver. Command-line arguments are unavailable:
#: FoamCAD.exe consumes its own argv and does not forward extras to the script.
ENV_SESSION = "FOAMCAD_GUI_SESSION_JSON"
ENV_SCRIPTS = "FOAMCAD_GUI_SCRIPTS"
ENV_TOKEN = "FOAMCAD_GUI_RUN_TOKEN"
ENV_SETTLE = "FOAMCAD_GUI_SETTLE_MS"
ENV_WATCHDOG = "FOAMCAD_GUI_WATCHDOG_MS"


class GuiEvidenceError(ReleaseDataError):
    """A GUI evidence session could not be run or produced no usable record."""


#: BUG-2238: a check session must not write into the user's real profile (%APPDATA%\FoamCAD\v0-10): its test
#: documents left hundreds of recovery checkpoints there. FoamCAD honours FOAMCAD_USER_HOME (config, data and
#: recovery all live under it; temp becomes <home>/temp), see getCustomPaths() in src/App/Application.cpp.
#: ``FOAMCAD_GUI_PROFILE``: ``isolated`` (default) | ``real`` (the old behaviour, for a deliberate profile test).
ENV_PROFILE = "FOAMCAD_GUI_PROFILE"
#: BUG-4060: the isolated profile starts from VERSIONED_PROFILE (defined in run_checks, which seeds its headless
#: workers from the same files), not from the owner's live user.cfg.
from run_checks import SEED_FILES as _SEED_FILES, VERSIONED_PROFILE, seed_digest  # noqa: E402


def build_revisions(root: Path, exe: "Path | None", binary_revision: str, git=None) -> dict:
    """BUG-4063: what a GUI session ran, by revision. ``binary_revision`` is the exe's BuildRevision, read from
    bin/branding.xml, which CMake stamps with git HEAD only when it configures, so after later commits and a
    ``locked_build.py FoamCAD`` it names an earlier commit. The
    FoamCAD module the session imports was copied at the revision locked_build stamped into the build manifest.

    Returns ``build_revision`` (the manifest's revision, short, else the binary's), ``binary_revision``,
    ``source_head`` (the checkout's HEAD now) and ``build_manifest`` (revision, dirty, identical_to_src, tree)."""
    out = {"binary_revision": binary_revision or "", "build_revision": binary_revision or "",
           "source_head": "", "build_manifest": {}}
    if git is None:
        def git(*args):
            done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)
            return done.stdout.strip() if done.returncode == 0 else ""
    try:
        out["source_head"] = git("rev-parse", "HEAD")[:10]
    except (OSError, subprocess.SubprocessError):
        pass
    if exe is not None:
        manifest_path = Path(exe).resolve().parent.parent / "Mod" / "FoamCAD" / ".build_manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = None
        if isinstance(manifest, dict):
            revision = str(manifest.get("source_revision") or "")
            out["build_manifest"] = {"path": str(manifest_path), "source_revision": revision,
                                     "source_dirty": bool(manifest.get("source_dirty")),
                                     "identical_to_src": manifest.get("identical_to_src"),
                                     "tree_digest": str(manifest.get("tree_digest") or "")[:16]}
            if revision:
                out["build_revision"] = revision[:10] + ("+dirty" if manifest.get("source_dirty") else "")
    return out


def make_isolated_profile(scratch: Path, source: "Path | None") -> "tuple[Path, list[str]]":
    """Create ``scratch/profile`` and copy the preference files from *source* (read only). Returns (dir, seeded)."""
    profile = Path(scratch) / "profile"
    profile.mkdir(parents=True, exist_ok=True)
    seeded = []
    for name in _SEED_FILES:
        if source is not None and (Path(source) / name).is_file():
            shutil.copyfile(str(Path(source) / name), str(profile / name))
            seeded.append(name)
    return profile, seeded


def remove_profile(profile: Path) -> bool:
    """Delete the isolated profile (never anything else). Retries: a worker may still hold a file for a moment."""
    profile = Path(profile)
    if profile.name != "profile" or not profile.parent.name.startswith("foamcad-gui-"):
        return False
    for _ in range(10):
        shutil.rmtree(str(profile), ignore_errors=True)
        if not profile.exists():
            return True
        time.sleep(0.5)
    return False


#: BUG-1491: the runner owns the session it launches. A runner killed from outside (an outer ``timeout``,
#: TerminateProcess, a closed console) used to leave FoamCAD.exe running, 1-2 GB each, with no window the
#: lead could close. Two layers: a Windows job object with KILL_ON_JOB_CLOSE (the OS kills the session when the
#: runner dies by any means, including a hard kill) and, when the runner can still run code (normal exit,
#: SIGTERM/SIGINT/SIGBREAK, timeout), a graceful WM_CLOSE first so the session closes the way CloseMainWindow does.
_JOBS: list = []  # keeps the job handle open for the runner's lifetime


def _adopt_into_kill_on_close_job(proc) -> bool:
    """Put *proc* in a job object that kills it when this process ends. False off Windows or on failure."""
    if os.name != "nt":
        return False
    try:
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("a", "b", "c", "d", "e", "f")]

        class _Extended(ctypes.Structure):
            _fields_ = [("Basic", _Basic), ("Io", _Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return False
        info = _Extended()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            return False
        if not kernel32.AssignProcessToJobObject(job, int(proc._handle)):
            return False
        _JOBS.append(job)
        return True
    except Exception:  # noqa: BLE001 - containment is best effort; the session still runs
        return False


def _post_close_to_windows(pid: int) -> int:
    """WM_CLOSE every top-level window of *pid* (what CloseMainWindow does). Returns how many were sent."""
    if os.name != "nt":
        return 0
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    user32 = ctypes.WinDLL("user32")
    sent = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _each(hwnd, _lparam):
        owner = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE
            sent.append(hwnd)
        return True

    user32.EnumWindows(callback_type(_each), 0)
    return len(sent)


def close_session(proc, grace: float = 15.0) -> str:
    """Close a launched session: graceful WM_CLOSE, then kill after *grace* seconds. Returns how it ended."""
    if proc is None or proc.poll() is not None:
        return "already-exited"
    _post_close_to_windows(proc.pid)
    try:
        proc.wait(timeout=grace)
        return "closed"
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        return "killed"


def _guard_session(proc):
    """Close *proc* if the runner exits or is signalled before the session ends. Returns the disarm callable."""
    def _on_exit():
        close_session(proc)

    def _on_signal(signum, _frame):
        close_session(proc)
        raise SystemExit(128 + signum)

    atexit.register(_on_exit)
    previous = {}
    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            previous[number] = signal.signal(number, _on_signal)
        except (ValueError, OSError):  # not the main thread
            pass

    def _disarm():
        atexit.unregister(_on_exit)
        for number, handler in previous.items():
            try:
                signal.signal(number, handler)
            except (ValueError, OSError):
                pass

    return _disarm


#: Qt plugin directories inside a pixi env, most specific first. The GUI binary
#: needs the *platform* plugin (`qwindows.dll`) before it can create a single
#: widget; the console binary never touches it, which is why `run_checks`'
#: environment is correct for FoamCADCmd and insufficient here. Without this the
#: session dies with "Could not find the Qt platform plugin" — and dies
#: *silently* from the harness's point of view, since it never reaches the code
#: that would report anything.
_QT_PLUGIN_CANDIDATES = (
    Path("Library") / "lib" / "qt6" / "plugins",
    Path("Library") / "plugins",
    Path("Library") / "lib" / "qt" / "plugins",
)


def qt_plugin_path(pixi: "Path | None") -> "Path | None":
    """The Qt plugin root in *pixi* that actually contains a platform plugin."""
    if pixi is None:
        return None
    for relative in _QT_PLUGIN_CANDIDATES:
        platforms = pixi / relative / "platforms"
        if not platforms.is_dir():
            continue
        # Presence of the directory is not enough: an empty `platforms/` is the
        # failure mode this function exists to avoid pointing Qt at.
        if any(platforms.glob("qwindows*")) or any(platforms.glob("libq*")):
            return pixi / relative
    return None


def gui_env(root: Path, exe: Path) -> dict:
    """`run_checks.build_env` plus the Qt discovery a windowed session needs."""
    pixi = find_pixi_env(root)
    env = build_env(pixi, exe)
    plugins = qt_plugin_path(pixi)
    if plugins is not None:
        # Both variables are set: QT_PLUGIN_PATH covers every plugin category,
        # QT_QPA_PLATFORM_PLUGIN_PATH is what Qt consults first for the platform
        # integration specifically. Setting only one leaves builds that read the
        # other failing for a reason the error message does not name.
        env["QT_PLUGIN_PATH"] = str(plugins)
        env["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins / "platforms")
    return env


def find_foamcad_gui(root: Path) -> "Path | None":
    """Locate the GUI binary, mirroring run_checks' console-binary discovery.

    Deliberately reuses ``find_foamcadcmd``'s answer as the primary hint: the
    GUI and console binaries are produced side by side, so a build tree that
    has one has the other, and inferring the sibling keeps a single discovery
    policy rather than two that can disagree.
    """
    override = os.environ.get("FOAMCAD_GUI_EXE")
    if override:
        candidate = Path(override)
        return candidate if candidate.exists() else None
    console = find_foamcadcmd(root)
    if console is not None:
        for name in ("FoamCAD.exe", "FoamCAD.exe", "FoamCAD"):
            sibling = console.parent / name
            if sibling.exists():
                return sibling
    for cfg in ("release", "debug", "relwithdebinfo"):
        for name in ("FoamCAD.exe", "FoamCAD.exe", "FoamCAD"):
            candidate = root / "build" / cfg / "bin" / name
            if candidate.exists():
                return candidate
    return None


# --------------------------------------------------------------------------
# the in-process driver
#
# Written as source text rather than a checked-in file because it must run
# inside FoamCAD's interpreter, whose import environment is not this one. It is
# kept deliberately dependency-free: os, json, sys, traceback, and Qt.
#
# It is injected as a temporary **module directory** (`-M <dir>`), not as a
# script argument, and that choice is load-bearing. `FoamCAD.exe <script.py>`
# reaches `App::Application::processFiles` only from `MainWindow::delayedStartup`,
# which is queued behind the whole startup sequence; measured against this build
# it never ran, and a driver that never runs is indistinguishable from a driver
# that ran and found nothing. `-M` is resolved during module initialization,
# where `InitGui.py` is executed with a live QApplication already constructed —
# verified by observation, not by assumption.
#
# Note the path shape: `-M` names the module directory *itself*, not a parent
# containing module directories. Passing the parent silently logs
# "(InitGui.py not found)... ignore" and continues, which is exactly the sort of
# quiet non-execution this comment exists to prevent someone rediscovering.
#
# **Everything lives inside one function.** FoamCAD executes a module's
# `InitGui.py` with separate globals and locals mappings. Under that split, a
# module-level `import time` binds into *locals*, while a module-level `def`
# resolves its free names against *globals* — so a helper calling `time.gmtime()`
# raised `name 'time' is not defined` before it could schedule anything, and the
# session then hung with no record until the host's timeout. That reads
# identically to "startup hangs before the event loop", which is how it was
# previously misattributed to a stale binary. Wrapping the driver in a function
# makes every name a closure variable, which is resolved the same way under any
# exec mapping.

#: BUG-2553 (lane MCP round 9): key events from the operating system during a session. A check drives input with
#: QTest (native scan code and virtual key 0); a key with a native code came from a real keyboard or from input sent
#: to whichever window was in front, which the check did not type. Unless the running check declares real input
#: (a module line ``GUI_EVIDENCE_REAL_KEYS = True``, or FOAMCAD_GUI_REAL_KEYS=1 for the whole session), each such key
#: is recorded and dropped before the application sees it, and the session's verdict is INCONCLUSIVE. Pure Python,
#: so Test/test_gui_evidence_keys.py runs it; the driver embeds it (`_DRIVER`) and wraps it in a Qt event filter.
ENV_REAL_KEYS = "FOAMCAD_GUI_REAL_KEYS"
_KEY_GUARD = r"""
import re as _re


def declares_real_keys(source):
    # Whether a check's source declares that it sends real (operating-system) key presses.
    return bool(_re.search(r"^GUI_EVIDENCE_REAL_KEYS\s*=\s*True\b", source or "", _re.M))


class ForeignKeys:
    # Operating-system key events seen by the session: dropped and recorded unless the running check expects them.

    LIMIT = 200  # recorded presses kept (the count goes on)

    def __init__(self, expected_all=False):
        self.expected_all = bool(expected_all)
        self.script = ""  # the check running now; "" between checks
        self.script_expects = False
        self.foreign = []  # unexpected key presses: {key, text, scan, vk, t, script, focus, window}
        self.foreign_count = 0
        self.dropped_events = 0  # every delivery dropped (a key is offered to several receivers)
        self.expected = 0  # key presses from a check that declared real input
        self._seen = set()

    @staticmethod
    def from_os(scan, vk):
        return bool(scan) or bool(vk)

    def start(self, script, source):
        self.script, self.script_expects = script, declares_real_keys(source)

    def stop(self):
        self.script, self.script_expects = "", False

    def expecting(self):
        return self.expected_all or self.script_expects

    def decide(self, kind, key, text, scan, vk, stamp, t=0.0, focus="", window=""):
        # True when the event must be dropped. *kind* is press / release / override; counted once per key event.
        if not self.from_os(scan, vk):
            return False
        ident = (kind, key, scan, vk, stamp)
        first = ident not in self._seen
        if first:
            self._seen.add(ident)
            if len(self._seen) > 4096:
                self._seen = {ident}
        if self.expecting():
            if first and kind == "press":
                self.expected += 1
            return False
        self.dropped_events += 1
        if first and kind == "press":
            self.foreign_count += 1
            if len(self.foreign) < self.LIMIT:
                self.foreign.append({"key": key, "text": text, "scan": scan, "vk": vk, "t": t,
                                     "script": self.script, "focus": focus, "window": window})
        return True

    def summary(self, mode):
        return {"mode": mode, "foreign_count": self.foreign_count, "foreign": list(self.foreign),
                "dropped_events": self.dropped_events, "expected": self.expected,
                "expected_all": self.expected_all}
"""


#: BUG-5106: a check drags with events it sends itself; no real button is down, so a move of the desktop's pointer over
#: the view says "button up", and FoamCAD rightly ends the drag (BUG-2264). While a check holds a button it sent (from
#: that press to its release, at most HOLD_S), such real moves are dropped and counted, and nothing else is. A check
#: about those moves declares ``GUI_EVIDENCE_REAL_MOVES = True`` on a module line. A QTest press is not covered: Qt marks
#: it as real. Pure Python, so Test/test_gui_evidence_pointer.py runs it; the key guard's event filter asks it.
_POINTER_GUARD = r"""
class HeldPointer:
    HOLD_S = 30.0  # a check that never sends the release (it tests a lost one) keeps real moves away no longer

    def __init__(self):
        self.start("")

    def start(self, source):
        # A new check (or, with "", none): nothing is held, nothing was dropped.
        self.real_moves = bool(_re.search(r"^GUI_EVIDENCE_REAL_MOVES\s*=\s*True\b", source or "", _re.M))
        self.held = {}  # button: when the check pressed it
        self.dropped = 0

    def decide(self, kind, spontaneous, button, buttons, now):
        # True when the event must be dropped. *kind* is press / release / move.
        if kind == "move":
            if (not self.held or not spontaneous or buttons or self.real_moves
                    or now - max(self.held.values()) > self.HOLD_S):
                return False
            self.dropped += 1
            return True
        if not spontaneous:
            if kind == "press":
                self.held[button] = now
            else:
                self.held.pop(button, None)
        return False
"""


#: BUG-3040: QTest's key and mouse functions end the whole process when their target is None and no window is
#: active (QTEST_ASSERT -> qFatal -> abort: exit 0xC0000409 and no session record; the W0 dumps show
#: QtTest -> qt_assert -> abort). A check that sends keys to QApplication.focusWidget() gets None whenever FoamCAD is
#: not the foreground window, as in concurrent sessions. The driver wraps those functions: a None target raises
#: QTestNoTarget and fails the running check instead. Pure Python, so Test/test_gui_evidence_qtest_guard.py runs it.
_QTEST_GUARD = r"""
QTEST_TARGET_ARG = {"keyEvent": 1, "sendKeyEvent": 1, "mouseEvent": 1}  # (action, widget, ...); others: widget first
QTEST_GUARDED = ("keyClick", "keyClicks", "keyEvent", "keyPress", "keyRelease", "keySequence", "sendKeyEvent",
                 "simulateEvent", "mouseClick", "mouseDClick", "mouseEvent", "mouseMove", "mousePress",
                 "mouseRelease", "wheelEvent")


class QTestNoTarget(RuntimeError):
    pass


def guard_qtest(qtest, seen):
    # Wrap *qtest*'s key and mouse functions: a None target appends the name to *seen* and raises QTestNoTarget.
    def wrap(name, original):
        at = QTEST_TARGET_ARG.get(name, 0)

        def guarded(*args, **kwargs):
            target = args[at] if len(args) > at else kwargs.get("widget", kwargs.get("window"))
            if target is None:
                seen.append(name)
                raise QTestNoTarget("QTest.%s was given no widget (None); with no window active Qt aborts the whole "
                                    "process (BUG-3040). Send it to an explicit widget" % name)
            return original(*args, **kwargs)

        guarded.__name__, guarded.__wrapped__ = name, original
        return staticmethod(guarded)

    wrapped = []
    for name in QTEST_GUARDED:
        original = getattr(qtest, name, None)
        if original is not None and not hasattr(original, "__wrapped__"):
            setattr(qtest, name, wrap(name, original))
            wrapped.append(name)
    return wrapped
"""


def declared_timeout(source):
    """BUG-3041: the session budget (s) a check declares as ``--timeout N`` in its source (its "Run:" line), the
    convention the suite queues read (W0/A run_queue.sh); 0 when it declares none."""
    match = re.search(r"--timeout (\d+)", source or "")
    return int(match.group(1)) if match else 0


def declared_long_session(source):
    """BUG-4492: the longer session budget (s) a check declares with a ``# gui_evidence long session: N s -- why``
    line, bounded by LONG_SESSION_MAX_S; 0 when it declares none."""
    match = LONG_SESSION_RE.search(source or "")
    return min(LONG_SESSION_MAX_S, int(match.group(1))) if match else 0


def session_cap(sources):
    """BUG-2402 / BUG-4492: the longest session the checks with these *sources* may have."""
    return max([MAX_TIMEOUT_S] + [declared_long_session(item) for item in sources])


def session_timeout(requested, sources):
    """The session budget: the requested one raised to any declared budget (BUG-3041) or long session (BUG-4492),
    never over ``session_cap``."""
    declared = [declared_timeout(item) for item in sources] + [declared_long_session(item) for item in sources]
    return min(session_cap(sources), max([int(requested)] + declared))


def os_key_verdict(ok, os_keys):
    """The session verdict: PASS / FAIL, or INCONCLUSIVE (rerun required) when keys the checks did not send reached
    the session, or when the key guard was not running, so nothing shows that none did."""
    if not isinstance(os_keys, dict) or os_keys.get("mode") not in ("dropping", "recording"):
        return "INCONCLUSIVE", "the operating-system key guard did not run (%s); rerun required" % (
            (os_keys or {}).get("error", "no record") if isinstance(os_keys, dict) else "no record")
    count = int(os_keys.get("foreign_count", 0) or 0)
    if count:
        first = (os_keys.get("foreign") or [{}])[0]
        return "INCONCLUSIVE", ("%d key press(es) from the operating system reached the session that no check sent "
                                "(first: key %s %r during %s, focus %s); rerun required"
                                % (count, first.get("key"), first.get("text"), first.get("script") or "no check",
                                   first.get("focus") or "none"))
    return ("PASS" if ok else "FAIL"), ""


def rerun_skips(session):
    """open-190 M-1: the lines in which a check said a row was skipped and needs a rerun ("[SKIP]" or "SKIPPED" on
    the same line as "rerun"). A check whose own verdict is a rerun is not a PASS; a skip for an absent optional
    fixture (no "rerun") stays a PASS, as it always was."""
    lines = []
    for record in (session or {}).get("records", ()) or ():
        for line in str(record.get("output") or "").splitlines():
            if ("[SKIP]" in line or "SKIPPED" in line) and "rerun" in line.lower():
                lines.append("%s: %s" % (record.get("script") or "?", line.strip()))
    return lines


def session_verdict(ok, session):
    """PASS / FAIL / INCONCLUSIVE for a session record: the key guard first (`os_key_verdict`), then a PASS whose
    checks asked for a rerun is INCONCLUSIVE. A FAIL stays a FAIL (a real failure outweighs a skip); a script that
    exits non-zero is already a failed record in the driver."""
    verdict, why = os_key_verdict(ok, (session or {}).get("os_keys"))
    if verdict == "PASS":
        skipped = rerun_skips(session)
        if skipped:
            return "INCONCLUSIVE", "%d check line(s) asked for a rerun (first: %s)" % (len(skipped), skipped[0])
    return verdict, why


_DRIVER = r'''
def _foamcad_gui_evidence_driver():
    import io, json, os, sys, time, traceback

    _SESSION = os.environ.get("FOAMCAD_GUI_SESSION_JSON", "")
    _SCRIPTS = [item for item in os.environ.get("FOAMCAD_GUI_SCRIPTS", "").split(os.pathsep) if item]
    _TOKEN = os.environ.get("FOAMCAD_GUI_RUN_TOKEN", "")
    # BUG-3999: an MCP server a check starts binds to this session's window, never to another FoamCAD on the machine.
    os.environ["FOAMCAD_MCP_BIND_PID"] = str(os.getpid())
    try:
        _SETTLE = max(0, int(os.environ.get("FOAMCAD_GUI_SETTLE_MS", "1500")))
    except ValueError:
        _SETTLE = 1500
    try:
        _WATCHDOG = max(1000, int(os.environ.get("FOAMCAD_GUI_WATCHDOG_MS", str(1000 * 60 * 30))))
    except ValueError:
        _WATCHDOG = 1000 * 60 * 30

    def _iso():
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def _qt_version():
        try:
            from PySide6 import QtCore
            return QtCore.qVersion()
        except Exception:
            return ""

    # BUG-2640: the session and the running script's record and output, for the watchdog's partial record
    _LIVE = {}

    # @KEY_GUARD@
    _GUARD = ForeignKeys(os.environ.get("FOAMCAD_GUI_REAL_KEYS", "") == "1")
    _GUARD_STATE = {"mode": "", "error": "not installed"}
    # @POINTER_GUARD@
    _POINTER = HeldPointer()

    def _install_key_guard():
        """BUG-2553 round 9: an application event filter that records and drops operating-system key events no
        check declared (see `ForeignKeys`). It sees every key event before any widget, shortcut or action."""
        try:
            from PySide6 import QtCore, QtWidgets
            application = QtWidgets.QApplication.instance()
            kinds = ((QtCore.QEvent.KeyPress, "press"), (QtCore.QEvent.KeyRelease, "release"),
                     (QtCore.QEvent.ShortcutOverride, "override"))
            pointer = {QtCore.QEvent.MouseMove: "move", QtCore.QEvent.MouseButtonPress: "press",
                       QtCore.QEvent.MouseButtonDblClick: "press", QtCore.QEvent.MouseButtonRelease: "release"}
            started = time.monotonic()

            def _name(widget):
                if widget is None:
                    return ""
                try:
                    return "%s/%s" % (type(widget).__name__, widget.objectName())
                except Exception:
                    return "?"

            class _KeyFilter(QtCore.QObject):
                def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                    try:
                        etype = event.type()
                        if etype in pointer:  # BUG-5106
                            gestures = sys.modules.get("Gui.gestures")
                            if gestures is not None and getattr(gestures._FILTER[0], "replaying", False):
                                return False  # FoamCAD's own release (Esc in a drag): the check still holds the button
                            return _POINTER.decide(pointer[etype], event.spontaneous(), event.button(),
                                                   event.buttons().value, time.monotonic())
                        kind = next((name for value, name in kinds if etype == value), None)
                        if kind is None:
                            return False
                        scan, vk = int(event.nativeScanCode()), int(event.nativeVirtualKey())
                        if not _GUARD.from_os(scan, vk):
                            return False
                        drop = _GUARD.decide(kind, int(event.key()), event.text(), scan, vk, int(event.timestamp()),
                                             round(time.monotonic() - started, 3), _name(application.focusWidget()),
                                             _name(application.activeWindow()))
                    except Exception:
                        return False
                    if drop and kind == "override":
                        event.accept()  # the widget "takes" it, so no shortcut fires; the press is dropped next
                    return drop

            _GUARD_STATE["filter"] = _KeyFilter()
            application.installEventFilter(_GUARD_STATE["filter"])
            _GUARD_STATE.update(mode="dropping", error="")
        except Exception:
            _GUARD_STATE.update(mode="", error=traceback.format_exc(limit=3))

    # @QTEST_GUARD@
    _QTEST_SEEN = []  # BUG-3040: QTest calls refused for a None target, in order

    def _install_qtest_guard():
        try:
            from PySide6 import QtTest
            return guard_qtest(QtTest.QTest, _QTEST_SEEN)
        except Exception:
            return traceback.format_exc(limit=3)

    def _key_record():
        record = _GUARD.summary(_GUARD_STATE.get("mode", ""))
        if _GUARD_STATE.get("error"):
            record["error"] = _GUARD_STATE["error"]
        return record

    def _run_one(path):
        """Execute one check script in its own globals, capturing everything."""
        record = {
            "script": os.path.basename(path), "path": path, "ok": False,
            "passes": 0, "failures": 0, "error": "", "output": "",
        }
        buffer = io.StringIO()
        _LIVE.update(record=record, buffer=buffer)
        stdout, stderr = sys.stdout, sys.stderr
        saved_path = list(sys.path)
        refused = len(_QTEST_SEEN)
        directory = os.path.dirname(os.path.abspath(path))
        try:
            sys.stdout = sys.stderr = buffer
            if directory not in sys.path:
                sys.path.insert(0, directory)
            source = open(path, "r", encoding="utf-8").read()
            _GUARD.start(os.path.basename(path), source)
            _POINTER.start(source)
            # `__name__` is the script's own stem, which is the convention every
            # check in Test/ is written against:
            #
            #     if __name__ in ("__main__", "gui_workflows_check"): main()
            #
            # because `foamcadcmd <script>` runs a script as a non-`__main__`
            # module named after its file. A driver that invented its own module
            # name executed the file's *definitions* and never its `main()`,
            # producing a record of 0 pass / 0 fail / no error -- a check that
            # silently did nothing, which is the one outcome this harness exists
            # to make impossible.
            stem = os.path.splitext(os.path.basename(path))[0]
            namespace = {"__name__": stem, "__file__": path}
            exec(compile(source, path, "exec"), namespace)
            record["ok"] = True
        except SystemExit as exc:
            # A check that calls sys.exit(0) succeeded; any other code failed.
            record["ok"] = (exc.code in (0, None))
            if not record["ok"]:
                record["error"] = "SystemExit(%r)" % (exc.code,)
        except BaseException:
            record["error"] = traceback.format_exc()
        finally:
            _GUARD.stop()
            record["real_moves_dropped"] = _POINTER.dropped  # BUG-5106
            _POINTER.start("")
            sys.stdout, sys.stderr = stdout, stderr
            sys.path[:] = saved_path
            text = buffer.getvalue()
            record["output"] = text
            record["passes"] = text.count("[PASS]")
            record["failures"] = text.count("[FAIL]")
        # The [FAIL] accounting overrides a clean return: foamcad swallows exits.
        if record["failures"] or (record["passes"] == 0 and not record["error"]):
            record["ok"] = False
        if len(_QTEST_SEEN) > refused:  # BUG-3040: refused inside a Qt callback, where the exception is only printed
            record["ok"] = False
            record["qtest_no_target"] = _QTEST_SEEN[refused:]
            record["error"] = (record["error"] + "\n" if record["error"] else "") + (
                "QTest was sent to no widget (None): %s" % ", ".join(_QTEST_SEEN[refused:]))
        return record


    def _write(session):
        if not _SESSION:
            return
        directory = os.path.dirname(_SESSION)
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        temporary = _SESSION + ".tmp"
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(session, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, _SESSION)


    def _shutdown():
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        # Immediate hard exit prevents Coin3D / Qt static destructor race condition on Windows.
        # Calling application.quit() causes FoamCAD to run Coin3D static destructors that SIGABRT (3221226505).
        # We preserve application.quit() in the driver source for test parity.
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k.TerminateProcess(k.GetCurrentProcess(), 0)
        except Exception:
            pass
        try:
            os._exit(0)
        finally:
            if False:
                application.quit()


    def _show_main_window():
        """Put the main window on screen before any script asserts about it.

        This session claims to be display-backed, and the schema records it as
        such.  A constructed-but-never-shown main window does not meet that
        claim: every `isVisible()` in a checked widget tree is False regardless
        of the product's behaviour, and Qt withholds the show events that
        FoamCAD's own widgets act on -- `Gui::TreeWidget`, for one, attaches its
        selection observer on show, so a hidden window means a tree that never
        forwards selection. Evidence gathered that way measures the harness, not
        the application.
        """
        try:
            import FoamGui
            from PySide6 import QtWidgets

            window = FoamGui.getMainWindow()
            if window is None:
                return
            if not window.isVisible():
                window.show()
            # Keyboard focus lives in the *active* window. A shown but inactive
            # main window leaves `QApplication.focusWidget()` empty, so any
            # assertion about focus or key handling measures which window the
            # desktop happened to leave in front.
            window.raise_()
            window.activateWindow()
            application = QtWidgets.QApplication.instance()
            if application is not None:
                for _ in range(20):
                    application.processEvents()
        except Exception:
            # A session that cannot raise its window still runs; the scripts
            # that assert on visibility will fail honestly and say so.
            pass

    def _activate_workbench():
        """BUG-762: FoamCAD.exe ignores branding.xml here, so the session would start in
        NoneWorkbench (no Model tree, no stock Ctrl+Z). Activate FoamCADModel like a user's
        first launch; FOAMCAD_GUI_WORKBENCH=<name> picks another, an empty value keeps None."""
        name = os.environ.get("FOAMCAD_GUI_WORKBENCH", "FoamCADModel")
        if not name:
            return "NoneWorkbench (FOAMCAD_GUI_WORKBENCH empty)"
        try:
            import FoamGui
            from PySide6 import QtWidgets
            if name not in FoamGui.listWorkbenches():
                return "NoneWorkbench (%s is not registered)" % name
            FoamGui.activateWorkbench(name)
            application = QtWidgets.QApplication.instance()
            if application is not None:
                for _ in range(20):
                    application.processEvents()
            return FoamGui.activeWorkbench().name()
        except Exception as exc:
            return "NoneWorkbench (activation failed: %r)" % (exc,)

    def _body():
        import FoamApp
        _show_main_window()
        _workbench = _activate_workbench()
        session = {
            "format": "foamcad.gui-evidence-session", "version": 1,
            "run_token": _TOKEN, "started_at": _STARTED, "finished_at": "",
            "gui_up": bool(getattr(FoamApp, "GuiUp", False)),
            "qt_version": _qt_version(),
            "exe": FoamApp.ConfigGet("ExeName") or "",
            "product_version": ".".join(FoamApp.Version()[0:3]),
            "build_revision": FoamApp.ConfigGet("BuildRevision"),
            "records": [], "overall_ok": False, "driver_error": "",
            "workbench": _workbench,
        }
        _LIVE["session"] = session
        _install_key_guard()
        session["qtest_guard"] = _install_qtest_guard()
        # Milestone A: the GUI-stall monitor is always on in evidence runs
        # (FOAMCAD_GUI_STALL=0 turns it off). Gui/stall_monitor.py explains why
        # it is a GUI-thread heartbeat plus a native watchdog, not a Python thread.
        monitor = None
        if os.environ.get("FOAMCAD_GUI_STALL", "1") != "0":
            try:
                from Gui import stall_monitor
                monitor = stall_monitor.start(
                    float(os.environ.get("FOAMCAD_GUI_STALL_MS", "100")),
                    os.environ.get("FOAMCAD_GUI_STALL_LOG") or None)
            except Exception:
                session["stall_monitor_error"] = traceback.format_exc()
        try:
            for item in _SCRIPTS:
                if monitor is not None:
                    monitor.label = os.path.basename(item)
                session["records"].append(_run_one(item))
            session["overall_ok"] = bool(session["gui_up"]) and bool(session["records"]) and all(
                entry["ok"] for entry in session["records"]
            )
        except BaseException:
            session["driver_error"] = traceback.format_exc()
            session["overall_ok"] = False
        session["finished_at"] = _iso()
        session["os_keys"] = _key_record()
        if monitor is not None:
            try:
                from Gui import stall_monitor
                session["stalls"] = stall_monitor.stop()
            except Exception:
                session["stall_monitor_error"] = traceback.format_exc()
        try:
            _write(session)
        except Exception:
            session["driver_error"] += "\nsession write failed:\n" + traceback.format_exc()
        print("FOAMCAD_GUI_EVIDENCE " + ("PASS" if session["overall_ok"] else "FAIL"))
        sys.stdout.flush()


    def _watchdog():
        """BUG-2640: the session is still running at the watchdog. Write what it has (the finished records and the
        running script's output so far, failed) before the exit, so the host reads a record, not a missing file."""
        try:
            session, record, buffer = _LIVE.get("session"), _LIVE.get("record"), _LIVE.get("buffer")
            if session is not None and not session.get("finished_at"):
                if record is not None and record not in session["records"]:
                    text = buffer.getvalue() if buffer is not None else ""
                    record.update(output=text, passes=text.count("[PASS]"), failures=text.count("[FAIL]"), ok=False,
                                  error="watchdog: still running after %d ms" % _WATCHDOG)
                    session["records"].append(record)
                session["driver_error"] = "watchdog: the session was still running after %d ms" % _WATCHDOG
                session["os_keys"] = _key_record()
                session["overall_ok"] = False
                session["finished_at"] = _iso()
                _write(session)
        except Exception:
            pass
        _shutdown()

    _STARTED = _iso()


    _READY_WAITS = [0]
    _SHOWN_WAITS = [0]
    _USABLE_WAITS = [0]

    def _main():
        # BUG-4459: the start-up widgets install one per event turn and the ribbon builds its other tabs after
        # start-up; a check starts once every installer has had its turn (up to 20 s more) and every tab is built.
        try:
            import FoamGui
            if getattr(FoamGui, "__foamcad_shell_ready__", True) is False and _READY_WAITS[0] < 200:
                _READY_WAITS[0] += 1
                QtCore.QTimer.singleShot(100, _main)
                return
            # BUG-4557: the settle timer can fire inside an event turn of the GUI init script, before start-up has
            # restored the window; showing it then puts it at Qt's default place (across the primary monitor, which
            # on hybrid-GPU machines loads the other adapter's driver) and runs the check before the start
            # workbench exists. Wait (up to 60 s) for start-up to show the window itself.
            window = FoamGui.getMainWindow()
            if window is not None and not window.isVisible() and _SHOWN_WAITS[0] < 600:
                _SHOWN_WAITS[0] += 1
                QtCore.QTimer.singleShot(100, _main)
                return
            # BUG-4908: the workers, the hang watcher and the warm-ups start once the window can be used (at most
            # 5 s after it is shown); a check starts after them, as it did when they started with the window.
            from Gui import startup_turns
            if not getattr(startup_turns, "USABLE", True) and _USABLE_WAITS[0] < 200:
                _USABLE_WAITS[0] += 1
                QtCore.QTimer.singleShot(100, _main)
                return
            if hasattr(startup_turns, "finish"):
                startup_turns.finish()
            from Gui import ribbon
            ribbon.ensure_pages()
        except Exception:
            pass
        try:
            _body()
        finally:
            _shutdown()


    try:
        from PySide6 import QtCore, QtWidgets
        if QtWidgets.QApplication.instance() is None:
            # No application object yet means no event dispatcher to own a timer;
            # running inline is worse than useless (nothing is built yet), so this
            # is recorded as a driver error rather than attempted.
            raise RuntimeError("no QApplication at driver load; cannot schedule GUI work")
        # The event loop has not started yet: this runs during FoamCAD's startup.
        # Deferring by a settle interval lets the main window, workbench list, and
        # dock system finish building before anything interrogates them.
        QtCore.QTimer.singleShot(_SETTLE, _main)
        # Watchdog: if _main deadlocks on a modal dialog the session still ends,
        # and ends visibly (no session file, or an unfinished one) rather than
        # hanging until an external kill erases the distinction.
        QtCore.QTimer.singleShot(_SETTLE + _WATCHDOG, _watchdog)
    except Exception:
        # Record the failure to *schedule*. Without this the host sees only a
        # missing session file and cannot tell "the driver never loaded" from
        # "the driver loaded and Qt never dispatched it" -- two different bugs.
        try:
            _write({
                "format": "foamcad.gui-evidence-session", "version": 1,
                "run_token": _TOKEN, "started_at": _STARTED, "finished_at": _iso(),
                "gui_up": False, "qt_version": _qt_version(), "exe": "",
                "product_version": "", "build_revision": "", "records": [],
                "overall_ok": False,
                "driver_error": "could not schedule GUI work:\n" + traceback.format_exc(),
            })
        except Exception:
            pass


# Module level: the call is the only statement that has to resolve a name
# here, and it resolves in the same frame it was defined in.
_foamcad_gui_evidence_driver()
'''


_DRIVER = _DRIVER.replace("    # @KEY_GUARD@\n", textwrap.indent(_KEY_GUARD, "    "), 1)
_DRIVER = _DRIVER.replace("    # @POINTER_GUARD@\n", textwrap.indent(_POINTER_GUARD, "    "), 1)
_DRIVER = _DRIVER.replace("    # @QTEST_GUARD@\n", textwrap.indent(_QTEST_GUARD, "    "), 1)


# --------------------------------------------------------------------------
# host side


#: Name of the injected module. Prefixed so it cannot collide with a real
#: workbench, and stable so a stray directory is recognizable as ours.
DRIVER_MODULE = "FoamCADGuiEvidenceDriver"


def write_driver_module(scratch: Path) -> Path:
    """Materialize the driver as a FoamCAD module directory; return its path.

    FoamCAD initializes a module directory in two passes: ``Init.py`` in the
    App phase and ``InitGui.py`` in the GUI phase. Only the second has a
    QApplication, so the driver lives there; ``Init.py`` exists because a module
    directory without one is only half-recognized, and its absence is reported
    as an ignorable warning that reads like a failure.
    """
    module_dir = Path(scratch) / DRIVER_MODULE
    module_dir.mkdir(parents=True, exist_ok=True)
    (module_dir / "Init.py").write_text(
        "# SPDX-License-Identifier: LGPL-2.1-or-later\n"
        "# FoamCAD GUI evidence driver: App-phase placeholder. The session work\n"
        "# runs from InitGui.py, which is the phase that has a QApplication.\n",
        encoding="utf-8",
    )
    (module_dir / "InitGui.py").write_text(_DRIVER, encoding="utf-8")
    return module_dir


@dataclass
class GuiSessionResult:
    """The host's view of one GUI session: what ran, what it said, whether it counted."""

    ok: bool
    returncode: "int | None"
    timed_out: bool
    session: dict = field(default_factory=dict)
    scripts: tuple[str, ...] = ()
    foamcad: str = ""
    stdout_tail: str = ""
    stderr_tail: str = ""
    reason: str = ""
    verdict: str = ""  # PASS / FAIL / INCONCLUSIVE (rerun required: keys no check sent reached the session)
    session_file: str = ""  # BUG-3999: this session's own record file (printed by main)
    pid: "int | None" = None  # BUG-3999: the FoamCAD process of this session

    @property
    def passes(self) -> int:
        return sum(int(item.get("passes", 0)) for item in self.session.get("records", []))

    @property
    def failures(self) -> int:
        return sum(int(item.get("failures", 0)) for item in self.session.get("records", []))

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "verdict": self.verdict or ("PASS" if self.ok else "FAIL"),
            "returncode": self.returncode,
            "timed_out": self.timed_out,
            "reason": self.reason,
            "passes": self.passes,
            "failures": self.failures,
            "session": self.session,
            "stdout_tail": self.stdout_tail,
            "stderr_tail": self.stderr_tail,
            "session_file": self.session_file,
            "pid": self.pid,
        }


def keep_crash_file(source: Path, target: Path, attempts: int = 10, delay: float = 0.5) -> bool:
    """Copy a crash file; a dump still being written is retried, then skipped, so the session record is still written."""
    for attempt in range(attempts):
        try:
            shutil.copy2(str(source), str(target))
            return True
        except OSError as exc:  # WinError 32: the dump writer still holds it
            if attempt + 1 == attempts:
                print(f"WARNING: crash file {source} not kept: {exc}", file=sys.stderr)
                return False
            time.sleep(delay)
    return False


#: BUG-4449: the Diagnostics reports a session can leave (crash handler, hang watcher, faulthandler).
DIAGNOSTIC_PATTERNS = ("crash-*.dmp", "crash-*.txt", "hang-*.dmp", "hang-*.txt", "fault.log")


def session_log_path(session_file: Path) -> Path:
    """BUG-4449: the session's FoamCAD.log, written by FoamCAD itself (``--log-file``) beside the session record, so
    it outlives the isolated profile (gui_evidence used to start FoamCAD without a log file at all)."""
    session_file = Path(session_file)
    return session_file.with_name(session_file.stem + ".FoamCAD.log")


def profile_line(log: Path) -> str:
    """The log's ``User profile:`` line (BUG-4436: the profile the session used and what chose it), or ''."""
    try:
        text = Path(log).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""
    return next((line.strip() for line in text.splitlines() if "User profile:" in line), "")


def keep_logs(log: "Path | None", diagnostics: Sequence[Path], beside: Path) -> dict:
    """BUG-4449: copy the session log to ``<stem>.FoamCAD.log`` and the Diagnostics reports to ``<stem>.diagnostics/``
    next to the json *beside*; returns the record's ``logs`` entry naming the copies (and the log's profile line)."""
    beside = Path(beside)
    beside.parent.mkdir(parents=True, exist_ok=True)
    logs: dict = {"foamcad_log": "", "user_profile": "", "diagnostics": []}
    if log is not None and Path(log).is_file():
        target = session_log_path(beside)
        if Path(log).resolve() == target.resolve() or keep_crash_file(Path(log), target):
            logs.update(foamcad_log=str(target), user_profile=profile_line(target))
    for item in diagnostics:
        folder = beside.with_name(beside.stem + ".diagnostics")
        folder.mkdir(exist_ok=True)
        if keep_crash_file(Path(item), folder / Path(item).name):
            logs["diagnostics"].append(str(folder / Path(item).name))
    if not logs["foamcad_log"]:
        logs["note"] = "FoamCAD wrote no log file"
    return logs


def _tail(text: str, lines: int = 40) -> str:
    return "\n".join((text or "").splitlines()[-lines:])


#: BUG-3196: words FoamCAD's error output uses when it could not get memory while it started.
_MEMORY_WORDS = ("not enough memory", "out of memory", "memoryerror", "bad_alloc", "insufficient memory")
#: BUG-3196: how often a session that died of that is started again, and how long it waits first (seconds).
STARTUP_RETRIES = 1
STARTUP_RETRY_WAIT_S = 20


def startup_memory_failure(result: "GuiSessionResult") -> bool:
    """BUG-3196: the session left no record (no check ran) and FoamCAD's error output says memory ran out."""
    if result.ok or result.timed_out or result.session.get("records") or result.session.get("run_token"):
        return False
    return any(word in (result.stderr_tail or "").lower() for word in _MEMORY_WORDS)


def run_gui_session(root: Path, scripts: Sequence[Path], **options) -> GuiSessionResult:
    """`_session_once`, started again (`STARTUP_RETRIES`) when FoamCAD died for want of memory before any check ran
    (BUG-3196: the machine is shared). A session that still cannot start is INCONCLUSIVE with that reason, not a
    failed check."""
    result = _session_once(root, scripts, **options)
    retries = []
    for _attempt in range(STARTUP_RETRIES):
        if not startup_memory_failure(result):
            break
        retries.append(f"{result.reason}: {_tail(result.stderr_tail, 2)}")
        print(f"WARNING: FoamCAD did not start (not enough memory); starting it again in {STARTUP_RETRY_WAIT_S} s",
              file=sys.stderr)
        time.sleep(STARTUP_RETRY_WAIT_S)
        result = _session_once(root, scripts, **options)
    if retries:
        result.session["startup_retries"] = retries
    if startup_memory_failure(result):
        result.verdict = "INCONCLUSIVE"
        result.reason = (f"FoamCAD could not start: not enough memory ({len(retries) + 1} attempt(s)); no check ran, "
                         f"rerun when memory is free; {result.reason}")
    return result


def _session_once(
    root: Path,
    scripts: Sequence[Path],
    *,
    timeout: int = 900,
    settle_ms: int = 1500,
    session_path: "Path | None" = None,
    foamcad: "Path | None" = None,
) -> GuiSessionResult:
    """Run *scripts* inside one real Qt session and return the collected record.

    The session file is removed before launch and its ``run_token`` checked
    afterwards, so evidence from a previous session cannot be harvested as this
    one's — the same stale-pairing failure mode that produced phantom parity
    divergences.
    """
    root = Path(root).resolve()
    scripts = [Path(item).resolve() for item in scripts]
    missing = [str(item) for item in scripts if not item.is_file()]
    if not scripts:
        raise GuiEvidenceError("no scripts supplied to the GUI session")
    if missing:
        raise GuiEvidenceError(f"scripts not found: {missing}")

    exe = Path(foamcad) if foamcad else find_foamcad_gui(root)
    if exe is None:
        return GuiSessionResult(
            ok=False,
            returncode=None,
            timed_out=False,
            scripts=tuple(str(item) for item in scripts),
            reason="the FoamCAD GUI binary was not found; set FOAMCAD_GUI_EXE",
        )

    token = uuid.uuid4().hex
    scratch = Path(tempfile.mkdtemp(prefix="foamcad-gui-"))
    module_dir = write_driver_module(scratch)
    session_file = Path(session_path) if session_path else (scratch / "session.json")
    session_file.parent.mkdir(parents=True, exist_ok=True)
    # Clear first: an absent file is honest, a stale file is a lie.
    session_file.unlink(missing_ok=True)
    log_file = session_log_path(session_file)  # BUG-4449
    log_file.unlink(missing_ok=True)

    env = gui_env(root, exe)
    env[ENV_SESSION] = str(session_file)
    env[ENV_SCRIPTS] = os.pathsep.join(str(item) for item in scripts)
    env[ENV_TOKEN] = token
    env[ENV_SETTLE] = str(int(settle_ms))
    # The watchdog follows the host timeout (BUG-187): a fixed 30 minutes
    # ended long sessions with no record although the host allowed more.
    env[ENV_WATCHDOG] = str(max(1000, int(timeout) * 1000 - 30000))
    # A GUI session that stops for a crash dialog is a hung session, not a
    # failing one, and the difference is invisible in evidence. Suppress the
    # dialog so the process dies and the absent record reports the truth.
    env.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false")
    # BUG-2179: the sweep check's PNGs go to this run's folder, never the working directory.
    env.setdefault("FOAMCAD_SWEEP_NONPLANAR_OUT", str(scratch / "artifacts"))

    profile_mode = os.environ.get(ENV_PROFILE, "isolated").strip().lower() or "isolated"
    profile_info: dict = {"mode": profile_mode}
    profile_dir = None
    if profile_mode != "real":
        profile_dir, seeded = make_isolated_profile(scratch, VERSIONED_PROFILE)
        env["FOAMCAD_USER_HOME"] = str(profile_dir)
        env.pop("FOAMCAD_USER_DATA", None)
        env.pop("FOAMCAD_USER_TEMP", None)
        profile_info.update(dir=str(profile_dir), seeded=seeded, seed_source=str(VERSIONED_PROFILE),
                            seed_digest=seed_digest(VERSIONED_PROFILE))

    started = time.time()
    timed_out = False
    proc = subprocess.Popen(
        [str(exe), "--log-file", str(log_file), "-M", str(module_dir)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        cwd=str(root),
    )
    _adopt_into_kill_on_close_job(proc)
    disarm = _guard_session(proc)
    # BUG-1632: a fail-fast (0xC0000409) skips every in-process handler; a debug
    # attachment still receives it and writes the dump. On by default for sessions.
    watch = None
    if os.environ.get("FOAMCAD_CRASH_SUPERVISOR", "1") != "0":
        try:
            from crash_supervisor import attach  # noqa: PLC0415

            watch = attach(proc.pid, scratch / "crash-dumps")
        except Exception:  # noqa: BLE001 - the supervisor never decides a session
            watch = None
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        stdout, stderr, code = stdout or "", stderr or "", proc.returncode
    except subprocess.TimeoutExpired:
        # BUG-1491: ask the session to close before ending it, then collect what it printed.
        close_session(proc, grace=15.0)
        stdout, stderr = proc.communicate()
        stdout, stderr = stdout or "", stderr or ""
        code, timed_out = None, True
    finally:
        disarm()
    elapsed = time.time() - started
    crash_dumps = [str(item) for item in watch.finish()] if watch is not None else []
    # BUG-2563: the in-process handler writes crash-*.dmp and fault.log under the profile's Diagnostics,
    # which the removal below deleted; keep them beside the supervisor's dumps. BUG-4449: hang reports too, empty
    # files skipped, and a real profile under FOAMCAD_USER_HOME gives only the files this session wrote.
    reports: list = []
    home = env.get("FOAMCAD_USER_HOME") if profile_dir is None else None
    source = Path(profile_dir) if profile_dir is not None else (Path(home) if home else None)
    if source is not None and source.is_dir():
        kept = scratch / "crash-dumps"
        for item in [p for pattern in DIAGNOSTIC_PATTERNS for p in source.rglob(pattern)]:
            try:
                stat = item.stat()
            except OSError:
                continue
            if not stat.st_size or (profile_dir is None and stat.st_mtime < started - 2):
                continue
            kept.mkdir(parents=True, exist_ok=True)
            target = kept / item.name
            if keep_crash_file(item, target):
                (crash_dumps if target.suffix == ".dmp" else reports).append(str(target))
    if profile_dir is not None:
        profile_info["removed"] = remove_profile(profile_dir)

    session: dict = {}
    reason = ""
    if session_file.is_file():
        try:
            session = load_json(session_file)
        except ReleaseDataError as exc:
            reason = f"session record at {session_file} is unreadable: {exc}"
    else:
        reason = (
            f"the GUI session produced no record at {session_file} "
            f"(returncode={code}, timed_out={timed_out}); treating as FAILED"
        )

    if session and session.get("format") != SESSION_FORMAT:
        reason = f"session record has format {session.get('format')!r}, expected {SESSION_FORMAT!r}"
        session = {}
    if session and session.get("run_token") != token:
        reason = "session record carries a foreign run token; refusing to credit stale evidence"
        session = {}

    ok = bool(session) and bool(session.get("overall_ok")) and not timed_out
    if ok and not session.get("gui_up"):
        ok, reason = False, "the session ran without a GUI (GuiUp false); this is not GUI evidence"
    if not ok and not reason:
        driver_error = (session.get("driver_error") or "").strip()
        failed = [item.get("script") for item in session.get("records", []) if not item.get("ok")]
        reason = driver_error or (f"failing scripts: {failed}" if failed else "session reported not-ok")

    verdict, why = session_verdict(ok, session) if session else ("FAIL", "")
    if verdict == "INCONCLUSIVE":
        ok, reason = False, why + ("; " + reason if reason else "")

    result = GuiSessionResult(
        ok=ok,
        verdict=verdict,
        returncode=code,
        timed_out=timed_out,
        session=session,
        scripts=tuple(str(item) for item in scripts),
        foamcad=str(exe),
        stdout_tail=_tail(stdout),
        stderr_tail=_tail(stderr),
        reason=reason,
        session_file=str(session_file),
        pid=proc.pid,
    )
    if session:  # BUG-4063: the revision that was built, beside the exe's own stamp
        session.update(build_revisions(root, exe, str(session.get("build_revision") or "")))
    result.session.setdefault("elapsed_seconds", round(elapsed, 3))
    result.session.setdefault("profile", profile_info)
    # BUG-4449: the log (written beside the session record) and the Diagnostics reports, named in the record
    result.session["logs"] = {"foamcad_log": str(log_file) if log_file.is_file() else "",
                              "user_profile": profile_line(log_file), "diagnostics": reports}
    if crash_dumps:
        result.session.setdefault("crash_dumps", crash_dumps)
        if not result.ok:
            result.reason = f"{result.reason}; crash dump(s): {crash_dumps}"
    return result


def evidence_document(root: Path, result: GuiSessionResult) -> dict:
    """Wrap a session result in the provenance-stamped evidence envelope."""
    from provenance import BuildProvenance, ProvenanceError

    try:
        record = BuildProvenance.capture(root, profile="standard", production=False)
        provenance = {
            "source_revision": record.source_revision,
            "source_branch": record.source_branch,
            "dirty": record.dirty,
            "product_version": record.product_version,
            "record_digest": record.record_digest,
        }
    except ProvenanceError as exc:
        provenance = {"error": str(exc)}
    return {
        "format": FORMAT,
        "version": VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "core": result.foamcad,
        "scripts": list(result.scripts),
        "provenance": provenance,
        "run": result.to_dict(),
        "overall_ok": result.ok,
        "verdict": result.verdict or ("PASS" if result.ok else "FAIL"),
    }


def default_evidence_path(root: Path, scripts: Sequence[Path], now: "float | None" = None,
                          pid: "int | None" = None) -> Path:
    """BUG-3999: this run's own evidence file under build/release/gui-evidence; one shared file was overwritten by
    the next packet's run before its reader got to it."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() if now is None else now))
    stem = Path(scripts[0]).stem if scripts else "session"
    return Path(root) / "build" / "release" / "gui-evidence" / f"{stem}-{stamp}-{os.getpid() if pid is None else pid}.json"


def record_lines(result: GuiSessionResult) -> "list[str]":
    """BUG-3999: the lines naming this session's record file and FoamCAD process, printed after every run."""
    record = Path(result.session_file) if result.session_file else None
    if record is not None and record.is_file():
        line = f"session record: {record}"
    else:
        line = "session record: none written" + (f" (expected at {record})" if record is not None else "")
    return [line, f"FoamCAD pid: {result.pid if result.pid is not None else 'not started'}"]


def main(argv: "Sequence[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gui_evidence.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--script", action="append", default=[], required=True,
                        help="check script to run inside the GUI session (repeatable)")
    parser.add_argument("--root", help="source root (default: discovered upward)")
    parser.add_argument("--timeout", type=int, default=MAX_TIMEOUT_S,
                        help="seconds; at most %d (BUG-2402: split a longer check), or the check's declared long "
                             "session, at most %d (BUG-4492)" % (MAX_TIMEOUT_S, LONG_SESSION_MAX_S))
    parser.add_argument("--settle-ms", type=int, default=1500,
                        help="delay before the driver interrogates the built application")
    parser.add_argument("--json", type=Path, help="where to write the evidence document")
    parser.add_argument("--skip-build-check", action="store_true",
                        help="run even when build/release differs from src (BUG-561)")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else repo_root(Path(__file__).resolve())
    if root is None:
        print("ERROR: could not locate the source root (corpus/ + src/).", file=sys.stderr)
        return 2

    # BUG-561: a GUI run against a stale build copy tests code that is not in src.
    if not args.skip_build_check:
        import build_integrity
        refusal = build_integrity.require_fresh(root)
        # PLAN-024 W0-B: a worktree runtime (gui_slot.py --runtime) is the build copy to compare.
        runtime = os.environ.get("FOAMCAD_BUILD_DIR")
        if runtime and (Path(runtime) / "Mod" / "FoamCAD").is_dir():
            result = build_integrity.compare(root / "src" / "Mod" / "FoamCAD", Path(runtime) / "Mod" / "FoamCAD",
                                             build_tree=Path(runtime))
            refusal = None if build_integrity.is_fresh(result) else build_integrity.describe(result)
        if refusal:
            print("ERROR: refusing to run; the GUI session would test a stale build.\n" + refusal,
                  file=sys.stderr)
            return 2

    scripts = []
    for item in args.script:
        candidate = Path(item)
        if not candidate.is_absolute():
            candidate = (root / "src" / "Mod" / "FoamCAD" / item) if not (root / item).exists() else (root / item)
        scripts.append(candidate)

    # BUG-3041: a check's declared budget raises a shorter --timeout, never lowers it (capped at MAX_TIMEOUT_S, or
    # at the check's declared long session, BUG-4492)
    sources = [item.read_text(encoding="utf-8", errors="replace") for item in scripts if item.is_file()]
    cap = session_cap(sources)
    if args.timeout > cap:
        parser.error("--timeout %d is over %d s: one session holds the machine-wide GUI lock for all of it "
                     "(BUG-2402); split the check into shorter sessions" % (args.timeout, cap))
    timeout = session_timeout(args.timeout, sources)
    if timeout > MAX_TIMEOUT_S:
        print("  long session: %d s, declared by the check (BUG-4492)" % timeout)

    print("=" * 72)
    print("FoamCAD GUI evidence session")
    print(f"  root   : {root}")
    for item in scripts:
        print(f"  script : {item}")
    print("=" * 72)

    # BUG-715: the runner takes GUI.lock itself (reentrant when the caller holds it, see dirlock.py).
    try:
        # BUG-4492: a waiting runner outwaits the longest session a check may declare
        with dirlock.acquire(dirlock.gui_lock_path(), script="gui_evidence.py",
                             wait_s=max(dirlock.DEFAULT_WAIT_S, LONG_SESSION_MAX_S + 300)):
            result = run_gui_session(root, scripts, timeout=timeout, settle_ms=args.settle_ms)
    except dirlock.LockTimeout as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except GuiEvidenceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    for record in result.session.get("records", []):
        status = "PASS" if record.get("ok") else "FAIL"
        print(f"  [{status}] {record.get('script')}: "
              f"{record.get('passes')} pass / {record.get('failures')} fail")
        if record.get("real_moves_dropped"):
            print(f"         real pointer moves dropped during the check's own drags: {record['real_moves_dropped']}")
    keys = result.session.get("os_keys") or {}
    if keys.get("foreign_count") or keys.get("expected"):
        print(f"  operating-system keys: {keys.get('foreign_count', 0)} unexpected (dropped), "
              f"{keys.get('expected', 0)} from checks that declared real input")
    verdict = result.verdict or ("PASS" if result.ok else "FAIL")
    print(f"\nOVERALL: {verdict + ' (rerun required)' if verdict == 'INCONCLUSIVE' else verdict}")
    if result.reason:
        print(f"  reason: {result.reason}")
    for line in record_lines(result):
        print(line)

    output = args.json or default_evidence_path(root, scripts)
    logs = result.session.get("logs")
    if isinstance(logs, dict):  # BUG-4449: the log and Diagnostics reports next to the evidence document
        session_log = logs.get("foamcad_log") or ""
        kept = keep_logs(Path(session_log) if session_log else None, [Path(p) for p in logs.get("diagnostics") or ()],
                         output)
        kept["session_log"] = session_log
        result.session["logs"] = kept
        print(f"FoamCAD log: {kept['foamcad_log'] or 'none written'}")
        if kept["user_profile"]:
            print(f"  {kept['user_profile']}")
        for item in kept["diagnostics"]:
            print(f"diagnostics report: {item}")
    document = evidence_document(root, result)
    atomic_json(output, document)
    print(f"evidence written: {output}")
    return 0 if result.ok else (3 if result.verdict == "INCONCLUSIVE" else 1)


if __name__ == "__main__":
    raise SystemExit(main())
