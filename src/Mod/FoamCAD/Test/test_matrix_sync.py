# SPDX-License-Identifier: LGPL-2.1-or-later
"""Governance gate: the Plan capability matrix must not drift from the runtime one.

Master Plan closure program, Phase 0 (governance consistency). The runtime CSV
(`Resources/capability-assurance-matrix.csv`, loaded by the registry and the
authoritative source of truth) and the Plan artifact copy
(`Plan/artifacts/capability-assurance-matrix.csv`, a generated convenience copy)
must agree on every operation ID and every assurance field.

The comparison logic lives in `Plan/tools/sync_capability_matrix.py` so a single
implementation serves both this test and the standalone CI gate. This test is a
bridge: it runs when the Plan tree is discoverable beside the module (the normal
workspace layout) and skips cleanly when the module is checked out on its own.

Runs without FoamCAD.
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

_MODULE_DIR = Path(__file__).resolve().parents[1]


sys.path.insert(0, str(Path(__file__).resolve().parent))
from _layout import plan_dir  # noqa: E402  (BUG-239: FOAMCAD_PLAN_DIR names a Plan tree elsewhere)


def _load_sync_tool(plan_root: Path):
    tool_path = plan_root / "tools" / "sync_capability_matrix.py"
    if not tool_path.exists():
        return None
    spec = importlib.util.spec_from_file_location("sync_capability_matrix", tool_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPlanRuntimeMatrixParity(unittest.TestCase):
    def test_plan_copy_matches_runtime(self):
        plan_root = plan_dir()
        if plan_root is None or not (plan_root / "artifacts" / "capability-assurance-matrix.csv").exists():
            self.skipTest("Plan tree not present beside module (standalone checkout); "
                          "set FOAMCAD_PLAN_DIR to it")
        tool = _load_sync_tool(plan_root)
        if tool is None:
            self.skipTest("Plan/tools/sync_capability_matrix.py not present")

        _, runtime = tool.load_rows(_MODULE_DIR / "Resources" / "capability-assurance-matrix.csv")
        _, plan = tool.load_rows(plan_root / "artifacts" / "capability-assurance-matrix.csv")
        problems = tool.diff(runtime, plan)
        self.assertEqual(
            problems,
            [],
            "Plan capability matrix has drifted from the runtime source of truth. "
            "Regenerate it with `python Plan/tools/sync_capability_matrix.py --sync`.\n"
            + "\n".join(problems),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
