# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4773: the files a document links to, copied for its worker replicas.

A link to another file is kept as a path relative to the document's own file. A replica is opened from a temporary
folder, where such a path leads nowhere: its recompute left the components without a shape (BUG-3917). So the linked
files are copied to a temporary folder in the same places relative to each other, and the replica's own copy is
written where the document's file would be. Every link then resolves as it does in the user's folders, change sets
and saves carry the same relative paths, and no worker opens a file of the user (BUG-4548).

A copy can only stand for a linked document that is open here exactly as it is on disk. `state` says why it cannot.
"""

from __future__ import annotations

import os
import shutil
import threading
import uuid
from typing import Any, Callable

#: The linked files are copied while they are no larger than this together (every worker also loads them).
MOST_BYTES = 512 * 1024 * 1024
#: The longest path of a copy; the file calls of the kernel fail beyond 260 characters.
MOST_CHARACTERS = 240

#: Why a replica cannot stand for a document (`LinkedFiles.state`); the window says it translated.
NOT_SAVED, OTHER_NOT_SAVED, OTHER_CHANGED, OTHER_DRIVE, TOO_LARGE, NOT_READ, NOT_COPIED = REASONS = (
    "it is not saved yet", "'%s' is not saved yet", "'%s' has changes that are not saved", "'%s' is on another drive",
    "its linked files are larger than %s MB together", "its linked files cannot be read (%s)",
    "its linked files could not be copied")


def linked_documents(doc: Any) -> list:
    """The other documents `doc` depends on, those they depend on first; none when it cannot be asked."""
    ask = getattr(doc, "getDependentDocuments", None)
    return [] if ask is None else [d for d in ask() if d.Name != doc.Name]


def _unsaved(doc: Any) -> bool:
    return int(doc.ChangeSeq) > 0       # it counts from the open; the window hands in a better test (`modified`)


class LinkedFiles:
    """The copies of one document's linked files. Owner thread, but for the copying itself."""

    def __init__(self, doc: Any, root: str, modified: Callable[[Any], bool] = _unsaved):
        self.doc, self.root, self.modified = doc, root, modified
        self.done: Callable[[], None] | None = None     # called on the copying thread when it ends
        self.key: tuple = ()            # what the copies were made from
        self.folder = ""                # where the replica's own file goes
        self.companions: list = []      # [copy, document name, its Uid, its date] in the order to open them
        self._copied: bool | None = None                # None: under way
        self._roots: list = []

    def state(self) -> tuple[str, str]:
        """("none", ""): no links to other files; ("ready", ""): the copies stand; ("copying", ""); or
        ("refused", why): a replica cannot stand for this document now. Starts a new copy after a change."""
        try:
            others = linked_documents(self.doc)
            if not others:
                return "none", ""
            why, key = self._look(others)
        except Exception as exc:  # noqa: BLE001 - a cycle of links, a file or document going away
            return "refused", NOT_READ % exc
        if why:
            return "refused", why
        if key != self.key:
            self._copy(key)
        if self._copied is None:
            return "copying", ""
        return ("ready", "") if self._copied else ("refused", NOT_COPIED)

    def _look(self, others) -> tuple[str, tuple]:
        own = str(self.doc.FileName or "")
        if not own:
            return NOT_SAVED, ()
        folder, files, size = os.path.dirname(os.path.abspath(own)), [], 0
        for other in others:
            path = str(other.FileName or "")
            if not path or not os.path.isfile(path):
                return OTHER_NOT_SAVED % other.Label, ()
            if self.modified(other):
                return OTHER_CHANGED % other.Label, ()
            path = os.path.abspath(path)
            if os.path.splitdrive(path)[0].lower() != os.path.splitdrive(folder)[0].lower():
                return OTHER_DRIVE % other.Label, ()
            stat = os.stat(path)
            size += stat.st_size
            files.append((path, stat.st_size, stat.st_mtime_ns, other.Name, str(other.Uid), str(other.LastModifiedDate)))
        if size > MOST_BYTES:
            return TOO_LARGE % (MOST_BYTES >> 20), ()
        return "", (folder, tuple(files))

    def refuse(self) -> None:
        """The copies did not serve (a worker found them different): not again until a file changes."""
        self._copied = False

    def _copy(self, key: tuple) -> None:
        from .master import _install_save_guard  # noqa: PLC0415

        folder, files = key
        top = os.path.commonpath([folder] + [os.path.dirname(f[0]) for f in files])
        root = os.path.join(self.root, "linked-" + uuid.uuid4().hex[:8])
        self.key, self._copied = key, None
        self.folder = os.path.normpath(os.path.join(root, os.path.relpath(folder, top)))
        self.companions = [[os.path.join(root, os.path.relpath(f[0], top)), *f[3:]] for f in files]
        if max(map(len, [self.folder] + [c[0] for c in self.companions])) > MOST_CHARACTERS:
            self._copied = False
            return
        self._roots.append(root)
        for old in self._roots[:-2]:    # the last one may still be read by a worker
            shutil.rmtree(old, ignore_errors=True)
        del self._roots[:-2]
        _install_save_guard()
        threading.Thread(target=self._run, args=(key, self.folder, [c[0] for c in self.companions]),
                         name="foamcad-linked-files", daemon=True).start()

    def _run(self, key: tuple, folder: str, copies: list) -> None:
        from .master import _FileDigest  # noqa: PLC0415

        good = True
        try:
            os.makedirs(folder, exist_ok=True)
            for source, copy in zip(key[1], copies):
                os.makedirs(os.path.dirname(copy), exist_ok=True)
                job = _FileDigest(tuple(source[:3]), copy)      # gives way to a save of the file (BUG-3516)
                job.wait()
                good = good and bool(job.value)
        except OSError:
            good = False
        if self.key == key:
            self._copied = good
        if self.done is not None:
            self.done()

    def close(self) -> None:
        for root in self._roots:
            shutil.rmtree(root, ignore_errors=True)
        self._roots.clear()


__all__ = ["LinkedFiles", "linked_documents"]
