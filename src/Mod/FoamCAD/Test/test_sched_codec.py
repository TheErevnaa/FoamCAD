"""Plain-CPython tests of the scheduler result/command codec (PLAN-019 P3 step 1). Pure data, no FoamApp."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.facade import Actor, Command, CommandResult, ExecutionMode, Source  # noqa: E402
from foamcad.facade import result_codec as rc  # noqa: E402
from foamcad.facade.envelope import EntityRef, LifecycleState, Quantity  # noqa: E402


class CodecTests(unittest.TestCase):
    def roundtrip(self, value):
        return rc.decode(json.loads(json.dumps(rc.encode(value))))

    def test_scalars_and_containers(self):
        for value in (None, True, 3, 2.5, "x", [1, [2, 3]], {"a": {"b": 1}}, (1, 2), {1, 2}, frozenset({"a"}),
                      b"\x00\xff", {1: "a", "$k": 2}):
            self.assertEqual(self.roundtrip(value), value)

    def test_tuple_and_set_keep_their_type(self):
        self.assertIsInstance(self.roundtrip((1, 2)), tuple)
        self.assertIsInstance(self.roundtrip({1}), set)
        self.assertIsInstance(self.roundtrip(frozenset({1})), frozenset)

    def test_quantity_and_enum(self):
        self.assertEqual(self.roundtrip(Quantity(3.0, "mm")), Quantity(3.0, "mm"))
        self.assertIs(self.roundtrip(LifecycleState.COMMITTED), LifecycleState.COMMITTED)

    def test_result_roundtrip_is_equal(self):
        result = CommandResult(status=LifecycleState.COMMITTED, command_id="c1", message="ok",
                               history=(LifecycleState.PLANNED, LifecycleState.COMMITTED),
                               warnings=["w"], timings={"handler_s": 0.5})
        back = rc.decode_result(json.loads(json.dumps(rc.encode_result(result))))
        self.assertTrue(rc.result_equal(result, back))
        self.assertEqual(back.history, result.history)

    def test_unknown_type_is_counted_not_silent(self):
        before = rc.Lossy.count
        rc.encode(object())
        self.assertEqual(rc.Lossy.count, before + 1)


class RenameDocumentTests(unittest.TestCase):
    def test_enums_keep_their_type(self):
        # BUG-2216 renamer: LifecycleState is a str enum; turning it into a plain str broke `.status.value`.
        from foamcad.sched.adopt import rename_document
        self.assertIs(rename_document(LifecycleState.COMMITTED, "snap", "Doc"), LifecycleState.COMMITTED)
        out = rename_document({"m": "snap#Box.Face1", "s": LifecycleState.FAILED}, "snap", "Doc")
        self.assertEqual(out["m"], "Doc#Box.Face1")
        self.assertIs(out["s"], LifecycleState.FAILED)

    def test_the_fast_path_gives_the_generic_walk_s_output(self):
        # BUG-2577: exact scalars, strings, lists and dicts skip the generic checks; everything else, and every
        # name-bearing string at any depth, must come out as the generic walk (the pre-BUG-2577 code) made it.
        import dataclasses
        import enum
        from foamcad.facade.envelope import OperationArtifact
        from foamcad.sched.adopt import _rename_other, rename_document

        def generic(value, old, new):  # the pre-BUG-2577 rename_document, recursing into itself only
            if isinstance(value, enum.Enum):
                return value
            if isinstance(value, str):
                return value.replace(old, new)
            if isinstance(value, dict):
                return {k: generic(v, old, new) for k, v in value.items()}
            if isinstance(value, list):
                return [generic(v, old, new) for v in value]
            if isinstance(value, tuple):
                return tuple(generic(v, old, new) for v in value)
            if dataclasses.is_dataclass(value) and not isinstance(value, type):
                changes = {f.name: generic(getattr(value, f.name), old, new) for f in dataclasses.fields(value)}
                try:
                    return dataclasses.replace(value, **changes)
                except TypeError:
                    return value
            return value

        class Text(str):
            pass

        class Level(enum.IntEnum):
            LOW = 1

        def shape(v):  # the value with every node's exact type, so a str subclass or a lost tuple shows
            if isinstance(v, dict):
                return ("dict", type(v), {k: shape(x) for k, x in v.items()})
            if isinstance(v, (list, tuple)):
                return (type(v), [shape(x) for x in v])
            if dataclasses.is_dataclass(v) and not isinstance(v, type):
                return (type(v), {f.name: shape(getattr(v, f.name)) for f in dataclasses.fields(v)})
            return (type(v), v)

        value = {
            "message": "snap_w0_0#Box.Face1 moved", "n": 3, "x": 2.5, "ok": True, "none": None,
            "comb": [[1.0, 2.0, 3.0, 0.0, 0.0, 0.1]] * 4,
            "nested": [{"ref": "snap_w0_0#Box.Edge2", "deep": [("snap_w0_0", 1), {"k": ["snap_w0_0.Body"]}]}],
            "artifacts": [OperationArtifact(kind="curve_analysis", path="snap_w0_0/x",
                                            payload={"target": "snap_w0_0#Pavilion", "edges": [{"edge": 1}]})],
            "refs": (EntityRef("object", "snap_w0_0#Box"),),
            "status": LifecycleState.COMMITTED, "level": Level.LOW, "sub": Text("snap_w0_0#Sub"),
            "set": {"snap_w0_0"}, "snap_w0_0 key": "kept key",
        }
        for old, new in (("snap_w0_0", "Doc"), ("absent", "Doc")):
            with self.subTest(old=old):
                fast, slow = rename_document(value, old, new), generic(value, old, new)
                self.assertEqual(fast, slow)
                self.assertEqual(shape(fast), shape(slow))
                self.assertEqual(shape(_rename_other(value, old, new)), shape(slow))
        out = rename_document(value, "snap_w0_0", "Doc")
        self.assertEqual(out["nested"][0]["deep"][1]["k"], ["Doc.Body"])
        self.assertEqual(out["artifacts"][0].payload["target"], "Doc#Pavilion")
        self.assertEqual(out["refs"][0].identifier, "Doc#Box")
        self.assertIs(out["status"], LifecycleState.COMMITTED)


class SchedulerNamesMasterTests(unittest.TestCase):
    """BUG-2216: refusal/result/failure text from a worker replica names the master document."""

    def _run(self, report_factory):
        import types
        from foamcad.facade import Actor, Command, Source
        from foamcad.sched.scheduler import Scheduler
        from foamcad.sched.tasks import Receipt, Task, Priority
        from foamcad.semantic.ids import new_revision_id

        class Ex:
            capacity = 1
            def bind(self, s): pass
            def start(self, t, n): pass
            def settled(self, *a): pass
            def discard(self, *a): pass
            def merge_function(self, *a): return None

        class Fac:
            document = types.SimpleNamespace(Name="Master")
            head = "r"
            journal = None
            def adopt_remote(self, command, result, outcome, merge=None):
                self.seen = result
                return result

        fac = Fac()
        sched = Scheduler(fac, Ex())
        cmd = Command(command_id="X", actor=Actor.USER, source=Source.GUI, expected_revision=new_revision_id(),
                      idempotency_key="k", params={})
        rec = Receipt(cmd)
        task = Task(command=cmd, footprint=None, priority=Priority.USER, seq=1, kind="routed", receipt=rec)
        sched._running.append(task)
        sched.on_report(task.task_id, report_factory())
        return fac, rec

    def test_done_result_message_is_renamed(self):
        from foamcad.sched.scheduler import ExecutorReport
        res = CommandResult(status=LifecycleState.FAILED, command_id="X", message="no face snap_w0_0#Block.Face1")
        fac, _ = self._run(lambda: ExecutorReport("done", rc.encode_result(res), {"doc_name": "snap_w0_0"}))
        self.assertEqual(fac.seen.message, "no face Master#Block.Face1")

    def test_failure_detail_is_renamed(self):
        from foamcad.sched.scheduler import ExecutorReport
        _, rec = self._run(lambda: ExecutorReport("error", outcome={"doc_name": "snap_w0_0"},
                                                  detail="KeyError: snap_w0_0#Block"))
        self.assertEqual(rec.detail, "KeyError: Master#Block")

if __name__ == "__main__":
    unittest.main()
