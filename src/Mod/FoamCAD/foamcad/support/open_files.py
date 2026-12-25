# SPDX-License-Identifier: LGPL-2.1-or-later
"""One window per project file among the FoamCAD tabs of Erevnaa.AI (BUG-4907, handover section 6.6).

With ``EREVNAA_TAB_ID`` set, a window takes a file before it opens it: a lock file named after the path, in
``%LOCALAPPDATA%/FoamCAD/open-files``, with one byte locked for as long as this process has the document open. The
system lets go of that byte when the process ends, however it ends, so a crash leaves no lock behind (the empty file
that stays is used again). Without the variable nothing is locked and nothing is refused.

`open_here` is about this window's own documents, with or without the variable; `refusal` asks both before a file is
written over (PLAN-038 F-15-2).
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile

from .project_files import MODEL_SUFFIXES

TAB_ENV = "EREVNAA_TAB_ID"
#: {lock file: open descriptor} of this process.
_HELD: dict[str, int] = {}


def active(environ=os.environ) -> bool:
    return bool(str(environ.get(TAB_ENV) or "").strip())


def lock_path(path) -> str:
    folder = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "FoamCAD", "open-files")
    key = os.path.normcase(os.path.realpath(path))
    return os.path.join(folder, hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:32] + ".lock")


def _lock(name: str) -> int | None:
    """An open descriptor with the lock, or None when another process has it. OSError: the file cannot be made."""
    os.makedirs(os.path.dirname(name), exist_ok=True)
    descriptor = os.open(name, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            import msvcrt  # noqa: PLC0415

            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # noqa: PLC0415

            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return descriptor


def take(path) -> bool:
    """Whether this window may open *path*; it then has the file until `keep_only` lets it go."""
    if not active():
        return True
    name = lock_path(path)
    if name in _HELD:
        return True
    try:
        descriptor = _lock(name)
    except OSError:
        return True  # no lock folder: opening matters more than the lock
    if descriptor is None:
        return False
    _HELD[name] = descriptor
    return True


def elsewhere(path) -> bool:
    """Whether another tab has *path* open."""
    if not active() or lock_path(path) in _HELD or not os.path.exists(lock_path(path)):
        return False
    try:
        descriptor = _lock(lock_path(path))
    except OSError:
        return False
    if descriptor is None:
        return True
    os.close(descriptor)
    return False


def keep_only(paths) -> None:
    """Let go of every file that is not in *paths* (the files open in this window now)."""
    if not _HELD:
        return
    wanted = {lock_path(path) for path in paths}
    for name in [name for name in _HELD if name not in wanted]:
        os.close(_HELD.pop(name))
        try:
            os.remove(name)
        except OSError:  # another tab has just taken it
            pass


def same_file(a, b) -> bool:
    """Whether two paths name one file (case, separators, 8.3 short names and links resolved); an empty one is none."""
    if not a or not b:
        return False
    try:
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))
    except (TypeError, ValueError, OSError):
        return False


def open_here(path, besides=None):
    """The open document of this process whose file is *path*, or None; *besides*: the document that is saved there."""
    app = sys.modules.get("FoamApp")  # loaded by the host; without it nothing is open
    documents = app.listDocuments().values() if hasattr(app, "listDocuments") else ()
    skipped = getattr(besides, "Name", None)
    return next((d for d in documents if d.Name != skipped and same_file(getattr(d, "FileName", ""), path)), None)


def open_below(folder) -> bool:
    """Whether a document open in this process has its file in *folder* or below it."""
    app = sys.modules.get("FoamApp")
    if not folder or not hasattr(app, "listDocuments"):
        return False
    top = os.path.normcase(os.path.realpath(str(folder))) + os.sep
    return any(os.path.normcase(os.path.realpath(d.FileName)).startswith(top)
               for d in app.listDocuments().values() if getattr(d, "FileName", ""))


def refusal(path, besides=None) -> str:
    """Why *path* is not written over: another FoamCAD tab, or another document of this window, has it open. Else ""."""
    name = os.path.basename(str(path))
    if elsewhere(path):  # BUG-4937
        return f"{name} is open in another FoamCAD tab, so it is not saved over; use another file name"
    other = open_here(path, besides)
    if other is None:
        return ""
    return (f"{name} is open in this window as '{other.Label}', so it is not saved over; use another file name or "
            "close that document first")


def model_refusal(path) -> str:
    """Why an export of something else is not written to *path*: the name is that of a model (F-25-2). Else ""."""
    if not str(path).lower().endswith(MODEL_SUFFIXES):
        return ""
    return f"{os.path.basename(str(path))} is the name of a FoamCAD model; use another file name"


__all__ = ["TAB_ENV", "active", "lock_path", "take", "elsewhere", "keep_only", "same_file", "open_here", "open_below", "refusal",
           "model_refusal"]
