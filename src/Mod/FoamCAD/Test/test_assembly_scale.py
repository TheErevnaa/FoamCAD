"""Unit coverage for CAD.ASSEMBLY.LIGHTWEIGHT / SUPPRESS.COMPONENT / LARGE_MODE (plain CPython).

AS-8 / UX-0.9: per-component lightweight and suppress, and the large-assembly mode that applies
lightweight above a threshold with a notice. The exact definition is always kept and restored.
"""

from __future__ import annotations

import json
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import assembly_scale as scale  # noqa: E402
from foamcad.facade import params as declared  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


class Pose(tuple):
    def isSame(self, other, _tolerance):
        return self == other


class Obj:
    def __init__(self, name, type_id="Part::Feature"):
        self.Name = self.Label = name
        self.TypeId = type_id
        self.Group = []
        self.Visibility = True
        self.Shape = None
        self.Placement = Pose(("placement", name))
        self.purged = 0

    def isDerivedFrom(self, kind):
        return kind == self.TypeId

    def addProperty(self, _type, name, _group, _doc, _flags=0):
        setattr(self, name, "")

    def purgeTouched(self):
        self.purged += 1


class Link(Obj):
    def __init__(self, name, source):
        super().__init__(name, "App::Link")
        self.LinkedObject = source


class Joint(Obj):
    def __init__(self, name, ref1, ref2, suppressed=False):
        super().__init__(name, "App::FeaturePython")
        self.Reference1 = (ref1, ["Face1"])
        self.Reference2 = (ref2, ["Face2"])
        self.Suppressed = suppressed


class Doc:
    Name = "Test"

    def __init__(self):
        self.Objects = []

    def add(self, obj):
        self.Objects.append(obj)
        obj.Document = self
        return obj

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def addObject(self, type_id, name):
        return self.add(Obj(name, type_id))

    def removeObject(self, name):
        self.Objects.remove(self.getObject(name))


def context(doc, operation, **params):
    command = Command(operation, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION),
                      operation + "-test", params)
    return HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                          regions=types.SimpleNamespace(), policy=types.SimpleNamespace(),
                          document=doc)


def geometry_error():
    from foamcad.cad.handlers import GeometryError
    return GeometryError


class ScaleTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()
        self.part_a = self.doc.add(Obj("PartA"))
        self.part_b = self.doc.add(Obj("PartB"))
        self.assembly = self.doc.add(Obj("Assembly", "Assembly::AssemblyObject"))
        self.joints = self.doc.add(Obj("Joints", "Assembly::JointGroup"))
        self.links = [self.doc.add(Link("L%d" % i, self.part_a if i < 3 else self.part_b))
                      for i in range(5)]
        self.assembly.Group = [*self.links, self.joints]
        for original, patch in (("_bbox_of", lambda src: (0.0, 0.0, 0.0, 10.0, 20.0, 30.0)),
                                ("_box_shape", lambda bbox: ("box", tuple(bbox)))):
            previous = getattr(scale, original)
            setattr(scale, original, patch)
            self.addCleanup(setattr, scale, original, previous)

    def run_op(self, operation, **params):
        ctx = context(self.doc, operation, assembly="Assembly", **params)
        scale.HANDLERS[operation](ctx)
        return ctx

    def payload(self, ctx):
        return ctx.artifacts[-1].payload

    # ------------------------------------------------------------ lightweight
    def test_lightweight_swaps_to_a_shared_proxy_and_keeps_the_exact_source(self):
        ctx = self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0", "L1", "L2", "L3"])
        proxies = {link.LinkedObject.Name for link in self.links[:4]}
        self.assertEqual(len(proxies), 2)  # one proxy per distinct source, not per occurrence
        self.assertEqual(self.links[0].LinkedObject, self.links[1].LinkedObject)
        self.assertIs(self.links[4].LinkedObject, self.part_b)  # untargeted
        self.assertEqual(scale.exact_source_name(self.links[0]), "PartA")
        self.assertTrue(scale.is_lightweight(self.links[3]))
        self.assertFalse(scale.is_lightweight(self.links[4]))
        proxy = self.links[0].LinkedObject
        self.assertEqual(proxy.Shape, ("box", (0.0, 0.0, 0.0, 10.0, 20.0, 30.0)))
        self.assertFalse(proxy.Visibility)
        self.assertEqual(proxy.Placement, self.part_a.Placement)
        self.assertEqual(self.payload(ctx)["changed"], ["L0", "L1", "L2", "L3"])

    def test_exact_restores_the_original_source_and_is_idempotent(self):
        self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0", "L3"])
        ctx = self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0", "L3", "L4"], enabled=False)
        self.assertIs(self.links[0].LinkedObject, self.part_a)
        self.assertIs(self.links[3].LinkedObject, self.part_b)
        self.assertFalse(scale.is_lightweight(self.links[0]))
        self.assertEqual(self.payload(ctx)["changed"], ["L0", "L3"])
        self.assertEqual(self.payload(ctx)["unchanged"], ["L4"])
        again = self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0"], enabled=False)
        self.assertEqual(self.payload(again)["changed"], [])

    def test_a_stale_proxy_is_refreshed_when_the_source_box_changed(self):
        self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0"])
        proxy = self.links[0].LinkedObject
        scale._bbox_of = lambda src: (0.0, 0.0, 0.0, 50.0, 20.0, 30.0)
        self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L1"])
        self.assertIs(self.links[1].LinkedObject, proxy)
        self.assertEqual(proxy.Shape[1][3], 50.0)

    def test_lightweight_refusals_are_actionable(self):
        with self.assertRaisesRegex(geometry_error(), "targets"):
            self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT")
        with self.assertRaisesRegex(geometry_error(), "not a direct occurrence|not an occurrence"):
            self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["PartA"])
        with self.assertRaisesRegex(geometry_error(), "true or false"):
            self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0"], enabled="yes")
        self.links[0].LinkedObject = None
        with self.assertRaisesRegex(geometry_error(), "no linked definition"):
            self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0"])

    def test_restore_refuses_when_the_exact_source_was_deleted(self):
        self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0"])
        self.doc.Objects.remove(self.part_a)
        with self.assertRaisesRegex(geometry_error(), "PartA"):
            self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0"], enabled=False)

    # ---------------------------------------------------------------- suppress
    def test_suppress_hides_and_suppresses_only_its_joints_then_restores(self):
        j1 = self.doc.add(Joint("J1", self.links[0], self.links[1]))
        j2 = self.doc.add(Joint("J2", self.links[1], self.links[2]))
        j3 = self.doc.add(Joint("J3", self.links[1], self.links[3], suppressed=True))  # user's own
        self.joints.Group = [j1, j2, j3]
        self.run_op("CAD.ASSEMBLY.SUPPRESS.COMPONENT", targets=["L1"])
        self.assertFalse(self.links[1].Visibility)
        self.assertTrue(scale.is_suppressed(self.links[1]))
        self.assertEqual((j1.Suppressed, j2.Suppressed, j3.Suppressed), (True, True, True))
        ctx = self.run_op("CAD.ASSEMBLY.SUPPRESS.COMPONENT", targets=["L1"], suppressed=False)
        self.assertTrue(self.links[1].Visibility)
        self.assertFalse(scale.is_suppressed(self.links[1]))
        self.assertEqual((j1.Suppressed, j2.Suppressed, j3.Suppressed), (False, False, True))
        self.assertEqual(self.payload(ctx)["changed"], ["L1"])

    def test_unsuppress_keeps_a_component_hidden_that_was_hidden_before(self):
        self.links[2].Visibility = False
        self.run_op("CAD.ASSEMBLY.SUPPRESS.COMPONENT", targets=["L2"])
        self.run_op("CAD.ASSEMBLY.SUPPRESS.COMPONENT", targets=["L2"], suppressed=False)
        self.assertFalse(self.links[2].Visibility)

    def test_the_grounded_component_cannot_be_suppressed(self):
        ground = self.doc.add(Obj("GroundedJoint", "App::FeaturePython"))
        ground.ObjectToGround = self.links[0]
        ground.Suppressed = False
        self.joints.Group = [ground]
        with self.assertRaisesRegex(geometry_error(), "grounded"):
            self.run_op("CAD.ASSEMBLY.SUPPRESS.COMPONENT", targets=["L0"])

    def test_suppress_can_be_combined_with_lightweight(self):
        self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L3"])
        self.run_op("CAD.ASSEMBLY.SUPPRESS.COMPONENT", targets=["L3"])
        self.run_op("CAD.ASSEMBLY.SUPPRESS.COMPONENT", targets=["L3"], suppressed=False)
        self.assertTrue(scale.is_lightweight(self.links[3]))

    # -------------------------------------------------------------- large mode
    def test_large_mode_below_threshold_changes_nothing_and_says_so(self):
        ctx = self.run_op("CAD.ASSEMBLY.LARGE_MODE", threshold=5)  # 5 occurrences: not above 5
        state = scale.large_mode_state(self.assembly)
        self.assertFalse(state["active"])
        self.assertEqual(state["count"], 5)
        self.assertFalse(any(scale.is_lightweight(link) for link in self.links))
        self.assertEqual(self.payload(ctx)["notice"], "")

    def test_large_mode_above_threshold_applies_lightweight_and_posts_a_notice(self):
        self.run_op("CAD.ASSEMBLY.SUPPRESS.COMPONENT", targets=["L4"])
        ctx = self.run_op("CAD.ASSEMBLY.LARGE_MODE", threshold=3)
        state = scale.large_mode_state(self.assembly)
        self.assertTrue(state["active"])
        self.assertEqual((state["count"], state["threshold"]), (5, 3))
        self.assertEqual(state["applied"], ["L0", "L1", "L2", "L3"])  # the suppressed one is skipped
        self.assertTrue(all(scale.is_lightweight(link) for link in self.links[:4]))
        notice = self.payload(ctx)["notice"]
        self.assertIn("5 components", notice)
        self.assertIn("3", notice)
        self.assertIn("lightweight", notice.lower())
        self.assertEqual(scale.large_mode_notice(self.assembly), notice)

    def test_large_mode_off_restores_only_what_it_applied(self):
        self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0"])  # the user's own choice
        self.run_op("CAD.ASSEMBLY.LARGE_MODE", threshold=3)
        self.assertEqual(scale.large_mode_state(self.assembly)["applied"], ["L1", "L2", "L3", "L4"])
        self.run_op("CAD.ASSEMBLY.LARGE_MODE", enabled=False)
        self.assertTrue(scale.is_lightweight(self.links[0]))
        self.assertFalse(any(scale.is_lightweight(link) for link in self.links[1:]))
        self.assertFalse(scale.large_mode_state(self.assembly)["active"])
        self.assertEqual(scale.large_mode_notice(self.assembly), "")

    def test_large_mode_threshold_must_be_a_positive_integer(self):
        for bad in (0, -1, 2.5, "many", True):
            with self.assertRaisesRegex(geometry_error(), "threshold"):
                self.run_op("CAD.ASSEMBLY.LARGE_MODE", threshold=bad)

    def test_large_mode_counts_occurrences_in_nested_assemblies(self):
        sub = self.doc.add(Obj("Sub", "Assembly::AssemblyObject"))
        inner = [self.doc.add(Link("S%d" % i, self.part_a)) for i in range(3)]
        sub.Group = list(inner)
        self.assembly.Group.append(sub)
        self.run_op("CAD.ASSEMBLY.LARGE_MODE", threshold=7)
        self.assertEqual(scale.large_mode_state(self.assembly)["count"], 8)
        self.assertTrue(all(scale.is_lightweight(link) for link in inner))

    def test_bug4824_a_change_of_many_parts_reads_each_joint_a_fixed_number_of_times(self):
        """Large mode on 1,000 parts and 999 joints took 40 s: every part went through every joint, twice."""
        reads = []

        class Counted(Joint):
            Reference1 = property(lambda self: (reads.append(self.Name), self._first)[1],
                                  lambda self, value: setattr(self, "_first", value))

        def joints(count):
            part = self.doc.getObject("PartA")
            assembly = self.doc.add(Obj("Row%d" % count, "Assembly::AssemblyObject"))
            links = [self.doc.add(Link("R%d_%d" % (count, i), part)) for i in range(count)]
            group = self.doc.add(Obj("Joints%d" % count, "Assembly::JointGroup"))
            group.Group = [self.doc.add(Counted("J%d_%d" % (count, i), a, b))
                           for i, (a, b) in enumerate(zip(links, links[1:]))]
            assembly.Group = [*links, group]
            return assembly, links

        per_joint = []
        for count in (10, 40):
            assembly, links = joints(count)
            names = [link.Name for link in links]
            del reads[:]
            for operation, params in (("CAD.ASSEMBLY.LARGE_MODE", {"threshold": 3}),
                                      ("CAD.ASSEMBLY.LIGHTWEIGHT", {"enabled": False, "targets": names}),
                                      ("CAD.ASSEMBLY.LIGHTWEIGHT", {"enabled": True, "targets": names})):
                ctx = context(self.doc, operation, assembly=assembly.Name, **params)
                scale.HANDLERS[operation](ctx)
            self.assertTrue(all(scale.is_lightweight(link) for link in links))
            per_joint.append(len(reads) / (count - 1))
        self.assertLess(per_joint[1], 1.5 * per_joint[0], per_joint)

    def test_bug4824_joints_are_found_by_part(self):
        a, b, c = self.links[:3]
        plain = Joint("Plain", a, b)
        through = Joint("Through", self.assembly, c)
        through.Reference1 = (self.assembly, ["L0.Face1", "L1.Edge2"])
        ground = Obj("Ground", "App::FeaturePython")
        ground.ObjectToGround = c
        index = scale._joints_by_part([plain, through, ground])
        for part in (a, b, c):
            self.assertEqual([j for j in index[part.Name] if j is not ground],
                             [j for j in (plain, through) if scale._sides(j, part)], part.Name)
        self.assertIn(ground, index["L2"])

    def test_summary_counts(self):
        self.run_op("CAD.ASSEMBLY.LIGHTWEIGHT", targets=["L0", "L1"])
        self.run_op("CAD.ASSEMBLY.SUPPRESS.COMPONENT", targets=["L4"])
        self.assertEqual(scale.summary(self.assembly),
                         {"occurrences": 5, "lightweight": 2, "suppressed": 1, "exact": 2})

    # ---------------------------------------------------------------- contract
    def test_operations_are_declared_with_their_parameters(self):
        for operation in scale.HANDLERS:
            self.assertIn(operation, declared.DECLARED, operation)
        self.assertIn("targets", declared.DECLARED["CAD.ASSEMBLY.LIGHTWEIGHT"])
        self.assertIn("threshold", declared.DECLARED["CAD.ASSEMBLY.LARGE_MODE"])
        self.assertIn("suppressed", declared.DECLARED["CAD.ASSEMBLY.SUPPRESS.COMPONENT"])

    def test_state_json_is_plain(self):
        self.run_op("CAD.ASSEMBLY.LARGE_MODE", threshold=3)
        json.loads(getattr(self.assembly, scale.LARGE_PROPERTY))


if __name__ == "__main__":
    unittest.main()
