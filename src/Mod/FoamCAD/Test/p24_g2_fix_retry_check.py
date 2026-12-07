# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 1-G round 2 (FoamCADCmd): CAD.FEATURE.EDIT's retry path and DOC.CREATE over a facade.

Retry (``CAD.FEATURE.EDIT object=X`` with no change), on three chamfers:
  1. healthy: nothing changes, no undo step, and the result says so (23A: "Chamfer edited" with no undo step);
  2. failed because its edge was removed upstream (the hole's top rim, after the cylinder was shortened): the retry
     rebuilds it, one undo step, and the feature is repaired; Undo puts the error state back;
  3. failed because its own size is too big: the retry cannot change that, so it is refused with the reason and
     nothing is committed (no undo step, the error state is kept) -- not committed as an empty "edit".
DOC.CREATE (BUG-2969): run on a document labelled "G2Audit", ``name="G2Renamed"`` is refused with the way to create a
project and the document keeps its label; the document's own label (or Name) records it as a project.
Run: python Distribution/run_checks.py --filter p24_g2_fix_retry_check
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import history  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list = []
_counter = [0]


def check(condition, description, detail=""):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}" + (f" -- {detail}" if detail else ""), flush=True)
    if not condition:
        _failures.append(description)
    return condition


def mm(v):
    return Quantity(float(v), "mm")


class _Steps:
    """The (frozen) command result plus the undo steps it made."""

    def __init__(self, result, steps):
        self._result, self.undo_steps = result, steps

    def __getattr__(self, name):
        return getattr(self._result, name)


class Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)

    def run(self, command_id, **params):
        _counter[0] += 1
        before = self.doc.UndoCount
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI, expected_revision=self.graph.head,
            idempotency_key=f"g2-{_counter[0]}", params=params))
        result = _Steps(result, self.doc.UndoCount - before)
        print(f"    {command_id} {sorted(params)} -> {result.status.value}, undo +{result.undo_steps}: "
              f"{result.message} {list(result.warnings)}", flush=True)
        return result

    def state(self, name):
        return history.state_of(self.doc.getObject(name))["kind"]

    def payload(self, result, kind="feature_edit"):
        return next((a.payload for a in result.artifacts if a.kind == kind), {})


def chamfered(name):
    """Box 20 minus a through cylinder r3; a 1 mm chamfer on the hole's top rim."""
    env = Env(name)
    env.run("CAD.PRIMITIVE.CREATE", kind="box", name="FBox", length=mm(20), width=mm(20), height=mm(20))
    env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(3), height=mm(30),
            position=[mm(10), mm(10), mm(-5)])
    env.run("CAD.BOOLEAN.CUT", base="FBox", tool="Cyl", name="Holed")
    shape = env.doc.getObject("Holed").Shape
    rim = [i for i, e in enumerate(shape.Edges, 1) if type(e.Curve).__name__ == "Circle" and e.BoundBox.ZMin > 19.9]
    made = env.run("CAD.CHAMFER", base="Holed", edges=rim, distance=mm(1), name="Chamfer")
    check(made.succeeded and env.state("Chamfer") == "ok", f"{name}: fixture chamfer on the hole rim {rim}")
    return env


def healthy():
    print("[1] retry on a healthy chamfer")
    env = chamfered("G2Healthy")
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", on_failure="mark")
    p = env.payload(r)
    check(r.succeeded and r.undo_steps == 0 and not p.get("change") and not p.get("repaired"),
          "nothing changes and no undo step is made", p)
    check(any("nothing changed" in w and "without an error" in w for w in r.warnings),
          "the result says the chamfer already rebuilds and nothing changed", list(r.warnings))


def edge_removed_upstream():
    print("[2] retry on a chamfer whose edge was removed upstream, then restored")
    env = chamfered("G2Upstream")
    env.run("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(10), on_failure="mark")
    check(env.state("Chamfer") == "error", "shortening the cylinder removes the rim: the chamfer fails")
    env.run("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(30), on_failure="mark")
    check(env.state("Chamfer") == "error", "the rim is back, the chamfer is still held as an error state")
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", on_failure="mark")
    p = env.payload(r)
    check(r.succeeded and r.undo_steps == 1 and p.get("repaired") == ["Chamfer"] and env.state("Chamfer") == "ok",
          "the retry rebuilds the chamfer in one undo step", p)
    shape = env.doc.getObject("Chamfer").Shape
    check(not shape.isNull() and shape.isValid() and shape.Volume < env.doc.getObject("Holed").Shape.Volume,
          "the repaired chamfer is a valid solid smaller than its base")
    check(any("rebuilt" in w for w in r.warnings), "the result says it was rebuilt", list(r.warnings))
    u = env.run("DOC.HISTORY.UNDO")
    check(u.succeeded and env.state("Chamfer") == "error", "Undo puts the error state back")


def still_failing():
    print("[3] retry on a chamfer that fails on its own size")
    env = chamfered("G2Size")
    env.run("CAD.FEATURE.EDIT", object="Chamfer", property="Size", value=mm(50), on_failure="mark")
    check(env.state("Chamfer") == "error", "a 50 mm chamfer is an error state")
    reason = history.state_of(env.doc.getObject("Chamfer"))["reason"]
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", on_failure="mark")
    check(not r.succeeded and r.undo_steps == 0, "the retry that cannot succeed commits nothing (no undo step)",
          f"{r.status.value}, undo +{r.undo_steps}")
    check("still fails" in r.message and "nothing" in r.message.lower() and "Size" in r.message,
          "the refusal says it still fails, why, and that nothing changed", r.message)
    check(env.state("Chamfer") == "error" and history.state_of(env.doc.getObject("Chamfer"))["reason"] == reason,
          "the error state and its reason are kept")
    r = env.run("CAD.FEATURE.EDIT", object="Chamfer", property="Size", value=mm(1), on_failure="mark")
    check(r.succeeded and r.undo_steps == 1 and env.state("Chamfer") == "ok",
          "fixing the size repairs it in one undo step", env.payload(r))


def doc_create():
    print("[4] DOC.CREATE on a bound document (BUG-2969)")
    env = Env("G2Audit")
    docs = sorted(FoamApp.listDocuments())
    r = env.run("DOC.CREATE", name="G2Renamed")
    check(not r.succeeded and "document_create" in r.message, "another name is refused with the way to create one",
          r.message)
    check(env.doc.Label == "G2Audit" and sorted(FoamApp.listDocuments()) == docs,
          "the bound document keeps its label and no document is made", env.doc.Label)
    for name in ("G2Audit", None):
        r = env.run("DOC.CREATE", **({} if name is None else {"name": name}))
        check(r.succeeded and env.payload(r, "document").get("label") == "G2Audit" and env.doc.Label == "G2Audit",
              f"DOC.CREATE with name={name!r} records the document as it is", env.payload(r, "document"))


def main() -> int:
    for case in (healthy, edge_removed_upstream, still_failing, doc_create):
        try:
            case()
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure
            import traceback
            traceback.print_exc()
            check(False, f"{case.__name__} ran to its end", repr(exc))
    print("p24_g2_fix_retry_check: %s" % ("ALL CHECKS PASSED" if not _failures else "%d failure(s)" % len(_failures)))
    for f in _failures:
        print("  - " + f)
    return 1 if _failures else 0


_code = main()
sys.stdout.flush()
sys.exit(_code)
