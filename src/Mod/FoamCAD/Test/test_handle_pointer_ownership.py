# SPDX-License-Identifier: LGPL-2.1-or-later
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from Gui.gestures import handle_owns_pointer


class HandlePointerOwnershipTest(unittest.TestCase):
    def state(self, handle):
        module = types.ModuleType('Gui.options_host')
        module._find = lambda: types.SimpleNamespace(_foamcad_handle=handle)
        with patch_modules({'Gui.options_host': module}):
            return handle_owns_pointer()

    def test_open_idle_handle_still_owns_clicks(self):
        self.assertTrue(self.state(types.SimpleNamespace(closed=False, moving=False)))

    def test_closed_and_absent_handles_release_clicks(self):
        self.assertFalse(self.state(types.SimpleNamespace(closed=True)))
        self.assertFalse(self.state(None))
