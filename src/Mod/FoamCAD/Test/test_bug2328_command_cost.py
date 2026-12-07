# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2328: per-command bookkeeping that grew with the document.

The rollback snapshot of the region table (which carries the parameter registry) is a structural copy, not deepcopy,
and the undo record's origin is encoded only when the record would change. Results stay the same: a dry run
and a failed command still put the table back.
"""
from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.facade import dispatch  # noqa: E402
from foamcad.facade.envelope import ExecutionMode  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.param.registry import registry_of  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph, persistence  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from test_region_durability import FakeDocument  # noqa: E402


class CommandCost(unittest.TestCase):
    def setUp(self):
        self.regions, self.graph, self.keys = RegionTable(), RevisionGraph(root_actor="user"), 0
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=FakeDocument())
        register_naming(self.facade)
        register_param(self.facade)

    def run_command(self, command_id, mode=ExecutionMode.EXECUTE, **params):
        self.keys += 1
        return self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                           expected_revision=self.graph.head, idempotency_key=f"b2328-{self.keys}",
                                           params=params, mode=mode))

    def register(self, name, value=10.0):
        result = self.run_command("PARAM.REGISTER", name=name, value=Quantity(value, "mm"))
        self.assertTrue(result.succeeded, result.message)

    def names(self):
        registry = registry_of(self.regions)
        return sorted(p.export_name for p in registry) if registry is not None else []

    def test_no_deep_copy_of_the_region_table_per_command(self):
        # The verification switch compares the snapshot with deepcopy on purpose; this test measures the plain path.
        with mock.patch.dict("os.environ", {"FOAMCAD_VERIFY_INCREMENTAL": "0"}),                 mock.patch.object(dispatch, "deepcopy", side_effect=AssertionError("deepcopy per command")):
            for i in range(3):
                self.register(f"p{i}")
        self.assertEqual(self.names(), ["p0", "p1", "p2"])

    def test_names_unchanged_encode_once(self):
        self.register("p0")
        record = persistence.read_undo_record(self.facade.document)
        self.assertIsNotNone(record)
        calls = []
        real = persistence.head_state

        def counted(*a, **k):
            calls.append(a[1])
            return real(*a, **k)
        with mock.patch.object(persistence, "head_state", side_effect=counted):
            # PLAN-024 BUG-2823: SEM.VALIDATE is a read now (no revision, no record); a same-value set still commits
            result = self.run_command("PARAM.SET", parameter="p0", value=Quantity(10.0, "mm"))
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(len(calls), 1, "the origin is encoded only when the record would change")
        self.assertEqual(persistence.read_undo_record(self.facade.document), record)

    def test_a_changed_name_is_still_recorded(self):
        self.register("p0")
        before = persistence.read_undo_record(self.facade.document)
        self.register("p1")
        after = persistence.read_undo_record(self.facade.document)
        self.assertNotEqual(before, after)
        self.assertIn("p1", after)

    def test_a_dry_run_and_a_failed_command_put_the_table_back(self):
        self.register("p0")
        result = self.run_command("PARAM.REGISTER", mode=ExecutionMode.DRY_RUN, name="p1",
                                  value=Quantity(1.0, "mm"))
        self.assertIn("dry run", result.message)
        self.assertEqual(self.names(), ["p0"])
        failed = self.run_command("PARAM.REGISTER", name="p0", value=Quantity(2.0, "mm"))  # duplicate name: refused
        self.assertFalse(failed.succeeded)
        self.assertEqual(self.names(), ["p0"])
        self.assertEqual([p.value for p in registry_of(self.regions)], [10.0])


class SnapshotObserverImport(unittest.TestCase):
    """BUG-2328: `watch_snapshot_close` runs on every command; a missing FoamApp is looked up once, not each time."""

    def setUp(self):
        from foamcad.cad import datum_analysis
        self.module = datum_analysis
        saved = (list(datum_analysis._SNAPSHOT_OBSERVER), list(datum_analysis._NO_FOAMAPP))
        datum_analysis._SNAPSHOT_OBSERVER.clear()
        datum_analysis._NO_FOAMAPP.clear()

        def restore():
            datum_analysis._SNAPSHOT_OBSERVER[:] = saved[0]
            datum_analysis._NO_FOAMAPP[:] = saved[1]
        self.addCleanup(restore)

    def test_a_missing_foamapp_is_imported_once(self):
        attempts, real = [], __import__

        def spy(name, *args, **kwargs):
            if name == "FoamApp":
                attempts.append(name)
                raise ImportError(name)
            return real(name, *args, **kwargs)
        with patch_modules({"FoamApp": None}), mock.patch("builtins.__import__", spy):
            for _ in range(5):
                self.module.watch_snapshot_close()
        self.assertEqual(attempts, ["FoamApp"])
        self.assertEqual(self.module._SNAPSHOT_OBSERVER, [])

    def test_with_foamapp_the_observer_is_added_once(self):
        added = []
        fake = type(sys)("FoamApp")
        fake.addDocumentObserver = added.append
        with patch_modules({"FoamApp": fake}):
            for _ in range(3):
                self.module.watch_snapshot_close()
        self.assertEqual(len(added), 1)
        self.assertIs(added[0], self.module._SNAPSHOT_OBSERVER[0])


if __name__ == "__main__":
    unittest.main()
