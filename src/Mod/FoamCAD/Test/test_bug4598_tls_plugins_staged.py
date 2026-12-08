# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4598: the bundle ships Qt's TLS backend plugins (bin/plugins/tls).

Without them QSslSocket.availableBackends() was [] in the 1.1.0 zip and the Help update check over https:// failed
with "TLS initialization failed".
"""

import importlib.util
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("foamcad_package_windows_4598",
                                              HERE / "Distribution" / "package_windows.py")
package_windows = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package_windows)


class TlsPluginsAreStaged(unittest.TestCase):
    def test_tls_is_a_staged_plugin_group(self):
        self.assertIn("tls", package_windows.QT_PLUGIN_GROUPS)

    def test_schannel_imports_only_windows_or_staged_dlls(self):
        for name in ("crypt32.dll", "secur32.dll", "bcrypt.dll", "ncrypt.dll"):
            self.assertIn(name, package_windows.SYSTEM_DLLS)

    def test_staging_copies_the_schannel_backend(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build, dependencies = root / "build", root / "dependencies"
            for payload in package_windows.PAYLOAD_DIRS:
                (build / payload).mkdir(parents=True)
            (build / "bin" / "FoamCADCmd.exe").write_bytes(b"prototype")
            (dependencies / "Lib").mkdir(parents=True)
            plugins = dependencies / "Library" / "lib" / "qt6" / "plugins"
            for group, name in (("platforms", "qwindows.dll"), ("tls", "qschannelbackend.dll")):
                (plugins / group).mkdir(parents=True)
                (plugins / group / name).write_bytes(b"plugin")
            manifest = package_windows.stage_bundle(build, dependencies, root / "staged", inspector=None)
            paths = {entry["path"] for entry in manifest["files"]}
            self.assertIn("bin/plugins/tls/qschannelbackend.dll", paths)


if __name__ == "__main__":
    unittest.main()
