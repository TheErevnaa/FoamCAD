# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 NS3, BUG-3612 / 3817 / 3845: Recompute re-attaches a fillet whose edges a native edit lost.

Leaving the sketcher rebuilds through DOC.RECOMPUTE, which did not follow dress-ups as CAD.SKETCH.CONSTRAINT.SET
does, so a dimension typed in the sketcher left the Fillet "Invalid edge link" and the Body stale (w1-M6 D13), and
a file saved in that state reopened broken (w3-M1M9b). DOC.RECOMPUTE now re-attaches such a fillet from its
remembered edge geometry when that resolves safely and rebuilds it, and says so; otherwise nothing changes
(plain CPython; fails on 9c2efcde80).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.cad import feature_repair as fr  # noqa: E402
from foamcad.cad import handlers as cad_handlers  # noqa: E402
from foamcad.prep import handlers as prep  # noqa: E402


def _model(rebuilds_with):
    """A Draft base and a Fillet whose lost names ("?Edge47") rebuild only on the edges *rebuilds_with*."""
    draft = types.SimpleNamespace(Name="Draft", State=[], Shape=types.SimpleNamespace(isNull=lambda: False))
    fillet = types.SimpleNamespace(Name="Fillet", State=["Touched", "Invalid"], Suppressed=False,
                                   Base=(draft, ["?Edge47", "?Edge46"]))
    doc = types.SimpleNamespace(Objects=[draft, fillet])

    def recompute():
        fillet.State = [] if list(fillet.Base[1]) == rebuilds_with else ["Invalid"]

    doc.recompute = mock.Mock(side_effect=recompute)
    return doc, draft, fillet


class RecomputeHeal(unittest.TestCase):
    def setUp(self):
        for patch in (mock.patch.object(fr, "is_dressup", side_effect=lambda o: o.Name == "Fillet"),
                      mock.patch.object(fr, "remember")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_remembered_edges_that_rebuild_are_re_attached(self):
        doc, draft, fillet = _model(["Edge47", "Edge46"])
        with mock.patch.object(fr, "resolve_edges", return_value=([47, 46], "remembered geometry", [])):
            healed = fr.heal_lost_edges(doc)
        self.assertEqual(healed, [("Fillet", ["Edge47", "Edge46"], ["Edge47", "Edge46"], "remembered geometry")])
        self.assertEqual(fillet.State, [])
        fr.remember.assert_called_once_with(fillet)

    def test_edges_that_still_fail_are_put_back(self):
        doc, draft, fillet = _model(["Edge1"])
        with mock.patch.object(fr, "resolve_edges", return_value=([47, 46], "remembered geometry", [])):
            self.assertEqual(fr.heal_lost_edges(doc), [])
        self.assertEqual(fillet.Base, (draft, ["?Edge47", "?Edge46"]))

    def test_doc_recompute_reports_the_re_attached_fillet(self):
        doc, _draft, _fillet = _model(["Edge47", "Edge46"])
        ctx = types.SimpleNamespace(document=doc, modified=[], warnings=[], artifacts=[],
                                    command=types.SimpleNamespace(command_id="DOC.RECOMPUTE", params={}))
        with mock.patch.object(cad_handlers, "_follow_derived"), \
                mock.patch.object(fr, "resolve_edges", return_value=([47, 46], "remembered geometry", [])):
            prep.doc_recompute(ctx)
        self.assertEqual([ref.identifier for ref in ctx.modified], ["Fillet"])
        self.assertIn("Edge47, Edge46 -> Edge47, Edge46", ctx.warnings[0])
        self.assertEqual(ctx.artifacts[-1].payload["invalid"], [])


if __name__ == "__main__":
    unittest.main()
