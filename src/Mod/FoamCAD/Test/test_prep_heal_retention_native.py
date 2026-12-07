"""BUG-670: PREP heal must not retain native memory per call.

`Part.ShapeFix.FixSmallFace` is created by a Part wrapper that never releases the C++ object, and the object keeps
the shape it was given, so every heal left a copy of its input (~5,000 heap blocks for a 46-face solid) behind. The
Part wrapper is now handle-owned and the heal builds a fresh fixer per call: a reused fixer kept every replacement in
its ShapeBuild_ReShape context (~465 blocks per heal that removes a small face, wave E E9). The check counts live
heap blocks across repeated heals after a warm-up, on the unchanged-shape path and the small-face path.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _heapblocks  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
@unittest.skipIf(_heapblocks.live_blocks() is None, "needs the Windows process heap")
class HealRetentionTests(unittest.TestCase):
    PER_CALL_LIMIT = 20  # blocks; the defect left 200+ on a box and 5,000 on a mid-size solid

    def _shape(self):
        """A clean solid: the heal changes nothing, so any growth is the fixer's own retention."""
        import Part
        return Part.makeBox(20, 20, 20)

    def _chipped(self):
        """A solid with a 5e-5 mm face, which the heal does remove (OCCT keeps ~465 blocks per such change)."""
        import Part
        box = Part.makeBox(20, 20, 20)
        return box.makeChamfer(5e-5, [box.Edges[0]])

    def _tolerance(self):
        from foamcad.prep.policy import Tolerance, RepairPolicy
        return Tolerance(policy=RepairPolicy.DECLARED_TOLERANCE, working_mm=0.01, maximum_mm=None)

    def _grow(self, call, repeat=15):
        call(); call()
        before = _heapblocks.live_blocks()
        for _ in range(repeat):
            call()
        return (_heapblocks.live_blocks() - before) / repeat

    def test_heal_shape_does_not_retain_its_input(self):
        from foamcad.prep import handlers
        shape, tolerance = self._shape(), self._tolerance()
        growth = self._grow(lambda: handlers._heal_shape(shape.copy(), tolerance))
        self.assertLess(growth, self.PER_CALL_LIMIT, f"{growth:.0f} live heap blocks retained per heal")

    def test_sew_heal_does_not_retain_its_input(self):
        from foamcad.cad import sew
        shape = self._shape()
        growth = self._grow(lambda: sew._heal(shape.copy(), 0.01))
        self.assertLess(growth, self.PER_CALL_LIMIT, f"{growth:.0f} live heap blocks retained per sew heal")

    def test_heal_that_removes_a_small_face_does_not_retain(self):
        """BUG-670: a reused fixer kept every replacement in its ShapeBuild_ReShape context (~465 blocks/heal)."""
        from foamcad.prep import handlers
        shape, tolerance = self._chipped(), self._tolerance()
        growth = self._grow(lambda: handlers._heal_shape(shape.copy(), tolerance))
        self.assertLess(growth, self.PER_CALL_LIMIT, f"{growth:.0f} live heap blocks retained per small-face heal")

    def test_reused_fixer_gives_the_same_result(self):
        from foamcad.prep import handlers
        shape, tolerance = self._chipped(), self._tolerance()
        first = handlers._heal_shape(shape.copy(), tolerance)
        second = handlers._heal_shape(shape.copy(), tolerance)
        self.assertEqual((len(first.Faces), len(first.Edges)), (len(second.Faces), len(second.Edges)))
        self.assertAlmostEqual(first.Volume, second.Volume, places=9)


@unittest.skipIf(FoamApp is None, native_reason())
@unittest.skipIf(_heapblocks.live_blocks() is None, "needs the Windows process heap")
class DisplayCacheRetentionTests(unittest.TestCase):
    """PLAN-015 N9-07: the preview display cache is request-local and bounded; neither may drift."""

    def test_cache_never_exceeds_its_budget_and_dies_with_the_request(self):
        import gc
        import weakref
        import Part
        from foamcad.cad.display_cache import DisplayGeometryCache
        cache = DisplayGeometryCache(max_bytes=20000)
        for size in range(5, 40):
            cache.encode(Part.makeBox(size, size + 1, size + 2))
            self.assertLessEqual(cache.bytes, 20000)
        self.assertLess(len(cache.entries), 35, "a budget that never evicts or refuses is not a bound")
        ref = weakref.ref(cache)
        del cache
        gc.collect()
        self.assertIsNone(ref(), "a request-local cache must be collectable when the request ends")

    def test_repeated_requests_do_not_retain_native_blocks(self):
        import gc
        import Part
        from foamcad.cad.display_cache import DisplayGeometryCache

        def request():
            cache = DisplayGeometryCache()
            shape = Part.makeBox(10, 10, 10)
            cache.encode(shape)
            cache.encode(shape.copy())
            del cache, shape
            gc.collect()

        request(); request()
        before = _heapblocks.live_blocks()
        for _ in range(15):
            request()
        growth = (_heapblocks.live_blocks() - before) / 15
        self.assertLess(growth, HealRetentionTests.PER_CALL_LIMIT, f"{growth:.0f} live heap blocks retained per display request")


class JournalRetentionTests(unittest.TestCase):
    """PLAN-015 N9-07: the operation journal is append-only evidence (16.1), so it grows with the session by design.
    Measured 1.2 KB per command (a 20,000-command session is ~23 MiB); this pins the per-entry cost so a change that
    makes entries heavier (a retained shape or document reference in params) is caught."""
    BYTES_PER_ENTRY_LIMIT = 2048

    def test_journal_entry_cost_is_bounded(self):
        import gc
        import tracemalloc
        from foamcad.capability.modes import MutationClass
        from foamcad.revision.journal import JournalEntry, OperationJournal
        from foamcad.semantic.ids import IdKind, SemanticId
        journal, revision, count = OperationJournal(), SemanticId.new(IdKind.REVISION), 2000
        tracemalloc.start()
        try:
            for i in range(count):
                journal.append(JournalEntry(
                    entry_id=SemanticId.new(IdKind.OPERATION), revision=revision, mutation_class=MutationClass.GOVERNED,
                    command_id="DIRECT.MOVE.BODY", actor="user", source="gui",
                    params={"base": "Body%d" % i, "position": [1.0, 2.0, 3.0]}, status="COMMITTED", created=["a"],
                    modified=["Body%d" % i], idempotency_key="k%d" % i, expected_revision=revision))
            gc.collect()
            current, _peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(current / count, self.BYTES_PER_ENTRY_LIMIT, f"{current / count:.0f} bytes per journal entry")
        self.assertEqual(len(journal), count)


if __name__ == "__main__":
    unittest.main()
