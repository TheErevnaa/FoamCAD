# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3757 (root cause): on a file of an older topology version (the pavilion) the master's element maps hold
marked string ids (`$#2:1.6 0`) that its snapshot copy does not (`;#2:1.6 0`). Shapes were equal, but the map
digest never matched, so attach raised digest_mismatch and the warmer re-sent the model to every worker forever.
The digest now ignores the id marks. Lines below are taken from Part::Sweep 4143 of a pavilion copy (headless)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.replica.digest import normalise_map_text  # noqa: E402

_HEAD = b"BeginElementMap v1\n%d PostfixCount 2\nEdge\n;:U;SWP;:H102b:7,V\n;:G#9;SWP;:H102b:9,F\n\nElementMap 1 %d 3\n\nNameCount 3\n0\n"
_MASTER = _HEAD % (5, 5) + b"$#2:1.6 0\n$#2.b 0\n$#3:2.6.4.5 0\n"
_REPLICA = _HEAD % (0, 0) + b";#2:1.6 0\n;#2.b 0\n;#3:2.6 0\n"


class ReplicaMapMarks(unittest.TestCase):
    def test_master_and_copy_agree(self):
        self.assertNotEqual(_MASTER, _REPLICA)
        self.assertEqual(normalise_map_text(_MASTER), normalise_map_text(_REPLICA))

    def test_names_still_count(self):
        other = _REPLICA.replace(b";#2.b 0", b";#2.c 0")
        self.assertNotEqual(normalise_map_text(other), normalise_map_text(_REPLICA))

    def test_postfix_table_untouched(self):
        self.assertIn(b";:G#9;SWP;:H102b:9,F\n", normalise_map_text(_MASTER))

    def test_indexed_names_keep_index_and_postfix(self):
        self.assertEqual(normalise_map_text(b":1.4.2.7.8 0"), b":1.4.2 0")


if __name__ == "__main__":
    unittest.main()
