# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3066 (FoamCADCmd): an empty shape round-trips through every binary-BREP archive without "Reading failed".

A feature in an error state (the 1-G2 Chamfer whose size is too big) holds an empty shape. Every archive written in
binary BREP mode -- change sets between the GUI and its workers (`exportChangeSet` / `applyChangeSet`),
`copyObject`, clipboard copies and checkpoint copies -- stores that shape as a 0-byte `<Name>.Shape.bin` entry, as
`PropertyPartShape::SaveDocFile` has always done ("the file size will be 0 which can be checked when reading").
The text reader (`.brp`) accepts the empty entry; the binary reader (`TopoShape::importBinary`) threw, so each read
logged "Reading failed from embedded file: Chamfer.Shape.bin (0 bytes, 2 bytes compressed)" in the Report view.

Cases: (1) an empty .bin file reads back as an empty shape; (2) a change set carrying an empty shape applies with
no message and the replica's shape is empty; (3) `copyObject` of an empty-shape feature; (4) the 1-G2 fixture: a
50 mm chamfer in its error state, copied and synced to a replica. Each case captures the process's stderr/stdout
file descriptors (the Console writes there) around the read and fails on "Reading failed".
Run: python Distribution/run_checks.py --filter bug3066_empty_shape_bin_check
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


def sync(master, replica):
    data, _info = master.exportChangeSet(replica.ChangeSeq)
    return replica.applyChangeSet(data)


def empty_bin_file():
    print("[1] an empty .bin file is an empty shape")
    path = os.path.join(tempfile.mkdtemp(prefix="bug3066"), "empty.bin")
    open(path, "wb").close()
    shape = Part.Shape()
    error = None
    with captured() as out:
        try:
            shape.importBinary(path)
        except Exception as exc:  # noqa: BLE001 - the defect is that it raises
            error = exc
    check(error is None and shape.isNull(), "importBinary of a 0-byte file gives an empty shape", repr(error))
    ok, lines = quiet(out)
    check(ok, "and logs nothing", lines)


def empty_feature(doc, name="Empty"):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.Shape()
    return obj


def change_set():
    print("[2] a change set with an empty shape")
    master, replica = FoamApp.newDocument("B3066M"), FoamApp.newDocument("B3066R")
    try:
        master.addObject("Part::Box", "Box")
        empty_feature(master)
        master.recompute()
        check(master.getObject("Empty").Shape.isNull(), "fixture: the master holds an empty shape")
        with captured() as out:
            info = sync(master, replica)
        ok, lines = quiet(out)
        check(ok, "applying the change set logs no 'Reading failed'", lines)
        empty, box = replica.getObject("Empty"), replica.getObject("Box")
        check(empty is not None and empty.Shape.isNull(), "the replica's shape is empty", info)
        check(box is not None and abs(box.Shape.Volume - 1000.0) < 1e-6, "the box beside it arrives whole")
    finally:
        FoamApp.closeDocument(master.Name)
        FoamApp.closeDocument(replica.Name)


def copy_object():
    print("[3] copyObject of an empty-shape feature")
    doc = FoamApp.newDocument("B3066C")
    try:
        obj = empty_feature(doc)
        with captured() as out:
            copy = doc.copyObject(obj)
        ok, lines = quiet(out)
        check(ok, "copyObject logs no 'Reading failed'", lines)
        check(copy is not None and copy.Shape.isNull(), "the copy's shape is empty")
    finally:
        FoamApp.closeDocument(doc.Name)


def failed_chamfer():
    print("[4] the 1-G2 fixture: a chamfer in its error state")
    from foamcad.agent.discovery import register_families  # noqa: PLC0415
    from foamcad.cad import history  # noqa: PLC0415
    from foamcad.capability import CapabilityRegistry  # noqa: PLC0415
    from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: PLC0415
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: PLC0415
    from foamcad.semantic import RegionTable  # noqa: PLC0415

    doc, replica = FoamApp.newDocument("B3066F"), FoamApp.newDocument("B3066FR")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_families(facade)
    keys = iter(range(1, 100))

    def run(command_id, **params):
        return facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, idempotency_key=f"b3066-{next(keys)}",
                                      params=params))

    def mm(v):
        return Quantity(float(v), "mm")

    try:
        run("CAD.PRIMITIVE.CREATE", kind="box", name="FBox", length=mm(20), width=mm(20), height=mm(20))
        run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(3), height=mm(30),
            position=[mm(10), mm(10), mm(-5)])
        run("CAD.BOOLEAN.CUT", base="FBox", tool="Cyl", name="Holed")
        shape = doc.getObject("Holed").Shape
        rim = [i for i, e in enumerate(shape.Edges, 1)
               if type(e.Curve).__name__ == "Circle" and e.BoundBox.ZMin > 19.9]
        run("CAD.CHAMFER", base="Holed", edges=rim, distance=mm(1), name="Chamfer")
        with captured() as out:
            sync(doc, replica)  # the replica holds the healthy chamfer
        check(quiet(out)[0], "a healthy chamfer syncs quietly (control)")
        run("CAD.FEATURE.EDIT", object="Chamfer", property="Size", value=mm(50), on_failure="mark")
        chamfer = doc.getObject("Chamfer")
        check(history.state_of(chamfer)["kind"] == "error", "fixture: a 50 mm chamfer is an error state",
              f"empty shape: {chamfer.Shape.isNull()}")
        with captured() as out:
            sync(doc, replica)
            run("CAD.FEATURE.EDIT", object="Chamfer", on_failure="mark")  # the retry 1-G2 drove (refused)
            sync(doc, replica)
            copy = doc.copyObject(chamfer)
        ok, lines = quiet(out)
        check(ok, "syncing, retrying and copying the failed chamfer log no 'Reading failed'", lines)
        mirrored = replica.getObject("Chamfer")
        check(mirrored is not None and mirrored.Shape.isNull() == chamfer.Shape.isNull(),
              "the replica's chamfer shape matches the master's")
        check(copy is not None and copy.Shape.isNull() == chamfer.Shape.isNull(), "the copy matches too")
    finally:
        FoamApp.closeDocument(doc.Name)
        FoamApp.closeDocument(replica.Name)


def main() -> int:
    for case in (empty_bin_file, change_set, copy_object, failed_chamfer):
        try:
            case()
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure
            import traceback
            traceback.print_exc()
            check(False, f"{case.__name__} ran to its end", repr(exc))
    # BUG-3094: the same verdict line as every other check, so a pass shows in a summary of the run output.
    print("bug3066_empty_shape_bin_check: %d failure(s)" % len(_failures))
    for f in _failures:
        print("  - " + f)
    return 1 if _failures else 0


_code = main()
sys.stdout.flush()
sys.exit(_code)
