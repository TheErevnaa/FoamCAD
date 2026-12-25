# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane A: facade inputs of the pair and patch-type operations (hand-off spec part 1).

`param_spec.py` merges this table after its own (the lead's port hunk, LANE-A.md):

    from .param_spec_fmh_a import SPEC_FMH_A  # noqa: E402 -- FoamMesh hand-off lane A
    for _op, _keys in SPEC_FMH_A.items():
        SPEC.setdefault(_op, {}).update(_keys)

`CAPABILITY_ROWS` are the matching rows of `Resources/capability-assurance-matrix.csv` (one per new op).
"""

from __future__ import annotations

from .param_spec import P
from .value_types import (
    BOOLEAN,
    DOTTED,
    MAPPING,
    NUMBER,
    SEMANTIC_ID,
    STRING,
    WHOLE_OBJECT,
    AnyOf,
    Enum,
    Integer,
    ListOf,
    Mapping,
    QuantityType,
    Vector,
)

_KIND = Enum(source='semantic.foammesh_defaults:ALL_PAIR_KINDS')
_MM = QuantityType('length', bare_ok=True, bare_meaning='mm')
_TOLERANCE = QuantityType('length', bare_ok=True, bare_meaning='mm', positive=True)
_PAIR = P(SEMANTIC_ID, 'Stable ID of the pair (interface region).', required=True)
_DRY_RUN = P(BOOLEAN, 'Return the proposals without creating anything.',
             default='True, or False when accept is given')
_ACCEPT = P(ListOf(STRING, single_ok=True),
            'Ids of the proposals to create (from a dry run of the same model); all are created in this one '
            'command, so one undo step.', default='None (nothing created)')
_TRANSFORM = ('The transform taking side A onto side B, in mm and degrees: {"type": "coincident"}, '
              '{"type": "translational", "separationVector": [x, y, z]} or {"type": "rotational", '
              '"rotationCentre": [x, y, z], "rotationAxis": [x, y, z], "rotationAngleDegrees": a}.')

SPEC_FMH_A: dict = {
    'SEM.INTERFACE.CREATE': {
        'kind': P(_KIND,
                  "Pair kind: cyclic, cyclicNonConformal, slidingInterface, mapped or regionInterface; the "
                  "legacy 'interface', 'periodic' and 'coupled' are still accepted. The Interface Pair panel "
                  "offers the three legacy kinds; the FoamMesh kinds are set in the Pairs panel.",
                  default="'interface'"),
        'transform': P(MAPPING, _TRANSFORM + ' Found by the match check when absent.', default='None'),
        'match_tolerance': P(_TOLERANCE, 'Match tolerance of the pair check.',
                             default='None (1e-3 of the square root of side A\'s area)'),
        'zone': P(SEMANTIC_ID, 'The rotating volume region a slidingInterface belongs to.', default='None'),
        'sector_count': P(Integer(minimum=2), 'Whole sectors in a full turn (rotational periodic pair).',
                          default='None (360 / angle when whole)'),
    },
    'SEM.SURFACE.SET_PATCH_TYPE': {
        'region': P(SEMANTIC_ID, 'Stable ID of the surface region.', required=True),
        'patch_type': P(Enum(source='semantic.foammesh_defaults:PATCH_TYPES'),
                        'OpenFOAM patch type override; null returns the surface to its role default.',
                        default='None (the role default)'),
    },
    'SEM.INTERFACE.SET_KIND': {
        'pair': _PAIR,
        'kind': P(_KIND, 'New pair kind.', required=True),
    },
    'SEM.INTERFACE.SWAP': {'pair': _PAIR},
    'SEM.INTERFACE.DELETE': {'pair': _PAIR},
    'SEM.INTERFACE.CHECK': {
        'pair': P(SEMANTIC_ID, 'Stable ID of one pair to check.', default='None (every pair)'),
    },
    'SEM.INTERFACE.FIND': {
        'bodies': P(ListOf(WHOLE_OBJECT, single_ok=True), 'Bodies to search.', default='None (the whole document)'),
        'axis': P(Mapping({'point': Vector(_MM), 'direction': Vector(NUMBER)}, required=('direction',), extra=False),
                  'Limit rotations to this axis: {point, direction}.', default='None (any axis)'),
        'dry_run': _DRY_RUN,
        'accept': _ACCEPT,
    },
    'SEM.INTERFACE.FROM_REPORT': {
        'rows': P(ListOf(MAPPING, min_items=1), 'Rows of CFD.INTERFACE_REPORT.', required=True),
        'dry_run': _DRY_RUN,
        'accept': _ACCEPT,
    },
    'SEM.VOLUME.SET_CAD_PICKS': {
        'region': P(SEMANTIC_ID, 'Stable ID of the volume region.', required=True),
        'rotor_bodies': P(ListOf(WHOLE_OBJECT, single_ok=True), 'The bodies that turn with the zone.',
                          default='None'),
        'axis_source': P(AnyOf(DOTTED, WHOLE_OBJECT), 'The face or joint the rotation axis was taken from.', default='None'),
    },
}

#: Rows for Resources/capability-assurance-matrix.csv, in its column order (the SEM.INTERFACE.CREATE row's
#: pattern). A dry run of FIND / FROM_REPORT is read-only; the rest create, modify or delete a region.
CAPABILITY_ROWS = """\nSEM.SURFACE.SET_PATCH_TYPE,semantics,WS-E,V1,any,any,required,required,required,n/a,no,required,modifies,automation_safe,corpus/semantic/naming,FoamMesh F2: refused on a surface typed by its pair,none
SEM.INTERFACE.SET_KIND,semantics,WS-E,V1,any,any,required,required,required,n/a,no,required,modifies,review_required,corpus/semantic/interface,FoamMesh F3: the match check is re-run on the new kind,none
SEM.INTERFACE.SWAP,semantics,WS-E,V1,any,any,required,required,required,n/a,no,required,modifies,automation_safe,corpus/semantic/interface,FoamMesh F3: the transform is inverted,none
SEM.INTERFACE.DELETE,semantics,WS-E,V1,any,any,required,required,required,n/a,no,required,deletes,review_required,corpus/semantic/interface,FoamMesh F3: the sides stay unpaired,none
SEM.INTERFACE.CHECK,semantics,WS-E,V1,any,any,required,required,required,n/a,no,required,modifies,automation_safe,corpus/semantic/interface,FoamMesh F5: judged on stored face signatures,none
SEM.INTERFACE.FIND,semantics,WS-E,V1,any,any,required,required,required,n/a,no,required,creates,review_required,corpus/semantic/interface,FoamMesh F11: dry run by default; only pairs that pass the match check are proposed,none
SEM.INTERFACE.FROM_REPORT,semantics,WS-E,V1,any,any,required,required,required,n/a,no,required,creates,review_required,corpus/semantic/interface,FoamMesh F12: overlapping rows are refused,none
SEM.VOLUME.SET_CAD_PICKS,semantics,WS-E,V1,any,any,required,required,required,n/a,no,required,modifies,automation_safe,corpus/semantic/naming,FoamMesh F15,none
"""
