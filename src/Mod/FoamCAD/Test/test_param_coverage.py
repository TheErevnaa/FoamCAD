# SPDX-License-Identifier: LGPL-2.1-or-later
"""Every registered operation has a parameter declaration (IF-10, IE-03).

`params.DECLARED` is the one parameter contract: the Facade refuses unknown
keys with it, and the MCP schemas and `Doc/OPERATION_REFERENCE.md` are
generated from it. An op missing from it would accept any typo silently and
publish an empty schema, so a new op without a declaration fails here.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import linked_edit  # noqa: E402
from foamcad.facade.envelope import Actor, Source  # noqa: E402
from foamcad.facade.params import DECLARED, unchanged  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.query import QUERIES, register_all  # noqa: E402
from foamcad.query.dispatch import QueryFacade  # noqa: E402
from foamcad.query.envelope import Query, QueryStatus  # noqa: E402
from foamcad.query.read_models import ReadModels  # noqa: E402
from test_param_validation import _keys_read  # noqa: E402


class _Collector:
    def __init__(self):
        self.handlers = {}

    def register(self, command_id, handler):
        self.handlers[command_id] = handler


def _registered() -> dict:
    collector = _Collector()
    register_families(collector)
    return collector.handlers


class TestEveryOpDeclared(unittest.TestCase):
    def test_every_registered_op_has_a_declaration(self):
        missing = sorted(set(_registered()) - set(DECLARED))
        self.assertEqual(missing, [], "add these ops to foamcad/facade/params.py DECLARED")

    def test_no_declaration_for_an_unregistered_op(self):
        self.assertEqual(sorted(set(DECLARED) - set(_registered())), [])

    def test_declared_keys_cover_what_every_handler_reads(self):
        for op, handler in sorted(_registered().items()):
            with self.subTest(op=op):
                read = _keys_read(handler, set())
                if op == "CAD.BATCH":
                    # The batch runs the IF-04 check on each step's own params,
                    # and defers a step's CAD.LOFT when it has a target.
                    read -= _keys_read(unchanged, set()) | {"target"}
                if op in ("CAD.BATCH", "CAD.HISTORY.INSERT"):
                    # BUG-4747: they run each inner operation by the linked-copy rules, which read its own params.
                    read -= set().union(*(_keys_read(fn, set()) for fn in (
                        linked_edit.run, linked_edit.resolve, linked_edit.join_members)))
                if op == "SEM.SURFACE.CREATE.BATCH":
                    # A6-02: each `regions` entry is run as one SEM.SURFACE.CREATE (its keys are typed by the
                    # entry's Mapping, a subset of that op's), so the create keys are not keys of the batch.
                    read -= DECLARED["SEM.SURFACE.CREATE"]
                if op in ("CAD.MIRROR", "CAD.PATTERN.LINEAR", "CAD.PATTERN.CIRCULAR"):
                    # BUG-3883: on an assembly component they run CAD.ASSEMBLY.PATTERN on params of its own.
                    read -= DECLARED["CAD.ASSEMBLY.PATTERN"]
                self.assertEqual(sorted(read - DECLARED[op]), [])

    def test_queries_declare_their_params_and_refuse_unknown_keys(self):
        self.assertTrue(QUERIES)
        facade = QueryFacade(ReadModels(), capabilities=CapabilityRegistry.from_csv())
        register_all(facade)
        result = facade.execute(Query(query_id="QUERY.CAPABILITIES", actor=Actor.USER,
                                      source=Source.CLI, params={"release_clas": "x"}))
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIn("release_clas", result.refusal.message)


if __name__ == "__main__":
    unittest.main()
