# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 rule 3: Gui/icon_cache.py hands out one QIcon per key and warms every ICON_MAP key (fake Qt, no GUI)."""
import gc
import os
import sys
import types
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import icon_cache  # noqa: E402
from Gui.icon_map import ICON_MAP  # noqa: E402


class _Icon:
    made = []

    def __init__(self, path=""):
        self.path = path
        self.pixmaps = []
        _Icon.made.append(path)

    def pixmap(self, size):
        self.pixmaps.append((size.w, size.h))


class _Size:
    def __init__(self, w, h):
        self.w, self.h = w, h


class _Reader:
    called = 0

    @staticmethod
    def supportedImageFormats():
        _Reader.called += 1
        return [b"png", b"svg"]


def _fake_qt():
    core = types.SimpleNamespace(QSize=_Size, QDir=types.SimpleNamespace(searchPaths=lambda name: []))
    gui = types.SimpleNamespace(QIcon=_Icon, QImageReader=_Reader)
    return core, gui


class TestIconCache(unittest.TestCase):
    def setUp(self):
        self._qt, self._path = icon_cache._qt, icon_cache.icon_path
        icon_cache._qt = _fake_qt
        icon_cache.icon_path = lambda key: "stock/" + key
        icon_cache._CACHE.clear()
        _Icon.made.clear()
        _Reader.called = 0

    def tearDown(self):
        icon_cache._qt, icon_cache.icon_path = self._qt, self._path
        icon_cache._CACHE.clear()

    def test_get_returns_the_same_icon_and_creates_it_once(self):
        key = next(iter(ICON_MAP))
        first = icon_cache.get(key)
        self.assertIs(icon_cache.get(key), first)
        self.assertEqual(_Icon.made, ["stock/" + key])

    def test_absolute_path_and_empty_key(self):
        path = os.path.abspath("ext.svg")
        self.assertEqual(icon_cache.get(path).path, path)
        self.assertEqual(icon_cache.get("").path, "")
        self.assertIs(icon_cache.get_file("Part_Box"), icon_cache.get_file("Part_Box"))

    def test_unknown_key_still_raises_like_icon_path(self):
        icon_cache.icon_path = self._path
        with self.assertRaises(KeyError):
            icon_cache.get("no such key")

    def test_sync_warm_primes_only_the_plugins_not_the_icons(self):
        stats = icon_cache.warm()
        self.assertEqual(_Reader.called, 1)
        self.assertEqual(stats["keys"], 0)
        self.assertEqual(_Icon.made, [], "no stock icon is decoded synchronously")

    def test_idle_slices_prime_every_key_at_three_sizes_within_budget(self):
        icon_cache.warm()
        state = iter(list(ICON_MAP))
        slices = 0
        while not icon_cache.warm_step(state, budget_ms=0.0):  # a zero budget: one key per slice, three slices
            slices += 1
            if slices == 3:
                break
        self.assertEqual(icon_cache.stats()["keys"], 3, "a slice stops once its budget is spent")
        while not icon_cache.warm_step(state, budget_ms=1e9):
            pass
        self.assertEqual(icon_cache.stats()["keys"], len(ICON_MAP))
        self.assertTrue(icon_cache.stats()["idle_done"])
        for key in ICON_MAP:
            self.assertEqual(icon_cache.get(key).pixmaps, [(16, 16), (24, 24), (32, 32)], key)
        made = len(_Icon.made)
        icon_cache.get(next(iter(ICON_MAP)))
        self.assertEqual(len(_Icon.made), made, "get after warm creates nothing")

    def test_size_pairs_end_a_slice_after_one_size_and_count_each_key_once(self):
        # BUG-4500: the idle warm walks (key, size) pairs, so a slice ends after one size's decode
        icon_cache.warm()
        state = iter([(key, size) for key in ICON_MAP for size in icon_cache.SIZES])
        self.assertFalse(icon_cache.warm_step(state, budget_ms=0.0))
        first = next(iter(ICON_MAP))
        self.assertEqual(icon_cache.get(first).pixmaps, [(16, 16)])
        self.assertEqual(icon_cache.stats()["keys"], 0)
        icon_cache.warm_step(state, budget_ms=0.0)
        icon_cache.warm_step(state, budget_ms=0.0)
        self.assertEqual(icon_cache.get(first).pixmaps, [(16, 16), (24, 24), (32, 32)])
        self.assertEqual(icon_cache.stats()["keys"], 1)
        while not icon_cache.warm_step(state, budget_ms=1e9):
            pass
        self.assertEqual(icon_cache.stats()["keys"], len(ICON_MAP))

    def test_get_before_warm_up_finishes_still_works_and_is_reused_by_the_slices(self):
        icon_cache.warm()
        key = list(ICON_MAP)[5]
        early = icon_cache.get(key)
        state = iter(list(ICON_MAP))
        while not icon_cache.warm_step(state, budget_ms=1e9):
            pass
        self.assertIs(icon_cache.get(key), early)
        self.assertEqual(_Icon.made.count("stock/" + key), 1)


class TestSitesRouteThroughTheCache(unittest.TestCase):
    def test_settle_gc_freezes_the_startup_heap_and_can_be_switched_off(self):
        before = gc.get_freeze_count()
        old = os.environ.get("FOAMCAD_GC_FREEZE")
        try:
            os.environ["FOAMCAD_GC_FREEZE"] = "0"
            self.assertEqual(icon_cache.settle_gc(), 0.0)
            self.assertEqual(gc.get_freeze_count(), before, "the kill switch freezes nothing")
            os.environ.pop("FOAMCAD_GC_FREEZE")
            icon_cache.settle_gc()
            self.assertGreater(gc.get_freeze_count(), before, "the startup heap moved to the permanent generation")
        finally:
            gc.unfreeze()
            if old is not None:
                os.environ["FOAMCAD_GC_FREEZE"] = old

    def test_no_site_builds_its_own_qicon_from_icon_path(self):
        for name in ("minibar.py", "native_tree_states.py", "panel.py", "toolguides.py", "ribbon.py"):
            with open(os.path.join(_MODULE, "Gui", name), encoding="utf-8") as handle:
                text = handle.read()
            self.assertNotIn("QIcon(icon_path", text, name)
            self.assertIn("icon_cache", text, name)


if __name__ == "__main__":
    unittest.main()
