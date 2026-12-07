# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python contracts for Volume Extract's cap-identity handoff."""

from __future__ import annotations

import inspect
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


_stub("FoamApp").ActiveDocument = None
_stub("FoamGui")

with _STUBS:
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _cap_result(*, complete=True, signature=True, needs_review=True):
    cap = {
        "object": "Capped",
        "subelement": "Face2",
        "member": "Doc#Capped.Face2",
        "signature": {"content_hash": "plane|600|10,15,40|-"} if signature else {},
    }
    artifact = SimpleNamespace(
        kind="opening_caps",
        payload={
            "schema": "foamcad.opening-caps.v1",
            "target": "Capped",
            "expected_count": 1,
            "resolved_count": 1 if complete else 0,
            "complete": complete,
            "caps": [cap] if complete else [],
            "unresolved": [] if complete else [{"reason": "no exact result-face match"}],
        },
    )
    return SimpleNamespace(
        succeeded=False,
        needs_review=needs_review,
        artifacts=[artifact],
    )


class TestCapArtifactConsumer(unittest.TestCase):
    def test_consumes_backend_member_and_never_derives_an_index(self):
        target, members = commands._opening_caps_from_artifact(_cap_result())
        self.assertEqual(target, "Capped")
        self.assertEqual(members, ("Doc#Capped.Face2",))

        source = inspect.getsource(commands.ExtractInternal.Activated)
        self.assertNotIn("Shape.Faces", source)
        self.assertNotIn("original_faces", source)
        self.assertIn("CFD.EXTRACT_PREPARED", source)

    def test_refuses_unresolved_backend_identity(self):
        with self.assertRaisesRegex(RuntimeError, "stable identity"):
            commands._opening_caps_from_artifact(_cap_result(complete=False))

    def test_refuses_a_face_token_without_stable_signature(self):
        with self.assertRaisesRegex(RuntimeError, "incomplete cap identity"):
            commands._opening_caps_from_artifact(_cap_result(signature=False))

    def test_review_required_means_the_geometry_was_applied(self):
        self.assertTrue(commands._result_was_applied(_cap_result()))
        self.assertFalse(
            commands._result_was_applied(
                SimpleNamespace(succeeded=False, needs_review=False)
            )
        )


class TestVolumeExtractComposition(unittest.TestCase):
    def _callbacks(self):
        command = commands.ExtractInternal()
        command._selected = lambda: [SimpleNamespace(Name="Wall")]
        no_picks = SimpleNamespace(Selection=SimpleNamespace(getSelectionEx=lambda: []))
        with patch("Gui.options_host.show_options") as show, \
                patch.object(commands, "FoamGui", no_picks):
            command.Activated()
        args, kwargs = show.call_args
        return args[3], kwargs["preview"]

    def test_apply_is_one_governed_command(self):
        apply, _preview = self._callbacks()
        expected = object()
        with patch.object(commands, "invoke", return_value=expected) as invoke:
            result = apply(
                {"cap_openings": True, "name_caps": True, "classify_fluid": True}
            )
        self.assertIs(result, expected)
        invoke.assert_called_once_with("CFD.EXTRACT_PREPARED", walls=["Wall"],
                                       cap_openings=True, name_caps=True)

    def test_composed_preview_runs_full_command(self):
        _apply, preview = self._callbacks()
        with patch.object(commands, "preview") as facade_preview:
            preview({"cap_openings": True, "name_caps": True, "classify_fluid": True})
        facade_preview.assert_called_once_with("CFD.EXTRACT_PREPARED", walls=["Wall"],
                                               cap_openings=True, name_caps=True)

    def test_direct_extraction_preview_remains_a_real_dry_run(self):
        _apply, preview = self._callbacks()
        expected = object()
        with patch.object(commands, "preview", return_value=expected) as facade_preview:
            result = preview(
                {"cap_openings": False, "name_caps": False, "classify_fluid": True}
            )
        self.assertIs(result, expected)
        facade_preview.assert_called_once_with("CFD.EXTRACT_PREPARED", walls=["Wall"],
                                               cap_openings=False, name_caps=False)

    def test_name_caps_without_cap_construction_is_refused(self):
        apply, _preview = self._callbacks()
        with patch.object(commands, "invoke") as invoke:
            with self.assertRaisesRegex(RuntimeError, "requires Cap openings"):
                apply(
                    {"cap_openings": False, "name_caps": True, "classify_fluid": True}
                )
        invoke.assert_not_called()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
