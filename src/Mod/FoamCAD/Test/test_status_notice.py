# SPDX-License-Identifier: LGPL-2.1-or-later
"""Recompute failures reach the status bar (TI-C-003) and refusals too (TI-B-011)."""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins exist while this module runs, not for every module discover runs after it
_STUBS = ModuleStubs({"FoamGui": types.ModuleType("FoamGui")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # statusbar is loaded inside the Gui package, so its relative imports resolve
    sys.path.insert(0, str(ROOT))


def _load_statusbar():
    fake = types.ModuleType("FoamApp")
    fake.Console = types.SimpleNamespace(
        PrintError=lambda *_: None, PrintWarning=lambda *_: None,
        PrintMessage=lambda *_: None, PrintLog=lambda *_: None)
    saved = sys.modules.get("FoamApp")
    sys.modules["FoamApp"] = fake
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("Gui._statusbar_under_test", ROOT / "Gui" / "statusbar.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        if saved is not None:
            sys.modules["FoamApp"] = saved
        else:
            sys.modules.pop("FoamApp", None)  # BUG-2453: the fake was left for every later module
    return module


class _Obj:
    def __init__(self, name, state, status=""):
        self.Name = self.Label = name
        self.State = state
        self._status = status

    def getStatusString(self):
        return self._status


class RecomputeNoticeTests(unittest.TestCase):
    def setUp(self):
        self.sb = _load_statusbar()
        self.notes = []
        self.sb.notify = lambda text, level="message": self.notes.append((level, text))

    def test_invalid_feature_is_shown_once(self):
        doc = types.SimpleNamespace(Name="D", Objects=[
            _Obj("Box", []), _Obj("Pull", ["Invalid"], "Face7 cannot be relinked")])
        observer = self.sb.RecomputeErrorObserver()
        observer.slotRecomputedDocument(doc)
        observer.slotRecomputedDocument(doc)
        self.assertEqual(self.notes, [("error", "Recompute failed — Pull: Face7 cannot be relinked")])

    def test_recurring_failure_is_shown_again(self):
        bad = _Obj("Pull", ["Invalid"], "boom")
        doc = types.SimpleNamespace(Name="D", Objects=[bad])
        observer = self.sb.RecomputeErrorObserver()
        observer.slotRecomputedDocument(doc)
        bad.State = []
        observer.slotRecomputedDocument(doc)
        bad.State = ["Invalid"]
        observer.slotRecomputedDocument(doc)
        self.assertEqual(len(self.notes), 2)

    def test_healthy_document_is_silent(self):
        doc = types.SimpleNamespace(Name="D", Objects=[_Obj("Box", ["Touched"])])
        self.sb.RecomputeErrorObserver().slotRecomputedDocument(doc)
        self.assertEqual(self.notes, [])


class LastNoticeTooltipTests(unittest.TestCase):
    """ISSUE-26: a long notice is elided in the prompt zone and the 8 s
    restore used to drop it; its full text stays in the prompt's tooltip."""

    def setUp(self):
        self.sb = _load_statusbar()
        sys.path.insert(0, str(ROOT / "Gui"))
        self.addCleanup(sys.path.remove, str(ROOT / "Gui"))

        class Label:
            def __init__(self):
                self.text = self.tip = ""

            def setStyleSheet(self, _):
                pass

            def setText(inner, value):  # noqa: N805 - mirrors PromptLabel
                inner.text = value
                inner.tip = self.sb.prompt_tooltip(value)

        class Timer:
            def __init__(self, *_):
                self.timeout = types.SimpleNamespace(connect=self._connect)

            def _connect(self, fn):
                self.fire = fn

            def setSingleShot(self, _):
                pass

            def start(self, _):
                pass

        self.label = Label()
        self.sb._BODY[0] = types.SimpleNamespace(_foamcad_prompt=self.label)
        self.sb._qt = lambda: (types.SimpleNamespace(QTimer=Timer), None, None)
        self.sb._notice_style = lambda level: ""

    def test_full_error_survives_the_restore(self):
        long = ("PREP.HEAL recompute of Healed would move geometry by 0.0141421 mm, "
                "which exceeds the declared_tolerance budget of 0.01 mm. " * 2).strip()
        self.sb.notify(long, "error")
        # PLAN-027 RW: the bar shows the error in the user's words (no operation id); the Report view keeps the raw text
        from Gui.result_text import plain_message  # noqa: PLC0415
        long = plain_message(long)
        self.assertFalse(long.startswith("PREP.HEAL"), long)
        self.assertEqual(self.label.text, long)
        self.assertEqual(self.label.tip, long)
        self.sb._NOTICE_TIMER[0].fire()  # the 8 s restore
        self.assertEqual(self.label.text, self.sb._TOOL_CONTEXT[1])
        self.assertIn(long, self.label.tip)
        self.assertIn("Report view", self.label.tip)

    def test_plain_messages_do_not_replace_the_last_error(self):
        self.sb.notify("Heal failed: boom", "error")
        self.sb.notify("Saved", "message")
        self.assertIn("Heal failed: boom", self.sb.prompt_tooltip("Ready"))

    def test_no_notice_means_a_plain_tooltip(self):
        self.assertEqual(self.sb.prompt_tooltip("Ready"), "Ready")


if __name__ == "__main__":
    unittest.main()
