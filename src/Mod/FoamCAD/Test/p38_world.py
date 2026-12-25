# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared by the PLAN-038 lane 27 checks: a document with a facade, and an assembly of two boxes."""

from __future__ import annotations

import faulthandler
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path


def _end_itself(limit):
    time.sleep(limit)
    print("[FAIL] ended by itself after %d s" % limit, flush=True)
    faulthandler.dump_traceback()
    os._exit(9)


def watchdog(limit=170):
    threading.Thread(target=_end_itself, args=(limit,), daemon=True).start()


HERE = Path(__file__).resolve().parents[1]
ROOT = HERE if (HERE / "foamcad").is_dir() else Path.cwd()  # in Test/ the module folder, else where it was started
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

counts = {"PASS": 0, "FAIL": 0}


def check(label, got, wanted):
    """One row: what was found against what is wanted."""
    ok = got == wanted
    counts["PASS" if ok else "FAIL"] += 1
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else "  (got %s, want %s)" % (got, wanted)),
          flush=True)
    return ok


def mm(value):
    return Quantity(float(value), "mm")


def at(*values):
    return [mm(v) for v in values]


def rounded(vector):
    return tuple(round(float(v), 3) + 0.0 for v in vector)


class World:
    """A document with a facade; `two()` adds an assembly: LA (box A) and LB (box B) on top of it or at a place."""

    def __init__(self, name="P38", document=None):
        self.doc = document or FoamApp.newDocument(name)
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        for module in ("foamcad.direct.handlers", "foamcad.publish.handlers", "foamcad.param"):
            __import__(module, fromlist=["x"]).register_all(self.facade)
        self.count = 0
        self.asm = None

    def do(self, operation, refused_ok=False, **params):
        self.count += 1
        result = self.facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API, expected_revision=self.graph.head,
            idempotency_key="p38-%d-%d" % (id(self), self.count), params=params))
        if not result.succeeded and not refused_ok:
            print("    %s %s: %s" % (operation, result.status.value, str(result.message)[:300]), flush=True)
        return result

    def payload(self, operation, **params):
        result = self.do(operation, **params)
        return result.artifacts[-1].payload if result.artifacts else {}

    def box(self, name, x=10, y=10, z=10):
        box = self.doc.addObject("Part::Box", name)
        box.Length, box.Width, box.Height = x, y, z
        self.doc.recompute()
        return box

    def two(self, height=10, place=(0, 0, 0), joined=True):
        self.box("A", z=height)
        self.box("B")
        self.asm = self.new_assembly("Asm")
        self.insert("A", "LA", (0, 0, 0), fix_first=joined)
        self.insert("B", "LB", place)
        if joined:
            self.do("CAD.ASSEMBLY.JOINT.CREATE", assembly=self.asm, name="J", joint_type="Fixed",
                    reference1="LA.Face6", reference2="LB.Face5")
        return self

    def new_assembly(self, name):
        return self.do("CAD.ASSEMBLY.CREATE", name=name).created[0].identifier

    def insert(self, source, name, place=(0, 0, 0), assembly=None, fix_first=False):
        return self.do("CAD.ASSEMBLY.INSERT", assembly=assembly or self.asm, source=source, name=name,
                       position=at(*place), fix_first=fix_first)

    def suppress(self, name, on=True):
        return self.do("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly=self.asm, targets=[name], suppressed=on)

    def explode(self, name="ex", what=("LB",), offset=(0, 0, 100), **params):
        return self.do("CAD.ASSEMBLY.EXPLODE", assembly=self.asm, name=name,
                       moves=[{"objects": list(what), "offset": at(*offset)}], **params)

    def apply(self, name=None):
        return self.do("CAD.ASSEMBLY.CONFIG.APPLY", assembly=self.asm, **({"name": name} if name else {}))

    def edit(self, name, **values):
        """A property edit as the property editor makes it: one undo step and a recompute."""
        self.doc.openTransaction("edit")
        for key, value in values.items():
            setattr(self.doc.getObject(name), key, value)
        self.doc.recompute()
        self.doc.commitTransaction()

    def place(self, name="LB"):
        return rounded(self.doc.getObject(name).Placement.Base)

    def z(self, name="LB"):
        return self.place(name)[2]

    def reopen(self):
        path = os.path.join(tempfile.mkdtemp(prefix="p38_"), "saved.FCStd")
        self.doc.saveAs(path)
        FoamApp.closeDocument(self.doc.Name)
        world = World(document=FoamApp.openDocument(path))
        world.asm = self.asm
        return world


def close_all():
    for name in list(FoamApp.listDocuments()):
        try:
            FoamApp.closeDocument(name)
        except Exception:  # noqa: BLE001 - a linked document may be gone with its owner
            pass


def run(*functions):
    for function in functions:
        print("== " + (function.__doc__ or function.__name__).strip().splitlines()[0], flush=True)
        try:
            function()
        except Exception:  # noqa: BLE001 - one broken part must not hide the others
            traceback.print_exc()
            check(function.__name__ + " ran to its end", False, True)
        close_all()
    print("%d passed, %d failed" % (counts["PASS"], counts["FAIL"]), flush=True)
    return 1 if counts["FAIL"] else 0


def is_main(name, spec):
    """FoamCADCmd runs a script as a module named after the file, or without a spec, not as __main__."""
    return name == "__main__" or spec is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == name + ".py" for a in sys.argv[1:])
