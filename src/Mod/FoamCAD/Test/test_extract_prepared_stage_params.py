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


class NoCavityRefusal(unittest.TestCase):
    def test_the_refusal_is_one_short_sentence(self):
        """M7 D-B029-3: the notes were joined in, a run of fragments of about 450 characters."""
        from pathlib import Path  # noqa: PLC0415
        from foamcad.facade.messages import user_text  # noqa: PLC0415
        source = (Path(__file__).resolve().parents[1] / "foamcad" / "cfd" / "handlers.py").read_text(encoding="utf-8")
        start = source.index('f"{ctx.command.command_id}: no enclosed cavity.')
        block = source[start:source.index(")", source.index("seed=", start))]
        self.assertNotIn("result.notes", block)
        message = "".join(part.split('f"', 1)[1].rsplit('"', 1)[0] for part in block.splitlines() if 'f"' in part)
        message = message.replace("{ctx.command.command_id}", "CFD.EXTRACT_PREPARED").replace("{{", "{").replace("}}", "}")
        text = user_text(message)
        self.assertLess(len(text), 130, text)
        self.assertIn("accept a cap for each", text)


if __name__ == "__main__":
    unittest.main()
