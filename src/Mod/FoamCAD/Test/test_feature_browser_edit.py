# SPDX-License-Identifier: LGPL-2.1-or-later
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})
with _STUBS:
    from Gui.panel import feature_parameters, edit_feature_parameter
    from foamcad.cad.browser import Parameter
    from foamcad.facade import Quantity
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class FeatureEditingTests(unittest.TestCase):
    def test_dimensions_are_primary_attachment_internals_optional(self):
        parameters = [Parameter('MapParameter', 0, 'App::PropertyFloat'),
                      Parameter('Height', 10, 'App::PropertyLength'),
                      Parameter('MapReversed', False, 'App::PropertyBool')]
        self.assertEqual([p.name for p in feature_parameters(parameters)], ['Height'])
        self.assertEqual([p.name for p in feature_parameters(parameters, True)],
                         ['Height', 'MapParameter', 'MapReversed'])

    def test_dimension_dispatch_preserves_units_and_object_identity(self):
        calls = []
        parameter = Parameter('Height', 10, 'App::PropertyLength', '10 mm')
        edit_feature_parameter('Box002', parameter, 25, lambda *args, **kwargs: calls.append((args, kwargs)))
        self.assertEqual(calls[0][0], ('CAD.FEATURE.SET',))
        self.assertEqual(calls[0][1], {'object': 'Box002', 'property': 'Height',
                                     'value': Quantity(25.0, 'mm')})

    def test_driven_parameter_cannot_dispatch(self):
        parameter = Parameter('Height', 10, 'App::PropertyLength', expression='Spreadsheet.Height')
        with self.assertRaisesRegex(ValueError, 'expression'):
            edit_feature_parameter('Box', parameter, 20, lambda *_a, **_k: self.fail('dispatched'))

    def test_thickness_quantity_is_a_primary_editable_length(self):
        # BUG-011: Part::Thickness keeps its wall in a PropertyQuantity `Value`.
        calls = []
        parameter = Parameter('Value', 1.0, 'App::PropertyQuantity', 'mm')
        self.assertEqual([p.name for p in feature_parameters([parameter])], ['Value'])
        edit_feature_parameter('Thickness', parameter, 2.5,
                               lambda *args, **kwargs: calls.append((args, kwargs)))
        self.assertEqual(calls[0][1], {'object': 'Thickness', 'property': 'Value',
                                       'value': Quantity(2.5, 'mm')})

    def test_angle_quantity_dispatches_degrees_unitless_stays_read_only(self):
        calls = []
        edit_feature_parameter('F', Parameter('Value', 5, 'App::PropertyQuantity', '°'), 7,
                               lambda *args, **kwargs: calls.append(kwargs))
        self.assertEqual(calls[0]['value'], Quantity(7.0, 'deg'))
        with self.assertRaisesRegex(ValueError, 'inspection only'):
            edit_feature_parameter('F', Parameter('Value', 5, 'App::PropertyQuantity', 'kg'), 7,
                                   lambda *_a, **_k: self.fail('dispatched'))

    def test_unsupported_quantity_remains_read_only(self):
        parameter = Parameter('Area', 10, 'App::PropertyArea', 'mm^2')
        with self.assertRaisesRegex(ValueError, 'inspection only'):
            edit_feature_parameter('Box', parameter, 20, lambda *_a, **_k: self.fail('dispatched'))


class _Blend:
    """Just enough of a Part::Fillet for browser._parameters."""

    TypeId = 'Part::Fillet'
    PropertiesList = ['Base', 'Edges']
    Edges = [(1, 2.5, 2.5), (4, 2.5, 2.5)]

    def getTypeIdOfProperty(self, prop):
        return {'Base': 'App::PropertyLink', 'Edges': 'Part::PropertyFilletEdges'}[prop]


class BlendAndHoleDimensionsTests(unittest.TestCase):
    """TI-B-013: fillet Radius, chamfer Size and hole Diameter are editable."""

    def test_unit_is_not_mangled_by_negative_or_fractional_values(self):
        from foamcad.cad.browser import _unit_of
        self.assertEqual(_unit_of('-2 mm'), 'mm')
        self.assertEqual(_unit_of('2.5 mm'), 'mm')
        self.assertEqual(_unit_of('90 °'), '°')
        self.assertEqual(_unit_of(''), '')

    def test_fillet_exposes_its_radius(self):
        from foamcad.cad.browser import _parameters
        params = _parameters(_Blend())
        self.assertEqual([(p.name, p.value, p.type_id) for p in params],
                         [('Radius', 2.5, 'App::PropertyLength')])
        self.assertEqual([p.name for p in feature_parameters(params)], ['Radius'])

    def test_hole_shows_its_tool_dimensions_and_hides_the_tool(self):
        from Gui.panel import feature_rows
        from foamcad.cad.browser import FeatureNode, FeatureTree
        tool = FeatureNode('HoleTool', 'HoleTool', 'Part::FeaturePython', parameters=[
            Parameter('Diameter', 6.0, 'App::PropertyLength'),
            Parameter('Depth', 10.0, 'App::PropertyLength')])
        hole = FeatureNode('Hole', 'Hole', 'Part::Cut', children=['Box', 'HoleTool'])
        box = FeatureNode('Box', 'Box', 'Part::Box',
                          parameters=[Parameter('Height', 10.0, 'App::PropertyLength')])
        tree = FeatureTree('Doc', nodes=[box, tool, hole])
        rows = {node.name: [(owner, p.name) for owner, p in params]
                for node, params in feature_rows(tree)}
        self.assertNotIn('HoleTool', rows)
        self.assertEqual(rows['Hole'], [('HoleTool', 'Depth'), ('HoleTool', 'Diameter')])
        self.assertIn('HoleTool', {n.name for n, _ in feature_rows(tree, advanced=True)})


if __name__ == '__main__':
    unittest.main()
