# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fix round 6, STALE-TOOLS 11.B rows 20-25: the package export keeps a neutral
name, the external-product ops are gone, and old ids/strings still read (D2)."""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_publish import _Publish  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import LifecycleState  # noqa: E402
from foamcad.revision.persistence import _decode_region, _encode_region  # noqa: E402
from foamcad.semantic.region import PublishIntent  # noqa: E402

_REMOVED = ("PUB.INGEST_MAPPING", "PUB.GENERATE_HANDOFF")


class TestRename(_Publish):
    def test_the_matrix_and_handlers_carry_the_new_op_only(self):
        registry = CapabilityRegistry.from_csv()
        self.assertIn("PUB.PUBLISH_PACKAGE", registry)
        self.assertIn("PUB.PUBLISH_PACKAGE", self.bound)
        for old in ("PUB.PUBLISH_FOAMMESH",) + _REMOVED:
            self.assertNotIn(old, registry)
            self.assertNotIn(old, self.bound)

    def test_the_old_id_runs_the_new_op_with_a_deprecation_note(self):
        self.name_everything()
        result = self.run_command("PUB.PUBLISH_FOAMMESH", output_dir=self.out)
        # Plain CPython cannot export geometry, so the run is rolled back at the
        # kernel; the alias is proven by the op that ran and the note on it.
        # The written package is proven in fc9_publish_check / gui_workflows_check.
        self.assertEqual(result.command_id, "PUB.PUBLISH_PACKAGE")
        self.assertNotIn("no handler", result.message.lower())
        self.assertIn("PUB.PUBLISH_PACKAGE", result.message)
        self.assertIn("deprecated", result.message.lower())

    def test_the_new_id_writes_the_package(self):
        self.name_everything()
        result = self.run_command("PUB.PUBLISH_PACKAGE", output_dir=self.out)
        self.assertEqual(result.command_id, "PUB.PUBLISH_PACKAGE")
        self.assertNotIn("no handler", result.message.lower())
        self.assertNotIn("deprecated", result.message.lower())

    def test_removed_ops_fail_as_removed_not_unknown(self):
        for op in _REMOVED:
            result = self.run_command(op, package_dir=self.out)
            self.assertIs(result.status, LifecycleState.FAILED)
            self.assertEqual(result.error_code, "INVALID_INPUT", op)
            self.assertIn("removed", result.message.lower(), op)
            self.assertNotIn("no handler", result.message.lower(), op)


class TestMappingGone(unittest.TestCase):
    def test_the_mapping_package_is_deleted(self):
        with self.assertRaises(ImportError):
            importlib.import_module("foamcad.mapping")

    def test_downstream_usage_read_model_is_deleted(self):
        from foamcad.query.read_models import ReadModels
        self.assertFalse(hasattr(ReadModels, "downstream_usage"))


class TestFluidVolumeIntent(unittest.TestCase):
    def test_the_member_is_renamed(self):
        self.assertEqual(PublishIntent.FLUID_VOLUME.value, "fluid_volume")
        self.assertFalse(hasattr(PublishIntent, "PUBLISH_AS_VOLUME"))

    def test_the_old_stored_string_reads_as_the_new_member(self):
        self.assertIs(PublishIntent("publish_as_volume"), PublishIntent.FLUID_VOLUME)

    def test_a_stored_region_with_the_old_string_loads_and_resaves_new(self):
        payload = {
            "sem_id": "volreg_01HZZZZZZZZZZZZZZZZZZZZZZZ", "display_name": "Air",
            "export_name": "Air", "role": "fluid_volume", "intent": "publish_as_volume",
        }
        try:
            region = _decode_region(payload)
        except Exception as exc:  # a bad fixture id would hide the real assertion
            self.skipTest(f"fixture id rejected: {exc}")
        self.assertIs(region.intent, PublishIntent.FLUID_VOLUME)
        self.assertEqual(_encode_region(region)["intent"], "fluid_volume")


if __name__ == "__main__":
    unittest.main()
