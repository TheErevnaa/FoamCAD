# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4455 / BUG-1591 / BUG-1742: pivy leaked one Python object per str turned into an SbName (Gui/coin_names)."""
import gc
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from pivy import coin
except Exception:  # noqa: BLE001 - no pivy in this interpreter
    coin = None


def _leaked(fn, calls=4000):
    for _ in range(50):
        fn()
    gc.collect()
    before = sys.getallocatedblocks()
    for _ in range(calls):
        fn()
    gc.collect()
    return sys.getallocatedblocks() - before


@unittest.skipIf(coin is None, "pivy is not importable here")
class CoinNamesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from Gui import coin_names

        cls.installed = coin_names.install(coin)

    def setUp(self):
        self.camera = coin.SoPerspectiveCamera()
        self.camera.ref()
        self.sep = coin.SoSeparator()
        self.sep.ref()
        self.style = coin.SoDrawStyle()
        self.style.ref()

    def tearDown(self):
        for node in (self.camera, self.sep, self.style):
            node.unref()

    def test_installed_once(self):
        from Gui import coin_names

        self.assertTrue(self.installed)
        wrapped = coin.SoFieldContainer.getField
        self.assertTrue(coin_names.install(coin))
        self.assertIs(coin.SoFieldContainer.getField, wrapped)

    def test_field_access_by_attribute_does_not_leak(self):
        self.assertLess(_leaked(lambda: self.camera.heightAngle), 40)
        self.assertLess(_leaked(lambda: self.camera.getField("position")), 40)

    def test_field_write_by_attribute_does_not_leak_and_writes(self):
        def write():
            self.camera.heightAngle = 0.5
        self.assertLess(_leaked(write), 40)
        self.assertAlmostEqual(self.camera.heightAngle.getValue(), 0.5, places=6)

    def test_set_name_and_lookups_do_not_leak(self):
        self.assertLess(_leaked(lambda: self.sep.setName("FoamCADLeakProbe")), 40)
        self.assertEqual(self.sep.getName().getString(), "FoamCADLeakProbe")
        self.assertLess(_leaked(lambda: coin.SoType.fromName("SoSeparator")), 40)
        self.assertEqual(coin.SoType.fromName("SoSeparator"), coin.SoSeparator.getClassTypeId())
        self.assertLess(_leaked(lambda: coin.SoNode.getByName("FoamCADLeakProbe")), 40)
        self.assertIsNotNone(coin.SoNode.getByName("FoamCADLeakProbe"))

    def test_dragger_part_lookup_does_not_leak(self):
        dragger = coin.SoTranslate1Dragger()
        dragger.ref()
        try:
            self.assertLess(_leaked(lambda: dragger.getPart("translator", False)), 40)
            self.assertIsNotNone(dragger.getPart("translator", False))
        finally:
            dragger.unref()

    def test_same_field_and_unknown_name(self):
        self.assertEqual(int(self.camera.getField("position").this), int(self.camera.position.this))
        self.assertIsNone(self.camera.getField("noSuchField"))
        with self.assertRaises(AttributeError):
            self.camera.noSuchField  # noqa: B018 - the attribute path still raises

    def test_sbname_argument_passes_through(self):
        name = coin.SbName("position")
        self.assertEqual(int(self.camera.getField(name).this), int(self.camera.position.this))

    def test_cache_is_bounded(self):
        from Gui import coin_names

        for i in range(coin_names._LIMIT + 50):
            coin_names._sbname(coin, "probe_%d" % i)
        self.assertLessEqual(len(coin_names._NAMES), coin_names._LIMIT)


class CoinNamesListedTests(unittest.TestCase):
    def test_listed_in_cmake_and_installed_by_initgui(self):
        root = Path(__file__).resolve().parents[1]
        self.assertIn("Gui/coin_names.py", (root / "CMakeLists.txt").read_text(encoding="utf-8"))
        self.assertIn("coin_names", (root / "InitGui.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
