# SPDX-License-Identifier: LGPL-2.1-or-later
"""Finding and recovering an interrupted document save (BUG-240).

FoamCAD saves ``X.foamcad`` by writing ``X.foamcad.<suffix>`` first and then
moving it over ``X.foamcad``; the old file becomes ``X.foamcad.bak`` (``X.<stamp>.FCBak`` before the rebrand). Builds
before the BUG-240 core fix renamed ``X.foamcad`` to the backup *first*, so a
process killed between the two renames left no ``X.foamcad`` at all -- only the
backup and the complete temporary file. With the fix the project file always
exists, but a kill after the temporary file is complete and before the final
move still leaves the newer state in the temporary file.

This module finds both cases and recovers them without deleting anything:

* ``missing``    -- no ``X.foamcad``: the newest valid temporary file (else the
  newest backup) is moved (temp) or copied (backup) to ``X.foamcad``.
* ``newer_temp`` -- ``X.foamcad`` exists but a valid temporary file is newer:
  it is copied to ``X-recovered-<stamp>.foamcad`` for the user to open; the
  project file is left alone.

Pure Python: nothing here imports FoamCAD, so it runs headless and in tests.
"""

from __future__ import annotations

import os
import re
import shutil
import time
import zipfile
from dataclasses import dataclass, field

#: ``.<8 hex>`` (FoamCAD core, BUG-224) or ``.<36-char UUID>`` (upstream).
_TEMP_SUFFIX = re.compile(
    r"^\.(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
)


def is_complete_document(path: str) -> bool:
    """True when ``path`` is a readable FCStd zip with an intact Document.xml."""
    from ..publish.foammesh_container import FoamCadFileError, open_document_zip  # noqa: PLC0415

    try:
        with open_document_zip(path) as archive:  # an encrypted .foamcad (tag checked) or a plain zip (F10)
            if "Document.xml" not in archive.namelist():
                return False
            return archive.testzip() is None
    except (OSError, zipfile.BadZipFile, EOFError, ValueError, FoamCadFileError):
        return False


@dataclass
class InterruptedSave:
    target: str
    state: str  # "missing" | "newer_temp"
    temps: list[str] = field(default_factory=list)  # complete temp files, newest first
    backups: list[str] = field(default_factory=list)  # newest first

    @property
    def source(self) -> str:
        """The file recovery would use."""
        return self.temps[0] if self.temps else self.backups[0]

    def describe(self) -> str:
        name = os.path.basename(self.target)
        if self.state == "missing":
            kind = "the newer, completely written save" if self.temps else "the last backup"
            return (f"{name} is missing: a save was interrupted. FoamCAD can restore it from "
                    f"{kind} ({os.path.basename(self.source)}).")
        return (f"A save of {name} was interrupted after the new version was written. FoamCAD "
                f"can open that newer version as a recovered copy; {name} is not changed.")

    def to_dict(self) -> dict:
        return {"target": self.target, "state": self.state, "source": self.source,
                "temps": list(self.temps), "backups": list(self.backups)}


def _newest_first(paths: list[str]) -> list[str]:
    return sorted(paths, key=lambda p: os.path.getmtime(p), reverse=True)


def _is_backup(entry: str, stem: str, ext: str) -> bool:
    """``X.<stamp>.FCBak`` (written before the rebrand) or ``X.foamcad.bak`` / ``X.<stamp>.foamcad.bak``."""
    lowered = entry.lower()
    if lowered.endswith(".fcbak"):
        middle = entry[len(stem) + 1:-len(".fcbak")]
    elif lowered.endswith(".bak"):
        middle = entry[len(stem) + 1:-len(".bak")]
        if middle.lower().endswith(ext.lower()) and ext:
            middle = middle[:-len(ext)]
    else:
        return False
    return "." not in middle


def scan(target: str) -> InterruptedSave | None:
    """The interrupted save of ``target`` (a .foamcad or .FCStd path), or None."""
    target = os.path.abspath(target)
    folder, name = os.path.split(target)
    try:
        entries = os.listdir(folder)
    except OSError:
        return None
    stem, ext = os.path.splitext(name)
    temps, backups = [], []
    for entry in entries:
        path = os.path.join(folder, entry)
        if entry.startswith(name) and _TEMP_SUFFIX.match(entry[len(name):]):
            if os.path.isfile(path) and is_complete_document(path):
                temps.append(path)
        elif entry.startswith(stem + ".") and os.path.isfile(path) and _is_backup(entry, stem, ext):
            backups.append(path)
    temps, backups = _newest_first(temps), _newest_first(backups)
    if not os.path.exists(target):
        if temps or backups:
            return InterruptedSave(target, "missing", temps, backups)
        return None
    if temps and os.path.getmtime(temps[0]) > os.path.getmtime(target):
        return InterruptedSave(target, "newer_temp", temps, backups)
    return None


def recovered_copy_path(target: str, now: float | None = None) -> str:
    stem, ext = os.path.splitext(target)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    candidate = f"{stem}-recovered-{stamp}{ext or '.foamcad'}"
    n = 1
    while os.path.exists(candidate):
        candidate = f"{stem}-recovered-{stamp}-{n}{ext or '.foamcad'}"
        n += 1
    return candidate


def copy_atomic(source: str, destination: str) -> None:
    """Copy ``source`` to ``destination`` so a failed copy (disk full, read-only
    folder) leaves no partial ``destination``: write beside it, then rename."""
    partial = f"{destination}.{os.getpid()}.partial"
    try:
        shutil.copy2(source, partial)
        os.replace(partial, destination)
    except BaseException:
        try:
            os.unlink(partial)
        except OSError:
            pass
        raise


def recover(found: InterruptedSave) -> str:
    """Recover ``found``; returns the path to open. Never deletes a file."""
    if found.state == "missing":
        if os.path.exists(found.target):
            raise FileExistsError(f"{found.target} exists again; nothing to recover")
        if found.temps:
            os.replace(found.temps[0], found.target)
        else:
            copy_atomic(found.backups[0], found.target)
        return found.target
    destination = recovered_copy_path(found.target)
    copy_atomic(found.temps[0], destination)
    return destination


def scan_many(targets) -> list[InterruptedSave]:
    """Interrupted saves among ``targets`` (e.g. the recent-files list), once each."""
    seen, found = set(), []
    for target in targets:
        if not target or not target.lower().endswith((".foamcad", ".fcstd")):
            continue
        key = os.path.normcase(os.path.abspath(target))
        if key in seen:
            continue
        seen.add(key)
        item = scan(target)
        if item is not None:
            found.append(item)
    return found
