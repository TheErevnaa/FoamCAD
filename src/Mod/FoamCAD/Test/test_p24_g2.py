# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 1-G round 2: DOC.CREATE never renames the document it runs on (BUG-2969), and Fix Feature reports
what CAD.FEATURE.EDIT really did (23A: "Chamfer edited" for a retry that changed nothing). Plain CPython."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from foamcad.facade.envelope import OperationArtifact  # noqa: E402
from foamcad.prep import handlers as prep  # noqa: E402
from test_param_gui import _STUBS  # noqa: E402  FoamApp / FoamGui stand-ins under plain CPython

with _STUBS:
    from Gui import commands_history  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _ctx(doc, **params):
    return types.SimpleNamespace(document=doc, artifacts=[],
                                 command=types.SimpleNamespace(command_id="DOC.CREATE", params=params))


class DocCreate(unittest.TestCase):
    def setUp(self):
        self.doc = types.SimpleNamespace(Name="Audit", Label="Audit", Objects=[])

    def test_another_name_is_refused_and_nothing_is_renamed(self):
        with self.assertRaises(Exception) as caught:
            prep.doc_create(_ctx(self.doc, name="A4Renamed"))
        self.assertEqual(self.doc.Label, "Audit")
        self.assertEqual(getattr(caught.exception, "error_code", None), "INVALID_INPUT")
        self.assertIn("document_create", str(caught.exception))

    def test_the_documents_own_name_records_it(self):
        # what the GUI's New Project sends: the label it just gave the new document, or its internal Name
        self.doc.Label = "Car inlet α"
        for name in ("Car inlet α", "Audit", None):
            with self.subTest(name=name):
                ctx = _ctx(self.doc, **({} if name is None else {"name": name}))
                prep.doc_create(ctx)
                self.assertEqual(self.doc.Label, "Car inlet α")
                self.assertEqual(ctx.artifacts[0].payload, {"name": "Audit", "label": "Car inlet α", "objects": 0})


def _result(payload, ok=True, warnings=()):
    return types.SimpleNamespace(succeeded=ok, warnings=list(warnings),
                                 artifacts=[OperationArtifact(kind="feature_edit", payload=payload)])


class FixFeatureOutcome(unittest.TestCase):
    def test_each_outcome_has_its_own_words(self):
        say = commands_history.fix_outcome
        self.assertEqual(say(_result({"object": "Chamfer", "change": [], "repaired": ["Chamfer"], "errors": []}),
                             "Chamfer"), ("Chamfer repaired: it rebuilds again", False))
        self.assertEqual(say(_result({"object": "Chamfer", "change": ["Chamfer.Size 1 -> 50 mm"], "repaired": [],
                                      "errors": [{"object": "Chamfer"}]}), "Chamfer"),
                         ("Chamfer edited, but it still fails to rebuild", True))
        self.assertEqual(say(_result({"object": "Chamfer", "change": ["Chamfer.Size 1 -> 2 mm"], "repaired": [],
                                      "errors": []}), "Chamfer"), ("Chamfer edited", False))

    def test_a_retry_that_changed_nothing_never_says_edited(self):
        # the facade's own warning says why nothing changed; no "edited" line is added to it
        text, _warn = commands_history.fix_outcome(
            _result({"object": "Chamfer", "change": [], "repaired": [], "errors": []}), "Chamfer")
        self.assertIsNone(text)

    def test_a_refused_or_missing_result_adds_nothing(self):
        self.assertEqual(commands_history.fix_outcome(None, "Chamfer"), (None, False))
        self.assertEqual(commands_history.fix_outcome(_result({}, ok=False), "Chamfer"), (None, False))


if __name__ == "__main__":
    unittest.main()
