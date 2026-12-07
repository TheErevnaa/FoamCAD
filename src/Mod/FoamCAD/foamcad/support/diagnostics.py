# SPDX-License-Identifier: LGPL-2.1-or-later
"""Crash diagnostics (Master Plan FC1 deliverable, WP-A5).

What a crash report is for: turning "it crashed" into a fact. §6.8's rule that
narrative claims are not acceptance criteria has an operational twin -- a user
saying "it broke" is not a diagnosis, and neither is a traceback with no
statement of what it was running inside.

**This module is opinionated about one thing, for a reason.** A report records
where each shipped library was *actually loaded from*, and compares it to what
the binary was *built against*. That is not general-purpose environment
reporting: it is the specific fact that made this distribution's worst bug
expensive. A globally pip-installed PySide6 preceded the bundled one on
sys.path and failed with

    DLL load failed while importing QtCore: The specified procedure could
    not be found

which names neither PySide6, nor the version conflict, nor the fact that a
foreign copy was loaded at all. It was first diagnosed as a defect in the
platform's Qt stack -- upstream, not ours, nothing to fix -- and that was wrong
twice over. `Init.py` now prevents it; this reports it, because prevention that
cannot be observed is indistinguishable from luck when the next variant appears.

Pure: `Environment` is plain data assembled by the caller. Nothing here imports
FoamCAD, so the reporter is testable without one.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Library:
    """Where a shipped library came from, and what we expected.

    `build_version` is what the binary was compiled against, read from
    FoamCAD's own config; `runtime_version` is what actually imported. They are
    separate fields because they can disagree, and when they do it is usually
    the whole answer.
    """

    name: str
    runtime_version: str = ""
    build_version: str = ""
    location: str = ""

    # Whether a library is *foreign* is deliberately not a property here: it
    # needs the install root, which only `Environment` knows. A property that
    # answered from this dataclass alone could only ever return a guess.

    @property
    def skewed(self) -> bool:
        """Built against one version, running against another."""
        if not self.runtime_version or not self.build_version:
            return False
        return self.runtime_version != self.build_version

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "runtime_version": self.runtime_version,
            "build_version": self.build_version,
            "location": self.location,
            "skewed": self.skewed,
        }


@dataclass(frozen=True)
class Environment:
    """Everything a report must say about where the failure happened."""

    product: str = "FoamCAD"
    version: str = ""
    build_revision: str = ""
    build_date: str = ""
    python: str = ""
    platform: str = ""
    executable: str = ""
    #: Every directory that legitimately belongs to this installation.
    #:
    #: Plural, and that is not future-proofing. A FoamCAD distribution spans at
    #: least two roots -- the executable's home and the Python prefix its
    #: site-packages live under -- and in a build tree they are not even
    #: siblings. Checking against one root reports the *bundled* PySide6 as
    #: foreign on every developer run, and a reporter that cries wolf every time
    #: is one whose warnings get skimmed past on the day it is right.
    install_roots: tuple[str, ...] = ()
    user_dir: str = ""
    log_file: str = ""
    profile: str = ""
    mode: str = ""
    libraries: tuple[Library, ...] = ()
    path_entries: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)

    def _outside(self, location: str) -> bool:
        """Outside *every* root, or not decidable.

        With no location or no roots we cannot tell, and an unknown is not a
        failure -- the same rule the reconciler's `_lineage_ok` follows.
        """
        if not location or not self.install_roots:
            return False
        here = os.path.normcase(os.path.normpath(location))
        for candidate in self.install_roots:
            if not candidate:
                continue
            root = os.path.normcase(os.path.normpath(candidate))
            # `startswith(root)` alone would call C:\Program Files\FoamCAD-old
            # part of C:\Program Files\FoamCAD. The separator is what makes it
            # a containment test rather than a spelling test.
            if here == root or here.startswith(root + os.sep):
                return False
        return True

    @property
    def foreign(self) -> tuple[Library, ...]:
        """Libraries loaded from outside the installation.

        The one question worth asking first when a shipped binary fails to load
        a shipped library.
        """
        return tuple(lib for lib in self.libraries if self._outside(lib.location))

    @property
    def skewed(self) -> tuple[Library, ...]:
        return tuple(lib for lib in self.libraries if lib.skewed)

    def to_dict(self) -> dict:
        return {
            "product": self.product,
            "version": self.version,
            "build_revision": self.build_revision,
            "build_date": self.build_date,
            "python": self.python,
            "platform": self.platform,
            "executable": self.executable,
            "install_roots": list(self.install_roots),
            "user_dir": self.user_dir,
            "log_file": self.log_file,
            "profile": self.profile,
            "mode": self.mode,
            "libraries": [lib.to_dict() for lib in self.libraries],
            "foreign": [lib.name for lib in self.foreign],
            "skewed": [lib.name for lib in self.skewed],
            "notes": list(self.notes),
        }


def _sanitise(text: str) -> str:
    """Keep a filename safe and boring."""
    return "".join(c if c.isalnum() or c in "-_." else "-" for c in text)


def crash_report_path(directory: str, when: str, pid: int) -> str:
    """Where this crash goes.

    Timestamped and pid-stamped: two crashes must not overwrite each other, and
    the second one is often the informative one.
    """
    return os.path.join(directory, f"crash-{_sanitise(when)}-{int(pid)}.txt")


def render_report(env: Environment, when: str, traceback_text: str) -> str:
    """The report a user can paste and an engineer can act on.

    Ordered by what a reader needs first. The verdict leads, because a report
    whose one useful line is on page two is a report that gets skimmed.
    """
    lines: list[str] = []
    add = lines.append

    add(f"{env.product} crash report")
    add("=" * 60)
    add(f"when            {when}")
    add(f"version         {env.version}  ({env.build_revision} {env.build_date})".rstrip())
    add(f"profile / mode  {env.profile} / {env.mode}")
    add("")

    # -- the verdict, first --------------------------------------------
    foreign, skewed = env.foreign, env.skewed
    if foreign or skewed:
        add("LIKELY RELEVANT")
        add("-" * 60)
        for lib in foreign:
            add(
                f"  {lib.name} loaded from OUTSIDE this installation:\n"
                f"      {lib.location}\n"
                f"  A shipped library was shadowed by another copy. This is the\n"
                f"  first thing to rule out: it produces load errors that name\n"
                f"  neither the library nor the conflict."
            )
        for lib in skewed:
            add(
                f"  {lib.name} runtime {lib.runtime_version} != build "
                f"{lib.build_version}\n"
                f"  Built against one version, running against another."
            )
        add("")

    add("Traceback")
    add("-" * 60)
    add(traceback_text.rstrip() or "(none recorded)")
    add("")

    add("Environment")
    add("-" * 60)
    add(f"  python        {env.python}")
    add(f"  platform      {env.platform}")
    add(f"  executable    {env.executable}")
    for index, root in enumerate(env.install_roots):
        add(f"  install root  {root}" if index == 0 else f"                {root}")
    add(f"  user dir      {env.user_dir}")
    add(f"  log file      {env.log_file or '(none configured)'}")
    add("")

    if env.libraries:
        add("Libraries")
        add("-" * 60)
        for lib in env.libraries:
            flag = ""
            if lib in foreign:
                flag = "  <-- outside installation"
            elif lib.skewed:
                flag = "  <-- version skew"
            build = f" (built against {lib.build_version})" if lib.build_version else ""
            runtime = lib.runtime_version or "(not loaded)"
            add(f"  {lib.name:<12}  {runtime:<10} {build}{flag}".rstrip())
            if lib.location:
                add(f"               {lib.location}")
        add("")

    if env.notes:
        add("Notes")
        add("-" * 60)
        for note in env.notes:
            add(f"  {note}")
        add("")

    if env.path_entries:
        add("sys.path")
        add("-" * 60)
        for entry in env.path_entries:
            add(f"  {entry}")
        add("")

    return "\n".join(lines)


#: The file name the Python console's compiler (codeop) gives a typed line.
CONSOLE_FILENAME = "<input>"


def console_error(exc_value, exc_traceback) -> bool:
    """BUG-4378: whether an exception came from a line typed in the Python console: a SyntaxError in it, or an
    error raised with the typed line as the outermost frame. The console prints those itself (PyErr_Print); they
    are not crashes, and 17 typos made 17 crash reports."""
    if isinstance(exc_value, SyntaxError) and getattr(exc_value, "filename", None) == CONSOLE_FILENAME:
        return True
    return exc_traceback is not None and exc_traceback.tb_frame.f_code.co_filename == CONSOLE_FILENAME


def make_excepthook(
    env_factory,
    directory: str,
    *,
    chain,
    clock,
    announce=None,
    writer=None,
):
    """An excepthook that writes a report and then gets out of the way.

    `env_factory` is called at crash time, not at startup, and that ordering is
    the point. The libraries worth reporting are the ones that *did* load, and
    at startup none of them have: `Init.py` runs before any workbench, and it
    must stay headless-safe, so it cannot import PySide6 to ask about PySide6.
    Asking at crash time reads what is already in `sys.modules` and forces
    nothing.

    `chain` is the hook that was installed before this one and is always called,
    even if writing the report fails. A diagnostics feature that swallows the
    host's own error handling has made the product worse: the crash a user came
    to report must still appear where they and FoamCAD expect it.

    Everything is injected -- factory, clock, writer, announcer, chain --
    because a crash reporter is exercised exactly when nothing else works, and
    one that can only be tested by crashing is one that is never tested.
    """
    write = writer or _write
    say = announce or (lambda _message: None)

    def hook(exc_type, exc_value, exc_traceback):
        if console_error(exc_value, exc_traceback):
            return chain(exc_type, exc_value, exc_traceback)  # BUG-4378: the console shows it; not a crash
        try:
            import traceback  # noqa: PLC0415 - stdlib, and only needed on a crash

            when = clock()
            text = "".join(
                traceback.format_exception(exc_type, exc_value, exc_traceback)
            )
            environment = env_factory()
            path = crash_report_path(directory, when, os.getpid())
            write(path, render_report(environment, when, text))
            # `announce` is handed a finished message, not a path, so a caller
            # can pass a bare logging function -- FoamApp.Console.PrintError --
            # with no wrapper. Init.py cannot write one: FoamCAD execs it with
            # separate globals and locals, so a lambda defined there may not
            # resolve `FoamCAD` when it is finally called, which on this path
            # would mean the crash reporter crashing.
            say("[%s] crash report written to %s\n" % (environment.product, path))
        except Exception:  # noqa: BLE001 - see below
            # A crash reporter that raises during a crash replaces the user's
            # problem with one of ours, and buries the original: the traceback
            # they needed is gone and ours is not actionable for them. Failing
            # silently is the lesser evil here, because `chain` still runs and
            # still shows them the real error.
            pass
        return chain(exc_type, exc_value, exc_traceback)

    return hook


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


#: fault.log restarts once it passes this size; the previous log is kept once.
FAULT_LOG_LIMIT = 1 << 20


def open_fault_log(directory: str, limit: int = FAULT_LOG_LIMIT):
    """Open ``directory/fault.log`` for appending, rotating it past `limit`.

    Every FoamCAD process appends here, so restarting the log by reopening it
    in "w" mode let each new launch wipe another process's native crash stack
    (BUG-102). The full log is copied to ``fault.log.1`` first and only then
    truncated -- a rename fails on Windows while other processes hold the log
    open. If the copy fails nothing is truncated: a large log beats a lost one.
    """
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "fault.log")
    handle = open(path, "a", encoding="utf-8")
    try:
        if os.path.getsize(path) > limit:
            shutil.copyfile(path, path + ".1")
            handle.truncate(0)
    except OSError:
        pass
    return handle


def fault_log_all_threads(platform: str) -> bool:
    """faulthandler's ``all_threads`` for fault.log: False on Windows (BUG-3850).

    On Windows faulthandler runs on every first-chance access violation, also those OCCT, the SEH
    translator or the shell catch on purpose. With all_threads it then walks every other thread's
    Python frames without the GIL while those threads run, and it faulted there itself: dump
    crash-27716 (Ctrl+S, the native Save dialog's modal loop on the GUI thread, a first-chance AV in
    windows.storage) died inside python314's traceback writer. The faulting thread's own frames stand
    still while it is in the handler, so they are safe to write; other threads' stacks come from the
    out-of-process hang watcher (Gui/native_stacks.py).
    """
    return platform != "win32"


#: Within one session fault.log stops growing past this size.
FAULT_LOG_CAP = 64 << 20


def watch_fault_log(handle, path: str, disable, cap: int = FAULT_LOG_CAP,
                    interval: float = 30.0, sleep=time.sleep):
    """Stop native fault logging once ``path`` passes `cap` bytes (BUG-2165).

    faulthandler on Windows logs access violations that OCC goes on to catch,
    so a process looping on a caught fault wrote ~1 MB/s and grew the log to
    24 GB in one session. A daemon thread checks the size every `interval`
    seconds; past `cap` it calls `disable` (faulthandler.disable) and notes it
    in the log. Minidumps (MainGui.cpp) are still written. Returns the thread.
    """
    def run():
        while True:
            sleep(interval)
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if size > cap:
                disable()
                handle.write("--- pid=%d %s fault.log passed %d MB; native fault logging stopped "
                             "for this process (crash minidumps are still written)\n"
                             % (os.getpid(), time.strftime("%Y-%m-%d %H:%M:%S"), cap >> 20))
                handle.flush()
                return

    thread = threading.Thread(target=run, name="FoamCAD fault-log cap", daemon=True)
    thread.start()
    return thread


#: Native crash minidumps kept in Diagnostics (Preferences > FoamCAD).
CRASH_DUMP_KEEP = 5


def prune_crash_dumps(directory: str, keep: int = CRASH_DUMP_KEEP) -> list:
    """Delete all but the newest `keep` ``crash-*.dmp`` files in `directory`.

    FoamCAD.exe writes one minidump per native crash (BUG-100, MainGui.cpp);
    each is tens of MB, so startup keeps only the newest. Returns the deleted
    paths. A dump another process still holds open is skipped, not an error.
    """
    try:
        names = [name for name in os.listdir(directory)
                 if name.startswith("crash-") and name.endswith(".dmp")]
    except OSError:
        return []
    def mtime(path):
        try:
            return os.path.getmtime(path)
        except OSError:  # pruned meanwhile by another starting process
            return 0.0

    paths = sorted((os.path.join(directory, name) for name in names), key=mtime, reverse=True)
    removed = []
    notes = []
    for path in paths[max(0, keep):]:
        try:
            size, stamp = os.path.getsize(path), os.path.getmtime(path)
            os.remove(path)
            removed.append(path)
            notes.append("%s%s %d bytes, written %s\n" % (
                PRUNED_MARK, os.path.basename(path), size, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp))))
        except OSError:
            pass
    if notes:  # BUG-2074: a pruned dump stays countable, so a crash is not hidden by the retention limit
        try:
            with open(os.path.join(directory, "fault.log"), "a", encoding="utf-8") as handle:
                handle.writelines(notes)
        except OSError:
            pass
    return removed


#: fault.log line prefix recording a dump that startup pruning deleted (BUG-2074).
PRUNED_MARK = "*** FoamCAD pruned crash dump "


def crash_dump_total(directory: str) -> int:
    """Native crashes recorded in `directory`: dumps still on disk plus dumps pruning deleted.

    ``len(glob("crash-*.dmp"))`` stops growing at CRASH_DUMP_KEEP because startup prunes (BUG-2074);
    this count does not.
    """
    try:
        names = os.listdir(directory)
    except OSError:
        return 0
    on_disk = sum(1 for name in names if name.startswith("crash-") and name.endswith(".dmp"))
    try:
        with open(os.path.join(directory, "fault.log"), encoding="utf-8", errors="replace") as handle:
            pruned = sum(1 for line in handle if line.startswith(PRUNED_MARK))
    except OSError:
        pruned = 0
    return on_disk + pruned
