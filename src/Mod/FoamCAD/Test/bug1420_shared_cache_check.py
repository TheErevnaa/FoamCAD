# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1420: two FoamCAD processes at once must not trip over each other's documents in the shared user cache.

Every document keeps a transient folder in the user cache (``<exe>_Doc_<uuid>_<hash>_<pid>``, App/Document.cpp
getTransientDirectoryName); opening a file renames that folder to the file's UUID, closing deletes it. The cache
root is shared by every process, so this runs two child FoamCADCmd processes at the same time, each doing
CYCLES rounds of new document + box + save + close + open (its own file and one file both open) + save + close,
and fails on any cache warning ("Failed to rename", "Failed to create", "Removing transient directory failed",
"already exists"), a child error, or a transient folder of a child left behind after it exited.

Run with FoamCADCmd (run_checks.py --filter bug1420_shared_cache). ``BUG1420_CYCLES`` (default 40) per child.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

CHILD = r'''
import os, sys
import FreeCAD as App
import Part
work, shared, cycles = sys.argv[-3], sys.argv[-2], int(sys.argv[-1])
for i in range(cycles):
    doc = App.newDocument("C%d" % i)
    if i == 0:
        print("TRANSIENT SUFFIX=%s" % doc.TransientDir.rsplit("_", 1)[-1], flush=True)
    doc.addObject("Part::Box", "Box").Length = 1 + i
    doc.recompute()
    own = os.path.join(work, "own%d.FCStd" % (i % 4))
    doc.saveAs(own)
    App.closeDocument(doc.Name)
    for path in (own, shared):
        doc = App.openDocument(path)
        doc.recompute()
        if path == own:
            doc.save()
        App.closeDocument(doc.Name)
print("CHILD DONE pid=%d" % os.getpid(), flush=True)
'''
WARNINGS = ("Failed to rename", "Failed to create", "Removing transient directory failed", "already exists")

_failures: list[str] = []
_passes = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)
    if ok:
        _passes[0] += 1
    else:
        _failures.append(name)


def main() -> int:
    import FreeCAD as App

    cycles = int(os.environ.get("BUG1420_CYCLES", "40"))
    cache = Path(App.getUserCachePath())
    exe = App.ConfigGet("ExeName") or "FoamCAD"
    with tempfile.TemporaryDirectory(prefix="bug1420_") as folder:
        root = Path(folder)
        shared = root / "shared.FCStd"
        doc = App.newDocument("Shared")
        doc.addObject("Part::Box", "Box")
        doc.recompute()
        doc.saveAs(str(shared))
        App.closeDocument(doc.Name)
        script = root / "child.py"
        script.write_text(CHILD, encoding="utf-8")
        procs = []
        for n in range(2):
            work = root / f"w{n}"
            work.mkdir()
            procs.append(subprocess.Popen([sys.executable, str(script), str(work), str(shared), str(cycles)],
                                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                          errors="replace", cwd=str(work)))
        results = [(p.pid, *p.communicate(timeout=900)[:1], p.returncode) for p in procs]
        suffixes = [next((line.split("=", 1)[1].strip() for line in out.splitlines()
                          if line.startswith("TRANSIENT SUFFIX=")), "") for _pid, out, _rc in results]
        # The transient folder ends in Application::applicationPid(), not the OS pid; two processes must differ.
        check("each child has its own transient-folder suffix", all(suffixes) and len(set(suffixes)) == 2,
              f"suffixes {suffixes}")
        for (pid, out, rc), suffix in zip(results, suffixes):
            hits = [line for line in out.splitlines() if any(w in line for w in WARNINGS)]
            check(f"child {pid}: ran {cycles} cycles and exited 0", rc == 0 and "CHILD DONE" in out,
                  f"rc {rc}; tail {out.strip().splitlines()[-3:] if out.strip() else []}")
            check(f"child {pid}: no cache warning", not hits, " | ".join(hits[:5]))
            left = sorted(p.name for p in cache.glob(f"{exe}_Doc_*_{suffix}")) if suffix else ["<no suffix printed>"]
            check(f"child {pid}: no transient folder left in the cache", not left, ", ".join(left[:5]))
    print(f"bug1420_shared_cache: {_passes[0]} passed, {len(_failures)} failed", flush=True)
    return 1 if _failures else 0


if main():
    raise SystemExit(1)
