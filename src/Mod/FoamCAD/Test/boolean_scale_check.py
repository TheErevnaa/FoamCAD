# SPDX-License-Identifier: LGPL-2.1-or-later
"""IF-02 performance gate: combining 50 bodies stays under 5 s.

Nested `Part::Fuse` features double the length of their mapped element names
at every level, so a chain of 22 facade fuses took 45 s and 2 GB (audit
F-robustness-quality, harness/audit_qa_chain.py). CAD.BOOLEAN.FUSE now builds
`Part::MultiFuse`, which keeps the names bounded, and takes ``tools=[...]`` to
fuse N bodies in one step. This check gates both paths through the facade.

Run:  foamcadcmd Test/boolean_scale_check.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

BODIES = 50
BUDGET_S = 5.0
# A chain recomputes a growing shape at each step, so the whole chain costs
# O(N^2): 49 steps took 10.8 s here (op 49: 0.66 s). Before IF-02 the chain
# was exponential (22 steps: 45 s, 2 GB). The chain budget gates the blow-up.
CHAIN_BUDGET_S = 30.0
_failures: list[str] = []
_counter = [0]


def check(condition: bool, description: str) -> None:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)


class _Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)

    def run(self, command_id, **params):
        _counter[0] += 1
        return self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head,
            idempotency_key=f"scale-{_counter[0]}", params=params))

    def bodies(self, count):
        """The audit's overlapping box/cylinder row, one body per 5 mm."""
        q = lambda v: Quantity(float(v), "mm")  # noqa: E731
        names = []
        for i in range(count):
            if i % 2:
                r = self.run("CAD.PRIMITIVE.CREATE", kind="box", length=q(10), width=q(10),
                             height=q(10), position=(q(i * 5), q(5 if i % 4 == 1 else 0), q(0)))
            else:
                r = self.run("CAD.PRIMITIVE.CREATE", kind="cylinder", radius=q(5),
                             height=q(10), position=(q(i * 5 + 5), q(5), q(0)))
            names.append(r.created[0].identifier)
        return names

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def _valid(env, name):
    shape = env.doc.getObject(name).Shape
    return shape.isValid() and len(shape.Solids) == 1


def main() -> int:
    print("IF-02 boolean scale gate: %d bodies, budget %.1f s" % (BODIES, BUDGET_S))

    # One multi-body combine.
    env = _Env("scale_multi")
    names = env.bodies(BODIES)
    t0 = time.perf_counter()
    r = env.run("CAD.BOOLEAN.FUSE", base=names[0], tools=names[1:])
    elapsed = time.perf_counter() - t0
    check(r.succeeded, "one CAD.BOOLEAN.FUSE with tools=%d commits (%s)" % (BODIES - 1, r.message))
    if r.succeeded:
        result = r.created[0].identifier
        check(env.doc.getObject(result).TypeId == "Part::MultiFuse", "result is a parametric Part::MultiFuse")
        check(_valid(env, result), "result is one valid solid")
        check(all(env.doc.getObject(n).InList for n in names), "every operand is consumed into the result")
    check(elapsed < BUDGET_S, "multi-body combine took %.2f s (< %.1f s)" % (elapsed, BUDGET_S))
    env.close()

    # The audit's shape: one facade fuse per body, each on the last result.
    env = _Env("scale_chain")
    names = env.bodies(BODIES)
    current = names[0]
    t0 = time.perf_counter()
    ok = True
    step = 0.0
    for name in names[1:]:
        t_step = time.perf_counter()
        r = env.run("CAD.BOOLEAN.FUSE", base=current, tool=name)
        step = time.perf_counter() - t_step
        if not r.succeeded:
            ok = False
            print("    fuse failed: %s" % r.message)
            break
        current = r.created[0].identifier
    elapsed = time.perf_counter() - t0
    check(ok, "%d chained CAD.BOOLEAN.FUSE commands commit" % (BODIES - 1))
    if ok:
        check(_valid(env, current), "chained result is one valid solid")
        longest = max((len(k) for k in env.doc.getObject(current).Shape.ElementMap), default=0)
        check(longest < 4096, "mapped element names stay bounded (longest %d chars)" % longest)
    check(elapsed < CHAIN_BUDGET_S, "chained combine took %.2f s (< %.1f s)" % (elapsed, CHAIN_BUDGET_S))
    check(step < 2.0, "the last chained fuse took %.2f s (< 2.0 s)" % step)
    env.close()

    print("")
    print("BOOLEAN SCALE CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else "FAILED"))
    return 0 if not _failures else 1


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
