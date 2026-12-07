#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Slot runner for live GUI sessions, and the per-worktree runtime they run on (PLAN-024 wave 0 lane B).

Replaces ``Plan/artifacts/gui-mcp-audit-20261116/preflight/gui_slot.sh`` and shares its slot directories, so the
two can run side by side until the shell runner is retired:

* six slots ``<slots>/GUI.slot1..6`` (``mkdir`` = take), each with an ``owner`` file ``"<lane> <pid> <epoch>"``;
  a slot is released only by the run whose token is in it;
* ``--exclusive`` announces itself with ``<slots>/GUI.excl`` (normal runs then take no new slot) and keeps every
  slot it gets until it holds all six; it keeps the machine-wide GUI lock, a normal run gets
  ``FOAMCAD_GUI_LOCK=<slot>/gui.lock`` of its own;
* while the old single lock ``<slots>/GUI.lock`` exists nothing is taken;
* ``gui_evidence.py`` gets ``--timeout 900`` unless the caller passes one; the runner is never wrapped in
  ``timeout``.

Added here:

* **runtime selection** (``--runtime <lane|baseline>``): a lane runtime is a light tree
  ``<worktrees>/runtime/p24-<lane>``: ``bin`` copied from the baseline build (the executables locate their home from
  their own path, so the copy makes the tree the application's home), ``lib``/``Ext``/``data``/``doc``/``LICENSES``
  and every other ``Mod/<name>`` as junctions to the baseline build, and ``Mod/FoamCAD`` a copy of the worktree's
  ``src/Mod/FoamCAD`` made from the file lists CMake copies. It is refreshed before every run (only changed files are
  copied). The baseline build is never written to;
* **copy-on-run**: the interpreter compiles this whole file before it runs, so editing it while slots are held
  cannot change a running copy (the shell runner read itself by offset: the 2026-11-18 incident);
* **stale-slot recovery**: a slot whose holder process is dead, or whose session is past its cap, is removed before
  each attempt to take one, and the removal is logged;
* **orphan report** and **queue time**: ``--status`` lists slots, holders, GUI sessions with no live holder, and the
  queue times of recent runs (``<slots>/GUI.slots.log.jsonl``);
* **headless counterpart**: ``--headless`` runs ``run_checks.py``, ``--cmd`` runs ``FoamCADCmd`` on the runtime.

Usage::

    python gui_slot.py <lane> [--exclusive] [--runtime <lane|baseline>] [--no-refresh] <gui_evidence args...>
    python gui_slot.py <lane> --headless [--runtime ...] <run_checks args...>
    python gui_slot.py <lane> --cmd [--runtime ...] <script.py> [args...]
    python gui_slot.py <lane> --refresh-only [--runtime ...]
    python gui_slot.py --status
    python gui_slot.py --recover
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

SLOTS_DIR = Path(os.environ.get("FOAMCAD_SLOTS_DIR", r"N:\FoamCAD\Plan\artifacts\gui-mcp-audit-20261116"))
WORKTREES = Path(os.environ.get("FOAMCAD_WORKTREES", r"F:\fOAMcad WORKTREES"))
MAIN_TREE = Path(os.environ.get("FOAMCAD_MAIN_TREE", r"N:\FoamCAD\foamcad-src"))
#: dirlock's machine-wide GUI lock; dirlock finds it only from a file inside N:\FoamCAD, not from a worktree.
MACHINE_GUI_LOCK = os.environ.get("FOAMCAD_MACHINE_GUI_LOCK", r"N:\FoamCAD\Plan\artifacts\thicken-t2-20261013\GUI.lock")
QT_PLUGINS = r"N:\FoamCAD\freecad-src\.pixi\envs\default\Library\lib\qt6\plugins"
SLOTS = 6
POLL_S = 10
MAX_WAIT_S = 3600
#: BUG-3273: gui_evidence's own default and cap (MAX_TIMEOUT_S). 300 s (watchdog 270 s) recorded slow checks
#: (worker_save, w3_budget, section5_matrix, surface_thicken_faces) as hangs when a caller passed no --timeout.
DEFAULT_TIMEOUT_S = 900
#: A running session older than its timeout plus this is past its cap (gui_evidence closes it at the timeout).
CAP_GRACE_S = 300
#: A shell-runner slot whose holder cannot be checked: its token time is taken before it waits (up to 60 min),
#: then the session runs up to 900 s.
SH_CAP_S = MAX_WAIT_S + 900 + CAP_GRACE_S
#: A slot directory still without an owner file after this long was left by a holder that died after its mkdir.
OWNERLESS_GRACE_S = 120
#: A slot that looks stale is checked again this much later, with a fresh process list, before it is removed.
CONFIRM_S = 2.0
LOG_NAME = "GUI.slots.log.jsonl"
RUNTIME_LINKS = ("lib", "Ext", "data", "doc", "LICENSES")
_BIN_SKIP = re.compile(r"(stale-zombie|_tests_run\.exe$|\.log$|\.FCStd$|\.lib$|\.pdb$)", re.I)
OWN_FLAGS = {"--exclusive", "--runtime", "--no-refresh", "--headless", "--cmd", "--refresh-only"}


# --------------------------------------------------------------------------------------------------------------
# pure helpers (unit-tested in Test/test_gui_slot.py)

def make_token(lane: str, pid: int, epoch: int) -> str:
    """The owner-file text; the same shape the shell runner writes."""
    return "%s %d %d" % (lane, pid, epoch)


def parse_token(text: "str | None"):
    """(lane, pid, epoch) from an owner file, or None."""
    parts = (text or "").strip().split()
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        return None
    return parts[0], int(parts[1]), int(parts[2])


def split_args(argv):
    """(lane, own options, passthrough). Own flags come straight after the lane, as ``--exclusive`` did."""
    argv = list(argv)
    if not argv:
        raise SystemExit("usage: gui_slot.py <lane> [options] <args...> | --status | --recover")
    if argv[0] in ("--status", "--recover"):
        return None, {argv[0][2:]: True}, argv[1:]
    lane, rest, opts = argv[0], argv[1:], {}
    while rest and rest[0] in OWN_FLAGS:
        flag = rest.pop(0)
        if flag == "--runtime":
            if not rest:
                raise SystemExit("gui_slot: --runtime needs a value (a lane letter, p24-<lane>, or baseline)")
            opts["runtime"] = rest.pop(0)
        else:
            opts[flag[2:].replace("-", "_")] = True
    if rest and rest[0] == "--":
        rest = rest[1:]
    return lane, opts, rest


def with_default_timeout(args, default=DEFAULT_TIMEOUT_S):
    """gui_evidence arguments with ``--timeout <default>`` added when the caller gave none."""
    if any(a == "--timeout" or a.startswith("--timeout=") for a in args):
        return list(args)
    return ["--timeout", str(default)] + list(args)


def missing_script(args, cwd) -> str | None:
    """BUG-3240: the script FoamCADCmd would run (the first argument that is not an option), when it is not a file.
    FoamCADCmd given a path that does not exist prints its banner and exits 0, which a runner scores as a pass."""
    script = next((a for a in args if not a.startswith("-")), None)
    if script is None:
        return None
    path = Path(script)
    if not path.is_absolute():
        path = Path(cwd) / path
    return None if path.is_file() else script


def timeout_of(args, default=DEFAULT_TIMEOUT_S) -> int:
    for i, a in enumerate(args):
        if a.startswith("--timeout="):
            return int(a.split("=", 1)[1])
        if a == "--timeout" and i + 1 < len(args):
            return int(args[i + 1])
    return default


def session_timeout_of(args, module) -> int:
    """BUG-4492: the session length gui_evidence will use: ``timeout_of`` raised to a check's declared budget or long
    session (relative scripts read under *module*), so a long session is not taken for one past its cap."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gui_evidence  # noqa: PLC0415 - heavy; only a GUI run needs it

    paths = [Path(module) / args[i + 1] for i, a in enumerate(args[:-1]) if a == "--script"]
    sources = [p.read_text(encoding="utf-8", errors="replace") for p in paths if p.is_file()]
    return gui_evidence.session_timeout(timeout_of(args), sources)


def resolve_runtime(name: str, worktrees: Path = WORKTREES, main_tree: Path = MAIN_TREE) -> dict:
    """Where a runtime's sources, home and build come from. *name*: ``baseline``, ``b``, ``p24-b`` or a path."""
    build = main_tree / "build" / "release"
    if name.lower() == "baseline":
        return {"name": "baseline", "kind": "baseline", "worktree": main_tree,
                "module_src": main_tree / "src" / "Mod" / "FoamCAD", "home": build, "build": build}
    candidate = Path(name)
    if candidate.is_absolute():
        worktree = candidate
    else:
        worktree = worktrees / (name if name.lower().startswith("p24-") else "p24-" + name.lower())
    label = worktree.name
    return {"name": label, "kind": "lane", "worktree": worktree,
            "module_src": worktree / "src" / "Mod" / "FoamCAD",
            "home": worktrees / "runtime" / label, "build": build}


def stale_reason(holder: "dict | None", token, now: float, alive) -> "str | None":
    """Why a slot is stale, or None while it is legitimately held.

    *holder*: this runner's ``holder.json`` (``pid``, ``created``, ``state``, ``session_started``, ``timeout``,
    ``child``: ``{pid, created}`` of its gui_evidence process) or
    None for a shell-runner slot. *token*: ``parse_token`` of the owner file (None when it has none yet).
    *alive*: ``alive(holder_or_token)`` -> True / False / None (cannot tell).
    """
    if holder is not None:
        started = holder.get("session_started")
        if started and holder.get("state") == "running":
            cap = int(holder.get("timeout") or DEFAULT_TIMEOUT_S) + CAP_GRACE_S
            if now - started > cap:
                return "session running %d s, over its cap of %d s" % (now - started, cap)
        if alive(holder) is False:
            child = holder.get("child")
            if child and alive(child) is not False:
                return None  # the holder died, its gui_evidence session is still running: wait for it
            return "holder process %s is gone" % holder.get("pid")
        return None
    if token is None:
        return None  # ownerless: the caller decides by directory age
    state = alive(token)
    if state is False:
        return "shell runner %d is gone" % token[1]
    if state is None and now - token[2] > SH_CAP_S:
        return "shell-runner slot %d s old (over %d s) and its holder cannot be checked" % (now - token[2], SH_CAP_S)
    return None


def is_bin_file(name: str) -> bool:
    """Files of the baseline ``bin`` a runtime needs (not stale-zombie copies, test runners, logs or documents)."""
    return not _BIN_SKIP.search(name)


_SET_RE = re.compile(r"^\s*set\(\s*(FoamCAD_\w+)\s*(.*)$", re.I)
_APPEND_RE = re.compile(r"^\s*list\(\s*APPEND\s+(FoamCAD_\w+)\s+(.*)\)\s*$", re.I)


def parse_cmake_lists(text: str) -> dict:
    """``{name: [items]}`` for every ``set(FoamCAD_... )`` block, plus ``list(APPEND FoamCAD_... )`` lines."""
    lists, current = {}, None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if current is None:
            m = _SET_RE.match(line)
            if m:
                current = lists.setdefault(m.group(1), [])
                tail = m.group(2).strip()
                if tail.endswith(")"):
                    current.extend(tail[:-1].split())
                    current = None
                elif tail:
                    current.extend(tail.split())
                continue
            m = _APPEND_RE.match(line)
            if m:
                lists.setdefault(m.group(1), []).extend(m.group(2).split())
            continue
        stripped = line.strip()
        if stripped.startswith(")"):
            current = None
            continue
        if stripped.endswith(")"):
            current.extend(stripped[:-1].split())
            current = None
            continue
        current.extend(stripped.split())
    return lists


def _expand(items, lists, seen=()):
    out = []
    for item in items:
        m = re.fullmatch(r"\$\{(FoamCAD_\w+)\}", item)
        if m:
            if m.group(1) not in seen:
                out += _expand(lists.get(m.group(1), []), lists, seen + (m.group(1),))
        elif "${" not in item and "\"" not in item:
            out.append(item)
    return out


def cmake_copy_list(text: str, gui: bool = True) -> list:
    """Relative paths CMake puts in ``build/Mod/FoamCAD``: ``FoamCAD_All_SRCS`` (with the Gui list when *gui*)
    through ``fc_copy_sources``, and ``Resources/fem-icons/<name>`` through ``file(COPY ...)``."""
    lists = parse_cmake_lists(text)
    names = [i for i in lists.get("FoamCAD_All_SRCS", [])]
    if not gui:
        names = [i for i in names if i != "${FoamCAD_Gui_SRCS}"]
    files = set(_expand(names, lists))
    files.update("Resources/fem-icons/" + n for n in lists.get("FoamCAD_FemIcon_NAMES", []) if "${" not in n)
    return sorted(files)


def sync_plan(src: dict, dst: dict):
    """(to copy, to delete) for ``{rel: (size, mtime_ns)}`` maps: copy what is missing or differs, delete extras."""
    copy = sorted(rel for rel, meta in src.items() if dst.get(rel) != meta)
    delete = sorted(rel for rel in dst if rel not in src)
    return copy, delete


def summarise_queue(entries, limit=20) -> dict:
    """Queue-time numbers of the last *limit* runs of the slot log."""
    recent = [e for e in entries if isinstance(e.get("queued_s"), (int, float))][-limit:]
    if not recent:
        return {"runs": 0}
    waits = sorted(e["queued_s"] for e in recent)
    return {"runs": len(recent), "max_queued_s": waits[-1], "median_queued_s": waits[len(waits) // 2],
            "total_queued_s": round(sum(waits), 1)}


# --------------------------------------------------------------------------------------------------------------
# processes

def process_created(pid: int):
    """Creation time (FILETIME int) of a running process, or None when there is none with that id."""
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except OSError:
            return None
        return 0
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return 0 if ctypes.get_last_error() == 5 else None  # access denied: it exists
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return 0
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


_SH_RUNNER = re.compile(r"gui_slot\.sh\"?\s+(\S+)")


def shell_runner_lanes(procs) -> set:
    """Lanes of the shell runners alive now, from their command lines (their tokens carry an MSYS pid, which a
    Windows process list does not show and another bash cannot check reliably)."""
    lanes = set()
    for p in procs:
        m = _SH_RUNNER.search(p.get("cmd") or "")
        if m:
            lanes.add(m.group(1))
    return lanes


def make_alive(procs_fn=None):
    """``alive(info)`` -> True / False / None for a holder.json dict (Windows pid + creation time) or a shell
    token; the process list for shell tokens is read once, on first need."""
    cache = {}

    def _alive(info):
        if isinstance(info, dict):
            created = process_created(int(info.get("pid") or 0))
            if created is None:
                return False
            return created == info.get("created") if info.get("created") and created else True
        if "procs" not in cache:
            cache["procs"] = (procs_fn or processes)()
        if not cache["procs"]:
            return None  # no process list: cannot tell
        if any(p.get("pid") == info[1] and "gui_slot" in (p.get("cmd") or "") for p in cache["procs"]):
            return True  # a gui_slot.py runner: its token carries its Windows pid
        return info[0] in shell_runner_lanes(cache["procs"])

    return _alive


# --------------------------------------------------------------------------------------------------------------
# slots

def _read(path: Path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _holder(slot: Path):
    text = _read(slot / "holder.json")
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _write_atomic(path: Path, text: str):
    """Write *text* to *path* so a reader sees the old or the new content, never a partial file."""
    tmp = path.with_name("%s.tmp-%d" % (path.name, os.getpid()))
    tmp.write_text(text, encoding="utf-8", newline="\n")
    for _ in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # a reader has it open (Windows): try again shortly
            time.sleep(0.05)
    os.replace(tmp, path)


class Slots:
    def __init__(self, root: Path, lane: str, report=print):
        self.root = Path(root)
        self.lane = lane
        self.report = report
        self.pid = os.getpid()
        self.token = make_token(lane or "status", self.pid, int(time.time()))
        self.created = process_created(self.pid)
        self.mine: list = []
        self.excl = False
        self.info: dict = {}

    def slot(self, n) -> Path:
        return self.root / ("GUI.slot%d" % n)

    def _holder_doc(self, state):
        doc = {"runner": "gui_slot.py", "pid": self.pid, "created": self.created, "lane": self.lane,
               "token": self.token, "state": state, "taken": time.time()}
        doc.update(self.info)
        return doc

    def _write_owner(self, path: Path, state):
        # holder.json first: a reader that finds the owner file then always finds holder.json too, and never
        # takes this slot for a shell runner's (P24-W0C-005)
        _write_atomic(path / "holder.json", json.dumps(self._holder_doc(state)))
        _write_atomic(path / "owner", self.token + "\n")

    def take(self, n) -> bool:
        try:
            self.slot(n).mkdir()
        except OSError:
            return False
        self._write_owner(self.slot(n), "waiting")
        self.mine.append(n)
        return True

    def mark_running(self, timeout, child=None):
        self.info.update(state="running", session_started=time.time(), timeout=timeout)
        if child:
            self.info["child"] = {"pid": child, "created": process_created(child)}
        for n in self.mine:
            if self._owned(self.slot(n)):
                doc = self._holder_doc("running")
                _write_atomic(self.slot(n) / "holder.json", json.dumps(doc))

    def _owned(self, path: Path) -> bool:
        return (_read(path / "owner") or "").strip() == self.token

    def release(self):
        for n in self.mine:
            if self._owned(self.slot(n)):
                shutil.rmtree(self.slot(n), ignore_errors=True)
        self.mine = []
        excl = self.root / "GUI.excl"
        if self.excl and self._owned(excl):
            shutil.rmtree(excl, ignore_errors=True)
        self.excl = False

    def announce_exclusive(self) -> bool:
        if self.excl:
            return True
        try:
            (self.root / "GUI.excl").mkdir()
        except OSError:
            return False
        self._write_owner(self.root / "GUI.excl", "waiting")
        self.excl = True
        return True

    def try_acquire(self, exclusive: bool) -> bool:
        """One attempt, as one turn of the shell runner's loop. True when the run may start."""
        if (self.root / "GUI.lock").is_dir():
            return False
        if exclusive:
            if self.announce_exclusive():
                for n in range(1, SLOTS + 1):
                    if n not in self.mine:
                        self.take(n)
                return len(self.mine) == SLOTS
            return False
        if (self.root / "GUI.excl").is_dir():
            return False
        for n in range(1, SLOTS + 1):
            if self.take(n):
                return True
        return False

    def entries(self):
        """[(name, path)] of every slot-like directory (slots and the exclusive announcement)."""
        out = [("slot%d" % n, self.slot(n)) for n in range(1, SLOTS + 1)]
        out.append(("excl", self.root / "GUI.excl"))
        return out

    @staticmethod
    def _judge(path: Path, now: float, alive_fn):
        """(owner_text, reason) for one slot directory; reason is None while it is legitimately held."""
        owner_text = _read(path / "owner")
        holder = _holder(path)
        if owner_text is None and holder is None:
            try:
                age = now - path.stat().st_mtime
            except OSError:
                return owner_text, None
            return owner_text, (("no owner file for %d s" % age) if age > OWNERLESS_GRACE_S else None)
        return owner_text, stale_reason(holder, parse_token(owner_text), now, alive_fn)

    def recover(self, now=None, alive_fn=None, confirm_s=None) -> list:
        """Remove stale slots (never one of ours). Returns [(name, reason)].

        A slot is removed only when two checks *confirm_s* apart both find it stale with the same owner, the
        second with a fresh process list: one failed check never frees a slot (P24-W0C-005)."""
        now = time.time() if now is None else now
        confirm_s = CONFIRM_S if confirm_s is None else confirm_s
        removed = []
        for name, path in self.entries():
            if not path.is_dir() or (name.startswith("slot") and int(name[4:]) in self.mine):
                continue
            owner_text, reason = self._judge(path, now, alive_fn or make_alive())
            if not reason:
                continue
            time.sleep(confirm_s)
            again_owner, reason = self._judge(path, now + confirm_s, alive_fn or make_alive())
            if not reason or again_owner != owner_text:
                continue
            grave = path.with_name(path.name + ".reclaim-%d" % self.pid)
            try:
                path.rename(grave)
            except OSError:
                continue  # someone else reclaimed or released it first
            if _read(grave / "owner") != owner_text:
                try:
                    grave.rename(path)  # it changed hands between the read and the rename: put it back
                except OSError:
                    pass
                continue
            shutil.rmtree(grave, ignore_errors=True)
            removed.append((name, reason))
            self.report("gui_slot: recovered stale %s (%s; owner %r)" % (name, reason, (owner_text or "").strip()))
            log_event(self.root, {"event": "recovered", "slot": name, "reason": reason,
                                  "owner": (owner_text or "").strip(), "by": self.token})
        return removed


def log_event(root: Path, entry: dict):
    """Append one line. Two runs ending in the same second lost a line to an unlocked append (2026-11-19), so the
    append holds ``<log>.lock`` (mkdir); a lock older than 30 s is a dead writer's and is taken over.

    BUG-3081: a line was still lost under load. On Windows mkdir of a lock another writer is removing fails with
    access denied, not FileExistsError, and the append gave up; it now waits for that like a held lock. A writer
    that waits out the deadline appends without the lock rather than drop its line."""
    entry = dict(entry, at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    lock = Path(root) / (LOG_NAME + ".lock")
    deadline = time.time() + 10
    held = False
    while True:
        try:
            lock.mkdir()
            held = True
            break
        except OSError:  # held (FileExistsError), or being removed by its writer (PermissionError)
            try:
                if time.time() - lock.stat().st_mtime > 30:
                    lock.rmdir()
                    continue
            except OSError:
                pass
            if time.time() > deadline:
                break
            time.sleep(0.05)
    try:
        with open(Path(root) / LOG_NAME, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
    except OSError:
        pass
    finally:
        if held:
            try:
                lock.rmdir()
            except OSError:
                pass


def read_log(root: Path):
    out = []
    for line in (_read(Path(root) / LOG_NAME) or "").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


# --------------------------------------------------------------------------------------------------------------
# runtime

def _meta(path: Path):
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def _norm(path) -> str:
    text = str(path)
    for prefix in ("\\\\?\\", "\\??\\"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return os.path.normcase(os.path.normpath(text))


def ensure_junction(link: Path, target: Path) -> str:
    """Make *link* a junction to *target*. Returns "ok", "made" or "replaced"."""
    import _winapi
    if os.path.lexists(link):
        try:
            if _norm(os.readlink(link)) == _norm(target):
                return "ok"
        except OSError:
            pass
        if link.is_junction() or link.is_symlink():
            os.rmdir(link) if link.is_junction() else link.unlink()
        else:
            raise RuntimeError("%s exists and is not a junction; remove it by hand" % link)
        _winapi.CreateJunction(str(target), str(link))
        return "replaced"
    _winapi.CreateJunction(str(target), str(link))
    return "made"


def _git(worktree: Path, *args) -> str:
    try:
        return subprocess.run(["git", "-C", str(worktree), *args], capture_output=True, text=True,
                              timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def new_unlisted(worktree: Path, module_src: Path, listed: set, base="foamcad/plan-024") -> list:
    """Files the lane added (uncommitted, or committed since *base*) that CMakeLists does not copy yet."""
    prefix = "src/Mod/FoamCAD/"
    names = set()
    for line in _git(worktree, "status", "--porcelain", "--untracked-files=all", "--", prefix).splitlines():
        if line[:2] in ("??", "A ", "AM") and line[3:].startswith(prefix):
            names.add(line[3:].strip().strip('"')[len(prefix):])
    merge_base = _git(worktree, "merge-base", base, "HEAD").strip()
    if merge_base:
        for line in _git(worktree, "diff", "--name-only", "--diff-filter=A", merge_base, "HEAD", "--",
                         prefix).splitlines():
            if line.startswith(prefix):
                names.add(line[len(prefix):])
    return sorted(n for n in names if n not in listed and "__pycache__" not in n and (module_src / n).is_file())


class _DirLock:
    def __init__(self, path: Path, wait_s=600):
        self.path, self.wait_s = Path(path), wait_s

    def __enter__(self):
        deadline = time.time() + self.wait_s
        while True:
            try:
                self.path.mkdir()
                (self.path / "owner").write_text(str(os.getpid()), encoding="utf-8")
                return self
            except FileExistsError:
                pid = (_read(self.path / "owner") or "").strip()
                if pid.isdigit() and process_created(int(pid)) is None:
                    shutil.rmtree(self.path, ignore_errors=True)
                    continue
                if time.time() > deadline:
                    raise RuntimeError("runtime refresh lock %s held too long" % self.path)
                time.sleep(1)

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)


def refresh_runtime(rt: dict, report=print) -> dict:
    """Bring a lane runtime up to date with its worktree and the baseline build. Returns a summary."""
    if rt["kind"] != "lane":
        return {"runtime": "baseline", "home": str(rt["home"])}
    home, build, src = Path(rt["home"]), Path(rt["build"]), Path(rt["module_src"])
    if not (src / "CMakeLists.txt").is_file():
        raise RuntimeError("no worktree module at %s" % src)
    started = time.time()
    home.mkdir(parents=True, exist_ok=True)
    summary = {"runtime": rt["name"], "home": str(home), "worktree": str(rt["worktree"]), "warnings": []}
    with _DirLock(home / "refresh.lock"):
        # bin: a real copy, so the executables (and every worker they start) take this tree as their home.
        bin_src = {n: _meta(build / "bin" / n) for n in os.listdir(build / "bin")
                   if is_bin_file(n) and (build / "bin" / n).is_file()}
        (home / "bin").mkdir(exist_ok=True)
        bin_dst = {n: _meta(home / "bin" / n) for n in os.listdir(home / "bin") if (home / "bin" / n).is_file()}
        copy, delete = sync_plan(bin_src, bin_dst)
        for n in copy:
            try:
                shutil.copy2(build / "bin" / n, home / "bin" / n)
            except OSError as exc:
                summary["warnings"].append("bin/%s not refreshed (in use by a running session?): %s" % (n, exc))
        for n in delete:
            try:
                (home / "bin" / n).unlink()
            except OSError:
                pass
        summary["bin_copied"] = len(copy)
        for name in RUNTIME_LINKS:
            if (build / name).is_dir():
                ensure_junction(home / name, build / name)
        mod = home / "Mod"
        mod.mkdir(exist_ok=True)
        modules = {p.name for p in (build / "Mod").iterdir() if p.is_dir() and p.name != "FoamCAD"}
        for name in sorted(modules):
            ensure_junction(mod / name, build / "Mod" / name)
        for p in mod.iterdir():
            if p.name not in modules and p.name != "FoamCAD" and p.is_junction():
                os.rmdir(p)
        # Mod/FoamCAD: what CMake would copy, plus files the lane added that wait for a CMakeLists patch.
        cmake_text = (src / "CMakeLists.txt").read_text(encoding="utf-8", errors="replace")
        listed = cmake_copy_list(cmake_text, gui=True)
        missing = [rel for rel in listed if not (src / rel).is_file()]
        if missing:
            summary["warnings"].append("listed in CMakeLists.txt but missing from the worktree: %s" % missing[:10])
        extra = new_unlisted(Path(rt["worktree"]), src, set(listed))
        if extra:
            summary["warnings"].append("not in CMakeLists.txt (copied anyway; send the lead a patch request): %s"
                                       % extra)
        wanted = {rel: _meta(src / rel) for rel in listed + extra if (src / rel).is_file()}
        target = mod / "FoamCAD"
        target.mkdir(exist_ok=True)
        have = {}
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for f in filenames:
                full = Path(dirpath) / f
                have[full.relative_to(target).as_posix()] = _meta(full)
        copy, delete = sync_plan(wanted, have)
        for rel in copy:
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / rel, target / rel)
        for rel in delete:
            try:
                (target / rel).unlink()
            except OSError as exc:
                summary["warnings"].append("could not delete %s: %s" % (rel, exc))
        summary.update(files=len(wanted), copied=len(copy), deleted=len(delete), unlisted=extra,
                       commit=_git(Path(rt["worktree"]), "rev-parse", "--short", "HEAD").strip(),
                       dirty=bool(_git(Path(rt["worktree"]), "status", "--porcelain", "--", "src/Mod/FoamCAD").strip()),
                       seconds=round(time.time() - started, 2),
                       refreshed_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        (home / "runtime.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    for w in summary["warnings"]:
        report("gui_slot: WARNING " + w)
    report("gui_slot: runtime %s refreshed from %s @%s%s: %d files, %d copied, %d deleted, bin %d copied, %.1f s"
           % (rt["name"], rt["worktree"], summary["commit"], " (dirty)" if summary["dirty"] else "",
              summary["files"], summary["copied"], summary["deleted"], summary["bin_copied"], summary["seconds"]))
    return summary


def pixi_env() -> Path:
    return Path(os.environ.get("FOAMCAD_PIXI_ENV", str(MAIN_TREE / ".pixi" / "envs" / "default")))


def run_env(rt: dict, gui_lock: "str | None") -> dict:
    """The environment of CLAUDE.md section 4, pointed at the runtime."""
    pixi = pixi_env()
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(pixi), str(pixi / "Library" / "bin"), str(pixi / "Scripts"),
                                   str(pixi / "DLLs"), str(pixi / "Library" / "mingw-w64" / "bin"),
                                   env.get("PATH", "")])
    env["PYTHONHOME"] = str(pixi)
    env["PYTHONNOUSERSITE"] = "1"
    env["QT_PLUGIN_PATH"] = QT_PLUGINS
    env["QT_QPA_PLATFORM_PLUGIN_PATH"] = QT_PLUGINS + "\\platforms"
    env["FOAMCAD_PIXI_ENV"] = str(pixi)
    for key in ("FOAMCAD_GUI_EXE", "FOAMCAD_CMD_EXE", "FOAMCAD_BUILD_DIR"):
        env.pop(key, None)
    if rt["kind"] == "lane":
        home = Path(rt["home"])
        env["FOAMCAD_BUILD_DIR"] = str(home)
        env["FOAMCAD_GUI_EXE"] = str(home / "bin" / "FoamCAD.exe")
        env["FOAMCAD_CMD_EXE"] = str(home / "bin" / "FoamCADCmd.exe")
    env["FOAMCAD_RUNTIME"] = rt["name"]
    if gui_lock:
        env["FOAMCAD_GUI_LOCK"] = gui_lock
    return env


# --------------------------------------------------------------------------------------------------------------
# status and orphans

def processes():
    """[{pid, ppid, name, created, ws_mb, cmd}] of FoamCAD and python processes (one CIM query)."""
    script = ("Get-CimInstance Win32_Process -Filter \"Name='FoamCAD.exe' or Name='FoamCADCmd.exe' or "
              "Name='python.exe' or Name='bash.exe'\" | Select-Object ProcessId,ParentProcessId,Name,WorkingSetSize,CommandLine,"
              "@{n='Created';e={$_.CreationDate.ToString('s')}} | ConvertTo-Json -Compress")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                             timeout=60).stdout.strip()
        rows = json.loads(out) if out else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    rows = rows if isinstance(rows, list) else [rows]
    return [{"pid": r.get("ProcessId"), "ppid": r.get("ParentProcessId"), "name": r.get("Name"),
             "created": r.get("Created"), "ws_mb": round((r.get("WorkingSetSize") or 0) / 2 ** 20),
             "cmd": r.get("CommandLine") or ""} for r in rows]


def find_orphans(procs, holder_pids) -> list:
    """GUI evidence sessions (FoamCAD.exe started with ``-M <foamcad-gui-...>``) whose chain of parents holds no
    live slot holder: started outside the slot runner, or left by one that died."""
    by_pid = {p["pid"]: p for p in procs}
    out = []
    for p in procs:
        if p["name"] != "FoamCAD.exe" or "foamcad-gui-" not in p["cmd"]:
            continue
        chain, cur, seen = [], p, set()
        while cur and cur["ppid"] in by_pid and cur["ppid"] not in seen:
            seen.add(cur["ppid"])
            cur = by_pid[cur["ppid"]]
            chain.append(cur["pid"])
        if not set(chain) & set(holder_pids):
            out.append(dict(p, parents=chain))
    return out


def status(root: Path, report=print) -> int:
    slots = Slots(root, None, report)
    now = time.time()
    report("gui_slot status  %s  (slots dir %s)" % (time.strftime("%H:%M:%S"), root))
    report("  old single lock GUI.lock: %s" % ("PRESENT (nothing is taken)" if (root / "GUI.lock").is_dir() else "absent"))
    holder_pids = []
    procs = processes()
    check = make_alive(lambda: procs)
    for name, path in slots.entries():
        if not path.is_dir():
            report("  %-6s free" % name)
            continue
        owner_text = (_read(path / "owner") or "").strip()
        token, holder = parse_token(owner_text), _holder(path)
        if holder:
            holder_pids.append(holder.get("pid"))
            runner = "py  runtime=%s state=%s" % (holder.get("runtime", "?"), holder.get("state"))
            age = now - (holder.get("session_started") or holder.get("taken") or now)
        else:
            runner = "sh"
            age = now - token[2] if token else 0
            if token:
                holder_pids.append(None)
        reason = stale_reason(holder, token, now, check) if (holder or token) else (
            "no owner file" if not owner_text else None)
        report("  %-6s held by %-24s %s age %4d s%s" % (name, owner_text or "(no owner)", runner, age,
                                                      ("  STALE: " + reason) if reason else ""))
    sessions = [p for p in procs if p["name"] == "FoamCAD.exe"]
    report("  FoamCAD.exe processes: %d (%s)" % (len(sessions), ", ".join(
        "%d %d MB%s" % (p["pid"], p["ws_mb"], " session" if "foamcad-gui-" in p["cmd"] else "") for p in sessions)))
    # A shell runner's holder is a bash process, whose Windows pid is not in its token: its sessions have a bash
    # parent chain. Count every live bash or python ancestor that runs a slot runner as a holder.
    runner_pids = [p["pid"] for p in procs if "gui_slot" in p["cmd"] or "gui_evidence.py" in p["cmd"]]
    orphans = find_orphans(procs, [pid for pid in holder_pids if pid] + runner_pids)
    report("  orphan sessions (no live slot runner above them): %s" % (
        ", ".join("%d (%d MB, started %s)" % (o["pid"], o["ws_mb"], o["created"]) for o in orphans) or "none"))
    q = summarise_queue([e for e in read_log(root) if e.get("event") == "run"])
    report("  queue (last %d runs): %s" % (q.get("runs", 0), json.dumps(q)))
    return 0


# --------------------------------------------------------------------------------------------------------------
# main

def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass
    lane, opts, rest = split_args(sys.argv[1:] if argv is None else argv)
    if opts.get("status"):
        return status(SLOTS_DIR)
    if opts.get("recover"):
        removed = Slots(SLOTS_DIR, "recover").recover()
        print("gui_slot: recovered %d stale slot(s)" % len(removed))
        return status(SLOTS_DIR)
    rt = resolve_runtime(opts.get("runtime", "baseline"))
    if opts.get("refresh_only"):
        refresh_runtime(rt)
        return 0
    if not opts.get("no_refresh"):
        refresh_runtime(rt)
    pixi = pixi_env()
    python = str(pixi / "python.exe")
    module = Path(rt["module_src"])
    print("gui_slot: runtime %s (home %s, sources %s)" % (rt["name"], rt["home"], module))

    if opts.get("cmd") or opts.get("headless"):
        env = run_env(rt, None)
        if opts.get("cmd"):
            missing = missing_script(rest, module)
            if missing is not None:
                print("gui_slot: MISSING-SCRIPT %r (not a file under %s); nothing run" % (missing, module))
                return 2
            command = [str(Path(rt["home"]) / "bin" / "FoamCADCmd.exe"), *rest]
        else:
            command = [python, str(module / "Distribution" / "run_checks.py"), *rest]
        return subprocess.call(command, cwd=str(module), env=env)

    exclusive = bool(opts.get("exclusive"))
    slots = Slots(SLOTS_DIR, lane)
    timeout = session_timeout_of(rest, module)
    slots.info.update(runtime=rt["name"], timeout=timeout, exclusive=exclusive,
                      scripts=[rest[i + 1] for i, a in enumerate(rest[:-1]) if a == "--script"])

    def _stop(signum, _frame):
        raise SystemExit(128 + int(signum))

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), _stop)
            except (OSError, ValueError):
                pass
    started = time.time()
    rc = 4
    try:
        while True:
            slots.recover()
            if slots.try_acquire(exclusive):
                break
            if time.time() - started >= MAX_WAIT_S:
                print("gui_slot: no slot after 60 min")
                log_event(SLOTS_DIR, {"event": "gave-up", "lane": lane, "queued_s": round(time.time() - started)})
                return 3
            time.sleep(POLL_S)
        queued = round(time.time() - started, 1)
        print("gui_slot: %s holds slot(s) %s after %ss at %s" % (lane, " ".join(map(str, slots.mine)), queued,
                                                                time.strftime("%H:%M:%S")))
        lock = MACHINE_GUI_LOCK if exclusive else str(slots.slot(slots.mine[0]) / "gui.lock").replace("\\", "/")
        env = run_env(rt, lock)
        run_started = time.time()
        child = subprocess.Popen([python, str(module / "Distribution" / "gui_evidence.py"), *with_default_timeout(rest)],
                                 cwd=str(module), env=env)
        slots.mark_running(timeout, child.pid)
        rc = child.wait()
        held = round(time.time() - run_started, 1)
        print("gui_slot: %s released slot(s) %s at %s, rc=%s, queued %ss, ran %ss" % (
            lane, " ".join(map(str, slots.mine)), time.strftime("%H:%M:%S"), rc, queued, held))
        log_event(SLOTS_DIR, {"event": "run", "lane": lane, "runtime": rt["name"], "slots": slots.mine,
                              "exclusive": exclusive, "queued_s": queued, "ran_s": held, "rc": rc,
                              "scripts": slots.info.get("scripts")})
        return rc
    finally:
        slots.release()


if __name__ == "__main__":
    raise SystemExit(main())
