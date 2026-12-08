"""PLAN-024 W2 lane 2-B: in-canvas labels, handle sides and letters, the view-typed value (offscreen Qt and Coin).

BUG-2808/2810/2811 (labels laid out in screen space, Qt widgets, picked, dragged, typed into), BUG-2809 (on screen),
BUG-2812/2882 (a handle per side along the normal), BUG-2883 (distinct letters), BUG-3035 (a burst of keys typed in
the view), D9 C06 in the label (a press outside accepts the typed value).
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock
from pivy import coin
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
with fixture._STUBS:
    from Gui import commands_display, manipulator, panel_query, pick_list
    from Gui.options_host import OptionField, show_options, _dispose_existing
setUpModule, tearDownModule = fixture.start, fixture.stop
M = manipulator


class LayoutTests(unittest.TestCase):
    def assert_apart(self, rects, gap):
        for i, a in enumerate(rects):
            for b in rects[i + 1:]:
                self.assertFalse(M.rects_overlap(a, b, gap), (a, b))

    def test_labels_on_one_anchor_never_overprint(self):
        anchors = [(200, 150)] * 4
        sizes = [(120, 22)] * 4
        placed = M.layout_labels(anchors, sizes, (400, 300))
        self.assert_apart([p + s for p, s in zip(placed, sizes)], M.LABEL_GAP)

    def test_labels_stay_in_view_and_off_obstacles(self):
        anchors = [(395, 5), (-50, 400)]  # off the view's edges
        sizes = [(100, 20), (100, 20)]
        pill = (150, 100, 100, 60)
        placed = M.layout_labels(anchors, sizes, (400, 300), obstacles=[pill])
        for (x, y), (w, h) in zip(placed, sizes):
            self.assertTrue(M.LABEL_MARGIN <= x <= 400 - w - M.LABEL_MARGIN)
            self.assertTrue(M.LABEL_MARGIN <= y <= 300 - h - M.LABEL_MARGIN)
            self.assertFalse(M.rects_overlap((x, y, w, h), pill, M.LABEL_GAP))

    def test_crowded_view_still_separates_labels(self):
        anchors = [(60, 40)] * 3
        sizes = [(90, 20)] * 3
        placed = M.layout_labels(anchors, sizes, (200, 120), obstacles=[(0, 0, 200, 120)])
        self.assert_apart([p + s for p, s in zip(placed, sizes)], M.LABEL_GAP)

    def test_dragged_label_keeps_its_place(self):
        placed = M.layout_labels([(100, 100), (100, 100)], [(50, 20), (50, 20)], (400, 300),
                                 fixed=[(250, 200), None])
        self.assertEqual(placed[0], (250, 200))
        self.assertFalse(M.rects_overlap(placed[0] + (50, 20), placed[1] + (50, 20), M.LABEL_GAP))

    def test_leader_meets_the_nearest_label_point(self):
        self.assertEqual(M.leader_end((0, 0), (10, 10, 20, 10)), (10, 10))
        self.assertEqual(M.leader_end((15, 50), (10, 10, 20, 10)), (15, 20))


class SidesAndLettersTests(unittest.TestCase):
    def test_pad_sides(self):
        self.assertEqual(M.handle_sides('Pad', {'end_condition': 'Two Sides'}),
                         (('length', 1, 1.0), ('length2', -1, 1.0)))
        self.assertEqual(M.handle_sides('Pad', {'end_condition': 'Symmetric'}),
                         (('length', 1, .5), ('length', -1, .5)))
        self.assertEqual(M.handle_sides('Pocket', {'end_condition': 'Dimension', 'symmetric': True}),
                         (('depth', 1, .5), ('depth', -1, .5)))
        self.assertEqual(M.handle_sides('Pad', {'end_condition': 'Dimension'}), ())

    def test_pull_both_sides(self):
        self.assertEqual(M.handle_sides('Pull', {'symmetric': True, 'mode': 'Planar'}),
                         (('distance', 1, 1.0), ('distance', -1, 1.0)))
        self.assertEqual(M.handle_sides('Pull', {'symmetric': False}), ())
        self.assertEqual(M.handle_sides('Thicken', {'symmetric': True}), ())

    def test_letters_are_distinct(self):
        self.assertEqual(M.handle_letters([('First Offset', False), ('Second Offset', False)]), ('F', 'S'))
        self.assertEqual(M.handle_letters([('Distance', False), ('Distance', True)]), ('D', 'D′'))
        self.assertEqual(M.handle_letters([('Length', False), ('Second length', False)]), ('L', 'S'))
        letters = M.handle_letters([('Offset', False), ('Offset', False)])
        self.assertEqual(len(set(letters)), 2)


class _Widget:
    def __init__(self, value, low=0.0, high=10.0):
        self._v, self._low, self._high = value, low, high

    def minimum(self):
        return self._low

    def maximum(self):
        return self._high


class TypedValueTests(unittest.TestCase):
    def test_range_and_finite(self):
        widget = _Widget(1)
        self.assertEqual(M.typed_value(widget, None, '2.5'), 2.5)
        for text in ('11', 'nan', '-1'):
            with self.assertRaises(ValueError):
                M.typed_value(widget, None, text)
        self.assertIn('10', M.range_message(widget, None))


class Vector:
    def __init__(self, x=0, y=0, z=0):
        if isinstance(x, Vector):
            x, y, z = x.x, x.y, x.z
        elif isinstance(x, (tuple, list)):
            x, y, z = x
        self.x, self.y, self.z = float(x), float(y), float(z)

    @property
    def Length(self):
        return (self.x * self.x + self.y * self.y + self.z * self.z) ** .5

    def normalize(self):
        n = self.Length
        self.x, self.y, self.z = self.x / n, self.y / n, self.z / n

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def __add__(self, o):
        return Vector(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return Vector(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, k):
        return Vector(self.x * k, self.y * k, self.z * k)

    def __neg__(self):
        return self * -1


class HandleTests(unittest.TestCase):
    """Real handles in an offscreen options form; the view projects x, y to pixels so labels are laid out."""

    def setUp(self):
        fixture.sys.modules['FoamApp'].Vector = Vector
        fixture.sys.modules['FoamApp'].Rotation = lambda: types.SimpleNamespace(multVec=lambda v: Vector(v))
        self.root = coin.SoSeparator()
        self.camera = coin.SoOrthographicCamera()
        self.camera.height = 100
        view = types.SimpleNamespace(
            getSceneGraph=lambda: self.root, getCameraNode=lambda: self.camera, getSize=lambda: (800, 600),
            getPointOnScreen=lambda x, y, z: (400 + 10 * x + 3 * z, 300 + 10 * y + 3 * z))
        gui = fixture.sys.modules['FoamGui']
        gui.Selection = types.SimpleNamespace(getSelectionEx=lambda: [])
        gui.activeDocument = lambda: types.SimpleNamespace(getInEdit=lambda: None, activeView=lambda: view)
        fixture.window.resize(800, 600)
        fixture.window.show()
        self.applied = []

    def tearDown(self):
        _dispose_existing()
        fixture.window.hide()
        fixture.app.processEvents()

    def form(self, tool, fields):
        self.dock = show_options(tool, tool, fields, lambda values: self.applied.append(values),
                                 preview=lambda values: None)
        return self.dock._foamcad_handle

    def pad(self):
        return self.form('Pad', (
            OptionField('length', 'Length', default=10.0, minimum=0.0001),
            OptionField('end_condition', 'End', 'choice', 'Dimension', ('Dimension', 'Symmetric', 'Two Sides')),
            OptionField('length2', 'Second length', default=4.0, minimum=0.0001),
            OptionField('reversed', 'Reverse direction', 'bool', False),
            OptionField('direction', 'Direction', 'choice', 'Profile normal', ('Profile normal', 'X', 'Y', 'Z')),
            OptionField('symmetric', 'Symmetric', 'bool', False)))

    def set_choice(self, key, text):
        M.choice_box(self.dock._foamcad_fields[key][0]).setCurrentText(text)
        fixture.app.processEvents()

    def test_a_hidden_field_with_no_value_does_not_block_done(self):
        # BUG-3598: "Taper angle: enter a value" of a field that was not in use
        self.form('Pad', (OptionField('length', 'Length', default=10.0), OptionField('taper', 'Taper', 'angle', 0.0)))
        taper = self.dock._foamcad_fields['taper'][0]
        taper.lineEdit().setText('')
        self.dock._foamcad_show_field('taper', False)
        taper._foamcad_problem = lambda: 'enter a value'
        self.dock._foamcad_apply()
        self.assertEqual(len(self.applied), 1)
        self.dock._foamcad_show_field('taper', True)
        self.dock._foamcad_apply()
        self.assertEqual(len(self.applied), 1, 'shown, it is refused')

    def test_a_put_away_pick_box_takes_no_pick(self):
        # BUG-3880: a full Up to handed the next click to the hidden Direction reference
        self.form('Pull', (OptionField('distance', 'Distance', default=10.0),
                           OptionField('up_to', 'Up to', 'pick', '', kinds=('Face',), limit=1),
                           OptionField('direction_ref', 'Direction reference', 'pick', '', kinds=('Face',), limit=1)))
        made = []

        class Session:
            points = {}

            def __init__(self, model, *_args, **_named):
                made.append(model)

            def sync(self):
                pass

            close = sync

        self.dock._foamcad_show_field('direction_ref', False)
        with mock.patch.object(pick_list, 'PickSession', Session):
            self.dock._foamcad_fields['up_to'][1]._foamcad_pick.click()
            self.assertEqual(list(made[-1].rows), ['up_to'])
            self.dock._foamcad_show_field('direction_ref', True)
            self.dock._foamcad_fields['direction_ref'][1]._foamcad_pick.click()
            self.assertEqual(list(made[-1].rows), ['up_to', 'direction_ref'])

    def test_the_appearance_form_shows_no_faces_row_without_picked_faces(self):
        from PySide6 import QtWidgets
        # BUG-3652: "Selected faces only (0)" lay over the Color label
        dialog = QtWidgets.QDialog()
        commands_display._extra_rows(dialog, QtWidgets.QFormLayout(dialog), lambda *_: None)
        box = dialog.findChild(QtWidgets.QCheckBox, 'FoamCADAppearanceFacesOnly')
        self.assertTrue(box.isHidden())

    def test_point_and_long_choice_fields_fit_the_panel(self):
        # BUG-3793: X, Y, Z sat side by side and a long choice set the width, so the Hole panel scrolled sideways
        long_name = 'A very long object name that no panel is wide enough for'
        self.form('Hole', (OptionField('position', 'Hole centre', 'pick', (0.0, 0.0, 0.0), kinds=('Point',),
                                       pick_frame=lambda *a: a[:2]),
                           OptionField('up_to', 'Up to', 'choice', 'None', ('None', long_name)),
                           OptionField('diameter', 'Diameter', default=6.0)))
        fields = self.dock._foamcad_fields
        box = fields['position'][0]
        self.assertLessEqual(box.minimumSizeHint().width(),
                             max(part.minimumSizeHint().width() for part in box._foamcad_parts))
        combo = fields['up_to'][0]
        self.assertLess(combo.minimumSizeHint().width(), combo.fontMetrics().horizontalAdvance(long_name) // 2)

    def test_a_pick_row_with_options_carries_its_text(self):
        # BUG-3777: Loft's section rows read blank (their text was only in a label on the row)
        slots = (pick_list.Slot('sections', 'Sections', ('Body', 'Edge'), whole=True, attrs=(('interior', 'Free'),)),)
        model = pick_list.PickList(slots)
        model.seed(['Sketch', 'Sketch001'])
        panel = pick_list.PickPanel(model, fixture.window, lambda *_a: None, {'interior': ('Free', 'Normal')})
        listing = panel.lists['sections']
        self.assertEqual([listing.item(i).text() for i in range(listing.count())], ['1  Sketch', '2  Sketch001'])
        self.assertEqual([listing.itemWidget(listing.item(i)).findChildren(fixture.QtWidgets.QLabel)
                          for i in range(2)], [[], []])  # drawn once
        panel.widget.deleteLater()

    def test_inspect_fields_have_a_name(self):
        # BUG-3656: the density field and its material list had no label or object name
        body = fixture.QtWidgets.QWidget(fixture.window)
        dock = types.SimpleNamespace(_foamcad_body=body, _foamcad_fields={},
                                     _foamcad_form=fixture.QtWidgets.QFormLayout(body))
        with fixture.patch.object(panel_query, '_qt', lambda: (fixture.QtCore, fixture.QtWidgets)):
            panel_query._density_rows(dock)
        got = {key: (w.objectName(), w.accessibleName(), label.text())
               for key, (label, w) in dock._foamcad_fields.items()}
        self.assertEqual(got, {'density': ('FoamCADInspect_density', 'Density', 'Density'),
                               'density_from_preset': ('FoamCADDensityPreset', 'Material', 'Material')})
        body.deleteLater()

    def test_the_size_arrow_has_one_head_the_way_it_pulls(self):
        # BUG-3543: the arrow had a head at both ends
        def cones(node):
            search = coin.SoSearchAction()
            search.setType(coin.SoCone.getClassTypeId())
            search.setInterest(coin.SoSearchAction.ALL)
            search.setSearchingAll(True)
            search.apply(node)
            return search.getPaths().getLength()

        stock = cones(coin.SoTranslate1Dragger().getPart('translator', False))
        handle = self.pad()
        self.assertEqual((stock, cones(handle.dragger.getPart('translator', False))), (2, 1))
        self.assertEqual(handle.heads[0].scaleFactor.getValue().getValue(), (1, 1, 1))
        _dispose_existing()
        handle = self.form('Pull', (OptionField('distance', 'Distance', default=-5.0, minimum=-100.0),))
        self.assertEqual(handle.heads[0].scaleFactor.getValue().getValue(), (-1, 1, 1))  # a cut: into the body
        self.assertEqual(cones(coin.SoTranslate1Dragger().getPart('translator', False)), 2)  # others keep theirs

    def test_each_triad_arrow_keeps_its_own_colour(self):
        # PLAN-027 B: Coin shares a dragger's stock parts, so all three arrows took the last colour (blue)
        handle = M.MoveTriadHandle.__new__(M.MoveTriadHandle)
        handle.coin = coin
        colours = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        draggers = [coin.SoTranslate1Dragger() for _ in colours]
        for dragger, colour in zip(draggers, colours):
            handle._color_dragger(dragger, colour)

        def colour_of(dragger):
            return tuple(dragger.getPart('translator', False).getChild(0).diffuseColor.getValues()[0])

        self.assertEqual([colour_of(d) for d in draggers], list(colours))
        self.assertNotIn(colour_of(coin.SoTranslate1Dragger()), colours)  # other tools' arrows keep theirs

    def test_a_click_anywhere_on_a_check_row_toggles_it(self):
        # BUG-3779: only the indicator at the row's left edge took the click
        self.form('Pull', (OptionField('distance', 'Distance', default=5.0),
                           OptionField('symmetric', 'Both sides', 'bool', False)))
        box = self.dock._foamcad_fields['symmetric'][0]
        fixture.QtTest.QTest.mouseClick(box, fixture.QtCore.Qt.LeftButton, pos=box.rect().center())
        self.assertTrue(box.isChecked())
        self.assertGreater(box.width(), 100)  # the centre is clear of the indicator

    def test_pad_size_drags_along_the_profile_normal(self):
        handle = self.pad()
        self.assertEqual((handle.direction.x, handle.direction.y, handle.direction.z), (0, 0, 1))  # BUG-2812
        self.assertEqual(handle.companions, ())
        self.assertEqual(handle.arrow_gap, M.ARROW_GAP)  # BUG-4631: a lone arrow starts at its anchor too

    def test_handle_leaves_its_face_only_when_its_point_left_the_view(self):
        handle = self.pad()  # BUG-2809; a visible point near the edge stays (w2_handles S5 grabs it there)
        handle.view.getPointOnFocalPlane = lambda px, py: Vector((px - 400) / 10.0, (py - 300) / 10.0, 0)
        handle.view.getViewDirection = lambda: (0, 0, -1)
        near = handle._on_screen(Vector(39.5, 0, 0))  # 795 px of 800
        self.assertEqual((near.x, near.y, near.z), (39.5, 0, 0))
        away = handle._on_screen(Vector(100, 0, 0))  # 1400 px: brought ANCHOR_MARGIN inside, on its plane
        self.assertAlmostEqual(away.x, (800 - M.ANCHOR_MARGIN * 600 - 400) / 10.0)
        self.assertAlmostEqual(away.z, 0)

    def test_pad_two_sides_has_a_handle_per_side(self):
        handle = self.pad()
        self.set_choice('end_condition', 'Two Sides')
        handle = self.dock._foamcad_handle
        self.assertEqual([c.name for c in handle.companions], ['length2'])
        other = handle.companions[0]
        self.assertLess(handle.direction.dot(other.direction), -.99)
        self.assertEqual({handle.letter, other.letter}, {'L', 'S'})
        self.assertAlmostEqual(other.handle_point().z, -4.0)  # on the second side's end
        self.assertTrue(handle.arrow_gap and other.arrow_gap)

    def test_pad_symmetric_side_drags_half_the_length_each_way(self):
        handle = self.pad()
        self.set_choice('end_condition', 'Symmetric')
        handle = self.dock._foamcad_handle
        mirror = handle.companions[0]
        self.assertTrue(mirror.mirror and mirror.name == 'length')
        self.assertAlmostEqual(handle.handle_point().z, 5.0)
        self.assertAlmostEqual(mirror.handle_point().z, -5.0)
        mirror.start(mirror, mirror.dragger)
        mirror.dragger.translation = (1, 0, 0)
        mirror.motion(mirror, mirror.dragger)
        self.assertAlmostEqual(self.dock._foamcad_fields['length'][0].value(), 10 + 2 * mirror.scale, 3)
        self.assertEqual(self.applied, [])

    def test_pull_both_sides_and_labels(self):
        handle = self.form('Pull', (OptionField('distance', 'Distance', default=5),
                                    OptionField('symmetric', 'Both sides', 'bool', False)))
        self.dock._foamcad_fields['symmetric'][0].setChecked(True)
        fixture.app.processEvents()
        handle = self.dock._foamcad_handle
        self.assertEqual(len(handle.companions), 1)
        self.assertEqual((handle.letter, handle.companions[0].letter), ('D', 'D′'))
        handle.sync()
        layer = handle.layer
        self.assertEqual(sorted(layer.entries), ['distance_other'])  # PLAN-027 D8: the pill is the near side's box
        handle.pill.hide()
        handle.sync()
        frames = [e.frame for e in layer.entries.values()]
        self.assertEqual(sorted(layer.entries), ['distance', 'distance_other'])
        self.assertTrue(all(f.isVisible() for f in frames))
        rects = [(f.x(), f.y(), f.width(), f.height()) for f in frames]
        self.assertFalse(M.rects_overlap(rects[0], rects[1], M.LABEL_GAP))
        self.assertEqual(len(layer.leaders), 2)
        self.assertEqual(len(layer.letters), 2)
        app_font = fixture.QtWidgets.QApplication.font().family()
        self.assertTrue(all(f.font().family() == app_font for f in frames))

    def test_label_takes_typed_value_on_a_press_outside(self):
        QtCore = fixture.QtCore
        handle = self.form('Pull', (OptionField('distance', 'Distance', default=5),))
        handle.pill.hide()  # D8: while it is shown the pill is the value box
        handle.sync()
        entry = handle.layer.entries['distance']
        entry.edit.setText('7')
        far = QtCore.QPointF(entry.frame.mapToGlobal(QtCore.QPoint(-200, -200)))
        press = fixture.QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, QtCore.QPointF(0, 0), far,
                                         QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        from Gui import event_dispatch
        M.watch_outside_presses(entry, True)  # BUG-2662: through the one shared application filter
        watch = entry._outside_filter
        self.assertTrue(event_dispatch.installed(fixture.app, watch))
        M.watch_outside_presses(entry, False)
        self.assertFalse(event_dispatch.installed(fixture.app, watch))
        entry._outside_event(press)
        self.assertAlmostEqual(self.dock._foamcad_fields['distance'][0].value(), 7)
        self.assertEqual(self.applied, [])  # accepted, not committed
        entry.edit.setText('abc')
        self.assertFalse(entry.apply())
        self.assertTrue(entry.edit.toolTip())

    def click(self, target, event):
        QtCore = fixture.QtCore
        for kind, buttons in ((QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton),
                              (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.NoButton)):
            at = QtCore.QPointF(target.mapToGlobal(QtCore.QPoint(3, 3)))
            event(fixture.QtGui.QMouseEvent(kind, QtCore.QPointF(3, 3), at, QtCore.Qt.LeftButton, buttons,
                                            QtCore.Qt.NoModifier))

    def test_a_click_on_a_caption_goes_to_its_value(self):  # PLAN-027 BUG-3824
        handle = self.form('Pull', (OptionField('distance', 'Distance', default=5),))
        taken = []
        handle.pill.line_edit.setFocus = taken.append
        self.click(handle.pill.label, handle.pill._drag_event)
        self.assertEqual(taken, [fixture.QtCore.Qt.MouseFocusReason])
        self.assertIsNone(handle.pill._offset)  # it was not dragged aside
        handle.pill.hide()
        handle.sync()
        entry = handle.layer.entries['distance']
        claimed = []
        entry.refocus = lambda: claimed.append(True)
        self.click(entry.caption, entry._drag_event)
        self.assertEqual((claimed, handle.layer.offsets), ([True], {}))

    def test_a_click_into_a_box_selects_its_value(self):  # PLAN-027 BUG-3569
        handle = self.form('Pull', (OptionField('distance', 'Distance', default=5),))
        QtCore = fixture.QtCore
        focus = fixture.QtGui.QFocusEvent(QtCore.QEvent.FocusIn, QtCore.Qt.MouseFocusReason)
        handle.pill._key_event(focus)
        fixture.app.processEvents()
        self.assertEqual(handle.pill.line_edit.selectedText(), '5')
        handle.pill.hide()
        handle.sync()
        entry = handle.layer.entries['distance']
        entry._key_event(focus)
        fixture.app.processEvents()
        self.assertEqual(entry.edit.selectedText(), '5')

    def test_the_merge_gap_has_no_handle(self):  # PLAN-027 BUG-3573
        self.assertEqual(M.dimensions((OptionField('merge_gap', 'Merge gap'),)), ())

    def test_press_in_label_box_claims_the_keyboard(self):
        QtCore = fixture.QtCore
        handle = self.form('Pull', (OptionField('distance', 'Distance', default=5),))
        handle.pill.hide()  # D8: while it is shown the pill is the value box
        handle.sync()
        entry = handle.layer.entries['distance']
        claimed = []
        entry.refocus = lambda: claimed.append(True)
        press = fixture.QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, QtCore.QPointF(2, 2),
                                         QtCore.QPointF(entry.edit.mapToGlobal(QtCore.QPoint(2, 2))),
                                         QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        self.assertFalse(entry._key_event(press))  # the press itself still reaches the box
        fixture.app.processEvents()
        self.assertEqual(claimed, [True])  # the box did not get the focus from the press: it takes it

    def test_burst_of_view_keys_reaches_the_box_whole(self):
        QtCore = fixture.QtCore
        handle = self.form('Pull', (OptionField('distance', 'Distance', default=5),))
        pill = handle.pill
        for ch, key in (('1', QtCore.Qt.Key_1), ('2', QtCore.Qt.Key_2), ('.', QtCore.Qt.Key_Period),
                        ('5', QtCore.Qt.Key_5)):
            event = fixture.QtGui.QKeyEvent(QtCore.QEvent.KeyPress, key, QtCore.Qt.NoModifier, ch)
            self.assertTrue(pill._viewport_event(event))
        self.assertEqual(pill.line_edit.text(), '12.5')  # BUG-3035

    def test_one_esc_sent_to_the_view_closes_the_tool_with_typed_box_text(self):  # PLAN-027 BUG-4189
        # CM3 sent Esc to the 3D view while the box held typed text: the view's filter reverted the text and kept
        # the tool open; only a second Esc closed it. With a host form one Esc closes the tool (D9 C10), as an Esc
        # in the box itself does.
        QtCore = fixture.QtCore
        handle = self.form('Pull', (OptionField('distance', 'Distance', default=5),))
        pill = handle.pill
        for ch, key in (('5', QtCore.Qt.Key_5), ('1', QtCore.Qt.Key_1)):
            pill._viewport_event(fixture.QtGui.QKeyEvent(QtCore.QEvent.KeyPress, key, QtCore.Qt.NoModifier, ch))
        self.assertEqual(pill.line_edit.text(), '51')
        self.assertTrue(pill.widget.isVisible())
        closed = []
        escape = self.dock._foamcad_escape
        self.dock._foamcad_escape = lambda: closed.append(escape())
        esc = fixture.QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier)
        self.assertTrue(pill._viewport_event(esc))
        self.assertEqual(closed, ['tool'])
        self.assertEqual(self.applied, [])  # nothing applied


if __name__ == '__main__':
    unittest.main()
