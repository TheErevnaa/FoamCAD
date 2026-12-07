# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X20 rows (plain CPython; each test fails on the b4c0b3de75 + W7-X17 baseline).

- BUG-3494: Update Context References' form lives while the reference card's sketch is in edit, so Done commits
  CAD.CONTEXT.UPDATE (it closed at once and Done did nothing);
- BUG-3495: Save configuration refuses a declined overwrite and "Only the selected components" with nothing
  selected beside the field (both returned None, read as "no active document");
- BUG-3496: a ShapeString Size / Hatch Scale of 0 set on the object is put back with a reason, and the property
  editor's own transaction is the one rolled back.
"""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import ModuleStubs, patch_modules  # noqa: E402


def _foam(name):
    module = types.ModuleType(name)
    module.ActiveDocument = None
    module.Console = types.SimpleNamespace(PrintMessage=lambda *a, **k: None, PrintWarning=lambda *a, **k: None,
                                           PrintError=lambda *a, **k: None, PrintLog=lambda *a, **k: None)
    module.Version = lambda: ("1", "0", "0")
    module.getMainWindow = lambda: None
    module.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda *a: [])
    return module


_STUBS = ModuleStubs({"FoamApp": _foam("FoamApp"), "FoamGui": _foam("FoamGui")})
with _STUBS:
    from Gui import commands_drafting
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class UpdateFormTests(unittest.TestCase):
    """BUG-3494 (T577): with the card's sketch in edit the Update form closed at once; Done did nothing."""

    def test_the_form_lives_while_a_sketch_is_in_edit(self):
        source = (_MODULE / "Gui" / "context_edit.py").read_text(encoding="utf-8")
        form = source[source.index("def update_form"):source.index("def set_mode")]
        self.assertIn("allow_edit=_sketch_in_edit()", form)
        self.assertIn("getInEdit() is not None", form)

    def test_done_still_goes_through_the_facade(self):
        source = (_MODULE / "Gui" / "context_edit.py").read_text(encoding="utf-8")
        form = source[source.index("def update_form"):source.index("def set_mode")]
        self.assertIn("update_links(**update_params(values))", form)
        self.assertIn('_run("CAD.CONTEXT.UPDATE"', source)


class SaveRefusalTests(unittest.TestCase):
    """BUG-3495: two more Save configuration paths returned None ("no active document")."""

    def _config(self):
        status = types.ModuleType("Gui.statusbar")
        status.user_error = status.user_message = status.user_warning = lambda *_a: None
        with patch_modules({"Gui.statusbar": status}):
            return importlib.import_module("Gui.commands_assembly_config")

    def tearDown(self):
        sys.modules.pop("Gui.commands_assembly_config", None)

    def test_only_selected_with_nothing_selected_is_refused_beside_record_as_shown(self):
        config = self._config()
        field, why = config.save_refusal("New", ["Cfg1"], True, [], lambda _n: True)
        self.assertEqual(field, "visible")
        self.assertIn("nothing was selected", why)

    def test_a_declined_overwrite_is_refused_beside_the_name(self):
        config = self._config()
        field, why = config.save_refusal("Cfg1", ["Cfg1"], False, [], lambda _n: False)
        self.assertEqual(field, "name")
        self.assertIn("'Cfg1' already exists and was not replaced", why)

    def test_a_new_name_or_an_accepted_overwrite_passes_and_asks_only_when_needed(self):
        config = self._config()
        asked = []
        self.assertIsNone(config.save_refusal("New", ["Cfg1"], True, ["Occ"], asked.append))
        self.assertEqual(asked, [])
        self.assertIsNone(config.save_refusal("Cfg1", ["Cfg1"], False, [], lambda n: asked.append(n) or True))
        self.assertEqual(asked, ["Cfg1"])

    def test_store_raises_the_refusal_instead_of_returning_none(self):
        source = (_MODULE / "Gui" / "commands_assembly_config.py").read_text(encoding="utf-8")
        store = source[source.index("def store(answer)"):source.index("answer = _ask_save(")]
        self.assertIn("raise FieldError(*problem)", store)
        self.assertNotIn("assembly_ui.warn", store)


class KeptSizeTests(unittest.TestCase):
    """BUG-3496: a 0 Size / Scale set later in the property editor recomputed a null shape."""

    def test_zero_or_less_is_refused_and_the_last_value_named(self):
        for value in (0, 0.0, -1, types.SimpleNamespace(Value=0.0)):
            why = commands_drafting.kept_problem("Size", value, types.SimpleNamespace(Value=5.0))
            self.assertIn("Size must be greater than 0", why)
            self.assertIn("5 was kept", why)

    def test_a_positive_value_or_nothing_valid_to_restore_passes(self):
        self.assertIsNone(commands_drafting.kept_problem("Scale", 7, 5))
        self.assertIsNone(commands_drafting.kept_problem("Scale", 0, None))
        self.assertIsNone(commands_drafting.kept_problem("Scale", 0, 0))

    def test_the_guarded_properties(self):
        def obj(kind):
            return types.SimpleNamespace(Proxy=types.SimpleNamespace(Type=kind))
        self.assertEqual(commands_drafting.sized_property(obj("ShapeString"), "Size"), ("ShapeString", "Size"))
        self.assertEqual(commands_drafting.sized_property(obj("Hatch"), "Scale"), ("Hatch", "Scale"))
        self.assertIsNone(commands_drafting.sized_property(obj("Hatch"), "Size"))
        self.assertIsNone(commands_drafting.sized_property(obj("Wire"), "Scale"))
        self.assertIsNone(commands_drafting.sized_property(types.SimpleNamespace(), "Size"))

    def test_only_the_property_editors_own_edit_is_rolled_back(self):
        self.assertTrue(commands_drafting.editor_transaction("Edit ShapeString.Size", "ShapeString", "Size"))
        self.assertTrue(commands_drafting.editor_transaction("Bearbeiten Hatch.Scale", "Hatch", "Scale"))
        self.assertFalse(commands_drafting.editor_transaction("Edit Hatch001.Scale", "Hatch", "Scale"))
        self.assertFalse(commands_drafting.editor_transaction("Macro", "Hatch", "Scale"))
        self.assertFalse(commands_drafting.editor_transaction(None, "Hatch", "Scale"))

    def _observer(self, active):
        foam = sys.modules["FoamApp"]
        calls = {"observers": [], "closed": []}
        foam.addDocumentObserver = calls["observers"].append
        foam.getActiveTransaction = lambda: active
        foam.closeActiveTransaction = lambda abort=False: calls["closed"].append(abort)
        status = types.ModuleType("Gui.statusbar")
        said = calls["said"] = []
        status.user_error = said.append
        del commands_drafting._KEPT_OBSERVER[:]
        with patch_modules({"Gui.statusbar": status}):
            self.assertTrue(commands_drafting.refuse_zero_properties())
        return calls["observers"][0], calls

    def _hatch(self, **flags):
        document = types.SimpleNamespace(Name="Doc", Restoring=False, Transacting=False, ApplyingChangeSet=False)
        for key, value in flags.items():
            setattr(document, key, value)
        return types.SimpleNamespace(Name="Hatch", Label="Hatch", Document=document, Scale=5.0,
                                     Proxy=types.SimpleNamespace(Type="Hatch"))

    def tearDown(self):
        del commands_drafting._KEPT_OBSERVER[:]

    def test_a_zero_edit_is_refused_the_editor_step_rolled_back_and_the_value_put_back(self):
        observer, calls = self._observer(("Edit Hatch.Scale", 7))
        hatch = self._hatch()
        observer.slotBeforeChangeObject(hatch, "Scale")
        hatch.Scale = 0.0
        observer.slotChangedObject(hatch, "Scale")
        self.assertEqual(calls["closed"], [True])
        self.assertEqual(hatch.Scale, 5.0)
        self.assertIn("Scale must be greater than 0", calls["said"][0])

    def test_a_replayed_change_set_undo_or_load_is_left_alone(self):
        for flag in ("ApplyingChangeSet", "Transacting", "Restoring"):
            observer, calls = self._observer(("Edit Hatch.Scale", 7))
            hatch = self._hatch(**{flag: True})
            observer.slotBeforeChangeObject(hatch, "Scale")
            hatch.Scale = 0.0
            observer.slotChangedObject(hatch, "Scale")
            self.assertEqual((hatch.Scale, calls["closed"], calls["said"]), (0.0, [], []), flag)

    def test_installed_with_the_panel_guard(self):
        source = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("refuse_zero_properties()  # BUG-3496", source)
        self.assertIn("FoamApp.addDocumentObserver(observer)", source)


if __name__ == "__main__":
    unittest.main()
