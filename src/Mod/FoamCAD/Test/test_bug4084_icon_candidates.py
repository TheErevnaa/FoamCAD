# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4084: start-up ribbon icon resolution must not stat the disk once per key on the GUI thread.

The hang triage of pid 41620 caught the GUI thread 2.1 s inside ``icon_map._resource_candidates``: each of the 619
keys resolved this module's path twice and probed up to four candidate files. The candidates now share one cached
module path, source root and resource folder, and a candidate exists when its folder's one cached listing names it.
The same file must win for every key.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import icon_map  # noqa: E402


def _clear():
    for cached in (icon_map.icon_path, icon_map._source_root, getattr(icon_map, "_here", None),
                   getattr(icon_map, "_resource_dir", None), getattr(icon_map, "_files_in", None)):
        if hasattr(cached, "cache_clear"):
            cached.cache_clear()


class IconCandidates(unittest.TestCase):
    def setUp(self):
        _clear()
        self.addCleanup(_clear)

    def test_all_keys_resolve_with_one_listing_per_folder_and_no_per_key_stat(self):
        counts = {"resolve": 0, "is_file": 0, "scandir": 0}
        resolve, is_file, scandir = Path.resolve, Path.is_file, os.scandir

        def counted(name, real):
            def call(*args, **kwargs):
                counts[name] += 1
                return real(*args, **kwargs)
            return call

        with mock.patch.object(Path, "resolve", counted("resolve", resolve)), \
                mock.patch.object(Path, "is_file", counted("is_file", is_file)), \
                mock.patch.object(os, "scandir", counted("scandir", scandir)):
            for key in icon_map.ICON_MAP:
                icon_map.icon_path(key)
        folders = {Path(rel).parent for rel in icon_map.ICON_MAP.values()}
        self.assertLessEqual(counts["resolve"], 2, counts)  # before: 2 per key (1238)
        # only the one source-root walk; before: up to 4 per key (3714)
        self.assertLessEqual(counts["is_file"], len(Path(icon_map.__file__).resolve().parents), counts)
        self.assertLessEqual(counts["scandir"], 4 * len(folders), counts)

    def test_every_key_resolves_to_the_file_a_stat_would_pick(self):
        for key, relative in icon_map.ICON_MAP.items():
            expected = next((str(c) for c in icon_map._resource_candidates(relative) if c.is_file()),
                            icon_map._qrc_path(relative))
            self.assertEqual(icon_map.icon_path(key), expected, key)

    def test_a_candidate_is_matched_case_blind_like_the_file_system(self):
        here = Path(icon_map.__file__)
        upper = here.with_name(here.name.upper())
        self.assertEqual(icon_map._exists(upper), upper.is_file())
        self.assertFalse(icon_map._exists(here.parent / "no-such-icon.svg"))
        self.assertFalse(icon_map._exists(here.parent.parent / here.parent.name))  # a folder is not a file


if __name__ == "__main__":
    unittest.main()
