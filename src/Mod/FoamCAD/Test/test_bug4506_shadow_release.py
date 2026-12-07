# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4506 (plain CPython): every closed 3D view with shadows kept its shadow maps (4-5.6 MiB of the AMD driver's
write-combined memory each; +58-73 MiB per 12 new documents on ERE-3, c20-c25). Coin's SoShadowLightCache keeps a
path to its light that starts at the SoShadowGroup, so the group refs itself, and the navigation watcher held one
more reference past the close. Now the Gui document signal (before the views close) drops the watcher, puts the
model back in the root and has the view's render action traverse the bare group once in its own GL context, which
makes Coin delete the light caches (lane-g run 4: c25 0.0 allocations per document against 1.5)."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import Gui.scene_fx as scene_fx  # noqa: E402
from Gui.scene_fx import navigation, nodes, rig, shadows  # noqa: E402


class Node:
    def __init__(self, name=""):
        self.name = name
        self.refs = 0

    def getName(self):  # noqa: N802 - Coin API
        return mock.Mock(getString=mock.Mock(return_value=self.name))

    def ref(self):
        self.refs += 1

    def unref(self):
        self.refs -= 1


class Group(Node):
    def __init__(self, name="", children=()):
        super().__init__(name)
        self.children = list(children)

    def getNumChildren(self):  # noqa: N802 - Coin API
        return len(self.children)

    def getChild(self, i):  # noqa: N802
        return self.children[i]

    def findChild(self, node):  # noqa: N802
        return self.children.index(node) if node in self.children else -1

    def removeChild(self, node):  # noqa: N802
        self.children.remove(node)

    def replaceChild(self, index, node):  # noqa: N802
        self.children[index] = node

    def removeAllChildren(self):  # noqa: N802
        self.children = []


class Parts:
    def __init__(self, root, wrapper):
        self.root, self.wrapper, self.slot = root, wrapper, wrapper


class View:
    """A 3D view whose render action records what it drew and whether the context was current."""

    def __init__(self, log, valid=True):
        self.log = log
        viewport = mock.Mock()
        viewport.isValid.return_value = valid
        viewport.makeCurrent.side_effect = lambda: log.append("current")
        viewport.doneCurrent.side_effect = lambda: log.append("done")
        action = mock.Mock()
        action.apply.side_effect = self._apply
        self.graphicsView = mock.Mock(return_value=mock.Mock(viewport=mock.Mock(return_value=viewport)))
        manager = mock.Mock(getGLRenderAction=mock.Mock(return_value=action))
        self.getViewer = mock.Mock(return_value=mock.Mock(getSoRenderManager=mock.Mock(return_value=manager)))
        self.drawn = []

    def _apply(self, group):
        self.log.append("apply")
        self.drawn.append((group, [c.name for c in group.children], [c.getNumChildren() for c in group.children]))


def _scene():
    lights = Group(shadows.LIGHTS_NAME, [Node("Sun")])
    model = Group("ObjectGroup", [Node("Body")])
    wrapper = Group(shadows.GROUP_NAME, [lights, model])
    root = Group("Root", [Node("Camera"), wrapper, Node("Overlay")])
    return root, wrapper, lights, model


class ShadowRelease(unittest.TestCase):
    def setUp(self):
        self.active = mock.patch.object(shadows, "set_active", side_effect=lambda g, on: self.log.append(("active", on)))
        self.log = []
        self.active.start()

    def tearDown(self):
        self.active.stop()

    def test_unwrap_frees_the_maps_of_the_bare_group_in_the_view_context(self):
        root, wrapper, lights, model = _scene()
        parts, view = Parts(root, wrapper), View(self.log)
        rig._unwrap(parts, view)
        self.assertEqual(root.children[1], model)  # the model is back in the root, in the group's place
        self.assertIsNone(parts.wrapper)
        self.assertIs(parts.slot, model)
        # drawn once: the group with its (now empty) lights group only, never the model
        self.assertEqual(view.drawn, [(wrapper, [shadows.LIGHTS_NAME], [0])])
        self.assertEqual(self.log, [("active", True), "current", "apply", "done"])
        self.assertEqual(wrapper.refs, 0)  # held over the release only
        self.assertEqual(model.refs, 0)

    def test_unwrap_without_a_view_draws_nothing(self):
        root, wrapper, lights, model = _scene()
        rig._unwrap(Parts(root, wrapper))
        self.assertEqual(root.children[1], model)
        self.assertEqual(self.log, [])
        self.assertEqual(lights.getNumChildren(), 1)

    def test_a_view_never_drawn_is_left_alone(self):
        root, wrapper, _lights, _model = _scene()
        view = View(self.log, valid=False)
        rig._unwrap(Parts(root, wrapper), view)
        self.assertEqual(view.drawn, [])
        self.assertNotIn("current", self.log)

    def test_the_context_is_released_when_drawing_fails(self):
        root, wrapper, _lights, model = _scene()
        view = View(self.log)
        view.getViewer().getSoRenderManager().getGLRenderAction().apply.side_effect = RuntimeError("lost")
        with mock.patch.object(rig, "_console") as console:
            rig._unwrap(Parts(root, wrapper), view)
        self.assertEqual(self.log[-1], "done")
        self.assertEqual(root.children[1], model)
        self.assertEqual(wrapper.refs, 0)
        console.assert_called_once()

    def test_shadows_off_frees_the_maps(self):
        root, wrapper, _lights, model = _scene()
        parts, view = Parts(root, wrapper), View(self.log)
        settings = mock.Mock(shadows=False)
        rig._sync_shadows(parts, settings, [], None, None, view)
        self.assertEqual(root.children[1], model)
        self.assertEqual(len(view.drawn), 1)

    def test_closing_a_document_drops_the_watcher_then_unwraps_every_view(self):
        order = []
        views = [object(), object()]
        with mock.patch.object(nodes, "views_of", return_value=views), \
                mock.patch.object(nodes, "SceneParts", side_effect=lambda v, name: ("parts", v)), \
                mock.patch.object(navigation, "forget", side_effect=lambda v: order.append(("forget", v))), \
                mock.patch.object(rig, "_unwrap", side_effect=lambda p, v: order.append(("unwrap", v))):
            rig.release_document(mock.Mock())
        self.assertEqual(order, [("forget", views[0]), ("unwrap", views[0]),
                                 ("forget", views[1]), ("unwrap", views[1])])

    def test_closing_never_raises(self):
        with mock.patch.object(nodes, "views_of", return_value=[object()]), \
                mock.patch.object(navigation, "forget", side_effect=RuntimeError("gone")), \
                mock.patch.object(rig, "_console") as console:
            rig.release_document(mock.Mock())
        console.assert_called_once()

    def test_forget_releases_the_watcher_and_its_reference(self):
        view = object()
        state = mock.Mock()
        navigation._STATES[id(view)] = state
        navigation.forget(view)
        state.release.assert_called_once_with()
        self.assertNotIn(id(view), navigation._STATES)
        navigation.forget(view)  # twice is harmless

    def test_the_gui_document_signal_releases_its_document(self):
        doc = object()
        with mock.patch.object(rig, "release_document") as release:
            scene_fx._ViewObserver().slotDeletedDocument(mock.Mock(Document=doc))
            scene_fx._ViewObserver().slotDeletedDocument(object())  # no Document: nothing
        release.assert_called_once_with(doc)


if __name__ == "__main__":
    unittest.main()
