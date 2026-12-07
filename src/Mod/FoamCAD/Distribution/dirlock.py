#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Directory locks (`SHARED.lock`, `GUI.lock`) that the scripts take themselves (BUG-700/715).

Concurrent agents serialise on two `mkdir`-style locks under the programme's Plan tree: SHARED.lock
around anything that builds or reads `build/release`, GUI.lock around a live GUI run. They were
conventions each caller had to remember (and sometimes did not, after a long wait). `locked_build.py`
and `gui_evidence.py` now call `acquire()`:

* free lock            -> build `<lock>.take-<token>/owner.txt` (`pid=<pid> script=<name> id=<token>`) and rename
  that directory to the lock (BUG-2601: one atomic step, so a script's lock is never seen without its owner);
  release at exit by renaming it away, then deleting it;
* held by the caller   -> reentrant, left in place. "Caller" is identified by `FOAMCAD_LOCK_OWNER=<name>`
  (or `acquire(owner=...)`) equal to the first line of `owner.txt`. A hand-made lock
  (`mkdir ...; echo <agent> > owner.txt`) held by a caller that passes no identity is someone else's and is
  waited for (BUG-1095: assuming it was the caller's let concurrent GUI runs overlap); `FOAMCAD_LOCK_STRICT=0`
  restores the old assumption;
* held by someone else -> wait (`LockTimeout` after `wait_s`, default 30 min, naming the holder);
* held by a script whose pid is gone -> stale: removed under `<lock>.reclaim` (an atomic `mkdir`), after reading
  the owner again inside it, so of several reclaimers only the first removes it and none removes the lock a
  reclaimer retook in the meantime; then retaken;
* a lock directory with no `owner.txt` (a hand-made lock between its `mkdir` and its `echo`, or one left
  half-deleted) is someone else's: wait and retry, never assume the caller holds it (BUG-2601).

`FOAMCAD_LOCK_DISABLE=1` turns locking off (unit tests, installed trees without a Plan directory).
"""
import ctypes
import os
import shutil
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

OWNER_ENV = "FOAMCAD_LOCK_OWNER"
STRICT_ENV = "FOAMCAD_LOCK_STRICT"
DISABLE_ENV = "FOAMCAD_LOCK_DISABLE"
SHARED_ENV = "FOAMCAD_SHARED_LOCK"
GUI_ENV = "FOAMCAD_GUI_LOCK"
DEFAULT_WAIT_S = 1800.0
_SHARED_REL = ("Plan", "artifacts", "thicken-w2-20261013", "SHARED.lock")
_GUI_REL = ("Plan", "artifacts", "thicken-t2-20261013", "GUI.lock")


class LockTimeout(RuntimeError):
    """The lock stayed held by someone else for the whole wait."""


def _is_programme_root(path):
    return (path / "Plan" / "artifacts").is_dir() and (path / "foamcad-src").is_dir()


def _programme_root(start=None):
    here = Path(start or __file__).resolve()
    for parent in here.parents:
        if _is_programme_root(parent):
            return parent
    # BUG-3012: a git worktree outside the programme folder; its .git file names
    # <main checkout>/.git/worktrees/<name>, and the main checkout sits in the programme root.
    for parent in here.parents:
        dot_git = parent / ".git"
        if dot_git.is_file():
            line = dot_git.read_text(encoding="utf-8", errors="replace").strip().splitlines()[:1]
            gitdir = Path(line[0][7:].strip()) if line and line[0].startswith("gitdir:") else None
            if gitdir is not None and gitdir.parent.name == "worktrees":
                root = gitdir.resolve().parents[3]
                if _is_programme_root(root):
                    return root
            break
    return None


def _path(env, rel, environ=None):
    environ = os.environ if environ is None else environ
    if environ.get(env):
        return Path(environ[env])
    root = _programme_root()
    return root.joinpath(*rel) if root else None


def shared_lock_path(environ=None):
    return _path(SHARED_ENV, _SHARED_REL, environ)


def gui_lock_path(environ=None):
    return _path(GUI_ENV, _GUI_REL, environ)


def _pid_alive(pid):
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _read_owner(lock):
    try:
        return (lock / "owner.txt").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _script_pid(owner_text):
    for token in (owner_text or "").split():
        if token.startswith("pid=") and token[4:].isdigit():
            return int(token[4:])
    return None


def _aside(lock, kind):
    """A unique sibling path of *lock* for a directory being built or taken away."""
    return lock.with_name("%s.%s-%s" % (lock.name, kind, uuid.uuid4().hex[:12]))


def _try_make(lock, stamp):
    """BUG-2601: build the lock with its owner file beside it, then rename it into place. The rename is atomic
    and fails while *lock* exists (on Windows whether or not it is empty). True when the caller now holds it."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    if lock.exists():
        return False
    staged = _aside(lock, "take")
    staged.mkdir()
    try:
        (staged / "owner.txt").write_text(stamp + "\n", encoding="utf-8")
        os.rename(staged, lock)
    except OSError:  # FileExistsError, or access denied while another process renames or deletes it
        shutil.rmtree(staged, ignore_errors=True)
        return False
    return True


def _take_away(lock, expected):
    """Rename *lock* aside and delete it if its owner text is still *expected*; True when it was removed.

    Of two processes removing the same lock only one wins the rename. If the owner changed between the
    caller's read and the rename (a stale lock already reclaimed and retaken by someone else), the directory
    is renamed back untouched."""
    gone = _aside(lock, "drop")
    try:
        os.rename(lock, gone)
    except OSError:
        return False
    if _read_owner(gone) != expected:
        try:
            os.rename(gone, lock)
        except OSError:  # the lock was retaken meanwhile; leave the other directory aside, never delete it
            pass
        return False
    shutil.rmtree(gone, ignore_errors=True)
    return True


def _release(lock, stamp, report, wait_s=10.0):
    """Remove the caller's own lock. On Windows a reader that has owner.txt open makes the rename fail for a
    moment, so retry; as a last resort delete it in place (readers then see no owner and wait)."""
    deadline = time.time() + wait_s
    while True:
        owner = _read_owner(lock)
        if owner is not None and owner != stamp:
            report("dirlock: %s is no longer ours (owner %r); left in place" % (lock, owner))
            return
        if not lock.exists() or _take_away(lock, stamp):
            return
        if time.time() >= deadline:
            shutil.rmtree(lock, ignore_errors=True)
            return
        time.sleep(0.005)


RECLAIM_GUARD_S = 60.0


def _reclaim(lock, stale):
    """Remove *lock* if its owner text is still *stale* (a dead process's), one reclaimer at a time."""
    guard = lock.with_name(lock.name + ".reclaim")
    try:
        guard.mkdir()
    except FileExistsError:
        try:  # a reclaimer that died inside the guard: the guard is only ever held for a moment
            if time.time() - guard.stat().st_mtime > RECLAIM_GUARD_S:
                guard.rmdir()
        except OSError:
            pass
        return False
    except OSError:
        return False
    try:
        return _read_owner(lock) == stale and _take_away(lock, stale)
    finally:
        try:
            guard.rmdir()
        except OSError:
            pass


@contextmanager
def acquire(lock, owner=None, wait_s=DEFAULT_WAIT_S, poll=5.0, report=print, environ=None,
            script=None):
    """Hold *lock* (a directory path) for the block; see the module docstring for the rules."""
    environ = os.environ if environ is None else environ
    if lock is None or environ.get(DISABLE_ENV) == "1":
        yield
        return
    lock = Path(lock)
    identity = (owner or environ.get(OWNER_ENV) or "").strip() or None
    stamp = "pid=%d script=%s id=%s" % (os.getpid(), script or Path(sys.argv[0]).name, uuid.uuid4().hex[:12])
    deadline = time.time() + wait_s
    announced = None
    while True:
        if _try_make(lock, stamp):
            taken = True
            break
        text = _read_owner(lock)
        if text is not None:
            first = text.splitlines()[0] if text else ""
            pid = _script_pid(first)
            if identity and first == identity:
                taken = False
                break
            if pid is not None and not _pid_alive(pid):
                if _reclaim(lock, text):
                    report("dirlock: removed stale %s (owner %r, process %d is gone)" % (lock, first, pid))
                continue
            if pid is None and not identity and environ.get(STRICT_ENV) == "0":
                report("dirlock: %s is held by %r; assuming the caller holds it (hand-made lock; "
                       "set %s=%s to make this explicit)" % (lock, first, OWNER_ENV, first))
                taken = False
                break
            holder = first
        elif lock.exists():  # BUG-2601: no owner.txt (yet) is not the caller's: wait and look again
            holder = "(no owner.txt)"
        else:
            continue  # released between the attempt and the read: try again at once
        if announced != holder:
            report("dirlock: %s is held by %r; waiting" % (lock, holder))
            announced = holder
        if time.time() >= deadline:
            raise LockTimeout("%s still held by %r after %.0f s; retry later, or set %s to the "
                              "owner's name if you hold it" % (lock, _read_owner(lock), wait_s, OWNER_ENV))
        time.sleep(poll)
    try:
        yield
    finally:
        if taken:
            _release(lock, stamp, report)
