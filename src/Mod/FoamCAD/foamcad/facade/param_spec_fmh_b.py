# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane B: facade inputs of the FoamMesh section, measure and handover operations.

`param_spec.py` merges this table after its own, as it does lane A's. `CAPABILITY_ROWS` are the matching rows of
`Resources/capability-assurance-matrix.csv`.
"""

from __future__ import annotations

from .param_spec import P
from .value_types import BOOLEAN, PATH

SPEC_FMH_B: dict = {
    'PUB.FOAMMESH_SECTION': {
        'dry_run': P(BOOLEAN, 'Return {handoff, validation} and write nothing.', default='False'),
        'output_dir': P(PATH, 'Folder receiving the section files (handoff.json, geometry, surfaces/).',
                        default='None (staged for the next save of the .foamcad)'),
    },
    'PUB.FOAMMESH_MEASURE': {
        'remeasure': P(BOOLEAN, 'Measure again instead of using the last save\'s measurement.', default='False'),
    },
    'PUB.FOAMMESH_HANDOVER': {
        'path': P(PATH, 'The saved .foamcad to open in FoamMesh.', default="the document's own file"),
    },
}

#: Rows for Resources/capability-assurance-matrix.csv (the PUB.CFD_GEOMETRY row's pattern). None changes the model.
CAPABILITY_ROWS = """\
PUB.FOAMMESH_SECTION,publishing,WS-H,V1,any,any,required,required,required,n/a,no,n/a,none,automation_safe,corpus/publish,FoamMesh F1: refused while a face is unnamed,none
PUB.FOAMMESH_MEASURE,publishing,WS-H,V1,any,any,required,required,required,n/a,no,n/a,none,automation_safe,corpus/publish,FoamMesh F15: read-only,none
PUB.FOAMMESH_HANDOVER,publishing,WS-H,V1,any,any,required,required,required,n/a,no,n/a,none,automation_safe,corpus/publish,FoamMesh F1: launched:false with a message when FoamMesh is not installed,none
"""
