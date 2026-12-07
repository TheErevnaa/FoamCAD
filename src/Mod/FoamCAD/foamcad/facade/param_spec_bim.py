# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parameter spec of the CAD.BIM.* operations (BUG-1001), merged into ``param_spec.SPEC``.

Kept in its own module so the 7000-line table is not edited for ten operations at once. The handlers are in
``cad/bim_ops.py``; every key below is read there.
"""

from __future__ import annotations

from .param_spec import P
from .value_types import ANGLE, BOOLEAN, INTEGER, LENGTH, NAME, NEW_NAME, OBJECT, OBJECTS, POSITIVE_LENGTH, STRING, Enum, ListOf, Vector, AnyRequired, OnlyWith

_POINT = Vector(LENGTH, 3)
_LABEL = P(NEW_NAME, 'Label of the created element.', default='the BIM default for the element')
_LEVEL = P(OBJECT, 'Level (BuildingPart) the element is added to.', default='None (not placed in a level)')
_IFC = P(NEW_NAME, 'IFC class to file the element under, overriding the default for the kind.',
         default="the kind's own class (Wall, Column, Beam, Slab, Window, ...)")

BIM_SPEC = {
    'CAD.BIM.LEVEL': {
        'building': P(OBJECT, 'Building the level is added to.', default='None'),
        'elevation': P(LENGTH, 'Elevation of the level above the model origin.', default='0 mm'),
        'height': P(POSITIVE_LENGTH, 'Storey height.', default='3000 mm'),
        'ifc_type': _IFC,
        'label': _LABEL,
    },
    'CAD.BIM.ELEMENT.SET': {
        'base': P(OBJECT, 'New base (sketch, wire or face) of an element that has one.', default='None (unchanged)'),
        'element': P(OBJECT, 'The committed BIM element (an object with an IFC class) to change.', required=True),
        'ifc_type': P(STRING, "New IFC class; one of the element's own IfcType choices.", default='None (unchanged)'),
        'level': P(OBJECT, 'Level (Building Storey) to move the element into, out of any other.',
                   default='None (unchanged)'),
        'no_level': P(BOOLEAN, 'Take the element out of its level.', default='False'),
    },
    'CAD.BIM.WALL': {
        'align': P(Enum(source='cad.bim_ops:ALIGNMENTS', case_insensitive=True),
                   'Which side of the baseline the thickness grows to.', default="'Center'"),
        'base': P(OBJECT, 'Existing sketch, wire or face the wall follows instead of start/end.', default='None'),
        'end': P(_POINT, 'End point [x, y, z] of a straight wall (same elevation as start).'),
        'height': P(POSITIVE_LENGTH, 'Wall height.', default='3000 mm'),
        'ifc_type': _IFC,
        'label': _LABEL,
        'level': _LEVEL,
        'start': P(_POINT, 'Start point [x, y, z] of a straight wall.'),
        'thickness': P(POSITIVE_LENGTH, 'Wall thickness.', default='200 mm'),
    },
    'CAD.BIM.STRUCTURE': {
        'base': P(OBJECT, 'Closed sketch or wire to extrude instead of a block (a slab outline, a column profile).',
                  default='None'),
        'depth': P(POSITIVE_LENGTH, 'Section depth: plan Y of a column/footing/slab, vertical depth of a beam.',
                   default='width for columns; 400 mm for beams; 4000 mm for slabs'),
        'end': P(_POINT, 'Beam end [x, y, z] (the beam axis runs start to end).'),
        'height': P(POSITIVE_LENGTH, 'Rise of a column or footing.', default='3000 mm column, 400 mm footing'),
        'ifc_type': _IFC,
        'kind': P(Enum(source='cad.bim_ops:STRUCTURE_KINDS', case_insensitive=True),
                  'Structural element kind.', required=True),
        'label': _LABEL,
        'level': _LEVEL,
        'position': P(_POINT, 'Centre of the base of a column/footing, or of a slab rectangle (top face level).'),
        'start': P(_POINT, 'Beam start [x, y, z].'),
        'thickness': P(POSITIVE_LENGTH, 'Slab thickness (also the extrusion of a slab built on base).',
                       default='200 mm'),
        'width': P(POSITIVE_LENGTH, 'Section width: plan X of a column/footing/slab, width of a beam.',
                   default='300 mm column, 1000 mm footing, 200 mm beam, 4000 mm slab'),
    },
    'CAD.BIM.OPENING': {
        'height': P(POSITIVE_LENGTH, 'Opening height.', default='2100 mm door, 1200 mm window'),
        'ifc_type': _IFC,
        'kind': P(Enum(source='cad.bim_ops:OPENING_KINDS', case_insensitive=True), 'Window or door.', required=True),
        'label': _LABEL,
        'offset': P(LENGTH, "Distance from the wall's start along its axis to the opening's near edge.",
                    default='0 mm'),
        'sill': P(LENGTH, 'Height of the opening bottom above the wall base.', default='0 mm door, 900 mm window'),
        'wall': P(OBJECT, 'Straight wall that hosts the opening.', required=True),
        'width': P(POSITIVE_LENGTH, 'Opening width.', default='900 mm door, 1200 mm window'),
    },
    'CAD.BIM.SPACE': {
        'base': P(OBJECT, 'Face or solid the space is made from.', default='None'),
        'boundaries': P(OBJECTS, 'Walls, slabs and other elements that bound the room.', default='None'),
        'ifc_type': _IFC,
        'label': _LABEL,
        'level': _LEVEL,
    },
    'CAD.BIM.ROOF': {
        'base': P(OBJECT, 'Closed sketch or wire the roof covers.', required=True),
        'ifc_type': _IFC,
        'label': _LABEL,
        'level': _LEVEL,
        'overhang': P(LENGTH, 'Eave overhang beyond the wire.', default='0 mm'),
        'run': P(POSITIVE_LENGTH, 'Horizontal run of the slope from the wire inwards.', default='1000 mm'),
        'slope': P(ANGLE, 'Pitch of the roof planes, between 0 and 90 degrees.', default='45 deg'),
        'thickness': P(POSITIVE_LENGTH, 'Roof thickness.', default='200 mm'),
    },
    'CAD.BIM.STAIRS': {
        'height': P(POSITIVE_LENGTH, 'Total rise of the flight.', default='3000 mm'),
        'ifc_type': _IFC,
        'label': _LABEL,
        'length': P(POSITIVE_LENGTH, 'Run of the flight in plan.', default='3000 mm'),
        'level': _LEVEL,
        'origin': P(_POINT, 'Foot of the flight [x, y, z].', default='[0, 0, 0]'),
        'steps': P(INTEGER, 'Number of risers (at least 2).', default='17'),
        'width': P(POSITIVE_LENGTH, 'Flight width.', default='1000 mm'),
        'yaw': P(ANGLE, 'Direction of the run, turned about Z from +X.', default='0 deg'),
    },
    'CAD.BIM.SECTION_PLANE': {
        'axis': P(Enum(source='cad.bim_ops:SECTION_AXES', case_insensitive=True),
                  'Normal of the cutting plane: Y gives a front elevation, X a side, Z a plan.', default="'Y'"),
        'ifc_type': _IFC,
        'label': _LABEL,
        'objects': P(OBJECTS, 'Objects the section plane cuts.', default='None (everything)'),
        'origin': P(_POINT, 'Point the plane passes through.', default='[0, 0, 0]'),
        'size_x': P(POSITIVE_LENGTH, 'Width of the plane symbol.', default='the Arch default'),
        'size_y': P(POSITIVE_LENGTH, 'Height of the plane symbol.', default='the Arch default'),
    },
    'CAD.BIM.HIERARCHY': {
        'ifc_type': _IFC,
        'kind': P(Enum(source='cad.bim_ops:HIERARCHY_KINDS', case_insensitive=True),
                  'Kind of container to create.', required=True),
        'label': _LABEL,
        'members': P(OBJECTS, 'Existing objects the container takes in (levels, sites, elements).',
                     default='None'),
    },
    'CAD.BIM.GRID': {
        'ifc_type': _IFC,
        'label': _LABEL,
        'level': _LEVEL,
        'origin': P(_POINT, 'Grid origin [x, y, z].', default='[0, 0, 0]'),
        'x_count': P(INTEGER, 'Number of bays along X (axes = bays + 1).', default='0'),
        'x_spacing': P(POSITIVE_LENGTH, 'Bay width along X.', default='6000 mm'),
        'y_count': P(INTEGER, 'Number of bays along Y (axes = bays + 1).', default='0'),
        'y_spacing': P(POSITIVE_LENGTH, 'Bay width along Y.', default='6000 mm'),
    },
}

#: BUG-1052: mate references (named connectors on a part, re-found by geometry, mated on insert).
BIM_SPEC.update({
    'CAD.ASSEMBLY.MATEREF.SET': {
        'element': P(STRING, "Face, edge or vertex of the part to name, e.g. 'Face3', 'Edge7', 'Vertex2'.",
                     required=True),
        'mate_type': P(Enum(source='cad.assembly_mates:MATE_TYPES', extra=('Auto',)),
                       'Mate made on this reference when another part carries the same name.', default="'Auto'"),
        'name': P(NAME, "Name of the reference; parts that carry the same name mate on it ('shaft', 'seat').",
                  required=True),
        'part': P(OBJECT, 'Part (or an occurrence of it) that carries the reference.', required=True),
        'role': P(Enum(source='cad.assembly_mate_refs:ROLES', case_insensitive=True),
                  'Order the references of a part are mated in: primary first.', default="'primary'"),
    },
    'CAD.ASSEMBLY.MATEREF.DELETE': {
        'name': P(NAME, 'Name of the reference to remove.', required=True),
        'part': P(OBJECT, 'Part (or an occurrence of it) that carries the reference.', required=True),
    },
    'CAD.ASSEMBLY.MATEREF.LIST': {
        'part': P(OBJECT, 'Part (or an occurrence of it) whose references are listed and re-resolved.',
                  required=True),
    },
    'CAD.ASSEMBLY.MATEREF.APPLY': {
        'all_matches': P(BOOLEAN, 'Mate the target to every occurrence that shares a name, not just the first.',
                         default='False'),
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'names': P(ListOf(NAME, single_ok=True), 'Only these reference names.', default='all shared names'),
        'others': P(ListOf(OBJECT, single_ok=True), 'Occurrences to mate to.',
                    default='every other occurrence of the assembly'),
        'target': P(OBJECT, 'Occurrence to mate.'),
        'targets': P(ListOf(OBJECT, single_ok=True), 'Occurrences to mate.'),
    },
})

BIM_RULES = {
    'CAD.BIM.ELEMENT.SET': (AnyRequired('level', 'no_level', 'ifc_type', 'base'),),
    'CAD.BIM.WALL': (AnyRequired(('start', 'end'), 'base'),),
    'CAD.BODY.FEATURE_FOLDER': (OnlyWith('rename_to', 'body'),),
    'CAD.ASSEMBLY.MATEREF.APPLY': (AnyRequired('target', 'targets'),),
}
