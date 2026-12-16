# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4721: after a rig replaced the lights in the GUI, the next rig's lights came out "Key light001".

Cause: the scene's tree providers (Gui/scene_fx/pb_scene.py) had an ``attach`` method. They are set on a light after
its Label is written, and the core then calls ``attach`` and touches the Label (ViewProviderFeaturePythonImp::attach).
That touch skips onBeforeChange, so DocumentObject::onChanged re-booked the Label from a stale old label and "Key
light" was booked twice; deleting the light freed it once, and the name stayed taken. Headless (no providers) the
names came back. The providers now have no ``attach``; a provider restored from a file gets its object from
attach_item_view_providers. The live check is Test/d1_scene_gui_check.py (plain names after each preset).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_display_commands as tdc  # noqa: E402

from foamcad.scene import model as m  # noqa: E402

with tdc._STUBS:
    from Gui.scene_fx import pb_scene  # noqa: E402
setUpModule, tearDownModule = tdc._STUBS.install, tdc._STUBS.remove


def _light(visible):
    obj = tdc._Obj(m.LIGHT_OBJECT, "App::FeaturePython", shape=False)
    obj.PropertiesList = [m.TYPE_PROPERTY]
    setattr(obj, m.TYPE_PROPERTY, m.TYPE_LIGHT)
    obj.Visibility = visible
    obj.ViewObject = types.SimpleNamespace(Proxy=None, Object=obj, signalChangeIcon=lambda: None)
    return obj


class ProvidersDoNotTouchTheLabel(unittest.TestCase):
    def test_no_scene_provider_has_attach(self):
        # the core touches the Label after a provider's attach; the touch re-books it from a stale old label
        for provider in (pb_scene.SceneViewProvider, pb_scene.SceneItemViewProvider):
            self.assertFalse(hasattr(provider, "attach"), provider.__name__)

    def test_a_provider_restored_from_a_file_gets_its_object(self):
        light = _light(visible=False)
        restored = pb_scene.SceneItemViewProvider.__new__(pb_scene.SceneItemViewProvider)
        restored.__setstate__(None)
        light.ViewObject.Proxy = restored
        self.assertTrue(restored.isShow(), "no object yet: the eye stays as the tree has it, no error")
        self.assertEqual(pb_scene.attach_item_view_providers(tdc._Doc(light)), 1)
        self.assertIs(light.ViewObject.Proxy, restored, "the restored provider is kept, not replaced")
        self.assertFalse(restored.isShow())
        self.assertEqual(pb_scene.attach_item_view_providers(tdc._Doc(light)), 0)


if __name__ == "__main__":
    unittest.main()
