# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2275: the GUI host puts FoamGui back into sys.modules before an agent request."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import agent_session  # noqa: E402


class EnsureGuiModule(unittest.TestCase):
    def test_a_module_that_left_sys_modules_is_put_back(self):
        fake = types.ModuleType("FoamGui")
        with patch_modules({"FoamGui": fake}), mock.patch.object(agent_session, "_GUI_MODULE", [None]):
            self.assertTrue(agent_session.ensure_gui_module())  # remembered
            del sys.modules["FoamGui"]
            self.assertTrue(agent_session.ensure_gui_module())
            self.assertIs(sys.modules["FoamGui"], fake)

    def test_headless_has_nothing_to_restore(self):
        with patch_modules(), mock.patch.object(agent_session, "_GUI_MODULE", [None]):
            sys.modules.pop("FoamGui", None)
            self.assertFalse(agent_session.ensure_gui_module())
            self.assertNotIn("FoamGui", sys.modules)

    def test_every_request_runs_the_heal_first(self):
        source = Path(agent_session.__file__).read_text(encoding="utf-8")
        body = source[source.index("def _run_envelope"):source.index("class _QtOwnerDispatcher")]
        self.assertLess(body.index("ensure_gui_module()"), body.index('envelope["callback"]()'))


if __name__ == "__main__":
    unittest.main()
