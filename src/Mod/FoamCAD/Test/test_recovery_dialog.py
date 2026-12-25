# SPDX-License-Identifier: LGPL-2.1-or-later
"""Recovery dialog helpers and layout (Gui/recovery_dialog.py).

The helpers run with FoamCAD stubbed. The dialog itself is built on an
offscreen QApplication when PySide6 is importable; otherwise that class is
skipped and says so.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import os
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

_MODULE_DIR = Path(__file__).resolve().parents[1]
if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))

import Gui  # noqa: E402,F401 - package imported once, outside the patched modules

_OUT_OF_RANGE_NS = 10 ** 30  # far past datetime's year 9999


class _Params:
    def __init__(self):
        self.values = {}

    def GetUnsigned(self, name, default):
        return self.values.get(name, default)

    def SetUnsigned(self, name, value):
        if not 0 <= value <= 0xFFFFFFFF:
            raise OverflowError(value)
        self.values[name] = value


def _record(document="Wing", created_ns=1_700_000_000_000_000_000, source_path="", reason="timer"):
    return types.SimpleNamespace(
        document=document, created_ns=created_ns, source_path=source_path,
        reason=reason, size=2048, owner="", file="%d.foamcad" % created_ns,
    )


class _Base(unittest.TestCase):
    extra_modules: dict = {}

    def setUp(self):
        self.params = _Params()
        foamcad = types.ModuleType("FoamApp")
        foamcad.ParamGet = lambda _path: self.params
        modules = {"FoamApp": foamcad, "FoamGui": types.ModuleType("FoamGui")}
        modules.update(self.extra_modules)
        patch_modules(modules).start()
        self.addCleanup(patch.stopall)
        sys.modules.pop("Gui.recovery_dialog", None)
        self.dialog = importlib.import_module("Gui.recovery_dialog")


class TestRecoveryHelpers(_Base):
    def test_suggested_name_sits_beside_the_source_with_a_timestamp(self):
        record = _record(source_path=os.path.join("work", "wing.FCStd"))
        stamp = datetime.fromtimestamp(record.created_ns / 1e9).strftime("%Y%m%d-%H%M%S")
        self.assertEqual(
            self.dialog._suggested_name(record),
            os.path.join("work", f"wing-recovered-{stamp}.foamcad"),
        )

    def test_unsaved_document_is_named_after_the_document(self):
        name = self.dialog._suggested_name(_record(document="Duct"))
        self.assertTrue(Path(name).name.startswith("Duct-recovered-"), name)

    def test_unformattable_timestamp_still_yields_a_name(self):
        name = self.dialog._suggested_name(_record(created_ns=_OUT_OF_RANGE_NS))
        self.assertEqual(name, f"Wing-recovered-ns{_OUT_OF_RANGE_NS}.foamcad")

    def test_unformattable_timestamp_is_described_not_raised(self):
        self.assertEqual(
            self.dialog._format_created(_OUT_OF_RANGE_NS),
            f"unreadable timestamp ({_OUT_OF_RANGE_NS} ns)",
        )

    def test_watermark_round_trips_through_two_32_bit_parameters(self):
        self.assertEqual(self.dialog._watermark(), 0)
        value = (1_799_999_999 << 32) | 0xFFFFFFFF
        self.dialog._set_watermark(value)
        self.assertEqual(self.dialog._watermark(), value)
        self.dialog._set_watermark(1_700_000_000_000_000_000)
        self.assertEqual(self.dialog._watermark(), 1_700_000_000_000_000_000)

    def test_the_status_button_goes_when_nothing_waits(self):
        """M7 D-B027-11: after Restore Selected the status bar still read "Recovery available (1)"."""
        from unittest import mock

        button = mock.MagicMock()
        self.dialog._PROMPT[0] = button
        self.addCleanup(lambda: self.dialog._PROMPT.__setitem__(0, None))
        self.dialog.update_prompt(0)
        button.hide.assert_called_once_with()
        with patch.object(self.dialog, "_offer_recovery_button") as offer:
            self.dialog.update_prompt(2)
        offer.assert_called_once_with(2)
        source = Path(self.dialog.__file__).read_text(encoding="utf-8")
        self.assertIn("_record_recovered(self.store, record, restored)\n                _recount_prompt(self.store)",
                      source)


def _pyside_alias():
    """FoamCAD's `PySide` shim, reduced to the two submodules the dialog uses."""
    try:
        from PySide6 import QtCore, QtWidgets
    except Exception:  # noqa: BLE001 - no Qt in this interpreter
        return None
    alias = types.ModuleType("PySide")
    alias.QtCore, alias.QtWidgets = QtCore, QtWidgets
    return {"PySide": alias, "PySide.QtCore": QtCore, "PySide.QtWidgets": QtWidgets}


_PYSIDE = _pyside_alias()


@unittest.skipIf(_PYSIDE is None, "PySide6 is not importable in this interpreter")
class TestRecoveryDialogLayout(_Base):
    extra_modules = _PYSIDE or {}

    @classmethod
    def setUpClass(cls):
        from PySide6 import QtWidgets

        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):  # BUG-2452: only while it is created
                cls.app = QtWidgets.QApplication([])

    def _build(self, records, errors=()):
        catalog = types.SimpleNamespace(records=tuple(records), errors=tuple(errors))
        widget = self.dialog._dialog_class()(object(), catalog)
        self.addCleanup(widget.deleteLater)
        return widget

    def test_candidates_are_grouped_by_source_with_the_newest_on_top(self):
        records = (
            _record("Wing", 1_000_000_000_000_000_000, "wing.FCStd"),
            _record("Wing", 3_000_000_000_000_000_000, "wing.FCStd"),
            _record("Duct", 2_000_000_000_000_000_000, ""),
        )
        widget = self._build(records)
        tree = widget.findChild(type(widget.table), "FoamCADRecoveryCandidates")
        self.assertIs(tree, widget.table)
        self.assertEqual(widget.objectName(), "FoamCADRecoveryDialog")
        self.assertEqual(tree.topLevelItemCount(), 2)
        newest = tree.topLevelItem(0)
        self.assertEqual(newest.text(0), "Wing")
        self.assertEqual(newest.childCount(), 1)
        self.assertIs(widget._record(), records[1])
        self.assertEqual(tree.topLevelItem(1).text(3), "Unsaved document")
        self.assertEqual(newest.text(4), "2.0 KiB")

    def test_damaged_entries_are_reported_in_the_dialog(self):
        from PySide6 import QtWidgets

        widget = self._build((_record(),), errors=("bad json", "digest mismatch"))
        warning = widget.findChild(QtWidgets.QLabel, "FoamCADRecoveryWarning")
        self.assertIsNotNone(warning)
        self.assertIn("2 damaged recovery entries were ignored", warning.text())

    def test_no_warning_without_damaged_entries(self):
        from PySide6 import QtWidgets

        widget = self._build((_record(),))
        self.assertIsNone(widget.findChild(QtWidgets.QLabel, "FoamCADRecoveryWarning"))

    def test_close_button_reads_later(self):
        from PySide6 import QtWidgets

        widget = self._build((_record(),))
        texts = {button.text() for button in widget.findChildren(QtWidgets.QPushButton)}
        self.assertIn("Later", texts)
        self.assertIn("Restore Selected…", texts)

    def test_unformattable_checkpoint_is_still_listed(self):
        widget = self._build((_record(created_ns=_OUT_OF_RANGE_NS),))
        self.assertEqual(widget.table.topLevelItemCount(), 1)
        self.assertIn("unreadable timestamp", widget.table.topLevelItem(0).text(1))


class TestDeferredNativeEntries(_Base):
    """BUG-3611: native Document Recovery entries kept with "Later" feed the "Recovery available" button."""

    def _entry(self, cache, name, xml):
        path = Path(cache) / name
        path.mkdir()
        if xml is not None:
            (path / "fc_recovery_file.xml").write_text(
                "<?xml version='1.0' encoding='utf-8'?>\n<AutoRecovery SchemaVersion=\"1\">\n" + xml
                + "</AutoRecovery>\n", "utf-8")
        return str(path)

    def test_only_deferred_listable_entries_count(self):
        import tempfile
        with tempfile.TemporaryDirectory() as cache:
            later = self._entry(cache, "FoamCAD_Doc_a_e3806d_472903",
                                "<Status>Created</Status><Label>BP5-2-drone</Label><Deferred>1</Deferred>")
            corrupted = self._entry(cache, "FoamCAD_Doc_b_e3806d_472903",
                                    "<Status>Corrupted</Status><Deferred>1</Deferred>")
            self._entry(cache, "FoamCAD_Doc_c_e3806d_51", "<Status>Created</Status>")  # new crash: dialog, not button
            self._entry(cache, "FoamCAD_Doc_d_e3806d_52", "<Status>Deprecated</Status><Deferred>1</Deferred>")
            self._entry(cache, "FoamCAD_Doc_e_e3806d_53", "<Status>Failure</Status><Deferred>1</Deferred>")
            self._entry(cache, "FoamCAD_Doc_f_da39a3_54", None)  # empty transient folder
            bad = Path(self._entry(cache, "FoamCAD_Doc_g_e3806d_55", "")) / "fc_recovery_file.xml"
            bad.write_text("<AutoRecovery><Deferred>1", "utf-8")  # truncated
            self._entry(cache, "Other_Doc_h_e3806d_56", "<Status>Created</Status><Deferred>1</Deferred>")
            self.assertEqual(self.dialog.deferred_native_entries(cache, "FoamCAD"), sorted([later, corrupted]))

    def test_missing_cache_counts_nothing(self):
        self.assertEqual(self.dialog.deferred_native_entries(os.path.join("no", "such", "cache"), "FoamCAD"), [])

    def test_button_count_includes_deferred_native_entries(self):
        source = (_MODULE_DIR / "Gui" / "recovery_dialog.py").read_text(encoding="utf-8")
        self.assertIn("_offer_recovery_button(len(catalog.records) + native)", source)
        self.assertIn('FoamGui.runCommand("Std_DocumentRecovery")', source)
        self.assertIn("button.clicked.connect(_review_requested)", source)



class TestStartupOffersOnlyTheButton(_Base):
    """BUG-4653 (owner 2026-12-09): FoamCAD opens on its start screen; checkpoints wait behind the status button and
    File > Settings > Document Recovery."""

    def _show(self, records, automatic, native=0):
        d = self.dialog
        catalog = types.SimpleNamespace(records=tuple(records), errors=())
        with patch.object(d, "_ensure_activity_tracker"), patch.object(d, "_store"),                 patch.object(d, "_native_deferred_count", return_value=native),                 patch.object(d, "_offer_recovery_button") as offer,                 patch.object(d, "_tell_nothing_waiting") as told,                 patch.object(d, "_dialog_class") as dialog_class:
            result = d.show_pending_recovery(catalog, automatic=automatic)
        return result, offer, told, dialog_class

    def test_startup_with_checkpoints_builds_no_dialog(self):
        result, offer, told, dialog_class = self._show(["a", "b"], automatic=True, native=1)
        self.assertIsNone(result)
        offer.assert_called_once_with(3)
        dialog_class.assert_not_called()
        told.assert_not_called()

    def test_startup_with_nothing_is_silent(self):
        _result, offer, told, dialog_class = self._show([], automatic=True)
        offer.assert_not_called()
        told.assert_not_called()
        dialog_class.assert_not_called()

    def test_a_request_with_nothing_waiting_says_so(self):
        _result, offer, told, dialog_class = self._show([], automatic=False)
        told.assert_called_once_with()
        dialog_class.assert_not_called()

    def test_the_ribbon_has_the_review(self):
        from Gui.ribbon_spec import TAB_BY_LABEL
        settings = next(g for g in TAB_BY_LABEL["File"].groups if g.label == "Settings")
        self.assertIn(("Document Recovery", "FoamCAD_DocumentRecovery"),
                      [(b.label, b.action) for b in settings.buttons])


if __name__ == "__main__":
    unittest.main()
