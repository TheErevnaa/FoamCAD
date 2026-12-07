# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1483: preview_metrics clones only the provider's scope, and falls back to the whole model on failure."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins exist while this module runs, not for every module discover runs after it
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove



class _Result:
    def __init__(self, ok):
        self.succeeded, self.needs_review = ok, False
        self.created = self.modified = ()


class MetricsScope(unittest.TestCase):
    def setUp(self):
        from foamcad.facade import preview
        self.preview = preview
        self.calls = []
        self.outcomes = [True]
        preview._measure_on_clone = lambda f, c, scope: (self.calls.append(scope) or _Result(self.outcomes.pop(0)), [])
        self.facade = types.SimpleNamespace(document=object())
        self.command = types.SimpleNamespace(command_id="DIRECT.PULL.PLANAR", params={"base": "Box"})
        self.addCleanup(setattr, preview, "SCOPE_PROVIDER", None)

    def test_no_provider_is_whole_document(self):
        self.preview.SCOPE_PROVIDER = None
        self.assertIsNone(self.preview._metrics_scope(self.facade, self.command))

    def test_provider_scope_is_used(self):
        self.preview.SCOPE_PROVIDER = lambda doc, cid, params: {"Box"}
        self.assertEqual(self.preview._metrics_scope(self.facade, self.command), {"Box"})

    def test_provider_error_means_whole_document(self):
        def boom(*a):
            raise RuntimeError
        self.preview.SCOPE_PROVIDER = boom
        self.assertIsNone(self.preview._metrics_scope(self.facade, self.command))

    def test_batch_is_never_scoped(self):
        self.preview.SCOPE_PROVIDER = lambda *a: {"Box"}
        self.command.command_id = "CAD.BATCH"
        self.assertIsNone(self.preview._metrics_scope(self.facade, self.command))


if __name__ == "__main__":
    unittest.main()
