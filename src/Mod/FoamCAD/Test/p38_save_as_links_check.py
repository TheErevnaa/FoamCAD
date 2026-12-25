# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-22-15: links to other files still lead to the same files after a save into another folder.

Each scene links the part file parts/part.foamcad (a box of 10 mm) from the folder "one", saves into the folder
"two" and opens the saved file. In "decoy" scenes "two" holds another part file at the same relative path (20 mm),
which must never be taken; in the others there is no file there. The lines named "control" are right without the cure.
Headless; run through Distribution/run_checks.py (FoamCADCmd).
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

for _folder in (Path(__file__).resolve().parents[1], Path.cwd()):
    if (_folder / "foamcad").is_dir():
        sys.path.insert(0, str(_folder))
        break

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import pack_and_go  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

RIGHT, DECOY = 1000.0, 8000.0
passed = failed = 0


def check(label, got, want):
    global passed, failed
    ok = got == want
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": got %s, want %s" % (got, want)), flush=True)


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


def part_file(path, edge):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = FoamApp.newDocument("part")
    box = doc.addObject("Part::Box", "Block")
    box.Label = "Block"
    box.Length = box.Width = box.Height = edge
    doc.recompute()
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)


def scene(root, decoy=False):
    """one/asm.foamcad with a link and a formula into one/parts/part.foamcad; every document closed again."""
    close_all()
    shutil.rmtree(root, ignore_errors=True)
    part_file(root / "one" / "parts" / "part.foamcad", 10)
    (root / "two").mkdir()
    if decoy:
        part_file(root / "two" / "parts" / "part.foamcad", 20)
    own = root / "one" / "asm.foamcad"
    part = FoamApp.openDocument(str(root / "one" / "parts" / "part.foamcad"))
    doc = FoamApp.newDocument("asm")
    doc.saveAs(str(own))
    link = doc.addObject("App::Link", "Component")
    link.LinkedObject = part.getObject("Block")
    rod = doc.addObject("Part::Box", "Rod")
    rod.setExpression("Length", "%s#Block.Length" % part.Name)
    table = doc.addObject("Spreadsheet::Sheet", "Table")
    table.set("A1", "=%s#Block.Length" % part.Name)
    doc.recompute()
    doc.save()
    close_all()
    return own, root / "two" / "asm.foamcad"


def facade_save_as(doc, path):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_families(facade)
    result = facade.execute(Command(command_id="DOC.SAVE_AS", actor=Actor.USER, source=Source.API,
                                    expected_revision=graph.head, idempotency_key="save",
                                    params={"path": str(path), "overwrite": True}))
    if not result.succeeded:
        raise RuntimeError(result.message)


def rename_and_save(doc, path):
    doc.FileName = str(path)    # Gui/save_driver.rename_for_save_as: Save As written by a worker or in the window
    doc.save()


def written(path):
    """The files the links of the file *path* lead to, as they are written in it."""
    with pack_and_go._document_archive(str(path)) as archive:
        found = re.findall(r'<XLink file="([^"]+)"', archive.read("Document.xml").decode("utf-8"))
    return {os.path.normcase(os.path.normpath(os.path.join(os.path.dirname(path), item))) for item in found}


def shown(path):
    """The volume of the component, the length the formula gives and that in the table, in the file opened anew."""
    close_all()
    doc = FoamApp.openDocument(str(path))
    doc.recompute(None, True)
    link = doc.getObject("Component").LinkedObject
    return (round(link.Shape.Volume, 3) if link is not None else None, round(doc.getObject("Rod").Length.Value, 3),
            round(float(getattr(doc.getObject("Table").get("A1"), "Value", 0)), 3))


SAVES = {
    "Save As": lambda doc, path: doc.saveAs(str(path)),
    "DOC.SAVE_AS": facade_save_as,
    "Save As by a worker": rename_and_save,
}


def main():
    root = Path(tempfile.mkdtemp(prefix="p38_save_as_"))
    source = os.path.normcase(str(root / "one" / "parts" / "part.foamcad"))
    right = (RIGHT, 10.0, 10.0)

    print("== the part file is open")
    for name, save in SAVES.items():
        for decoy in (False, True):
            old, new = scene(root, decoy)
            save(FoamApp.openDocument(str(old)), new)
            where = "%s, %s" % (name, "another file at the same path" if decoy else "no file at the same path")
            check(where + ": the paths written", written(new), {source})
            check(where + ": the part shown", shown(new), right)
            check(where + ": control, the first file", shown(old), right)

    print("== the part file is missing while the assembly is saved")
    away = root / "away.foamcad"
    for name, save in SAVES.items():
        old, new = scene(root, True)
        shutil.move(source, away)
        save(FoamApp.openDocument(str(old)), new)
        check(name + ": the paths written", written(new), {source})
        close_all()
        shutil.move(away, source)
        check(name + ": the part shown", shown(new)[0], RIGHT)

    print("== undo after the save")
    old, new = scene(root, True)
    shutil.move(source, away)
    doc = FoamApp.openDocument(str(old))
    doc.UndoMode = 1
    doc.openTransaction("delete")
    doc.removeObject("Component")
    doc.commitTransaction()
    doc.saveAs(str(new))
    doc.undo()
    doc.save()
    check("a component with a missing part comes back: the paths written", written(new), {source})
    close_all()
    shutil.move(away, source)

    print("== a save that fails")
    old, new = scene(root, True)
    doc = FoamApp.openDocument(str(old))
    new.write_bytes(b"x")
    os.chmod(new, 0o444)
    try:
        doc.saveAs(str(new))
        said = "saved"
    except Exception:  # noqa: BLE001
        said = "refused"
    os.chmod(new, 0o666)
    check("control: a read-only file is refused", said, "refused")
    doc.save()
    check("control: the next save keeps the paths", written(old), {source})

    print("== copies")
    old, new = scene(root, True)
    doc = FoamApp.openDocument(str(old))
    doc.saveCopy(str(new))
    check("control: a checkpoint keeps the paths of its document", written(new) - {source} != set(), True)
    os.remove(new)
    try:
        doc.saveCopy(str(new), True)
        check("Save a Copy: the paths written", written(new), {source})
        check("Save a Copy: control, the document keeps its own", written(old), {source})
        doc.save()
        check("Save a Copy: control, the next save of the document", written(old), {source})
        check("Save a Copy: the part shown", shown(new), right)
    except TypeError as exc:
        check("Save a Copy with the paths of its own folder", str(exc), "")

    print("== written with whole paths, moved, packed")
    for name, save in SAVES.items():
        old, new = scene(root, True)
        whole = root / "whole.foamcad"
        pack_and_go._write_rewritten(str(old), str(whole), lambda _path: source.replace("\\", "/"))
        os.replace(whole, old)
        save(FoamApp.openDocument(str(old)), new)
        check(name + ", whole path in the file: the paths written", written(new), {source})
        check(name + ", whole path in the file: the part shown", shown(new), right)
        close_all()
        moved = Path(str(root) + "_moved")
        shutil.move(root, moved)
        check(name + ", the folders moved together: the part shown", shown(moved / "two" / "asm.foamcad"), right)
        close_all()
        shutil.move(moved, root)
        packed = root / "packed"
        pack_and_go.pack(new, packed)
        shutil.move(source, away)
        check(name + ", then Pack and Go: the part shown", shown(next(packed.rglob("asm.foamcad"))), right)
        close_all()
        shutil.move(away, source)
        check(name + ": control, the first file still leads to its part", written(old), {source})

    print("== a recovery file")
    from foamcad.release.recovery_store import RecoveryStore  # noqa: PLC0415

    old, new = scene(root, True)
    store = RecoveryStore(root / "store")
    record = store.checkpoint(FoamApp.openDocument(str(old)), reason="check")
    close_all()
    store.restore(record, new)
    check("restored into another folder: the paths written", written(new), {source})
    check("restored into another folder: the part shown", shown(new), right)
    close_all()
    beside = old.with_name("back.foamcad")
    store.restore(record, beside)
    check("control: restored beside the first file: the part shown", shown(beside), right)

    print("== a recovery point of the MCP server")
    from foamcad.agent.recovery import Recovery  # noqa: PLC0415
    import types  # noqa: PLC0415

    old, new = scene(root, True)
    doc = FoamApp.openDocument(str(old))
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    place = root / "point"
    place.mkdir()
    Recovery(place)._save(types.SimpleNamespace(facade=facade, checkpoint_directory=None))
    close_all()
    back = Recovery(place).open(FoamApp.openDocument)
    link = back.getObject("Component").LinkedObject
    check("the part is found", round(link.Shape.Volume, 3) if link is not None else None, RIGHT)
    back.save()
    check("the next save: the paths written", written(old), {source})

    close_all()
    shutil.rmtree(root, ignore_errors=True)


try:
    main()
except Exception:  # noqa: BLE001
    failed += 1
    traceback.print_exc()
print("P38 SAVE AS LINKS: %d pass, %d fail" % (passed, failed), flush=True)
raise SystemExit(1 if failed else 0)
