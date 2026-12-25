# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4773: a worker runs the commands of a document that links to other files, with the result the window gets.

Every command of such a document ran in the window's process: a replica in the temporary folder had broken links and
wrong results (BUG-3917). Three files, the assembly in asm/, the parts in parts/ and parts/small/ (the second one
links to the third). The same commands run on one copy of the tree in this process and on another through workers:
the objects must come out the same, the saved file must keep its relative links, and no worker may open a file of the
user. A linked file that is changed, and saved, is followed. Runs under FoamCADCmd.
"""
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig, FoamApp, mm  # noqa: E402
from foamcad.facade import Actor, Command, Source  # noqa: E402

V = FoamApp.Vector
WORK = Path(tempfile.mkdtemp(prefix="bug4773"))


def build(tree):
    for part in ("asm", "parts/small"):
        (tree / part).mkdir(parents=True)
    pin = FoamApp.newDocument("Pin")
    pin.addObject("Part::Cylinder", "PinBody").Radius = 3
    pin.PinBody.Height = 30
    pin.recompute()
    pin.saveAs(str(tree / "parts/small/Pin.foamcad"))
    plate = FoamApp.newDocument("Plate")
    plate.saveAs(str(tree / "parts/Plate.foamcad"))
    box = plate.addObject("Part::Box", "PlateBody")
    box.Length, box.Width, box.Height = 60, 40, 10
    link = plate.addObject("App::Link", "PinHere")
    link.LinkedObject = pin.PinBody
    link.Placement.Base = V(10, 10, 0)
    plate.recompute()
    plate.save()
    asm = FoamApp.newDocument("Asm")
    asm.saveAs(str(tree / "asm/Asm.foamcad"))
    rig = Inline(asm)
    rig.run("CAD.ASSEMBLY.CREATE", name="Asm")
    rig.run("CAD.ASSEMBLY.INSERT", assembly="Asm", source="PlateBody", source_document="Plate", name="P1")
    rig.run("CAD.ASSEMBLY.INSERT", assembly="Asm", source="PinBody", source_document="Pin", name="B1")
    block = asm.addObject("Part::Box", "Block")
    block.Length = block.Width = block.Height = 20
    tool = asm.addObject("App::Link", "Tool")
    tool.LinkedObject = pin.PinBody
    cut = asm.addObject("Part::Cut", "Cut")       # a feature made from the shape of another file
    cut.Base, cut.Tool = block, tool
    asm.recompute()
    asm.save()
    for doc in (asm, plate, pin):
        FoamApp.closeDocument(doc.Name)


class Inline:
    """The commands in this process, as a pinned command runs."""

    def __init__(self, doc):
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Facade
        from foamcad.revision import RevisionGraph
        from foamcad.sched import state_mirror
        from foamcad.semantic import RegionTable

        self.doc = doc
        doc.UndoMode = 1
        self.facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        for family in state_mirror.families():
            family.register_all(self.facade)

    def run(self, op, **params):
        r = self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))
        if not r.succeeded:
            raise RuntimeError("%s: %s" % (op, r.message))
        return r


COMMANDS = (
    ("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Extra", length=mm(5), width=mm(5), height=mm(5))),
    ("DIRECT.MOVE.BODY", dict(base="Tool", position=[mm(20), mm(20), mm(0)])),   # the cut is made again
    ("CAD.ASSEMBLY.PLACE", dict(target="P1", position=[mm(100), mm(0), mm(5)])),
    ("CAD.ASSEMBLY.DUPLICATE", dict(assembly="Asm", target="B1")),
)


def content(doc):
    out = {}
    for o in doc.Objects:
        shape = getattr(o, "Shape", None)
        row = [o.TypeId, o.Label]
        if shape is not None and not shape.isNull():
            b = shape.BoundBox
            row += [round(v, 6) for v in (shape.Volume, shape.Area, b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]
            row.append(len(shape.Faces))
        linked = getattr(o, "LinkedObject", None)
        if linked is not None:
            row.append((os.path.basename(linked.Document.FileName), linked.Name))
        out[o.Name] = row
    return out


def link_files(path):
    with zipfile.ZipFile(path) as z:
        return sorted(set(re.findall(r'<XLink file="([^"]*)" stamp="([^"]*)"', z.read("Document.xml").decode("utf-8"))))


def open_tree(tree):
    doc = FoamApp.openDocument(str(tree / "asm/Asm.foamcad"))
    return doc, {Path(d.FileName).stem: d for d in FoamApp.listDocuments().values()
                 if tree.as_posix().lower() in d.FileName.replace("\\", "/").lower()}


def close_all(docs):
    for d in reversed(list(docs)):
        FoamApp.closeDocument(d.Name)


build(WORK / "one")
shutil.copytree(WORK / "one", WORK / "two")
commands = COMMANDS

doc, docs = open_tree(WORK / "one")
inline = Inline(doc)
for op, params in commands:
    inline.run(op, **params)
want = content(doc)
close_all([docs["Pin"], docs["Plate"], docs["Asm"]])

doc, docs = open_tree(WORK / "two")
rig = Rig(workers=2, doc=doc)
rig.facade.scheduler = rig.sched
linked = getattr(rig.executor.master, "linked", None) or type("NoCopies", (), {})()    # before BUG-4773
unsaved = set()
linked.modified = lambda d: d.Name in unsaved
told = []
rig.sched.notice = told.append
try:
    kinds = []
    for op, params in commands:
        r = rig.sched.submit(rig.cmd(op, **params))
        kinds.append(rig.sched._running[-1].kind if rig.sched._running else
                     rig.sched._queue[-1].kind if rig.sched._queue else "here")
        ok = rig.pump(lambda: r.done)
        check(ok and r.outcome == "COMMITTED", "%s commits (%s %s)" % (op, r.outcome, r.detail or (
            r.result.message if r.result else "")))
    check(set(kinds) == {"routed"} and not rig.sched.events, "every command ran in a worker (%s %s)"
          % (kinds, rig.sched.events))
    got = content(doc)
    for name in sorted(set(want) | set(got)):
        if want.get(name) != got.get(name):
            print("   differs %s\n      here   %s\n      worker %s" % (name, want.get(name), got.get(name)))
    check(got == want, "the document is the one the commands make in this process (%d objects)" % len(want))
    check(abs(doc.Cut.Shape.Volume - 8000) > 1, "the cut has the shape of the linked pin (%.1f)" % doc.Cut.Shape.Volume)

    r = rig.sched.submit_preview(rig.cmd("DIRECT.MOVE.BODY", base="P1", position=[mm(0), mm(0), mm(50)]))
    check(rig.pump(lambda: r.done) and r.outcome == "PLANNED" and r.result is not None and not rig.sched.events,
          "BUG-4781: a preview of a linked part is worked out by a worker (%s %s)" % (r.outcome, r.detail))

    from foamcad.replica import header
    from foamcad.replica.messages import SaveRequest

    name = rig.executor.claim_slot("save")
    plan = rig.executor.sync_claimed(name)
    out, reply = str(WORK / "two/asm/saved.tmp"), []
    names = [d.Name for d in (docs["Pin"], docs["Plate"])]
    rig.pool.send(name, SaveRequest("s1", rig.executor.master.api.doc_uuid(doc), plan.to_seq, out,
                                    header.Sent().message(header.collect(doc)), "", linked=names), reply.append)
    rig.pump(lambda: reply)
    rig.executor.release_slot(name)
    check(getattr(reply[0], "status", "") == "done", "a worker writes the file (%s)" % (reply[0],))
    copy = str(WORK / "two/asm/here.foamcad")
    doc.saveCopy(copy)
    outside = [f for f in link_files(out) if f[0]]       # a link inside the document names no file
    check(link_files(out) == link_files(copy) and len(outside) == 2
          and all(f.startswith("../parts") and s for f, s in outside),
          "its links are the relative ones this process writes (%s)" % link_files(out))
    back = FoamApp.openDocument(copy)      # beside the parts, as after a save and a reopen
    check(content(back) == got, "saved and opened again it is the same")
    FoamApp.closeDocument(back.Name)

    # a linked file with changes that are not saved: here, and said once; saved: a worker again, with the new shape
    unsaved.add(docs["Pin"].Name)
    docs["Pin"].PinBody.Radius = 5
    docs["Pin"].recompute()
    check(rig.sched.classify(rig.box("A")) == "pinned" and len(told) == 1 and "not saved" in told[0],
          "unsaved changes of a linked file keep the commands here, and the reason is told (%s)" % told)
    docs["Pin"].save()
    unsaved.clear()
    r = rig.sched.submit(rig.cmd("DIRECT.MOVE.BODY", base="Tool", position=[mm(0), mm(0), mm(0)]))
    check(rig.pump(lambda: r.done) and r.outcome == "COMMITTED" and not rig.sched.events,
          "after its save a worker takes the command (%s %s %s)" % (r.outcome, r.detail, rig.sched.events))
    import math
    check(abs(doc.Cut.Shape.Volume - (8000 - math.pi * 25 * 20 / 4)) < 0.01,
          "and the cut has the new radius (%.3f)" % doc.Cut.Shape.Volume)

    # a linked file saved while a command runs: its result is not taken, the command runs here
    before = doc.UndoCount
    r = rig.sched.submit(rig.cmd("DIRECT.MOVE.BODY", base="Tool", position=[mm(20), mm(20), mm(0)]))
    docs["Pin"].PinBody.Radius = 4
    docs["Pin"].recompute()
    docs["Pin"].save()
    check(rig.pump(lambda: r.done) and r.outcome == "COMMITTED" and doc.UndoCount == before + 1,
          "a linked file saved meanwhile: the command still commits, one step (%s, %s)" % (r.outcome, rig.sched.events))
    check(abs(doc.Cut.Shape.Volume - (8000 - math.pi * 16 * 20 / 4)) < 0.01,
          "with the shape of the file as it is now (%.3f)" % doc.Cut.Shape.Volume)
    check(all(str(WORK).lower() not in str(c[0]).lower() for c in linked.companions),
          "the workers read copies, not the user's files")
    root = Path(rig.executor.master._home)
finally:
    rig.close()
check(not root.exists(), "the copies are gone at the end")
finish("bug4773_linked_files_check")
