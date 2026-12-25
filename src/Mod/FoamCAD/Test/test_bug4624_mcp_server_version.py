# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4624: MCP initialize reports the product version (ExeVersion), not foamcad.__version__ (0.0.1)."""
import sys
import types
import unittest
from unittest import mock

try:
    from _module_stubs import patch_modules
except ImportError:
    from Test._module_stubs import patch_modules

from foamcad.agent import mcp


class ServerVersion(unittest.TestCase):
    def test_product_version_comes_from_the_application_config(self):
        fake = types.SimpleNamespace(ConfigGet=lambda key: "1.1.0" if key == "ExeVersion" else "")
        with patch_modules({"FoamApp": fake}):
            self.assertEqual(mcp._product_version(), "1.1.0")

    def test_without_an_answer_of_the_application_the_release_is_read(self):
        """BUG-4912: a relay has no application; it reads the release's branding.xml, then the package."""
        from xml.etree import ElementTree
        from foamcad import __version__
        fake = types.SimpleNamespace(ConfigGet=lambda key: "")
        with patch_modules({"FoamApp": fake}):
            self.assertRegex(mcp._product_version(), r"^[1-9]\d*\.\d+\.\d+$")
            with mock.patch.object(ElementTree, "parse", side_effect=OSError("no file")):
                self.assertEqual(mcp._product_version(), __version__)

    def test_initialize_uses_the_product_version(self):
        server = mcp.Server(service=mock.Mock())
        fake = types.SimpleNamespace(ConfigGet=lambda key: "1.1.0" if key == "ExeVersion" else "")
        with patch_modules({"FoamApp": fake}):
            reply = server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(reply["result"]["serverInfo"]["version"], "1.1.0")


if __name__ == "__main__":
    unittest.main()
