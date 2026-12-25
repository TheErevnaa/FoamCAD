# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-26-1 / F-26-2: writing into a folder the user chose leaves the user's own files there alone.

    FoamCADCmd src/Mod/FoamCAD/Test/p38_own_files_kept_check.py

1. PUB.FOAMMESH_SECTION with output_dir: files of the user in ``surfaces`` and ``features`` of that folder stay, also
   on a second write; what an earlier section wrote and no longer needs goes (control).
2. DOC.PACK_AND_GO with overwrite over an earlier package, one of its files in use: the operation fails, and every
   file of the earlier package is as it was. Control: nothing in use, the package is replaced.

Everything lies in a temporary folder. Judged by [PASS]/[FAIL] lines.
"""
import os
import shutil
import sys
import tempfile
import threading
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures = []


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)
    return ok


def runner(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    for register in (register_cad, register_naming, register_publish):
        register(facade)
    count = [0]

    def run(operation, **params):
        count[0] += 1
        return facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                      expected_revision=graph.head, idempotency_key="own-%d" % count[0],
                                      params=params))
    return run


def tree(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in Path(folder).rglob("*") if p.is_file()}


def section(root):
    print("\n[1] the FoamMesh section")
    out, own = root / "chosen", {}
    for name in ("surfaces/my_scan.stl", "surfaces/raw/part.stl", "features/notes.txt", "readme.txt"):
        own[name] = ("the user's own " + name).encode()

    def put():
        for name, data in own.items():
            (out / name).parent.mkdir(parents=True, exist_ok=True)
            (out / name).write_bytes(data)

    def write(top):
        """The section of a box whose top face is named *top*, into the folder with the user's files; the folder then."""
        put()
        doc = FoamApp.newDocument("OwnFiles")
        doc.addObject("Part::Box", "Box")
        doc.recompute()
        run = runner(doc)
        for name, faces in (("walls", range(1, 6)), (top, (6,))):
            made = run("SEM.SURFACE.CREATE", name=name, role="wall", members=["Box.Face%d" % i for i in faces])
            if not made.succeeded:
                check(False, "fixture: surface %s (%s)" % (name, made.message))
        result = run("PUB.FOAMMESH_SECTION", output_dir=str(out))
        FoamApp.closeDocument(doc.Name)
        now = tree(out)
        check(result.succeeded and "surfaces/%s.stl" % top in now and "handoff.json" in now,
              "control: the section with the surface %s is written %s" % (top, result.message))
        left = sorted(name for name in own if now.get(name) == own[name])
        check(left == sorted(own), "%s: the user's own files stay (left: %s)" % (top, left))
        return now

    write("lid")
    now = write("top")
    check("surfaces/lid.stl" not in now, "control: a file of the earlier section that is not needed any more goes")


def package(root):
    print("\n[2] Pack and Go over an earlier package")
    source, out = root / "source", root / "packed"
    source.mkdir()
    part = FoamApp.newDocument("Bolt")
    part.addObject("Part::Box", "Box")
    part.recompute()
    part.saveAs(str(source / "Bolt.foamcad"))
    top = FoamApp.newDocument("Asm")
    top.saveAs(str(source / "Asm.foamcad"))
    top.addObject("App::Link", "L").LinkedObject = part.Box
    top.recompute()
    top.save()
    run = runner(top)
    made = run("DOC.PACK_AND_GO", target=str(out))
    check(made.succeeded and {"Asm.foamcad", "Bolt.foamcad"} <= {Path(n).name for n in tree(out)},
          "fixture: the first package (%s)" % made.message)
    (out / "notes.txt").write_text("the user's own")
    before = tree(out)
    part.Box.Length = 20
    part.recompute()
    part.save()
    with open(next(out.rglob("Bolt.foamcad")), "rb"):  # in use by another program: Windows refuses its replacement
        refused = run("DOC.PACK_AND_GO", target=str(out), overwrite=True)
        check(not refused.succeeded, "control: a file in use, the operation fails")
        after = tree(out)
    check(sorted(after) == sorted(before), "every file of the earlier package is there (gone: %s)"
          % sorted(set(before) - set(after)))
    check(after == before, "and holds what it held")
    again = run("DOC.PACK_AND_GO", target=str(out), overwrite=True)
    now = tree(out)
    check(again.succeeded and now.get("Bolt.foamcad") not in (None, before["Bolt.foamcad"])
          and "notes.txt" in now, "control: nothing in use, the package is replaced (%s)" % again.message)
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


def main():
    watchdog = threading.Timer(300, lambda: (print("[FAIL] WATCHDOG", flush=True), os._exit(9)))
    watchdog.daemon = True
    watchdog.start()
    root = Path(tempfile.mkdtemp(prefix="own files "))
    for part in (section, package):
        try:
            part(root)
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % part.__name__)
    watchdog.cancel()
    shutil.rmtree(root, ignore_errors=True)
    print("\nRESULT: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    sys.exit(main())
