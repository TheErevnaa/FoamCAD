# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parameter spec of the link-array operations (PLAN-029 D3, row P29-171), merged into ``param_spec.SPEC``.

Kept in its own module, as ``param_spec_4d`` is. The handlers are in ``cad/link_array.py``; every key below is read
there. The names are those of CAD.PATTERN.LINEAR / CIRCULAR (base, count, spacing, axis, count2, spacing2, axis2,
angle, centre, skip, name), so a script moves between a feature pattern and a link array by changing the op id.
"""

from __future__ import annotations

from .param_spec import _AXIS_2, P
from .value_types import (
    ANGLE, BOOLEAN, DOTTED, LENGTH, NAME, OBJECT, STRING, AnyOf, AnyRequired, Integer, ListOf, Vector,
)

_BASE = P(OBJECT, 'Solid, Part compound or Body to repeat as link instances (not an assembly occurrence: '
                  'CAD.ASSEMBLY.PATTERN patterns those).', required=True)
_SKIP_SEEDED = P(AnyOf(STRING, ListOf(Integer(1, None, quantity_ok=True))),
                 "Instances to create suppressed (the seed, 0, stays), e.g. '2, 5-7' or [2, 5]. Numbered from the "
                 "seed as CAD.PATTERN.* number them.", default='none')
_SKIP_ANY = P(AnyOf(STRING, ListOf(Integer(0, None, quantity_ok=True))),
              "Instances to create suppressed, numbered from 0 in path / point order, e.g. '0, 3-4'.", default='none')
_EXPAND = P(BOOLEAN, 'Show each instance as its own child in the tree (the link array\'s Expand).', default='False')


def _name(default):
    return P(NAME, 'Name for the created link array.', default=f"'{default}'")


LINK_SPEC = {
    'CAD.PATTERN.LINK_LINEAR': {
        'base': _BASE,
        'count': P(Integer(1, None, quantity_ok=True), 'Instances along axis, including the original.',
                   default='2'),
        'spacing': P(LENGTH, 'Distance between consecutive instances along axis.', required=True),
        'axis': P(_AXIS_2, "Direction: X/Y/Z or a straight edge 'Obj.EdgeN' (or [Obj, 'EdgeN']).", default="'X'"),
        'count2': P(Integer(1, None, quantity_ok=True), 'Instances in the second direction (a grid).', default='1'),
        'spacing2': P(LENGTH, 'Distance between instances in the second direction.', default='10 mm'),
        'axis2': P(_AXIS_2, 'Second direction, not parallel to axis.', default="'Y'"),
        'skip': _SKIP_SEEDED,
        'name': _name('LinkLinearArray'),
        'expand': _EXPAND,
    },
    'CAD.PATTERN.LINK_CIRCULAR': {
        'base': _BASE,
        'count': P(Integer(2, None, quantity_ok=True), 'Number of instances including the original.', required=True),
        'angle': P(ANGLE, 'Total sweep; 360 spreads the instances evenly, less puts the last one at this angle.',
                   default='360 deg'),
        'axis': P(_AXIS_2, "Rotation axis: X/Y/Z (through centre), a straight or circular edge 'Obj.EdgeN', or a "
                           "cylindrical face 'Obj.FaceN' (its axis).", default="'Z'"),
        'centre': P(Vector(LENGTH, 3), 'Point an X/Y/Z axis passes through.', default='[0, 0, 0] mm'),
        'skip': _SKIP_SEEDED,
        'name': _name('LinkCircularArray'),
        'expand': _EXPAND,
    },
    'CAD.PATTERN.LINK_PATH': {
        'base': _BASE,
        'reference': P(AnyOf(OBJECT, DOTTED), "Curve to follow: an object with edges, or one edge 'Obj.EdgeN'.",
                       required=True),
        'count': P(Integer(2, None, quantity_ok=True), 'Instances spread along the path, ends included.',
                   required=True),
        'align': P(BOOLEAN, 'Turn each instance to follow the path tangent.', default='False'),
        'skip': _SKIP_ANY,
        'name': _name('LinkPathArray'),
        'expand': _EXPAND,
    },
    'CAD.PATTERN.LINK_POINT': {
        'base': _BASE,
        'reference': P(OBJECT, 'Object whose points place the instances: a sketch or wire\'s vertices, a point '
                               'cloud or a compound of points.', required=True),
        'skip': _SKIP_ANY,
        'name': _name('LinkPointArray'),
        'expand': _EXPAND,
    },
    'CAD.PATTERN.LINK_SUPPRESS': {
        'array': P(OBJECT, 'Link array made by CAD.PATTERN.LINK_*.', required=True),
        'instances': P(AnyOf(STRING, ListOf(Integer(0, None, quantity_ok=True), min_items=1)),
                       "Instance numbers, e.g. '2, 5-7' or [2, 5] (the seed, 0, of a linear or circular array "
                       "cannot be suppressed).", required=True),
        'suppressed': P(BOOLEAN, 'True suppresses the instances, false switches them back on.', default='True'),
    },
    'CAD.PATTERN.LINK_EDIT': {
        'array': P(OBJECT, 'Link array made by CAD.PATTERN.LINK_*.', required=True),
        'count': P(Integer(1, None, quantity_ok=True), 'linear, circular, path: new instance count.',
                   default='unchanged'),
        'spacing': P(LENGTH, 'linear: new spacing along axis.', default='unchanged'),
        'axis': P(_AXIS_2, 'linear, circular: new direction or rotation axis.', default='unchanged'),
        'count2': P(Integer(1, None, quantity_ok=True), 'linear: new count in the second direction.',
                    default='unchanged'),
        'spacing2': P(LENGTH, 'linear: new spacing in the second direction.', default='unchanged'),
        'axis2': P(_AXIS_2, 'linear: new second direction.', default='unchanged'),
        'angle': P(ANGLE, 'circular: new total sweep.', default='unchanged'),
        'centre': P(Vector(LENGTH, 3), 'circular: new centre of an X/Y/Z axis.', default='unchanged'),
        'align': P(BOOLEAN, 'path: follow the path tangent.', default='unchanged'),
        'expand': _EXPAND,
        'restore': P(BOOLEAN, 'True puts the elements of an expanded array that a file up to 1.1.6 holds at 0, 1, '
                              '2 mm back at the places of the array; goes alone.', default='False'),
    },
}

LINK_RULES = {
    'CAD.PATTERN.LINK_EDIT': (AnyRequired('count', 'spacing', 'axis', 'count2', 'spacing2', 'axis2', 'angle',
                                          'centre', 'align', 'expand', 'restore'),),
}
