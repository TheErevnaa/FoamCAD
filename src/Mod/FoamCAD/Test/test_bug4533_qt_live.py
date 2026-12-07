# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4533: GUI checks get top-level widgets and item-view models through Test/_qt_live.

PySide can return a stale wrapper of a freed QWidgetItem at a reused address from
``QApplication.topLevelWidgets()`` and ``QAbstractItemView.model()`` (BUG-2675 family); a check that used
them raw failed with AttributeError. The helper wraps the address again as the expected class. The scan keeps
every GUI check on the helper.
"""
import re
import sys
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _qt_live  # noqa: E402


class Base:
    pass


class Stale:  # a wrapper of another class at the address of a live Base
    pass


class FakeShiboken(types.ModuleType):
    def __init__(self, objects):
        super().__init__("shiboken6")
        self.objects, self.invalidated = objects, []

    def getCppPointer(self, obj):  # noqa: N802 - shiboken's name
        return (id(obj),)

    def invalidate(self, obj):
        self.invalidated.append(obj)

    def wrapInstance(self, address, base):  # noqa: N802 - shiboken's name
        real = self.objects.get(address)
        if real is None:
            raise RuntimeError("nothing at %#x" % address)
        return real


class LiveRepair(unittest.TestCase):
    def setUp(self):
        self.saved = sys.modules.get("shiboken6")

    def tearDown(self):
        if self.saved is None:
            sys.modules.pop("shiboken6", None)
        else:
            sys.modules["shiboken6"] = self.saved

    def test_a_live_object_is_returned_as_is(self):
        obj = Base()
        self.assertIs(_qt_live.live(obj, Base), obj)
        self.assertIsNone(_qt_live.live(None, Base))

    def test_a_stale_wrapper_is_invalidated_and_wrapped_again(self):
        stale, real = Stale(), Base()
        fake = FakeShiboken({id(stale): real})
        sys.modules["shiboken6"] = fake
        self.assertIs(_qt_live.live(stale, Base), real)
        self.assertEqual(fake.invalidated, [stale])

    def test_an_unrecoverable_wrapper_is_left_out(self):
        sys.modules["shiboken6"] = FakeShiboken({})
        self.assertIsNone(_qt_live.live(Stale(), Base))
        stale = Stale()
        sys.modules["shiboken6"] = FakeShiboken({id(stale): Stale()})  # still the wrong class
        self.assertIsNone(_qt_live.live(stale, Base))


class GuiChecksUseTheHelper(unittest.TestCase):
    RAW_TOP = re.compile(r"topLevelWidgets\(\)")
    RAW_MODEL = re.compile(r"([\w.()]+)\.model\(\)")
    NOT_ITEM_VIEWS = ("completer", "chooser")  # QCompleter / QComboBox models are not QAbstractItemView.model()

    def scripts(self):
        mine = {"_qt_live.py", Path(__file__).name}
        return [p for p in sorted(HERE.glob("*.py")) if p.name not in mine and not p.name.startswith("test_")]

    def test_no_check_walks_the_raw_top_level_list(self):
        raw = ["%s:%d" % (p.name, n) for p in self.scripts()
               for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
               if self.RAW_TOP.search(line)]
        self.assertEqual(raw, [], "use _qt_live.top_level_widgets()")

    def test_no_check_reads_a_raw_item_view_model(self):
        raw = []
        for p in self.scripts():
            for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                for m in self.RAW_MODEL.finditer(line):
                    if not any(word in m.group(1) for word in self.NOT_ITEM_VIEWS):
                        raw.append("%s:%d %s" % (p.name, n, m.group(0)))
        self.assertEqual(raw, [], "use _qt_live.view_model(view)")

    def test_the_helper_is_installed(self):
        cmake = (HERE.parent / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("Test/_qt_live.py", cmake)
        self.assertIn("Test/test_bug4533_qt_live.py", cmake)


if __name__ == "__main__":
    unittest.main()
