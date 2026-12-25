# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673 (frame.large): the pure parts of the merged draw of many lightweight occurrences."""
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))


def _module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("lightweight_draw_under_test", MODULE / "Gui" / "lightweight_draw.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _matrix(scale=1.0, translate=(0.0, 0.0, 0.0), rotate_z=False):
    """A Coin-style (row vector) 4x4 matrix."""
    rows = [[scale, 0.0, 0.0, 0.0], [0.0, scale, 0.0, 0.0], [0.0, 0.0, scale, 0.0], [*translate, 1.0]]
    if rotate_z:  # 90 degrees: x -> y, y -> -x
        rows[0][:2], rows[1][:2] = [0.0, scale], [-scale, 0.0]
    return rows


class ChunkTest(unittest.TestCase):
    """BUG-1673 (select): a selection change rebuilds only the merged chunks of the links involved, not the whole
    proxy's block (about 30 ms per click on the 2,000-link fixture, lane-K probe 18)."""

    def test_entries_split_in_runs(self):
        lw = _module()
        entries = [("L%d" % i, i) for i in range(70)]
        runs = lw.chunks(entries, 32)
        self.assertEqual([start for start, _run in runs], [0, 32, 64])
        self.assertEqual([len(run) for _start, run in runs], [32, 32, 6])
        self.assertEqual([e for _start, run in runs for e in run], entries)
        self.assertEqual(lw.chunks([], 32), [])
        self.assertLessEqual(lw.CHUNK_LINKS, 64)

    def test_build_and_sync_are_keyed_by_chunk(self):
        source = (MODULE / "Gui" / "lightweight_draw.py").read_text(encoding="utf-8")
        self.assertIn("for start, part in chunks(entries):", source)
        self.assertIn("owner.update((n, key) for n, _m in part)", source)
        self.assertIn("snapshot, mirror, entries, at = self.sources[key]", source)


class IndexTest(unittest.TestCase):
    def test_default_index_field_is_unused(self):
        lw = _module()
        self.assertEqual(lw.used([-1]), [])
        self.assertEqual(lw.used([]), [])
        self.assertEqual(lw.used([0, 1, -1]), [0, 1, -1])

    def test_offsets_per_copy_and_keeps_separators(self):
        lw = _module()
        self.assertEqual(lw.offset_indices([0, 1, 2, -1], 3, 8), [0, 1, 2, -1, 8, 9, 10, -1, 16, 17, 18, -1])
        self.assertEqual(lw.offset_indices([0, 1], 0, 8), [])


class TransformTest(unittest.TestCase):
    def test_points_are_matrix_major(self):
        lw = _module()
        points = [(1.0, 0.0, 0.0), (0.0, 2.0, 0.0)]
        out = lw.transform_points(points, [_matrix(), _matrix(2.0, (10.0, 0.0, 0.0)), _matrix(rotate_z=True)])
        expected = [(1, 0, 0), (0, 2, 0), (12, 0, 0), (10, 4, 0), (0, 1, 0), (-2, 0, 0)]
        self.assertEqual(len(out), 6)
        for got, want in zip(out, expected):
            self.assertTrue(all(abs(g - w) < 1e-12 for g, w in zip(got, want)), (got, want))

    def test_normals_are_rotated_normalised_and_padded(self):
        lw = _module()
        out = lw.transform_normals([(1.0, 0.0, 0.0)], [_matrix(3.0, (5.0, 5.0, 5.0), rotate_z=True)], 4)
        self.assertEqual(len(out), 4)
        self.assertTrue(all(abs(g - w) < 1e-12 for g, w in zip(out[0], (0.0, 1.0, 0.0))))
        self.assertTrue(all(abs(sum(c * c for c in n) - 1.0) < 1e-12 for n in out))

    def test_document_matrix_becomes_coin_rows(self):
        lw = _module()
        # a translation (10, 20, 30) as the document writes it: row-major, column vectors
        a16 = (1.0, 0.0, 0.0, 10.0, 0.0, 1.0, 0.0, 20.0, 0.0, 0.0, 1.0, 30.0, 0.0, 0.0, 0.0, 1.0)
        rows = lw.coin_rows(a16)
        self.assertEqual(rows[3], [10.0, 20.0, 30.0, 1.0])
        self.assertEqual(lw.transform_points([(1.0, 1.0, 1.0)], [rows]), [(11.0, 21.0, 31.0)])
        self.assertTrue(lw.same_matrix(rows, _matrix(1.0, (10.0, 20.0, 30.000001))))
        self.assertFalse(lw.same_matrix(rows, _matrix(1.0, (10.0, 20.0, 30.1))))

    def test_empty_inputs(self):
        lw = _module()
        self.assertEqual(lw.transform_points([], [_matrix()]), [])
        self.assertEqual(lw.transform_normals([(0.0, 0.0, 1.0)], [], 1), [])


class InvolvedTest(unittest.TestCase):
    TOPS = {"Top", "Asm", "L1", "L2", "Joint"}
    ITEMS = {"L1": 0, "L2": 1, "Joint": 2}

    def names(self, entries, limit=32):
        return _module().involved_names(entries, "Asm", self.TOPS, self.ITEMS, limit)

    def test_children_under_the_container_are_named(self):
        self.assertEqual(self.names([("Top", "Asm.L1.Face3"), ("Asm", "L2."), ("Asm", "Joint.Edge1")]),
                         {"L1", "L2", "Joint"})
        self.assertEqual(self.names([("L1", "Face1"), ("L2", "")]), {"L1", "L2"})

    def test_entries_elsewhere_are_ignored(self):
        self.assertEqual(self.names([("Other", "Face1"), ("Top", "Other.Face2")]), set())

    def test_the_container_or_a_parent_needs_the_plain_scene(self):
        self.assertIsNone(self.names([("Asm", "")]))
        self.assertIsNone(self.names([("Top", "Asm.")]))
        self.assertIsNone(self.names([("Top", "")]))
        self.assertIsNone(self.names([("Asm", "Unknown.Face1")]))
        self.assertIsNone(self.names([("Asm", "L1.Face1"), ("Asm", "L2.Face1")], limit=1))


class _Doc:
    def __init__(self, objects):
        self.Objects, self.Name = objects, "Doc"


class _Obj:
    def __init__(self, name, type_id="App::Link", linked=None, parent=None, visible=True, proxy=False):
        self.Name, self.TypeId, self.LinkedObject, self.Visibility = name, type_id, linked, visible
        self._parent = parent
        self.Document = _Doc([])
        if proxy:
            self.FoamCADLightweightProxy = name

    def getParentGeoFeatureGroup(self):  # noqa: N802 - FoamCAD API
        return self._parent


class ContainersTest(unittest.TestCase):
    def test_counts_visible_lightweight_links_per_container(self):
        lw = _module()
        big, small = _Obj("Asm", "App::Part"), _Obj("Sub", "App::Part")
        proxy, exact = _Obj("Proxy", "Part::Feature", proxy=True), _Obj("Body", "Part::Feature")
        objects = [_Obj("L%d" % i, linked=proxy, parent=big) for i in range(lw.MIN_LINKS)]
        objects += [_Obj("H", linked=proxy, parent=big, visible=False), _Obj("E", linked=exact, parent=big)]
        objects += [_Obj("S%d" % i, linked=proxy, parent=small) for i in range(lw.MIN_LINKS - 1)]
        objects += [_Obj("Free", linked=proxy)]
        self.assertEqual(lw._containers(_Doc(objects)), {"Asm": lw.MIN_LINKS})
        self.assertFalse(lw.eligible(lw.MIN_LINKS - 1))


class _State:
    def __init__(self, watch):
        self.watch, self.version = set(watch), 0
        self.detached = False

    def stale(self):
        self.version += 1

    def detach(self):
        self.detached = True


class ObserverTest(unittest.TestCase):
    def test_only_watched_changes_make_the_draw_stale(self):
        lw = _module()
        watched = _State({"Asm", "L1", "Proxy"})
        lw._STATES[("Doc", "Asm")] = watched
        observer = lw._AppObserver()
        observer.slotChangedObject(_Obj("Other"), "Placement")
        self.assertEqual(watched.version, 0)
        observer.slotChangedObject(_Obj("L1"), "Placement")
        observer.slotDeletedObject(_Obj("Proxy"))
        self.assertEqual(watched.version, 2)
        self.assertEqual(lw._CHANGES["Doc"], 3)
        lw._GuiObserver().slotChangedObject(type("V", (), {"Object": _Obj("Asm")})(), "Visibility")
        self.assertEqual(watched.version, 3)


class _Node:
    def __init__(self):
        self.refs = 0

    def ref(self):
        self.refs += 1

    def unref(self):
        self.refs -= 1


class OvertakenBuildTest(unittest.TestCase):
    """BUG-5024: a build keeps scene nodes over its slices, so it holds them; a changed model ends it."""

    def setUp(self):
        self.lw = _module()
        self.node, self.before = _Node(), _Node()
        state = self.state = self.lw.MergedDraw.__new__(self.lw.MergedDraw)
        state.version = state.build_for = 1
        state.held = [self.lw._ds.hold(self.before)]

        def slices(held):
            held.append(self.lw._ds.hold(self.node))
            yield
            yield

        state._slices = slices

    def test_nodes_are_held_until_the_next_build_is_done(self):
        build = self.state._build()
        next(build)
        self.assertEqual((self.node.refs, self.before.refs), (1, 1))
        self.assertEqual(len(list(build)), 1)
        self.assertEqual((self.node.refs, self.before.refs, self.state.held), (1, 0, [self.node]))

    def test_a_changed_model_ends_the_build(self):
        build = self.state._build()
        next(build)
        self.state.version += 1
        self.assertRaises(self.lw._Changed, next, build)
        self.assertEqual((self.node.refs, self.before.refs, self.state.held), (0, 1, [self.before]))

    def test_a_dropped_build_lets_go(self):
        build = self.state._build()
        next(build)
        build.close()
        self.assertEqual((self.node.refs, self.before.refs), (0, 1))


if __name__ == "__main__":
    unittest.main()
