"""D2 (BUG-3756/3757): an exact preview that takes long is listed in the job bar with a working Cancel, and the card
that waited for it says so instead of staying on "calculating"."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import patch_modules  # noqa: E402
import test_sched_preview as sched  # noqa: E402
from Gui import preview as P  # noqa: E402
from foamcad.sched import scheduler as scheduler_mod  # noqa: E402


class LongPreviews(unittest.TestCase):
    def test_only_an_unanswered_preview_past_the_limit_is_listed(self):
        executor = sched._Executor()
        s = scheduler_mod.Scheduler(sched._Facade(), executor)
        seen = []
        receipt = s.submit_preview(sched._command(), then=lambda *a: seen.append(a))
        self.assertEqual(s.long_previews(3.0), [])
        receipt.submitted -= 5.0
        self.assertEqual([r for r, _t in s.long_previews(3.0)], [receipt])
        self.assertEqual(s.jobs(), [])          # still not a job: Paste and idle checks do not wait for it
        receipt.cancel()
        self.assertEqual(s.long_previews(3.0), [])
        self.assertEqual(seen, [(None, None)])


def _job_host():
    qt = types.ModuleType("PySide6")
    qt.QtCore, qt.QtWidgets = MagicMock(), MagicMock()
    package = types.ModuleType("_p27_gui")
    package.__path__ = [str(ROOT / "Gui")]
    i18n = types.ModuleType("_p27_gui.i18n")
    i18n.tr = lambda text, *a, **k: text
    stubs = {"FoamApp": MagicMock(), "FoamGui": MagicMock(), "PySide6": qt, "PySide6.QtCore": qt.QtCore,
             "PySide6.QtWidgets": qt.QtWidgets, "_p27_gui": package, "_p27_gui.i18n": i18n}
    with patch_modules(stubs):
        spec = importlib.util.spec_from_file_location("_p27_gui.job_host", ROOT / "Gui" / "job_host.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class JobBar(unittest.TestCase):
    def test_bar_lists_the_preview_with_seconds_and_cancels_it(self):
        host = _job_host().JobHost()
        host.bar, host.label, host.list, host.cancel_button = (MagicMock() for _ in range(4))
        receipt = types.SimpleNamespace(command_id="DIRECT.OFFSET.FACE", state="running", elapsed=42.7,
                                        cancel=MagicMock())
        task = types.SimpleNamespace(kind="preview", extra={})
        entry = types.SimpleNamespace(doc_name="Doc")
        host.jobs, host.previews = (lambda: []), (lambda: [(entry, receipt, task)])
        host._tick()
        host.bar.setVisible.assert_called_with(True)
        host.label.setText.assert_called_with("1 running, 0 queued  42 s")
        host.list.addItem.assert_called_with("Face preview  running")
        host._cancel_first()
        receipt.cancel.assert_called_once_with()

    def test_bar_goes_when_nothing_runs(self):
        host = _job_host().JobHost()
        host.bar, host.label, host.list, host.cancel_button = (MagicMock() for _ in range(4))
        host.jobs = host.previews = lambda: []
        host._tick()
        host.bar.setVisible.assert_called_with(False)


class MayClose(unittest.TestCase):
    """PLAN-038 F-17-2: closing asks about a command of the document, not about the repair ahead of an edit."""

    def close(self, *commands, answer=None):
        module = _job_host()
        receipts = [types.SimpleNamespace(command_id=name, cancel=MagicMock()) for name in commands]
        module.in_flight = lambda _name: receipts
        module.host = MagicMock()
        box = module.QtWidgets.QMessageBox.return_value
        buttons = {"Wait": object(), "Close and Drop": object()}
        box.addButton.side_effect = lambda text, _role: buttons[text]
        box.clickedButton.return_value = buttons.get(answer)
        out = module.may_close("Doc"), box.exec.called, module.host.return_value.drop_on_close.called
        self.assertFalse(any(r.cancel.called for r in receipts))    # they end with the document, not before
        return out

    def test_nothing_or_only_the_repair_asks_nothing(self):
        self.assertEqual(self.close(), (True, False, False))
        self.assertEqual(self.close("FOAMCAD.REPAIR.WARM"), (True, False, False))

    def test_wait_keeps_the_document_and_its_command(self):
        self.assertEqual(self.close("CAD.CUT", "FOAMCAD.REPAIR.WARM", answer="Wait"), (False, True, False))

    def test_close_and_drop_leaves_the_commands_to_the_close(self):
        self.assertEqual(self.close("CAD.CUT", "CAD.PAD", answer="Close and Drop"), (True, True, True))


class CancelledCard(unittest.TestCase):
    def setUp(self):
        self.jobs, self.done = [], []

        def submit(document, facade, command_id, params, then):
            self.jobs.append(then)
            return MagicMock()
        self.lane = P.PreviewLane(types.SimpleNamespace(submit_preview=submit), lambda *a: None)

    def test_the_card_hears_that_its_preview_was_cancelled(self):
        self.lane.request("doc", None, "OP", {}, self.done.append)
        self.jobs[0](None, None)
        self.assertEqual(len(self.done), 1)
        self.assertEqual(self.done[0].status.value, "PLANNED")   # Done may still apply the values
        self.assertIn("cancelled", self.done[0].message)

    def test_esc_stays_silent(self):
        self.lane.request("doc", None, "OP", {}, self.done.append)
        self.lane.supersede()
        self.jobs[0](None, None)
        self.assertEqual(self.done, [])


if __name__ == "__main__":
    unittest.main()
