"""Pure state-transition tests; the native text-only renderer is source-audited."""
import types
import unittest
from unittest.mock import patch

from foamcad.drawing import handlers as H

class FakeDimension(types.SimpleNamespace):
    def addProperty(self, _kind, name, *_args):
        self.PropertiesList.append(name)
        setattr(self, name, '')

class DanglingLeader(unittest.TestCase):
    def setUp(self):
        self.view = types.SimpleNamespace(RenderingExtent='Expanded')
        self.dim = FakeDimension(ViewObject=self.view, PropertiesList=[], FcStatus=H.M.STATUS_OK,
                                 Label='Length', FormatSpec='%.2f', Arbitrary=False, X=3., Y=4.)
        self.park = patch.object(H, '_park_flag', side_effect=lambda d: H._set_prop(d, 'FcLabelPos', '3,4'))
        self.park.start()
        self.addCleanup(self.park.stop)

    def flag(self, state='dangling'):
        return H._flag(self.dim, state, 'edge missing', 'old-edge', [])

    def test_dangling_keeps_clear_caption_but_hides_stale_lines(self):
        self.flag()
        self.assertEqual(self.dim.FormatSpec, 'DANGLING')
        self.assertEqual(self.view.RenderingExtent, 'None')
        self.assertEqual(self.dim.FcFlagRenderingExtent, 'Expanded')
        self.assertTrue(self.dim.Arbitrary)

    def test_repeated_dangling_does_not_lose_original_render_mode(self):
        self.flag()
        self.flag()
        self.assertEqual(self.dim.FcFlagRenderingExtent, 'Expanded')

    def test_rebind_restores_exact_render_mode_and_label_position(self):
        self.flag()
        self.dim.X, self.dim.Y = 90., 100.
        H._unpark_flag(self.dim)
        self.assertEqual(self.view.RenderingExtent, 'Expanded')
        self.assertEqual((self.dim.X, self.dim.Y), (3., 4.))
        self.assertEqual(self.dim.FcFlagRenderingExtent, '')

    def test_review_is_not_automatically_treated_as_dangling(self):
        self.flag('review')
        self.assertEqual(self.view.RenderingExtent, 'Expanded')
        self.assertEqual(self.dim.FormatSpec, 'REVIEW')

    def test_transition_dangling_to_review_restores_rendering(self):
        self.flag()
        self.flag('review')
        self.assertEqual(self.view.RenderingExtent, 'Expanded')
        self.assertEqual(self.dim.FcFlagRenderingExtent, '')

    def test_preexisting_text_only_mode_remains_text_only_on_rebind(self):
        self.view.RenderingExtent = 'None'
        self.flag()
        H._unpark_flag(self.dim)
        self.assertEqual(self.view.RenderingExtent, 'None')

    def test_headless_flag_keeps_caption_without_native_view_access(self):
        self.dim.ViewObject = None
        self.flag()
        self.assertEqual(self.dim.FormatSpec, 'DANGLING')
        self.assertFalse(hasattr(self.dim, 'FcFlagRenderingExtent'))

if __name__ == '__main__':
    unittest.main()
