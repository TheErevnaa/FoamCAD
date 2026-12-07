# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3065: Fix Feature (and the other history commands) print each facade warning once in the Report view.

`commands.invoke` already echoes every warning of the result (`commands._report`, as "[FoamCAD]   <warning>"); the
history commands' own reports added each warning a second time as a message. Plain CPython.
"""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from foamcad.facade.envelope import OperationArtifact  # noqa: E402
from test_param_gui import _STUBS  # noqa: E402  FoamApp / FoamGui stand-ins under plain CPython

with _STUBS:
    from Gui import commands_history  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_WARNING = "CAD.FEATURE.EDIT: Chamfer rebuilt; 1 feature(s) recomputed"


def _result(payload):
    return types.SimpleNamespace(succeeded=True, warnings=[_WARNING],
                                 artifacts=[OperationArtifact(kind="feature_edit", payload=payload)])


class HistoryEcho(unittest.TestCase):
    def _said(self, call):
        said = []
        with mock.patch.object(commands_history, "user_message", lambda text: said.append(text)), \
                mock.patch.object(commands_history, "user_warning", lambda text: said.append(text)):
            call()
        return said

    def test_fix_feature_adds_only_its_outcome(self):
        said = self._said(lambda: commands_history._report_fix(
            _result({"object": "Chamfer", "change": [], "repaired": ["Chamfer"], "errors": []}), "Chamfer"))
        self.assertEqual(said, ["[FoamCAD] Chamfer repaired: it rebuilds again\n"])

    def test_other_history_commands_add_only_their_outcome(self):
        said = self._said(lambda: commands_history._report(_result({}), "rolled forward"))
        self.assertEqual(said, ["[FoamCAD] rolled forward\n"])


if __name__ == "__main__":
    unittest.main()
