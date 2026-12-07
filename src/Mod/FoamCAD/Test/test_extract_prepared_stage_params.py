# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3155: CFD.EXTRACT_PREPARED hands its repair budget to every stage, not only the cap stage."""

import unittest
from types import SimpleNamespace
from unittest import mock

from foamcad.cfd import extraction_workflow as workflow


class _Command(SimpleNamespace):
    pass


def _ctx(params):
    command = _Command(command_id="CFD.EXTRACT_PREPARED", params=params)
    return SimpleNamespace(command=command, artifacts=[], document=None)


class ExtractPreparedStageParams(unittest.TestCase):
    def _run(self, params):
        seen = {}

        def internal(ctx):
            seen.update(ctx.command.params)

        with mock.patch.object(workflow, "replace",
                               side_effect=lambda cmd, **kw: _Command(**{**vars(cmd), **kw})), \
                mock.patch.object(workflow, "extract_internal", internal):
            workflow.extract_prepared(_ctx(params))
        return seen

    def test_budget_reaches_the_extraction_stage(self):
        seen = self._run({"walls": ["Duct"], "policy": "declared_tolerance",
                          "tolerance": 0.05, "max_deviation": 0.2})
        self.assertEqual(seen.get("walls"), ["Duct"])
        self.assertEqual(seen.get("policy"), "declared_tolerance")
        self.assertEqual(seen.get("tolerance"), 0.05)
        self.assertEqual(seen.get("max_deviation"), 0.2)

    def test_unset_budget_is_not_invented(self):
        seen = self._run({"walls": ["Duct"]})
        for key in ("policy", "tolerance", "max_deviation"):
            self.assertNotIn(key, seen)


if __name__ == "__main__":
    unittest.main()
