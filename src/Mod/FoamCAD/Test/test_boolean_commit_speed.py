# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2185 (PLAN-021 lane P1): the Boolean commit measures each costly fact once (plain CPython, stand-ins).

Pavilion Cut, headless on build 2 under load: 171-195 s, of which three `isValid` calls (13-23 s each), a
Volume + Area of the single result solid only to find it has no sliver (5-7 s), and Volume measured three times.
These tests pin the removals: Part's own CheckModel validation is not repeated for an unrefined Part Boolean,
the repair report reads the validity and volume memos, a single-solid result skips the sliver measurement, and
the BUG-2164 refine-tolerance test runs before the refined result is validated.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: FoamApp, and Part (imported lazily by the code under test), are in sys.modules only while this
# module imports and runs: a module-level setdefault left them there for every test discover runs, and
# test_feature_history / test_edge_refind took the empty Part.
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "Part": types.ModuleType("Part")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Group:
    def __init__(self, check_model):
        self.check_model = check_model

    def GetBool(self, key, default):  # noqa: N802 - FoamApp parameter API
        return self.check_model if key == "CheckModel" else default


class _Face:
    """A planar face (no B-spline overrun) of TShape `tshape`; counts Area/Length measurements."""

    Surface = None

    def __init__(self, tshape, area=100.0, length=40.0):
        self.tshape, self.area, self.length, self.measured = tshape, area, length, 0

    def hashCode(self):  # noqa: N802
        return hash(self.tshape)

    def isSame(self, other):  # noqa: N802
        return self.tshape == other.tshape

    @property
    def Area(self):  # noqa: N802
        self.measured += 1
        return self.area

    @property
    def Length(self):  # noqa: N802
        return self.length


class _Shape:
    """TShape `tshape`; counts isValid and Volume."""

    def __init__(self, tshape, valid=True, volume=10.0, solids=1, tolerance=1e-7):
        self.tshape, self.valid, self.volume = tshape, valid, volume
        self.asked = self.measured = 0
        self.Solids = [self] * solids if solids != 1 else [self]
        self.Faces = [_Face((tshape, i)) for i in range(6)]
        self.Edges = [types.SimpleNamespace(Tolerance=tolerance)]
        self.Vertexes = []
        self.ShapeType = "Solid"
        self.BoundBox = types.SimpleNamespace(DiagonalLength=100.0)

    def isNull(self):
        return False

    def isPartner(self, other):
        return self.tshape == getattr(other, "tshape", None)

    def isEqual(self, other):
        return self.isPartner(other)

    def isValid(self):
        self.asked += 1
        return self.valid

    @property
    def Volume(self):  # noqa: N802
        self.measured += 1
        return self.volume

    @property
    def Area(self):  # noqa: N802
        self.measured += 1
        return 1.0


class _Base(unittest.TestCase):
    def setUp(self):
        from foamcad.cad import handlers, shape_memo
        from foamcad.direct import stack
        self.handlers, self.stack, self.memo = handlers, stack, shape_memo
        stack._VALID.clear()
        shape_memo.clear()
        from foamcad.cad import fuzzy_boolean
        fuzzy_boolean._FACES.clear()
        fuzzy_boolean._SHAPES.clear()
        self.addCleanup(fuzzy_boolean._FACES.clear)
        self.addCleanup(fuzzy_boolean._SHAPES.clear)
        self.addCleanup(stack._VALID.clear)
        self.addCleanup(shape_memo.clear)
        self.foamapp = sys.modules["FoamApp"]
        self.check_model = True
        patcher = mock.patch.object(self.foamapp, "ParamGet", create=True,
                                    side_effect=lambda path: _Group(self.check_model))
        patcher.start()
        self.addCleanup(patcher.stop)

    def ctx(self):
        return types.SimpleNamespace(command=types.SimpleNamespace(command_id="CAD.BOOLEAN.CUT", params={}),
                                     precomputed=None, document=types.SimpleNamespace(Objects=[], getObject=lambda _name: None),
                                     warnings=[], artifacts=[])

    def cut(self, shape, refine=False, state=("Up-to-date",), type_id="Part::Cut"):
        return _Feature(Name="Cut", Label="Cut", State=list(state), Shape=shape, OutList=[], InList=[],
                        TypeId=type_id, Refine=refine, PropertiesList=["Refine"])


class _Feature(types.SimpleNamespace):
    """A document object as the refine rules use it: properties, and addProperty (BUG-2478 RefineIntent)."""

    def addProperty(self, kind, name, group="", doc="", attr=0):  # noqa: N802 - FreeCAD API
        self.PropertiesList.append(name)
        setattr(self, name, False)
        return self


class SelfCheckedBooleanTest(_Base):
    def check(self, obj):
        ctx = self.ctx()
        self.handlers._check_recomputed(ctx, ctx.document, obj, set())

    def test_unrefined_part_cut_is_not_validated_again(self):
        shape = _Shape("cut")
        self.check(self.cut(shape))
        self.assertEqual(shape.asked, 0)
        self.assertTrue(self.stack.known_valid(_Shape("cut")))  # the repair report reads the memo

    def test_each_self_checking_type(self):
        for type_id in ("Part::Common", "Part::Fuse", "Part::MultiFuse", "Part::MultiCommon"):
            shape = _Shape(type_id)
            self.check(self.cut(shape, type_id=type_id))
            self.assertEqual(shape.asked, 0, type_id)

    def test_refined_result_is_still_validated(self):
        shape = _Shape("refined")
        self.check(self.cut(shape, refine=True))
        self.assertEqual(shape.asked, 1)

    def test_check_model_off_means_validated_here(self):
        self.check_model = False
        shape = _Shape("cut")
        self.check(self.cut(shape))
        self.assertEqual(shape.asked, 1)

    def test_touched_or_other_feature_is_validated(self):
        shape = _Shape("touched")
        self.check(self.cut(shape, state=("Touched",)))
        self.assertEqual(shape.asked, 1)
        shape = _Shape("feature")
        self.check(self.cut(shape, type_id="Part::Feature"))
        self.assertEqual(shape.asked, 1)

    def test_invalid_refined_result_still_fails(self):
        shape = _Shape("bad", valid=False)
        with self.assertRaises(self.handlers.GeometryError):
            self.check(self.cut(shape, refine=True))


class MeasuredOnceTest(_Base):
    def test_repair_report_reads_validity_and_volume_memos(self):
        shape = _Shape("cut", volume=-3.0)
        obj = self.cut(shape)
        self.assertTrue(self.handlers._inverted(shape))       # Volume measured here ...
        self.stack.mark_valid(shape)                            # ... and validity by the commit's check
        ctx = self.ctx()
        self.handlers._report_repair(ctx, obj, "unrefined_tolerance", {})
        self.assertEqual((shape.asked, shape.measured), (0, 1))
        payload = ctx.artifacts[0].payload
        self.assertEqual((payload["valid"], payload["volume_mm3"]), (True, -3.0))

    def test_repair_report_measures_an_unknown_shape_once(self):
        shape = _Shape("new")
        ctx = self.ctx()
        self.handlers._report_repair(ctx, self.cut(shape), "unrefined", {})
        self.assertEqual((shape.asked, shape.measured), (1, 1))
        self.assertEqual(self.memo.recall_volume(_Shape("new")), 10.0)  # the revision signature reads it

    def test_single_solid_result_skips_the_sliver_measurement(self):
        shape = _Shape("one")
        obj = self.cut(shape)
        self.assertEqual(self.handlers._drop_slivers(self.ctx(), obj, "Part::Cut", ()), (obj, None))
        self.assertEqual(shape.measured, 0)

    def test_multi_solid_inverted_check_reads_each_solid(self):
        solids = [_Shape("a", volume=1.0), _Shape("b", volume=-1.0)]
        shape = types.SimpleNamespace(Solids=solids, Faces=["f"] * 12)
        self.assertTrue(self.handlers._inverted(shape))


class EarlyRefineToleranceTest(_Base):
    def test_inflated_refine_is_dropped_before_validation(self):
        refined = _Shape("refined", tolerance=3.1e7)
        operand = types.SimpleNamespace(Shape=_Shape("op", tolerance=9.3))
        obj = self.cut(refined, refine=True)
        obj.recompute = mock.Mock()
        self.assertEqual(self.handlers._refine_inflated_early(obj, (operand,)), 3.1e7)
        self.assertIs(obj.Refine, False)
        self.assertIs(obj.RefineIntent, True)  # BUG-2478: a later rebuild refines again when it is sound
        self.assertEqual(refined.asked, 0)  # never validated
        obj.recompute.assert_called_once_with()

    def test_sound_refine_is_left_alone(self):
        refined = _Shape("refined", tolerance=1e-6)
        obj = self.cut(refined, refine=True)
        obj.recompute = mock.Mock()
        operand = types.SimpleNamespace(Shape=_Shape("op", tolerance=1e-6))
        self.assertIsNone(self.handlers._refine_inflated_early(obj, (operand,)))
        self.assertIs(obj.Refine, True)

    def test_failed_recompute_is_left_to_the_ladder(self):
        obj = self.cut(_Shape("x", tolerance=3.1e7), refine=True, state=("Invalid",))
        obj.recompute = mock.Mock()
        operand = types.SimpleNamespace(Shape=_Shape("op", tolerance=9.3))
        self.assertIsNone(self.handlers._refine_inflated_early(obj, (operand,)))
        self.assertIs(obj.Refine, True)

    def test_off_surface_refine_is_left_to_the_bug219_check(self):
        refined = _Shape("refined", tolerance=0.06)
        obj = self.cut(refined, refine=True)
        obj.recompute = mock.Mock()
        operand = types.SimpleNamespace(Shape=_Shape("op", tolerance=1e-7))
        with mock.patch.object(self.handlers, "_overrun_faces", return_value=[3]):
            self.assertIsNone(self.handlers._refine_inflated_early(obj, (operand,)))
        self.assertIs(obj.Refine, True)  # the ladder's off-surface check reports it, as before BUG-2185

    def test_evidence_matches_the_late_check(self):
        obj = self.cut(_Shape("unrefined", tolerance=207.8))
        self.assertEqual(self.handlers._refine_kept_unrefined(self.ctx(), obj, 3.1e7),
                         {"refined_max_tolerance_mm": 3.1e7, "max_tolerance_mm": 207.8})

    def test_refine_that_did_not_raise_the_tolerance_is_restored(self):
        obj = self.cut(_Shape("unrefined", tolerance=5e7))
        with mock.patch.object(self.handlers, "_recompute") as recompute:
            self.assertIsNone(self.handlers._refine_kept_unrefined(self.ctx(), obj, 3.1e7))
        self.assertIs(obj.Refine, True)
        recompute.assert_called_once()


class WorkerOperandVolumeTest(_Base):
    """Round 3 item 3: the worker measures an operand's Volume once, or not at all when the host knew it."""

    def test_cut_invariant_reads_the_inverted_check_volume(self):
        from foamcad.cad import offload_compute
        base, tool = _Shape("base", volume=10.0), _Shape("tool", volume=2.0)
        self.assertFalse(self.handlers._inverted(base))
        self.assertEqual(offload_compute.invariants("Part::Cut", [base, tool], 8.0, 0.0), {"volume_le_base": True})
        self.assertEqual(base.measured, 1)

    def test_host_volume_is_staged_with_the_task(self):
        import tempfile
        from foamcad.cad import offload_tasks
        base, tool = _Shape("base", volume=10.0), _Shape("tool", volume=2.0)
        self.memo.remember_volume(base, 10.0)
        for shape in (base, tool):
            shape.exportBinary = lambda path: open(path, "wb").close()
        document = types.SimpleNamespace(getObject=lambda name: types.SimpleNamespace(
            Shape={"Base": base, "Tool": tool}[name]))
        task = offload_tasks.ShapeTask("CAD.BOOLEAN.CUT", "Part::Cut", "Base", ["Tool"])
        with tempfile.TemporaryDirectory() as directory,                 mock.patch.object(offload_tasks.OPERANDS, "lookup", return_value=None),                 mock.patch.object(offload_tasks.OPERANDS, "remember"):
            offload_tasks.write_snapshot(document, task, directory)
            with open(f"{directory}/{offload_tasks.TASK_FILE}", encoding="utf-8") as handle:
                staged = offload_tasks.ShapeTask.from_json(handle.read())
        self.assertEqual(staged.params, {"operand_volumes": {"Base": 10.0}})  # the tool was never measured here
        self.assertEqual(base.measured, 0)


class WorkerValidityOnceTest(_Base):
    """Round 3 items 1/3: the worker checks each shape once, skips trusted operand faces, and keeps the unrefined
    Boolean for a dropped refine."""

    def shapes(self):
        plain, refined = _Shape("plain"), _Shape("refined")
        plain.removeSplitter = lambda: refined
        for shape in (plain, refined):
            shape.trusted_with = []
            shape.isValid = (lambda s: lambda *trusted: (s.trusted_with.append(trusted), s.valid)[1])(shape)
        base = _Shape("base")
        base.cut = lambda tools, gap: plain
        return base, plain, refined

    def test_a_kept_refine_checks_only_the_refined_shape(self):
        from foamcad.cad import fuzzy_boolean
        base, plain, refined = self.shapes()
        kept = []
        result = fuzzy_boolean.compute(base, [_Shape("tool")], "Cut", 0.0, True, unrefined=kept, trusted=[base])
        self.assertIs(result, refined)
        self.assertEqual(kept, [plain])
        self.assertEqual((plain.trusted_with, refined.trusted_with), ([], [([base],)]))
        self.assertTrue(self.stack.known_valid(refined))
        self.assertEqual((plain.measured, refined.measured), (1, 1))  # each Volume once (inside-out + refine test)

    def test_a_dropped_refine_checks_the_unrefined_shape_then(self):
        from foamcad.cad import fuzzy_boolean
        base, plain, refined = self.shapes()
        refined.valid = False
        notes = []
        result = fuzzy_boolean.compute(base, [_Shape("tool")], "Cut", 0.0, True, notes=notes, trusted=[base])
        self.assertIs(result, plain)
        self.assertEqual(plain.trusted_with, [([base],)])
        self.assertTrue(notes and self.stack.known_valid(plain))

    def test_a_refine_the_caller_drops_is_never_validated(self):
        from foamcad.cad import fuzzy_boolean
        base, plain, refined = self.shapes()
        result = fuzzy_boolean.compute(base, [_Shape("tool")], "Cut", 0.0, True, keep_refined=lambda r, p: False)
        self.assertIs(result, plain)
        self.assertEqual((plain.trusted_with, refined.trusted_with), ([], []))  # the caller validates `plain` once

    def test_an_invalid_unrefined_result_is_refined_unguarded_as_before(self):
        from foamcad.cad import fuzzy_boolean
        base, plain, refined = self.shapes()
        plain.valid = refined.valid = False
        self.assertIs(fuzzy_boolean.compute(base, [_Shape("tool")], "Cut", 0.0, True), refined)

    def test_without_trusted_operands_the_full_check_runs(self):
        from foamcad.cad import fuzzy_boolean
        base, plain, refined = self.shapes()
        fuzzy_boolean.compute(base, [_Shape("tool")], "Cut", 0.0, True)
        self.assertEqual((plain.trusted_with, refined.trusted_with), ([], [()]))


class LocalFaceScanTest(_Base):
    """Round 4 item 1: per-face scans measure the faces a Boolean made; faces taken unchanged (same TShape and
    location) from a body measured before are read back, with the same verdict."""

    def test_only_new_faces_are_measured_and_the_verdict_is_the_full_one(self):
        from foamcad.cad import fuzzy_boolean
        base = _Shape("base")
        base.Faces[2].area = 1.0  # a thin face the base already had (width 0.05)
        self.assertEqual(fuzzy_boolean.thin_faces(base, 1.0), ["Face3"])
        result = _Shape("result")
        result.Faces = base.Faces[:5] + [_Face("new", area=2.0)]  # five faces unchanged, one made by the Boolean
        before = [f.measured for f in result.Faces]
        self.assertEqual(fuzzy_boolean.thin_faces(result, 1.0), ["Face3", "Face6"])
        self.assertEqual([f.measured - b for f, b in zip(result.Faces, before)], [0, 0, 0, 0, 0, 1])

    def test_a_large_body_is_measured_on_threads_with_the_same_answer(self):
        from foamcad.cad import fuzzy_boolean
        in_turn, body = _Shape("in turn"), _Shape("threaded")
        body.Faces[2].area = in_turn.Faces[2].area = 1.0
        widths = fuzzy_boolean.face_widths(in_turn)
        fuzzy_boolean.face_fact(body.Faces[0], "width", lambda _face: widths[0])     # known: not measured again
        with mock.patch.object(fuzzy_boolean, "THREADED_FACES", 6), \
                mock.patch("foamcad.cad.occt_threads.side_by_side",
                           side_effect=lambda *calls: [call() for call in calls]) as threads:
            self.assertEqual(fuzzy_boolean.face_widths(body), widths)
        self.assertEqual(len(threads.call_args.args), 5)
        self.assertEqual([f.measured for f in body.Faces], [0, 1, 1, 1, 1, 1])

    def test_widths_cross_to_the_worker_and_back(self):
        from foamcad.cad import fuzzy_boolean
        host = _Shape("base")
        fuzzy_boolean.face_widths(host)
        widths = fuzzy_boolean.known_face_widths(host)
        self.assertEqual(widths, [5.0] * 6)
        fuzzy_boolean._FACES.clear()  # the worker: a new process reading the same faces back
        fuzzy_boolean._SHAPES.clear()
        worker = _Shape("reread")
        fuzzy_boolean.seed_face_widths(worker, widths)
        self.assertEqual(fuzzy_boolean.thin_faces(worker, 6.0), [f"Face{i}" for i in range(1, 7)])
        self.assertEqual(sum(f.measured for f in worker.Faces), 0)
        self.assertIsNone(fuzzy_boolean.known_face_widths(_Shape("never measured")))

    def test_a_recomputed_object_shape_is_known_by_partner(self):
        from foamcad.cad import fuzzy_boolean
        first = _Shape("body")
        fuzzy_boolean.face_widths(first)
        relocated = _Shape("body")  # same TShape, a new location: its faces are not isSame the measured ones
        relocated.Faces = [_Face(("moved", i)) for i in range(6)]
        self.assertEqual(fuzzy_boolean.known_face_widths(relocated), [5.0] * 6)
        self.assertEqual(sum(f.measured for f in relocated.Faces), 0)

    def test_refine_guard_is_the_commit_rule_bound(self):
        from foamcad.cad import tolerance_health
        shape = types.SimpleNamespace(BoundBox=types.SimpleNamespace(DiagonalLength=100.0))
        for refined, inherited in ((1.0, 0.02), (2.5, 0.02), (0.005, 0.0), (0.02, 0.0)):
            self.assertEqual(self.handlers.refine_inflated(refined, inherited, 100.0),
                             refined > tolerance_health.bound(shape, inherited), (refined, inherited))


if __name__ == "__main__":
    unittest.main()
