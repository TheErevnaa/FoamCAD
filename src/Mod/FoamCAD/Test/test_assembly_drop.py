# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1042: dropping part files from the file manager into an assembly (pure planning)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

import assembly_drop as D  # noqa: E402


class PlanDrop(unittest.TestCase):
    def test_step_into_the_only_assembly_inserts(self):
        plan = D.plan_drop(["C:/p/bolt.STEP"], ["Assembly"])
        self.assertEqual((plan["action"], plan["assembly"]), ("insert", "Assembly"))
        self.assertEqual(plan["items"], [{"path": "C:/p/bolt.STEP", "kind": "import"}])

    def test_shift_keeps_the_plain_import(self):
        self.assertEqual(D.plan_drop(["a.step"], ["Assembly"], shift=True)["action"], "import")

    def test_no_assembly_keeps_the_plain_import(self):
        plan = D.plan_drop(["a.step"], [])
        self.assertEqual(plan["action"], "import")
        self.assertIn("no assembly", plan["reason"])

    def test_several_assemblies_need_a_selection(self):
        self.assertEqual(D.plan_drop(["a.step"], ["A1", "A2"])["action"], "import")
        plan = D.plan_drop(["a.step"], ["A1", "A2"], selected="A2")
        self.assertEqual((plan["action"], plan["assembly"]), ("insert", "A2"))

    def test_native_document_needs_a_saved_destination(self):
        plan = D.plan_drop(["x.FCStd"], ["A"], saved=False)
        self.assertEqual(plan["action"], "import")
        self.assertTrue(plan["skipped"])
        plan = D.plan_drop(["x.FCStd", "y.foamcad"], ["A"], saved=True)
        self.assertEqual([i["kind"] for i in plan["items"]], ["document", "document"])

    def test_meshes_and_unknown_files_are_not_linked(self):
        plan = D.plan_drop(["m.stl", "n.txt", "ok.igs"], ["A"])
        self.assertEqual([i["path"] for i in plan["items"]], ["ok.igs"])
        self.assertEqual(len(plan["skipped"]), 2)

    def test_insert_params(self):
        # PLAN-021 A5-04: a GUI insert fixes the first part of an empty top-level assembly (the kernel decides).
        self.assertEqual(D.insert_params("A", ["Body"]), {"assembly": "A", "source": "Body", "fix_first": True})
        full = D.insert_params("A", ["B1", "B2"], [1, 2, 3], True, "Long", "Other")
        self.assertEqual(full["sources"], [{"object": "B1", "document": "Other"}, {"object": "B2", "document": "Other"}])
        self.assertEqual((full["mate_references"], full["configuration"], full["position"]), (True, "Long", [1, 2, 3]))

    def test_params_are_known_to_the_insert_spec(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from foamcad.facade import param_spec  # noqa: PLC0415

        params = D.insert_params("A", ["B"], [1, 2, 3], True, "C", "Doc")
        self.assertLessEqual(set(params), set(param_spec.SPEC["CAD.ASSEMBLY.INSERT"]))


if __name__ == "__main__":
    unittest.main()
