# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X14: assembly card residue.

BUG-3464: the Motion card's Create and run was two facade operations (MOTION.CREATE, then MOTION.RUN frame 0), so
it left two undo steps whenever the frame-0 pose moved a part. It is now one operation, MOTION.CREATE run=True,
which creates the motion and solves its frames in the same transaction.
"""
from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_assembly_gui_contract as contract  # noqa: E402  (not its classes: they would run here too)

ROOT = Path(__file__).resolve().parents[1]


def _artifact(operation, **payload):
    return types.SimpleNamespace(kind="assembly_operation", payload={"operation": operation, **payload})


class MotionCreateRunOperation(unittest.TestCase):
    def test_create_declares_run_and_frame(self):
        from foamcad.facade.param_spec import SPEC
        spec = SPEC["CAD.ASSEMBLY.MOTION.CREATE"]
        self.assertIn("run", spec)
        self.assertIn("frame", spec)

    def _create(self, **params):
        from foamcad.cad import assembly_tools as T

        class GeometryError(Exception):
            pass

        joint = types.SimpleNamespace(Name="J", Label="J", JointType="Revolute")
        group = types.SimpleNamespace(Group=[joint])
        motion = types.SimpleNamespace(Name="Motion", addProperty=lambda *a: None)
        sim = types.SimpleNamespace(Name="Sim", newObject=lambda *_a: motion)
        assembly = types.SimpleNamespace(Name="Asm")
        ao = types.SimpleNamespace(_assembly=lambda _ctx: assembly, _existing_joint_group=lambda _a: group)
        helpers = (GeometryError, None, lambda _ctx, _name: joint, lambda *_a, **_k: None, lambda *_a: None,
                   lambda ctx, key: ctx.command.params[key])
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(params={"joint": "J", **params}), artifacts=[])
        with patch.object(T, "_helpers", return_value=helpers), patch.object(T, "_AO", return_value=ao), \
                patch.object(T, "_simulation", return_value=sim), patch.object(T, "motion_run") as run:
            T.motion_create(ctx)
        return run, ctx

    def test_run_solves_in_the_same_operation(self):
        run, ctx = self._create(run=True)
        run.assert_called_once_with(ctx)

    def test_without_run_it_only_creates(self):
        run, ctx = self._create()
        run.assert_not_called()
        self.assertEqual([a.payload["operation"] for a in ctx.artifacts], ["motion.create"])

    def test_create_run_is_routed_like_motion_run(self):
        """MOTION.CREATE is instant (inline); with run=True it solves every frame, so it is routed to a worker."""
        from foamcad.sched.scheduler import Scheduler
        me = types.SimpleNamespace(facade=types.SimpleNamespace(document=None))

        def command(**params):
            return types.SimpleNamespace(command_id="CAD.ASSEMBLY.MOTION.CREATE", params=params)
        self.assertTrue(Scheduler._small(me, command()))
        self.assertFalse(Scheduler._small(me, command(run=True)))


class MotionCardOneOperation(unittest.TestCase):
    setUpClass = classmethod(contract.AssemblyGuiTests.setUpClass.__func__)
    tearDownClass = classmethod(contract.AssemblyGuiTests.tearDownClass.__func__)

    def setUp(self):
        self.calls.clear()
        self.mates = importlib.import_module("Gui.commands_assembly_mates")

    def tearDown(self):
        sys.modules.pop("Gui.commands_assembly_mates", None)

    def test_motion_report_reads_the_run_payload_of_a_create_run_result(self):
        result = types.SimpleNamespace(artifacts=[_artifact("motion.create", motion="Motion"),
                                                  _artifact("motion.run", frames=11, samples=[])])
        self.assertEqual(self.mates.motion_report(result)["frames"], 11)
        self.assertIsNone(self.mates.motion_report(types.SimpleNamespace(
            artifacts=[_artifact("motion.create")])))

    def test_create_and_run_is_one_facade_call_with_run(self):
        source = (ROOT / "Gui" / "commands_assembly_mates.py").read_text(encoding="utf-8")
        body = source[source.index("    def create_and_run():"):source.index("    def ran(report):")]
        self.assertIn('"run": True', body)
        self.assertNotIn("run_run(", body)
        self.assertEqual(body.count("run_create("), 1)

    def test_the_command_hands_the_run_report_to_the_card(self):
        mates = self.mates
        joint = types.SimpleNamespace(Name="MR", JointType="Revolute", TypeId="App::FeaturePython")
        group = types.SimpleNamespace(TypeId="Assembly::JointGroup", Group=[joint])
        assembly = types.SimpleNamespace(Name="AsmM", Group=[group])
        report = {"operation": "motion.run", "frames": 11, "samples": [], "elapsed_ms": 3.0}
        result = types.SimpleNamespace(succeeded=True, artifacts=[_artifact("motion.create"),
                                                                  types.SimpleNamespace(kind="assembly_operation",
                                                                                        payload=report)])
        calls, got, captured = [], [], {}

        def execute(operation_id, **params):
            calls.append((operation_id, params))
            return result
        with patch.object(mates, "resolve_assembly", return_value=assembly), \
                patch.object(mates, "is_joint", return_value=True), \
                patch.object(mates, "_execute", side_effect=execute), \
                patch.object(mates, "motion_card", side_effect=lambda a, j, create, run: captured.update(
                    create=create, run=run)):
            mates.AssemblyMotion().Activated()
            captured["create"]({"joint": "MR", "run": True}, got.append)
        self.assertEqual(calls, [("CAD.ASSEMBLY.MOTION.CREATE", {"assembly": "AsmM", "joint": "MR", "run": True})])
        self.assertEqual(got, [report])

        # BUG-2320: the card's frame slider and Play still reach MOTION.RUN, and gui_coverage_check sees it there
        calls.clear()
        with patch.object(mates, "_execute", side_effect=execute):
            captured["run"]({"frame": 4})
        self.assertEqual(calls, [("CAD.ASSEMBLY.MOTION.RUN", {"assembly": "AsmM", "frame": 4})])
        import gui_coverage_check
        exposed = gui_coverage_check.gui_operation_ids()
        for operation in ("CAD.ASSEMBLY.MOTION.CREATE", "CAD.ASSEMBLY.MOTION.RUN"):
            self.assertIn("commands_assembly_mates.py", exposed.get(operation, []), operation)


class CardPicksUnresolved(unittest.TestCase):
    """BUG-3465: the Joint and Mate cards registered their selection observer with FreeCAD's default resolve mode,
    which hands a view click on a part inside an occurrence over as the leaf ("PartC" + "Face3"). The joint facade
    walks up from PartC and never meets the assembly ("PartC is not inside assembly Asm"), so the pick filled the
    connector with a reference Enter could not create. Resolve 0 gives the top object and full path
    ("Asm" + "LC.PartC.Face3"), which native_joint_reference roots at LC."""

    def test_both_cards_observe_unresolved_picks(self):
        for path, observer in (("Gui/assembly_ui.py", 'addObserver(pick_state["observer"], 0)'),
                               ("Gui/commands_assembly_mates.py", 'addObserver(state["observer"], 0)')):
            self.assertIn(observer, (ROOT / path).read_text(encoding="utf-8"), path)


if __name__ == "__main__":
    unittest.main()
