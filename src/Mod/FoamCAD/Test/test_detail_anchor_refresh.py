"""Pure projection/refresh regression; no Qt, FoamCAD or native geometry loaded."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import json
import sys
import types
import unittest
from unittest.mock import patch, Mock

from foamcad.drawing import assembly_handlers as AH
from foamcad.drawing import handlers as H

class DetailAnchor(unittest.TestCase):
    def setUp(self):
        self.base = types.SimpleNamespace(Source=[object()], Direction=(0, 0, 1), XDirection=(1, 0, 0))
        self.view = types.SimpleNamespace(Name='Detail', TypeId=AH.DETAIL, PropertiesList=['FcRole', 'FcAnchorModel', 'FcAnchor'],
                                          FcRole='detail', Direction=(0, 0, 1), XDirection=(1, 0, 0), FcAnchorModel=json.dumps([5, 6, 0]), FcAnchor='0,1', Caption='',
                                          recompute=Mock(), BaseView=self.base, Source=[], AnchorPoint=(0, 1, 0), X=100, Y=70, Radius=3, Scale=4)
        self.fc = types.SimpleNamespace(Vector=lambda *xyz: xyz)
        self.box = (0, 0, 0, 10, 10, 2)
        self.patches = [patch_modules({'FoamApp': self.fc}),
                        patch.object(AH.HD, '_union_box', side_effect=lambda objects: self.box),
                        patch.object(AH.HD, '_vec', side_effect=tuple)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_upstream_bbox_centre_shift_keeps_requested_model_point(self):
        self.box = (0, 0, 0, 20, 10, 2)
        self.assertTrue(AH.refresh_detail_anchor(self.view))
        self.assertEqual(self.view.AnchorPoint, (-5, 1, 0))
        self.assertEqual(self.view.FcAnchor, '-5,1')
        self.view.recompute.assert_called_once_with()
        self.assertEqual((self.view.X, self.view.Y, self.view.Radius, self.view.Scale), (100, 70, 3, 4))

    def test_oblique_base_frame_is_reprojected_not_world_xy(self):
        self.base.Direction = (0, 1, 0)
        self.box = (0, 0, 0, 20, 10, 2)
        AH.refresh_detail_anchor(self.view)
        # Up is direction cross X = negative Z; model z0 minus centre z1 projects +1.
        self.assertEqual(self.view.AnchorPoint, (-5, 1, 0))

    def test_second_refresh_is_idempotent(self):
        self.box = (0, 0, 0, 20, 10, 2)
        AH.refresh_detail_anchor(self.view)
        self.assertFalse(AH.refresh_detail_anchor(self.view))

    def test_legacy_local_anchor_is_not_guessed(self):
        self.view.PropertiesList.remove('FcAnchorModel')
        self.assertFalse(AH.refresh_detail_anchor(self.view))
        self.assertEqual(self.view.AnchorPoint, (0, 1, 0))

    def test_deleted_base_is_skipped(self):
        self.view.BaseView = None
        self.assertFalse(AH.refresh_detail_anchor(self.view))

    def test_invalid_saved_model_point_does_not_reach_native_anchor(self):
        for value in ('bad JSON', '{}', '[1,2]', '[1,"x",3]', '[NaN,0,0]', '[1e999,0,0]'):
            with self.subTest(value=value):
                self.view.FcAnchorModel = value
                self.assertFalse(AH.refresh_detail_anchor(self.view))
                self.assertEqual(self.view.AnchorPoint, (0, 1, 0))
                self.view.recompute.assert_not_called()

    def test_a_detail_still_being_drawn_is_recomputed_when_it_is_done(self):
        self.box = (0, 0, 0, 20, 10, 2)
        later = Mock()
        with patch.object(H, 'RECOMPUTE_LATER', later), patch.object(H, '_gui_up', return_value=True), \
                patch.object(H, 'view_state', return_value='pending'):
            self.assertTrue(AH.refresh_detail_anchor(self.view))
        later.assert_called_once_with(self.view)
        self.view.recompute.assert_not_called()

    def test_detail_only_document_enables_recompute_observer(self):
        self.assertTrue(H.has_tracked([self.view]))

    def test_existing_document_refresh_route_updates_anchor(self):
        self.box = (0, 0, 0, 20, 10, 2)
        doc = types.SimpleNamespace(Objects=[self.view])
        with patch.object(AH, '_assembly_views', return_value=[]), patch.object(AH, '_bom_views', return_value=[]), patch.object(AH, '_balloons', return_value=[]):
            AH.refresh_assembly_objects(doc)
        self.assertEqual(self.view.AnchorPoint, (-5, 1, 0))

if __name__ == '__main__':
    unittest.main()
