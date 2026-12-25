"""BUG-4101: every one-dimension size/offset arrow has one head, pointing the way it pulls (offscreen Qt and Coin).

BUG-3543 gave one head to Pull's distance and Pad/Pocket's sizes only; every other size arrow kept the stock
two-headed SoTranslate1Dragger. Families: the options-panel size handle (Pull on a curved face, Thicken, Shell,
Offset), the Move triad's axis arrows, and the surface Thicken direction arrow. The live proof is
Test/bug4101_one_head_arrows_gui_check.py.
"""
import ast
import sys
import types
import unittest
from pathlib import Path
from pivy import coin
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
import test_p24_w2b_labels as labels
with fixture._STUBS:
    from Gui.options_host import OptionField, show_options, _dispose_existing
setUpModule, tearDownModule = fixture.start, fixture.stop


def cones(node):
    search = coin.SoSearchAction()
    search.setType(coin.SoCone.getClassTypeId())
    search.setInterest(coin.SoSearchAction.ALL)
    search.setSearchingAll(True)
    search.apply(node)
    return search.getPaths().getLength()


def heads(dragger):
    return [cones(dragger.getPart(name, False)) for name in ('translator', 'translatorActive')]


def turn(handle):
    return handle.heads[0].scaleFactor.getValue().getValue()[0]


class SizeHandleTests(unittest.TestCase):
    setUp = labels.HandleTests.setUp
    form = labels.HandleTests.form
    pad = labels.HandleTests.pad

    def tearDown(self):
        _dispose_existing()
        fixture.window.hide()
        fixture.app.processEvents()

    def drag(self, handle, travel):
        handle.start(handle, handle.dragger)
        handle.dragger.translation = (travel, 0, 0)
        handle.motion(handle, handle.dragger)

    def test_every_size_arrow_has_one_head(self):
        cases = (('Pull', (OptionField('mode', 'Mode', 'choice', 'Cylinder', ('Planar', 'Cylinder')),
                           OptionField('offset', 'Offset', default=3.0, minimum=-50.0))),  # a curved face
                 ('Pull', (OptionField('radius', 'Radius', default=6.0, minimum=0.1),)),
                 ('Thicken', (OptionField('thickness', 'Thickness', default=2.0, minimum=0.01),)),
                 ('Shell', (OptionField('thickness', 'Thickness', default=1.0, minimum=0.01),)),
                 ('Offset', (OptionField('distance', 'Offset', default=1.5, minimum=-20.0),)))
        self.assertEqual(heads(coin.SoTranslate1Dragger()), [2, 2])  # the stock arrow: a head at both ends
        for tool, fields in cases:
            with self.subTest(tool=tool, field=fields[-1].name):
                handle = self.form(tool, fields)
                self.assertEqual(heads(handle.dragger), [1, 1])
                self.assertEqual(turn(handle), 1)
                _dispose_existing()
        self.assertEqual(heads(coin.SoTranslate1Dragger()), [2, 2])  # other draggers keep the stock parts

    def test_a_ray_on_the_shafts_centre_line_hits_it(self):
        # BUG-5063: Coin's cube, the bar, missed some rays that meet one of its edges head-on
        handle = self.form('Thicken', (OptionField('thickness', 'Thickness', default=2.0, minimum=0.01),))
        root = coin.SoSeparator()
        root.ref()
        place = coin.SoTransform()
        root.addChild(place)
        root.addChild(handle.dragger)
        eye = coin.SbVec3f(1, -1, 1)
        eye.normalize()

        def hit(point):
            pick = coin.SoRayPickAction(coin.SbViewportRegion(1000, 1000))
            pick.setRay(point + eye * 500, eye * -1)
            pick.apply(root)
            return pick.getPickedPoint() is not None

        missed = []
        for axis in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
            along = coin.SbVec3f(*axis)
            beside = along.cross(eye)
            beside.normalize()
            for step in range(20):
                scale = 3.0 + .37 * step
                place.rotation = coin.SbRotation(coin.SbVec3f(1, 0, 0), along)
                place.scaleFactor = (scale, scale, scale)
                missed += [(axis, step, k) for k in range(-95, 96) if not hit(along * (scale * k / 100))]
                self.assertFalse(hit(beside * (scale * .08)))  # the bar is .1 thick, .14 from edge to edge
        root.unref()
        self.assertEqual(missed, [])

    def test_the_head_turns_with_the_sign_and_live_in_a_drag(self):
        handle = self.form('Pull', (OptionField('mode', 'Mode', 'choice', 'Cylinder', ('Planar', 'Cylinder')),
                                    OptionField('offset', 'Offset', default=1.0, minimum=-50.0)))
        widget = self.dock._foamcad_fields['offset'][0]
        self.drag(handle, -5)
        self.assertLess(widget.value(), 0)
        self.assertEqual(turn(handle), -1)  # turned while the drag is still on
        handle.dragger.translation = (5, 0, 0)
        handle.motion(handle, handle.dragger)
        self.assertGreater(widget.value(), 0)
        self.assertEqual(turn(handle), 1)  # and back: still draggable both ways
        handle.finish(handle, handle.dragger)
        widget.setValue(-2.0)
        self.assertEqual(turn(handle), -1)  # a typed sign turns it too

    def test_pad_dragged_back_past_zero_points_back_until_release(self):
        handle = self.pad()
        self.drag(handle, -30)
        self.assertTrue(self.dock._foamcad_fields['reversed'][0].isChecked())
        self.assertGreater(self.dock._foamcad_fields['length'][0].value(), 0)
        self.assertEqual(turn(handle), -1)

    def test_the_angle_disc_is_untouched(self):
        handle = self.form('Revolve', (OptionField('angle', 'Angle', 'angle', 90.0),))
        self.assertEqual(handle.heads, ())


class MoveTriadTests(unittest.TestCase):
    setUp = labels.HandleTests.setUp

    def tearDown(self):
        _dispose_existing()
        fixture.window.hide()
        fixture.app.processEvents()

    def test_each_axis_arrow_has_one_head_on_its_plus_side_in_its_colour(self):
        fields = (OptionField('position_x', 'Position X'), OptionField('position_y', 'Position Y'),
                  OptionField('position_z', 'Position Z'))
        dock = show_options('Move', 'Move Body', fields, lambda v: None, preview=lambda v: None)
        handle = dock._foamcad_handle
        arrows = {name: d for d, name in handle.draggers.items()}
        self.assertEqual(sorted(arrows), ['position_x', 'position_y', 'position_z'])
        for name, dragger in arrows.items():
            with self.subTest(axis=name):
                self.assertEqual(heads(dragger), [1, 1])
                part = dragger.getPart('translator', False)
                scale = next(part.getChild(i) for i in range(part.getNumChildren())
                             if part.getChild(i).isOfType(coin.SoScale.getClassTypeId()))
                self.assertEqual(scale.scaleFactor.getValue().getValue(), (1, 1, 1))  # the + side
                material = next(part.getChild(i) for i in range(part.getNumChildren())
                                if hasattr(part.getChild(i), 'diffuseColor'))
                for got, want in zip(material.diffuseColor.getValues()[0], labels.M._AXIS_COLORS[name[-1].upper()]):
                    self.assertAlmostEqual(got, want, 6)
        start = dict(handle.draggers)
        dragger = arrows['position_x']
        handle.start(handle, dragger)
        dragger.translation = (-2, 0, 0)
        handle.motion(handle, dragger)  # still drags the other way
        self.assertLess(dock._foamcad_fields['position_x'][0].value(), 0)
        handle.finish(handle, dragger)
        self.assertEqual(handle.draggers.keys(), start.keys())


class SurfaceThickenArrowTests(unittest.TestCase):
    """The surface Thicken direction arrow is built from its own parts (``_part``): one head per side shown."""

    def part(self, side):
        source = (Path(__file__).resolve().parents[1] / 'Gui' / 'commands_surface.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'ThickenDirectionArrow')
        method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_part')
        space = {}
        exec(compile(ast.Module([method], []), 'commands_surface.py', 'exec'), space)
        owner = types.SimpleNamespace(coin=coin, COLOR=(0.95, 0.55, 0.10), BOTH=(0.62, 0.50, 0.30))
        return space['_part'](owner, side)

    def test_one_head_the_way_the_offset_goes(self):
        self.assertEqual(cones(self.part('Normal')), 1)
        self.assertEqual(cones(self.part('Reverse')), 1)
        self.assertEqual(cones(self.part('Symmetric')), 2)  # two arrows, one each way: both sides thicken


if __name__ == '__main__':
    unittest.main()
