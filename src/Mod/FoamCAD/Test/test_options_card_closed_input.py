# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2456: input queued on a tool card before the card or its document closed is dropped.

An Enter in an options field queues ``apply_values`` on a zero-delay timer; closing all documents retired the card
and closed the document before the timer fired, and the apply then picked on a document FoamApp no longer knew
("NameError: Unknown document 'Blk'" in ``_pick_record``, live on build 2). ``apply_values`` is the common entry for
the queued Enter, Ctrl+Enter, OK and ``request_commit``; it must ask ``card_accepts_input`` first.
"""
import ast
import inspect
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import options_host, preview  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Doc:
    def __init__(self, name='Blk'):
        self._name, self.deleted = name, False

    @property
    def Name(self):  # noqa: N802 - FoamApp spelling
        if self.deleted:
            raise ReferenceError("Cannot access attribute 'Name' of deleted object")
        return self._name


class CardAcceptsInput(unittest.TestCase):
    def setUp(self):
        self.open_docs = {}
        p = patch.object(options_host.FoamApp, 'listDocuments', lambda: dict(self.open_docs), create=True)
        p.start()
        self.addCleanup(p.stop)

    def test_live_card_on_open_document_accepts(self):
        doc = _Doc()
        self.open_docs['Blk'] = doc
        self.assertTrue(options_host.card_accepts_input(False, doc))

    def test_retired_card_drops_input(self):
        doc = _Doc()
        self.open_docs['Blk'] = doc
        self.assertFalse(options_host.card_accepts_input(True, doc))

    def test_closed_document_drops_input(self):
        self.assertFalse(options_host.card_accepts_input(False, _Doc()))

    def test_deleted_document_wrapper_drops_input(self):
        doc = _Doc()
        doc.deleted = True
        self.assertFalse(options_host.card_accepts_input(False, doc))

    def test_new_document_reusing_the_name_is_not_the_card_document(self):
        self.open_docs['Blk'] = _Doc()
        self.assertFalse(options_host.card_accepts_input(False, _Doc()))

    def test_apply_values_asks_the_guard_before_anything_else(self):
        tree = ast.parse(inspect.getsource(options_host))
        apply = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'apply_values')
        body = [s for s in apply.body if not isinstance(s, ast.Nonlocal)
                and not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
        first = body[0]
        self.assertIsInstance(first, ast.If)
        self.assertIn('card_accepts_input', ast.unparse(first.test))
        self.assertIsInstance(first.body[0], ast.Return)


class LaneForReusedName(unittest.TestCase):
    """A new document reusing a closed document's name gets a new preview lane, not the old one's stuck state."""

    def setUp(self):
        saved = dict(preview._LANES)
        preview._LANES.clear()
        self.addCleanup(lambda: (preview._LANES.clear(), preview._LANES.update(saved)))

    def test_same_document_keeps_its_lane(self):
        doc, backend = _Doc(), object()
        self.assertIs(preview.lane_for(doc, backend), preview.lane_for(doc, backend))

    def test_new_document_with_the_old_name_gets_a_new_lane(self):
        backend, old = object(), _Doc()
        lane = preview.lane_for(old, backend)
        lane.state.inflight = (1, lane.state.generation)    # the close dropped this request without `then`
        fresh = preview.lane_for(_Doc(), backend)
        self.assertIsNot(fresh, lane)
        self.assertIsNone(fresh.state.inflight)
        self.assertTrue(lane.state.closed)


if __name__ == '__main__':
    unittest.main()
