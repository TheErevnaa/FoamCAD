# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2927/3051 (FoamCADCmd): an empty sketch copies and reopens without "Reading failed from embedded file".

An empty sketch's Shape and InternalShape are null shapes; `PropertyPartShape::SaveDocFile` stores them as 0-byte
`.bin` entries, and `RestoreDocFile` read those with `importBinary`, which threw. Every `copyObject`, preview
staging and reopen of a document holding a new sketch printed "Reading failed from embedded file:
Sketch.Shape.bin (0 bytes...)". Cases: (1) copyObject of an empty sketch; (2) save and reopen a document with an
empty sketch, an empty Part::Feature and an empty BIM Site (BUG-3051); (3) a sketch with geometry copies
whole (control). Each case captures fd 1/2 (the Console's C++ streams) and fails on "Reading failed".
Run: python Distribution/run_checks.py --filter bug2927_empty_sketch_bin_check
"""
from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402

_failures: list = []
_MESSAGE = "Reading failed from embedded file"


def check(condition, description, detail=""):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}" + (f" -- {detail}" if detail else ""), flush=True)
    if not condition:
        _failures.append(description)
    return condition


@contextlib.contextmanager
def captured():
    """Collect what the process writes to fd 1 and fd 2 (the Console's C++ streams) while the block runs."""
    out = []
    sys.stdout.flush()
    sys.stderr.flush()
    with tempfile.TemporaryFile(mode="w+b") as sink:
        saved = {fd: os.dup(fd) for fd in (1, 2)}
        try:
            for fd in saved:
                os.dup2(sink.fileno(), fd)
            yield out
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            for fd, keep in saved.items():
                os.dup2(keep, fd)
                os.close(keep)
            sink.seek(0)
            out.append(sink.read().decode("utf-8", "replace"))
    text = "".join(out)
    if text.strip():
        print("    (console) " + text.strip().replace("\n", "\n    (console) "), flush=True)


def quiet(out):
    text = "".join(out)
    return _MESSAGE not in text, [line for line in text.splitlines() if _MESSAGE in line][:3]


def copy_empty_sketch():
    print("[1] copyObject of an empty sketch")
    doc = FoamApp.newDocument("B2927C")
    try:
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        doc.recompute()
        check(sketch.Shape.isNull(), "fixture: a new sketch's shape is empty")
        with captured() as out:
            copy = doc.copyObject(sketch)
        ok, lines = quiet(out)
        check(ok, "copyObject of the empty sketch logs no 'Reading failed'", lines)
        check(copy is not None and copy.Shape.isNull(), "the copy's shape is empty")
    finally:
        FoamApp.closeDocument(doc.Name)


def change_set():
    print("[1b] a change set carrying a new (empty) sketch: the facade's worker/preview path")
    master, replica = FoamApp.newDocument("B2927M"), FoamApp.newDocument("B2927MR")
    try:
        master.addObject("Part::Box", "Box")
        master.addObject("Sketcher::SketchObject", "Sketch")
        master.recompute()
        with captured() as out:
            data, _info = master.exportChangeSet(replica.ChangeSeq)
            replica.applyChangeSet(data)
        ok, lines = quiet(out)
        check(ok, "applying the change set logs no 'Reading failed'", lines)
        sketch = replica.getObject("Sketch")
        check(sketch is not None and sketch.Shape.isNull(), "the replica's sketch arrives, its shape empty")
    finally:
        FoamApp.closeDocument(master.Name)
        FoamApp.closeDocument(replica.Name)


def reopen():
    print("[2] save and reopen with an empty sketch and an empty feature")
    path = os.path.join(tempfile.mkdtemp(prefix="bug2927"), "B2927R.FCStd")
    doc = FoamApp.newDocument("B2927R")
    doc.addObject("Sketcher::SketchObject", "Sketch")
    doc.addObject("Part::Feature", "Empty").Shape = Part.Shape()
    doc.addObject("Part::Box", "Box")
    site = None
    try:  # BUG-3051: an empty BIM Site (no terrain) saves a null Shape too
        if os.environ.get("BUG2927_NO_SITE"):
            raise RuntimeError("BUG2927_NO_SITE set")
        import Arch  # noqa: PLC0415
        site = Arch.makeSite(name="Site")
    except Exception as exc:  # noqa: BLE001 - BIM not loadable in this runtime
        print(f"  [INFO] no BIM Site in this runtime ({exc!r}); the Site case is not run")
    doc.recompute()
    site_name = site.Name if site is not None else None
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    with captured() as out:
        doc = FoamApp.openDocument(path)
    try:
        ok, lines = quiet(out)
        check(ok, "reopening logs no 'Reading failed'", lines)
        check(doc.getObject("Sketch").Shape.isNull() and doc.getObject("Empty").Shape.isNull(),
              "the empty shapes read back empty")
        check(abs(doc.getObject("Box").Shape.Volume - 1000.0) < 1e-6, "the box beside them reads back whole")
        if site_name:
            check(doc.getObject(site_name) is not None, "the empty Site reads back (BUG-3051)")
    finally:
        FoamApp.closeDocument(doc.Name)


def copy_full_sketch():
    print("[3] a sketch with geometry copies whole (control)")
    doc = FoamApp.newDocument("B2927F")
    try:
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        sketch.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 5.0))
        doc.recompute()
        with captured() as out:
            copy = doc.copyObject(sketch)
        check(quiet(out)[0], "copying it logs no 'Reading failed'")
        check(copy is not None and len(copy.Shape.Edges) == 1, "the copy keeps its circle")
    finally:
        FoamApp.closeDocument(doc.Name)


def main() -> int:
    for case in (copy_empty_sketch, change_set, reopen, copy_full_sketch):
        try:
            case()
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure
            import traceback
            traceback.print_exc()
            check(False, f"{case.__name__} ran to its end", repr(exc))
    print("bug2927_empty_sketch_bin_check: %s" % ("ALL CHECKS PASSED" if not _failures else
                                                  "%d failure(s)" % len(_failures)))
    for f in _failures:
        print("  - " + f)
    return 1 if _failures else 0


_code = main()
sys.stdout.flush()
sys.exit(_code)
