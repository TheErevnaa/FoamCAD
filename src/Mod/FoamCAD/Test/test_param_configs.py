# SPDX-License-Identifier: LGPL-2.1-or-later
"""Part configurations (CR-06 / PM-5): values + suppression + properties per name.

Plain CPython on the fake document of `test_param`. The fake chamfer carries a
`Suppressed` flag and fails (State "Invalid") when the pad is shorter than its
size, which is how a configuration that cannot rebuild is produced.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.facade import LifecycleState, Quantity  # noqa: E402
from foamcad.param import configs  # noqa: E402
from foamcad.revision import persistence  # noqa: E402

from test_param import _Param  # noqa: E402


class _FakeChamfer:
    Name = "Chamfer"
    Shape = None

    def __init__(self):
        self.Suppressed = False
        self.Size = 1.0
        self.State = []
        self.PropertiesList = ["Suppressed", "Size"]

    def isDerivedFrom(self, _type):
        return False


class _Configured(_Param):
    def setUp(self):
        super().setUp()
        doc = self.document
        self.chamfer = _FakeChamfer()
        doc.Objects.append(self.chamfer)
        original = doc.getObject
        doc.getObject = lambda name: self.chamfer if name == "Chamfer" else original(name)
        pad = doc.pad

        def recompute():
            doc.recomputes += 1
            fits = self.chamfer.Suppressed or pad.Length >= 5.0
            self.chamfer.State = [] if fits else ["Invalid"]

        doc.recompute = recompute
        self.assertTrue(self.run_command("PARAM.REGISTER", name="Pad length",
                                         value=Quantity(10.0, "mm"),
                                         minimum=Quantity(1.0, "mm")).succeeded)
        self.assertTrue(self.run_command("PARAM.BIND.PROPERTY", parameter="pad_length",
                                         object="Pad", property="Length").succeeded)

    def ok(self, command_id, **params):
        result = self.run_command(command_id, **params)
        self.assertTrue(result.succeeded, f"{command_id}: {result.message}")
        return result

    def names(self):
        return configs.names(self.registry())

    def value(self, name):
        return configs.find(self.registry(), name)["values"]["pad_length"]

    def populate(self):
        self.ok("PARAM.CONFIG.ADD", name="M6", properties={"part_number": "B-006", "material": "steel"})
        self.ok("PARAM.CONFIG.ADD", name="M8", values={"pad_length": Quantity(20.0, "mm")},
                properties={"part_number": "B-008", "description": "M8 bolt", "material": "brass"},
                suppressed=["Chamfer"])
        self.ok("PARAM.CONFIG.ADD", name="M10", values={"pad_length": Quantity(30.0, "mm")},
                properties={"part_number": "B-010"})


class TestRegistration(_Configured):
    def test_four_operations_are_bound_and_in_the_matrix(self):
        for op in ("PARAM.CONFIG.ADD", "PARAM.CONFIG.UPDATE", "PARAM.CONFIG.DELETE",
                   "PARAM.CONFIG.ACTIVATE"):
            self.assertIn(op, self.bound)
        from foamcad.capability import CapabilityRegistry
        have = {c.operation_id for c in CapabilityRegistry.from_csv().family("parameters")}
        self.assertTrue({"PARAM.CONFIG.ADD", "PARAM.CONFIG.ACTIVATE"} <= have)


class TestConfigurations(_Configured):
    def test_first_configuration_is_the_model_as_it_stands_and_active(self):
        self.ok("PARAM.CONFIG.ADD", name="M6")
        self.assertEqual(self.registry().active_configuration, "M6")
        self.assertEqual(self.value("M6"), 10.0)

    def test_switching_applies_values_suppression_and_reports_properties(self):
        self.populate()
        result = self.ok("PARAM.CONFIG.ACTIVATE", name="M8")
        self.assertEqual(self.document.pad.Length, 20.0)
        self.assertTrue(self.chamfer.Suppressed)
        payload = self.artifact(result, "configuration_activated")
        self.assertEqual(payload["properties"]["part_number"], "B-008")
        self.assertEqual(payload["previous"], "M6")
        self.ok("PARAM.CONFIG.ACTIVATE", name="M10")
        self.assertEqual(self.document.pad.Length, 30.0)
        self.assertFalse(self.chamfer.Suppressed)  # M10 does not list it: deterministic
        self.ok("PARAM.CONFIG.ACTIVATE", name="M6")
        self.assertEqual(self.document.pad.Length, 10.0)
        self.assertEqual(self.registry().active_configuration, "M6")

    def test_switching_never_changes_another_configuration(self):
        self.populate()
        before = {r["name"]: (dict(r["values"]), list(r["suppressed"]), dict(r["properties"]))
                  for r in configs.rows(self.regions)}
        for name in ("M8", "M10", "M6", "M10"):
            self.ok("PARAM.CONFIG.ACTIVATE", name=name)
        after = {r["name"]: (dict(r["values"]), list(r["suppressed"]), dict(r["properties"]))
                 for r in configs.rows(self.regions)}
        self.assertEqual(before, after)

    def test_an_edit_belongs_to_the_active_configuration_only(self):
        self.populate()
        self.ok("PARAM.CONFIG.ACTIVATE", name="M8")
        self.ok("PARAM.SET", parameter="pad_length", value=Quantity(22.0, "mm"))
        self.assertEqual(self.value("M8"), 22.0)
        self.assertEqual((self.value("M6"), self.value("M10")), (10.0, 30.0))
        self.ok("PARAM.REGENERATE", values={"pad_length": Quantity(24.0, "mm")})
        self.assertEqual(self.value("M8"), 24.0)
        self.ok("PARAM.CONFIG.ACTIVATE", name="M6")
        self.ok("PARAM.CONFIG.ACTIVATE", name="M8")
        self.assertEqual(self.document.pad.Length, 24.0)

    def test_a_failing_configuration_is_refused_naming_the_feature(self):
        self.populate()
        self.ok("PARAM.CONFIG.ADD", name="Short", values={"pad_length": Quantity(3.0, "mm")})
        self.ok("PARAM.CONFIG.ACTIVATE", name="M8")
        result = self.run_command("PARAM.CONFIG.ACTIVATE", name="Short")
        self.assertFalse(result.succeeded)
        self.assertIn("Chamfer", result.message)
        self.assertIn("'M8' remains active", result.message)
        self.assertEqual(self.registry().active_configuration, "M8")
        self.assertEqual(self.registry().find_by_export_name("pad_length").value, 20.0)
        self.assertTrue(self.chamfer.Suppressed)  # M8's own state
        self.assertEqual(self.value("M8"), 20.0)

    def test_a_failing_configuration_that_suppresses_the_feature_is_fine(self):
        self.populate()
        self.ok("PARAM.CONFIG.ADD", name="Short", values={"pad_length": Quantity(3.0, "mm")},
                suppressed=["Chamfer"])
        self.ok("PARAM.CONFIG.ACTIVATE", name="Short")
        self.assertEqual(self.chamfer.State, [])

    def test_values_outside_the_range_are_refused_at_definition(self):
        result = self.run_command("PARAM.CONFIG.ADD", name="Bad",
                                  values={"pad_length": Quantity(0.5, "mm")})
        self.assertFalse(result.succeeded)
        self.assertIn("minimum", result.message)
        self.assertEqual(self.names(), [])

    def test_suppressing_something_that_cannot_be_suppressed_lists_the_candidates(self):
        result = self.run_command("PARAM.CONFIG.ADD", name="X", suppressed=["Pad"])
        self.assertFalse(result.succeeded)
        self.assertIn("Chamfer", result.message)
        self.assertEqual(self.names(), [])

    def test_unknown_property_key_and_duplicate_names_are_refused(self):
        self.ok("PARAM.CONFIG.ADD", name="A")
        self.assertFalse(self.run_command("PARAM.CONFIG.ADD", name="A").succeeded)
        self.assertFalse(self.run_command("PARAM.CONFIG.ADD", name="B", properties={"colour": "red"}).succeeded)

    def test_duplicate_rename_delete(self):
        self.populate()
        self.ok("PARAM.CONFIG.ADD", name="M8 copy", from_config="M8")
        copy = configs.find(self.registry(), "M8 copy")
        self.assertEqual((copy["values"], copy["suppressed"], copy["properties"]["part_number"]),
                         (configs.find(self.registry(), "M8")["values"], ["Chamfer"], "B-008"))
        self.ok("PARAM.CONFIG.UPDATE", name="M8 copy", new_name="M8L",
                values={"pad_length": Quantity(25.0, "mm")}, properties={"part_number": "B-008L"})
        self.assertEqual(self.value("M8L"), 25.0)
        self.assertEqual(self.value("M8"), 20.0)
        self.assertEqual(configs.find(self.registry(), "M8")["properties"]["part_number"], "B-008")
        refused = self.run_command("PARAM.CONFIG.DELETE", name="M6")  # active
        self.assertFalse(refused.succeeded)
        self.assertIn("active", refused.message)
        self.ok("PARAM.CONFIG.DELETE", name="M8L")
        self.assertEqual(self.names(), ["M6", "M8", "M10"])

    def test_editing_the_active_configuration_reapplies_it_or_changes_nothing(self):
        self.populate()
        self.ok("PARAM.CONFIG.UPDATE", name="M6", values={"pad_length": Quantity(12.0, "mm")})
        self.assertEqual(self.document.pad.Length, 12.0)
        result = self.run_command("PARAM.CONFIG.UPDATE", name="M6", values={"pad_length": Quantity(3.0, "mm")})
        self.assertFalse(result.succeeded)
        self.assertEqual(self.value("M6"), 12.0)

    def test_a_parameter_registered_later_reaches_every_configuration(self):
        self.populate()
        self.ok("PARAM.REGISTER", name="Chamfer size", value=Quantity(1.0, "mm"))
        for row in self.registry().configurations:
            self.assertEqual(row["values"]["chamfer_size"], 1.0)

    def test_unregistering_a_parameter_removes_it_from_the_configurations(self):
        self.populate()
        self.ok("PARAM.REGISTER", name="Chamfer size", value=Quantity(1.0, "mm"))
        self.ok("PARAM.UNREGISTER", parameter="chamfer_size")
        for row in self.registry().configurations:
            self.assertNotIn("chamfer_size", row["values"])

    def test_survive_save_and_reopen(self):
        self.populate()
        self.ok("PARAM.CONFIG.ACTIVATE", name="M10")
        again = persistence.decode(persistence.encode(self.regions))
        registry = getattr(again, "__foamcad_parameters__")
        self.assertEqual(registry.active_configuration, "M10")
        self.assertEqual([c["name"] for c in registry.configurations], ["M6", "M8", "M10"])
        m8 = configs.find(registry, "M8")
        self.assertEqual((m8["values"]["pad_length"], m8["suppressed"], m8["properties"]["material"]),
                         (20.0, ["Chamfer"], "brass"))

    def test_the_status_is_committed_for_a_good_switch(self):
        self.populate()
        self.assertIs(self.run_command("PARAM.CONFIG.ACTIVATE", name="M8").status, LifecycleState.COMMITTED)


if __name__ == "__main__":
    unittest.main()
