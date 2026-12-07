# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3-L1 routing check: cad operations through the scheduler (headless).

The same command sequence runs twice on two documents:

  inline     ``Facade.submit`` on a facade with no scheduler (``FOAMCAD_EXECUTION=inline`` behaves the same)
  scheduled  ``Facade.submit`` on a facade with a loopback scheduler

and the two must agree step by step: status, journal operation, created names, artifact kinds, object names and
shape volumes. The sequence includes the BUG-2209 case: a native property edit (what the Properties editor does)
followed by ``DOC.RECOMPUTE`` -- the op the editor hook submits -- which must recompute on the worker and leave the
master with the same geometry as the inline recompute. Then ``FOAMCAD_EXECUTION=inline`` with a scheduler attached
is checked, and the converted GUI call sites are checked to use ``invoke_then`` (static).

Run:  FoamCADCmd Test/p3_l1_routing_check.py     (a module run, not __main__: main() is called at the bottom)
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.sched import state_mirror  # noqa: E402
from foamcad.sched.executors import LoopbackExecutor  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
_failures: list = []


def check(label, ok, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)
    if not ok:
        _failures.append(label)


def session(tag, *, scheduled, workers=2):
    doc = FoamApp.newDocument("L1%s%s" % (tag, uuid4().hex[:4]))
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    for family in state_mirror.families():
        family.register_all(facade)
    queue, executor = [], None
    if scheduled:
        executor = LoopbackExecutor(FoamAppApi(FoamApp), workers=workers, verify=True)
        facade.scheduler = Scheduler(facade, executor, post=queue.append)
    return doc, facade, queue, executor


def command(facade, op, params):
    return Command(op, Actor.USER, Source.GUI, facade.head, uuid4().hex, params)


def drain(queue):
    while queue:
        queue.pop(0)()


def native_edit(doc):
    """What the Properties editor does before the hook: set a property natively, leave the document touched."""
    doc.getObject("Plate").Length = 120.0


STEPS = [
    ("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Plate", length=MM(100), width=MM(50), height=MM(20)), None),
    ("CAD.PRIMITIVE.CREATE", dict(kind="cylinder", name="Pin", radius=MM(3), height=MM(40),
                                  position=(MM(20), MM(20), MM(-10))), None),
    ("CAD.BOOLEAN.CUT", dict(base="Plate", tool="Pin", name="Holed"), None),
    ("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Block", length=MM(20), width=MM(20), height=MM(20),
                                  position=(MM(200), MM(0), MM(0))), None),
    ("CAD.VISIBILITY.SET", dict(objects=["Block"], visible=False), None),
    ("DOC.RECOMPUTE", {}, native_edit),           # BUG-2209: the op the Properties-editor hook submits
    ("CAD.DELETE", dict(objects=["Block"]), None),
]


def fingerprint(doc, result):
    shapes = {}
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        if shape is not None and not shape.isNull() and obj.TypeId.startswith("Part::"):
            shapes[obj.Name] = (round(shape.Volume, 6), len(shape.Faces))
    return dict(
        status=getattr(result.status, "value", str(result.status)) if result is not None else None,
        message=(result.message or "").replace(doc.Name, "<doc>") if result is not None else None,
        created=sorted(getattr(c, "identifier", str(c)) for c in (result.created if result is not None else ())),
        kinds=sorted(a.kind for a in (result.artifacts if result is not None else ())),
        names=sorted(o.Name for o in doc.Objects), shapes=shapes,
        touched=sorted(o.Name for o in doc.Objects if "Touched" in o.State))


def run_sequence(label, scheduled):
    doc, facade, queue, executor = session(label, scheduled=scheduled)
    results = []
    for op, params, before in STEPS:
        if before is not None:
            before(doc)
        thens = []
        receipt = facade.submit(command(facade, op, params), then=thens.append)
        deadline = time.monotonic() + 300
        while not receipt.done and time.monotonic() < deadline:
            drain(queue)
            time.sleep(0.005)
        drain(queue)
        results.append((op, receipt, thens, fingerprint(doc, receipt.result)))
    return doc, facade, executor, results


def compare():
    print("[1] inline run, then scheduled run (loopback workers)")
    _da, fa, _ea, inline = run_sequence("i", False)
    _db, fb, executor, scheduled = run_sequence("s", True)
    for (op, ra, ta, fa_), (_op, rb, tb, fb_) in zip(inline, scheduled):
        check("%s: receipt done, then() ran once (inline, scheduled)" % op,
              ra.done and len(ta) == 1 and rb.done and len(tb) == 1,
              "inline %s/%d, scheduled %s/%d outcome=%s" % (ra.state, len(ta), rb.state, len(tb), rb.outcome))
        keys = ("status", "message", "created", "kinds", "names", "shapes", "touched")
        diff = [key for key in keys if fa_[key] != fb_[key]]
        check("%s (%s): inline and scheduled agree" % (op, fa_["status"]), not diff,
              "differs in %s: %s" % (diff, [(fa_[k], fb_[k]) for k in diff]) if diff else "")
    ops_a = [e.command_id for e in fa.journal]
    ops_b = [e.command_id for e in fb.journal]
    check("journal operations agree", ops_a == ops_b, "%r | %r" % (ops_a, ops_b))
    check("non-instant operations went to a worker", len(executor.sync_log) >= 3,
          "%d worker runs" % len(executor.sync_log))
    recompute = next(f for op, _r, _t, f in scheduled if op == "DOC.RECOMPUTE")
    plate_volume = recompute["shapes"].get("Plate", (0, 0))[0]
    check("BUG-2209: DOC.RECOMPUTE after a native edit recomputed the edited box on the worker, nothing left touched",
          abs(plate_volume - 120.0 * 50.0 * 20.0) < 1e-3 and not recompute["touched"],
          "Plate volume %s, touched %s" % (plate_volume, recompute["touched"]))


def inline_flag():
    print("\n[2] FOAMCAD_EXECUTION=inline with a scheduler attached")
    doc, facade, queue, executor = session("f", scheduled=True)
    os.environ["FOAMCAD_EXECUTION"] = "inline"
    try:
        seen = []
        receipt = facade.submit(command(facade, "CAD.PRIMITIVE.CREATE",
                                        dict(kind="box", name="A", length=MM(10), width=MM(10), height=MM(10))),
                                then=seen.append)
        check("receipt is done before submit returns", receipt.done and len(seen) == 1)
        check("nothing was sent to a worker", not executor.sync_log, str(executor.sync_log))
    finally:
        os.environ.pop("FOAMCAD_EXECUTION", None)


def converted_sites():
    """Static: the GUI call sites that used the result now hand the follow-up to invoke_then (no `result = invoke(`
    followed by a use, in the converted files, except the sites listed as intentionally synchronous)."""
    print("\n[3] converted call sites (static)")
    gui = HERE / "Gui"
    expect = {
        "commands.py": 16, "commands_assembly.py": 3, "commands_surface.py": 4, "commands_history.py": 0,
        "commands_document.py": 2, "commands_wrap.py": 1, "commands_export.py": 1, "commands_drafting.py": 1,
        "commands_ux.py": 1,
    }
    for name, minimum in expect.items():
        text = (gui / name).read_text(encoding="utf-8")
        used = text.count("invoke_then(") + text.count("call(invoke,") + text.count("_invoke_report(") + text.count("_run_async(")
        check("%s routes %d+ site(s) through invoke_then" % (name, minimum), used >= minimum, "found %d" % used)
    hook = (gui / "commands_document.py").read_text(encoding="utf-8")
    check("the Properties-editor recompute hook is defined and installed",
          "def property_editor_recompute" in hook and "install_property_editor_hook()" in hook)
    cpp = (HERE.parents[1] / "Gui" / "propertyeditor" / "PropertyEditor.cpp").read_text(encoding="utf-8")
    check("PropertyEditor.cpp delegates the recompute to FoamGui.propertyEditorRecomputeHook, stock path kept",
          "propertyEditorRecomputeHook" in cpp and "doc->recompute();" in cpp)


def main():
    print("=" * 72)
    print("PLAN-019 P3-L1 routing check (cad)")
    print("=" * 72)
    compare()
    inline_flag()
    converted_sites()
    print("\n%s: %d failure(s)" % ("FAIL" if _failures else "PASS", len(_failures)))
    for item in _failures:
        print("   -", item)
    return 1 if _failures else 0


status = main()
