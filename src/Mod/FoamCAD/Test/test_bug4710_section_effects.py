# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4710 (plain CPython): with shadows on, a section view was drawn unclipped; with ambient occlusion on, the
cut face carried dark lines. Coin's shadow pass ignores the view's clip plane, and the ambient-occlusion depth pass,
clipped as the view is, held the model alone: the cut solid was open in it, so the occlusion of its inside showed on
the cut face. Now the rig reads the section's clip planes and caps (`nodes.section_nodes`), the depth pass draws the
caps a step inside the kept side, and shadows step aside while a view has a section."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.scene_fx import nodes, rig  # noqa: E402

CLIP = "SoClipPlane"


class Plane:
    def __init__(self, normal):
        self.normal = normal

    def getValue(self):  # noqa: N802 - Coin API
        return mock.Mock(getNormal=lambda: mock.Mock(getValue=lambda: self.normal))


class Field:
    def __init__(self, value=None):
        self.value, self.sets = value, 0

    def getValue(self):  # noqa: N802
        return self.value

    def setValue(self, *value):  # noqa: N802
        self.value, self.sets = value, self.sets + 1


class Node:
    _next = [0x1000]

    def __init__(self, name="", kind="", on=True):
        self.this = Node._next[0]
        Node._next[0] += 16
        self.name, self.kind, self.refs = name, kind, 0
        self.on, self.plane, self.translation = Field(on), Plane((0.0, 1.0, 0.0)), Field()

    def getName(self):  # noqa: N802
        return mock.Mock(getString=lambda: self.name)

    def isOfType(self, kind):  # noqa: N802
        return self.kind == kind

    def ref(self):
        self.refs += 1

    def unref(self):
        self.refs -= 1


class Group(Node):
    def __init__(self, children=()):
        super().__init__()
        self.children = list(children)
        self.rebuilt = 0

    def getNumChildren(self):  # noqa: N802
        return len(self.children)

    def getChild(self, i):  # noqa: N802
        return self.children[i]

    def findChild(self, node):  # noqa: N802
        return self.children.index(node)

    def removeAllChildren(self):  # noqa: N802
        self.rebuilt += 1
        self.children = []

    def addChild(self, node):  # noqa: N802
        self.children.append(node)


class Parts:
    def __init__(self, before, model, after=()):
        self.slot = Node("FoamCADShadows")
        self.root = Group(list(before) + [self.slot] + list(after))
        self.objects = Group(model)

    def valid(self):
        return True

    def slot_index(self):
        return self.root.findChild(self.slot)


def fake_coin():
    clip_class = mock.Mock()
    clip_class.getClassTypeId = lambda: CLIP
    return mock.Mock(SoClipPlane=clip_class)


BOX = (0.0, 0.0, 0.0, 300.0, 400.0, 0.0)   # diagonal 500


class SectionEffects(unittest.TestCase):
    def setUp(self):
        self.model = [Node("Body%d" % i) for i in range(3)]
        self.cap = Node(nodes.SECTION_CAP)
        self.clip = Node(kind=CLIP)                  # the Section View panel's manipulator is a clip plane too
        self.off = Node(kind=CLIP, on=False)         # a stock plane the user switched off
        self.late = Node(kind=CLIP)                  # after the model: clips nothing of it
        self.patches = [mock.patch.object(nodes, "coin", fake_coin),
                        mock.patch.object(nodes, "_skipped_roots", return_value=set())]
        for patch in self.patches:
            patch.start()
        self.view = object()
        self.mirrors = rig._Mirrors.__new__(rig._Mirrors)   # no pivy: the groups are stand-ins
        self.mirrors.casters, self.mirrors.ao, self.mirrors.caster_scene = Group(), Group(), Group()
        self.mirrors.cut, self.mirrors.cut_step, self.mirrors.caps = Group(), Node(), Group()
        self.mirrors.step, self.mirrors.sectioned = (0.0, 0.0, 0.0), False
        self.mirrors.held = {"casters": [], "ao": [], "caps": []}
        rig._MIRRORS[id(self.view)] = self.mirrors

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        rig._MIRRORS.pop(id(self.view), None)

    def parts(self, sectioned=True):
        before = [self.cap, self.clip, self.off, Node("Light")] if sectioned else [self.off, Node("Light")]
        return Parts(before, self.model, [self.late])

    def test_the_section_is_the_clip_planes_on_and_the_caps_ahead_of_the_model(self):
        self.assertEqual(nodes.section_nodes(self.parts()), ([self.clip], [self.cap]))
        self.assertEqual(nodes.section_nodes(self.parts(sectioned=False)), ([], []))

    def sync(self, parts, box=BOX):
        return rig.mirrors_of(self.view, parts, None, nodes.section_nodes(parts), box)

    def test_the_ao_pass_draws_the_caps_a_step_inside_the_kept_side(self):
        self.sync(self.parts())
        self.assertEqual(self.mirrors.ao.children, [self.mirrors.cut] + self.model)
        self.assertEqual(self.mirrors.caps.children, [self.cap])
        self.assertEqual(self.mirrors.cut_step.translation.value, (0.0, rig.CAP_STEP * 500.0, 0.0))
        self.assertEqual(self.mirrors.casters.children, self.model)   # the shadow pass is not given the cut

    def test_a_standing_section_rebuilds_and_sets_nothing(self):
        parts = self.parts()
        self.sync(parts)
        self.sync(parts)
        self.assertEqual((self.mirrors.ao.rebuilt, self.mirrors.caps.rebuilt), (1, 1))
        self.assertEqual(self.mirrors.cut_step.translation.sets, 1)   # a field set again redraws the view

    def test_a_cap_made_again_replaces_the_old_one(self):
        parts = self.parts()
        self.sync(parts)
        again = Node(nodes.SECTION_CAP)
        parts.root.children[0] = again
        self.sync(parts)
        self.assertEqual(self.mirrors.caps.children, [again])
        self.assertEqual(self.mirrors.ao.rebuilt, 1)                  # the pass's own list did not change

    def test_a_cleared_section_leaves_the_model_alone_in_the_pass(self):
        self.sync(self.parts())
        self.sync(self.parts(sectioned=False))
        self.assertEqual(self.mirrors.ao.children, self.model)
        self.assertEqual((self.mirrors.caps.children, self.mirrors.held["caps"]), ([], []))

    def test_a_clip_without_caps_adds_nothing_to_the_pass(self):
        parts = Parts([self.clip], self.model)
        self.assertEqual(nodes.section_nodes(parts), ([self.clip], []))
        self.sync(parts)
        self.assertEqual(self.mirrors.ao.children, self.model)

    def test_release_lets_go_of_the_caps(self):
        self.sync(self.parts())
        self.mirrors.release()
        self.assertEqual((self.mirrors.caps.children, self.mirrors.ao.children), ([], []))


if __name__ == "__main__":
    unittest.main()
