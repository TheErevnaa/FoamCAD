# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4468 (plain CPython): the first Save's GUI gap (516-530 ms on ERE-3, 539-785 ms on the lead PC) held one
scene-effects sync of the pavilion: `rig.mirrors_of` read every child of ObjectGroup through pivy eight times (three
`getChild` per child in each of two `geometry_nodes` passes, then each mirror group read back by `set_children`),
2910 calls at about 90 us, ~300 ms in one GUI turn (cProfile, lane-c/run17/trace_before4). Now each child is read
once per sync and the private mirror groups are compared with the addresses last set."""
import sys
import unittest
from pathlib import Path
from unittest import mock

from _module_stubs import patch_modules  # noqa: E402 - Test/ is on the path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.scene_fx import nodes, rig  # noqa: E402


class Node:
    _next = [0x1000]

    def __init__(self, name=""):
        self.this = Node._next[0]
        Node._next[0] += 16
        self.name = name
        self.refs = 0

    def getName(self):  # noqa: N802 - Coin API
        return mock.Mock(getString=lambda: self.name)

    def ref(self):
        self.refs += 1

    def unref(self):
        self.refs -= 1


class Group:
    def __init__(self, children=()):
        self.children = list(children)
        self.reads = 0
        self.rebuilt = 0

    def getNumChildren(self):  # noqa: N802
        return len(self.children)

    def getChild(self, i):  # noqa: N802
        self.reads += 1
        return self.children[i]

    def removeAllChildren(self):  # noqa: N802
        self.rebuilt += 1
        self.children = []

    def addChild(self, node):  # noqa: N802
        self.children.append(node)


class Parts:
    def __init__(self, objects):
        self.objects = objects


class SceneSyncReads(unittest.TestCase):
    def setUp(self):
        self.model = [Node("Body%d" % i) for i in range(50)]
        self.grid = Node(nodes.GRID_VIEW)
        self.lamp = Node("Lamp")
        self.objects = Group(self.model + [self.lamp, self.grid])
        self.parts = Parts(self.objects)
        self.skip = mock.patch.object(nodes, "_skipped_roots",
                                      side_effect=lambda doc, transparent: {self.lamp.this} | (
                                          {self.model[0].this} if transparent else set()))
        self.skip.start()
        self.view = object()
        self.mirrors = mock.Mock(casters=Group(), ao=Group(), held={"casters": [], "ao": []})
        rig._MIRRORS[id(self.view)] = self.mirrors

    def tearDown(self):
        self.skip.stop()
        rig._MIRRORS.pop(id(self.view), None)

    def test_one_read_per_child_and_the_same_passes(self):
        roots = nodes.object_roots(self.parts)
        self.assertEqual(self.objects.reads, 52)
        casters = nodes.geometry_nodes(self.parts, None, roots=roots)
        ao = nodes.geometry_nodes(self.parts, None, skip_transparent=True, keep_grid=True, roots=roots)
        self.assertEqual(self.objects.reads, 52)                   # the passes reuse the one read
        self.assertEqual(casters, self.model)                      # no helper, no grid
        self.assertEqual(ao, self.model[1:] + [self.grid])         # no see-through object; the grid kept
        self.assertEqual(nodes.geometry_nodes(self.parts, None), casters)   # alone it reads for itself

    def test_a_sync_reads_each_child_once_and_rebuilds_only_on_change(self):
        rig.mirrors_of(self.view, self.parts, None)
        self.assertEqual(self.objects.reads, 52)                   # was 8 reads per child
        self.assertEqual(self.mirrors.casters.children, self.model)
        self.assertEqual(self.mirrors.ao.children, self.model[1:] + [self.grid])
        self.assertEqual((self.mirrors.casters.reads, self.mirrors.ao.reads), (0, 0))   # no read-back
        rig.mirrors_of(self.view, self.parts, None)
        self.assertEqual((self.mirrors.casters.rebuilt, self.mirrors.ao.rebuilt), (1, 1))  # unchanged: left alone
        added = Node("Box")
        self.objects.children.insert(50, added)
        rig.mirrors_of(self.view, self.parts, None)
        self.assertEqual(self.mirrors.casters.children, self.model + [added])
        self.assertEqual(self.mirrors.casters.rebuilt, 2)

    def test_set_children_without_a_record_still_reads_the_group(self):
        group = Group(self.model[:3])
        self.assertFalse(nodes.set_children(group, self.model[:3]))
        self.assertEqual(group.reads, 3)
        self.assertTrue(nodes.set_children(group, self.model[:2], current=[n.this for n in self.model[:3]]))
        self.assertEqual((group.reads, group.children), (3, self.model[:2]))


class BatchSync(unittest.TestCase):
    """M7 D-B079-8: with 76 open documents a sync of every document read the scene settings of every document once
    per document (N x N) and held the GUI thread for seconds. A batch forgets closed views and updates the watch once."""

    def test_a_sync_of_every_document_updates_the_watch_once(self):
        docs = {"D%d" % i: mock.Mock(Name="D%d" % i) for i in range(5)}
        app = mock.Mock(listDocuments=lambda: docs)
        with patch_modules({"FoamApp": app}), \
                mock.patch.object(rig, "settings_of"), mock.patch.object(rig, "lights_of", return_value=[]), \
                mock.patch.object(nodes, "views_of", return_value=[]), \
                mock.patch.object(rig, "_forget_closed_views") as forget, \
                mock.patch.object(rig, "_update_watch") as watch:
            rig.resync_all()
            self.assertEqual((forget.call_count, watch.call_count), (1, 1))
            rig.sync_document(docs["D0"])  # alone, it still does both
            self.assertEqual((forget.call_count, watch.call_count), (2, 2))
        self.assertFalse(rig._BATCH[0])


class ActivationSyncsOneDocument(unittest.TestCase):
    """OD-6 (D-B079-8/9): a view activation syncs the document in front only, never every open document."""

    def test_only_the_front_document(self):
        self.assertEqual(rig.activated_documents("D3", {"D1": 1, "D3": 3}), ["D3"])
        self.assertEqual(rig.activated_documents("", {"D1": 1}), [])
        self.assertEqual(rig.activated_documents("Gone", {"D1": 1}), [])

    def test_no_document_schedules_nothing(self):
        docs = {"D%d" % i: mock.Mock(Name="D%d" % i) for i in range(5)}
        rig._PENDING.clear()
        with patch_modules({"FoamApp": mock.Mock(listDocuments=lambda: docs)}), \
                mock.patch.object(rig, "install"):
            rig.schedule_sync(None, every=False)
            self.assertEqual(rig._PENDING, set())
            rig.schedule_sync(docs["D2"], every=False)
            self.assertEqual(rig._PENDING, {"D2"})
        rig._PENDING.clear()


class NoCasterNoteNoBubble(unittest.TestCase):
    """D-B025-7: "no light casts shadows" raised the notification bubble over the 3D view of every opened model."""

    def test_developer_channel_once(self):
        rig._WARNED.discard("t-nocaster")
        with mock.patch.object(rig, "_console") as console:
            rig._status_note_once("t-nocaster", "hint")
            rig._status_note_once("t-nocaster", "hint")
        console.assert_called_once_with("DeveloperWarning", "hint")
        rig._WARNED.discard("t-nocaster")
        source = Path(rig.__file__).read_text(encoding="utf-8")
        self.assertIn('_status_note_once("nocaster"', source)


if __name__ == "__main__":
    unittest.main()
