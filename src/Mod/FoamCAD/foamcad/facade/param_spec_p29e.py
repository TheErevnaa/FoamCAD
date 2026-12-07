# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 lane E: facade inputs added while `param_spec.py` is frozen (PLAN-028 open).

`param_spec.py` merges this table after its own (the lead's port hunk, NOTES.md of lane E):

    from .param_spec_p29e import SPEC_P29E  # noqa: E402 -- PLAN-029 lane E
    for _op, _keys in SPEC_P29E.items():
        SPEC[_op].update(_keys)
"""

from __future__ import annotations

from .param_spec import P
from .value_types import BOOLEAN, LENGTH, Refused

#: P29-172 (upstream f394f1b669): Hole start offset; P29-175 (upstream 03cc6671e3): Revolve ProjectAxis.
#: Both default off (R7: no key, no change).
_PROJECT_AXIS = Refused('project_axis is a CAD.REVOLVE option (the Revolution / Groove axis)')
SPEC_P29E: dict = {
    'CAD.HOLE': {
        'start_offset': P(LENGTH,
                          'Start the hole this far from the drilled face along the drilling direction (+ into the '
                          'material, - above the face); every depth and limit is measured from that start. On the '
                          'PartDesign path the hole sketch moves along the face normal.',
                          default='None (0, starts on the face)'),
    },
    'CAD.REVOLVE': {
        'project_axis': P(BOOLEAN,
                          'Revolve about the axis projected onto the profile plane (the Body Revolution or Groove '
                          'ProjectAxis property), so an axis out of that plane is accepted; the projection of an '
                          'axis normal to the plane is refused. Body path only.',
                          default='False (an axis must lie in the profile plane, as before)'),
    },
    # partdesign.wanted, shared by these Body-path operations, reads project_axis: declared here as refused
    'CAD.PAD': {'project_axis': P(_PROJECT_AXIS, 'Not accepted by CAD.PAD: project_axis is a CAD.REVOLVE option.')},
    'CAD.POCKET': {'project_axis': P(_PROJECT_AXIS, 'Not accepted by CAD.POCKET: project_axis is a CAD.REVOLVE option.')},
    'DIRECT.PULL.SKETCH_REGION': {
        'project_axis': P(_PROJECT_AXIS,
                          'Not accepted by DIRECT.PULL.SKETCH_REGION: project_axis is a CAD.REVOLVE option.'),
    },
}
