# SPDX-License-Identifier: LGPL-2.1-or-later
"""Writing a set of files into a folder the user chose, whose other files are the user's own (F-26-1).

An export of FoamCAD keeps a record in the folder that names its files with their digests. ``unchanged`` says which of
them are still as FoamCAD wrote them; ``place_files`` replaces and removes those and nothing else.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from ..release.model import digest_file


def unchanged(folder: str, named: dict) -> set[str]:
    """The names of *named* (``{relative path: SHA-256}``) whose file in *folder* still has that content."""
    return {rel for rel, digest in named.items() if os.path.isfile(os.path.join(folder, rel))
            and digest_file(Path(folder, rel)) == digest}


def place_files(built: str, out: str, earlier, record: str) -> None:
    """Move the files of the folder *built* into *out*; the file *record* comes last.

    *earlier*: the relative paths in *out* that an earlier write put there and nobody changed; those not written again go.
    A file of the user under the name of a new one refuses the write. A failure leaves *out* as it was.
    """
    from .handlers import PublishError  # noqa: PLC0415

    new = [os.path.relpath(os.path.join(folder, name), built).replace(os.sep, "/")
           for folder, _dirs, names in os.walk(built) for name in names]
    new.sort(key=lambda rel: (rel == record, rel))
    ours = {os.path.normcase(rel): rel for rel in earlier}
    taken = [rel for rel in new if os.path.normcase(rel) not in ours and os.path.lexists(os.path.join(out, rel))
             and not unchanged(out, {rel: digest_file(Path(built, rel))})]
    if taken:
        raise PublishError("the chosen folder holds files under the names of the new ones that FoamCAD did not write, or "
                           f"that were changed since: {', '.join(taken)}. Move them away or choose another folder")
    made = [folder for folder in {os.path.dirname(rel) for rel in new} if not os.path.isdir(os.path.join(out, folder))]
    stage = tempfile.mkdtemp(prefix=".foamcad-", dir=out)
    aside, placed = [], []
    try:
        shutil.copytree(built, os.path.join(stage, "new"))
        for rel in {**ours, **{os.path.normcase(rel): rel for rel in new}}.values():
            path = os.path.join(out, rel)
            if os.path.isfile(path):
                kept = os.path.join(stage, f"{len(aside)}.old")
                os.replace(path, kept)
                aside.append((kept, path))
        for rel in new:
            path = os.path.join(out, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            os.replace(os.path.join(stage, "new", rel), path)
            placed.append(path)
    except OSError as exc:
        lost = []
        for path in placed:
            try:
                os.remove(path)
            except OSError:
                pass
        for kept, path in aside:
            try:
                os.replace(kept, path)
            except OSError:
                lost.append(os.path.basename(path))
        _remove_empty(out, made)
        if lost:   # the stage folder holds the only copies
            raise PublishError(f"the files could not be written: {exc}. The earlier files {', '.join(lost)} could not be "
                               f"put back; they are in {stage}") from exc
        shutil.rmtree(stage, ignore_errors=True)
        raise PublishError(f"the files could not be written, and the chosen folder is as it was: {exc}") from exc
    shutil.rmtree(stage, ignore_errors=True)
    _remove_empty(out, {os.path.dirname(rel) for rel in earlier})


def _remove_empty(out: str, folders) -> None:
    for folder in filter(None, folders):
        try:
            os.rmdir(os.path.join(out, folder))
        except OSError:   # not there, or not empty
            pass


__all__ = ["place_files", "unchanged"]
