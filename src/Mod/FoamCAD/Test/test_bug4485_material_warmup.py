# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4485: the material manager is built in an idle slice after start-up, not inside the first open's
first Part feature create (Part::Feature::copyMaterial -> MaterialManager::initManagers, 183-409 ms)."""
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui import import_warmup  # noqa: E402

try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules


class MaterialWarmup(unittest.TestCase):
    def test_warm_builds_the_material_manager(self):
        built = []
        fake = types.SimpleNamespace(MaterialManager=lambda: built.append(1))
        with patch_modules({"Materials": fake}):
            import_warmup.warm_material_manager()
        self.assertEqual(built, [1])

    def test_warm_failure_is_silent(self):
        def boom():
            raise RuntimeError("no libraries")
        with patch_modules({"Materials": types.SimpleNamespace(MaterialManager=boom)}):
            import_warmup.warm_material_manager()

    def test_initgui_schedules_it_after_startup(self):
        source = (ROOT / "InitGui.py").read_text(encoding="utf-8")
        self.assertIn("QTimer.singleShot(MATERIALS_WARM_MS, warm_material_manager)", source)
        self.assertGreater(import_warmup.MATERIALS_WARM_MS, 0)


if __name__ == "__main__":
    unittest.main()
