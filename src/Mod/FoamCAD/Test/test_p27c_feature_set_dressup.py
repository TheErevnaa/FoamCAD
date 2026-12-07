# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, pull/push dress-up re-binding: CAD.FEATURE.SET follows the fillets a dimension edit broke.

A Pad length edit dropped the element names a downstream PartDesign fillet stored, so the fillet failed with
"Missing edge link" and the edit was refused (w3-M11 C2/C4). CAD.SKETCH.CONSTRAINT.SET and PARAM.REGENERATE
already re-attached those edges by topology/geometry; CAD.FEATURE.SET now does the same, and still refuses an edit
whose fillet edges cannot be found again (plain CPython; fails on 22280f6cb3).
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

from foamcad.cad import features  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.param import handlers as param  # noqa: E402


def _setup(still_bad):
    fillet = types.SimpleNamespace(Name="Fillet", State=["Invalid"] if still_bad else [])
    pad = types.SimpleNamespace(Name="Pad", InListRecursive=[fillet])
    doc = types.SimpleNamespace(recompute=mock.Mock(), getObject=lambda name: fillet)
    ctx = types.SimpleNamespace(document=doc, modified=[], warnings=[],
                                command=types.SimpleNamespace(command_id="CAD.FEATURE.SET"))
    return ctx, pad, fillet


class FeatureSetDressup(unittest.TestCase):
    def test_the_fillet_edges_are_followed_after_the_edit(self):
        ctx, pad, fillet = _setup(still_bad=False)
        snap = {"Fillet": ("Pad", ["Edge1"], object())}
        with mock.patch.object(param, "_dressup_snapshot", return_value=snap) as take, \
                mock.patch.object(param, "_follow_dressup_edges", return_value=["Fillet"]) as follow:
            snapshot = features._dressup_before(ctx, pad)
            features._dressup_after(ctx, pad, snapshot)
        take.assert_called_once_with(ctx.document, [fillet])
        follow.assert_called_once_with(ctx.document, snap)
        ctx.document.recompute.assert_called_once()
        self.assertEqual([ref.identifier for ref in ctx.modified], ["Fillet"])
        self.assertIn("re-attached", ctx.warnings[0])

    def test_a_fillet_that_cannot_be_found_again_refuses_the_edit(self):
        ctx, pad, _fillet = _setup(still_bad=True)
        with mock.patch.object(param, "_dressup_snapshot", return_value={"Fillet": ("Pad", ["Edge1"], object())}), \
                mock.patch.object(param, "_follow_dressup_edges", return_value=[]):
            with self.assertRaises(GeometryError):
                features._dressup_after(ctx, pad, features._dressup_before(ctx, pad))

    def test_no_dependents_no_recompute(self):
        ctx, pad, _fillet = _setup(still_bad=False)
        pad.InListRecursive = []
        self.assertEqual(features._dressup_before(ctx, pad), {})
        features._dressup_after(ctx, pad, {})
        ctx.document.recompute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
