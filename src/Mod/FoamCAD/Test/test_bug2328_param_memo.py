# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2328 (lane 1EH): the parameter memos and the linear evaluation order change no result.

`formula.parse`/`dependencies` are memoised by formula text, `evaluation_order` is a heap over a
reverse-dependency map, and `evaluate` keeps one scope. Each test compares against the pre-change
algorithm (copied below as the reference) or against a run with the memos emptied, after the
commands that change formulas: PARAM.REPLACE, PARAM.RENAME, PARAM.UNREGISTER, PARAM.REGISTER.BATCH.
"""

from __future__ import annotations

import os
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from unittest import mock  # noqa: E402
# BUG-2452: set only while this module runs, not for the whole discover run (BUG-2328: check every incremental shortcut)
_ENV = mock.patch.dict(os.environ, {"FOAMCAD_VERIFY_INCREMENTAL": os.environ.get("FOAMCAD_VERIFY_INCREMENTAL", "1")})
setUpModule, tearDownModule = _ENV.start, _ENV.stop

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.param import formula, register_all  # noqa: E402
from foamcad.param import dimensions as D  # noqa: E402
from foamcad.param.formula import evaluate_typed  # noqa: E402
from foamcad.param.registry import Parameter, ParameterRegistry, new_parameter_id  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import NameTriple, RegionTable  # noqa: E402


def _reference_order(registry) -> list[str]:
    """The Kahn's algorithm `evaluation_order` used before BUG-2328, re-sorting every step."""
    by_name = {p.export_name: p for p in registry.parameters.values()}
    incoming = {name: {d for d in formula._check_names(p.formula) if d in by_name} if p.formula else set()
                for name, p in by_name.items()}
    ready = sorted(name for name, deps in incoming.items() if not deps)
    order: list[str] = []
    while ready:
        name = ready.pop(0)
        order.append(name)
        newly = []
        for other, deps in incoming.items():
            if name in deps:
                deps.discard(name)
                if not deps and other not in order and other not in ready:
                    newly.append(other)
        ready = sorted(ready + newly)
    return order


def _reference_values(registry) -> dict:
    """The `evaluate` used before BUG-2328: a fresh scope per formula, in the reference order."""
    values = {p.export_name: p.value for p in registry.parameters.values()}
    dims = {p.export_name: p.dims for p in registry.parameters.values()}
    by_name = {p.export_name: p for p in registry.parameters.values()}
    for name in _reference_order(registry):
        parameter = by_name[name]
        if parameter.formula:
            scope = {n: (v, dims[n]) for n, v in values.items()}
            values[name] = parameter.coerce(evaluate_typed(parameter.formula, scope)[0])
    return values


def _uncached_check_names(text):
    import ast  # noqa: PLC0415
    names: set[str] = set()
    formula._check(ast.parse(formula._rewrite_units(text.strip()), mode="eval"), names)
    return names


formula._check_names = _uncached_check_names


def _cold(fn):
    """`fn()` with the formula memos emptied first: what a fresh process would compute."""
    formula._PARSED.clear()
    formula._DEPENDENCIES.clear()
    return fn()


def _param(name, value=0.0, text=""):
    return Parameter(param_id=new_parameter_id(), names=NameTriple(display_name=name, export_name=name),
                     dimension="length", unit="mm", value=value, formula=text)


class TestPureParity(unittest.TestCase):
    def test_order_and_values_match_the_reference_on_a_random_dag(self):
        rng = random.Random(2328)
        registry = ParameterRegistry()
        names = []
        for i in range(250):
            name = f"p{rng.randrange(10 ** 6):06d}_{i}"
            reads = rng.sample(names, min(len(names), rng.randrange(0, 4))) if names and rng.random() < 0.7 else []
            text = " + ".join(reads + ["1 mm"]) if reads else ""
            registry.add(_param(name, float(i), text))
            names.append(name)
        self.assertEqual([p.export_name for p in registry.evaluation_order()], _reference_order(registry))
        self.assertEqual(registry.evaluate(), _reference_values(registry))
        self.assertEqual(registry.to_dict(), _cold(registry.to_dict))

    def test_memo_returns_copies(self):
        deps = formula.dependencies("a + b")
        deps.add("zzz")
        self.assertEqual(formula.dependencies("a + b"), {"a", "b"})
        self.assertIs(formula.parse("a + b"), formula.parse("a + b"))

    def test_a_bad_formula_is_refused_every_time(self):
        for _ in range(2):
            with self.assertRaises(formula.FormulaError):
                formula.dependencies("a +")

    def test_a_cycle_is_still_refused(self):
        registry = ParameterRegistry()
        registry.add(_param("a", 1.0, "b + 1 mm"))
        with self.assertRaisesRegex(Exception, "cycle"):
            registry.add(_param("b", 1.0, "a + 1 mm"))


class _Document:
    Name = "doc"
    Objects = []

    def getObject(self, name):
        return None

    def recompute(self):
        pass


class _Case(unittest.TestCase):
    def setUp(self):
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=_Document())
        register_all(self.facade)
        self._keys = 0
        self.ok("PARAM.REGISTER", name="width", value=Quantity(10.0, "mm"))
        self.ok("PARAM.REGISTER", name="gap", formula="2*width + 1 mm")
        self.ok("PARAM.REGISTER", name="span", formula="gap + width")
        self.warm()

    def ok(self, command_id, actor=Actor.USER, **params):
        self._keys += 1
        source = Source.GUI if actor is Actor.USER else Source.FOAMAGENT
        result = self.facade.execute(Command(command_id=command_id, actor=actor, source=source,
                                             expected_revision=self.graph.head,
                                             idempotency_key=f"2328-{self._keys}", params=params))
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        return result

    def registry(self):
        return self.regions.__foamcad_parameters__

    def warm(self):
        registry = self.registry()
        registry.to_dict()
        registry.evaluate()

    def assert_fresh(self):
        """Every derived view equals the cold recomputation and the pre-change algorithm."""
        registry = self.registry()
        warm = registry.to_dict()
        self.assertEqual(warm, _cold(registry.to_dict))
        self.assertEqual(warm["evaluation_order"], _reference_order(registry))
        self.assertEqual(registry.evaluate(), _reference_values(registry))
        for p in registry.parameters.values():
            self.assertEqual(p.dependencies(), _uncached_check_names(p.formula) if p.formula else set())

    def value(self, name):
        return self.registry().find_by_export_name(name).value


class TestCommandsSeeNoStaleMemo(_Case):
    def test_replace(self):
        self.ok("PARAM.REPLACE", parameter="span", formula="width * 3")
        self.assert_fresh()
        self.assertEqual(self.registry().to_dict()["parameters"][[p.export_name for p in self.registry()].index("span")]["dependencies"], ["width"])
        self.ok("PARAM.SET", parameter="width", value=Quantity(4.0, "mm"))
        self.assertAlmostEqual(self.value("span"), 12.0)

    def test_rename(self):
        self.ok("PARAM.RENAME", parameter="width", new_name="base")
        self.assert_fresh()
        self.assertEqual(self.registry().find_by_export_name("gap").dependencies(), {"base"})
        self.ok("PARAM.SET", parameter="base", value=Quantity(4.0, "mm"))
        self.assertAlmostEqual(self.value("span"), 13.0)

    def test_unregister(self):
        self.ok("PARAM.UNREGISTER", parameter="span")
        self.assert_fresh()
        self.assertNotIn("span", self.registry().to_dict()["evaluation_order"])

    def test_batch_register(self):
        entries = [{"name": f"d{i}", "formula": f"span * {i + 1}"} for i in range(5)]
        self.ok("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=entries)
        self.assert_fresh()
        self.ok("PARAM.SET", parameter="width", value=Quantity(1.0, "mm"))
        self.assertAlmostEqual(self.value("d4"), 20.0)
        self.assert_fresh()

    def test_incremental_register_equals_full_evaluate_over_300_commands(self):
        """Random registers (with forward references), sets and replaces; after each, the stored values are
        what a full evaluate() gives whenever every formula resolves."""
        rng = random.Random(23280)
        free, names = ["width"], ["width", "gap", "span"]
        for i in range(300):
            kind = rng.random()
            if kind < 0.5:
                name = f"n{i}"
                pool = names + [f"n{i + rng.randrange(1, 4)}"] * (rng.random() < 0.1)  # sometimes a forward ref
                reads = rng.sample(pool, min(len(pool), rng.randrange(0, 3)))
                if reads:
                    self.attempt("PARAM.REGISTER", name=name, formula=" + ".join(reads + [f"{i} mm"]))
                else:
                    self.attempt("PARAM.REGISTER", name=name, value=Quantity(float(i), "mm"))
                    free.append(name)
                names.append(name)
            elif kind < 0.8:
                self.attempt("PARAM.SET", parameter=rng.choice(free), value=Quantity(rng.uniform(1, 50), "mm"))
            else:
                driven = [p.export_name for p in self.registry().parameters.values() if p.formula]
                if driven:
                    reads = rng.sample(free, min(len(free), 2))
                    self.attempt("PARAM.REPLACE", parameter=rng.choice(driven), formula=" + ".join(reads + ["1 mm"]))
            registry = self.registry()
            known = {p.export_name for p in registry.parameters.values()}
            if all(p.dependencies() <= known for p in registry.parameters.values()):
                stored = {p.export_name: p.value for p in registry.parameters.values()}
                self.assertEqual(stored, registry.evaluate(), f"after command {i}")

    def attempt(self, command_id, **params):
        """A command that may be refused (a cycle, an unknown name); refusals change nothing."""
        self._keys += 1
        return self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                           expected_revision=self.graph.head,
                                           idempotency_key=f"2328-{self._keys}", params=params))

    def test_one_revision_per_command(self):
        head = self.graph.head
        self.ok("PARAM.REPLACE", parameter="span", formula="width * 3")
        self.assertEqual(self.graph.get(self.graph.head).parent, head)


if __name__ == "__main__":
    unittest.main()
