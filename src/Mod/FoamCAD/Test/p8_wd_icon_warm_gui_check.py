# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 rule 3 (test only): InitGui warmed the icon cache; report what warm() cost and that get() is O(1).

Run: python Distribution/gui_evidence.py --script Test/p8_wd_icon_warm_gui_check.py
"""
import time


def main():
    from Gui import icon_cache
    from Gui.icon_map import ICON_MAP

    ok = []

    def check(label, cond, detail=""):
        print("[%s] %s %s" % ("PASS" if cond else "FAIL", label, detail), flush=True)
        ok.append(cond)

    from PySide6 import QtTest

    deadline = time.time() + 60
    while not icon_cache.stats().get("idle_done") and time.time() < deadline:
        QtTest.QTest.qWait(200)
    stats = icon_cache.stats()
    print("WARM_STATS %s" % stats, flush=True)
    check("sync warm primed the image-format plugins", stats.get("formats", 0) > 0, str(stats))
    check("idle slices finished priming every key", stats.get("idle_done") and stats.get("keys") == len(ICON_MAP))
    check("sync cost reported", "sync_ms" in stats, "sync_ms=%s" % stats.get("sync_ms"))
    print("LONGEST_IDLE_SLICE_MS %s over %s slices, idle total %s ms" % (
        stats.get("max_slice_ms"), stats.get("slices"), stats.get("idle_ms")), flush=True)
    check("longest idle slice is small (<60 ms)", stats.get("max_slice_ms", 999) < 60.0)
    first = icon_cache.get("tree_rolled_back")
    check("get returns the one shared QIcon", icon_cache.get("tree_rolled_back") is first and not first.isNull())
    t0 = time.perf_counter()
    for key in ICON_MAP:
        icon_cache.get(key)
    ms = (time.perf_counter() - t0) * 1000.0
    print("GET_ALL_MS %.2f for %d keys" % (ms, len(ICON_MAP)), flush=True)
    check("get of every key after warm is cheap (<50 ms total)", ms < 50.0, "%.2f ms" % ms)
    assert all(ok), "icon warm check failed"


if __name__ in ("__main__", "p8_wd_icon_warm_gui_check"):
    main()
