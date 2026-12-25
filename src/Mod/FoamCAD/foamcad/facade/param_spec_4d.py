# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parameter spec of the PLAN-024 4-D operations (BUG-2765 Draft half, BUG-3008), merged into ``param_spec.SPEC``.

Kept in its own module, as ``param_spec_bim`` is, so the large table is touched by two lines. The handlers are in
``cad/draft_native.py``, ``cad/draft_2d.py`` (DRAFT.DRAW's working plane), ``cad/clipboard_ops.py``,
``cad/spreadsheet_ops.py``, ``cad/bim_native.py`` and ``cad/sketch_auto.py``; every key below is read there.
"""

from __future__ import annotations

from .param_spec import P
from .value_types import (
    ANGLE, BOOLEAN, INTEGER, LENGTH, MAPPING, NEW_NAME, NUMBER, OBJECT, OBJECTS, PATH, STRING, AnyOf,
    AnyRequired, Enum, Integer, ListOf, Mapping, Number, RequiredWhen, String, Vector,
)
from .value_types import MAX_NAME_LENGTH

_COLOR = Vector(Number(0, 1), 3)
#: BUG-3365: a layer name with at least one visible character (an empty or blank name was committed).
_LAYER_NAME = String(f"a non-empty string of at most {MAX_NAME_LENGTH} characters", MAX_NAME_LENGTH, pattern=r"^\s*\S")
_LABEL = P(NEW_NAME, 'Label of the created object.', default='the stock default')
_LEVEL = P(OBJECT, 'Level (BuildingPart) the new object is added to.', default='None (not placed in a level)')
_IFC = P(NEW_NAME, 'IFC class to file the new object under.', default='the stock default')

SPEC_4D = {
    'DRAFT.EDIT': {
        'action': P(Enum(source='cad.draft_native:EDIT_ACTIONS'),
                    "'move' node index to point, 'insert' point before node index, or 'delete' node index.",
                    default="'move'"),
        'index': P(INTEGER, '0-based node index (insert: the new node takes this index; the node count appends).',
                   required=True),
        'object': P(OBJECT, 'Draft wire, B-spline or Bezier curve whose nodes are edited.', required=True),
        'point': P(ListOf(LENGTH, 2, 3), 'move, insert: the node position [x, y] or [x, y, z] in world coordinates.',
                   default='required for move and insert'),
    },
    'DRAFT.ANNOTATION_STYLE': {
        'action': P(Enum(source='cad.draft_native:STYLE_ACTIONS'),
                    "'create', 'update', 'rename' or 'delete' a style saved in the document, or 'apply' it to "
                    "annotations (a display property: GUI session only).", default="'create'"),
        'name': P(NEW_NAME, 'Style name (the Annotation Styles editor\'s list).', required=True),
        'new_name': P(NEW_NAME, 'rename: the new style name.', default='required for rename'),
        'objects': P(OBJECTS, 'apply: the annotations (dimensions, texts, labels) to give the style; create, update: '
                              'also give it to these, in the same step.',
                     default='required for apply'),
        'bold': P(BOOLEAN, 'Bold text, where the font has a bold face.', default='False'),
        'italic': P(BOOLEAN, 'Italic text, where the font has an italic face.', default='False'),
        'justification': P(Enum(source='cad.draft_native:JUSTIFICATIONS'), "Texts: 'Left', 'Center' or 'Right'.",
                           default='as the text is'),
        'arrow_size_start': P(LENGTH, 'Arrow size at the start.', default="Draft's preference"),
        'arrow_size_end': P(LENGTH, 'Arrow size at the end.', default="Draft's preference"),
        'arrow_type_start': P(Enum(source='cad.draft_native:ARROW_TYPES'), 'Arrow at the start.',
                              default="Draft's preference"),
        'arrow_type_end': P(Enum(source='cad.draft_native:ARROW_TYPES'), 'Arrow at the end.',
                            default="Draft's preference"),
        'decimals': P(Integer(0, None), 'Decimals shown in dimensions.', default="Draft's preference"),
        'dim_overshoot': P(LENGTH, 'Dimension line overshoot.', default="Draft's preference"),
        'ext_lines': P(LENGTH, 'Extension line length.', default="Draft's preference"),
        'ext_overshoot': P(LENGTH, 'Extension line overshoot.', default="Draft's preference"),
        'font_name': P(STRING, 'Font name.', default="Draft's preference"),
        'font_size': P(LENGTH, 'Text height.', default="Draft's preference"),
        'line_color': P(_COLOR, 'Line colour [r, g, b], each 0 to 1.', default="Draft's preference"),
        'line_spacing': P(NUMBER, 'Line spacing factor of multi-line text.', default="Draft's preference"),
        'line_width': P(Integer(0, None), 'Line width in pixels.', default="Draft's preference"),
        'scale_multiplier': P(NUMBER, 'Annotation scale multiplier.', default="Draft's preference"),
        'show_line': P(BOOLEAN, 'Show the dimension line.', default="Draft's preference"),
        'show_unit': P(BOOLEAN, 'Show the unit after the value.', default="Draft's preference"),
        'text_color': P(_COLOR, 'Text colour [r, g, b], each 0 to 1.', default="Draft's preference"),
        'text_spacing': P(LENGTH, 'Gap between the dimension line and its text.', default="Draft's preference"),
        'unit_override': P(STRING, "Unit the value is shown in ('' keeps the document's).",
                           default="Draft's preference"),
    },
    'CAD.OBJECT.COPY': {
        'dependencies': P(BOOLEAN, "Also copy the objects they depend on (the stock Copy's dependency dialog, "
                                   "checked by default).", default='True'),
        'objects': P(OBJECTS, 'Objects to copy and paste into their document.', required=True),
    },
    'CAD.SKETCH.GEOMETRY.COPY': {
        'cut': P(BOOLEAN, 'Remove the geometry from the source sketch (Cut); needs another target sketch.',
                 default='False'),
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of the sketch geometry to copy (with the constraints among it).',
                      required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject the geometry is copied from.', required=True),
        'target': P(OBJECT, 'Sketch the geometry is pasted into, at the same sketch coordinates.',
                    default='the source sketch'),
    },
    'CAD.SKETCH.CONSTRAINT.AUTO': {
        'angle_tolerance': P(ANGLE, 'Lines within this angle of the sketch axes become horizontal or vertical.',
                             default='1 deg'),
        'include_construction': P(BOOLEAN, 'Also constrain construction geometry.', default='True'),
        'kinds': P(ListOf(Enum(source='cad.sketch_auto:AUTO_KINDS'), min_items=1, single_ok=True),
                   'The constraints to add where missing.', default="['coincident', 'horizontal_vertical']"),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to constrain.', required=True),
        'tolerance': P(LENGTH, 'Endpoints closer than this become coincident (equal: lengths/radii this close).',
                       default='0.001 mm'),
    },
    'CAD.SPREADSHEET.CREATE': {
        'aliases': P(MAPPING, "Aliases to set: {cell: alias}, e.g. {'B1': 'width'}.", default='none'),
        'cells': P(MAPPING, "Cell contents as typed into the sheet: {cell: content}, e.g. {'B1': '=40mm'}.",
                   default='none'),
        'name': P(NEW_NAME, 'Label of the new spreadsheet.', default="'Spreadsheet'"),
    },
    'CAD.SPREADSHEET.IMPORT': {
        'delimiter': P(STRING, "Field separator: 'tab', 'comma', 'semicolon' or one character.", default="'tab'"),
        'escape': P(STRING, 'Escape character.', default="'\\\\'"),
        'name': P(NEW_NAME, 'Label of the new spreadsheet.', default='the file name'),
        'path': P(PATH, 'Delimited text file to read.', required=True),
        'quote': P(STRING, 'Quote character.', default="'\"'"),
    },
    'CAD.SPREADSHEET.ALIAS': {
        'alias': P(STRING, "Alias for the cell (letters, digits, _); '' clears it.", required=True),
        'cell': P(STRING, "Cell address, e.g. 'B2'.", required=True),
        'sheet': P(OBJECT, 'Spreadsheet to edit.', required=True),
    },
    'CAD.SPREADSHEET.EXPORT': {
        'delimiter': P(STRING, "Field separator: 'tab', 'comma', 'semicolon' or one character.", default="'tab'"),
        'escape': P(STRING, 'Escape character.', default="'\\\\'"),
        'overwrite': P(BOOLEAN, 'Replace an existing file instead of refusing.', default='False'),
        'path': P(PATH, 'Output file.', required=True),
        'quote': P(STRING, 'Quote character.', default="'\"'"),
        'sheet': P(OBJECT, 'Spreadsheet to write.', required=True),
    },
    'CAD.BIM.AXIS': {
        'angles': P(ListOf(ANGLE, min_items=1), 'Angle of each axis (one per axis).', default='0 deg each'),
        'count': P(Integer(1, None), 'Number of parallel axes.', default='1'),
        'distances': P(ListOf(LENGTH, min_items=1), 'Distance of each axis from the previous one (the first is '
                                                     'usually 0); overrides count and spacing.',
                       default='count axes spacing apart'),
        'label': _LABEL,
        'length': P(LENGTH, 'Length of the axes.', default='3000 mm'),
        'level': _LEVEL,
        'origin': P(Vector(LENGTH, 3), 'Placement origin [x, y, z].', default='[0, 0, 0]'),
        'spacing': P(LENGTH, 'Distance between neighbouring axes.', default='1000 mm'),
        'yaw': P(ANGLE, 'Turn of the axis set about Z.', default='0 deg'),
    },
    'CAD.BIM.AXIS_SYSTEM': {
        'axes': P(OBJECTS, 'Arch axis sets the system combines.', required=True),
        'label': _LABEL,
        'level': _LEVEL,
    },
    'CAD.BIM.CLASSIFICATION': {
        'code': P(STRING, "Classification code, e.g. 'Uniclass Pr_20_93' ('' clears it).", default='unchanged'),
        'label': P(NEW_NAME, 'New label (one object only), as the dialog edits it.', default='unchanged'),
        'objects': P(OBJECTS, 'BIM elements to classify.', required=True),
    },
    'CAD.BIM.IFC_PROPERTIES': {
        'objects': P(OBJECTS, 'BIM elements whose IfcProperties change.', required=True),
        'remove': P(ListOf(STRING, single_ok=True), 'Property names to remove.', default='none'),
        'set': P(ListOf(Mapping({'name': STRING, 'pset': STRING, 'type': STRING, 'value': STRING},
                                required=('name', 'pset'), extra=False), min_items=1, single_ok=True),
                 "Properties to add or change: {name, pset, type (an IFC value type such as 'IfcLabel'), value}.",
                 default='none'),
    },
    'CAD.MATERIAL.SET': {
        'apply_appearance': P(BOOLEAN, "Library material: also show its library colour on the bodies.",
                              default='False'),
        'material': P(STRING, "A material of FoamCAD's library by id (e.g. 'metals_steel', 'aluminium_6061_t6'; "
                              "CAD.MATERIAL.LIST searches them) or one of the 18 earlier names ('Steel', "
                              "'Aluminium 6061'...): sets the part's material, id and density. Anything else is a "
                              "stock material card (appearance): its UUID, or its name when one card has it "
                              "(e.g. 'Steel-C15').", required=True),
        'objects': P(OBJECTS, 'Parts or bodies given the material (a stock card: objects with a ShapeMaterial).',
                     required=True),
    },
    'CAD.MATERIAL.LIST': {
        'id': P(STRING, 'One material by its library id.', default='none (search)'),
        'kind': P(Enum(source='cad.material_library:KINDS'), "Only solids or only fluids.", default='both'),
        'limit': P(Integer(1, 1000), 'Most rows returned (count gives the number of matches).', default='50'),
        'search': P(STRING, 'Words of the id, name, aliases or class; every word must match.',
                    default="'' (the whole library)"),
    },
    'CAD.MATERIAL.FLUID.SET': {
        'fluid': P(STRING, "The domain fluid: a fluid of FoamCAD's library by id or name (e.g. 'Air', 'Water'); "
                           "'' or 'none' clears it. Written into the FoamMesh / FoamFlow hand-off.",
                   required=True),
    },
    'CAD.MATERIAL.USER.SET': {
        'conductivity': P(Number(0, exclusive_min=True), "A fluid's thermal conductivity in W/(m·K).",
                          default='none (left out)'),
        'density': P(Number(0, exclusive_min=True), "Density in kg/m³; a fluid's at 20 °C and 1 atm.",
                     required=True),
        'id': P(STRING, 'The id of the user material to change; name may then be a new name for it.',
                default='none (by name)'),
        'kind': P(Enum(source='cad.material_library:KINDS'), "A solid or a fluid.", default="'solid'"),
        'name': P(STRING, "The material's name. Its id starts with user. and is made from the name; it never replaces "
                          "another material. The same name again changes that user material.", required=True),
        'source': P(STRING, 'Where the values come from (a data sheet, a standard, a measurement); shown with '
                            'the material everywhere.', default="'typed by the user, no source given'"),
        'specific_heat': P(Number(0, exclusive_min=True), "A fluid's specific heat in J/(kg·K).",
                           default='none (left out)'),
        'viscosity': P(Number(0, exclusive_min=True), "A fluid's dynamic viscosity in Pa·s.",
                       default='none (left out)'),
    },
    'CAD.BIM.IFC_ELEMENTS': {
        'elements': P(ListOf(Mapping({'object': OBJECT, 'ifc_type': STRING, 'material': OBJECT},
                                     required=('object',), extra=False), min_items=1, single_ok=True),
                      'Rows of the IFC Elements dialog: {object, ifc_type, material}.', required=True),
    },
}

#: DRAFT.DRAW's working plane (Select Plane, BUG-2765): added to the existing DRAFT.DRAW entry.
DRAFT_DRAW_PLANE = {
    'plane': P(AnyOf(Enum(source='cad.draft_2d:PLANES', case_insensitive=True), STRING),
               "Working plane: 'XY', 'XZ' or 'YZ' (Draft's Top, Front, Side) or a planar face 'Object.FaceN'; the "
               "points are then [u, v] on it.", default='none (world XY coordinates)'),
    'plane_offset': P(LENGTH, 'Offset of the working plane along its normal.', default='0 mm'),
}

#: DRAFT.LAYER's Layer Manager row (T245): the columns the stock dialog edits, on create and with action 'set'.
DRAFT_LAYER_ROW = {
    'action': P(Enum(source='cad.draft_2d:LAYER_ACTIONS'),
                "'create' a layer, 'add' objects to one, 'lock' / 'unlock' one (a locked layer's objects cannot be "
                "picked or modified), or 'set' its Layer Manager row (name, visible and the style keys).",
                default="'create'"),
    'layer': P(OBJECT, 'add, lock, unlock, set: the Draft layer.', default='required for add, lock, unlock, set'),
    'name': P(_LAYER_NAME, "create: layer name; set: the layer's new name (its label); never empty.",
              default="'Layer' / unchanged"),
    'visible': P(BOOLEAN, "create, set: the layer's visibility (the Layer Manager's tick).",
                 default='True / unchanged'),
    'draw_style': P(Enum(source='cad.draft_2d:LAYER_DRAW_STYLES', case_insensitive=True),
                    'create, set: draw style of the layer (GUI session only: a display property, refused headless).',
                    default="'Solid' / unchanged"),
    'transparency': P(Integer(0, 100), 'create, set: transparency in percent (GUI session only: a display '
                      'property, refused headless).', default='0 / unchanged'),
    'line_print_color': P(_COLOR, 'create, set: line colour when printed [r, g, b], each 0 to 1 (GUI session only: '
                          'a display property, refused headless).', default="Draft's preference / unchanged"),
    'line_color': P(_COLOR, 'create, set: line colour [r, g, b], each 0 to 1 (GUI session only: a display property, '
                    'refused headless).', default='[0, 0, 0] / unchanged'),
    'shape_color': P(_COLOR, 'create, set: face colour [r, g, b], each 0 to 1 (GUI session only: a display '
                     'property, refused headless).', default='[0.8, 0.8, 0.8] / unchanged'),
    'line_width': P(NUMBER, 'create, set: line width (GUI session only: a display property, refused headless).',
                    default='2 / unchanged'),
}

RULES_4D = {
    'DRAFT.EDIT': (RequiredWhen('action', ('move', 'insert'), ('point',), default='move'),),
    'DRAFT.ANNOTATION_STYLE': (RequiredWhen('action', ('rename',), ('new_name',)),
                               RequiredWhen('action', ('apply',), ('objects',))),
    'CAD.BIM.CLASSIFICATION': (AnyRequired('code', 'label'),),
    'CAD.BIM.IFC_PROPERTIES': (AnyRequired('set', 'remove'),),
    'DRAFT.LAYER': (RequiredWhen('action', ('add',), ('layer', 'objects')),
                    RequiredWhen('action', ('lock', 'unlock', 'set'), ('layer',))),
}
