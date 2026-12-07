# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2226 (R30 part B G1a-c), plain CPython: two first-frame costs lane H run 4 measured on ERE-3.

- SoBrepFaceSet::renderArrays built its runs through an intermediate corner list (corners.insert per triangle, then a
  copy per run): ~12 ms of plate900's first scene pass (probe h16). It now scans the "v1 v2 v3 -1" stride once and
  writes each run's rebased corners in place. The model below follows the new code and must give what the per-corner
  loop draws (the model of test_bug4490_face_arrays).
- PropertyPartShape::saveDocFileStep wrote 256 KB per step into a deflating archive; the deflate after the time check
  made 8 ms replica-copy slices run 13-18 ms (probe h15). The chunk is now 32 KB.
- SoIndexedShape::computeBBox (Coin) took 15-23 ms per touched plate900 face set (probe h17). SoBrepFaceSet now does
  it in one inline pass with Coin's result: probe h18 showed Coin's centre is the float32 sum of the indexed corners in
  index order times 1/n, bit for bit on the pavilion and plate900."""
import pathlib
import random
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_bug4490_face_arrays import OVERALL, PER_PART, SRC, body, per_corner, text  # noqa: E402

FACESET = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.cpp"
HEADER = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.h"
SHAPE = SRC / "Mod" / "Part" / "App" / "PropertyTopoShape.cpp"


def in_place(cindex, parts, numverts, mbind):
    """Model of the new run build: count triangles at stride 4, then each run's minimum and rebased corners."""
    ntri, at = 0, 0
    while at + 2 < len(cindex):
        v1, v2, v3 = cindex[at:at + 3]
        if min(v1, v2, v3) < 0 or max(v1, v2, v3) >= numverts:
            break
        at, ntri = at + 4, ntri + 1
    corners = [None] * (3 * ntri)
    runs = []

    def add_run(first, tris, part):
        base = min(min(cindex[4 * t:4 * t + 3]) for t in range(first, first + tris))
        for t in range(first, first + tris):
            corners[3 * t:3 * t + 3] = [c - base for c in cindex[4 * t:4 * t + 3]]
        runs.append((3 * first, 3 * tris, base, part))
    tri, part = 0, 0
    while part < len(parts) and tri < ntri:
        count = parts[part]
        if count == 0:
            part += 1
            continue
        tris = ntri - tri if count < 0 else min(count, ntri - tri)
        add_run(tri, tris, part)
        tri += tris
        part += 1
        if count < 0:
            break
    if tri < ntri and (not parts or part >= len(parts)):
        add_run(tri, ntri - tri, part)
    assert None not in corners  # the runs cover every triangle, in order
    out = []
    for offset, length, base, slot in runs:
        if mbind != OVERALL:
            out.append(("mat", slot))
        out += [("tri",) + tuple(c + base for c in corners[i:i + 3]) for i in range(offset, offset + length, 3)]
    return out


class InPlaceRunsDrawWhatThePerCornerLoopDraws(unittest.TestCase):
    def test_random_meshes(self):
        rng = random.Random(2226)
        for seed in range(80):
            parts = [rng.choice([0, 0, 1, 3, 7, -1]) for _ in range(rng.randrange(0, 8))]
            cindex = []
            for _ in range(sum(abs(c) for c in parts) or 3):
                cindex += [rng.randrange(30) for _ in range(3)] + [-1]
            if rng.random() < 0.3:
                cindex += [rng.randrange(30) for _ in range(rng.randrange(1, 4))]  # a ragged tail
            if rng.random() < 0.3:
                cindex[rng.randrange(len(cindex))] = 31  # an out-of-range vertex
            for mbind in (OVERALL, PER_PART):
                with self.subTest(seed=seed, mbind=mbind):
                    self.assertEqual(in_place(cindex, parts, 30, mbind), per_corner(cindex, parts, 30, mbind))

    def test_last_triangle_without_its_minus_one(self):
        cindex = [0, 1, 2, -1, 3, 4, 5]
        for mbind in (OVERALL, PER_PART):
            self.assertEqual(in_place(cindex, [1], 10, mbind), per_corner(cindex, [1], 10, mbind))


class SourceRules(unittest.TestCase):
    def test_runs_built_in_place(self):
        code = body(text(FACESET), "bool SoBrepFaceSet::renderArrays(")
        self.assertNotIn("corners.insert", code)
        self.assertNotIn("std::vector<int32_t> corners", code)
        self.assertIn("arrayCorners.resize(3 * numTriangles)", code)
        self.assertIn("vertexindices + 4 * t", code)

    def test_bbox_like_coin(self):
        self.assertIn("void computeBBox(SoAction* action, SbBox3f& box, SbVec3f& center) override;", text(HEADER))
        code = body(text(FACESET), "void SoBrepFaceSet::computeBBox(")
        # Coin's centre: running float sum in index order, then SbVec3f::operator/= (times 1/n)
        self.assertIn("sum[k] += v[k];", code)
        self.assertIn("center /= float(numpts);", code)
        # cases the probe did not cover go to Coin, before box or centre is written
        self.assertIn("this->vertexProperty.getValue() || !coords->is3D()", code)
        self.assertEqual(code.count("inherited::computeBBox(action, box, center);"), 2)
        # the loop path (the run 5 preset returns before it; test_bug2226_run5_first_frame pins that one)
        loop = code[code.index("const int32_t* ptr = this->coordIndex.getValues(0);"):]
        self.assertLess(loop.index("idx >= numcoords"), loop.index("box.setBounds("))

    def test_save_chunk_is_32_kb(self):
        code = body(text(SHAPE), "PropertyPartShape::saveDocFileStep(")
        self.assertIn("constexpr std::size_t chunk = 32 * 1024;", code)
        self.assertNotIn("256 * 1024", code)


if __name__ == "__main__":
    unittest.main()
