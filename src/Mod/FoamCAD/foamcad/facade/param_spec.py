# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Facade's parameter spec table (MCP plan P1, decision D3).

One entry per (operation, key): the value type (which carries the unit and
any enum, read from the handler's own table), a one-sentence description,
whether the handler refuses the call without it, and the default it uses when
the key is absent. ``params.DECLARED`` is derived from this table, so the key
set the Facade enforces, the types it checks and the MCP ``input_schema`` it
publishes cannot disagree.

Each entry was written from the handler code that reads the key (the research
record, with file:line evidence per key, is in
Plan/artifacts/mcp-coverage-20261013/spec-research/). A type is never
stricter than the handler: where a handler takes several forms, the type is
an ``AnyOf`` of them. ``Opaque`` marks the one key typed by its target (a
feature property's own type); ``Refused`` a key an operation declares but
never reads (BUG-264 NEW-9). Both are counted in Test/test_param_spec.py.
``RULES`` holds the keys needed on one path only (BUG-265).
"""

from __future__ import annotations

from dataclasses import dataclass

from .value_types import (  # noqa: F401 -- the table's vocabulary
    ANGLE, AREA, BOOLEAN, COUNT, DOTTED, ENTITY_REF, FACE_DOTTED, IGNORED, INDEX, INDICES, INTEGER,
    LENGTH, MAPPING, NAME, NEW_NAME, NUMBER, OBJECT, OBJECTS, PATH, PLACE_AXIS, POSITIVE_LENGTH,
    QUALIFIED_OBJECT, REGION, SEMANTIC_ID, SIGNATURE, SIGNED_AXIS, STRING, SUBELEMENT,
    SUPPORT_REFERENCE, TEXT, TEXT_OPT, VOLUME, AnyOf, AnyRequired, Boolean, Enum, Integer, ListOf, Mapping,
    Number, OneRequired, OnlyWhen, OnlyWith, Opaque, QuantityType, Refused, RequiredWhen, Rule, String, SumAbove,
    Tagged, ValueType, Vector, WHOLE_OBJECT,
)


@dataclass(frozen=True)
class Param:
    """One key of one operation."""

    type: ValueType
    description: str
    #: The handler refuses the call when the key is absent, whatever else is given.
    required: bool = False
    #: What the handler uses when the key is absent (prose: "10 mm", "False").
    default: str | None = None


def P(type: ValueType, description: str, required: bool = False,  # noqa: N802, A002
      default: str | None = None) -> Param:
    return Param(type, description, required, default)


_ANGLE2 = Refused('a sketch-region pull is a pad; its second size is length2')
_ANGLE2_2 = Refused("a pad's second size is length2")
_ANGLE2_3 = Refused("a pocket's second size is depth2")
_AXIS = AnyOf(Enum(source='direct.stack:AXES', case_insensitive=True), SUBELEMENT)
_AXIS_2 = AnyOf(Enum(source='cad.features:_AXES', case_insensitive=True), DOTTED, Vector(STRING, 2))
_BINARY = Refused('only DOC.EXPORT.STL is written binary or ASCII')
_BOUNDARIES = ListOf(AnyOf(DOTTED, Mapping({'edge': DOTTED, 'continuity': Enum(source='cad.filling:ORDERS', case_insensitive=True), 'support': AnyOf(DOTTED, SUBELEMENT)}, required=('edge',), extra=False)), min_items=1)
_CONTINUITY = Enum(source='cad.match:CONTINUITIES', case_insensitive=True)
#: BUG-2516: one rule of a blend's `select` (cad/edge_select.py).
_EDGE_DIR = AnyOf(STRING, Vector(NUMBER))
_EDGE_RULE = Mapping({'curve': STRING, 'direction': _EDGE_DIR,
                      'normals': ListOf(_EDGE_DIR, min_items=1, max_items=2),
                      'convexity': Enum(source='cad.edge_select:CONVEXITIES', case_insensitive=True),
                      'radius': LENGTH, 'min_length': LENGTH, 'max_length': LENGTH, 'extreme': _EDGE_DIR,
                      'count': AnyOf(Integer(1, None), Enum(source='cad.edge_select:COUNT_ALL'))}, extra=False)
_EDGE_SELECT = P(AnyOf(_EDGE_RULE, ListOf(_EDGE_RULE, min_items=1)),
                 "Edges by what they are instead of their numbers (one rule or a list): curve ('line', 'circle'), "
                 "direction (X/Y/Z, '-x' or [x, y, z]: a line's direction or a circle's axis), normals (the outward "
                 "normals of the faces the edge joins, one or two), convexity ('concave' / 'convex'), radius, "
                 "min_length / max_length, extreme (keep the matches farthest along this axis), count (how many it "
                 "must match, or 'all'; default: the number matched now). Kept on the feature and applied again "
                 "whenever the base is rebuilt (PARAM.SET, PARAM.REGENERATE, CAD.FEATURE.SET), so the same edges "
                 "stay blended when their numbers change; a rule that then matches another number of edges is "
                 "refused. Not with edges or faces.",
                 default='None')
_DEPTH2 = Refused("a revolve's second size is angle2")
#: BUG-2300: the camera's angle and lengths: a Quantity, or a plain number in its documented unit.
_CAMERA_ANGLE = QuantityType("angle", bare_ok=True, bare_meaning="degrees", positive=True)
_CAMERA_LENGTH = QuantityType("length", bare_ok=True, bare_meaning="mm", positive=True)
#: BUG-2824: a camera point coordinate (eye, target): a length Quantity or a plain number in mm, any sign.
_CAMERA_POINT = QuantityType("length", bare_ok=True, bare_meaning="mm")
# BUG-2741: the key names its unit, so a plain number is millimetres (the handler converts; <= 0 refused there).
_DEVIATION_MM = QuantityType("length", bare_ok=True, bare_meaning="mm")
#: BUG-3849: a detail's model point: length Quantities or plain numbers in the document's unit (mm).
_DETAIL_POINT = QuantityType("length", bare_ok=True, bare_meaning="mm")
#: BUG-2742: a face of an object, 'Obj.FaceN' (DOTTED also takes edges and vertices).
_FACE_REF = String("an 'Object.FaceN' reference", 510, pattern=r"^[^.\s][^.]*\.Face[0-9]+$")
_DIRECTION = AnyOf(Enum(source='direct.pull_result:_AXES', extra=('-X', '-Y', '-Z', '+X', '+Y', '+Z', 'normal', 'face normal'), case_insensitive=True), DOTTED, OBJECT, Vector(NUMBER, 3))
_DONOR_SEARCH = Refused("The mesher decides it (section 17.5); FoamCAD publishes the region's geometry and meshing intent only")
_END = AnyOf(Enum(source='cad.loft_conditions:CONDITIONS', case_insensitive=True), Mapping({'condition': Enum(source='cad.loft_conditions:CONDITIONS', case_insensitive=True), 'face': DOTTED, 'weight': NUMBER}, required=('condition',), extra=False))
_END_CONDITION = Enum(source=('cad.partdesign:_DIMENSION', "cad.partdesign:_TYPES['pad']"), extra=('symmetric', 'mid_plane'), case_insensitive=True)
_END_END = Enum(source='cad.curves:CURVE_ENDS', case_insensitive=True)
_FEATURE_ANGLE = Refused('only DOC.EXPORT.STL and DOC.EXPORT.OBJ split patches by feature angle')
_FIRST = AnyOf(DOTTED, Mapping({'object': OBJECT, 'face': INDEX}, required=('object',)))
#: BUG-2491: the frame an op on several objects reads its point and direction numbers in.
_OP_FRAME = Enum(source='cad.partdesign:FRAMES', case_insensitive=True)
_OP_FRAME_TEXT = ("target: the numbers are in the Shape frame of the first input (the containers above it; the world "
               "for a top-level one), also for inputs held in other App::Parts, which stand where the model shows them; "
               "world: they are world coordinates, as the window sends them for inputs in different App::Parts. The "
               "result belongs to the App::Part of the first input.")
_FRAME = Enum(source='cad.reference_frames:FRAMES')
_GUIDES = ListOf(AnyOf(DOTTED, OBJECT), min_items=1, single_ok=True)
_GUIDE_TANGENTS = ListOf(Mapping({'guide': DOTTED, 'face': DOTTED, 'weight': NUMBER}, required=('guide', 'face'), extra=False), min_items=1)
_INSTANCES = ListOf(Mapping({'finding': STRING, 'element': SUBELEMENT}, required=('finding',), extra=False,
                            text='an instance of a Check finding (an object with key finding; element optional)'),
                    min_items=1, single_ok=True)
_INTENT = Enum(source='direct.selection:SelectionIntent')
_INTENT_2 = Enum(source='semantic.region:PublishIntent', extra=('publish_as_volume',))  # extra: D2 read alias
_INTERPOLATION_ORDER = Refused("The solver decides it (section 17.5); FoamCAD publishes the region's geometry and meshing intent only")
_JOINT_TYPE = Enum(('Fixed', 'Revolute', 'Cylindrical', 'Slider', 'Ball', 'Distance', 'Parallel', 'Perpendicular', 'Angle', 'RackPinion', 'Screw', 'Gears', 'Belt'))
_MATE_TYPE = Enum(source='cad.assembly_mates:MATE_TYPES', extra=('Auto',))
_MARGINS = Mapping({'upstream': LENGTH, 'downstream': LENGTH, 'side': LENGTH, 'top': LENGTH, 'bottom': LENGTH}, extra=False)
_MEMBERS = AnyOf(DOTTED, OBJECT, ListOf(AnyOf(DOTTED, OBJECT)))
_NAME = Refused('imported bodies are named from the file (and its product names)')
_PADDING = Mapping({'-x': LENGTH, '+x': LENGTH, '-y': LENGTH, '+y': LENGTH, '-z': LENGTH, '+z': LENGTH})
_PARAMETER = Number(0, 1, exclusive_min=True, exclusive_max=True)
_PROJECT_PLANE = AnyOf(Enum(source='cad.measure_ext:PLANES', case_insensitive=True), DOTTED, Vector(NUMBER, 3))
_PER_PATCH_FILES = Refused('only DOC.EXPORT.STL and DOC.EXPORT.OBJ write one file per patch')
_PLANE = Enum(source='cad.handlers:_SKETCH_PLANES', case_insensitive=True)
_PLANE_2 = Enum(source='cad.surface_edit:PLANES', case_insensitive=True)
_REFERENCE1 = AnyOf(STRING, Mapping({'object': OBJECT, 'subelement': STRING, 'vertex': STRING}, required=('object',)), ListOf(STRING, min_items=2))
_RESULT_POLICY = Enum(source='direct.pull_result:POLICIES', extra=('modify',))
_ROLE = Enum(source='semantic.region:SemanticRole')
_RULE = Mapping({'predicate': AnyOf(MAPPING, STRING), 'entity_kind': STRING, 'name': STRING, 'description': TEXT_OPT, 'rule_id': SEMANTIC_ID})
_SCHEMA = Refused('only DOC.EXPORT.STEP writes an application protocol')
_VERIFY = Refused('only DOC.EXPORT.STEP can verify its file by reading it back')
_MESH_ONLY = Refused('only the mesh formats (STL, OBJ, 3MF, PLY) scale or re-orient what they write')
_EXCHANGE_UNIT = Refused('only STEP and IGES write a length unit; the mesh formats take scale')
_EXPORT_FRAME = Refused('only the exact formats (STEP, IGES, glTF, BREP) are written in a frame; a mesh export is re-oriented with up_axis')
_INTERSECT_REGIONS = Refused('region picks (overlap, first_only, second_only) are an Intersect option of CAD.BOOLEAN.COMMON and DIRECT.COMBINE.INTERSECT')
_PROFILE_FACES = Refused('picking sketch regions (profile_faces) is a Pad option of CAD.PAD and DIRECT.PULL.SKETCH_REGION')
_SEW = Refused('a mesh import is always sewn into a shell')
_SOURCES = ListOf(AnyOf(OBJECT, DOTTED), min_items=1, single_ok=True)
_STATION = Mapping({'axis': AnyOf(Enum(source='cad.handlers:_STATION_AXES', case_insensitive=True), OBJECT, DOTTED), 'offset': LENGTH}, required=('axis',), extra=False)
_STRUCTURE = Refused('only STEP and IGES carry an assembly structure')
_TARGET = AnyOf(OBJECT, Mapping({'document': STRING, 'object': OBJECT}, required=('object',)))
_TARGETS = AnyOf(OBJECT, ListOf(OBJECT, min_items=2))
_TOOLS = Refused('this operation takes one tool; pass tool (CAD.BOOLEAN.FUSE / DIRECT.COMBINE.MERGE take several)')
_UP_TO_AXIS = Enum(source='direct.handlers:UP_TO_AXES', case_insensitive=True)
_UP_TO_SUB = AnyOf(SUBELEMENT, String('an empty string (the bounding-box centre)', pattern=r'^$'))
_VALUE = AnyOf(LENGTH, ANGLE, AREA, VOLUME, NUMBER, BOOLEAN, String('a category', 255), text="a value in the parameter's dimension: a length, angle, area or volume Quantity, a number (plain or a dimensionless Quantity), true or false, or a category string")
_ZONE = AnyOf(Enum(source='cfd.handlers:ZONE_SHAPES', case_insensitive=True), OBJECT)


SPEC: dict[str, dict[str, Param]] = {
    'CAD.ANALYZE.DRAFT': {
        'min_draft': P(ANGLE, 'A face whose draft is below this (either side of the parting plane) has '
                              'insufficient draft.', default='1 deg'),
        'parting_line': P(BOOLEAN, 'List the edges between top- and bottom-releasing faces.', default='True'),
        'pull_direction': P(AnyOf(Enum(source='cad.datum_analysis:PULL_AXES', case_insensitive=True),
                                  Vector(NUMBER, 3)),
                            'Pull direction: a world axis with optional sign (+Z, -X) or a vector [x, y, z].',
                            default="'Z'"),
        'samples': P(Integer(1, 16), 'Per-side size of the (u, v) grid sampled on each face.', default='4'),
        'target': P(OBJECT, 'Body to analyse.', required=True),
        'target_draft': P(ANGLE, 'A face with draft below this but at least min_draft is marginal.',
                          default='3 deg'),
        'undercuts': P(BOOLEAN, 'Ray-cast each releasing sample along its pull direction to find undercuts.',
                       default='True'),
    },
    'CAD.CHECK.GEOMETRY': {
        'target': P(OBJECT, 'Body whose faces are checked for crossing each other (whole body, every step).', required=True),
    },
    'CAD.ANALYZE.CONTINUITY': {
        'edge_refs': P(AnyOf(DOTTED, Mapping({'object': OBJECT, 'edge': INDEX}, required=('object',)), ListOf(AnyOf(DOTTED, Mapping({'object': OBJECT, 'edge': INDEX}, required=('object',))), min_items=1)),
                   "Edge or edges ('Obj.EdgeN') to measure; a sewn edge compares its two faces, a free edge is paired with the nearest free edge of another face.",
                   default='None'),
        'target': P(AnyOf(OBJECT, ListOf(OBJECT, min_items=1)),
                    'Object name or names whose every edge is measured (whole body).',
                    default='None'),
        'g0_tolerance': P(LENGTH, 'G0 (positional gap) pass threshold.', default='0.01 mm'),
        'g1_tolerance': P(ANGLE, 'G1 (tangent angle) pass threshold.', default='0.5 deg'),
        'g2_absolute_per_mm': P(Number(0, None),
                                'Absolute G2 curvature-difference allowance, in 1/mm.',
                                default='1e-5'),
        'g2_relative': P(Number(0, None),
                         'Relative G2 curvature-difference allowance (fraction).',
                         default='0.01'),
        'max_edges': P(Integer(1, None, quantity_ok=True),
                       'Most edges measured in one run; the rest are listed as unsampled.',
                       default='400'),
        'min_class': P(Enum(source='cad.quality_report:REQUIRED_CLASSES', case_insensitive=True),
                       'Class every measured edge must reach for the report to pass; a sharp design edge needs G0.',
                       default="'G1'"),
        'refine_levels': P(Integer(quantity_ok=True),
                           'Number of station-refinement levels where the metrics still vary.',
                           default='4'),
        'search_tolerance': P(LENGTH,
                              'How far apart two free edges may be and still be paired as one seam.',
                              default='1 mm'),
        'stations': P(Integer(33, None, quantity_ok=True),
                      'Base sampling stations per edge.',
                      default='33'),
        'store': P(Boolean(strict=True),
                   'Write the report to the document so it survives save and reopen.',
                   default='True'),
        'time_budget_s': P(Number(0, None),
                           'Seconds after which the remaining edges are listed as unsampled.',
                           default='120'),
        'validity': P(Boolean(strict=True),
                      'Add the B-Rep validity summary (BRepCheck and the OCCT BOP check, faults located).',
                      default='True'),
        'worst': P(Integer(quantity_ok=True),
                   'How many worst stations to list per criterion.',
                   default='5'),
    },
    'CAD.APPEARANCE.SET': {
        'color': P(AnyOf(STRING, Vector(NUMBER, 3)),
                   "Display colour: '#RRGGBB', or [r, g, b] as 0-1 floats or 0-255 integers.",
                   default='None (colour unchanged)'),
        'objects': P(OBJECTS,
                     'Bodies, folders or components to colour (containers colour every body '
                     'below).',
                     required=True),
        'transparency': P(Integer(0, 100),
                          'Display transparency in percent: of the faces when faces is given, else of '
                          'the whole body (its faces too).',
                          default='None (transparency unchanged)'),
        'edge_color': P(AnyOf(STRING, Vector(NUMBER, 3)),
                        "Edge (silhouette) colour: '#RRGGBB', or [r, g, b] as 0-1 floats or 0-255 integers.",
                        default='None (edge colour unchanged)'),
        'faces': P(ListOf(INDEX, min_items=1),
                   'Face numbers of one body (1 is Face1) that take color and/or transparency; the rest '
                   'keep theirs. Needs color, transparency or material and exactly one body.',
                   default='None (the whole body)'),
        'line_width': P(NUMBER,
                        'Edge line width in pixels, above 0 and at most 10.',
                        default='None (line width unchanged)'),
        'material': P(STRING,
                      "A stock FoamCAD Materials-library name (e.g. 'Steel'): its colour and transparency "
                      'are applied; color and transparency given too win.',
                      default='None'),
        # PLAN-028 A4: a texture laid on the bodies with a box projection, the picture embedded in the document
        'texture': P(STRING,
                     "'None' takes the texture away; a gallery picture drawn by FoamCAD ('Wood', 'Brushed "
                     "metal', 'Concrete', 'Carbon fibre', 'Plastic grain', 'Checker'); or the full path of an "
                     'image file (png, jpg, bmp, tif, webp), copied into the document.',
                     default='None (texture unchanged)'),
        'texture_scale': P(_CAMERA_LENGTH,
                           'Size of one tile of the texture (mm); a new texture takes the Scene preference, else '
                           "half the body's diagonal.",
                           default='None (unchanged)'),
        'texture_rotation': P(QuantityType("angle", bare_ok=True, bare_meaning="degrees"),
                              'Rotation of the texture on the faces (deg).',
                              default='None (unchanged)'),
        'texture_fit': P(Boolean(strict=True),
                         "Texture size from the object: the tile is half the body's diagonal, rounded.",
                         default='False'),
        'default_look': P(Boolean(strict=True),
                          'The look of a new body: default colour, no transparency, no face colours, no texture.',
                          default='False'),
        # PLAN-028 PB (AP03-AP10): the view style of the bodies (shininess and point colour stored like the edge style)
        'shininess': P(Number(0, 1), 'Highlight of the faces, 0 = matte, 1 = small sharp highlights.',
                       default='None (unchanged)'),
        'display_mode': P(STRING, "'Flat Lines', 'Shaded', 'Wireframe' or 'Points'.", default='None (unchanged)'),
        'lighting': P(STRING, "'One side' or 'Two side'.", default='None (unchanged)'),
        'draw_style': P(STRING, "Lines: 'Solid', 'Dashed', 'Dotted' or 'Dashdot'.", default='None (unchanged)'),
        'point_color': P(AnyOf(STRING, Vector(NUMBER, 3)),
                         "Vertex colour: '#RRGGBB', or [r, g, b] as 0-1 floats or 0-255 integers.",
                         default='None (unchanged)'),
        'point_size': P(NUMBER, 'Vertex size in pixels, above 0 and at most 64.', default='None (unchanged)'),
    },
    'CAD.DISPLAY.SET': {
        'objects': P(OBJECTS,
                     'Objects whose view properties are set (a folder or component sets every body below '
                     'it that has the property).',
                     required=True),
        'deviation': P(Number(0, None, exclusive_min=True),
                       'Display tessellation deviation (view property Deviation), in percent of the '
                       "object's size; lower is smoother (e.g. 0.02). FoamCAD accepts 0.001..100.",
                       default='None (unchanged; FoamCAD default 0.5)'),
        'angular_deflection': P(ANGLE,
                                'Display tessellation angular deflection (view property AngularDeflection); '
                                'lower is smoother (e.g. 5 deg). FoamCAD accepts 1..180 deg.',
                                default='None (unchanged; FoamCAD default 28.5 deg)'),
        'display_mode': P(STRING,
                          "View property DisplayMode, one of the object's modes (bodies: 'Flat Lines', "
                          "'Shaded', 'Wireframe', 'Points').",
                          default='None (unchanged)'),
        'point_size': P(Number(0, None, exclusive_min=True),
                        'Vertex point size in pixels (view property PointSize).',
                        default='None (unchanged)'),
        'properties': P(MAPPING,
                        '{ViewPropertyName: value} for any other editable number, angle, length, true/false '
                        'or choice view property (DrawStyle, Lighting, BoundingBox, Selectable, ...). '
                        'Visibility is CAD.VISIBILITY.SET; Transparency, colours and LineWidth are '
                        'CAD.APPEARANCE.SET.',
                        default='None'),
    },
    'CAD.CAMERA.SET': {
        'name': P(NAME, 'Name of the stored camera (created, or updated field by field).', default="'Camera'"),
        'from': P(NAME, 'Start from this stored camera; only the fields given change.', default='None'),
        'eye': P(Vector(_CAMERA_POINT, 3), 'Camera position [x, y, z]: length Quantities or plain numbers in world '
                 'mm.', default='required unless from is given'),
        'target': P(Vector(_CAMERA_POINT, 3), 'Point looked at [x, y, z]: length Quantities or plain numbers in '
                    'world mm.', default='required unless from is given'),
        'up': P(Vector(NUMBER, 3), 'Up direction in the world (not parallel to the view).',
                default='[0, 0, 1]; [0, 1, 0] when the view looks along Z'),
        'projection': P(Enum(source='cad.camera:PROJECTIONS', case_insensitive=True),
                        'Projection.', default="'perspective'"),
        # BUG-2300: fov and the lengths take a Quantity, or a plain number (int or float) in degrees / mm.
        'fov': P(_CAMERA_ANGLE,
                 'Vertical field of view (perspective), 0.1..170 deg; not with focal_length. A plain number is '
                 'degrees.', default='45 deg'),
        'focal_length': P(_CAMERA_LENGTH,
                          'Focal length on a sensor_height-tall sensor; not with fov. A plain number is mm.',
                          default='None'),
        'sensor_height': P(_CAMERA_LENGTH,
                           'Sensor height that focal_length refers to. A plain number is mm.', default='24 mm'),
        'ortho_height': P(_CAMERA_LENGTH,
                          'Orthographic view height; not with scale. A plain number is mm.', default='100 mm'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Model-to-pixel scale: image pixels per model mm at the target (orthographic: everywhere); '
                   'not with ortho_height.', default='None'),
        'width': P(Integer(1, 16384), 'Image width, pixels.', default='1280'),
        'height': P(Integer(1, 16384), 'Image height, pixels.', default='960'),
        'fit': P(AnyOf(BOOLEAN, ListOf(OBJECT, min_items=1)),
                 'Move/zoom along the stored direction so the visible objects (or the listed ones) fill the image.',
                 default='False'),
        'photo': P(AnyOf(MAPPING, BOOLEAN),
                   '{file, opacity?}: reference photo this camera matches (overlay opacity 0..1, default 0.5); '
                   'false removes it.', default='None (unchanged)'),
        # BUG-2779 / BUG-2855: a named view (Save View, view_named) is a camera with its display state.
        'view': P(AnyOf(MAPPING, BOOLEAN),
                  "{style?, hidden?, shown?}: the named view's draw style (a Std_DrawStyle mode) and the objects "
                  'hidden / shown with it, restored when the view is applied; false removes it.',
                  default='None (unchanged)'),
        'rename_from': P(NAME, 'Rename this stored camera to name (the record moves; other fields given change '
                         'too).', default='None'),
    },
    'CAD.CAMERA.GET': {
        'name': P(NAME, 'Stored camera to read.', default='None (every stored camera)'),
    },
    'CAD.CAMERA.DELETE': {
        'name': P(NAME, 'Stored camera to delete.', required=True),
    },
    'CAD.CAMERA.SOLVE': {
        'name': P(NAME, 'Name the solved camera is stored under.', default="'Photo camera'"),
        'points': P(ListOf(Vector(NUMBER, 3), min_items=4), 'World points, mm (not collinear; 6 non-coplanar '
                    'when fov is not given).', required=True),
        'pixels': P(ListOf(Vector(NUMBER, 2), min_items=4),
                    'The same points picked in the photo, pixels from the top-left, one per point.',
                    required=True),
        'photo': P(AnyOf(PATH, MAPPING), 'The photo, a path or {file, opacity?}; its size is read from the file.',
                   default='None (give width and height)'),
        'width': P(Integer(1, 16384), 'Photo width, pixels.', default='from photo'),
        'height': P(Integer(1, 16384), 'Photo height, pixels.', default='from photo'),
        'fov': P(_CAMERA_ANGLE,
                 'Known vertical field of view, 0.1..170 deg (4 points suffice); omit to solve it. A plain '
                 'number is degrees.', default='None (solved)'),
        'sensor_height': P(_CAMERA_LENGTH, 'Sensor height. A plain number is mm.', default='24 mm'),
        'tolerance': P(Number(0, None, exclusive_min=True),
                       'Refuse the camera when the RMS reprojection error exceeds this many pixels.',
                       default='3'),
    },
    'CAD.CAMERA.RENDER': {
        'path': P(PATH, 'Absolute .png file to write.', required=True),
        'camera': P(AnyOf(NAME, MAPPING), 'A stored camera name or an inline camera object {eye, target, ...}.',
                    default="'Camera' if stored"),
        'objects': P(OBJECTS, 'Objects to draw.', default='None (every visible object with faces)'),
        'width': P(Integer(1, 16384), 'Image width, pixels (overrides the camera).', default='camera'),
        'height': P(Integer(1, 16384), 'Image height, pixels (overrides the camera).', default='camera'),
        'fit': P(BOOLEAN, 'Frame the drawn objects first.', default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Model-to-pixel scale, image pixels per mm at the target (overrides the camera).',
                   default='None'),
        'scale_bar': P(AnyOf(BOOLEAN, _CAMERA_LENGTH),
                       'Draw a scale bar: true for an automatic length, or its length (a plain number is mm).',
                       default='False'),
        'tolerance': P(_CAMERA_LENGTH, 'Tessellation deviation. A plain number is mm.',
                       default='diagonal / 2000'),
    },
    'CAD.ASSEMBLY.CONFIG.APPLY': {
        'assembly': P(OBJECT,
                      'Assembly (Assembly::AssemblyObject) the configuration belongs to.',
                      required=True),
        'name': P(NAME,
                  'Name of a stored configuration to apply.',
                  default='None (restore the assembled pose)'),
    },
    'CAD.ASSEMBLY.CONFIG.DELETE': {
        'assembly': P(OBJECT,
                      'Assembly (Assembly::AssemblyObject) the configuration belongs to.',
                      required=True),
        'name': P(NAME, 'Name of the stored configuration to delete.', required=True),
    },
    'CAD.ASSEMBLY.CONFIG.LIST': {
        'assembly': P(OBJECT,
                      'Assembly (Assembly::AssemblyObject) the configuration belongs to.',
                      required=True),
    },
    'CAD.ASSEMBLY.CONFIG.SAVE': {
        'assembly': P(OBJECT,
                      'Assembly (Assembly::AssemblyObject) the configuration belongs to.',
                      required=True),
        'description': P(TEXT, 'Free-text description stored with the configuration.', default="''"),
        'metadata': P(MAPPING,
                      'Free JSON object stored with the configuration and returned by list and '
                      'apply.',
                      default='{}'),
        'name': P(NAME, 'Name of the configuration to store.', required=True),
        'overwrite': P(BOOLEAN, 'Replace an existing configuration of the same name.', default='False'),
        'placements': P(BOOLEAN,
                        'Also store the current placements of every movable member.',
                        default='False'),
        'states': P(ListOf(Enum(source='cad.assembly_configs:STATE_KINDS')),
                    "Extra per-part states to record: 'joints' (which joints are suppressed) and "
                    "'appearance' (stored colour and transparency).", default='[]'),
        'visible': P(OBJECTS,
                     'Members of the assembly to record as shown (their containers are shown too);'
                     ' the rest are recorded hidden.',
                     default='None (current visibility of every member)'),
    },
    'CAD.ASSEMBLY.COPY.INDEPENDENT': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'name': P(NAME, 'Name and label of the new occurrence (single occurrence only; a taken name is refused). '
                        "The copied definition is labelled '<source label> independent'.",
                  default="'<occurrence>Independent', labelled '<occurrence label> independent'"),
        'target': P(_TARGET, 'Occurrence (link) to independently copy (cloned definition).'),
        'targets': P(ListOf(QUALIFIED_OBJECT),
                     'Occurrences (links) to independently copy (cloned definition).'),
    },
    'CAD.ASSEMBLY.CREATE': {
        'assembly': P(OBJECT,
                      'Parent assembly to nest the new assembly in (alias of parent).',
                      default='None (root assembly)'),
        'name': P(NAME, 'Name of the new Assembly object.', default="'Assembly'"),
        'parent': P(OBJECT,
                    'Parent assembly to nest the new assembly in.',
                    default='None (root assembly)'),
    },
    'CAD.ASSEMBLY.DELETE.OCCURRENCE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'target': P(OBJECT,
                    'Link occurrence (direct child of assembly, nothing else built on it) to delete; its '
                    'groundings and joints go with it.',
                    required=True),
    },
    'CAD.ASSEMBLY.DOF': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
    },
    'CAD.ASSEMBLY.DRAG': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'axis': P(AnyOf(STRING, Vector(NUMBER, 3)), 'Rotation axis: X, Y, Z (signed) or a vector, through the occurrence origin.', default="'Z'"),
        'collision': P(BOOLEAN, 'Report the parts the dragged occurrence penetrates.', default='True'),
        'commit': P(BOOLEAN, 'Keep the solved pose; without it the document is left as it was (preview).', default='False'),
        'rotation': P(ANGLE, 'Rotation of the occurrence about axis.'),
        'stop_at_collision': P(BOOLEAN, 'Stop at the last collision-free pose along the move.', default='False'),
        'target': P(OBJECT, 'Occurrence (link) to drag.', required=True),
        'translation': P(Vector(LENGTH, 3), 'Translation [x, y, z] of the occurrence in assembly coordinates.'),
    },
    'CAD.ASSEMBLY.DUPLICATE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'target': P(_TARGET, 'Occurrence (link) to duplicate (sharing the definition).'),
        'targets': P(ListOf(QUALIFIED_OBJECT),
                     'Occurrences (links) to duplicate (sharing the definition).'),
        'with_joints': P(BOOLEAN, 'Copy with mates: rebuild each joint of the original on its copy '
                         '(grounding is not copied).', default='False'),
        'joint_references': P(MAPPING, 'With with_joints: original joint name -> new reference '
                              '(object.subelement) for the side not on the copy; unnamed joints keep '
                              'their reference.', default='{}'),
    },
    'CAD.ASSEMBLY.EXPLODE': {
        'apply': P(BOOLEAN, 'Apply the exploded state right after storing it.', default='False'),
        'assembly': P(OBJECT,
                      'Assembly (Assembly::AssemblyObject) the configuration belongs to.',
                      required=True),
        'center': P(Vector(LENGTH, 3),
                    'Centre [x, y, z] in the assembly frame that factor explodes members away '
                    'from.',
                    default="None (bounding-box centre of the moved members' centres)"),
        'description': P(TEXT,
                         'Description stored with the exploded configuration.',
                         default="'Exploded presentation state'"),
        'factor': P(Number(0, None),
                    "Radial explode factor: each member moves by factor times its centre's offset "
                    'from center.',
                    default='0 (no radial explode)'),
        'metadata': P(MAPPING,
                      'Free JSON object stored with the exploded configuration.',
                      default='{}'),
        'moves': P(ListOf(Mapping({'objects': OBJECTS, 'object': OBJECTS, 'offset': Vector(LENGTH, 3)}, required=('offset',))),
                   'Explicit moves: each {objects (or object), offset [dx, dy, dz]} translates '
                   'those members in the assembly frame.',
                   default='None'),
        'name': P(NAME, 'Name of the configuration that stores the exploded state.', required=True),
        'objects': P(OBJECTS,
                     'Members exploded radially by factor.',
                     default='None (every movable member)'),
        'overwrite': P(BOOLEAN, 'Replace an existing configuration of the same name.', default='False'),
    },
    'CAD.ASSEMBLY.EXPORT': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'overwrite': P(BOOLEAN, 'Replace existing STEP/manifest/BOM files.', default='False'),
        'path': P(PATH,
                  'STEP file to write (.step/.stp); the .assembly.json manifest and .bom.csv go '
                  'beside it.',
                  required=True),
    },
    'CAD.ASSEMBLY.FLEXIBLE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'flexible': P(BOOLEAN, 'True lets the parts of the sub-assembly move on their own joints; false makes it one rigid body.', default='True'),
        'target': P(OBJECT, 'Sub-assembly occurrence (Assembly::AssemblyLink); give this or targets.'),
        'targets': P(OBJECTS, 'Several sub-assembly occurrences to switch in one step (instead of target).'),
    },
    'CAD.ASSEMBLY.GROUND': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'target': P(OBJECT,
                    'Direct component of assembly to fix with a native GroundedJoint.',
                    required=True),
        'mode': P(Enum(source='cad.assembly_operations:GROUND_MODES'),
                  "'fix' grounds the component, 'float' removes its GroundedJoint, 'toggle' flips "
                  "the current state.", default="'fix'"),
    },
    'CAD.ASSEMBLY.LARGE_MODE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'enabled': P(BOOLEAN,
                     'True applies lightweight to every occurrence when the count exceeds threshold; '
                     'False gives back only what large mode applied.',
                     default='True'),
        'threshold': P(COUNT,
                       'Occurrence count above which large mode applies lightweight and posts its notice.',
                       default='500'),
    },
    'CAD.ASSEMBLY.LIGHTWEIGHT': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'enabled': P(BOOLEAN,
                     'True shows the occurrences as bounding boxes; False restores their exact shape.',
                     default='True'),
        'targets': P(OBJECTS, 'Occurrences (App::Link) of the assembly to switch.', required=True),
    },
    'CAD.ASSEMBLY.SUPPRESS.COMPONENT': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'suppressed': P(BOOLEAN,
                        'True hides the occurrences and takes their joints out of the solve; False '
                        'brings them back.',
                        default='True'),
        'targets': P(OBJECTS, 'Occurrences (App::Link) of the assembly to suppress or restore.',
                     required=True),
    },
    'CAD.ASSEMBLY.INSERT': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'name': P(NAME,
                  'Name of the created link when inserting a single source.',
                  default="source name + 'Link'"),
        'position': P(Vector(LENGTH, 3),
                      'Placement of the new link(s) [x, y, z] (lengths) in the destination '
                      "assembly's local coordinates.",
                      default='None (link placement left at default)'),
        'configuration': P(STRING, 'Pin this named configuration of the part on the inserted occurrence(s) (BUG-1042).',
                           default="'' (the part's own state)"),
        'mate_references': P(BOOLEAN, 'Mate each inserted occurrence to an existing one that carries mate references '
                             'of the same names (CAD.ASSEMBLY.MATEREF.SET), BUG-1052 / BUG-1042 mate-on-drop.',
                             default='False'),
        'fix_first': P(BOOLEAN, 'When the top-level assembly holds no component yet, fix (ground) the first inserted '
                       'one in the same undo step (PLAN-021 A5-04; OD-10: on by default, as the Insert picker '
                       'opens; pass false to place it free).',
                       default='True'),
        'hide_source': P(BOOLEAN, 'Hide a source of the same document that no assembly holds once it is linked: its '
                         'occurrence takes its place on screen (BUG-4708).',
                         default='True'),
        'rigid': P(BOOLEAN,
                   'Rigid flag of an inserted sub-assembly link.',
                   default='None (native default)'),
        'source': P(OBJECT, 'Part or assembly to insert a link to.'),
        'source_document': P(STRING,
                             'Name of the open document holding source.',
                             default='None (bound document)'),
        'sources': P(ListOf(AnyOf(OBJECT, Mapping({'object': OBJECT, 'document': STRING, 'name': NEW_NAME}, required=('object',))), min_items=1),
                     'Several parts/assemblies to link, each a name or {object, document, name}.'),
    },
    'CAD.ASSEMBLY.JOINT.CREATE': {
        'angle': P(ANGLE,
                   'Angle between the parts of an Angle joint.',
                   default='None (native default)'),
        'angle_max': P(ANGLE,
                       'Upper rotation limit; None clears the limit.',
                       default='None (limit unchanged/off)'),
        'angle_min': P(ANGLE,
                       'Lower rotation limit; None clears the limit.',
                       default='None (limit unchanged/off)'),
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'distance': P(LENGTH,
                      'Distance of a Distance joint, or the native Distance (radius/pitch) of '
                      'RackPinion/Screw/Gears/Belt.'),
        'distance2': P(LENGTH, 'Second radius (native Distance2) of a Gears or Belt joint.'),
        'flip': P(BOOLEAN, 'Flip one part of the joint (native flipOnePart).', default='False'),
        'joint_type': P(_JOINT_TYPE, 'Native joint type to create.', required=True),
        'keep_position': P(BOOLEAN,
                           'Lock the parts where they stand instead of snapping the connectors '
                           'together.',
                           default='False'),
        'length_max': P(LENGTH,
                        'Upper translation limit; None clears the limit.',
                        default='None (limit unchanged/off)'),
        'length_min': P(LENGTH,
                        'Lower translation limit; None clears the limit.',
                        default='None (limit unchanged/off)'),
        'name': P(NAME, 'Name and label of the new joint.', default="'Joint'"),
        'offset': P(LENGTH, 'Offset along the joint axis (Offset2 z) applied to the moving part.'),
        'reference1': P(_REFERENCE1,
                        'First connector (the base side): component and optional face/edge/vertex.',
                        required=True),
        'reference2': P(_REFERENCE1,
                        'Second connector (the moving side): component and optional '
                        'face/edge/vertex.',
                        required=True),
        'rotation': P(ANGLE, 'Rotation about the joint axis (Offset2 yaw) applied to the moving part.'),
    },
    'CAD.ASSEMBLY.JOINT.EDIT': {
        'angle': P(ANGLE, 'Angle between the parts of an Angle joint.', default='None (unchanged)'),
        'angle_max': P(ANGLE,
                       'Upper rotation limit; None clears the limit.',
                       default='None (limit unchanged/off)'),
        'angle_min': P(ANGLE,
                       'Lower rotation limit; None clears the limit.',
                       default='None (limit unchanged/off)'),
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'distance': P(LENGTH,
                      'Distance of a Distance joint, or the native Distance (radius/pitch) of '
                      'RackPinion/Screw/Gears/Belt.'),
        'distance2': P(LENGTH, 'Second radius (native Distance2) of a Gears or Belt joint.'),
        'flip': P(BOOLEAN, 'Flip one part of the joint (native flipOnePart).', default='False'),
        'joint': P(OBJECT, 'Existing native joint of the assembly to edit (or give joints).',
                   default='None (use joints)'),
        'joint_type': P(_JOINT_TYPE, 'New native joint type.', default='None (type unchanged)'),
        'joints': P(OBJECTS, 'Several joints of the assembly to edit with the same values and/or '
                    'suppression (multi-edit; no references or type).', default='None'),
        'suppressed': P(BOOLEAN, 'Suppress (true) or re-enable (false) the joint: it stays in the '
                        'tree but is left out of the solve.', default='None (unchanged)'),
        'length_max': P(LENGTH,
                        'Upper translation limit; None clears the limit.',
                        default='None (limit unchanged/off)'),
        'length_min': P(LENGTH,
                        'Lower translation limit; None clears the limit.',
                        default='None (limit unchanged/off)'),
        'offset': P(LENGTH, 'Offset along the joint axis (Offset2 z) applied to the moving part.'),
        'reference1': P(_REFERENCE1,
                        'Replacement first connector.',
                        default='None (connectors unchanged)'),
        'reference2': P(_REFERENCE1,
                        'Replacement second connector.',
                        default='None (connectors unchanged)'),
        'rotation': P(ANGLE, 'Rotation about the joint axis (Offset2 yaw) applied to the moving part.'),
    },
    'CAD.ASSEMBLY.JOINT.QUERY': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
    },
    'CAD.ASSEMBLY.JOINT.REMOVE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'joint': P(OBJECT, 'Native joint of the assembly to delete.', required=True),
    },
    'CAD.ASSEMBLY.JOINT.REPAIR': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'joint': P(OBJECT, 'Native joint whose connectors are re-resolved.', required=True),
        'reference1': P(_REFERENCE1,
                        'Explicit replacement for connector 1.',
                        default='None (re-resolve the recorded connector identity)'),
        'reference2': P(_REFERENCE1,
                        'Explicit replacement for connector 2.',
                        default='None (re-resolve the recorded connector identity)'),
    },
    'CAD.ASSEMBLY.MASS': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'density': P(AnyOf(NUMBER, STRING, Tagged("quantity", ("Quantity",), "a density Quantity (e.g. 7.85 g/cm3)")), 'Default density for parts with no material (number in kg/m3, text such as "7.85 g/cm3" or a Quantity).', default='None (such parts are listed unweighted)'),
        'densities': P(MAPPING, 'Per-part density overrides keyed by occurrence name, label, part name or material name.', default='{}'),
    },
    'CAD.ASSEMBLY.MATE.CREATE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'angle': P(ANGLE, 'Angle of an Angle mate (between the face normals / axes).', default='None'),
        'angle_max': P(ANGLE, 'Upper rotation limit (Concentric, Hinge); None clears it.', default='None (off)'),
        'angle_min': P(ANGLE, 'Lower rotation limit (Concentric, Hinge); None clears it.', default='None (off)'),
        'distance': P(LENGTH, 'Distance of a Distance mate, or the clearance of a Width/Symmetric mate.', default='0 mm'),
        'flip': P(BOOLEAN, 'Flip one part (face-to-face vs aligned, opposite axis direction).', default='False'),
        'keep_position': P(BOOLEAN, 'Lock the parts where they stand instead of snapping them together.', default='False'),
        'length_max': P(LENGTH, 'Upper travel limit (Concentric, Slider); None clears it.', default='None (off)'),
        'length_min': P(LENGTH, 'Lower travel limit (Concentric, Slider); None clears it.', default='None (off)'),
        'mate_type': P(_MATE_TYPE, "Mate type; 'Auto' infers it from the two references.", default="'Auto'"),
        'name': P(NAME, 'Name and label of the new mate (joint).', default='the mate type'),
        'reference1': P(_REFERENCE1, 'First reference: component and optional face/edge/vertex.', required=True),
        'reference2': P(_REFERENCE1, 'Second reference.', required=True),
        'reference3': P(_REFERENCE1, 'Third reference (Symmetric: the mirror plane; Width: first slot wall; Angle range: hinge axis on the first part).'),
        'reference4': P(_REFERENCE1, 'Fourth reference (Width: second slot wall; Angle range: hinge axis on the second part).'),
    },
    'CAD.ASSEMBLY.MATE.INFER': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'reference1': P(_REFERENCE1, 'First reference: component and optional face/edge/vertex.', required=True),
        'reference2': P(_REFERENCE1, 'Second reference.', required=True),
    },
    'CAD.ASSEMBLY.INTERFERENCE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'exclude': P(OBJECTS, 'Occurrence or sub-assembly names left out of the check.', default='None'),
        'hole_alignment': P(BOOLEAN, 'Also report hole/pin axis alignment between components.', default='False'),
        'hole_tolerance': P(LENGTH, 'Axis offset still counted as aligned.', default='0.01 mm'),
        'ignore_pairs': P(ListOf(ListOf(STRING, min_items=2)), 'Pairs [a, b] of occurrence or sub-assembly names not compared with each other.', default='None'),
        'min_volume': P(VOLUME, 'Smallest common volume reported as an interference.', default='None'),
        'subassemblies': P(Enum(source='cad.assembly_tools:SUBASSEMBLY_MODES'), "'flat' compares every part with every part; 'as_components' skips parts of the same sub-assembly.", default="'flat'"),
        'tolerance': P(LENGTH, 'Penetration depth below which a touch is not an interference.', default='policy default'),
    },
    'CAD.ASSEMBLY.PATTERN': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'angle': P(ANGLE, 'Total angle a circular pattern spans.', default='360 deg'),
        'axis': P(AnyOf(STRING, Vector(NUMBER, 3)), 'Circular pattern axis: X, Y, Z (signed) or a vector.', default="'Z'"),
        'center': P(Vector(LENGTH, 3), 'Point the circular pattern turns about.', default='origin'),
        'count': P(INTEGER, 'Instances including the original (linear/circular); OD-10: as the card opens.', default='3 (linear), 4 (circular)'),
        'count2': P(INTEGER, 'Instances along the second linear direction.', default='1'),
        'direction': P(AnyOf(STRING, Vector(NUMBER, 3)), 'Linear direction: X, Y, Z (signed) or a vector.', default="'X'"),
        'direction2': P(AnyOf(STRING, Vector(NUMBER, 3)), 'Second linear direction (grid).', default='None'),
        'kind': P(Enum(source='cad.assembly_tools:PATTERN_KINDS'), 'Pattern kind.', required=True),
        'offset': P(LENGTH, 'Mirror plane offset along its normal.', default='0 mm'),
        'plane': P(STRING, "Mirror plane: XY, YZ, XZ or a planar face 'Occurrence.FaceN'.", default="'YZ'"),
        'spacing': P(LENGTH, 'Linear spacing between instances (OD-10: as the card opens).', default='20 mm'),
        'spacing2': P(LENGTH, 'Spacing along the second direction.'),
        'target': P(OBJECT, 'Occurrence (link) to pattern.'),
        'targets': P(OBJECTS, 'Occurrences (links) to pattern.'),
    },
    'CAD.ASSEMBLY.REPLACE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'source': P(OBJECT, 'Part or assembly that replaces the target definition.', required=True),
        'source_document': P(STRING, 'Open document holding source.', default='None (bound document)'),
        'target': P(OBJECT, 'Occurrence (link) whose definition is replaced.', required=True),
        'tolerance': P(LENGTH, 'Position tolerance when matching faces/edges on the new part.', default='0.01 mm'),
        'unmapped': P(Enum(source='cad.assembly_tools:UNMAPPED_ACTIONS'), 'What to do with joints whose reference has no match: suspend, remove or refuse the replacement.', default="'suspend'"),
    },
    'CAD.ASSEMBLY.OCCURRENCE.CONFIGURE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'configuration': P(STRING, "Configuration of the part to show on the occurrence(s); '' returns them to the part's own state.", required=True),
        'refresh': P(BOOLEAN, 'Re-evaluate the configuration from the part now (Update from part).', default='False'),
        'target': P(OBJECT, 'Occurrence (link) that pins the configuration.'),
        'targets': P(OBJECTS, 'Occurrences (links) that pin the configuration.'),
        'unmapped': P(Enum(source='cad.assembly_tools:UNMAPPED_ACTIONS'), 'What to do with joints whose reference has no match on the configured part: suspend, remove or refuse.', default="'suspend'"),
    },
    'CAD.ASSEMBLY.BOM': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'mode': P(Enum(source='cad.assembly_tools:BOM_MODES'), "'flat' totals by definition; 'indented' shows the structure.", default="'indented'"),
        'overwrite': P(BOOLEAN, 'Replace an existing CSV file.', default='False'),
        'path': P(PATH, 'Write the table to this .csv file.', default='None (report only)'),
    },
    'CAD.ASSEMBLY.EXPLODE.LINES': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'clear': P(BOOLEAN, 'Remove the lines of this configuration instead of drawing them.', default='False'),
        'name': P(NAME, 'Exploded configuration whose trails are drawn.', required=True),
    },
    'CAD.ASSEMBLY.EXPLODE.STEP': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'name': P(NAME, 'Exploded configuration to show.', required=True),
        'progress': P(Number(0, 1), 'Fraction of the whole sequence (0 assembled, 1 fully exploded).', default='1'),
        'step': P(INTEGER, 'Whole steps completed (0 assembled); alternative to progress.', default='None'),
    },
    'CAD.ASSEMBLY.MOTION.CREATE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'end': P(NUMBER, 'End time in seconds.', default='1'),
        'formula': P(STRING, "Driver as a function of 'time' (angular: radians, linear: mm).",
                     default="'(90*time)*pi/180' (angular, 90 deg/s) or '90*time' (linear)"),
        'frame': P(INTEGER, 'With run: frame left displayed afterwards (0 is the pre-simulation pose).',
                   default='0'),
        'joint': P(OBJECT, 'Revolute, Slider or Cylindrical joint that is driven.', required=True),
        'motion_type': P(Enum(source='cad.assembly_tools:MOTION_TYPES'), 'Angular drives a rotation, Linear a translation.', default="'Angular'"),
        'name': P(NAME, 'Name of the motion object.', default="'Motion'"),
        'run': P(BOOLEAN, 'Also solve every frame as CAD.ASSEMBLY.MOTION.RUN does, in the same undo step.',
                 default='False'),
        'start': P(NUMBER, 'Start time in seconds.', default='0'),
        'step': P(NUMBER, 'Output time step in seconds.', default='0.1'),
    },
    'CAD.ASSEMBLY.MOTION.RUN': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'frame': P(INTEGER, 'Frame left displayed afterwards (0 is the pre-simulation pose).', default='0'),
    },
    'CAD.ASSEMBLY.PLACE': {
        'anchor': P(Vector(LENGTH, 3),
                    "Point in the target's local frame that is placed at `position` and that "
                    'rotations turn about.',
                    default='local origin [0, 0, 0]'),
        'axis': P(PLACE_AXIS,
                  "Rotation axis for `rotation`, in the chosen frame: X/Y/Z, three numbers, or 'x,"
                  " y, z' text.",
                  default="'Z'"),
        'frame': P(_FRAME,
                   'Frame in which `position` and the rotation axis are expressed.',
                   default="'Local'"),
        'position': P(Vector(LENGTH, 3),
                      'Target coordinates of the anchor in the chosen frame, in length units.',
                      default='None (the anchor keeps its current location in the frame)'),
        'reference': P(OBJECT,
                       "Object whose world placement is the frame when frame='Reference'.",
                       default='None'),
        'relative_rotation': P(BOOLEAN,
                               'If true, `rotation` turns the current orientation about the anchor'
                               ' instead of setting an absolute orientation.',
                               default='False'),
        'rotation': P(ANGLE,
                      'Rotation angle about `axis` (absolute in the frame, or relative to the '
                      'current orientation).',
                      default='None (orientation unchanged)'),
        'target': P(OBJECT, 'The component (document object) to place.', required=True),
    },
    'CAD.ASSEMBLY.RENAME': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'label': P(NAME,
                   'New display label (Name is kept); must be non-empty after strip and unused.',
                   required=True),
        'target': P(OBJECT,
                    'Occurrence, sub-assembly or joint of the assembly to relabel.',
                    required=True),
    },
    'CAD.ASSEMBLY.REPARENT': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
        'destination': P(OBJECT, 'Assembly to move the occurrence into.', required=True),
        'preserve_world': P(BOOLEAN,
                            "Keep the occurrence's world placement when moving it.",
                            default='True'),
        'target': P(OBJECT,
                    'Occurrence or sub-assembly (direct child of assembly) to move.',
                    required=True),
    },
    'CAD.ASSEMBLY.SOLVE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject the operation acts on.', required=True),
    },
    'CAD.BATCH': {
        'steps': P(ListOf(MAPPING),
                   'Child operations run as one command: each {id, operation, params} or a workflow'
                   ' recipe step {step_id, command_id, schema_version, params} (BUG-3536).',
                   required=True),
    },
    'CAD.BODY.MERGE': {
        'base': P(OBJECT,
                  'Existing Body (or Body feature / top-level Part solid, adopted into a new Body)'
                  ' that receives the merge result.',
                  required=True),
        'body': P(OBJECT,
                  'Name of an existing PartDesign Body to put the Boolean in, overriding the Body '
                  'inferred from base.',
                  default='None (Body of base, or a new Body adopting base)'),
        'name': P(NAME, 'Name of the created PartDesign::Boolean feature.', default="'Merge'"),
        'tool': P(OBJECT, 'Single Body/solid to merge into base when tools is not given.'),
        'tools': P(OBJECTS,
                   "Bodies, Body features or top-level Part solids to merge into base's Body."),
        'type': P(Enum(source='cad.partdesign:_MERGE_TYPES', case_insensitive=True),
                  'Boolean kind of the PartDesign::Boolean (fuse, cut or common).',
                  default="'fuse'"),
    },
    'CAD.BOOLEAN.COMMON': {
        'base': P(OBJECT,
                  'First operand of the boolean (the body kept, cut from, or fused into).',
                  required=True),
        'merge_gap': P(LENGTH,
                       'OCCT fuzzy value in mm: faces closer than this gap are fused so no sliver '
                       'is left; 0 runs the plain Part boolean.',
                       default='0 mm (plain Part boolean)'),
        'name': P(NAME, 'Name of the created boolean feature.', default="'Common'"),
        'refine': P(BOOLEAN,
                    'Whether the boolean result is refined (coplanar faces merged).',
                    default="False on the merge_gap path; otherwise the Part feature's own Refine default"),
        'regions': P(ListOf(STRING, min_items=1),
                     "Regions of the two overlapping solids to keep: any of 'overlap', 'first_only', "
                     "'second_only' (one boolean feature each).",
                     default="None (the overlap)"),
        'tool': P(OBJECT, 'Second operand of the boolean.', required=True),
        'tools': P(_TOOLS,
                   'Not accepted by CAD.BOOLEAN.COMMON: this operation takes one tool; pass tool '
                   '(CAD.BOOLEAN.FUSE / DIRECT.COMBINE.MERGE take several).'),
    },
    'CAD.BOOLEAN.CUT': {
        'base': P(OBJECT,
                  'First operand of the boolean (the body kept, cut from, or fused into).',
                  required=True),
        'merge_gap': P(LENGTH,
                       'OCCT fuzzy value in mm: faces closer than this gap are fused so no sliver '
                       'is left; 0 runs the plain Part boolean.',
                       default='0 mm (plain Part boolean)'),
        'name': P(NAME, 'Name of the created boolean feature.', default="'Cut'"),
        'refine': P(BOOLEAN,
                    'Whether the boolean result is refined (coplanar faces merged).',
                    default="False on the merge_gap path; otherwise the Part feature's own Refine default"),
        'regions': P(_INTERSECT_REGIONS,
                  'Not accepted by CAD.BOOLEAN.CUT: region picks (overlap, first_only, second_only) are an Intersect option of CAD.BOOLEAN.COMMON and DIRECT.COMBINE.INTERSECT.'),
        'tool': P(OBJECT, 'Second operand of the boolean.', required=True),
        'tools': P(_TOOLS,
                   'Not accepted by CAD.BOOLEAN.CUT: this operation takes one tool; pass tool '
                   '(CAD.BOOLEAN.FUSE / DIRECT.COMBINE.MERGE take several).'),
    },
    'CAD.BOOLEAN.FUSE': {
        'base': P(OBJECT,
                  'First operand of the boolean (the body kept, cut from, or fused into).',
                  required=True),
        'merge_gap': P(LENGTH,
                       'OCCT fuzzy value in mm: faces closer than this gap are fused so no sliver '
                       'is left; 0 runs the plain Part boolean.',
                       default='0 mm (plain Part boolean)'),
        'name': P(NAME, 'Name of the created boolean feature.', default="'Fusion'"),
        'refine': P(BOOLEAN,
                    'Whether the boolean result is refined (coplanar faces merged).',
                    default="False on the merge_gap path; otherwise the Part feature's own Refine default"),
        'regions': P(_INTERSECT_REGIONS,
                  'Not accepted by CAD.BOOLEAN.FUSE: region picks (overlap, first_only, second_only) are an Intersect option of CAD.BOOLEAN.COMMON and DIRECT.COMBINE.INTERSECT.'),
        'tool': P(OBJECT, 'Second operand of the boolean.'),
        'tools': P(ListOf(OBJECT), 'Tool bodies fused with base in one Part::MultiFuse.'),
    },
    'CAD.CHAMFER': {
        'angle': P(ANGLE, 'Chamfer angle in degrees for mode=distance_angle.'),
        'base': P(OBJECT, 'Solid whose edges are chamfered.', required=True),
        'body': P(OBJECT,
                  'Existing PartDesign Body to host the distance-angle chamfer.',
                  default='None (Body of base, or a new Body adopting base)'),
        'distance': P(LENGTH,
                      'Chamfer distance in mm (both sides in equal mode, first side otherwise).',
                      required=True),
        'distance2': P(LENGTH, 'Second chamfer distance in mm for mode=two_distances; the second corner edge for mode=vertex.'),
        'distance3': P(LENGTH, 'Third corner-edge distance in mm for mode=vertex (unequal corner); the last distance repeats.'),
        'edges': P(INDICES,
                   '1-based edge indices of base to chamfer.',
                   default='None (refused unless edges or faces is given; pass every edge index to take them all)'),
        'faces': P(INDICES,
                   '1-based face indices whose bounding non-seam edges are chamfered.',
                   default='None'),
        'flip': P(BOOLEAN, 'Swap which face takes distance in distance_angle mode.', default='False'),
        'mode': P(Enum(source='cad.handlers:_CHAMFER_MODES', case_insensitive=True),
                  'Chamfer kind: equal distance, two distances, distance and angle, vertex (cut the corners in '
                  'vertices) or offset_face (distance is how far the adjacent faces are offset inward).',
                  default="'equal'"),
        'name': P(NAME, 'Name of the created chamfer feature.', default="'Chamfer' ('VertexChamfer' for mode=vertex)"),
        'select': _EDGE_SELECT,
        'vertices': P(INDICES, '1-based vertex indices of base whose corners are cut (mode=vertex).', default='None'),
    },
    'CAD.CLEARANCE': {
        'targets': P(_TARGETS,
                     'Objects whose pairwise exact closest distance (mm) is reported.',
                     required=True),
    },
    'CAD.COMPARE.BODIES': {
        'reference': P(OBJECT, 'The earlier or reference body the target is compared against.', required=True),
        'samples': P(Integer(1, 16),
                     'Per-side size of the (u, v) grid sampled on each face to test its distance to the other body.',
                     default='4'),
        'target': P(OBJECT, 'The new body: what was added is in it and not in the reference.', required=True),
        'tolerance': P(LENGTH,
                       'A sampled point within this distance of the other body counts as unchanged.',
                       default='0.001 mm'),
    },
    'CAD.COMPONENT.CREATE': {
        'assembly': P(OBJECT, 'Assembly the new component joins as an occurrence (the first one is fixed); the '
                      'component itself is then hidden (BUG-4708).',
                      default='None (the component stays at the document root)'),
        'label': P(NAME,
                   'Label of the new component (App::Part); non-empty after strip and unused.',
                   required=True),
        'name': P(NAME, 'Internal Name of the new App::Part.', default="'Component'"),
        'objects': P(OBJECTS,
                     'Bodies to file in the component (their consumed operands come along).',
                     required=True),
    },
    'CAD.CURVATURE': {
        'faces': P(INDICES, '1-based face indices of target to analyse.', default='None (every face)'),
        'samples': P(Integer(1, 50),
                     'Per-side size of the (u, v) parameter grid sampled on each face.',
                     default='8'),
        'target': P(OBJECT, 'Object whose faces are analysed.', required=True),
        'teeth': P(MAPPING,
                   'Comb teeth to read instead of the grid report: {"samples": teeth per edge, "edges": [edge '
                   'index, ...] (empty or absent: every edge)} (the curvature_teeth artifact).',
                   default='None (no teeth)'),
        'vertices': P(MAPPING,
                      'Points to read principal curvature at instead of the grid report: face index -> '
                      '[[x, y, z] or [x, y, z, u, v], ...] in the shape\'s own coordinates, u, v the point\'s '
                      'face parameters when known (the curvature_vertices artifact).',
                      default='None (the per-face grid report)'),
    },
    'CAD.CURVE.ANALYZE': {
        'angle_tolerance': P(ANGLE,
                             'Tangent-angle tolerance (deg) above which a join is classed G0 '
                             'rather than G1.',
                             default='0.05 deg'),
        'curvature_tolerance': P(Number(0, None, exclusive_min=True),
                                 'Relative curvature-jump tolerance above which a join is classed '
                                 'G1 rather than G2 (dimensionless).',
                                 default='0.01'),
        'edges': P(INDICES,
                   "1-based indices of the target object's edges to analyse (instead of all "
                   'edges).',
                   default='None (all edges of target)'),
        'samples': P(Integer(8, 4096), 'Number of curvature samples per edge.', default='64'),
        'target': P(AnyOf(AnyOf(OBJECT, DOTTED), ListOf(AnyOf(OBJECT, DOTTED), min_items=1)),
                    "Object whose edges are analysed, or one edge as 'Object.EdgeN', or a list of both: "
                    "the curves are analysed together, joins between them included, and each edge is "
                    "reported as 'Object.EdgeN'.",
                    required=True),
        'tolerance': P(LENGTH,
                       'Gap tolerance (mm) above which two edge ends count as not touching.',
                       default='0.001 mm'),
    },
    'CAD.CURVE.BLEND': {
        'continuity': P(AnyOf(AnyOf(Enum(source='cad.curves:CONTINUITIES', case_insensitive=True), Integer(0, 2)), ListOf(AnyOf(Enum(source='cad.curves:CONTINUITIES', case_insensitive=True), Integer(0, 2)), min_items=2)),
                        'Requested continuity of the bridge at both ends, or a [start, end] pair.',
                        default="'G2'"),
        'end': P(AnyOf(OBJECT, DOTTED),
                 "Edge the bridge arrives at: 'Object.EdgeN', or an object with exactly one edge.",
                 required=True),
        'end_end': P(_END_END, 'Which end of the end edge the bridge meets.', required=True),
        'name': P(NAME,
                  'Name of the created Surface::FeatureBlendCurve object.',
                  default="'BlendCurve'"),
        'start': P(AnyOf(OBJECT, DOTTED),
                   "Edge the bridge leaves from: 'Object.EdgeN', or an object with exactly one "
                   'edge.',
                   required=True),
        'start_end': P(_END_END, 'Which end of the start edge the bridge leaves from.', required=True),
        'tension': P(AnyOf(Number(0, 100, exclusive_min=True), ListOf(Number(0, 100, exclusive_min=True), min_items=2)),
                     'Bridge tangent size ratio at both ends, or a [start, end] pair '
                     '(dimensionless, >0 and <=100).',
                     default='1.0'),
    },
    'CAD.CURVE.COMPOSITE': {
        'name': P(NAME, 'Name of the created wire object.', default="'CompositeCurve'"),
        'sources': P(AnyOf(OBJECT, DOTTED, ListOf(AnyOf(OBJECT, DOTTED), min_items=1)),
                     "Edges to join: 'Obj' (all its edges) or 'Obj.EdgeN', at least two edges in all.",
                     required=True),
        'tolerance': P(LENGTH, 'End points closer than this count as joined.', default='0.001 mm'),
    },
    'CAD.CURVE.CREATE': {
        'angle': P(ANGLE, 'Helix taper angle (deg), strictly between -90 and 90.', default='0 deg'),
        'axis': P(PLACE_AXIS, 'Helix axis direction in document coordinates.', default="'Z'"),
        'closed': P(BOOLEAN,
                    'Whether the spline/polyline closes back to its first point.',
                    default='False'),
        'degree': P(Integer(1, 25), 'Degree of a spline built from poles.', default='3'),
        'direction': P(Enum(source='cad.curves:ISO_DIRECTIONS', case_insensitive=True),
                       'Iso-curve parameter direction on the face.',
                       default="'u'"),
        'end_tangent': P(Vector(NUMBER, 3),
                         'Direction [x, y, z] the spline through points or vertices has at its last point '
                         '(BUG-2499; not for poles, a fit or a closed curve). Kept as EndTangent, so '
                         "PARAM.BIND.PROPERTY 'EndTangent.x' drives it.",
                         default='None (free: whatever the interpolation gives)'),
        'face': P(DOTTED, "Face the iso curve lies on, as 'Object.FaceN'."),
        'fit': P(AnyOf(OBJECT, DOTTED),
                 "Edge ('Object.EdgeN') or single-wire object to fit a cubic spline to."),
        'height': P(LENGTH, 'Total helix height (mm).'),
        'kind': P(Enum(source='cad.curves:CURVE_KINDS', case_insensitive=True),
                  'Which curve to create.',
                  required=True),
        'knots': P(ListOf(Number(None, None), min_items=2),
                   'Advanced: explicit knot values of a spline built from poles (strictly increasing); '
                   'give mults with it. Omitted: a clamped uniform knot vector.'),
        'mults': P(ListOf(Integer(1, 26), min_items=2),
                   'Advanced: multiplicity of each knot (they sum to poles + degree + 1); give knots with it.'),
        'weights': P(ListOf(Number(0, 1e6, exclusive_min=True), min_items=1),
                     'Advanced: pole weights of a rational spline built from poles (one per pole, or one '
                     'value for all); weight above 1 pulls the curve toward its pole.',
                     default='all 1 (non-rational)'),
        'left_handed': P(BOOLEAN, 'Make the helix left-handed.', default='False'),
        'name': P(NAME,
                  'Name of the created curve object.',
                  default="'Helix' / 'Spline' / 'Polyline' / kind.capitalize() / 'IsoCurve'"),
        'parameter': P(Number(0, 1),
                       "Iso-curve position as a 0..1 fraction of the face's parameter range in the"
                       ' chosen direction.',
                       default='0.5'),
        'pitch': P(LENGTH, 'Helix pitch (rise per turn, mm).'),
        'points': P(ListOf(Vector(LENGTH, 3), min_items=2),
                    'Points [x, y, z] (lengths) the spline interpolates or the polyline joins.'),
        'pole_count': P(Integer(4, 500), 'Number of poles of the least-squares fitted spline.'),
        'poles': P(ListOf(Vector(LENGTH, 3), min_items=2),
                   'Control points [x, y, z] (lengths) of a spline built from poles.'),
        'position': P(Vector(LENGTH, 3),
                      'Helix base point [x, y, z] (lengths) in document coordinates.',
                      default='origin (0, 0, 0)'),
        'radius': P(LENGTH, 'Helix radius (mm).'),
        'start_tangent': P(Vector(NUMBER, 3),
                           'Direction [x, y, z] the spline through points or vertices leaves its first point in '
                           '(BUG-2499; not for poles, a fit or a closed curve). Kept as StartTangent, so '
                           "PARAM.BIND.PROPERTY 'StartTangent.x' drives it.",
                           default='None (free: whatever the interpolation gives)'),
        'tolerance': P(LENGTH,
                       'Maximum allowed deviation (mm) of the fitted spline from its source; the '
                       'fit is refused above it.',
                       default='None (deviation reported, not enforced)'),
        'vertices': P(ListOf(DOTTED, min_items=2),
                      "Vertices 'Object.VertexN' the curve passes through (kept as live links)."),
    },
    'CAD.CURVE.FROM_FILE': {
        'closed': P(BOOLEAN, 'Close the curve back to its first point (the file lists each point once).',
                    default='False'),
        'kind': P(Enum(source='cad.datum_analysis:CURVE_FILE_KINDS', case_insensitive=True),
                  'spline interpolates the points; polyline joins them with straight segments.',
                  default="'spline'"),
        'name': P(NAME, 'Name of the created curve object.', default="'Spline' or 'Polyline'"),
        'path': P(PATH, 'Text file with one X Y Z point per line (comma, semicolon, tab or space separated; '
                        '# comments and one header line allowed).', required=True),
        'stride': P(Integer(1, None), 'Keep every n-th point of the file.', default='1'),
        'unit': P(Enum(source='cad.datum_analysis:FILE_UNIT_NAMES', case_insensitive=True),
                  'Unit of the numbers in the file.', default="'mm'"),
    },
    'CAD.CURVE.EDIT': {
        'action': P(Enum(source='cad.curves:EDIT_ACTIONS', case_insensitive=True),
                    'Which edit to apply to the spline.',
                    required=True),
        'degree': P(Integer(None, 25),
                    'New degree to raise the spline to (above its current degree, at most 25).'),
        'delta': P(Vector(LENGTH, 3), 'Translation [x, y, z] (lengths) applied to the listed poles.'),
        'knot': P(COUNT, '1-based index of the interior knot to remove.'),
        'moves': P(ListOf(Mapping({'poles': ListOf(INTEGER, min_items=1), 'delta': Vector(LENGTH, 3)}, required=('poles', 'delta'), extra=False), min_items=1),
                   'Several pole groups, each moved by its own delta, as one edit.'),
        'multiplicity': P(COUNT, 'Multiplicity of the inserted knot (1..curve degree).', default='1'),
        'parameter': P(_PARAMETER,
                       'Where to insert the knot, as a fraction strictly between 0 and 1 of the '
                       "curve's parameter range."),
        'poles': P(ListOf(INTEGER, min_items=1), '1-based indices of the poles to move by delta, or to weight (set_weights).'),
        'preserve': P(AnyOf(AnyOf(Enum(source='cad.curves:CONTINUITY_ORDER', case_insensitive=True), Integer(0, 2)), ListOf(AnyOf(Enum(source='cad.curves:CONTINUITY_ORDER', case_insensitive=True), Integer(0, 2)), min_items=2)),
                      "Continuity the edit must keep at the curve's start and end ('none' leaves "
                      'an end free), or a [start, end] pair.',
                      default='None (no end check)'),
        'target': P(OBJECT,
                    'Spline object made by CAD.CURVE.CREATE (not vertex-linked) to edit.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Maximum deviation (mm) allowed when removing the knot.',
                       default='0.01 mm'),
        'weights': P(ListOf(Number(0, 1e6, exclusive_min=True), min_items=1),
                     'set_weights: the new pole weights, one per listed pole (or one value for all of '
                     'them); with no poles, one per pole of the curve.'),
    },
    'CAD.CURVE.INTERSECT': {
        'a': P(AnyOf(OBJECT, DOTTED), "First operand: an object or one face 'Object.FaceN'."),
        'axis': P(PLACE_AXIS, 'Normal of the station planes.', default="'X'"),
        'b': P(AnyOf(OBJECT, DOTTED), "Second operand: an object or one face 'Object.FaceN'."),
        'kind': P(Enum(source='cad.curves:INTERSECT_KINDS', case_insensitive=True),
                  'Intersect two faces/objects, or section one object at stations.',
                  default="'pair'"),
        'name': P(NAME,
                  'Name of the created intersection object.',
                  default="'Intersection' / 'Stations'"),
        'stations': P(ListOf(LENGTH, min_items=1),
                      'Positions along axis (mm from the origin) of the section planes.'),
        'target': P(OBJECT, 'Object sectioned at the stations.'),
    },
    'CAD.CURVE.PROJECT': {
        'direction': P(PLACE_AXIS, 'Projection direction in document coordinates.'),
        'frame': P(_OP_FRAME, _OP_FRAME_TEXT, default="'target'"),
        'mode': P(Enum(source='cad.curves:PROJECT_MODES', case_insensitive=True),
                  'Project along a direction or along the surface normal, or (curve) onto another curve: the '
                  'intersection of both curves swept along direction / target_direction.',
                  default="'direction'"),
        'target': P(AnyOf(OBJECT, DOTTED), "curve mode: the curve 'Object.EdgeN' projected onto."),
        'target_direction': P(PLACE_AXIS, 'curve mode: direction the target curve is swept in.'),
        'name': P(NAME, 'Name of the created projected-curve object.', default="'ProjectedCurve'"),
        'source': P(AnyOf(OBJECT, DOTTED),
                    "Curve object or edge 'Object.EdgeN' to project.",
                    required=True),
        'targets': P(AnyOf(AnyOf(OBJECT, DOTTED), ListOf(AnyOf(OBJECT, DOTTED), min_items=1)),
                     "Faces 'Object.FaceN' or whole objects (all their faces) to project onto (direction/normal modes).",
                     required=False),
    },
    'CAD.CURVE.OFFSET': {
        'distance': P(LENGTH, 'Signed offset distance (mm): positive to the left of the curve direction seen from '
                              'the plane or face normal, negative to the right.', required=True),
        'face': P(DOTTED, "surface mode: the face 'Object.FaceN' the curve lies on and is offset along."),
        'frame': P(_OP_FRAME, _OP_FRAME_TEXT, default="'target'"),
        'mode': P(Enum(source='cad.curve_ext:OFFSET_MODES', case_insensitive=True),
                  'planar: offset in the curve plane; surface: offset along a face.',
                  default="'planar'"),
        'name': P(NAME, 'Name of the created offset curve.', default="'OffsetCurve'"),
        'normal': P(PLACE_AXIS, 'planar mode: the normal of the offset plane (needed for a straight curve; '
                                'otherwise the best-fit plane).'),
        'source': P(AnyOf(OBJECT, DOTTED), "Curve object or edge 'Object.EdgeN' to offset.", required=True),
    },
    'CAD.CURVE.TRIM': {
        'boundary': P(AnyOf(OBJECT, DOTTED), "The curve ('Object.EdgeN') or face ('Object.FaceN') the source is "
                                             'cut at.', required=True),
        'frame': P(_OP_FRAME, _OP_FRAME_TEXT, default="'target'"),
        'keep': P(Enum(source='cad.curve_ext:TRIM_KEEPS', case_insensitive=True),
                  'Which piece to keep: start / end / between the cuts of a curve boundary, inside / outside a face '
                  'boundary, or the piece nearest point.',
                  default="'start'"),
        'name': P(NAME, 'Name of the trimmed curve.', default="'TrimmedCurve'"),
        'point': P(Vector(LENGTH, 3), "keep 'point': a position on the piece to keep."),
        'source': P(AnyOf(OBJECT, DOTTED), "Curve object or edge 'Object.EdgeN' to trim.", required=True),
        'tolerance': P(LENGTH, 'How close a curve boundary must pass to the source to cut it.',
                       default='0.01 mm'),
    },
    'CAD.CURVE.ON_SURFACE': {
        'closed': P(BOOLEAN, 'Close the spline back to its first point.', default='False'),
        'face': P(DOTTED, "The face 'Object.FaceN' the spline lies on.", required=True),
        'name': P(NAME, 'Name of the created curve.', default="'SurfaceSpline'"),
        'points': P(ListOf(Vector(LENGTH, 3), min_items=2),
                    '3D points lying on the face; the spline runs through their (u, v) positions.'),
        'uv': P(ListOf(Vector(Number(0, 1), 2), min_items=2),
                'Points [u, v] as fractions 0..1 of the face parameter range; the spline runs through them in (u, v).'),
    },
    'CAD.CURVE.MESH_SECTION': {
        'axis': P(PLACE_AXIS, 'Axis the section planes are normal to.', default="'X'"),
        'name': P(NAME, 'Name of the created section curves.', default="'MeshSections'"),
        'smooth': P(BOOLEAN, 'Fit a spline through each section polyline instead of keeping the polyline.',
                    default='False'),
        'source': P(OBJECT, 'Mesh object (or a shape, tessellated first) to cut.', required=True),
        'stations': P(ListOf(LENGTH, min_items=1), 'Positions (mm) along the axis of the section planes.',
                      required=True),
    },
    'CAD.DATUM.BBOX': {
        'name': P(NAME, 'Name prefix of the created datums.', default="'BBox'"),
        'planes': P(Enum(source='cad.datum_analysis:BBOX_PLANES', case_insensitive=True),
                    'Datum planes to create: faces (the six box faces, normals outward), mid (the three '
                    'mid-planes), all or none.',
                    default="'faces'"),
        'points': P(Enum(source='cad.datum_analysis:BBOX_POINTS', case_insensitive=True),
                    'Datum points to create: corners (eight), centre, all or none.',
                    default="'centre'"),
        'targets': P(ListOf(OBJECT, min_items=1, single_ok=True),
                     'Bodies whose combined world bounding box the datums sit on.', required=True),
        'tight': P(BOOLEAN,
                   'Use the tight box where the build can compute it, not the guaranteed-enclosing one.',
                   default='True'),
    },
    'CAD.CURVE.STYLE': {
        'action': P(Enum(source='cad.style_spline:STYLE_ACTIONS', case_insensitive=True),
                    'Which style-spline edit to apply.',
                    required=True),
        'comb_samples': P(Integer(2, 2000), 'Teeth of the curvature comb in the report.', default='40'),
        'comb_scale': P(Number(0, None, exclusive_min=True),
                        'Comb tooth length per 1/mm of curvature (mm).',
                        default='automatic: the longest tooth is a tenth of the curve length'),
        'continuity': P(Enum(source='cad.style_spline:MATCH_LEVELS', case_insensitive=True),
                        'Continuity of a match at the chosen end.',
                        default="'G1'"),
        'curvature': P(Number(0, None), 'End curvature to set (1/mm, zero or more).'),
        'degree': P(Integer(1, 25), 'New degree: raised exactly, or lowered by a fit within tolerance.'),
        'delta': P(Vector(LENGTH, 3), 'Translation [x, y, z] (lengths) applied to the listed poles.'),
        'direction': P(Vector(NUMBER, 3), 'New direction [x, y, z] of the end tangent, into the curve.',
                       default='the current direction'),
        'edge': P(DOTTED, "Edge 'Object.EdgeN' the end is matched to."),
        'edge_end': P(Enum(source='cad.style_spline:STYLE_ENDS', case_insensitive=True),
                      'Which end of the edge to match.',
                      default='the end nearest the curve end'),
        'end': P(Enum(source='cad.style_spline:STYLE_ENDS', case_insensitive=True),
                 'Which end of the spline the edit shapes.'),
        'hold': P(Enum(source='cad.style_spline:HOLD_LEVELS', case_insensitive=True),
                  'degree only (BUG-951): what a lowering keeps exactly at both ends: G0 the end points, G1 '
                  'also the tangent vectors, G2 also the curvature vectors.',
                  default="'G1'"),
        'length': P(LENGTH, 'Length of the end tangent handle (distance from pole 1 to pole 2, mm).',
                    default='the current length'),
        'linked': P(BOOLEAN,
                    'match only (BUG-951): keep the match and make it again on every recompute, so the end '
                    'follows the edge; action unlink stops it.',
                    default='False (a one-shot match)'),
        'moves': P(ListOf(Mapping({'poles': ListOf(INTEGER, min_items=1), 'delta': Vector(LENGTH, 3)}, required=('poles', 'delta'), extra=False), min_items=1),
                   'Several pole groups, each moved by its own delta, as one edit.'),
        'normal': P(Vector(NUMBER, 3),
                    'Direction pole 3 moves off the tangent (needed to curve a straight end).',
                    default='the current side of the end'),
        'poles': P(ListOf(INTEGER, min_items=1), '1-based indices of the poles to move by delta.'),
        'preserve': P(AnyOf(AnyOf(Enum(source='cad.curves:CONTINUITY_ORDER', case_insensitive=True), Integer(0, 2)), ListOf(AnyOf(Enum(source='cad.curves:CONTINUITY_ORDER', case_insensitive=True), Integer(0, 2)), min_items=2)),
                      "Continuity a pole move must keep at the curve's start and end.",
                      default='None (no end check)'),
        'target': P(OBJECT, 'Spline object made by CAD.CURVE.CREATE (not vertex-linked) to edit.',
                    required=True),
        'tolerance': P(LENGTH, 'Largest deviation (mm) allowed when lowering the degree.',
                       default='0.01 mm'),
    },
    'CAD.DATUM.CREATE': {
        'assembly': P(OBJECT, 'Native assembly holding context_host (with context_host).', default='the assembly that has that occurrence'),
        'context_host': P(NAME, 'Occurrence of the part being edited in place: the support must belong to it, else the call is refused (AS-10).', default='None (no in-context check)'),
        'angle': P(ANGLE,
                   'Angle mode: the plane contains the hinge line (the reference line or straight edge) '
                   'and is turned this far, right-handed about the hinge, from the reference plane.',
                   default='0 deg'),
        'axis': P(Enum(source='cad.partdesign:_DIRECTIONS', case_insensitive=True),
                  'Global axis: the direction of an axis/point/LCS datum placed without reference;'
                  ' for a plane, the local axis (X, Y or Z) that rotation turns about.',
                  default="'Z'"),
        'body': P(AnyOf(OBJECT, BOOLEAN),
                  'Put the datum in a PartDesign Body: a Body name, or True to use or create one.',
                  default='None (Part datum outside a Body unless a reference lies in a Body)'),
        'flip': P(BOOLEAN,
                  'Reverse the datum plane normal (MapReversed when attached; a half turn about local X '
                  'when free or computed). The offset then runs along the reversed normal.',
                  default='False'),
        'kind': P(Enum(source='cad.handlers:DATUM_KINDS', case_insensitive=True),
                  'Kind of datum to create.',
                  default="'plane'"),
        'mode': P(NEW_NAME,
                  'Plane mode: auto, offset, angle, three_points, normal_to_curve, midplane or tangent; '
                  "or a raw FoamCAD attachment MapMode (e.g. 'FlatFace', 'ObjectXY'). auto infers the "
                  'mode from the kinds of reference picked.',
                  default="'auto' (inferred from reference, else the Attacher's bestFitMode)"),
        'name': P(NAME,
                  'Name of the created datum object.',
                  default="'Datum'+Kind (e.g. 'DatumPlane', 'DatumAxis')"),
        'offset': P(LENGTH,
                    "Shift in mm along the datum's own normal/direction (local Z); with position, from that "
                    "point (a World plane offset, as the Datum panel).",
                    default='0 mm'),
        'parameter': P(Number(0, 1),
                       'normal_to_curve mode: position along the edge, 0 (start) to 1 (end). '
                       'Ignored when a vertex is also picked: the vertex sets the position.',
                       default='0'),
        'plane': P(Enum(source='cad.partdesign:_PLANE_NORMALS', case_insensitive=True),
                   'Global plane a datum plane lies on when it has no reference or support.',
                   default="'XY'"),
        'position': P(Vector(LENGTH, 3),
                      'Global origin [x, y, z] of a datum placed without reference or support.',
                      default='None (a datum needs a reference or a position; refused otherwise)'),
        'reference': P(AnyOf(OBJECT, DOTTED, ListOf(AnyOf(OBJECT, DOTTED), min_items=1)),
                       "Geometry to attach the datum to: 'Obj', 'Obj.FaceN', 'Obj.EdgeN' or "
                       "'Obj.VertexN', or a list of them.",
                       default='None (placed, not attached)'),
        'rotation': P(ANGLE,
                      "Rotation in degrees about the datum's local axis (a plane: axis, default Z; "
                      'other datums: their direction).',
                      default='0 deg'),
        'size': P(LENGTH,
                  'Display length and width in mm of a datum plane: inside a Body a PartDesign::Plane with '
                  'ResizeMode Manual; a Part::DatumPlane is drawn as a square of this side centred over its '
                  'references.',
                  default='Automatic size (a Part::DatumPlane: fitted to its references, 100 mm without any)'),
        'support': P(OBJECT,
                     'Legacy support: the object (a solid with a planar face, or a datum plane) '
                     'the datum plane attaches to.',
                     default='None (not attached)'),
        'support_face': P(INDEX,
                          'Legacy 1-based planar face index on support.',
                          default='None (attach to the whole datum-plane object)'),
        'support_ref': P(SUPPORT_REFERENCE,
                         'Full support descriptor {schema, document, object, subelement} for the '
                         "datum plane's attachment.",
                         default='None'),
    },
    'CAD.DATUM.EDIT': {
        'angle': P(ANGLE,
                   'Turn the datum by this angle, right-handed about hinge. The datum stays attached; '
                   'the turn is stored in its AttachmentOffset (a free datum: its Placement).',
                   default='0 deg'),
        'distance': P(LENGTH,
                      "Move the datum this far along its own normal (a line: its direction), measured "
                      'on the pose before the edit.',
                      default='0 mm'),
        'flip': P(BOOLEAN, 'Reverse the datum: a half turn about its own X, applied last.', default='False'),
        'hinge': P(NEW_NAME,
                   "Rotation hinge: 'X' or 'Y' (the datum's own axis through its origin), 'World X/Y/Z' "
                   "(through the datum origin), 'Obj.EdgeN' (a straight edge) or the name of a datum line "
                   'or origin axis.',
                   default="'X' for a plane, 'Z' for a line"),
        'target': P(OBJECT, 'The datum (plane, line, point or coordinate system) to move.', required=True),
    },
    'CAD.DATUM.MEAN_PLANE': {
        'deflection': P(LENGTH, 'Tessellation deflection used to sample faces and edges.', default='0.1 mm'),
        'name': P(NAME, 'Name of the created datum plane.', default="'MeanPlane'"),
        'points': P(ListOf(Vector(LENGTH, 3)), 'Typed [x, y, z] points to include in the fit.',
                    default='None'),
        'references': P(AnyOf(OBJECT, DOTTED, ListOf(AnyOf(OBJECT, DOTTED), min_items=1)),
                        "Geometry to fit: 'Obj', 'Obj.FaceN', 'Obj.EdgeN' or 'Obj.VertexN', or a list.",
                        default='None (typed points only)'),
    },
    'CAD.DELETE': {
        'objects': P(OBJECTS, 'Bodies to delete; the groundings and joints of an assembly part go with it.',
                     required=True),
        'operands': P(BOOLEAN,
                      'Also delete the boolean operands only these bodies consume.',
                      default='False'),
        'remove_from_drawings': P(BOOLEAN,
                                  'Take the bodies out of every drawing view that draws them first (a view left '
                                  'with nothing is removed; a dimension on them is kept and flagged dangling); '
                                  'without it a drawn body is refused.',
                                  default='False'),
        'replace_with': P(OBJECT,
                          'Hand every user of the one deleted object (a Fillet on a re-run Hole, say) over to this '
                          'object first, so the edit of a feature something is built on goes through (BUG-4215).',
                          default='None'),
    },
    'CAD.DRAFT': {
        'angle': P(ANGLE, 'Draft angle in degrees applied to the listed faces.', required=True),
        'base': P(OBJECT,
                  'Solid whose faces are drafted (a Part solid gets a parametric Draft feature; a Body is drafted in place).',
                  required=True),
        'body_name': P(NAME,
                       'Retained for scripts; a Part solid no longer creates a Body.',
                       default="'DraftBody'"),
        'draft_mode': P(Enum(source='cad.draft_ext:DRAFT_MODES', case_insensitive=True),
                        'neutral: one neutral face; parting_line: faces above/below a parting plane taper'
                        ' away from it in opposite senses; step: steps=[{faces, neutral_face}], each about'
                        ' its own neutral face.',
                        default="'neutral'"),
        'faces': P(INDICES, '1-based face indices of base to taper (planes, cylinders, cones).'),
        'name': P(NAME, 'Name of the created PartDesign::Draft feature.', default="'Draft'"),
        'neutral_face': P(INDEX,
                          '1-based planar face of base that keeps its size (the neutral plane); a'
                          ' non-planar face needs pull_direction. Required except in step mode.'),
        'outward': P(BOOLEAN,
                     'Open the taper outward (sets Reversed); False narrows the part away from the'
                     ' neutral plane.',
                     default='False'),
        'parting_height': P(LENGTH, 'parting_line mode: height of the parting plane along pull_direction (else'
                                    ' the planar neutral_face gives it).'),
        'propagation': P(Enum(source='cad.draft_ext:PROPAGATIONS', case_insensitive=True),
                         'Grow the face list: tangent adds tangent-continuous neighbours; all adds every'
                         ' draftable face square to the pull.',
                         default="'none'"),
        'pull_direction': P(AnyOf(Enum(source='cad.draft_ext:_AXES', extra=('-X', '-Y', '-Z', '+X', '+Y', '+Z'), case_insensitive=True),
                                  Vector(NUMBER, 3)),
                            'Pull (mould-release) direction: an axis or a vector. Needed by parting_line mode and'
                            ' for a non-planar neutral face.'),
        'steps': P(ListOf(Mapping({'faces': INDICES, 'neutral_face': INDEX}, required=('faces', 'neutral_face'), extra=False)),
                   'step mode: [{faces, neutral_face}, ...].'),
    },
    'CAD.FEATURE.SET': {
        'object': P(OBJECT, 'The feature whose property is edited.', required=True),
        'property': P(STRING,
                      'Name of the property to set (must exist on the object and be an editable '
                      'dimension, integer, float or boolean).',
                      required=True),
        'value': P(Opaque("New value for the property; its form is set by the property's type."),
                   "New value for the property; its form is set by the property's type.",
                   required=True),
    },
    'CAD.FEATURE.EDIT': {
        'object': P(OBJECT, 'The feature to edit. A feature in an error state is repaired by editing it.',
                    required=True),
        'on_failure': P(Enum(source='cad.history:FAILURE_MODES'),
                        "mark: a feature that cannot rebuild stays in the tree as an error state (the edit "
                        "is kept); refuse: roll the whole edit back.",
                        default="'mark'"),
        'property': P(STRING, 'Parameter to set (a dimension, or Radius / Size / Edges of a fillet or chamfer). '
                              'Edges takes a list of 1-based edge numbers of the base shape of the fillet (read them with '
                              'document_inspect on the base) and re-picks the edges of a PartDesign fillet or chamfer.'),
        'reattach_property': P(STRING, 'Link property to re-attach (for example Base).'),
        'reattach_replace': P(OBJECT, 'For a link that holds several objects (Loft Sections, MultiFuse Shapes): the '
                                      'member to swap for reattach_to; the order and the other members stay. '
                                      'Optional when the link holds one object.'),
        'reattach_to': P(OBJECT, 'Object the re-attached link should point at.'),
        'unsuppress': P(BOOLEAN, 'Also restore the feature when it is suppressed (a fillet that a regenerate '
                                 'suppressed because its edges were lost), in the same step: the edit is stored, the '
                                 'feature rebuilt and verified, and the whole command is refused if it still cannot '
                                 'rebuild. Without it an edit of a suppressed feature is stored and a warning says '
                                 'nothing was rebuilt.', default='False'),
        'value': P(Opaque("New value for the property; its form is set by the property's type."),
                   "New value for the property; its form is set by the property's type."),
    },
    'CAD.FEATURE.SUPPRESS': {
        'dependents': P(Enum(source='cad.history:DEPENDENT_MODES'),
                        'suppress: features built from this one are suppressed with it (and reported); '
                        'refuse: do nothing when it has dependents.',
                        default="'suppress'"),
        'object': P(OBJECT, 'The feature to suppress or restore.', required=True),
        'on_failure': P(Enum(source='cad.history:FAILURE_MODES'),
                        'When restoring: mark a feature that cannot rebuild as an error state, or refuse.',
                        default="'mark'"),
        'suppressed': P(BOOLEAN, 'True suppresses the feature, False restores it.', default='True'),
    },
    'CAD.FEATURE.REORDER': {
        'direction': P(Enum(source='cad.history:REORDER_DIRECTIONS'),
                       'earlier or later: move the feature one place in its Body (its profile sketch goes with it).',
                       default="'later'"),
        'feature': P(OBJECT, 'The PartDesign feature to move.', required=True),
    },
    'CAD.HISTORY.INSERT': {
        'after': P(OBJECT, 'Feature to insert after (default: the feature the rollback bar sits on).'),
        'on_failure': P(Enum(source='cad.history:FAILURE_MODES'),
                        'mark: features that cannot rebuild on the inserted one become error states; '
                        'refuse: roll the insert back.',
                        default="'mark'"),
        'operation': P(STRING, 'The modelling operation to run at the insert point (for example CAD.CHAMFER).',
                       required=True),
        'params': P(Mapping(extra=True), 'Parameters of that operation; base defaults to the insert point.'),
    },
    'CAD.HISTORY.ROLLBACK': {
        'on_failure': P(Enum(source='cad.history:FAILURE_MODES'),
                        'When rolling forward: mark features that cannot rebuild as error states, or refuse.',
                        default="'mark'"),
        'position': P(Enum(source='cad.history:BAR_POSITIONS'),
                      'Which side of the feature the bar sits on.', default="'after'"),
        'roll_forward': P(BOOLEAN, 'True moves the bar to the end so every feature computes again.',
                          default='False'),
        'to': P(OBJECT, 'Feature to put the rollback bar on (required unless roll_forward).'),
    },
    'CAD.FILLET': {
        'base': P(OBJECT, 'Solid whose edges are filleted.', required=True),
        'edges': P(INDICES,
                   '1-based edge indices of base to fillet.',
                   default='None (refused unless edges or faces is given; pass every edge index to take them all)'),
        'faces': P(INDICES,
                   '1-based face indices whose bounding non-seam edges are filleted.',
                   default='None'),
        'name': P(NAME, 'Name of the created fillet feature.', default="'Fillet'"),
        'distances': P(ListOf(LENGTH, min_items=2, max_items=2),
                       'Asymmetric (two-distance) round [d1, d2]: d1 along the lower-numbered face of each edge, '
                       'd2 along the other. Built exactly on straight edges between planar faces.',
                       default='None'),
        'face_fillet': P(Mapping({'faces': ListOf(INDEX, min_items=2, max_items=2), 'radius': LENGTH,
                                  'distances': ListOf(LENGTH, min_items=2, max_items=2), 'rho': NUMBER},
                                 required=('faces',), extra=False),
                         'Face fillet between two planar faces that need not share an edge: radius or distances, '
                         'optional rho, along the line where their planes meet.',
                         default='None'),
        'full_round': P(Mapping({'face': INDEX, 'sides': ListOf(INDEX, min_items=2, max_items=2)}, required=('face',), extra=False),
                        'Full round: replace the 1-based face with a round tangent to the two side faces '
                        '(sides, needed when the face has more than two neighbours). Exact (no strip) when the '
                        'three faces are planar and the side edges straight and parallel.',
                        default='None'),
        'hold_line': P(AnyOf(DOTTED, OBJECT),
                       'Hold line: a curve (or Obj.EdgeN) on a face beside the edges; the round touches that '
                       'face along it (a radius law from its distance to the edge).',
                       default='None'),
        'keep_features': P(INDICES,
                           '1-based faces of the base that belong to a feature (boss, rib, pad) the round must not '
                           'cut into: the material the round would remove inside the bounding box of those faces is put '
                           'back, so the feature stays whole and the round applies elsewhere.',
                           default='None'),
        'method': P(Enum(source='cad.fillet_suite:METHODS'),
                    "'edge' blends with OCCT's fillet; 'rolling_ball' traces a ball through closed loops of "
                    'concave edges (constant radius).',
                    default="'edge'"),
        'propagate': P(BOOLEAN,
                       'True lets OCCT blend the whole tangent chain (it always does) and reports the extra '
                       'edges; False rounds only the picked edges (exact section blend, straight edges between '
                       'planar faces) or refuses a pick that is not the whole chain elsewhere.',
                       default='True'),
        'radius': P(LENGTH,
                    'Constant fillet radius in mm applied to every selected edge.'),
        'rho': P(Number(0, 1, exclusive_min=True, exclusive_max=True),
                 'Conic section shape with radius or distances: 0.5 parabola, below elliptic, above hyperbolic '
                 '(circular when omitted).',
                 default='None'),
        'select': _EDGE_SELECT,
        'setback': P(LENGTH,
                     'Vertex setback in mm: where exactly three picked edges meet at a convex corner, the fillets '
                     'stop this far short of the vertex and the corner ends in a flat triangular facet.',
                     default='None (fillets meet at the vertex)'),
        'rows': P(ListOf(Mapping({'edges': INDICES, 'faces': INDICES, 'radius': LENGTH, 'width': LENGTH,
                                  'radius_start': LENGTH, 'radius_end': LENGTH,
                                  'stations': ListOf(Mapping({'at': NUMBER, 'radius': LENGTH},
                                                             required=('at', 'radius'), extra=False), min_items=1),
                                  'distances': ListOf(LENGTH, min_items=2, max_items=2), 'rho': NUMBER,
                                  'hold_line': AnyOf(DOTTED, OBJECT)},
                                 extra=False), min_items=1),
                  'Radius rows blended in one pass: each row names its edges (or faces) and one rule: radius, '
                  'width (chordal), radius_start / radius_end with optional stations, distances [d1, d2] or '
                  'hold_line; rho makes a radius or distances row conic.',
                  default='None (one row from radius or width)'),
        'width': P(LENGTH,
                   'Chordal width in mm: the chord of the fillet arc, converted to a radius from the turning '
                   'angle of the faces along each edge.',
                   default='None'),
    },
    'CAD.FILLET.VARIABLE': {
        'base': P(OBJECT, 'Solid whose edges get the variable fillet.', required=True),
        'edges': P(INDICES,
                   '1-based edge indices of base to fillet.',
                   default='None (refused unless edges or faces is given; pass every edge index to take them all)'),
        'faces': P(INDICES, '1-based face indices whose bounding edges are filleted.', default='None'),
        'name': P(NAME, 'Name of the created fillet feature.', default="'VariableFillet'"),
        'radius_end': P(LENGTH, 'Fillet radius in mm at the end of each edge.', required=True),
        'radius_start': P(LENGTH, 'Fillet radius in mm at the start of each edge.', required=True),
        'stations': P(ListOf(Mapping({'at': NUMBER, 'radius': LENGTH}, required=('at', 'radius'), extra=False), min_items=1),
                      'Intermediate radii: each {at, radius} sets the radius (mm) at fraction at '
                      '(0..1 of the edge length) between the end radii.',
                      default='None (linear start-to-end blend)'),
    },
    'CAD.BODY.FEATURE_FOLDER': {
        'body': P(OBJECT, 'PartDesign Body the features belong to (required for rename_to; checked for features).',
                  default='None (taken from each feature)'),
        'features': P(OBJECTS, 'Body features to file into the folder.', default='[] (none; give rename_to instead)'),
        'folder': P(String('a folder path such as Mounting/Holes', 1024),
                    "Folder to file the features in: a label or a 'Parent/Child' path (up to 4 levels, created "
                    "on use); empty or '/' takes the features out of their folder. With rename_to: the folder "
                    'to rename.',
                    default="'' (no folder)"),
        'rename_to': P(String('a folder path', 1024),
                       'Rename the folder in `folder` (and the folders under it) across the Body to this path; '
                       'empty merges it into its parent.',
                       default='None (no rename)'),
    },
    'CAD.GROUP.ASSIGN': {
        'group': P(String('a folder label, internal name or label path', 1024),
                   "Folder to fill: a label, an internal name, a 'Parent/Child' label path from "
                   "the root, or '/' for the top level (no folder; an object in no folder leaves its "
                   "component, not an assembly, for the component's container). The internal name of a component "
                   "or assembly moves the objects into it. Everything keeps its place in the model.",
                   required=True),
        'label': P(NAME, 'New label for the group (renames it).', default='None (label unchanged)'),
        'objects': P(OBJECTS, 'Objects to move into the group.', default='[] (no objects moved)'),
        'across_parts': P(Boolean(strict=True),
                          "Also take the objects out of the parts they are in: to the part the folder is in, or with "
                          "'/' to the top level of the model. They keep their place in the model.",
                          default='False (within one part; with / one part up)'),
        'parent': P(STRING,
                    "Folder to nest the group in (label, name or path), or '/' to take it out of "
                    'its parent folder.',
                    default='None (nesting unchanged)'),
    },
    'CAD.HOLE': {
        'axis': P(Enum(source='cad.features:_AXES', case_insensitive=True),
                  'Drill axis direction of the legacy axis/position placement (no face given; position is then required).',
                  default="'Z'"),
        'base': P(OBJECT, 'The solid (or Body / Body feature) the hole is cut into.', required=True),
        'body': P(AnyOf(OBJECT, BOOLEAN),
                  "PartDesign Body to build the hole in, or true to build in the base's Body "
                  '(creating one if needed). Left out, the feature goes into a Body as the Hole/Pad/Pocket tools do (BUG-3023); body=False keeps the Part result.',
                  default='None (a Body when a PartDesign Hole can build it, else the Part::Cut path)'),
        'cbore_depth': P(LENGTH,
                         'Counterbore depth.',
                         default='0 mm (Part path); the PartDesign default otherwise'),
        'cbore_diameter': P(LENGTH,
                            'Counterbore diameter; must exceed the hole diameter.',
                            default="0 mm (Part path); the standard's value on the PartDesign path"),
        'csink_angle': P(ANGLE,
                         'Countersink included angle, between 0 and 180 deg.',
                         default='90 deg (Part path); the PartDesign default otherwise'),
        'csink_diameter': P(LENGTH,
                            'Countersink outer diameter; must exceed the hole diameter.',
                            default='0 mm (Part path)'),
        'cut_type': P(STRING,
                      "PartDesign HoleCutType name (e.g. 'Counterbore', 'Countersink', or a screw-"
                      "standard cut such as 'ISO 4762').",
                      default="from hole_type (simple/tapped -> 'None', counterbore, countersink)"),
        'depth': P(LENGTH, 'Hole depth for a blind hole; given without end_condition or through, it makes the hole '
                   'blind.', default='0 mm (unused unless blind)'),
        'diameter': P(LENGTH, 'Hole (tap-drill) diameter.',
                      default="the first series stage's, or a pipe thread's tap drill"),
        'end_condition': P(Enum(source='cad.hole:END_CONDITIONS', case_insensitive=True),
                           'How deep the hole goes: through_all, blind, up_to_next, up_to_surface / up_to_vertex '
                           '(end at up_to) or offset (end_offset from the up_to face).',
                           default="'through_all'; 'blind' when through=false, or when depth is given without "
                                   "through"),
        'end_offset': P(LENGTH,  # BUG-2300 sweep: the handler reads it with to_mm, which refuses a bare number
                        'Distance past (+) or short of (-) the up_to face for the offset end condition.',
                        default='0 mm'),
        'positions': P(ListOf(Vector(LENGTH, 3), min_items=1),
                       'Several hole centres on the one face (multi-point placement); each is projected onto '
                       'the face and all are cut by one feature.',
                       default='None (position, else the face centre)'),
        'from_edges': P(ListOf(Mapping({'edge': DOTTED, 'distance': LENGTH}, required=('edge', 'distance'),
                                       extra=False), min_items=2, max_items=2),
                        "Position from edges (BUG-4218): [{edge: 'Object.EdgeN', distance}, {...}], two straight "
                        "edges that meet at an angle and the centre's distance from each, measured in the flat "
                        'face toward its inside. The hole keeps the edges and distances and follows the edges '
                        'when the model changes (a flange resize). Instead of position/positions; Part hole only.',
                        default='None (position, else the face centre)'),
        'series': P(ListOf(Mapping({'diameter': LENGTH, 'depth': LENGTH}, required=('diameter',), extra=False),
                           min_items=1),
                    'Stepped hole: stages along the axis, each {diameter, depth}; the last may omit depth '
                    'and runs to the end condition.',
                    default='None (one diameter)'),
        'slot_angle': P(ANGLE, 'Rotation of a slot hole about the drilling axis, from the global X (else Y) '
                        'direction in the face plane.', default='0 deg'),
        'slot_length': P(LENGTH, 'Centre-to-centre length of a slot hole (hole_type=slot); diameter is its width.',
                         default='0 mm (required for a slot)'),
        'up_to': P(DOTTED, "'Object.FaceN' (or 'Object.VertexN' for up_to_vertex) the hole ends at or "
                   'offsets from; the hole follows it when the model changes.', default='None'),
        'face': P(SUBELEMENT,
                  "Face of the base to drill into ('FaceN'); the hole goes along the reversed face"
                  ' normal.',
                  default='None (refused unless position is given: legacy axis/position placement)'),
        'fit': P(NEW_NAME,
                 "Clearance fit for an untapped standard hole (e.g. 'Medium'/'Fine'/'Coarse' for "
                 "metric, 'Normal'/'Close'/'Loose' for UNC).",
                 default='None (PartDesign default)'),
        'hole_type': P(Enum(source='cad.hole:HOLE_TYPES', case_insensitive=True),
                       'Hole style.',
                       default="'simple' ('tapped' on the PartDesign path when threaded is truthy)"),
        'modelled_thread': P(BOOLEAN,
                             'Cut a real (modelled) thread instead of a cosmetic one.',
                             default='False'),
        'name': P(NAME, 'Name for the created Hole feature.', default="'Hole'"),
        'position': P(Vector(LENGTH, 3),
                      'Hole centre in global coordinates: the point on the face (face path) or the'
                      ' axis origin (legacy path).',
                      default='face centre (face path); required without a face (legacy path)'),
        'size': P(STRING, "Standard thread/screw size, e.g. 'M8', 'M8x1', '1/4-20'.", default='None'),
        'standard': P(Enum(source='cad.partdesign:_THREAD_TYPES', case_insensitive=True),
                      'Thread standard of `size`.',
                      default="ISO metric if size starts with 'M', else UNC"),
        'thread': P(NEW_NAME,
                    "Thread designation such as 'M8' or 'M8x1.25': recorded as a cosmetic thread "
                    'on the Part path; used as size= on the PartDesign path when size is absent.',
                    default="'' (no thread)"),
        'threaded': P(BOOLEAN,
                      "Make a PartDesign hole threaded (and default hole_type to 'tapped').",
                      default='False'),
        'through': P(BOOLEAN,
                     'Legacy switch: true = through_all, false = blind; used only when '
                     'end_condition is absent.',
                     default='True, or False when depth is given'),
        'tip_angle': P(ANGLE,
                       'Drill-point angle of a blind hole (0 = flat bottom), below 180 deg.',
                       default='0 deg (flat)'),
    },
    'CAD.INTERFERENCE': {
        'min_volume': P(VOLUME,
                        'Common volume (mm^3) a pair must exceed to count as interfering.',
                        default='None (tolerance x common area / 2)'),
        'targets': P(_TARGETS,
                     'Objects checked pairwise for common volume and contact.',
                     required=True),
        'tolerance': P(LENGTH,
                       'Model tolerance in mm used to derive the noise threshold when min_volume '
                       'is absent.',
                       default='0.01 mm (prep.policy.DEFAULT_TOLERANCE_MM)'),
    },
    'CAD.LAYOUT.PUBLISH': {
        'name': P(NAME, 'Interface name other documents consume it by (no dots).', required=True),
        'kind': P(Enum(source='cad.layout:KINDS', case_insensitive=True),
                  'What is published: a datum plane, a datum point, a set of curves (sketch or wire) or a '
                  'parameter value.', required=True),
        'source': P(STRING, "Object name of the datum / sketch, or 'Object.Property' (a spreadsheet alias or a "
                    'numeric property) for a parameter.', required=True),
        'replace': P(BOOLEAN, 'Point an existing interface name at a new source.', default='False'),
        'description': P(TEXT_OPT, 'Free text shown in the layout panel.', default="''"),
    },
    'CAD.LAYOUT.UNPUBLISH': {
        'name': P(NAME, 'Interface to withdraw. Consumers keep their geometry and are flagged missing.',
                  required=True),
    },
    'CAD.LAYOUT.CONSUME': {
        'interface': P(NAME, 'Published interface name in the master document.', required=True),
        'source': P(PATH, 'The saved master document (.foamcad) that publishes it.', required=True),
        'name': P(NAME, 'Name of the local object (or spreadsheet alias) holding the copy.',
                  default='the interface name'),
        'mode': P(Enum(source='cad.layout:MODES', case_insensitive=True),
                  'automatic follows the source on every update; manual only when the link is named; frozen '
                  'never until unfrozen or forced.', default="'automatic'"),
    },
    'CAD.LAYOUT.UPDATE': {
        'names': P(ListOf(NAME, min_items=1, single_ok=True),
                   'Links to update explicitly (manual links update only when named).',
                   default='all links; manual and frozen ones are left as they are'),
        'force': P(BOOLEAN, 'Also update named links that are frozen.', default='False'),
    },
    'CAD.LAYOUT.UPDATE_MODE': {
        'mode': P(Enum(source='cad.layout:MODES', case_insensitive=True),
                  'automatic, manual or frozen.', required=True),
        'names': P(ListOf(NAME, min_items=1, single_ok=True), 'Links to change.', default='all links'),
    },
    'CAD.LAYOUT.WHERE_USED': {
        'search': P(ListOf(PATH, min_items=1, single_ok=True),
                    "Extra folders (or .foamcad / .FCStd files) to scan for documents that consume this document's "
                    'interfaces.', default="open documents and this document's own folder"),
    },
    'CAD.LAYOUT.REPAIR': {
        'name': P(NAME, 'The layout link to repair.', required=True),
        'action': P(Enum(source='cad.layout:REPAIR_ACTIONS', case_insensitive=True),
                    'locate lists candidate files for a moved source; repoint follows another file or '
                    'interface; break keeps the geometry as independent.', required=True),
        'source': P(PATH, 'repoint: the master file to follow.',
                    default='the one candidate whose document uid matches'),
        'interface': P(NAME, 'repoint: another interface of that file.', default="the link's interface"),
        'search': P(ListOf(PATH, min_items=1, single_ok=True), 'locate / repoint: extra folders to search.',
                    default="the old source's folder and this document's folder"),
    },
    'CAD.CONTEXT.REFERENCE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject holding both occurrences.', required=True),
        'host': P(NAME, 'Occurrence of the part edited in place (it receives the copy).', required=True),
        'sibling': P(NAME, 'Occurrence whose geometry is referenced.', required=True),
        'kind': P(Enum(source='cad.context_edit:KINDS', case_insensitive=True), 'face_plane: a datum plane on a planar face; datum_plane: a sibling datum plane; edge_set: copies of edges.', default="'face_plane'"),
        'object': P(NAME, "Object inside the sibling's part to read.", default="the part's only shape"),
        'subelement': P(AnyOf(STRING, ListOf(STRING, min_items=1)), "FaceN (face_plane), or EdgeN list 'Edge1,Edge2' (edge_set); none for datum_plane.", default='None'),
        'name': P(NAME, 'Name of the local datum / curve object and of the link.', default="'Ctx_<sibling>_<sub>'"),
        'mode': P(Enum(source='cad.context_edit:MODES', case_insensitive=True), 'automatic follows the sibling on update; manual only when named; frozen never until unfrozen or forced.', default="'automatic'"),
    },
    'CAD.CONTEXT.SKETCH': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject holding both occurrences.', required=True),
        'host': P(NAME, 'Occurrence of the part edited in place (it receives the datum and the sketch).', required=True),
        'sibling': P(NAME, 'Occurrence whose face is sketched on.', required=True),
        'kind': P(Enum(source='cad.context_edit:KINDS', case_insensitive=True), 'face_plane (default) or datum_plane; edge_set cannot carry a sketch.', default="'face_plane'"),
        'object': P(NAME, "Object inside the sibling's part to read.", default="the part's only shape"),
        'subelement': P(AnyOf(STRING, ListOf(STRING, min_items=1)), 'FaceN of the sibling (face_plane).', default='None'),
        'name': P(NAME, 'Name of the controlled datum and of the link.', default="'Ctx_<sibling>_<sub>'"),
        'sketch_name': P(NAME, 'Name of the created sketch.', default="'Sketch'"),
        'mode': P(Enum(source='cad.context_edit:MODES', case_insensitive=True), 'Update mode of the link.', default="'automatic'"),
    },
    'CAD.CONTEXT.UPDATE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject.', required=True),
        'host': P(NAME, 'Occurrence of the host part.', required=True),
        'names': P(ListOf(NAME, min_items=1, single_ok=True), 'Links to update explicitly (manual links update only when named).', default='all links; manual and frozen ones are left as they are'),
        'force': P(BOOLEAN, 'Also update named links that are frozen.', default='False'),
    },
    'CAD.CONTEXT.UPDATE_MODE': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject.', required=True),
        'host': P(NAME, 'Occurrence of the host part.', required=True),
        'mode': P(Enum(source='cad.context_edit:MODES', case_insensitive=True), 'automatic, manual or frozen.', required=True),
        'names': P(ListOf(NAME, min_items=1, single_ok=True), 'Links to change.', default='all links'),
    },
    'CAD.CONTEXT.WHERE_USED': {
        'assembly': P(OBJECT, 'Limit the report to references made in this assembly.', default='every assembly of the document'),
    },
    'CAD.CONTEXT.REPAIR': {
        'assembly': P(OBJECT, 'Native Assembly::AssemblyObject.', required=True),
        'host': P(NAME, 'Occurrence of the host part.', required=True),
        'name': P(NAME, 'The context link to repair.', required=True),
        'action': P(Enum(source='cad.context_edit:REPAIR_ACTIONS', case_insensitive=True), 'repoint follows another sibling / object / face; break keeps the geometry as independent.', required=True),
        'sibling': P(NAME, 'repoint: another sibling occurrence.', default='the link sibling'),
        'object': P(NAME, 'repoint: another object of the sibling part.', default='the link object'),
        'subelement': P(AnyOf(STRING, ListOf(STRING, min_items=1)), 'repoint: another face or edges.', default='the link sub-elements'),
    },
    'CAD.LOFT': {
        'auxiliary': P(OBJECT, "Centerline loft: auxiliary curve for mode='auxiliary' (as CAD.SWEEP)."),
        'binormal': P(Vector(NUMBER, 3), "Centerline loft: fixed binormal for mode='binormal' (as CAD.SWEEP)."),
        'frenet': P(BOOLEAN, 'Centerline loft: Frenet trihedron (as CAD.SWEEP).'),
        'guide_scale': P(Refused("a loft takes one guide; guide_scale belongs to CAD.SWEEP's two-guide form"),
                         'Not accepted by CAD.LOFT: a loft takes one guide; guide_scale belongs to CAD.SWEEP.'),
        'guide': P(AnyOf(DOTTED, OBJECT), 'Centerline loft: one guide curve (object or Obj.EdgeN) starting on the '
                   'first section; its distance from the centerline sets the scale law of the blended section '
                   '(as CAD.SWEEP). Use guides for a Gordon-surface loft.'),
        'mode': P(Enum(source='cad.sweep_laws:MODES', case_insensitive=True),
                  'Centerline loft: section orientation mode along the curve (as CAD.SWEEP).'),
        'profile_orientation': P(Enum(source='cad.sweep_ext:ORIENTATIONS'),
                                 'Centerline loft: sweep each section where it lies, or turned about its centre so '
                                 'its plane is normal to the centerline.',
                                 default="'as_drawn'"),
        'scale': P(AnyOf(Number(0, None, exclusive_min=True), ListOf(Vector(NUMBER, 2), min_items=2)),
                   'Centerline loft: scale law along the curve (as CAD.SWEEP).'),
        'transition': P(Enum(source='cad.features:SWEEP_TRANSITIONS'),
                        'Centerline loft: corner transition of the curve (as CAD.SWEEP).'),
        'centerline': P(OBJECT,
                        'Centreline curve the sections are placed along: the loft becomes a multi-section '
                        'sweep (sections keep their own orientation, so give them normal to the curve).',
                        default='None (plain loft)'),
        'check_compatibility': P(BOOLEAN,
                                 "Run OCCT's wire compatibility step (align the sections' edge count, orientation "
                                 'and start) before a plain loft; false lofts each section from its own start in '
                                 'the given order, which keeps a twisted loft valid when a parameter reverses its '
                                 'twist (BUG-2334).',
                                 default='True'),
        'closed': P(BOOLEAN, 'Close the loft back to the first section.', default='False'),
        'cut': P(OBJECT,
                 'Remove the result from this body instead of creating a separate solid.',
                 default='None (a separate solid)'),
        'interior': P(ListOf(Mapping({'section': INDEX, 'weight': NUMBER, 'face': DOTTED}, required=('section',), extra=False), min_items=1),
                      'Interior sections (1-based, not the first or last) the loft crosses normal to their plane '
                      "(tangency condition), or tangent to a face ('Obj.FaceN') the section lies on, with an "
                      'optional end-derivative weight.',
                      default='None (interior sections only interpolated)'),
        'merge_faces': P(BOOLEAN,
                         'Merge coplanar / co-surface faces left split by the construction (Part::Refine).',
                         default='False'),
        'seams': P(ListOf(DOTTED, min_items=2),
                   "One seam vertex ('Obj.VertexN') per section, in section order: each closed section's wire "
                   'restarts there, so the loft matches the picked vertices.',
                   default='None (each section starts where it was drawn)'),
        'end': P(_END,
                 'End condition of the loft at its last section: g0, normal, or tangent to a face '
                 "('Obj.FaceN') with an optional weight.",
                 default="'g0'"),
        'guide_tangents': P(_GUIDE_TANGENTS,
                            "Guided loft only: make the surface leave an outer guide tangent to a face: "
                            "{guide 'Obj.EdgeN' (the first or last guide), face 'Obj.FaceN', optional weight "
                            '(cross-derivative length as a multiple of the guide spacing, default 1)}. A profile '
                            "that does not lie in the face's tangent plane where it meets the guide is reported.",
                            default='None (guides only interpolated)'),
        'guides': P(_GUIDES,
                    "Guide curves ('Obj.EdgeN' or a one-edge object) for a Gordon-surface loft "
                    'through open sections.',
                    default='None (plain loft)'),
        'max_degree': P(Integer(2, 25),
                        'Maximum B-spline degree of the Part::Loft surface.',
                        default='Part::Loft default (5)'),
        'name': P(NAME, 'Name for the created loft feature.', default="'Loft'"),
        'normalize': P(Mapping({'tolerance': LENGTH, 'poles': INTEGER}, required=('tolerance',)),
                       'Re-fit every section to a common B-spline (same direction, seam and pole '
                       'count) within `tolerance`; poles 0 keeps single B-spline edges exact.',
                       default='None (sections used as given)'),
        'ruled': P(BOOLEAN, 'Build ruled (straight) faces between sections.', default='False'),
        'samples': P(Integer(2, 64),
                     'Interpolation points per span between crossings of the guided (Gordon) loft.',
                     default='8'),
        'sections': P(AnyOf(ListOf(OBJECT, min_items=2), ListOf(AnyOf(DOTTED, OBJECT), min_items=2)),
                      'Ordered loft sections: object names (wires/sketches), or edge references '
                      'when guides are given.'),
        'solid': P(BOOLEAN,
                   'Make a solid (sections must be closed wires).',
                   default='True (must be falsy with guides)'),
        'start': P(_END,
                   'End condition of the loft at its first section: g0, normal, or tangent to a '
                   "face ('Obj.FaceN') with an optional weight.",
                   default="'g0'"),
        'target': P(OBJECT,
                    'Existing Part::Loft to re-loft in place over normalized copies of its own '
                    'sections.',
                    default='None (create a new loft)'),
        'thin': P(LENGTH,
                  'Make a thin wall of this thickness instead of a solid: a closed section gives a '
                  'wall (outer minus inner loop), an open one a round-ended band, or a one-sided band with thin_side left / right. Start/end conditions, seams '
                  'and interior sections apply to each loop; non-planar sections offset the loft surface.',
                  default='None (solid)'),
        'thin_side': P(Enum(source='cad.feature_post:ALL_SIDES'),
                       'Which side of the section the thin wall lies on. A closed section: inside, outside or both. An open planar one: both (round-ended band), or left / right of its travel direction (one-sided band, square ends; seen from the positive side of the section plane).',
                       default="'both'"),
        'tolerance': P(LENGTH,
                       'Fit tolerance of the guided or start/end-conditioned loft.',
                       default='0.01 mm'),
        'twist': P(AnyOf(ANGLE, ListOf(Vector(AnyOf(NUMBER, ANGLE), 2), min_items=2)),
                   'Centerline loft: twist law along the curve, an end angle (linear from 0) or a table [[s, '
                   'angle], ...] from s=0 to s=1; the sections blend between the profiles as they turn.',
                   default='None (no twist)'),
        'twist_turns': P(NUMBER,
                         'Centerline loft: twist in whole and part turns (1 = 360 deg; negative turns the other '
                         'way); the same linear law as twist. Not with twist.',
                         default='None (no twist)'),
    },
    'CAD.MEASURE': {
        'density': P(AnyOf(NUMBER, STRING, Tagged("quantity", ("Quantity",), "a density Quantity (e.g. 7.85 g/cm3)")),
                     "Material density for mass properties: a number in kg/m3, text such as '7.85 "
                     "g/cm3', or a Quantity with a density unit.",
                     default="None (the target's ShapeMaterial density, else no mass properties)"),
        'entities': P(ListOf(AnyOf(OBJECT, DOTTED), min_items=1),
                      "'Obj' or 'Obj.FaceN'/'Obj.EdgeN'/'Obj.VertexN' references to measure instead of a whole "
                      'object: one or two for their sizes, distance and angle; three or more for the total length '
                      'of edges or the total area of faces (count, total_length_mm / total_area_mm2); three round picks '
                      'or vertices also give angle_about_deg, the angle of the first two about the third.',
                      default='None (whole-object measure of target)'),
        'material': P(STRING, "Material library name (e.g. 'Steel', 'Aluminium 6061'): its density feeds the mass "
                      "properties. An explicit density= wins.", default='None'),
        'mass': P(AnyOf(NUMBER, STRING, Tagged("quantity", ("Quantity",), "a mass Quantity (e.g. 2.5 kg)")),
                  "Known mass of the part (kg as a number, text such as '2.5 kg', or a Quantity): overrides"
                  ' density and material, so the inertia matches a weighed part.',
                  default='None (mass from density)'),
        'project_on': P(_PROJECT_PLANE,
                        "Two entities: also report their closest-point distance projected on this plane: XY, XZ, YZ, a"
                        " planar face 'Obj.FaceN', or a normal [x, y, z].",
                        default='None'),
        'quantities': P(ListOf(Enum(source='cad.handlers:MEASURE_QUANTITIES', case_insensitive=True)),
                        'Which quantities to report.',
                        default='None (all quantities)'),
        'section_offset': P(LENGTH, 'Shift of the section plane along its normal.', default='0 mm'),
        'section_plane': P(_PROJECT_PLANE,
                           "Report the cross-section the plane cuts through the target: XY, XZ, YZ, a planar face"
                           " 'Obj.FaceN', or a normal [x, y, z] (area, perimeter, centroid, second moments).",
                           default='None'),
        'target': P(OBJECT,
                    'Object whose volume, area, topology counts, bounds and mass properties are '
                    'measured.'),
    },
    'CAD.MIRROR': {
        'base': P(OBJECT, 'Solid, Body or Body feature to mirror.', required=True),
        'fuse': P(BOOLEAN, 'Also fuse the original and the mirror into a MultiFuse.', default='False'),
        'name': P(NAME,
                  'Name for the created mirror feature.',
                  default="'Mirror' ('Mirrored' in a Body)"),
        'pivot': P(Vector(LENGTH, 3),
                   'A point on the mirror plane for XY/XZ/YZ outside a Body (the plane then passes'
                   ' through it).',
                   default='origin'),
        'plane': P(AnyOf(Enum(source='cad.features:MIRROR_PLANES', case_insensitive=True), OBJECT, DOTTED),
                   'Mirror plane: an origin plane, a datum plane object, or a planar face '
                   "'Obj.FaceN'.",
                   default="'XY'"),
        'scope': P(Enum(source='cad.features:MIRROR_SCOPES', case_insensitive=True),
                   'auto: the picked feature in a Body, else the whole solid; features: only that feature of a Body;'
                   ' bodies: the whole solid (a Body mirrors its whole shape).',
                   default="'auto'"),
    },
    'CAD.OBJECT.RENAME': {
        'comment': P(TEXT, 'Free-text comment (the object Label2, shown as the tree tooltip).',
                     default='None (comment unchanged)'),
        'label': P(NAME, 'New label; unique in the document, the internal Name is kept.',
                   default='None (label unchanged)'),
        'object': P(OBJECT, 'Object to rename or comment.', required=True),
    },
    'CAD.PAD': {
        'angle2': P(_ANGLE2_2, "Not accepted by CAD.PAD: a pad's second size is length2."),
        'axis': P(Refused("a pad extrudes along its profile's normal (use direction); axis is a revolve's"),
                  "Not accepted by CAD.PAD: a pad extrudes along its profile's normal (use "
                  "direction); axis is a revolve's."),
        'axis_base': P(Refused("a pad has no revolve axis; axis_base is a revolve's"),
                       "Not accepted by CAD.PAD: a pad has no revolve axis; axis_base is a revolve's."),
        'base': P(OBJECT,
                  'Existing solid or Body the pad is added to (a Part solid is adopted as a new '
                  "Body's BaseFeature).",
                  default='None (stand-alone Part::Extrusion unless another key asks for a Body)'),
        'body': P(AnyOf(OBJECT, BOOLEAN),
                  'PartDesign Body to put the pad in: a Body name, or True to use or create one. Left out, the feature goes into a Body as the Hole/Pad/Pocket tools do (BUG-3023); body=False keeps the Part result.',
                  default='None (a Body when the profile can go in one, else Part::Extrusion)'),
        'depth2': P(_ANGLE2_2, "Not accepted by CAD.PAD: a pad's second size is length2."),
        'direction': P(_DIRECTION,
                       "Direction the pad runs: an axis ('X', '-Y'), a straight edge 'Obj.EdgeN', a planar face 'Obj.FaceN' (its "
                       "normal), a datum line, [x, y, z], or 'normal' (the profile's own normal). The size is measured along it.",
                       default="'normal' (along the profile normal)"),
        'end_condition': P(_END_CONDITION,
                           'How far the pad extends: dimension (length), symmetric, two_sides, '
                           'through_all, up_to_first/next/last, or up_to_face.',
                           default="'dimension'"),
        'groove': P(BOOLEAN,
                    'Has no groove meaning on CAD.PAD; a truthy value only forces the PartDesign '
                    'Body path.',
                    default='False'),
        'length': P(LENGTH,
                    'Pad length in mm along the profile normal (first side).',
                    default="Body path: the PartDesign Pad's own default Length"),
        'length2': P(LENGTH, 'Second-side pad length in mm for end_condition=two_sides.'),
        'merge': P(BOOLEAN,
                   'Merge the pad into the base/Body (default). False makes the pad its own new Body and '
                   'leaves the base untouched.',
                   default='True'),
        'name': P(NAME, 'Name of the created Part::Extrusion or PartDesign::Pad.', default="'Pad'"),
        'profile': P(OBJECT, 'Closed sketch or profile to extrude.', required=True),
        'profile_faces': P(ListOf(INDEX, min_items=1),
                           "1-based regions of the profile to extrude: faces of a region surface "
                           "(CAD.SKETCH.REGION.SYNC), or of the sketch's derived <Sketch>_Surface. Builds a "
                           'PartDesign Pad on a shape binder of just those regions.',
                           default='None (the whole closed profile)'),
        'reversed': P(BOOLEAN,
                      'Reverse the pad direction.',
                      default='None (feature default, not reversed)'),
        'start_offset': P(LENGTH,
                          'Start the feature this far from the profile plane, along its normal (SolidWorks "Offset from surface"). '
                          'Builds a derived profile sketch in the Body that follows the source sketch.',
                          default='None (0, starts on the profile)'),
        'symmetric': P(BOOLEAN, 'Extrude symmetrically about the profile plane.', default='False'),
        'taper': P(ANGLE,
                   'Taper angle of the pad side walls: positive widens the pad away from the profile, negative '
                   'narrows it (the opposite of DIRECT.PULL). A hole in the profile widens and narrows with it.',
                   default='None (no taper)'),
        'taper2': P(ANGLE,
                    "Second side's taper angle for end_condition='two_sides'; same sign as taper: positive "
                    'widens that side away from the profile.',
                    default='None (no taper)'),
        'thin': P(BOOLEAN,
                  'Thin feature: build a wall of thin_thickness from the profile instead of a solid '
                  'fill (a derived sketch in the Body; it does not follow later edits of the source sketch).',
                  default='False'),
        'thin_side': P(Enum(source='cad.solid_edit:_THIN_SIDES', case_insensitive=True),
                       'Which side of the profile the thin wall grows: inside, outside or both (centred; '
                       'the only choice for an open profile).',
                       default="'inside'"),
        'thin_thickness': P(LENGTH, 'Wall thickness of a thin feature (required with thin=true).'),
        'up_to_body': P(OBJECT,
                        "Body (or solid) that bounds the feature for end_condition='up_to_body': the "
                        'distance to its nearest surface is fixed as the length (a warning says so).'),
        'up_to_face': P(AnyOf(DOTTED, Vector(STRING, 2)),
                        "Face the pad runs up to: 'Object.FaceN' or [object, 'FaceN']."),
        'up_to_offset': P(LENGTH,
                          "Offset from the up-to limit (face, vertex or body); positive runs past it, negative stops short.",
                          default='None (0)'),
        'up_to_vertex': P(AnyOf(DOTTED, Vector(STRING, 2)),
                          "Vertex that bounds the feature for end_condition='up_to_vertex': 'Object.VertexN' "
                          "or [object, 'VertexN']. In the same Body the limit follows the vertex.",
                          default='None'),
        'scope': P(Refused('scope is a pocket option (which Bodies it cuts)'),
                  'Not accepted by CAD.PAD: scope is a pocket option (which Bodies it cuts).'),
    },
    'CAD.PART.METADATA.SET': {
        'description': P(TEXT, 'BOM description of the part.', default='None (unchanged)'),
        'fidelity': P(AnyOf(Enum(source='cad.assembly_operations:FIDELITY_TAGS'), String('an empty string (clears the tag)', pattern=r'^\s*$')),
                      'What the part geometry is good for (BOM fidelity tag).',
                      default='None (unchanged)'),
        'mass_source': P(NEW_NAME,
                         "Where the part's mass figure comes from (BOM column).",
                         default='None (unchanged)'),
        'material': P(NAME, 'BOM material of the part.', default='None (unchanged)'),
        'objects': P(OBJECTS,
                     'Parts (or link occurrences, which write to the part they link) to tag.',
                     required=True),
        'part_number': P(NAME, 'BOM part number.', default='None (unchanged)'),
        'revision': P(NAME, 'BOM revision of the part.', default='None (unchanged)'),
    },
    'CAD.PART.PROPERTIES.SET': {
        'apply_appearance': P(BOOLEAN,
                              "Show the library material's colour on the part's bodies (needs a library "
                              "material).",
                              default='False'),
        'custom': P(MAPPING,
                    'Custom property table {name: text} merged into the part; an empty text deletes '
                    'that name.',
                    default='None (unchanged)'),
        'description': P(TEXT, 'BOM description of the part (as CAD.PART.METADATA.SET).', default='None (unchanged)'),
        'fidelity': P(AnyOf(Enum(source='cad.assembly_operations:FIDELITY_TAGS'), String('an empty string (clears the tag)', pattern=r'^\s*$')),
                      'BOM fidelity tag (as CAD.PART.METADATA.SET).', default='None (unchanged)'),
        'mass_source': P(NEW_NAME, 'BOM mass-source column (as CAD.PART.METADATA.SET).', default='None (unchanged)'),
        'part_number': P(NAME, 'BOM part number (as CAD.PART.METADATA.SET).', default='None (unchanged)'),
        'revision': P(NAME, 'BOM revision (as CAD.PART.METADATA.SET).', default='None (unchanged)'),
        'density': P(NUMBER, 'Density in kg/m^3 (0 clears it); overrides the library value.',
                     default='None (the library density of material, else unchanged)'),
        'material': P(NAME,
                      'Material name; a built-in library name also sets the density (kg/m^3) and the '
                      'library colour.',
                      default='None (unchanged)'),
        'objects': P(OBJECTS,
                     'Parts (or link occurrences, which write to the part they link).',
                     required=True),
    },
    'CAD.PATTERN.CIRCULAR': {
        'angle': P(ANGLE,
                   'Total sweep of the polar pattern; 360 spreads copies evenly, less puts the '
                   'last copy at this angle.',
                   default='360 deg'),
        'axis': P(_AXIS_2,
                  "Rotation axis: X/Y/Z (through centre), a straight or circular edge 'Obj.EdgeN' (or [Obj, "
                  "'EdgeN']), or outside a Body a cylindrical face 'Obj.FaceN' (its axis).",
                  default="'Z'"),
        'axis2': P(Refused('a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR'),
                  "Not accepted by CAD.PATTERN.CIRCULAR: a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR."),
        'count2': P(Refused('a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR'),
                   "Not accepted by CAD.PATTERN.CIRCULAR: a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR."),
        'spacing': P(Refused('a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR'),
                    "Not accepted by CAD.PATTERN.CIRCULAR: a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR."),
        'spacing2': P(Refused('a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR'),
                     "Not accepted by CAD.PATTERN.CIRCULAR: a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR."),
        'spacings': P(Refused('a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR'),
                     "Not accepted by CAD.PATTERN.CIRCULAR: a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR."),
        'spacings2': P(Refused('a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR'),
                      "Not accepted by CAD.PATTERN.CIRCULAR: a circular pattern spaces its copies by count and angle; the grid and variable-spacing keys belong to CAD.PATTERN.LINEAR."),
        'up_to': P(AnyOf(OBJECT, DOTTED),
                   "Reference ('Obj.FaceN', 'Obj.VertexN' or an object) that ends the pattern: as many instances "
                   "angle_spacing apart as fit between the seed and it, turning about the axis (replaces count).",
                   default='None (count sets the instances)'),
        'angle_spacing': P(ANGLE, 'Angle between instances when up_to sets the count.', default='None'),
        'base': P(OBJECT, 'Solid, Body or Body feature to pattern.', required=True),
        'centre': P(Vector(LENGTH, 3),
                    'Point the axis passes through (outside a Body).',
                    default='[0, 0, 0] mm'),
        'faces': P(INDICES, '1-based faces of base whose enclosed volume (a boss or pocket) is patterned instead of the whole solid.',
                   default='a Body feature: what it added or removed; else the whole solid'),
        'feature': P(STRING, 'With faces: auto decides boss (material, fused) or pocket (empty space, cut) from the volume; give boss or pocket to state it.',
                     default="'auto'"),
        'count': P(Integer(2, 10000, quantity_ok=True),
                   'Number of instances including the original (not needed with up_to).'),
        'name': P(NAME,
                  'Name for the created pattern feature.',
                  default="'CircularPattern' ('PolarPattern' in a Body)"),
        'skip': P(AnyOf(STRING, ListOf(Integer(1, None, quantity_ok=True))),
                  "Instance numbers to leave out (the seed, 0, stays), e.g. '2, 5-7' or [2, 5]. Numbered from the seed.",
                  default='none'),
    },
    'CAD.PATTERN.DRIVEN': {
        'align': P(BOOLEAN, 'Curve driver: turn each instance to follow the curve tangent.', default='False'),
        'axis': P(_AXIS_2, 'Fill driver: the in-plane direction of the grid rows.', default="'X'"),
        'base': P(OBJECT, 'Solid, Body or Body feature to pattern.', required=True),
        'count': P(Integer(2, 10000, quantity_ok=True), 'Curve driver: instances along the curve (seed at its start).'),
        'driver': P(Enum(source='cad.pattern_ext:DRIVERS', case_insensitive=True),
                    'What places the instances: curve (equally spaced along it), points (at the vertices of a'
                    ' sketch/object or a points list), table (offsets from the seed) or fill (a grid over a planar face).',
                    required=True),
        'faces': P(INDICES, '1-based faces of base whose enclosed volume (a boss or pocket) is patterned instead of the whole solid.',
                   default='a Body feature: what it added or removed; else the whole solid'),
        'feature': P(STRING, 'With faces: auto decides boss (material, fused) or pocket (empty space, cut) from the volume; give boss or pocket to state it.',
                     default="'auto'"),
        'layout': P(Enum(source='cad.pattern_ext:LAYOUTS', case_insensitive=True), 'Fill driver: square grid or staggered (hex) rows.',
                    default="'square'"),
        'margin': P(LENGTH, 'Fill driver: keep instances this far inside the face outline.', default='0'),
        'name': P(NAME, 'Name for the created pattern feature.', default="'DrivenPattern'"),
        'points': P(ListOf(Vector(LENGTH, 3), min_items=1), 'Points driver: explicit points [[x, y, z], ...] the seed centre moves to.'),
        'reference': P(AnyOf(OBJECT, DOTTED),
                       "Curve driver: the curve ('Obj' or 'Obj.EdgeN'); points driver: a sketch/object whose vertices are"
                       " the points; fill driver: the planar face 'Obj.FaceN'."),
        'skip': P(AnyOf(STRING, ListOf(Integer(1, None, quantity_ok=True))),
                  "Instance numbers to leave out, e.g. '2, 5-7' or [2, 5].", default='none'),
        'spacing': P(LENGTH, 'Fill driver: distance between grid positions.'),
        'table': P(ListOf(ListOf(AnyOf(LENGTH, ANGLE, text='a length (dx, dy, dz) or an angle (the optional fourth value, rotation about Z)'), min_items=3, max_items=4), min_items=1),  # BUG-265: typed (was Opaque)
                   'Table driver: rows [dx, dy, dz(, rotation)] from the seed.'),
    },
    'CAD.PATTERN.LINEAR': {
        'angle_spacing': P(Refused('a linear pattern steps by spacing; angle_spacing with up_to belongs to CAD.PATTERN.CIRCULAR'),
                        'Not accepted by CAD.PATTERN.LINEAR: a linear pattern steps by spacing; angle_spacing with up_to belongs to CAD.PATTERN.CIRCULAR.'),
        'axis': P(_AXIS_2,
                  "Pattern direction: X/Y/Z or a straight edge 'Obj.EdgeN' (or [Obj, 'EdgeN']).",
                  default="'X'"),
        'axis2': P(_AXIS_2,
                   "Second pattern direction (a grid), not parallel to axis; with count2/spacing2.",
                   default="'Y' when count2 or spacing2 is given"),
        'angle': P(Refused('a linear pattern steps by spacing; the sweep angle and the centre point belong to CAD.PATTERN.CIRCULAR'),
                  "Not accepted by CAD.PATTERN.LINEAR: a linear pattern steps by spacing; the sweep angle and the centre point belong to CAD.PATTERN.CIRCULAR."),
        'centre': P(Refused('a linear pattern steps by spacing; the sweep angle and the centre point belong to CAD.PATTERN.CIRCULAR'),
                   "Not accepted by CAD.PATTERN.LINEAR: a linear pattern steps by spacing; the sweep angle and the centre point belong to CAD.PATTERN.CIRCULAR."),
        'base': P(OBJECT, 'Solid, Body or Body feature to pattern.', required=True),
        'count': P(Integer(1, 10000, quantity_ok=True),
                   'Number of instances including the original (not needed with up_to or spacings).'),
        'count2': P(Integer(1, 10000, quantity_ok=True),
                    'Instances in the second direction (needs spacing2 or spacings2).'),
        'faces': P(INDICES, '1-based faces of base whose enclosed volume (a boss or pocket) is patterned instead of the whole solid.',
                   default='a Body feature: what it added or removed; else the whole solid'),
        'feature': P(STRING, 'With faces: auto decides boss (material, fused) or pocket (empty space, cut) from the volume; give boss or pocket to state it.',
                     default="'auto'"),
        'name': P(NAME, 'Name for the created pattern feature.', default="'LinearPattern'"),
        'skip': P(AnyOf(STRING, ListOf(Integer(1, None, quantity_ok=True))),
                  "Instance numbers to leave out (the seed, 0, stays), e.g. '2, 5-7' or [2, 5]. Numbered from the seed.",
                  default='none'),
        'spacing': P(LENGTH, 'Distance between consecutive instances along the axis.', required=True),
        'spacing2': P(LENGTH, 'Distance between instances in the second direction.'),
        'spacings': P(ListOf(LENGTH, min_items=1),
                      'Variable spacing: the distance between each successive pair of instances (count-1 values).'),
        'spacings2': P(ListOf(LENGTH, min_items=1), 'Variable spacing in the second direction.'),
        'up_to': P(AnyOf(OBJECT, DOTTED),
                   "Pattern up to a reference ('Obj', 'Obj.FaceN' plane, 'Obj.VertexN'): the count is the number of"
                   ' instances that fit before it at spacing (live).'),
    },
    'CAD.POCKET': {
        'angle2': P(_ANGLE2_3, "Not accepted by CAD.POCKET: a pocket's second size is depth2."),
        'axis': P(Refused("a pocket cuts along its profile's normal; axis is a revolve's"),
                  "Not accepted by CAD.POCKET: a pocket cuts along its profile's normal; axis is a"
                  " revolve's."),
        'axis_base': P(Refused("a pocket has no revolve axis; axis_base is a revolve's"),
                       "Not accepted by CAD.POCKET: a pocket has no revolve axis; axis_base is a revolve's."),
        'base': P(OBJECT, 'Solid (or Body / Body feature) to cut the pocket from.', required=True),
        'body': P(AnyOf(OBJECT, BOOLEAN),
                  'PartDesign Body to build the Pocket in, or true to use/create a Body for the '
                  'base. Left out, the feature goes into a Body as the Hole/Pad/Pocket tools do (BUG-3023); body=False keeps the Part result.',
                  default='None (a Body when the profile can go in one, else the Part extrude-and-cut)'),
        'depth': P(LENGTH, 'Pocket depth along the profile normal.'),
        'depth2': P(LENGTH, "Second-side depth for end_condition='two_sides'.", default='None'),
        'direction': P(_DIRECTION,
                       "Direction the pocket runs: an axis ('X', '-Y'), a straight edge 'Obj.EdgeN', a planar face 'Obj.FaceN' (its "
                       "normal), a datum line, [x, y, z], or 'normal' (the profile's own normal). The size is measured along it.",
                       default="'normal' (along the profile normal)"),
        'end_condition': P(Enum(source=('cad.partdesign:_DIMENSION', "cad.partdesign:_TYPES['pocket']"), extra=('symmetric', 'mid_plane'), case_insensitive=True),
                           'How the pocket depth is bounded: dimension, symmetric, two_sides, through_all, up_to_first/next/last, up_to_face, up_to_vertex or up_to_body.',
                           default="'dimension'"),
        'groove': P(BOOLEAN,
                    'Accepted shared PartDesign key; for CAD.POCKET a truthy value only forces the'
                    ' PartDesign Body path (no Groove is built).',
                    default='False'),
        'length2': P(_ANGLE2_3, "Not accepted by CAD.POCKET: a pocket's second size is depth2."),
        'name': P(NAME, 'Name for the created Pocket feature.', default="'Pocket'"),
        'profile': P(OBJECT, 'Closed sketch/wire to extrude and cut.', required=True),
        'profile_faces': P(_PROFILE_FACES,
                        'Not accepted by CAD.POCKET: picking sketch regions (profile_faces) is a Pad option of CAD.PAD and DIRECT.PULL.SKETCH_REGION.'),
        'reversed': P(BOOLEAN,
                      'Cut in the opposite direction of the profile normal.',
                      default='True on the Part path; the PartDesign feature default (False) on the Body path'),
        'scope': P(AnyOf(Enum(('all',)), OBJECT, ListOf(OBJECT)),
                   "Bodies the pocket cuts: 'all', or the Body/solid names. Absent cuts base only. A "
                   'scoped pocket is one tool Body plus a Boolean Cut in each target; it takes '
                   'dimension, symmetric, two_sides or through_all depths.',
                   default='None (base only)'),
        'start_offset': P(LENGTH,
                          'Start the feature this far from the profile plane, along its normal (SolidWorks "Offset from surface"). '
                          'Builds a derived profile sketch in the Body that follows the source sketch.',
                          default='None (0, starts on the profile)'),
        'symmetric': P(BOOLEAN, 'Cut symmetrically about the profile plane.', default='False'),
        'taper': P(ANGLE,
                   'Taper (draft) angle of the pocket walls: positive widens the pocket away from the profile (an '
                   'undercut), negative narrows it towards the floor (the opposite of DIRECT.PULL). An island in '
                   'the profile widens and narrows with it.',
                   default='None (no taper)'),
        'taper2': P(ANGLE,
                    "Second side's taper angle for end_condition='two_sides'; same sign as taper: positive "
                    'widens that side away from the profile.',
                    default='None (no taper)'),
        'thin': P(BOOLEAN,
                  'Thin feature: build a wall of thin_thickness from the profile instead of a solid '
                  'fill (a derived sketch in the Body; it does not follow later edits of the source sketch).',
                  default='False'),
        'thin_side': P(Enum(source='cad.solid_edit:_THIN_SIDES', case_insensitive=True),
                       'Which side of the profile the thin wall grows: inside, outside or both (centred; '
                       'the only choice for an open profile).',
                       default="'inside'"),
        'thin_thickness': P(LENGTH, 'Wall thickness of a thin feature (required with thin=true).'),
        'up_to_body': P(OBJECT,
                        "Body (or solid) that bounds the feature for end_condition='up_to_body': the "
                        'distance to its nearest surface is fixed as the length (a warning says so).'),
        'up_to_face': P(AnyOf(DOTTED, Vector(STRING, 2)),
                        "Face that bounds the pocket for end_condition='up_to_face' ('Obj.FaceN' "
                        "or [Obj, 'FaceN']).",
                        default='None'),
        'up_to_offset': P(LENGTH,
                          "Offset from the up-to limit (face, vertex or body); positive runs past it, negative stops short.",
                          default='None (0)'),
        'up_to_vertex': P(AnyOf(DOTTED, Vector(STRING, 2)),
                          "Vertex that bounds the feature for end_condition='up_to_vertex': 'Object.VertexN' "
                          "or [object, 'VertexN']. In the same Body the limit follows the vertex.",
                          default='None'),
        'merge': P(Refused('merge is a pad option (merge the result into the base)'),
                  'Not accepted by CAD.POCKET: merge is a pad option (merge the result into the base).'),
    },
    'CAD.PRIMITIVE.CREATE': {
        'angle': P(ANGLE,
                   "Sweep angle in degrees of a cylinder, cone, sphere or torus (the primitive's "
                   'Angle).',
                   default='None (FoamCAD default 360 deg)'),
        'axis': P(Enum(source='cad.handlers:_AXIS_VECTORS', case_insensitive=True),
                  "Global axis the primitive's rotation turns about.",
                  default="'Z'"),
        'height': P(LENGTH,
                    'Height in mm of the primitive; used by box, cylinder, cone.',
                    default='None (FoamCAD primitive default)'),
        'kind': P(Enum(source='cad.handlers:_PRIMITIVES', case_insensitive=True),
                  'Primitive solid to create.',
                  required=True),
        'length': P(LENGTH,
                    'Length (X size) in mm of the primitive; used by box.',
                    default='None (FoamCAD primitive default)'),
        'name': P(NAME, 'Name of the created primitive.', default="kind capitalised (e.g. 'Box')"),
        'position': P(Vector(LENGTH, 3),
                      'Placement base [x, y, z] of the primitive.',
                      default='origin'),
        'radius': P(LENGTH,
                    'Radius in mm of the primitive; used by cylinder, sphere.',
                    default='None (FoamCAD primitive default)'),
        'radius1': P(LENGTH,
                     'First radius in mm (cone base / torus major radius) of the primitive; used '
                     'by cone, torus.',
                     default='None (FoamCAD primitive default)'),
        'radius2': P(LENGTH,
                     'Second radius in mm (cone top / torus minor radius) of the primitive; used '
                     'by cone, torus.',
                     default='None (FoamCAD primitive default)'),
        'reference': P(OBJECT,
                       "Object whose placement the primitive's placement is taken relative to.",
                       default='None (global frame)'),
        'rotation': P(ANGLE, 'Rotation in degrees about axis.', default='None (no rotation)'),
        'width': P(LENGTH,
                   'Width (Y size) in mm of the primitive; used by box.',
                   default='None (FoamCAD primitive default)'),
    },
    'CAD.REFERENCE.IMAGE': {
        'file': P(PATH,
                  'Image file (PNG, JPEG or BMP) to place as an underlay, or to swap into the '
                  'edited one.'),
        'height': P(LENGTH,
                    'Underlay height (picture y) in the plane; with only one side given the aspect'
                    ' is kept.',
                    default="from the picture's pixel size (1 px = 1 mm) or the current aspect"),
        'lock': P(BOOLEAN,
                  'Lock the underlay (refuses moves, not pickable).',
                  default='False on create; unchanged on edit'),
        'name': P(NAME, 'Name for a new underlay.', default="'Underlay'"),
        'offset': P(LENGTH,
                    "Distance of the underlay along its plane's normal.",
                    default='0 mm on create; unchanged on edit'),
        'opacity': P(Number(0, 1),
                     'Underlay opacity, 0 (hidden) to 1.',
                     default='0.5 on create; unchanged on edit'),
        'plane': P(Enum(source='cad.reference_image:PLANES', case_insensitive=True),
                   'Origin plane the underlay lies on.',
                   default="'XY' on create; the current plane on edit"),
        'scale': P(Mapping({'points': ListOf(Vector(LENGTH, 3), min_items=2), 'distance': LENGTH}, required=('points', 'distance'), extra=False),
                   'Calibrate: scale the underlay about points[0] so the distance between the two '
                   'points becomes `distance`.',
                   default='None'),
        'target': P(OBJECT,
                    'Existing Image::ImagePlane underlay to edit.',
                    default='None (create a new underlay)'),
        'width': P(LENGTH,
                   'Underlay width (picture x) in the plane; with only one side given the aspect '
                   'is kept.',
                   default="from the picture's pixel size (1 px = 1 mm) or the current aspect"),
    },
    'CAD.RIB': {
        'base': P(OBJECT, 'Solid, Body or feature the rib is grown onto.', required=True),
        'direction': P(Enum(source='cad.rib:DIRECTIONS', case_insensitive=True),
                       'parallel: the web lies along the sketch plane (thickness along the sketch normal, grown in-plane'
                       ' toward the part); normal: thickness in the profile plane, grown along the sketch normal.',
                       default="'parallel'"),
        'draft': P(ANGLE, 'Draft of each web wall, 0..30 deg: the web is thicker toward the part.', default='0 deg'),
        'extend': P(BOOLEAN, 'Extend the profile ends along their tangents so the rib reaches the part.',
                    default='True'),
        'flip': P(BOOLEAN, 'Grow the rib the other way (the side that meets the part first is the default).',
                  default='False'),
        'name': P(NAME, 'Name for the ribbed result.', default="'Rib'"),
        'profile': P(AnyOf(OBJECT, DOTTED), "Open curve: a sketch, curve object, or 'Obj.EdgeN'.", required=True),
        'side': P(Enum(source='cad.rib:SIDES', case_insensitive=True),
                  'Which side of the profile the thickness lies on: both (symmetric), one (parallel: the sketch-normal side;'
                  ' normal: the left of the profile, start to end, seen down the sketch normal), reverse (the other side).', default="'both'"),
        'thickness': P(POSITIVE_LENGTH, 'Web thickness.', required=True),
    },
    'CAD.SCALE': {
        'about': P(AnyOf(Enum(source='cad.scale_feature:ABOUT', case_insensitive=True), Vector(LENGTH, 3), DOTTED,
                         OBJECT),
                   "The fixed point: origin, centre_of_mass, bounding_box_centre, a point [x, y, z], a picked "
                   "'Obj.VertexN', or a datum coordinate system (its origin; factors act along its axes).",
                   default="'origin'"),
        'copy': P(BOOLEAN, 'Keep the original bodies visible (they are hidden after the scale by default).',
                  default='False'),
        'factor': P(Number(0, None, exclusive_min=True), 'Uniform scale factor (> 0; a negative one would mirror: use CAD.MIRROR); keeps analytic faces analytic.'),
        'factors': P(Vector(Number(0, None, exclusive_min=True), 3),
                     'Per-axis factors [fx, fy, fz] along the world axes; faces become B-splines.'),
        'name': P(NAME, 'Name for the scaled result (one target); several targets are named <Target>_Scaled.',
                  default="'<Target>_Scaled'"),
        'target': P(OBJECTS, 'Body or bodies to scale (scaled about one common fixed point).', required=True),
    },
    'CAD.THREAD': {
        'cosmetic': P(BOOLEAN, 'Record the thread for drawings only (cosmetic_thread edges); the geometry is not changed.',
                      default='False'),
        'face': P(DOTTED, "The cylinder face to thread (whole or partial): a rod or boss (external) or a hole (internal), 'Obj.FaceN'.",
                  required=True),
        'from_end': P(AnyOf(Enum(source='cad.thread_feature:FROM_ENDS', case_insensitive=True), DOTTED),
                      "Which end the thread starts from: start (low end of the cylinder axis), end, or a circular edge 'Obj.EdgeN'.",
                      default="'start'"),
        'hand': P(Enum(source='cad.thread_feature:HANDS', case_insensitive=True), 'Right- or left-hand helix.',
                  default="'right'"),
        'length': P(POSITIVE_LENGTH, 'Threaded length from the starting end.', default='the whole face'),
        'name': P(NAME, 'Name for the threaded result.', default="'<Object>_Threaded'"),
        'pitch': P(POSITIVE_LENGTH, 'Pitch override (fine thread); default from the designation (ISO coarse, UNC).'),
        'runout': P(LENGTH, 'Run-out at the far end: the groove depth tapers to zero over this much of the length.',
                    default='0 mm (cut square)'),
        'size': P(STRING, "Designation: 'M8', 'M8x1.25', '1/4-20' or '1/4' (UNC coarse); default: the ISO coarse thread "
                          "matching the face diameter."),
        'tolerance_class': P(STRING, "ISO 965 tolerance class recorded in the designation: '6g' (external), '6H' "
                                     "(internal)...", default='None'),
    },
    'CAD.DOME': {
        'continuous': P(BOOLEAN, 'Non-circular outlines: leave the outline tangent to the side faces (elliptical sections) instead '
                                 'of the spherical-cap sections.', default='False'),
        'elliptical': P(BOOLEAN, 'Half-ellipsoid dome (tangent to the side wall) instead of a spherical cap.', default='False'),
        'face': P(DOTTED, "The planar face to dome (no holes), 'Obj.FaceN'.", required=True),
        'height': P(POSITIVE_LENGTH, 'Dome height above the face (depth of the dent with reverse).', required=True),
        'name': P(NAME, 'Name for the domed result.', default="'<Object>_Dome'"),
        'reverse': P(BOOLEAN, 'Press the dome into the part (a dent) instead of raising it.', default='False'),
    },
    'CAD.SPLIT_LINE': {
        'direction': P(AnyOf(STRING, Vector(NUMBER, 3)),
                       'Projection / view direction: X, Y, Z (signed) or [x, y, z]. project: default the sketch normal turned towards '
                       'the part; silhouette: default Z.'),
        'faces': P(ListOf(AnyOf(INDEX, _FACE_REF), min_items=1, single_ok=True),
                   "Restrict the split to these faces of target: 1-based face indices or 'Target.FaceN' references, "
                   "one alone or a list; default every face of the target."),
        'mode': P(Enum(source='cad.split_line:MODES', case_insensitive=True),
                  'project a sketch or curve onto the faces, intersect with a plane / face / body, or silhouette (the parting line seen along direction).',
                  default="'project'"),
        'name': P(NAME, 'Name for the split result.', default="'<Target>_Split'"),
        'offset': P(LENGTH, 'intersect with plane: signed distance of the plane from the origin along its normal.', default='0 mm'),
        'plane': P(Enum(source='cad.split_line:PLANES', case_insensitive=True), 'intersect: cut with the XY, XZ or YZ plane (see offset).'),
        'target': P(OBJECT, 'Solid or Body whose faces are split.', required=True),
        'through': P(BOOLEAN, 'project: also imprint on the faces turned away from the viewer.', default='False'),
        'tool': P(AnyOf(OBJECT, DOTTED), "project: sketch or curve ('Obj' or 'Obj.EdgeN'); intersect: a face 'Obj.FaceN', surface or body."),
    },
    'CAD.WRAP': {
        'angle': P(ANGLE, 'Turn the pattern about the cylinder / cone axis (cylinder and cone faces only).', default='0 deg'),
        'base': P(OBJECT, 'Solid the face belongs to (optional; the face reference names it).'),
        'depth': P(POSITIVE_LENGTH, 'Emboss height or deboss depth, normal to the surface (not used by scribe).'),
        'face': P(DOTTED, "The face to wrap onto (cylinder, cone, plane isometric; sphere and free-form stretched, reported), 'Obj.FaceN'.", required=True),
        'mode': P(Enum(source='cad.wrap:MODES', case_insensitive=True),
                  'emboss: raise the pattern; deboss: cut it in; scribe: only split the face along it.', default="'emboss'"),
        'name': P(NAME, 'Name for the wrapped result.', default="'<Object>_Wrap'"),
        'sketch': P(OBJECT, 'Flat sketch to wrap: closed outlines (inner loops are holes) for emboss / deboss, any curves for scribe. '
                            'Its plane must be parallel to the axis (cylinder, cone) or to the face (plane).', required=True),
    },
    'CAD.BOUNDARY.BOSS': {
        'boundaries': P(OBJECTS, 'mode=boundaries: closed loops, one per face of the solid (planar loops become planar faces, '
                                 'others are filled); shared edges must coincide.'),
        'guide_tolerance': P(LENGTH, 'Largest distance a guide may be from the lofted solid before the operation is refused.',
                             default='0.01 mm'),
        'guides': P(OBJECTS, 'Curves that should run along the result; they are verified (deviation reported), not interpolated.'),
        'mode': P(Enum(source='cad.boundary_boss:MODES', case_insensitive=True),
                  'sections: loft a solid through closed sections; boundaries: close a solid from boundary loops.',
                  default="'sections'"),
        'name': P(NAME, 'Name for the result.', default="'BoundaryBoss'"),
        'result': P(Enum(source='cad.boundary_boss:RESULTS', case_insensitive=True),
                    'base: a new solid; boss: fuse into target; cut: remove from target.', default="'base'"),
        'ruled': P(BOOLEAN, 'Straight segments between sections instead of a smooth loft.', default='False'),
        'sections': P(OBJECTS, 'mode=sections: two or more closed, planar section profiles (sketches or wires), in order.'),
        'target': P(OBJECT, 'Solid the boss is fused into or the cut is taken from (result=boss or cut).'),
    },
    'CAD.RELATION.CREATE': {
        'along': P(OBJECT, "kind=tangent: a feature (Part revolve, extrude or loft) whose axis direction the curve's end "
                           "follows; or give direction.", default='None'),
        'curve': P(OBJECT, 'kind=tangent: the interpolating spline (CAD.CURVE.CREATE kind spline with points).'),
        'direction': P(AnyOf(Enum(source='cad.feature_relations:DIRECTIONS', case_insensitive=True), Vector(NUMBER, 3)),
                       "kind=tangent: the end's direction, +x..-z or [x, y, z]; or give along.", default='None'),
        'end': P(Enum(source='cad.feature_relations:TANGENT_PROPERTY', case_insensitive=True),
                 'kind=tangent: which end of the curve.'),
        'feature': P(OBJECT, 'kind=symmetric: the Part revolve, extrude or loft made symmetric.'),
        'features': P(ListOf(OBJECT, min_items=2),
                      'kind=concentric: Part revolves / extrudes / lofts, the master first; the others are put on its '
                      'axis (a revolve takes its whole axis; an extrude or loft keeps its direction, which must be '
                      'parallel, and the master axis must lie along X, Y or Z).'),
        'kind': P(Enum(source='cad.feature_relations:KINDS', case_insensitive=True),
                  'concentric, equal, symmetric or tangent.', required=True),
        'name': P(NAME, 'Name of the relation record.', default='the kind, capitalised'),
        'plane': P(Enum(source='cad.feature_relations:PLANES', case_insensitive=True),
                   'kind=symmetric: the model plane the feature is made symmetric about.'),
        'sizes': P(ListOf(String('an "Object.property" size (Pad.LengthFwd) or "Sketch.Constraints.<name>"',
                                 1024, pattern=r'^[^.\s][^.]*\..+$'), min_items=2),
                   'kind=equal: sizes of one dimension, the master first; the others are driven equal to it.'),
    },
    'CAD.RELATION.DELETE': {
        'relation': P(OBJECT, 'The relation record to remove; the inputs it drove keep their current values.',
                      required=True),
    },
    'CAD.RELATION.LIST': {
        'object': P(OBJECT, 'Only the relations of this feature (or this relation).', default='None (all)'),
    },
    'CAD.REVOLVE': {
        'angle': P(ANGLE, 'Revolution angle in degrees (first side).', default='360 deg'),
        'angle2': P(ANGLE, 'Second-side angle in degrees for end_condition=two_sides.'),
        'axis': P(AnyOf(Enum(source='cad.handlers:_AXIS_VECTORS', case_insensitive=True), Enum(source='cad.partdesign:SKETCH_AXES'), String('a sketch construction line: Axis0 is the first drawn', pattern=r'^Axis\d+$'), DOTTED, Vector(NUMBER, 3)),
                  "Revolution axis: global/Body origin X, Y or Z, a direction [x, y, z] (unitless), the profile "
                  "sketch's V_Axis/H_Axis, one of its construction lines (Axis0, Axis1, ...), 'auto' (its first "
                  "construction line, else V_Axis), or a straight edge or datum line 'Object.EdgeN'. X, Y, Z and a "
                  "direction pass through axis_base.",
                  default="'Z'"),
        'axis_base': P(Vector(LENGTH, 3),
                       'A point [x, y, z] the axis passes through, for axis X, Y, Z or a direction (an edge or sketch '
                       'line already fixes it). Stored as the revolution\'s Base, so PARAM.BIND.PROPERTY binds Base.x, '
                       'Base.y, Base.z; in a Body it is a datum line <name>Axis through the point, in Body '
                       'coordinates. A profile that crosses its axis is refused, naming the axis and where.',
                       default='[0, 0, 0] mm'),
        'base': P(OBJECT,
                  'Existing solid or Body the revolution or groove is added to.',
                  default='None'),
        'body': P(AnyOf(OBJECT, BOOLEAN),
                  'PartDesign Body to host the feature: a Body name, or True to use or create one.',
                  default='None'),
        'depth2': P(_DEPTH2, "Not accepted by CAD.REVOLVE: a revolve's second size is angle2."),
        'end_condition': P(_END_CONDITION,
                           'How far the revolution extends: dimension (angle), symmetric, '
                           'two_sides, through_all, or up_to_*.',
                           default="'dimension'"),
        'groove': P(BOOLEAN, 'Cut material (PartDesign Groove) instead of adding it.', default='False'),
        'length2': P(_DEPTH2, "Not accepted by CAD.REVOLVE: a revolve's second size is angle2."),
        'name': P(NAME,
                  'Name of the created revolution or groove feature.',
                  default="'Revolution' (or 'Groove')"),
        'profile': P(OBJECT, 'Closed sketch or profile to revolve.', required=True),
        'profile_faces': P(_PROFILE_FACES,
                        'Not accepted by CAD.REVOLVE: picking sketch regions (profile_faces) is a Pad option of CAD.PAD and DIRECT.PULL.SKETCH_REGION.'),
        'reversed': P(BOOLEAN, 'Reverse the revolution direction.', default='None (not reversed)'),
        'symmetric': P(BOOLEAN, 'Revolve symmetrically about the profile plane.', default='False'),
        'taper': P(Refused("a revolve has no taper (a pad's or pocket's draft)"),
                   "Not accepted by CAD.REVOLVE: a revolve has no taper (a pad's or pocket's "
                   'draft).'),
        'up_to_face': P(AnyOf(DOTTED, Vector(STRING, 2)),
                        "Face the revolution runs up to: 'Object.FaceN' or [object, 'FaceN']."),
        'direction': P(Refused('direction and start_offset belong to Pad and Pocket; a revolve turns about axis'),
                  'Not accepted by CAD.REVOLVE: direction and start_offset belong to Pad and Pocket; a revolve turns about axis.'),
        'start_offset': P(Refused('direction and start_offset belong to Pad and Pocket; a revolve turns about axis'),
                  'Not accepted by CAD.REVOLVE: direction and start_offset belong to Pad and Pocket; a revolve turns about axis.'),
        'merge': P(Refused('merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by CAD.REVOLVE: merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'scope': P(Refused('merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by CAD.REVOLVE: merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'taper2': P(Refused('merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by CAD.REVOLVE: merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'thin': P(BOOLEAN,
                  'Thin revolve: revolve a wall of thin_thickness built from the profile instead of the filled profile (a derived '
                  'sketch in the Body that follows the source sketch).',
                  default='False'),
        'thin_side': P(Enum(source='cad.solid_edit:_THIN_SIDES', case_insensitive=True),
                       'Which side of the profile the thin wall grows: inside, outside or both (centred; the only choice for an open profile).',
                       default="'inside'"),
        'thin_thickness': P(LENGTH, 'Wall thickness of a thin revolve (required with thin=true).'),
        'up_to_body': P(Refused('merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by CAD.REVOLVE: merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'up_to_offset': P(Refused('merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by CAD.REVOLVE: merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'up_to_vertex': P(Refused('merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by CAD.REVOLVE: merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
    },
    'CAD.SHELL': {
        'base': P(OBJECT, 'Solid to hollow.', required=True),
        'face_thickness': P(ListOf(Mapping({'face': INDEX, 'thickness': LENGTH}, required=('face', 'thickness'), extra=False),
                                   min_items=1),
                            'Per-face wall thickness overrides [{face, thickness}] (1-based faces of base); other walls '
                            'take thickness. Inward: a curved wall takes the slab to its inward offset. Outward (BUG-871): equal thickness is the whole body offset; mixed thicknesses: a convex polyhedron is mitred exactly, other bodies use columns plus mitre wedges at planar edges.',
                            default='None (one thickness)'),
        'faces': P(INDICES,
                   '1-based indices of base faces to open (remove).',
                   default='() (closed hollow shell)'),
        'inward': P(BOOLEAN,
                    'Grow the wall inward (true) or outward (false) from the base surface.',
                    default='True'),
        'name': P(NAME, 'Name for the created shell feature.', default="'Shell'"),
        'thickness': P(LENGTH, 'Wall thickness.', required=True),
    },
    'CAD.SKETCH.CONSTRAIN': {
        'assembly': P(OBJECT, 'Native assembly holding context_host (with context_host).', default='the assembly that has that occurrence'),
        'context_host': P(NAME, 'Occurrence of the part being edited in place: the support must belong to it, else the call is refused (AS-10).', default='None (no in-context check)'),
        'height': P(LENGTH, 'Rectangle height (sketch Y) in mm.', required=True),
        'name': P(NAME, 'Name of the created sketch.', default="'Sketch'"),
        'offset': P(LENGTH,
                    'Stand-off in mm along the sketch normal (plane or support branch).',
                    default='0 mm'),
        'plane': P(_PLANE, "Global datum plane for an unattached sketch. Local axes (x, y, normal): XY = (X, Y, +Z), "
                           "XZ = (X, Z, -Y), YZ = (Y, Z, +X), the stock Right view (D47). The reply's sketch_frame "
                           "artifact gives the exact world directions of any sketch.", default="'XY'"),
        'position': P(Vector(LENGTH, 3),
                      'Global origin [x, y, z] of an unattached (plane) sketch.',
                      default='None (origin, plus offset)'),
        'sketch': P(OBJECT,
                    'Existing empty sketch to add the rectangle to.',
                    default='None (a new sketch is created)'),
        'station': P(_STATION,
                     'Section plane square to an axis (global X/Y/Z, a datum line object, or a '
                     "straight edge 'Obj.EdgeN'), offset mm along it.",
                     default='None'),
        'support': P(OBJECT,
                     'Legacy support: the object (a solid with a planar face, or a datum plane) '
                     'the sketch attaches to.',
                     default='None (unattached plane sketch)'),
        'support_face': P(INDEX,
                          'Legacy 1-based planar face index on support for a FlatFace attachment.'),
        'support_ref': P(SUPPORT_REFERENCE,
                         'Full support descriptor {schema, document, object, subelement} for the '
                         'attachment.',
                         default='None'),
        'target': P(OBJECT,
                    'Alias of sketch: an existing empty sketch to add the rectangle to.',
                    default='None'),
        'width': P(LENGTH, 'Rectangle width (sketch X) in mm.', required=True),
    },
    'CAD.SKETCH.ARC_SLOT': {
        'center': P(Vector(LENGTH, 2), 'Centre [x, y] the slot bends round (sketch coordinates).', required=True),
        'construction': P(BOOLEAN, 'Draw the slot as construction geometry.', default='False'),
        'end_angle': P(ANGLE, 'Angle from sketch +X where the slot ends (counter-clockwise from start_angle).',
                       required=True),
        'ends': P(Enum(source='cad.sketch_native:ARC_SLOT_ENDS', case_insensitive=True),
                  'round: half-circle ends; flat: radial line ends.', default="'round'"),
        'radius': P(LENGTH, 'Radius of the slot centre line.', required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
        'start_angle': P(ANGLE, 'Angle from sketch +X where the slot starts.', required=True),
        'width': P(LENGTH, 'Width of the slot (at most twice radius).', required=True),
    },
    'CAD.SKETCH.ATTACH': {
        'mode': P(Enum(source='cad.sketch_native:ATTACH_MODES'),
                  'Attachment mode (as the Attach dialog lists them); must fit the support.',
                  default='the mode the attacher suggests for the support'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to attach.', required=True),
        'support': P(ListOf(String('an "Object" or "Object.Face3" / "Object.Edge2" / "Object.Vertex1" reference'),
                            single_ok=True),
                     'References to attach to; none (or mode Deactivated) detaches the sketch.',
                     default='None (detach)'),
    },
    'CAD.SKETCH.CARBON_COPY': {
        'construction': P(BOOLEAN, 'Copy the geometry as construction geometry.', default='False'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to copy into.', required=True),
        'source': P(OBJECT, 'Sketch whose geometry and constraints are copied.', required=True),
        'unaligned': P(BOOLEAN,
                       'Copy from a sketch on a plane that is not parallel (the stock tool with Ctrl+Alt).',
                       default='False'),
    },
    'CAD.SKETCH.CHAMFER': {
        'angle': P(ANGLE,
                   'Angle the cut makes with the first line; sets the second distance (distance and angle). '
                   'Not with distance2.',
                   default='None (distance2 sets the cut)'),
        'distance': P(LENGTH,
                      'How far back along each line from their common corner the cut starts (mm).',
                      required=True),
        'distance2': P(LENGTH,
                       'How far back along the second line the cut starts (mm).',
                       default='the same as distance'),
        'edges': P(ListOf(Integer(0, None), min_items=2),
                   'Two 0-based indices of the lines meeting at the corner to cut. Lines that cross or stop short '
                   'are trimmed or extended to the cut.',
                   required=True),
        'points': P(ListOf(Vector(LENGTH, 2), min_items=2),
                    'Pick points [x, y] (lengths, sketch coordinates), one per line, choosing which part of '
                    'crossing lines is kept.',
                    default='the longer part of each line'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.CONSTRAINT.ADD': {
        'constraint': P(Enum(source=('cad.sketch_operations:_GEOMETRIC', 'cad.sketch_operations:_DIMENSIONAL'), case_insensitive=True),
                        'Constraint type to add.',
                        required=True),
        'geometry': P(Integer(0, None),
                      '0-based index of the sketch geometry the constraint applies to.',
                      required=True),
        'about_geometry': P(Integer(None, None),
                            'Symmetric constraint: the line (or, with about_point, the geometry) the '
                            'two points are mirrored about; -3 and down name linked geometry, as in other_geometry.'),
        'about_point': P(Integer(1, 3), 'Symmetric constraint: point on about_geometry to mirror about.'),
        'knot': P(Integer(0, None),
                  'geometry is a B-spline: 0-based knot the constraint applies to (instead of point). For a '
                  'spline interpolated through points, knot k is through point k, so distance_x / distance_y / '
                  'lock / coincident hold a station of the profile, and PARAM.BIND.SKETCH can drive it '
                  '(BUG-2731).'),
        'name': P(NAME,
                  'Name given to the new constraint (renameConstraint).',
                  default='None (unnamed)'),
        'other_geometry': P(Integer(None, None),
                            '0-based index of the second geometry; for point_on_object -1 is the sketch\'s '
                            'horizontal axis and -2 its vertical axis, for coincident -1 with other_point 1 is '
                            'the sketch origin. -3, -4, ... name the linked edges of the model (CAD.SKETCH.CONVERT '
                            'with link answers their numbers in external_geometry).'),
        'other_point': P(AnyOf(Integer(1, 2), Integer(1, 3)),
                         'Point on other_geometry: 1 start, 2 end (3 centre for distance_x/y).'),
        'other_knot': P(Integer(0, None),
                        'other_geometry is a B-spline: 0-based knot that is the second point (instead of '
                        'other_point); for an interpolated spline knot k is through point k (BUG-2731).'),
        'other_pole': P(Integer(0, None),
                        'other_geometry is a B-spline: 0-based pole whose centre is the second point '
                        '(instead of other_point).'),
        'point': P(AnyOf(Integer(1, 2), Integer(1, 3)),
                   'Point on geometry: 1 start, 2 end (3 centre for distance_x/y).'),
        'pole': P(Integer(0, None),
                  'geometry is a B-spline: 0-based number of the control point (pole) the constraint '
                  'applies to (instead of point), e.g. distance_x / distance_y / lock / coincident with a '
                  'name, then PARAM.BIND.SKETCH drives it.'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
        'value': P(AnyOf(LENGTH, ANGLE),
                   'Dimension value: a length for '
                   'distance/radius/diameter/major_radius/minor_radius/distance_x/distance_y, an '
                   'angle for angle (the direction of the line, from its start point to its end point; '
                   "an ellipse's exposed axis lines run from the + vertex to the - vertex, so the major axis "
                   "line's angle is the ellipse's angle + 180 deg and the minor axis line's is the ellipse's "
                   'angle - 90 deg, BUG-2353).'),
    },
    'CAD.SKETCH.CONSTRAINT.DRIVING': {
        'constraint': P(AnyOf(Integer(0, None), NAME, ListOf(AnyOf(Integer(0, None), NAME), min_items=1)),
                        '0-based index or name of the constraint(s) to change.',
                        required=True),
        'driving': P(BOOLEAN, 'true: driving; false: reference (measuring only).',
                     default='None (toggle each one)'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.CONSTRAINT.REMOVE': {
        'constraint_index': P(Integer(0, None),
                              '0-based index of the constraint to delete.',
                              required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.CONSTRAINT.SET': {
        'constraint': P(AnyOf(Integer(0, None), NAME),
                        '0-based index, or the name, of the dimensional constraint to change.',
                        required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
        'value': P(AnyOf(LENGTH, ANGLE),
                   'New value: a length for distance/radius/diameter dimensions, an angle for an angle one.',
                   required=True),
    },
    'CAD.SKETCH.CONVERT': {
        'link': P(BOOLEAN,
                  'project only: attach the edges as external geometry that follows the model instead of copying '
                  'them. The answer lists their numbers in external_geometry, for CAD.SKETCH.CONSTRAINT.ADD.',
                  default='False'),
        'mode': P(Enum(source='cad.sketch_edit:_CONVERT_MODES', case_insensitive=True),
                  'project drops the edges onto the sketch plane; intersect cuts the sources with the plane.',
                  default="'project'"),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
        'source': P(ListOf(AnyOf(DOTTED, WHOLE_OBJECT), min_items=1),
                    'Faces ("Obj.Face3"), edges ("Obj.Edge2") or whole objects to bring into the sketch.',
                    required=True),
    },
    'CAD.SKETCH.CONSTRUCTION': {
        'construction': P(BOOLEAN, 'true: construction geometry; false: normal geometry.',
                          default='None (toggle each one)'),
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of the geometry to change.',
                      required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.CORNER_TRIM': {
        'geometry': P(ListOf(Integer(0, None), min_items=2),
                      'Two 0-based indices of the straight lines to join at their corner.',
                      required=True),
        'points': P(ListOf(Vector(LENGTH, 2), min_items=2),
                    'Pick points [x, y] (sketch coordinates), one per line, on the part of the line to KEEP.',
                    required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.CREATE': {
        'assembly': P(OBJECT, 'Native assembly holding context_host (with context_host).', default='the assembly that has that occurrence'),
        'context_host': P(NAME, 'Occurrence of the part being edited in place: the support must belong to it, else the call is refused and CAD.CONTEXT.SKETCH is the controlled route (AS-10).', default='None (no in-context check)'),
        'name': P(NAME, 'Name of the created sketch.', default="'Sketch'"),
        'offset': P(LENGTH,
                    'Stand-off in mm along the sketch normal (plane or support branch).',
                    default='0 mm'),
        'plane': P(_PLANE, 'Global datum plane for an unattached sketch.', default="'XY'"),
        'position': P(Vector(LENGTH, 3),
                      'Global origin [x, y, z] of an unattached (plane) sketch.',
                      default='None (origin, plus offset)'),
        'station': P(_STATION,
                     'Section plane square to an axis (global X/Y/Z, a datum line object, or a '
                     "straight edge 'Obj.EdgeN'), offset mm along it.",
                     default='None'),
        'support': P(OBJECT,
                     'Legacy support: the object (a solid with a planar face, or a datum plane) '
                     'the sketch attaches to.',
                     default='None (unattached plane sketch)'),
        'support_face': P(INDEX,
                          'Legacy 1-based planar face index on support for a FlatFace attachment.'),
        'support_ref': P(SUPPORT_REFERENCE,
                         'Full support descriptor {schema, document, object, subelement} for the '
                         'attachment.',
                         default='None'),
    },
    'CAD.SKETCH.DISCARD_EMPTY': {
        'object': P(OBJECT,
                    'Empty sketch (no geometry, constraints or dependents) to delete.',
                    required=True),
    },
    'CAD.SKETCH.EXTEND': {
        'end': P(Integer(1, 2), 'Which end of the line or arc to lengthen: 1 start, 2 end.', required=True),
        'geometry': P(Integer(0, None), '0-based index of the line or circular arc.', required=True),
        'length': P(LENGTH, 'Length added to that end in mm (negative shortens).', required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.FILLET': {
        'corners': P(ListOf(Vector(AnyOf(Integer(0, None), Integer(1, 2)), 2), min_items=1),
                     'Corners to round, each [geometry, point]: a 0-based geometry index and its '
                     'endpoint (1 start, 2 end).'),
        'edges': P(ListOf(Integer(0, None), min_items=2),
                   'Two 0-based geometry indices of the curves to round between.'),
        'points': P(ListOf(Vector(LENGTH, 2), min_items=2),
                    'Pick points [x, y] (lengths, sketch coordinates), one per edge, choosing '
                    'which corner to round.'),
        'radius': P(LENGTH,
                    'Fillet radius (mm), applied as a driving Radius constraint to each new arc.',
                    required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.GEOMETRY.CREATE': {
        'angle': P(ANGLE, "Rotation of the ellipse's major axis from sketch +X.", default='0 deg'),
        'center': P(Vector(LENGTH, 2), 'Centre [x, y] (lengths, sketch coordinates); the position of a point.'),
        'closed': P(BOOLEAN,
                    'Make the B-spline closed (periodic); legacy alias of periodic.',
                    default='False'),
        'degree': P(Integer(1, 25),
                    'Degree of a B-spline from poles.',
                    default='3 (capped to pole count - 1 for open splines without explicit knots)'),
        'end': P(Vector(LENGTH, 2), 'Line end point [x, y] (lengths).'),
        'end_angle': P(ANGLE,
                       'End angle of the arc, from sketch +X (circle) or the major axis (ellipse).'),
        'geometry': P(Enum(source='cad.sketch_operations:GEOMETRY_KINDS', case_insensitive=True),
                      'Kind of geometry to add.',
                      required=True),
        'internal_geometry': P(BOOLEAN,
                               'Also add the construction axes, foci, poles and knots the Sketcher tools add to an '
                               'ellipse, arc of ellipse or B-spline (their edit handles); ignored for other kinds.',
                               default='True (as the Sketcher tools)'),
        'knots': P(ListOf(NUMBER, min_items=2),
                   'Distinct, strictly increasing knot values of a B-spline from poles.'),
        'major_radius': P(LENGTH, 'Ellipse semi-major radius (>= minor_radius).'),
        'minor_radius': P(LENGTH, 'Ellipse semi-minor radius (> 0, <= major_radius).'),
        'mode': P(Enum(source='cad.sketch_operations:BSPLINE_MODES'),
                  'Explicit B-spline mode; must match whether poles or points are given.',
                  default='None (taken from poles/points)'),
        'multiplicities': P(ListOf(COUNT, min_items=2),
                            'Multiplicity of each knot of a B-spline from poles.'),
        'parameterization': P(Enum(source='cad.sketch_operations:_PARAMETERIZATIONS'),
                              'Parameterization of the B-spline interpolation through points.',
                              default='None (OCCT default)'),
        'periodic': P(BOOLEAN, 'Make the B-spline periodic (closed).', default='value of closed'),
        'points': P(ListOf(Vector(LENGTH, 2), min_items=2),
                    'Points [x, y] (lengths) an interpolated B-spline passes through.'),
        'poles': P(ListOf(Vector(LENGTH, 2), min_items=2),
                   'Control points [x, y] (lengths) of a B-spline.'),
        'radius': P(LENGTH, 'Circle or arc radius.'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
        'start': P(Vector(LENGTH, 2), 'Line start point [x, y] (lengths).'),
        'start_angle': P(ANGLE,
                         'Start angle of the arc, from sketch +X (circle) or the major axis '
                         '(ellipse).'),
        'tangents': P(Mapping({'start': Vector(NUMBER, 2), 'end': Vector(NUMBER, 2)}, extra=False),
                      'End tangent directions [dx, dy] (dimensionless, normalized) of an open '
                      'interpolated B-spline.'),
        'through': P(ListOf(Vector(LENGTH, 2), min_items=3, max_items=3),
                     'Circle: three points [x, y] on it; arc: its start, a point on it and its end (instead of '
                     'center, radius and angles).'),
        'weights': P(ListOf(Number(0, None, exclusive_min=True), min_items=2),
                     'Per-pole weights of a rational B-spline from poles.'),
    },
    'CAD.SKETCH.GEOMETRY.DELETE': {
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of sketch geometry to delete (with its '
                      'constraints).',
                      required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.GEOMETRY.REPLACE': {
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None))),
                      '0-based index or indices of sketch geometry deleted before items are added.'),
        'items': P(ListOf(Mapping({'geometry': Enum(source='cad.sketch_operations:GEOMETRY_KINDS', case_insensitive=True), 'start': Vector(LENGTH, 2), 'end': Vector(LENGTH, 2), 'center': Vector(LENGTH, 2), 'radius': LENGTH, 'start_angle': ANGLE, 'end_angle': ANGLE, 'major_radius': LENGTH, 'minor_radius': LENGTH, 'angle': ANGLE, 'points': ListOf(Vector(LENGTH, 2)), 'poles': ListOf(Vector(LENGTH, 2)), 'closed': BOOLEAN, 'periodic': BOOLEAN, 'degree': INTEGER, 'mode': Enum(source='cad.sketch_operations:BSPLINE_MODES'), 'weights': ListOf(NUMBER), 'knots': ListOf(NUMBER), 'multiplicities': ListOf(INTEGER), 'parameterization': Enum(source='cad.sketch_operations:_PARAMETERIZATIONS'), 'through': ListOf(Vector(LENGTH, 2), min_items=3, max_items=3), 'tangents': Mapping({'start': Vector(NUMBER, 2), 'end': Vector(NUMBER, 2)})}, required=('geometry',)), min_items=1),
                   'Geometry to add, each a CAD.SKETCH.GEOMETRY.CREATE-style parameter object '
                   '(without sketch).'),
        'replacements': P(ListOf(Mapping({'sketch': OBJECT, 'geometry': AnyOf(Integer(0, None), ListOf(Integer(0, None))), 'items': ListOf(Mapping({'geometry': Enum(source='cad.sketch_operations:GEOMETRY_KINDS', case_insensitive=True), 'start': Vector(LENGTH, 2), 'end': Vector(LENGTH, 2), 'center': Vector(LENGTH, 2), 'radius': LENGTH, 'start_angle': ANGLE, 'end_angle': ANGLE, 'major_radius': LENGTH, 'minor_radius': LENGTH, 'angle': ANGLE, 'points': ListOf(Vector(LENGTH, 2)), 'poles': ListOf(Vector(LENGTH, 2)), 'closed': BOOLEAN, 'periodic': BOOLEAN, 'degree': INTEGER, 'mode': Enum(source='cad.sketch_operations:BSPLINE_MODES'), 'weights': ListOf(NUMBER), 'knots': ListOf(NUMBER), 'multiplicities': ListOf(INTEGER), 'parameterization': Enum(source='cad.sketch_operations:_PARAMETERIZATIONS'), 'through': ListOf(Vector(LENGTH, 2), min_items=3, max_items=3), 'tangents': Mapping({'start': Vector(NUMBER, 2), 'end': Vector(NUMBER, 2)}, extra=False)}, required=('geometry',), extra=False), min_items=1)}, required=('sketch', 'geometry', 'items'), extra=False), min_items=1),
                          'Several sketch edits applied as one command: each {sketch, geometry, '
                          'items}.'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.'),
    },
    'CAD.SKETCH.JOIN': {
        'continuity': P(Enum(source='cad.sketch_native:JOIN_CONTINUITY', case_insensitive=True),
                        'g0: a corner at the joint; g1: smooth; auto: g1 when a Tangent constraint holds the ends.',
                        default="'auto'"),
        'geometry': P(ListOf(Integer(0, None), min_items=2, max_items=2),
                      '0-based indices of the two curves to join.',
                      required=True),
        'points': P(ListOf(Integer(1, 2), min_items=2, max_items=2),
                    'The end of each curve to join: 1 start, 2 end.',
                    default='the closest pair of ends'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.MERGE': {
        'name': P(NAME, 'Name of the merged sketch.', default="'Sketch'"),
        'sketches': P(ListOf(OBJECT, min_items=2),
                      'Sketches to merge, in order; the first sets the placement.',
                      required=True),
    },
    'CAD.SKETCH.MIRROR': {
        'about': P(AnyOf(String("'x' or 'y' (the sketch axes)", pattern=r'^[xXyY]$'), Integer(0, None),
                         Vector(Integer(0, 3), 2)),
                   "Mirror axis: 'x' or 'y' (the sketch axes), a line's 0-based geometry index, or "
                   '[geometry, point] to mirror about a point.',
                   required=True),
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of the sketch geometry to copy across the axis.',
                      required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.MIRROR_SKETCH': {
        'about': P(Enum(source='cad.sketch_native:MIRROR_REFERENCES', case_insensitive=True),
                   'x_axis, y_axis or origin of the sketch.',
                   required=True),
        'name': P(NAME, 'Name of the mirrored sketch.', default="'MirroredSketch'"),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to mirror (kept).', required=True),
    },
    'CAD.SKETCH.MOVE': {
        'copies': P(Integer(1, None), 'With copy: how many copies to make, each a further delta along.', default='1'),
        'copy': P(BOOLEAN, 'Leave the original and add copies instead of moving it.', default='False'),
        'delta': P(Vector(LENGTH, 2), 'Displacement [dx, dy] in sketch coordinates.', required=True),
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of the sketch geometry to move.',
                      required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.OFFSET': {
        'both': P(BOOLEAN, 'Also add the copy on the opposite side (distance negated).', default='False'),
        'cap': P(Enum(source='cad.sketch_edit:_CAPS', case_insensitive=True),
                 "round closes an open line, arc or chain into a slot with a half circle at each end.",
                 default="'none'"),
        'distance': P(LENGTH,
                      'Offset in mm: left of a single line (or of the first curve of an open chain) for '
                      'positive, radius growth for a circle or arc, outward for a closed outline of '
                      'several curves.',
                      required=True),
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of the lines, circles and arcs to offset.',
                      required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.PATTERN.CIRCULAR': {
        'angle': P(ANGLE,
                   'Total sweep; 360 spreads the instances evenly, less puts the last one at this angle.',
                   default='360 deg'),
        'centre': P(Vector(LENGTH, 2), 'Centre [x, y] the instances turn about.', default='[0, 0] mm'),
        'count': P(Integer(2, None), 'Number of instances including the original.', required=True),
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of the sketch geometry to pattern.',
                      required=True),
        'parametric': P(BOOLEAN,
                        'BUG-803: hold the copies by constraints (lines, circles, circular arcs); the named Angle '
                        'constraint PolarStep drives every copy. Step at most 180 degrees.',
                        default='False'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.PATTERN.LINEAR': {
        'clone': P(BOOLEAN, 'parametric only: hold every copy Equal to its seed geometry.', default='False'),
        'count': P(Integer(1, None), 'Instances per row including the original.', required=True),
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of the sketch geometry to pattern.',
                      required=True),
        'parametric': P(BOOLEAN,
                        'BUG-803: the native Sketcher array; construction spacing lines tied by constraints, so '
                        'editing the first one moves every copy (rows must step square to the columns).',
                        default='False'),
        'row_spacing': P(Vector(LENGTH, 2),
                         'Step [dx, dy] between rows.',
                         default='the spacing turned a quarter turn left'),
        'rows': P(Integer(1, None), 'Number of rows (second direction).', default='1'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
        'spacing': P(Vector(LENGTH, 2), 'Step [dx, dy] between instances along a row.', required=True),
    },
    'CAD.SKETCH.POLYGON': {
        'center': P(Vector(LENGTH, 2), 'Centre [x, y] (sketch coordinates).', required=True),
        'construction': P(BOOLEAN, 'Draw the sides as construction geometry.', default='False'),
        'corner': P(Vector(LENGTH, 2), 'One corner [x, y]; sets the size and the turn.', required=True),
        'sides': P(Integer(3, None), 'Number of sides.', required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.POLYLINE': {
        'closed': P(BOOLEAN, 'Close it with a line back to the first point.', default='False'),
        'construction': P(BOOLEAN, 'Draw the lines as construction geometry.', default='False'),
        'points': P(ListOf(Vector(LENGTH, 2), min_items=2),
                    'The corners [x, y] (sketch coordinates) in order.',
                    required=True),
        'segments': P(ListOf(AnyOf(Enum(source='cad.sketch_native:POLYLINE_SEGMENTS', case_insensitive=True),
                                   Mapping({'through': Vector(LENGTH, 2)}, required=('through',), extra=False))),
                      "Each segment's kind, one per segment (the closing one too): 'line', 'tangent_arc' (an arc "
                      "tangent to the segment before it, as the stock Polyline's arc mode) or {'through': [x, y]} "
                      '(a three-point arc through that point).',
                      default='every segment a line'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.RECTANGLE': {
        'construction': P(BOOLEAN, 'Draw the rectangle as construction geometry.', default='False'),
        'corner_radius': P(LENGTH,
                           'Round every corner with a tangent arc of this radius (Oblong); less than half the '
                           'shorter side.',
                           default='0 mm (square corners)'),
        'mode': P(Enum(source='cad.sketch_transform:RECTANGLE_MODES', case_insensitive=True),
                  'corner: 2 opposite corners; centre: centre and a corner; three_point: 2 corners along one '
                  'side and a point setting the width; centre_three_point: centre, a corner and a point towards '
                  'the next corner (the last two may be turned).',
                  default="'corner'"),
        'points': P(ListOf(Vector(LENGTH, 2), min_items=2, max_items=3),
                    'The picked points [x, y] (sketch coordinates) the mode takes, in order.',
                    required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.REGION.SYNC': {
        'source': P(OBJECT,
                    'Sketch whose derived pull target (region) is created or refreshed.',
                    required=True),
    },
    'CAD.SKETCH.REORIENT': {
        'offset': P(LENGTH, 'Stand-off along the plane normal.', default='0 mm'),
        'plane': P(Enum(source='cad.sketch_native:REORIENT_PLANES', case_insensitive=True),
                   'XY, XZ or YZ.', default="'XY'"),
        'reverse': P(BOOLEAN, 'Reverse the sketch normal.', default='False'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to reorient (detached from a support).', required=True),
    },
    'CAD.SKETCH.ROTATE': {
        'angle': P(ANGLE, 'Turn, counter-clockwise positive.', required=True),
        'centre': P(Vector(LENGTH, 2), 'Centre [x, y] of the turn.', default='[0, 0] mm'),
        'copy': P(BOOLEAN, 'Leave the original and add a turned copy.', default='False'),
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of the sketch geometry to rotate.',
                      required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.SCALE': {
        'centre': P(Vector(LENGTH, 2), 'Centre [x, y] the geometry scales about.', default='[0, 0] mm'),
        'copy': P(BOOLEAN, 'Leave the original and add a scaled copy.', default='False'),
        'factor': P(Number(0, None), 'Uniform scale factor, greater than zero and not 1.', required=True),
        'geometry': P(AnyOf(Integer(0, None), ListOf(Integer(0, None), min_items=1)),
                      '0-based index or indices of the sketch geometry to scale.',
                      required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.SLOT': {
        'construction': P(BOOLEAN, 'Draw the slot as construction geometry.', default='False'),
        'points': P(ListOf(Vector(LENGTH, 2), min_items=2, max_items=2),
                    'The two end centres [x, y] (sketch coordinates).',
                    required=True),
        'radius': P(LENGTH, 'Radius of the slot ends (half its width).', required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.SPLIT': {
        'geometry': P(Integer(0, None), '0-based index of the curve to split.', required=True),
        'point': P(Vector(LENGTH, 2), 'Point [x, y] on the curve where it is cut (sketch coordinates).',
                   required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.STATUS': {
        'sketch': P(OBJECT, 'Sketcher::SketchObject to read.', required=True),
    },
    'CAD.SKETCH.TRIM': {
        'geometry': P(Integer(0, None), '0-based index of the curve to cut back.', required=True),
        'point': P(Vector(LENGTH, 2),
                   'Pick point [x, y] (lengths, sketch coordinates) on the piece to remove.',
                   required=True),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
    },
    'CAD.SKETCH.TEXT': {
        'angle': P(ANGLE, 'Turn of the whole string about position.', default='0 deg'),
        'font': P(STRING,
                  'Path of a .ttf/.otf file, or a font file name in the Windows Fonts folder.',
                  default='the bundled osifont'),
        'edit': P(Integer(1, None),
                  'BUG-800: 1-based number of a text this op already put in the sketch, rewritten in place; '
                  'settings not given keep their value.',
                  default='None (add a new text)'),
        'height': P(POSITIVE_LENGTH, 'Text height in mm (required unless edit).'),
        'position': P(Vector(LENGTH, 2), 'Baseline start [x, y] of the text.', default='[0, 0] mm'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to edit.', required=True),
        'text': P(TEXT, 'The string; its glyph outlines become sketch geometry (required unless edit).'),
        'tracking': P(LENGTH, 'Extra spacing between letters in mm.', default='0 mm'),
    },
    'CAD.SKETCH3D.CREATE': {
        'elements': P(ListOf(Mapping({'kind': Enum(source='cad.sketch3d:ELEMENT_KINDS'), 'points': ListOf(AnyOf(Vector(LENGTH, 3), Mapping({'vertex': DOTTED, 'edge': DOTTED, 'face': DOTTED, 'plane': AnyOf(OBJECT, DOTTED), 't': NUMBER, 'near': Vector(LENGTH, 3), 'uv': ListOf(LENGTH, min_items=2, max_items=2), 'point': Vector(LENGTH, 3)}, extra=False)), min_items=1), 'closed': BOOLEAN}, required=('kind', 'points'), extra=False), min_items=1),
                      'Elements [{kind: line | polyline | spline | point, points: [...], closed}]; a point is '
                      "[x, y, z] (lengths) or a snap {vertex} / {edge, t | near} / {face, near} / {plane, uv | point}.",
                      required=True),
        'name': P(NAME, 'Name of the created 3D sketch.', default="'Sketch3D'"),
    },
    'CAD.SKETCH3D.EDIT': {
        'action': P(Enum(source='cad.sketch3d:EDIT_ACTIONS', case_insensitive=True),
                    "Add an element, move one point, delete an element, or add (constrain) / remove (unconstrain) "
                    "a constraint between the sketch's own points and segments.",
                    required=True),
        'constraint': P(AnyOf(Integer(1, None), Mapping({'kind': Enum(source='cad.sketch3d:CONSTRAINT_KINDS'), 'a': ListOf(Integer(1, None), min_items=2, max_items=2), 'b': ListOf(Integer(1, None), min_items=2, max_items=2), 'value': AnyOf(LENGTH, ANGLE), 'axis': Enum(source='cad.sketch3d:AXES', case_insensitive=True), 'at': Vector(LENGTH, 3)}, required=('kind', 'a'), extra=False)),
                        "BUG-950 constrain: {kind: coincident | fix | length | axis | parallel | perpendicular | "
                        "angle, a, b, value, axis}; a point is [element, point], a segment [element, segment] "
                        "(1-based). unconstrain: the 1-based constraint number."),
        'element': P(AnyOf(INTEGER, Mapping({'kind': Enum(source='cad.sketch3d:ELEMENT_KINDS'), 'points': ListOf(AnyOf(Vector(LENGTH, 3), Mapping({'vertex': DOTTED, 'edge': DOTTED, 'face': DOTTED, 'plane': AnyOf(OBJECT, DOTTED), 't': NUMBER, 'near': Vector(LENGTH, 3), 'uv': ListOf(LENGTH, min_items=2, max_items=2), 'point': Vector(LENGTH, 3)}, extra=False)), min_items=1), 'closed': BOOLEAN}, required=('kind', 'points'), extra=False)),
                     'move_point / delete: 1-based element index; add: the element to append.'),
        'point': P(INTEGER, 'move_point: 1-based index of the point within the element.'),
        'target': P(OBJECT, '3D sketch made by CAD.SKETCH3D.CREATE.', required=True),
        'to': P(AnyOf(Vector(LENGTH, 3), Mapping({'vertex': DOTTED, 'edge': DOTTED, 'face': DOTTED, 'plane': AnyOf(OBJECT, DOTTED), 't': NUMBER, 'near': Vector(LENGTH, 3), 'uv': ListOf(LENGTH, min_items=2, max_items=2), 'point': Vector(LENGTH, 3)}, extra=False)), 'move_point: the new point, free or snapped.'),
    },
    'CAD.SURFACE.BLEND': {
        'continuity': P(Enum(source='cad.blend:CONTINUITIES', case_insensitive=True),
                        'Continuity of the blend to both faces.',
                        default="'G2'"),
        'first_edge': P(DOTTED,
                        "Edge 'Obj.EdgeN' the blend starts from on the first side (open edge).",
                        required=True),
        'first_face': P(DOTTED,
                        "Support face 'Obj.FaceN' owning first_edge, on the same object.",
                        default='the single face bounded by the edge'),
        'first_tension': P(Number(0.05, 10),
                           'Tangent magnitude factor of the blend at the first edge.',
                           default='1.0'),
        'name': P(NAME, 'Name for the created blend feature.', default="'Blend'"),
        'reverse': P(AnyOf(BOOLEAN, Enum(source='cad.blend:REVERSE_AUTO')),
                     "Whether the second edge runs opposite the first; 'auto' decides from the "
                     'edge directions.',
                     default="'auto'"),
        'second_edge': P(DOTTED,
                         "Edge 'Obj.EdgeN' the blend starts from on the second side (open edge).",
                         required=True),
        'second_face': P(DOTTED,
                         "Support face 'Obj.FaceN' owning second_edge, on the same object.",
                         default='the single face bounded by the edge'),
        'second_tension': P(Number(0.05, 10),
                            'Tangent magnitude factor of the blend at the second edge.',
                            default='1.0'),
        'section': P(Enum(source='cad.blend:SECTIONS', case_insensitive=True),
                     "Cross-section of the hermite mode: 'cubic' (G1/G2) or 'conic' (G1, rho sets "
                     'the fullness).',
                     default="'cubic'"),
        'rho': P(Number(0.05, 0.95),
                 'Conic fullness at the start of the first edge (0.5 is a parabola).',
                 default='0.5'),
        'rho_end': P(Number(0.05, 0.95),
                     'Conic fullness at the end of the first edge; differs from rho for a variable '
                     'section.',
                     default='rho'),
        'first_tension_end': P(Number(0.05, 10),
                               'Tension at the end of the first edge (variable section).',
                               default='first_tension'),
        'second_tension_end': P(Number(0.05, 10),
                                'Tension at the end of the second edge (variable section).',
                                default='second_tension'),
        'mode': P(Enum(source='cad.blend:MODES', case_insensitive=True),
                  "'hermite' (default) or 'rolling_ball': arcs of a ball of `radius` touching both "
                  'faces.',
                  default="'hermite'"),
        'radius': P(POSITIVE_LENGTH, 'Rolling-ball radius; required for mode rolling_ball.'),
        'ball_side': P(Enum(source='cad.blend:BALL_SIDES', case_insensitive=True),
                       "Side of the first face's normal the ball rolls on: 'normal' or 'reverse'.",
                       default="'normal'"),
        'first_hold': P(DOTTED,
                        "Hold line 'Obj.EdgeN' on the first support face; the blend starts from it "
                        'instead of first_edge (hermite mode). The face is not trimmed unless trim_support.',
                        default='None'),
        'second_hold': P(DOTTED,
                         "Hold line 'Obj.EdgeN' on the second support face; the blend starts from it "
                         'instead of second_edge (hermite mode). The face is not trimmed unless trim_support.',
                         default='None'),
        'trim_support': P(BOOLEAN,
                          'BUG-940: cut each held support face along its hold line, keep the part the blend '
                          'leaves, and sew it to the blend (needs first_hold or second_hold).',
                          default='False'),
    },
    'CAD.SURFACE.BOUNDARY': {
        'angle_tolerance': P(ANGLE,
                             'Largest allowed tangent angle between the patch and a G1/G2 support.',
                             default='1 deg'),
        'auto_poles': P(BOOLEAN,
                        'BUG-930: when the fit misses its gap or continuity tolerance, retry with more poles '
                        '(the ladder up to 60) and report the count used, instead of refusing. OD-10: on by '
                        'default, as the Boundary panel opens.',
                        default='True'),
        'boundary': P(ListOf(AnyOf(DOTTED, Mapping({'edge': DOTTED, 'continuity': Enum(source='cad.surface_create:LEVELS', case_insensitive=True), 'support': AnyOf(DOTTED, SUBELEMENT), 'scale': NUMBER}, required=('edge',), extra=False)), min_items=2),
                   "Two boundary edges, or a loop of three or more (a loop of 3 or 5+ edges is filled n-sided, "
                   "BUG-930): 'Obj.EdgeN', each or {edge, continuity G0/G1/G2, support face, "
                   'scale (tangent magnitude 0.05-5; 2- and 4-edge patches)}.',
                   required=True),
        'name': P(NAME, 'Name for the created boundary surface.', default="'Boundary'"),
        **dict.fromkeys(('anisotropy', 'boundaries', 'degree', 'frame', 'guides', 'max_degree', 'max_segments',
                         'method', 'points', 'tolerance_3d', 'tolerance_g1', 'wire'),
                        P(Refused('a loop of 3 or 5+ edges is filled n-sided from boundary; the fill keys belong to '
                                  'CAD.SURFACE.FILL'),
                          'Not accepted by CAD.SURFACE.BOUNDARY: the fill keys belong to CAD.SURFACE.FILL.')),
        'poles': P(COUNT, 'Poles per direction of the fitted patch (4-60).', default='12'),
        'tolerance': P(LENGTH, 'Largest allowed gap between the patch and its boundary curves.', default='0.01 mm'),
    },
    'CAD.SURFACE.CONTINUITY': {
        'edge': P(AnyOf(DOTTED, Mapping({'object': OBJECT, 'edge': INDEX}, required=('object',))),
                  'Seam edge shared by exactly two faces; the report compares those faces.',
                  default='None'),
        'first': P(_FIRST, 'First face of the pair.'),
        'g0_tolerance': P(LENGTH, 'G0 (positional gap) pass threshold.', default='0.01 mm'),
        'g1_tolerance': P(ANGLE, 'G1 (tangent angle) pass threshold.', default='0.5 deg'),
        'g2_absolute_per_mm': P(Number(0, None),
                                'Absolute G2 curvature-difference allowance, in 1/mm.',
                                default='1e-5'),
        'g2_relative': P(Number(0, None),
                         'Relative G2 curvature-difference allowance (fraction).',
                         default='0.01'),
        'refine_levels': P(Integer(quantity_ok=True),
                           'Number of station-refinement levels where the metrics still vary.',
                           default='4'),
        'search_tolerance': P(LENGTH,
                              'How far apart the two boundaries may be and still be paired as a '
                              'seam.',
                              default='1 mm'),
        'second': P(_FIRST, 'Second face of the pair.'),
        'stations': P(Integer(33, None, quantity_ok=True),
                      'Base sampling stations per seam span.',
                      default='33'),
        'worst': P(Integer(quantity_ok=True),
                   'How many worst stations to list per criterion.',
                   default='5'),
    },
    'CAD.SURFACE.DELETE_FACE': {
        'continuity': P(Enum(source='cad.surface_rework:CONTINUITIES', case_insensitive=True),
                        'Continuity of a boundary patch with the neighbouring faces.',
                        default="'G1'"),
        'delete': P(_SOURCES, "Faces 'Obj.FaceN' of one surface body to delete.", required=True),
        'name': P(NAME, 'Name for the created feature.', default="'DeleteFace'"),
        'patch': P(Enum(source='cad.surface_rework:PATCH_MODES', case_insensitive=True),
                   'How the opening is closed: auto, boundary (G0/G1 patch), fill (plate) or none.',
                   default="'auto'"),
        'poles': P(COUNT, 'Poles per direction of a boundary patch (4-60).', default='12'),
        'tolerance': P(LENGTH, 'Largest allowed gap of the patch to its surroundings.', default='0.01 mm'),
    },
    'CAD.SURFACE.DEFORM': {
        'angle': P(ANGLE, 'Bend or twist angle (bend within 180 deg, twist within 720 deg).'),
        'axis': P(Vector(NUMBER, 3), 'Bend or twist axis direction.', default='[0, 0, 1]'),
        'center': P(Vector(LENGTH, 3), 'Point the bend or twist is measured from.',
                    default='bounding box centre of the source'),
        'direction': P(Vector(NUMBER, 3), 'Direction along which a bend curves (not parallel to the axis).',
                       default='[1, 0, 0]'),
        'frame': P(_OP_FRAME, _OP_FRAME_TEXT, default="'target'"),
        'handles': P(ListOf(Mapping({'index': Vector(INTEGER, 3), 'offset': Vector(LENGTH, 3)},
                                    required=('index', 'offset'), extra=False), min_items=1),
                     'Lattice handles: {index: [i, j, k] (0-based), offset: [dx, dy, dz] lengths}.'),
        'lattice': P(Vector(INTEGER, 3), 'Lattice points per axis, 2 to 8 each, over the source bounding box.',
                     default='[3, 3, 3]'),
        'length': P(POSITIVE_LENGTH, 'Length the bend or twist angle acts over.'),
        'mode': P(Enum(source='cad.surface_deform:DEFORM_MODES', case_insensitive=True),
                  'bend, twist or lattice (free-form).', required=True),
        'name': P(NAME, 'Name for the created deform feature.', default="'Deform'"),
        'source': P(_SOURCES, "Faces to deform: whole objects ('Obj') or faces ('Obj.FaceN'); untrimmed "
                              'non-rational B-spline faces.', required=True),
        'tolerance': P(POSITIVE_LENGTH, 'Largest distance of the refined surface from the exact map; the '
                                        'surface is refined until it is within it.', default='0.01 mm'),
    },
    'CAD.SURFACE.DEVIATION': {
        'best_fit': P(BOOLEAN, 'Also report the rigid transform (translation, rotation) that best aligns the target '
                               'samples to a surface or mesh reference, and the deviation after it; nothing is '
                               'moved.', default='False'),
        'frame': P(_OP_FRAME, "target: points are in the target's Shape frame; world: they are world coordinates. "
                              'A reference object in another container is always compared where it is seen.',
                   default="'target'"),
        'points': P(ListOf(Vector(LENGTH, 3), min_items=1),
                    'Reference points [x, y, z] measured to the target surface.'),
        'reference': P(AnyOf(OBJECT, DOTTED),
                       "Reference object, sub-element ('Obj.FaceN') or mesh object to compare "
                       'against.'),
        'samples': P(Integer(2, None, quantity_ok=True),
                     'Sampling grid size per face side (samples x samples per face).',
                     default='12'),
        'target': P(AnyOf(OBJECT, DOTTED),
                    "Surface or solid (or one of its sub-elements 'Obj.FaceN') whose deviation is "
                    'measured; not a mesh.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Pass/fail threshold on the largest deviation.',
                       default='None (no pass/fail status)'),
        'worst': P(Integer(quantity_ok=True),
                   'How many worst points to list per direction.',
                   default='5'),
    },
    'CAD.SURFACE.TOLERANCE': {
        'limit': P(LENGTH, 'Edge tolerance or measured gap above which an edge counts as over the limit; free '
                           'edges within 100 x limit of each other are reported as open gaps.', default='0.01 mm'),
        'target': P(AnyOf(OBJECT, DOTTED), "Object or sub-element ('Obj.FaceN') whose edge tolerances are reported "
                                           '(read-only).', required=True),
        'worst': P(Integer(1, 500), 'How many of the worst edges to list.', default='10'),
    },
    'CAD.SURFACE.EDIT': {
        'action': P(Enum(source='cad.surface_edit:ACTIONS', case_insensitive=True),
                    "Edit to apply to the face's B-spline surface.",
                    required=True),
        'delta': P(Vector(LENGTH, 3), 'Displacement [x, y, z] applied to every listed pole.'),
        'direction': P(Enum(source='cad.surface_edit:DIRECTIONS', case_insensitive=True),
                       'Parametric direction of the knot to insert.',
                       default="'u'"),
        'locks': P(MAPPING,
                   'Sides whose boundary pole rows may not move: {side: G0|G1|G2} fixes 1-3 rows. '
                   'remove_knot / reduce_degree: those sides keep G0..G2 with the source (re-fitted, '
                   'measured, refused when it cannot; BUG-932).',
                   default='{} (none)'),
        'moves': P(ListOf(Mapping({'poles': ListOf(Vector(COUNT, 2), min_items=1), 'delta': Vector(LENGTH, 3), 'normal': LENGTH}, required=('poles',)), min_items=1),
                   'Several pole groups, each moved by its own delta [x, y, z] or normal (signed '
                   'length along the surface normal).'),
        'multiplicity': P(COUNT,
                          'Multiplicity of the inserted knot, up to the degree in that direction.',
                          default='1'),
        'name': P(NAME, 'Name for a new surface-edit feature.', default="'SurfaceEdit'"),
        'normal': P(LENGTH, 'Signed distance to move the listed poles along the surface normal.'),
        'parameter': P(_PARAMETER,
                       'Knot position as a fraction (0..1, exclusive) of the parameter range.',
                       default='0.5'),
        'poles': P(ListOf(Vector(COUNT, 2), min_items=1),
                   '1-based [u_index, v_index] poles to move by delta or normal, or to weight (set_weights).'),
        'weights': P(ListOf(Number(0.001, 1000), min_items=1),
                     'set_weights: the new weight of each listed pole (or one value for all of them); above 1 '
                     'pulls the surface toward the pole, below 1 pushes it away.'),
        'symmetry': P(_PLANE_2,
                      "Mirror each move onto the pole's partner across this origin plane.",
                      default='None'),
        'target': P(AnyOf(DOTTED, OBJECT),
                    "Face to edit ('Obj.FaceN' or a one-face object), or an existing surface-edit "
                    'feature to append to.',
                    required=True),
        'knot': P(INDEX,
                  'remove_knot: interior knot index (2-based, as listed by the knot readout) to remove.'),
        'tolerance': P(LENGTH,
                       'remove_knot / reduce_degree: largest allowed surface displacement.',
                       default='0.01 mm'),
        'u_degree': P(Integer(None, 25),
                      'New u degree (raise_degree: may only go up, current..25; reduce_degree: down).',
                      default='the current u degree'),
        'v_degree': P(Integer(None, 25),
                      'New v degree (raise_degree: may only go up, current..25; reduce_degree: down).',
                      default='the current v degree'),
    },
    'CAD.SURFACE.EXTEND': {
        'edge': P(DOTTED,
                  "Boundary edge 'Obj.EdgeN' of the face to extend across (not used with whole_boundary).",
                  default='required unless whole_boundary'),
        'face': P(DOTTED,
                  "Face 'Obj.FaceN' (same object) that owns the edge; required with whole_boundary.",
                  default='the single face bounded by the edge'),
        'length': P(LENGTH,
                    'Distance to extend the face beyond the edge (or beyond every edge with whole_boundary).',
                    default='required unless to_face or to_point'),
        'mode': P(Enum(source='cad.surface_utils:EXTEND_MODES', case_insensitive=True),
                  'natural: continue the surface; tangent / curvature: a G1 / G2 strip (with whole_boundary: a '
                  'strip per outer edge and the corners closed); auto: natural, falling back to a G2 strip.',
                  default="'natural'"),
        'name': P(NAME, 'Name for the created extend feature.', default="'Extend'"),
        'to_face': P(DOTTED, "Extend until this face 'Obj.FaceN' is reached (instead of length)."),
        'to_point': P(AnyOf(DOTTED, Vector(LENGTH, 3)),
                      "Extend until this vertex 'Obj.VertexN' or [x, y, z] point is reached (instead of length)."),
        'whole_boundary': P(BOOLEAN,
                            'Extend across every outer boundary edge of face by length, in the chosen mode (BUG-931).',
                            default='False'),
    },
    'CAD.SURFACE.FAIR': {
        'hold': P(Enum(source='cad.surface_deform:HOLDS', case_insensitive=True),
                  'Continuity kept at the outer rows: G0 holds the boundary, G1 two rows, G2 three.',
                  default="'G1'"),
        'max_deviation': P(POSITIVE_LENGTH, 'Largest sampled distance from the original surface.',
                           required=True),
        'name': P(NAME, 'Name for the created fair feature.', default="'Fair'"),
        'source': P(_SOURCES, "Faces to fair: whole objects ('Obj') or faces ('Obj.FaceN'); untrimmed "
                              'non-rational B-spline faces.', required=True),
    },
    'CAD.SURFACE.FILL': {
        'anisotropy': P(BOOLEAN, 'Surface::Filling Anisotropy flag.', default='False'),
        'boundaries': P(_BOUNDARIES,
                        "Closed loop of boundary edges ('Obj.EdgeN', or {edge, continuity "
                        'G0/G1/G2, support face}).'),
        'boundary': P(OBJECT,
                      'Wire/sketch object whose wire is filled, or a faceted body whose free-edge '
                      'loops are closed (legacy).'),
        'degree': P(COUNT,
                    'Surface::Filling starting degree.',
                    default='3 (retried at 2 on overshoot)'),
        'frame': P(_OP_FRAME, "method filling: target: [x, y, z] points are in the frame of the first boundary's container; "
                              'world: they are world coordinates. Boundaries, guides and points of other App::Parts '
                              'are used where the model shows them.', default="'target'"),
        'guides': P(_BOUNDARIES,
                    'Interior (unbound) curve constraints, same form as boundaries.',
                    default='None'),
        'iterations': P(COUNT, 'Surface::Filling iteration count.', default='2'),
        'max_degree': P(COUNT, 'Surface::Filling maximum degree; must be >= degree.', default='8'),
        'max_segments': P(COUNT, 'Surface::Filling maximum number of segments.', default='9'),
        'method': P(Enum(source='cad.filling:METHODS'),
                    'Fill algorithm: legacy Part.makeFilledFace / free-loop closing, a '
                    "constrained Surface::Filling, or 'constrained': one patch over 3-4 edges with a G0/G1 "
                    'condition per edge (GeomFill_ConstrainedFilling; the first and third edges face each other).',
                    default="'legacy'"),
        'name': P(NAME, 'Name for the created fill feature.', default="'Filled'"),
        'points': P(ListOf(AnyOf(Vector(LENGTH, 3), DOTTED), min_items=1),
                    "Points the surface must pass through: [x, y, z] lengths or 'Obj.VertexN'.",
                    default='None'),
        'points_on_curve': P(COUNT,
                             'Surface::Filling points sampled on each constraint curve.',
                             default='15'),
        'tolerance_2d': P(Number(0, None, exclusive_min=True),
                          'Surface::Filling 2D (parametric) tolerance.',
                          default='1e-5'),
        'tolerance_3d': P(LENGTH, 'Surface::Filling 3D tolerance (OD-10: as the Fill panel opens).', default='0.01 mm'),
        'tolerance_g1': P(ANGLE,
                          'Surface::Filling G1 (angular) tolerance.',
                          default='0.01 rad (Surface::Filling default)'),
        'tolerance_g2': P(Number(0, None, exclusive_min=True),
                          'Surface::Filling G2 (curvature) tolerance.',
                          default='0.1'),
        'wire': P(Integer(0, None), '0-based index of the wire of `boundary` to fill.', default='0'),
    },
    'CAD.SURFACE.FLATTEN': {
        'max_distortion': P(NUMBER, 'Largest edge strain in per cent of a non-developable face before it is '
                                    'refused (analytic faces unroll exactly).', default='1'),
        'auto_seams': P(Integer(0, 24), 'Number of extra seams cut automatically, each from the most strained '
                                        'interior point to the boundary or an earlier seam.', default='0'),
        'name': P(NAME, 'Name for the created flatten feature.', default="'Flatten'"),
        'seams': P(ListOf(AnyOf(DOTTED, OBJECT, ListOf(ListOf(LENGTH, 3, 3), min_items=2))),
                   "Cut lines the face opens along: an edge ('Obj.EdgeN'), a curve object, or a list of 3D points "
                   "on the face (snapped to the mesh and joined along it).", default='[]'),
        'source': P(AnyOf(DOTTED, OBJECT), "The face to unroll ('Obj.FaceN', or a one-face object).",
                    required=True),
        'tolerance': P(POSITIVE_LENGTH, 'Outline tolerance.', default='0.05 mm'),
    },
    'CAD.SURFACE.MATCH': {
        'continuity': P(_CONTINUITY, 'Continuity the target must reach on the seam.', default="'G2'"),
        'locks': P(ListOf(Enum(source='cad.match:SIDES')),
                   'Target sides (adjacent to the seam) whose pole columns stay fixed; no repeats.',
                   default='[] (none)'),
        'max_deformation': P(LENGTH,
                             'Largest allowed movement of the target surface; the match is refused'
                             ' beyond it.',
                             default='None (no limit)'),
        'name': P(NAME, 'Name for the created match feature.', default="'Match'"),
        'reference': P(AnyOf(DOTTED, OBJECT, ListOf(AnyOf(DOTTED, OBJECT), min_items=1)),
                       "Face the seam must match ('Obj.FaceN', or a one-face object); a list of faces"
                       ' that follow each other along the seam is a chain (SF-8).',
                       required=True),
        'curvature_scale': P(NUMBER,
                             'Seam curvature as a multiple of the reference curvature, 0 to 2 (G2 only;'
                             ' 1 is the exact G2 match, the seam stays G1 at any value).',
                             default='1'),
        'side': P(AnyOf(Enum(source='cad.match:SIDES'), Enum(source='cad.match:AUTO_SIDE')),
                  'Target boundary that lies on the seam.',
                  default="'auto'"),
        'target': P(AnyOf(DOTTED, OBJECT),
                    "Face whose seam pole rows are re-fitted ('Obj.FaceN', or a one-face object); "
                    'the source is not modified.',
                    required=True),
    },
    'CAD.SURFACE.SWEEP2': {
        'name': P(NAME, 'Name of the created two-rail sweep surface.', default="'TwoRailSweep'"),
        'profile': P(AnyOf(OBJECT, DOTTED), "Open profile curve (object or 'Obj.EdgeN') that starts on rail 1 and "
                                            'ends on rail 2.', required=True),
        'rail1': P(AnyOf(OBJECT, DOTTED), 'First rail curve; the profile starts on it.', required=True),
        'rail2': P(AnyOf(OBJECT, DOTTED), 'Second rail curve; the profile ends on it.', required=True),
        'stations': P(Integer(3, 200), 'Profiles placed along the rails (matched by arc-length '
                                                      'fraction).', default='33'),
        'tolerance': P(LENGTH, 'Largest distance (mm) the surface may leave a rail, and the largest gap between '
                               'the profile ends and the rail starts.', default='0.05 mm'),
    },
    'CAD.SURFACE.NETWORK': {
        'boundaries': P(ListOf(AnyOf(DOTTED, OBJECT, Mapping({'edge': DOTTED, 'continuity': Enum(source='cad.filling:ORDERS', case_insensitive=True), 'support': AnyOf(DOTTED, SUBELEMENT)}, required=('edge',), extra=False)), min_items=2, max_items=4),
                        "2 to 4 boundary edges ('Obj.EdgeN' or a one-edge object) for a GeomFill "
                        "surface; with fill_type 'constrained' 3 or 4 edges, each 'Obj.EdgeN' or "
                        '{edge, continuity G0/G1, support face} (BUG-1064).'),
        'fill_type': P(Enum(source='cad.network:FILL_KINDS', case_insensitive=True),
                       "GeomFill style of the boundary fill; 'constrained' is GeomFill_ConstrainedFilling "
                       'with a G0/G1 condition per edge (as CAD.SURFACE.FILL method=constrained).',
                       default="'stretch'"),
        'boundary': P(Refused('the wire form belongs to CAD.SURFACE.FILL; give boundaries'),
                      'Not accepted by CAD.SURFACE.NETWORK: the wire form belongs to CAD.SURFACE.FILL; give boundaries.'),
        'wire': P(Refused('the wire form belongs to CAD.SURFACE.FILL; give boundaries'),
                  'Not accepted by CAD.SURFACE.NETWORK: the wire form belongs to CAD.SURFACE.FILL; give boundaries.'),
        'max_degree': P(COUNT, "fill_type 'constrained': GeomFill_ConstrainedFilling maximum degree (as CAD.SURFACE.FILL).",
                        default='8'),
        'max_segments': P(COUNT, "fill_type 'constrained': maximum number of segments (as CAD.SURFACE.FILL).",
                          default='9'),
        'tolerance_3d': P(LENGTH, "fill_type 'constrained': 3D tolerance (as CAD.SURFACE.FILL).", default='0.01 mm'),
        'tolerance_g1': P(ANGLE, "fill_type 'constrained': G1 (angular) tolerance (as CAD.SURFACE.FILL).",
                          default='0.01 rad'),
        'guide_tangents': P(_GUIDE_TANGENTS,
                            "Gordon network only: leave an outer guide tangent to a face (as CAD.LOFT guide_tangents).",
                            default='None (guides only interpolated)'),
        'guides': P(_GUIDES, "Curves along v of the Gordon network ('Obj.EdgeN' or one-edge objects)."),
        'name': P(NAME, 'Name for the created surface feature.', default="'Network'"),
        'profiles': P(_GUIDES,
                      "Curves along u of the Gordon network ('Obj.EdgeN' or one-edge objects)."),
        'samples': P(Integer(2, 64),
                     'Interpolation points per span between profile/guide crossings.',
                     default='8'),
        'tolerance': P(LENGTH,
                       'Largest gap allowed where a profile crosses a guide.',
                       default='0.01 mm'),
    },
    'CAD.SURFACE.OFFSET': {
        'distance': P(LENGTH,
                      'Signed offset distance along the face normals (non-zero).',
                      required=True),
        'face_distances': P(MAPPING,
                            "Per-face signed distances {'Obj.FaceN': distance}; unlisted faces use distance. "
                            'Distances on one side join into one skin (step walls where neighbours differ); '
                            'distances on both sides give separate skins.',
                            default='None (one distance)'),
        'name': P(NAME, 'Name for the created offset feature.', default="'Offset'"),
        'source': P(_SOURCES,
                    "Faces to offset: whole objects ('Obj') or faces ('Obj.FaceN').",
                    required=True),
        'tolerance': P(LENGTH,
                       'Largest allowed |distance - offset| on the verified skin.',
                       default='0.01 mm'),
    },
    'CAD.SURFACE.ORIENT': {
        'action': P(Enum(source='cad.surface_rework:ORIENT_ACTIONS', case_insensitive=True),
                    'flip every listed face, or unify the normals of a connected surface.',
                    default="'flip'"),
        'name': P(NAME, 'Name for the created feature.', default="'Orient'"),
        'source': P(_SOURCES, "Faces to orient: whole objects ('Obj') or faces ('Obj.FaceN').", required=True),
    },
    'CAD.SURFACE.PLANAR': {
        'boundary': P(ListOf(AnyOf(DOTTED, OBJECT), min_items=1, single_ok=True),
                      "Closed boundary: objects or edges 'Obj.EdgeN' that must lie in one plane.",
                      required=True),
        'name': P(NAME, 'Name for the created planar surface.', default="'Planar'"),
        'tolerance': P(LENGTH, 'Largest allowed distance of the boundary from its plane.', default='0.01 mm'),
    },
    'CAD.SURFACE.PROFILE': {
        'angle': P(ANGLE, 'revolve: sweep angle (0, 360].', default='360 deg'),
        'axis': P(AnyOf(Enum(source='cad.surface_create:AXES', case_insensitive=True), DOTTED),
                  "revolve: axis X, Y, Z or an edge 'Obj.EdgeN'.",
                  default="'Z'"),
        'direction': P(AnyOf(Enum(source='cad.surface_create:PROFILE_DIRECTIONS', case_insensitive=True), DOTTED,
                             Vector(NUMBER, 3)),
                       "extrude: direction 'normal' (the profile's plane), X, Y, Z, [x, y, z], or a straight edge "
                       "'Obj.EdgeN' / planar face 'Obj.FaceN' the surface then follows.",
                       default="'normal'"),
        'frenet': P(BOOLEAN, 'sweep: keep the Frenet frame along the path.', default='False'),
        'kind': P(Enum(source='cad.surface_create:KINDS', case_insensitive=True),
                  'extrude, revolve or sweep an open or closed profile into a surface.',
                  default="'extrude'"),
        'length': P(LENGTH, 'extrude: distance.', default='required for extrude'),
        'name': P(NAME, 'Name for the created surface.', default="'ProfileSurface'"),
        'path': P(AnyOf(DOTTED, OBJECT), 'sweep: path curve.', default='required for sweep'),
        'profile': P(ListOf(AnyOf(DOTTED, OBJECT), min_items=1, single_ok=True),
                     "Profile curve: object or edge 'Obj.EdgeN', or a list of edges that join into one curve.",
                     required=True),
        'reversed': P(BOOLEAN, 'extrude: sweep against the direction.', default='False'),
        'symmetric': P(BOOLEAN, 'extrude / revolve: both sides of the profile.', default='False'),
    },
    'CAD.SURFACE.REBUILD': {
        'locks': P(MAPPING,
                   'Sides that keep the continuity a neighbour had with the source: {side: G0|G1|G2} '
                   '(u0, u1, v0, v1); the boundary pole rows are solved first and the kept class is '
                   'measured, refused when the new poles cannot carry it (BUG-932).',
                   default='{} (none)'),
        'name': P(NAME, 'Name for the created feature.', default="'Rebuild'"),
        'source': P(AnyOf(DOTTED, OBJECT), "Untrimmed face 'Obj.FaceN' (or a one-face object) to rebuild.", required=True),
        'tolerance': P(LENGTH, 'Largest allowed deviation of the rebuilt surface; refused above it.',
                       default='None (deviation reported only)'),
        'u_degree': P(COUNT, 'Degree in u (1-9).', default='the source face\'s (3 for a non-spline face)'),
        'u_poles': P(COUNT, 'Pole count in u.', required=True),
        'v_degree': P(COUNT, 'Degree in v (1-9).', default='the source face\'s (3 for a non-spline face)'),
        'v_poles': P(COUNT, 'Pole count in v.', required=True),
    },
    'CAD.SURFACE.RULED': {
        'align': P(Enum(source='cad.surface_create:ALIGN', case_insensitive=True),
                   'Curve direction match: auto (nearest ends), keep or reverse the second curve.',
                   default="'auto'"),
        'curves': P(ListOf(AnyOf(DOTTED, OBJECT), min_items=2),
                    "The two curves: objects or edges 'Obj.EdgeN'.",
                    required=True),
        'name': P(NAME, 'Name for the created ruled surface.', default="'Ruled'"),
    },
    'CAD.SURFACE.SEW': {
        'heal': P(BOOLEAN,
                  'Remove features smaller than the tolerance before sewing.',
                  default='False'),
        'name': P(NAME, 'Name for the created sewn feature.', default="'Sewn'"),
        'solid': P(BOOLEAN,
                   'Make the closed sewn shell a solid (refused if it stays open).',
                   default='False'),
        'sources': P(_SOURCES,
                     "Faces to sew: whole objects ('Obj') or single faces ('Obj.FaceN').",
                     required=True),
        'tolerance': P(LENGTH, 'Largest gap sewn (also the healing cap; OD-10: as the Sew panel opens).', default='1e-4 mm'),
    },
    'CAD.SURFACE.SYMMETRIC': {
        'continuity': P(_CONTINUITY,
                        'Continuity required across the mirror plane at the centreline.',
                        default="'G2'"),
        'half': P(_SOURCES,
                  "Faces of the half model: whole objects ('Obj') or faces ('Obj.FaceN').",
                  required=True),
        'locks': P(MAPPING,
                   'Per-side locks of the centreline faces: {side: G0|G1|G2}, fixing that many '
                   'pole rows.',
                   default='{} (none)'),
        'max_deformation': P(LENGTH,
                             'Largest allowed movement from the centreline constraint; refused '
                             'beyond it.',
                             default='None (no limit)'),
        'name': P(NAME, 'Name for the created symmetric feature.', default="'Symmetric'"),
        'plane': P(_PLANE_2, 'Mirror plane through the origin.', required=True),
        'plane2': P(_PLANE_2, 'Second mirror plane (a quarter or eighth model): the shell mirrored about plane is '
                              'mirrored again about this one.'),
        'solid': P(BOOLEAN, 'Make the sewn closed shell a solid.', default='False'),
        'tolerance': P(LENGTH, 'Sewing tolerance between the half and its mirror.', default='1e-3 mm'),
    },
    'CAD.SURFACE.THICKEN': {
        'face_offsets': P(Mapping(extra=True, text="an object (dict) mapping a source face 'Obj.FaceN' to [offset1, offset2]"),
                          "Per-face offsets: maps a source face reference 'Obj.FaceN' to [offset1,"
                          ' offset2] (two lengths). Listed faces use their own pair, the others '
                          'use offset1 / offset2; each pair obeys the same rules (offset1 + '
                          'offset2 above the tolerance). Faces that share an edge but differ get a'
                          ' step there. The faces it does not list take offset1 / offset2, or the '
                          'legacy thickness and side. Works with walls=direction.'),
        'name': P(NAME, 'Name for the created thicken feature.', default="'Thicken'"),
        'offset1': P(LENGTH,
                     "First Offset: how far the solid grows along the first picked face's normal "
                     '(the opposite way after reverse). Signed; give it instead of thickness.'),
        'offset2': P(LENGTH,
                     'Second Offset: how far the solid grows on the other side of the faces. '
                     'Signed; only with offset1. offset1 + offset2 must exceed the tolerance.',
                     default='0 mm'),
        'replace': P(WHOLE_OBJECT,
                     'An existing Thicken, or the add / cut result built on one, to rebuild: its '
                     'objects are removed (a target it consumed is shown again) and this Thicken '
                     'takes their place in the same command, so Result, Target and every value can'
                     ' change in one undo step. Refused for anything else and for one other '
                     'features are built on.'),
        'result': P(Enum(source='cad.surface_utils:RESULTS', case_insensitive=True, exact=True),
                    'What the thickened solid becomes: new (a separate solid, the default), add '
                    '(fused into target) or cut (cut out of target). add and cut need target; the '
                    'result is one feature that follows both the faces and the target.',
                    default='new'),
        'reverse': P(Boolean(strict=True),
                     "Reverse Direction: flips the first picked face's normal, swapping the sides "
                     'of the First and Second Offset. Only with offset1.',
                     default='False'),
        'side': P(Enum(source='cad.surface_utils:SIDES', case_insensitive=True, exact=True),
                  'Legacy: which side of the faces the thickness grows to (normal, reverse or '
                  'symmetric); only with thickness. With offset1 use reverse and offset2.',
                  default="'normal'"),
        'source': P(ListOf(AnyOf(WHOLE_OBJECT, FACE_DOTTED), min_items=1, single_ok=True),
                    "Faces to thicken: whole objects ('Obj') or faces ('Obj.FaceN'); edges and "
                    'vertices are not faces.',
                    required=True),
        'target': P(WHOLE_OBJECT,
                    'The solid body that result=add fuses the thickened solid into or result=cut '
                    'cuts it from (an object name, not a face). Refused for result=new, for a non-'
                    'solid, and for the body the source faces belong to.'),
        'thickness': P(POSITIVE_LENGTH,
                       'Legacy alias of offset1 for a one-sided or symmetric thickness; give '
                       'thickness or offset1, not both. Must be positive.'),
        'tolerance': P(POSITIVE_LENGTH,
                       'Largest allowed thickness error on the verified far skin; must be '
                       'positive.',
                       default='0.01 mm'),
        'wall_direction': P(PLACE_AXIS,
                            'Only with walls=direction: X, Y or Z, or [x, y, z]: the normal of the'
                            ' plane the boundary walls lie in (for a half model, the symmetry '
                            "plane's normal). Refused when it is within 15 degrees of the surface "
                            'normal at the boundary.'),
        'walls': P(Enum(source='cad.surface_utils:WALLS', case_insensitive=True, exact=True),
                   'Boundary walls: normal = ruled along the surface normals at the free boundary;'
                   ' direction = flush planar walls in the plane perpendicular to wall_direction, '
                   'for every free edge lying in such a plane (other free edges keep normal '
                   'walls).',
                   default='normal'),
    },
    'CAD.SURFACE.TO_NURBS': {
        'name': P(NAME, 'Name for the created feature.', default="'ToNurbs'"),
        'source': P(_SOURCES, "Faces to convert: whole objects ('Obj') or faces ('Obj.FaceN').", required=True),
    },
    'CAD.SURFACE.TRANSFORM': {
        'angle': P(ANGLE, 'Rotation angle (rotate).'),
        'axis': P(Vector(NUMBER, 3), 'Rotation axis direction (rotate).', default='[0, 0, 1]'),
        'center': P(Vector(LENGTH, 3), 'Centre of the rotation or scale.',
                    default='bounding box centre of the source'),
        'copy': P(BOOLEAN, 'Keep the source visible (a copy) instead of hiding it.', default='False'),
        'factor': P(AnyOf(NUMBER, Vector(NUMBER, 3)), 'Scale factor: one number or [sx, sy, sz] (scale).'),
        'frame': P(_OP_FRAME, _OP_FRAME_TEXT, default="'target'"),
        'mode': P(Enum(source='cad.surface_deform:TRANSFORM_MODES', case_insensitive=True),
                  'move, rotate or scale.', required=True),
        'name': P(NAME, 'Name for the created transform feature.', default="'Transform'"),
        'offset': P(Vector(LENGTH, 3), 'Move offset [dx, dy, dz] (move).'),
        'source': P(_SOURCES, "Surface bodies or faces to transform ('Obj' or 'Obj.FaceN').", required=True),
    },
    'CAD.SURFACE.TRIM': {
        'direction': P(Vector(NUMBER, 3),
                       'Direction [x, y, z] to project a curve tool along onto the target.',
                       default='None (the curve must already lie on the target)'),
        'discard': P(ListOf(Vector(LENGTH, 3), min_items=1),
                     'Points (within 1 mm of the target) whose pieces are removed after the split.',
                     default='None'),
        'frame': P(_OP_FRAME, _OP_FRAME_TEXT, default="'target'"),
        'keep': P(ListOf(Vector(LENGTH, 3), min_items=1),
                  'Points (within 1 mm of the target) whose pieces are kept after the split.',
                  default='None'),
        'mutual': P(BOOLEAN,
                    'Also cut the tool faces by the target and pick keep / discard pieces from both.',
                    default='False'),
        'name': P(NAME, 'Name for the created trim feature.', default="'Trim'"),
        'target': P(_SOURCES,
                    "Faces to trim: whole objects ('Obj') or faces ('Obj.FaceN').",
                    required=True),
        'tool': P(_SOURCES,
                  "Cutting tool: objects, faces ('Obj.FaceN') or edges ('Obj.EdgeN'); must be a "
                  'different object from the target.',
                  required=True),
    },
    'CAD.SURFACE.UNTRIM': {
        'loop': P(DOTTED, "mode='loop': an edge 'Obj.EdgeN' of the hole to remove."),
        'margin': P(LENGTH, "mode='all' on an unbounded surface (plane, cylinder, cone; BUG-932): how far the "
                            'natural surface reaches beyond the face on the unbounded axes (mm).',
                    default='a tenth of the face diagonal'),
        'mode': P(Enum(source='cad.surface_rework:UNTRIM_MODES', case_insensitive=True),
                  'all: the whole natural surface; holes: remove every inner loop; loop: one hole.',
                  default="'all'"),
        'name': P(NAME, 'Name for the created feature.', default="'Untrim'"),
        'source': P(AnyOf(DOTTED, OBJECT), "Face 'Obj.FaceN' (or a one-face object) to untrim.", required=True),
    },
    'CAD.SWEEP': {
        'auxiliary': P(OBJECT,
                       "Auxiliary spine curve for mode='auxiliary' (must differ from the path)."),
        'binormal': P(Vector(NUMBER, 3),
                      "Fixed binormal direction [x, y, z] for mode='binormal' (not the zero "
                      'vector).'),
        'cut': P(OBJECT,
                 'Remove the result from this body instead of creating a separate solid.',
                 default='None (a separate solid)'),
        'frenet': P(BOOLEAN, "Legacy switch for mode='frenet' (Frenet trihedron).", default='False'),
        'guide': P(AnyOf(DOTTED, OBJECT, ListOf(AnyOf(DOTTED, OBJECT), min_items=2, max_items=2)),
                   "Guide curve ('Obj.EdgeN' or a one-wire object) starting on the profile: the profile "
                   'is scaled so its pierce point rides the guide (one profile, uniform scale). A list of two '
                   'guides is a two-guide sweep: the chord between the two pierce points rides both guides '
                   '(turned and scaled along the path).',
                   default='None (no guide)'),
        'guide_scale': P(Enum(source='cad.sweep_ext:GUIDE_SCALES'),
                         "Two-guide sweep only (guide=[g1, g2]): 'uniform' scales the whole profile with the "
                         "guides' distance; 'across' stretches it only across the guides and keeps its height "
                         '(a true two-rail sweep). The guides may run beside the profile, not only on it.',
                         default="'uniform'"),
        'merge_faces': P(BOOLEAN,
                         'Merge coplanar / co-surface faces left split by the construction (Part::Refine).',
                         default='False'),
        'mode': P(Enum(source='cad.sweep_laws:MODES', case_insensitive=True),
                  'How the profile is oriented along the path.',
                  default="'corrected' ('frenet' if frenet is truthy)"),
        'name': P(NAME, 'Name for the created sweep feature.', default="'Sweep'"),
        'helix_axis': P(AnyOf(STRING, Vector(NUMBER, 3)),
                        "Axis of the helix path: global X/Y/Z or a direction (through helix_origin), or a "
                        "straight edge 'Obj.EdgeN' / line object that gives point and direction.",
                        default="'Z'"),
        'helix_origin': P(Vector(LENGTH, 3), 'A point the helix axis passes through (X/Y/Z or direction axis).',
                          default='[0, 0, 0] mm'),
        'helix_left': P(BOOLEAN, 'Left-handed helix.', default='False'),
        'helix_pitch': P(LENGTH, 'Sweep along a helix of this pitch that starts at the profile centre (no path '
                         'object needed): the thread / spring wizard.', default='None (sweep along path)'),
        'helix_turns': P(NUMBER, 'Number of turns of the helix path.', default='1'),
        'path': P(OBJECT, 'Spine object the profile is swept along (not with helix_pitch).',
                  default='None (required unless helix_pitch)'),
        'path_edges': P(ListOf(INDEX, min_items=1),
                        '1-based edge indices of the path object to use as the spine (must chain '
                        'end to end).',
                        default='None (all edges of the path)'),
        'profile': P(OBJECT, 'Single profile to sweep.'),
        'profile_orientation': P(Enum(source='cad.sweep_ext:ORIENTATIONS'),
                                 'Sweep each section where it lies, or turned about its centre so its plane is '
                                 'normal to the path (start/end tangency).',
                                 default="'as_drawn'"),
        'scale': P(AnyOf(Number(0, None, exclusive_min=True),
                         ListOf(AnyOf(Vector(NUMBER, 2), Vector(NUMBER, 3)), min_items=2)),
                   'Scale law along the path: an end scale (linear from 1), or a table [[s, '
                   'scale], ...] from s=0 to s=1, or a law per profile axis [[s, kx, ky], ...] '
                   "(kx along the profile's own X axis, ky along its Y, the axes the twist turns; "
                   'every row the same width). Stored as ScaleS + Scale, or ScaleS + ScaleX + ScaleY.',
                   default='None (constant scale 1)'),
        'sections': P(ListOf(OBJECT, min_items=1), 'Several profiles swept in order along the path.'),
        'solid': P(BOOLEAN, 'Make a solid (profile must be a closed wire).', default='True'),
        'thin': P(LENGTH,
                  'Make a thin wall of this thickness instead of a solid: a closed section gives a '
                  'wall (outer minus inner loop), an open one a round-ended band (thin_side left / right: one side only).',
                  default='None (solid)'),
        'thin_side': P(Enum(source='cad.feature_post:ALL_SIDES'),
                       'Which side of the section the thin wall lies on. A closed section: inside, outside or both. An open planar one: both (round-ended band), or left / right of its travel direction (one-sided band, square ends; seen from the positive side of the section plane).',
                       default="'both'"),
        'tolerance': P(LENGTH, 'Fit tolerance of a scale/twist law or guide sweep.', default='0.01 mm'),
        'transition': P(Enum(source='cad.features:SWEEP_TRANSITIONS'),
                        'How the profile turns at path corners.',
                        default="'Right corner'"),
        'twist': P(AnyOf(ANGLE, ListOf(Vector(AnyOf(NUMBER, ANGLE), 2), min_items=2)),
                   'Twist law along the path: an end angle (linear from 0), or a table [[s, '
                   'angle], ...] from s=0 to s=1.',
                   default='None (no twist)'),
        'twist_turns': P(NUMBER,
                         'Twist along the path in whole and part turns (1 = 360 deg; negative turns the other '
                         'way); the same linear law as twist. Not with twist.',
                         default='None (no twist)'),
    },
    'CAD.VISIBILITY.FACES': {
        'targets': P(ListOf(Mapping({'object': OBJECT, 'faces': INDICES}, required=('object',), extra=False), min_items=1),
                   'One {object, faces} per body: the 1-based face numbers (1 is Face1) to hide or show. '
                   'faces may be left out when showing, meaning every face of that body.',
                   required=True),
        'visible': P(BOOLEAN, 'Show (True) or hide (False) the faces.', default='False'),
    },
    'CAD.VISIBILITY.SET': {
        'isolate': P(BOOLEAN, 'Also hide every other shaped top-level object. isolate=false with no objects is '
                     'Exit Isolation: it shows again what the last isolate hid, as the Exit Isolation button.',
                     default='False'),
        'objects': P(OBJECTS,
                     'Bodies, folders or components to show or hide (containers recurse).',
                     default='required, except isolate=false alone (Exit Isolation)'),
        'visible': P(BOOLEAN, 'Show (True) or hide (False) the objects.', default='True'),
    },
    'CAD.WALL_THICKNESS': {
        'target': P(OBJECT,
                    'Solid whose minimum wall thickness is measured by inward ray casting.',
                    required=True),
    },
    'CFD.BAFFLE_DEFINE': {
        'faces': P(INDICES,
                   "1-based indices of the object's faces that form the baffle surface.",
                   default='all faces of the object'),
        'name': P(NAME,
                  'Display name of the new BAFFLE surface region (export name is normalised from '
                  'it).',
                  default="'Baffle'"),
        'object': P(OBJECT,
                    'Internal Name of the zero-thickness surface (non-solid) object to declare as '
                    'a baffle.',
                    required=True),
        'sides': P(Enum(source='cfd.solver_hints:BAFFLE_SIDES', case_insensitive=True),
                   "'two' (both faces see the flow: baffle_pair) or 'one' (one internal wall patch).",
                   default="'two'"),
        'thickness': P(LENGTH,
                       'A thickness above zero makes a CHT baffle (thickened_solid: the mesher inflates it '
                       'into a solid zone); two-sided only.',
                       default='0 mm (zero-thickness)'),
    },
    'CFD.CAP_ALL_OPENINGS': {
        'extension': P(LENGTH,
                       'Grow the fluid straight out of every opening by this length (an inlet/outlet '
                       'extension); the new end faces are named.',
                       default='0 mm'),
        'leak_max_gap': P(LENGTH, 'Largest gap reported as a leak by the extraction.',
                          default='as CFD.EXTRACT_INTERNAL'),
        'max_deviation': P(LENGTH, 'Declared repair budget used to read the walls (see policy).',
                           default='None'),
        'name': P(NAME, 'Name of the extracted fluid object.', default="'Fluid'"),
        'name_caps': P(BOOLEAN,
                       'Name the capped (or extended) end faces as surface regions of role unclassified.',
                       default='True'),
        'policy': P(Enum(source='prep.policy:RepairPolicy'), 'Repair policy that sets the working tolerance.',
                    default="'declared_tolerance'"),
        'region_name': P(NAME, 'Display name of the new FLUID volume region.', default="'Fluid'"),
        'tolerance': P(LENGTH, 'Sewing tolerance used to join a surface wall before its openings are read.',
                       default='policy budget'),
        'walls': P(OBJECTS,
                   'Internal Names of the duct wall bodies; every opening that can be capped is capped and '
                   'the fluid inside is extracted.',
                   required=True),
    },
    'CFD.CHT_SPLIT': {
        'close_gap': P(LENGTH,
                       'Close a gap up to this length before pairing: when the fluid and solid are '
                       'further apart than tolerance but not further than this, the measured gap '
                       'becomes the fuse tolerance and is disclosed.',
                       default='None (tolerance only)'),
        'fluid': P(OBJECT,
                   'Internal Name of the fluid body to imprint against the solid.',
                   required=True),
        'solid': P(OBJECT,
                   'Internal Name of the solid body whose contact faces with the fluid become the '
                   'CHT interface.',
                   required=True),
        'tolerance': P(LENGTH,
                       'Fuzzy value (mm after conversion) for the generalFuse that imprints the '
                       'fluid/solid contact.',
                       default='0.001 mm'),
    },
    'CFD.DETECT_OPENINGS': {
        'max_deviation': P(LENGTH,
                           'Declared repair budget used to read the walls (see policy).',
                           default='None'),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that sets the working tolerance.',
                    default="'declared_tolerance'"),
        'tolerance': P(LENGTH,
                       'Sewing tolerance used to join a surface wall before its free-edge loops '
                       'are read.',
                       default='policy budget (0.01 mm for declared_tolerance)'),
        'walls': P(OBJECTS,
                   'Internal Names of the wall bodies whose openings are proposed. Read-only: '
                   'nothing is capped or classified.',
                   required=True),
    },
    'CFD.ENCLOSURE.BOX': {
        'around': P(OBJECTS,
                    'Internal Name(s) of the model the domain is built around; their combined '
                    'bounding box sizes the result.',
                    required=True),
        'flow_axis': P(SIGNED_AXIS,
                       'Direction the fluid travels; upstream margin goes on the face it enters '
                       'through, downstream on the face it leaves by.',
                       default="'+x'"),
        'margins': P(_MARGINS,
                     'Flow-named clearances (upstream, downstream, side, top, bottom) added around'
                     " the model's bounding box.",
                     default='all margins 0 mm'),
        'name': P(NAME, 'Name for the new object CFD.ENCLOSURE.BOX creates.', default="'Enclosure'"),
        'obstacle_surface': P(NAME,
                              'With subtract_obstacles: name one wall surface over every face the around '
                              'bodies left in the fluid domain.',
                              default='None (the walls stay unnamed, with a warning)'),
        'padding': P(_PADDING,
                     "Per-box-face clearance around the model's bounding box, replacing the flow-"
                     'named margins.',
                     default='None (flow-named margins used); missing faces get 0 mm'),
        'subtract_obstacles': P(BOOLEAN,
                                'Also cut the around bodies out of the new enclosure in the same '
                                'command (one undo step).',
                                default='False'),
        'tag_faces': P(Mapping({'-x': Enum(source='cfd.solver_hints:TAG_ROLES', case_insensitive=True),
                                '+x': Enum(source='cfd.solver_hints:TAG_ROLES', case_insensitive=True),
                                '-y': Enum(source='cfd.solver_hints:TAG_ROLES', case_insensitive=True),
                                '+y': Enum(source='cfd.solver_hints:TAG_ROLES', case_insensitive=True),
                                '-z': Enum(source='cfd.solver_hints:TAG_ROLES', case_insensitive=True),
                                '+z': Enum(source='cfd.solver_hints:TAG_ROLES', case_insensitive=True)},
                               extra=False),
                       'Surface regions to create on the box faces, {side: role} with role ground, '
                       'symmetry, inlet, outlet or farfield (geometric roles; one region per role). '
                       'With subtract_obstacles the faces are tagged on the fluid domain.',
                       default='None (no regions created)'),
        'template': P(Enum(source='cfd.enclosure_templates:NAMES', case_insensitive=True),
                      'Size the clearances as multiples of the model flow length (external, '
                      'wind_tunnel, ground); an explicit margins entry overrides that clearance.',
                      default='None (margins used as given)'),
        'up_axis': P(SIGNED_AXIS,
                     'Up direction; top margin goes on the face it points to, bottom on the '
                     'opposite.',
                     default="'+z'"),
    },
    'CFD.ENCLOSURE.CUSTOM': {
        'around': P(OBJECTS,
                    'Internal Name(s) of the model the enclosure must contain (checked exactly); '
                    'their combined bounding box sizes the result.',
                    required=True),
        'bounds': P(Mapping({'min': Vector(LENGTH, 3), 'max': Vector(LENGTH, 3)}, required=('min', 'max')),
                    'Explicit enclosure box: world min and max corners [x, y, z] in length units.'),
        'name': P(NAME, 'Name for the new object CFD.ENCLOSURE.CUSTOM creates.', default="'Enclosure'"),
        'shape': P(OBJECT, 'Internal Name of an existing solid whose copy becomes the enclosure.'),
        'obstacle_surface': P(NAME,
                              'With subtract_obstacles: name one wall surface over every face the around '
                              'bodies left in the fluid domain.',
                              default='None (the walls stay unnamed, with a warning)'),
        'subtract_obstacles': P(BOOLEAN,
                                'Also cut the around bodies out of the new enclosure in the same '
                                'command (one undo step).',
                                default='False'),
    },
    'CFD.ENCLOSURE.CYLINDER': {
        'around': P(OBJECTS,
                    'Internal Name(s) of the model the domain is built around; their combined '
                    'bounding box sizes the result.',
                    required=True),
        'flow_axis': P(SIGNED_AXIS,
                       'Axis and direction of the tube; upstream/downstream margins extend it '
                       'along this axis.',
                       default="'+x'"),
        'margins': P(_MARGINS,
                     'Flow-named clearances: upstream/downstream lengthen the tube, side is the '
                     'radial clearance beyond the bounding-box corner.',
                     default='all margins 0 mm'),
        'name': P(NAME,
                  'Name for the new object CFD.ENCLOSURE.CYLINDER creates.',
                  default="'Enclosure'"),
        'obstacle_surface': P(NAME,
                              'With subtract_obstacles: name one wall surface over every face the around '
                              'bodies left in the fluid domain.',
                              default='None (the walls stay unnamed, with a warning)'),
        'subtract_obstacles': P(BOOLEAN,
                                'Also cut the around bodies out of the new enclosure in the same '
                                'command.',
                                default='False'),
    },
    'CFD.ENCLOSURE.SPHERE': {
        'around': P(OBJECTS,
                    'Internal Name(s) of the model the domain is built around; their combined '
                    'bounding box sizes the result.',
                    required=True),
        'clearance': P(LENGTH,
                       "Clearance added to the model's circumscribing radius to size the sphere; "
                       'not with radius.',
                       default='0 mm (the circumscribing sphere)'),
        'name': P(NAME, 'Name for the new object CFD.ENCLOSURE.SPHERE creates.', default="'Enclosure'"),
        'radius': P(LENGTH,
                    "Explicit sphere radius; must be positive and at least the model's "
                    'circumscribing radius. Not with clearance.',
                    default='None (circumscribing radius + clearance)'),
        'obstacle_surface': P(NAME,
                              'With subtract_obstacles: name one wall surface over every face the around '
                              'bodies left in the fluid domain.',
                              default='None (the walls stay unnamed, with a warning)'),
        'subtract_obstacles': P(BOOLEAN,
                                'Also cut the around bodies out of the new enclosure in the same '
                                'command.',
                                default='False'),
    },
    'CFD.EXTRACT_INTERNAL': {
        'caps': P(ListOf(Mapping({'centre': Vector(AnyOf(LENGTH, NUMBER), 3), 'normal': Vector(NUMBER, 3), 'radius': AnyOf(LENGTH, NUMBER)}, required=('centre', 'normal', 'radius'))),
                  'Openings of an open duct to seal: each cap is a disc plug at centre (mm), '
                  'facing normal (unitless direction), of radius (mm).',
                  default='None (no caps)'),
        'caps_accepted': P(ListOf(STRING),
                           'Ids (from CFD.DETECT_OPENINGS) of the proposed openings to cap, e.g. '
                           "'Manifold:O2'. Only these are capped; a proposal that needs review is "
                           'refused with its reason.',
                           default='None (no proposed opening is capped)'),
        'contact_tolerance': P(LENGTH,
                               'Distance (mm after conversion) below which two walls count as '
                               'touching for leak detection.',
                               default='1e-6 mm'),
        'enclosures': P(ListOf(OBJECT),
                        'Names (a subset of walls) of closed surface walls whose bounded volume is'
                        ' itself the fluid (a capped duct skin).',
                        default='None'),
        'leak_max_gap': P(LENGTH,
                          'Largest joint gap (mm after conversion) searched for and reported as a '
                          'leak.',
                          default='10 mm'),
        'max_deviation': P(LENGTH,
                           'Declared repair budget used to read the walls (see policy).',
                           default='None'),
        'name': P(NAME,
                  'Base name of the extracted fluid object(s); a 3-digit index is appended when '
                  'there are several cavities.',
                  default="'Fluid'"),
        'openings': P(ListOf(DOTTED),
                      "Picked planar end faces 'Object.FaceN' of a closed solid duct; each face's "
                      'inner loops are sealed by a plug for extraction.',
                      default='None (no plugs)'),
        'outside': P(Vector(AnyOf(LENGTH, NUMBER), 3),
                     'A world point [x, y, z] known to be outside the fluid; with seed, a leak is '
                     "the seed's fluid reaching it.",
                     default='None (the far field)'),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that sets the working tolerance.',
                    default="'declared_tolerance'"),
        'port_names': P(MAPPING,
                        "Names for accepted openings, {'Object:O1': 'Inlet A'}: each is kept on the "
                        'extracted fluid as a surface region on the fluid face in that opening. '
                        "Unclassified unless port_roles gives the role (a name is never read as a role); "
                        'when this call replaces an out-of-date fluid, the role the region of that name '
                        'had is kept.',
                        default='None'),
        'port_roles': P(MAPPING,
                        "Surface role for named openings, {'Object:O1': 'inlet'}: each key must also be in "
                        'port_names, each role is one of the surface roles (inlet, outlet, wall, ...). '
                        'Set on the opening region in this call, so no SEM.SURFACE.CLASSIFY follows.',
                        default='None (openings are unclassified)'),
        'region_name': P(NAME,
                         "Display name of the FLUID volume region(s) created; ' <n>' is appended "
                         'when there are several cavities.',
                         default="'Fluid'"),
        'seed': P(Vector(AnyOf(LENGTH, NUMBER), 3),
                  'A world point [x, y, z] inside the fluid; switches leak detection to '
                  'connectivity from this point and selects its cavity.',
                  default='None (pairwise joint-gap leak detection)'),
        'seeds': P(ListOf(Vector(AnyOf(LENGTH, NUMBER), 3)),
                   'Several world points [x, y, z], each inside a fluid region to keep; every '
                   'connected fluid volume holding a seed is extracted, the others are left '
                   'alone. Combines with seed.',
                   default='None'),
        'tolerance': P(LENGTH,
                       'Working tolerance used to read the walls.',
                       default='policy budget (0.01 mm for declared_tolerance)'),
        'walls': P(OBJECTS,
                   'Internal Names of the wall bodies (or App::Part / group assemblies) that '
                   'enclose the fluid.',
                   required=True),
    },
    'CFD.EXTRACT_PREPARED': {
        'cap_openings': P(BOOLEAN,
                          'First cap each open wall with PREP.CAP_OPENING (default tolerance) '
                          'before extraction.',
                          default='False'),
        'caps_accepted': P(ListOf(STRING),
                           'Ids (from CFD.DETECT_OPENINGS) of the proposed openings to cap, e.g. '
                           "'Manifold:O2'. Only these are capped; a proposal that needs review is "
                           'refused with its reason.',
                           default='None (no proposed opening is capped)'),
        'contact_tolerance': P(LENGTH,
                               'Distance (mm after conversion) below which two walls count as '
                               'touching for leak detection.',
                               default='1e-6 mm'),
        'leak_max_gap': P(LENGTH,
                          'Largest joint gap (mm after conversion) searched for and reported as a '
                          'leak.',
                          default='10 mm'),
        'max_deviation': P(LENGTH,
                           'Repair budget of the cap stage (PREP.CAP_OPENING, when cap_openings is '
                           'true) and of the extraction stage.',
                           default='None'),
        'name': P(NAME,
                  'Base name of the extracted fluid object(s); a 3-digit index is appended when '
                  'there are several cavities.',
                  default="'Fluid'"),
        'name_caps': P(BOOLEAN,
                       'Create an interface_side surface region for every cap (and plugged '
                       'opening) created.',
                       default='False'),
        'openings': P(ListOf(DOTTED),
                      "Picked planar end faces 'Object.FaceN' of a closed solid duct; each face's "
                      'inner loops are sealed by a plug for extraction.',
                      default='None (no plugs)'),
        'outside': P(Vector(AnyOf(LENGTH, NUMBER), 3),
                     'A world point [x, y, z] known to be outside the fluid; with seed, a leak is '
                     "the seed's fluid reaching it.",
                     default='None (the far field)'),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy of the cap stage (PREP.CAP_OPENING, when cap_openings is true) and '
                    'of the extraction stage.',
                    default="'declared_tolerance'"),
        'port_names': P(MAPPING,
                        "Names for accepted openings, {'Object:O1': 'Inlet A'}: each is kept on the "
                        'extracted fluid as a surface region on the fluid face in that opening. '
                        "Unclassified unless port_roles gives the role (a name is never read as a role); "
                        'when this call replaces an out-of-date fluid, the role the region of that name '
                        'had is kept.',
                        default='None'),
        'port_roles': P(MAPPING,
                        "Surface role for named openings, {'Object:O1': 'inlet'}: each key must also be in "
                        'port_names, each role is one of the surface roles (inlet, outlet, wall, ...). '
                        'Set on the opening region in this call, so no SEM.SURFACE.CLASSIFY follows.',
                        default='None (openings are unclassified)'),
        'region_name': P(NAME,
                         "Display name of the FLUID volume region(s) created; ' <n>' is appended "
                         'when there are several cavities.',
                         default="'Fluid'"),
        'seed': P(Vector(AnyOf(LENGTH, NUMBER), 3),
                  'A world point [x, y, z] inside the fluid; switches leak detection to '
                  'connectivity from this point and selects its cavity.',
                  default='None (pairwise joint-gap leak detection)'),
        'seeds': P(ListOf(Vector(AnyOf(LENGTH, NUMBER), 3)),
                   'Several world points [x, y, z], each inside a fluid region to keep; every '
                   'connected fluid volume holding a seed is extracted, the others are left '
                   'alone. Combines with seed.',
                   default='None'),
        'tolerance': P(LENGTH,
                       'Working tolerance of the cap stage (PREP.CAP_OPENING, when cap_openings is '
                       'true) and of the extraction stage.',
                       default='policy budget (0.01 mm for declared_tolerance)'),
        'walls': P(ListOf(OBJECT, min_items=1),
                   'Internal Names of the wall bodies; open walls are capped first when '
                   'cap_openings is set.',
                   required=True),
    },
    'CFD.FAN_SURFACE': {
        'direction': P(Enum(source='cfd.solver_hints:FAN_DIRECTIONS', case_insensitive=True),
                       "Flow along ('normal') or against ('reverse') the surface normal, recorded as intent.",
                       default="'normal'"),
        'faces': P(INDICES,
                   "1-based indices of the object's faces that form the fan disk.",
                   default='all faces of the object'),
        'name': P(NAME, 'Display name of the new fan_disk surface region.', default="'Fan'"),
        'object': P(OBJECT,
                    'Internal Name of the disc or sheet (non-solid) object that is the fan surface.',
                    required=True),
        'pressure_rise_pa': P(NUMBER,
                              'Pressure rise in pascal, recorded as intent text for the solver (not a '
                              'boundary condition FoamCAD sets).',
                              default='None'),
    },
    'CFD.INTERFACE_REPORT': {
        'bodies': P(ListOf(OBJECT, min_items=2),
                    'Internal Names of two or more solid bodies whose pairwise interfaces are '
                    'classified: overlapping, conformal, non-conformal, edge contact, gapped. '
                    'Read-only; nothing is imprinted, merged or named.',
                    required=True),
        'max_gap': P(LENGTH,
                     'Largest nearest distance (mm after conversion) still reported as a gap; '
                     'farther pairs are separate.',
                     default='10 mm'),
        'tolerance': P(LENGTH,
                       'Distance (mm after conversion) within which two bodies count as touching.',
                       default='0.001 mm'),
    },
    'CFD.MIDSURFACE': {
        'max_thickness': P(POSITIVE_LENGTH,
                           'Largest wall thickness to treat as thin; a wall thicker than this is '
                           'left alone. Omitted: a wall is thin when its thickness is at most a '
                           "quarter of its patch's linear size (cfd.cuts:THIN_RATIO).",
                           default='None (the thin-ratio rule)'),
        'name': P(NAME, 'Name of the new object holding the mid-plane patches.',
                  default="'Midsurface'"),
        'object': P(OBJECT,
                    'Internal Name of the thin-walled solid; its planar parallel wall pairs give '
                    'the patches. The solid is left unchanged.',
                    required=True),
        'region_name': P(NAME,
                         'Display name of the thin_wall surface region over the patches.',
                         default="'Midsurface'"),
    },
    'CFD.OVERSET_REGION': {
        'around': P(OBJECTS,
                    'Internal Name(s) of the body the component region follows; their combined '
                    'bounding box sizes the result.',
                    required=True),
        'background': P(OBJECT,
                        'Internal Name of the solid background fluid domain the region overlaps '
                        '(left unchanged).',
                        required=True),
        'donor_search': P(_DONOR_SEARCH,
                          'Not accepted by CFD.OVERSET_REGION: the mesher decides it (section 17.5);'
                          " FoamCAD publishes the region's geometry and meshing intent only."),
        'flow_axis': P(SIGNED_AXIS,
                       'Flow direction used to place the flow-named margins around the body.',
                       default="'+x'"),
        'fringe_layers': P(_DONOR_SEARCH,
                           'Not accepted by CFD.OVERSET_REGION: the mesher decides it (section '
                           "17.5); FoamCAD publishes the region's geometry and meshing intent "
                           'only.'),
        'hole_cutting': P(_DONOR_SEARCH,
                          'Not accepted by CFD.OVERSET_REGION: the mesher decides it (section 17.5);'
                          " FoamCAD publishes the region's geometry and meshing intent only."),
        'interpolation_order': P(_INTERPOLATION_ORDER,
                                 'Not accepted by CFD.OVERSET_REGION: the solver decides it (section'
                                 " 17.5); FoamCAD publishes the region's geometry and meshing "
                                 'intent only.'),
        'interpolation_scheme': P(_INTERPOLATION_ORDER,
                                  'Not accepted by CFD.OVERSET_REGION: the solver decides it '
                                  "(section 17.5); FoamCAD publishes the region's geometry and "
                                  'meshing intent only.'),
        'margins': P(_MARGINS,
                     "Flow-named clearances of the region box around the body's bounding box, keyed "
                     "upstream, downstream, side, top and bottom (x, y and z are not keys). Unlike the "
                     "panel, whose Envelope cushion starts at 1 mm on every side, the default here is "
                     "no clearance.",  # M7 D-B030-4
                     default='all margins 0 mm'),
        'motion': P(_INTERPOLATION_ORDER,
                    'Not accepted by CFD.OVERSET_REGION: the solver decides it (section 17.5); '
                    "FoamCAD publishes the region's geometry and meshing intent only."),
        'motion_solver': P(_INTERPOLATION_ORDER,
                           'Not accepted by CFD.OVERSET_REGION: the solver decides it (section '
                           "17.5); FoamCAD publishes the region's geometry and meshing intent "
                           'only.'),
        'name': P(NAME, 'Name for the new object CFD.OVERSET_REGION creates.', default="'Overset'"),
        'refinement_level': P(INTEGER,
                              'Mesh refinement level published as meshing intent only (not acted '
                              'on).',
                              default='None (not published)'),
        'region_name': P(NAME, 'Display name of the new OVERSET volume region.', default="'Overset'"),
        'target_size': P(LENGTH,
                         'Target cell size published as meshing intent only (not acted on).',
                         default='None (not published)'),
        'up_axis': P(SIGNED_AXIS, 'Up direction for the top/bottom margins.', default="'+z'"),
        'velocity': P(_INTERPOLATION_ORDER,
                      'Not accepted by CFD.OVERSET_REGION: the solver decides it (section 17.5); '
                      "FoamCAD publishes the region's geometry and meshing intent only."),
    },
    'CFD.PERIODIC_SECTOR': {
        'angle': P(ANGLE,
                   'Sector angle; 360 divided by it must be a whole number of at least 2.',
                   required=True),
        'axis': P(AnyOf(Enum(source='cfd.cuts:PERIODIC_AXES', case_insensitive=True), Vector(NUMBER, 3)),
                  "Rotation axis: 'X', 'Y', 'Z' or a direction [x, y, z] (unitless).",
                  default="'Z'"),
        'base': P(Vector(LENGTH, 3), 'A point [x, y, z] on the axis.', default='[0, 0, 0] mm'),
        'name': P(NAME, 'Name of the new sector object.', default="'PeriodicSector'"),
        'object': P(OBJECT, 'Internal Name of the fluid domain to cut a sector from.', required=True),
        'region_name': P(NAME,
                         "Base name of the two periodic_side regions ('<name> A', '<name> B') and "
                         'their pairing.',
                         default="'Periodic'"),
        'start': P(ANGLE,
                   'Angle of the first cut half-plane, measured about the axis from its reference '
                   'direction (for Z: the +X axis).',
                   default='0 deg'),
        'verify_periodicity': P(BOOLEAN,
                                'Refuse a domain that does not map onto itself under a rotation '
                                'by the sector angle; False asserts it without checking.',
                                default='True'),
    },
    'CFD.POROUS_JUMP': {
        'faces': P(INDICES,
                   "1-based indices of the object's faces that form the porous-jump surface.",
                   default='all faces of the object'),
        'loss_coefficient': P(NUMBER,
                              'Loss coefficient K (at least 0), recorded as intent text for the solver.',
                              default='None'),
        'name': P(NAME, 'Display name of the new porous_jump surface region.', default="'Porous jump'"),
        'object': P(OBJECT,
                    'Internal Name of the sheet (non-solid) object that is the porous screen.',
                    required=True),
    },
    'CFD.POROUS_REGION': {
        'axis': P(Vector(NUMBER, 3),
                  "Direction of the zone cylinder's axis as three plain numbers [x, y, z] (unitless): the "
                  "panel's +z is [0, 0, 1], -x is [-1, 0, 0]. Radius, height and base are quantities with a "
                  "unit, e.g. {'value': 50, 'unit': 'mm'}.",  # M7 D-B030-5
                  default='[0, 0, 1]'),
        'axis_from': P(FACE_DOTTED,
                       "A cylindrical face ('Object.FaceN', e.g. a shaft, hub or bore): the zone cylinder "
                       'takes its axis, base, radius and height from it. Replaces axis/base/radius/height.',
                       default='None (zone given explicitly)'),
        'base': P(Vector(LENGTH, 3),
                  "Centre of the zone cylinder's base face [x, y, z] in world coordinates.",
                  default='[0, 0, 0] mm'),
        'fluid': P(OBJECT, 'Internal Name of the fluid body to split by the zone.', required=True),
        'height': P(LENGTH, 'Height of the zone cylinder along its axis.'),
        'lengths': P(Vector(LENGTH, 3), 'Edge lengths [x, y, z] of the zone box.'),
        'name': P(NAME, 'Name of the new inside-zone object.', default="'Porous'"),
        'outside_name': P(NAME,
                          'Name of the new object holding the stationary fluid outside the zone.',
                          default="'Stationary'"),
        'outside_region_name': P(NAME,
                                 'Display name of the stationary volume region; renames the '
                                 "fluid's existing region when it already had one.",
                                 default="'Stationary fluid' (or the existing region's name, kept)"),
        'position': P(Vector(LENGTH, 3),
                      "World position [x, y, z] of the zone box's minimum corner.",
                      default='[0, 0, 0] mm'),
        'radius': P(LENGTH, 'Radius of the zone cylinder.'),
        'region_name': P(NAME, 'Display name of the new porous volume region.', default="'Porous'"),
        'zone': P(_ZONE,
                  "Zone shape: a parametric 'cylinder' or 'box' built from the other keys, or the "
                  'internal Name of an existing solid body.',
                  default="'cylinder'"),
        'zone_margin': P(LENGTH,
                         'Clearance added around the axis_from face on every side (radially and at both '
                         'ends).',
                         default='0 mm'),
    },
    'CFD.REFINEMENT_VOLUME': {
        'around': P(OBJECTS,
                    'Internal Name(s) of the selection the refinement box surrounds; their '
                    'combined bounding box sizes the result.',
                    required=True),
        'extend': P(Mapping({'upstream': LENGTH, 'downstream': LENGTH}, extra=False),
                    'Extra length added on the upstream (inflow) and downstream (wake) faces along'
                    ' the flow direction.',
                    default='no extension'),
        'flow_axis': P(SIGNED_AXIS,
                       'Flow direction: in flow-named mode it orients margins; in per-side mode it'
                       ' says which faces extend applies to.',
                       default="'+x' in flow-named mode, None in per-side mode"),
        'flow_ref': P(AnyOf(Enum(source='direct.pull_result:_AXES', extra=('-X', '-Y', '-Z'), case_insensitive=True), DOTTED, OBJECT),
                      "Flow direction taken from a planar face's normal ('Object.FaceN'), a "
                      "straight edge ('Object.EdgeN'), a datum-line object, or an axis name; a "
                      "leading '-' reverses it. Snapped to the nearest axis.",
                      default='None'),
        'level': P(Integer(1, 20),
                   'Refinement level 1..20, recorded in the refinement_volume artifact as the '
                   "mesher's intent.",
                   default='None'),
        'margin': P(LENGTH,
                    'Uniform clearance on all six faces, overridden face by face by padding.',
                    default='0 mm'),
        'margins': P(_MARGINS,
                     'Flow-named clearances (with flow_axis/up_axis) of the refinement box around '
                     'the selection.',
                     default='all margins 0 mm'),
        'name': P(NAME,
                  'Name for the new object CFD.REFINEMENT_VOLUME creates.',
                  default="'Refinement'"),
        'padding': P(_PADDING,
                     'Per-face clearance overriding the uniform margin on the named faces.',
                     default='every face at margin'),
        'preset': P(Enum(source='cfd.solver_hints:REFINEMENT_PRESET_NAMES', case_insensitive=True),
                    'One-choice sizing (body_of_influence, near_wall, wake, far_wake): margin, wake '
                    'extension and intent level as multiples of the selection length; an explicit margin, '
                    'padding, extend or level overrides the preset. Wake presets need a flow direction.',
                    default='None (margins as given)'),
        'up_axis': P(SIGNED_AXIS, 'Up direction for top/bottom flow-named margins.', default="'+z'"),
    },
    'CFD.ROTATING_REGION': {
        'axis': P(Vector(NUMBER, 3),
                  "Direction of the zone cylinder's axis as three plain numbers [x, y, z] (unitless): the "
                  "panel's +z is [0, 0, 1], -x is [-1, 0, 0]. Radius, height and base are quantities with a "
                  "unit, e.g. {'value': 50, 'unit': 'mm'}.",  # M7 D-B030-5
                  default='[0, 0, 1]'),
        'axis_from': P(FACE_DOTTED,
                       "A cylindrical face ('Object.FaceN', e.g. a shaft, hub or bore): the zone cylinder "
                       'takes its axis, base, radius and height from it. Replaces axis/base/radius/height.',
                       default='None (zone given explicitly)'),
        'base': P(Vector(LENGTH, 3),
                  "Centre of the zone cylinder's base face [x, y, z] in world coordinates.",
                  default='[0, 0, 0] mm'),
        'fluid': P(OBJECT, 'Internal Name of the fluid body to split by the zone.', required=True),
        'height': P(LENGTH, 'Height of the zone cylinder along its axis.'),
        'lengths': P(Vector(LENGTH, 3), 'Edge lengths [x, y, z] of the zone box.'),
        'name': P(NAME, 'Name of the new inside-zone object.', default="'Rotating'"),
        'outside_name': P(NAME,
                          'Name of the new object holding the stationary fluid outside the zone.',
                          default="'Stationary'"),
        'outside_region_name': P(NAME,
                                 'Display name of the stationary volume region; renames the '
                                 "fluid's existing region when it already had one.",
                                 default="'Stationary fluid' (or the existing region's name, kept)"),
        'position': P(Vector(LENGTH, 3),
                      "World position [x, y, z] of the zone box's minimum corner.",
                      default='[0, 0, 0] mm'),
        'radius': P(LENGTH, 'Radius of the zone cylinder.'),
        'region_name': P(NAME, 'Display name of the new rotating volume region.', default="'Rotating'"),
        'zone': P(_ZONE,
                  "Zone shape: a parametric 'cylinder' or 'box' built from the other keys, or the "
                  'internal Name of an existing solid body.',
                  default="'cylinder'"),
        'zone_margin': P(LENGTH,
                         'Clearance added around the axis_from face on every side (radially and at both '
                         'ends).',
                         default='0 mm'),
    },
    'CFD.PROXIMITY_HINTS': {
        'apply': P(BOOLEAN,
                   'Write the target size as a size hint on the surface regions that contain the faces; '
                   'False only reports.',
                   default='True'),
        'bodies': P(ListOf(OBJECT, min_items=2),
                    'Internal Names of two or more bodies whose mutual gaps are measured.', required=True),
        'cells_across': P(Integer(1, 100), 'Cells to place across a gap (target size = gap / cells_across).',
                          default='3'),
        'max_gap': P(LENGTH, 'Gaps up to this width (but not touching) are turned into hints.',
                     required=True),
    },
    'CFD.SIZE_HINT': {
        'clear': P(BOOLEAN, 'Remove the size and curvature hints from the regions.', default='False'),
        'curvature_points': P(Integer(4, 360),
                              'Cells the mesher is asked to put around a full circle of curved faces '
                              '(intent).',
                              default='None'),
        'regions': P(ListOf(SEMANTIC_ID, min_items=1, single_ok=True),
                     'Stable ids of the regions that carry the hint.', required=True),
        'target_size': P(LENGTH, 'Target cell size on the region (intent for the mesher).',
                         default='None'),
    },
    'CFD.SUBTRACT_OBSTACLE': {
        'enclosure': P(OBJECT,
                       'Internal Name of the enclosure solid the obstacle(s) are cut from.',
                       required=True),
        'name': P(NAME,
                  'Name for the new object CFD.SUBTRACT_OBSTACLE creates.',
                  default="'FluidDomain'"),
        'name_walls': P(Enum(source='cfd.solver_prep:WALL_NAMING', case_insensitive=True),
                        "Also name the obstacle wall faces: 'combined' (one wall region) or "
                        "'per_obstacle' (one region per obstacle) in the same step.",
                        default="'none'"),
        'obstacle': P(OBJECT, 'Internal Name of the single body to subtract.'),
        'obstacles': P(OBJECTS,
                       'Internal Names of several distinct, non-overlapping bodies to subtract in '
                       'one step (via a Part::MultiFuse).'),
        'region_name': P(NAME,
                         'Display name of the new FLUID volume region (unused when the enclosure '
                         'is already a named fluid volume, which keeps its region).',
                         default="'Fluid'"),
        'wall_prefix': P(NAME,
                         'Name (combined) or name prefix (per obstacle) of the wall regions created by '
                         'name_walls.',
                         default="'Wall'"),
    },
    'CFD.SYMMETRY_CUT': {
        'keep': P(Enum(source='cfd.cuts:KEEP_SIDES', case_insensitive=True),
                  'Which side of the plane to keep.', default="'positive'"),
        'name': P(NAME, 'Name of the new half-domain object.', default="'SymmetryHalf'"),
        'object': P(OBJECT, 'Internal Name of the fluid domain to cut.', required=True),
        'offset': P(LENGTH,
                    "Position of the plane along its normal (plane XZ: the Y coordinate).",
                    default='0 mm'),
        'normal': P(Vector(NUMBER, 3),
                    "Normal [x, y, z] of a plane='Custom' cut (unitless, any length); offset is then "
                    "the plane's signed distance from the origin along the unit normal.",
                    default="None (plane XY / XZ / YZ)"),
        'plane': P(Enum(source='cfd.cuts:SYMMETRY_PLANES', case_insensitive=True),
                   "Cut plane: XY, XZ, YZ, or Custom (any plane, given by normal).", default="'XZ'"),
        'region_name': P(NAME, 'Display name of the symmetry surface region on the cut face.',
                         default="'Symmetry'"),
        'verify_symmetry': P(BOOLEAN,
                             'Refuse a domain that is not its own mirror image about the plane; '
                             'False asserts the symmetry without checking.',
                             default='True'),
    },
    'DIRECT.COMBINE.INTERSECT': {
        'base': P(OBJECT,
                  'Internal Name of the first body; the result keeps only material shared with the'
                  ' tool.',
                  required=True),
        'merge_gap': P(LENGTH,
                       'OCCT fuzzy value in length units: faces closer than this are merged so no '
                       'attached sliver remains; 0 or absent runs an ordinary boolean.',
                       default='0 mm (feature off)'),
        'name': P(NAME, 'Internal Name requested for the boolean result object.', default="'Common'"),
        'refine': P(BOOLEAN,
                    "Whether the result's coplanar faces are merged (Part Refine); dropped "
                    'automatically if refining makes the shape invalid.',
                    default="unset (FoamCAD's feature default; False on the merge_gap path)"),
        'regions': P(ListOf(STRING, min_items=1),
                     "Regions of the two overlapping solids to keep: any of 'overlap', 'first_only', "
                     "'second_only' (one boolean feature each).",
                     default="None (the overlap)"),
        'tool': P(OBJECT, 'Internal Name of the second body intersected with base.', required=True),
        'tools': P(_TOOLS,
                   'Not accepted by DIRECT.COMBINE.INTERSECT: this operation takes one tool; pass '
                   'tool (CAD.BOOLEAN.FUSE / DIRECT.COMBINE.MERGE take several).'),
    },
    'DIRECT.COMBINE.MERGE': {
        'base': P(OBJECT,
                  'Internal Name of the first body to fuse; it is hidden and kept as a child of '
                  'the result.',
                  required=True),
        'merge_gap': P(LENGTH,
                       'OCCT fuzzy value in length units: faces closer than this are merged so no '
                       'attached sliver remains; 0 or absent runs an ordinary boolean.',
                       default='0 mm (feature off)'),
        'name': P(NAME, 'Internal Name requested for the boolean result object.', default="'Fusion'"),
        'refine': P(BOOLEAN,
                    "Whether the result's coplanar faces are merged (Part Refine); dropped "
                    'automatically if refining makes the shape invalid.',
                    default="unset (FoamCAD's feature default; False on the merge_gap path)"),
        'regions': P(_INTERSECT_REGIONS,
                  'Not accepted by DIRECT.COMBINE.MERGE: region picks (overlap, first_only, second_only) are an Intersect option of CAD.BOOLEAN.COMMON and DIRECT.COMBINE.INTERSECT.'),
        'tool': P(OBJECT,
                  'Internal Name of the single body fused into base; ignored when tools is non-'
                  'empty.'),
        'tools': P(ListOf(OBJECT),
                   'Internal Names of several bodies fused with base in one Part::MultiFuse; when '
                   'non-empty, tool is ignored.'),
    },
    'DIRECT.COMBINE.SUBTRACT': {
        'base': P(OBJECT,
                  'Internal Name of the body material is removed from; hidden and kept as a child '
                  'of the result.',
                  required=True),
        'merge_gap': P(LENGTH,
                       'OCCT fuzzy value in length units: faces closer than this are merged so no '
                       'attached sliver remains; 0 or absent runs an ordinary boolean.',
                       default='0 mm (feature off)'),
        'name': P(NAME, 'Internal Name requested for the boolean result object.', default="'Cut'"),
        'refine': P(BOOLEAN,
                    "Whether the result's coplanar faces are merged (Part Refine); dropped "
                    'automatically if refining makes the shape invalid.',
                    default="unset (FoamCAD's feature default; False on the merge_gap path)"),
        'regions': P(_INTERSECT_REGIONS,
                  'Not accepted by DIRECT.COMBINE.SUBTRACT: region picks (overlap, first_only, second_only) are an Intersect option of CAD.BOOLEAN.COMMON and DIRECT.COMBINE.INTERSECT.'),
        'tool': P(OBJECT, 'Internal Name of the body subtracted from base.', required=True),
        'tools': P(_TOOLS,
                   'Not accepted by DIRECT.COMBINE.SUBTRACT: this operation takes one tool; pass '
                   'tool (CAD.BOOLEAN.FUSE / DIRECT.COMBINE.MERGE take several).'),
    },
    'DIRECT.FILL.FACE_SET': {
        'base': P(OBJECT,
                  'Internal Name of the solid whose listed faces are deleted and healed by '
                  'extending the neighbours.',
                  required=True),
        'faces': P(INDICES,
                   '1-based indices of the faces of base to edit; when non-empty, seed and intent '
                   'are ignored.'),
        'intent': P(_INTENT,
                    'How the seed face grows into the edited set (single face, tangent chain, '
                    'coplanar set, ...); ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node (FoamCAD may suffix it; empty '
                  "string falls back to 'DirectEdit').",
                  default="'Fill'"),
        'seed': P(INDEX,
                  '1-based index of one face of base, expanded by intent into the edited face set;'
                  ' used only when faces is empty or absent.'),
    },
    'DIRECT.FILL.HOLE': {
        'base': P(OBJECT,
                  'Internal Name of the solid whose hole faces are removed and healed.',
                  required=True),
        'faces': P(INDICES,
                   '1-based indices of the faces to fill; when absent (and no seed), every '
                   'internal cylindrical face of base is filled.',
                   default='None (all internal cylindrical faces)'),
        'intent': P(_INTENT,
                    'How the seed face grows into the filled set; ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME, 'Internal Name requested for the new stack node.', default="'FillHole'"),
        'seed': P(INDEX,
                  '1-based index of one face of base, expanded by intent into the filled set; used'
                  ' only when faces is empty or absent.',
                  default='None (all internal cylindrical faces)'),
    },
    'DIRECT.FILL.LOOP_PATCH': {
        'anisotropy': P(BOOLEAN,
                        'Surface::Filling Anisotropy flag for the constrained fill.',
                        default='Surface::Filling default (False)'),
        'base': P(OBJECT,
                  'DIRECT-convention alias for boundary: the wire or open-shell object whose loop '
                  'is patched; copied into boundary when boundary is absent.'),
        'boundaries': P(_BOUNDARIES,
                        "Closed loop of boundary edges for the constrained fill: 'Object.EdgeN', "
                        "or {edge, continuity G0/G1/G2, support 'Object.FaceN' on the edge's own "
                        'object (required for G1/G2)}.'),
        'boundary': P(OBJECT,
                      'Object whose loop is filled: on the legacy path a wire object (fills wire '
                      'index `wire`) or a body with faces (fills its free-edge loops); on the '
                      'filling path a face-less wire object used when boundaries is absent.'),
        'degree': P(COUNT,
                    'Surface::Filling Degree of the plate.',
                    default='3 (Surface::Filling default; may be retried at 2 when every constraint is G0)'),
        'frame': P(_OP_FRAME, "As CAD.SURFACE.FILL: target: [x, y, z] points are in the frame of the first "
                              "boundary's container; world: they are world coordinates.", default="'target'"),
        'guides': P(ListOf(AnyOf(DOTTED, Mapping({'edge': DOTTED, 'continuity': Enum(source='cad.filling:ORDERS', case_insensitive=True), 'support': AnyOf(DOTTED, SUBELEMENT)}, required=('edge',), extra=False))),
                    'Extra free (unbound) constraint edges the fill must pass through, in the same'
                    ' forms as boundaries.',
                    default='None (no guides)'),
        'iterations': P(COUNT,
                        'Surface::Filling Iterations setting.',
                        default='Surface::Filling default'),
        'max_degree': P(COUNT,
                        'Surface::Filling MaximumDegree of the approximating B-spline.',
                        default='Surface::Filling default (8); may be raised by the BUG-209 budget retry when not given'),
        'max_segments': P(COUNT,
                          'Surface::Filling MaximumSegments of the approximating B-spline.',
                          default='Surface::Filling default (9); may be raised by the BUG-209 budget retry when not given'),
        'method': P(Enum(source='cad.filling:METHODS'),
                    "Fill algorithm: 'legacy' fills one closed wire or the free-edge loops with "
                    "Part.makeFilledFace; 'filling' builds a constrained Surface::Filling; 'constrained' fills 3 or 4 "
                    "edges with one Coons-style patch (GeomFill_ConstrainedFilling), a G0 or G1 condition per "
                    "edge, the first and third edges facing each other (U) and the second and fourth (V).",
                    default="'legacy'"),
        'name': P(NAME, 'Internal Name requested for the fill feature.', default="'Filled'"),
        'points': P(ListOf(AnyOf(DOTTED, Vector(LENGTH, 3))),
                    "Points the fill must pass through: 'Object.VertexN', or [x, y, z] lengths "
                    '(world, each becomes a Part::Vertex feature).',
                    default='None (no point constraints)'),
        'points_on_curve': P(COUNT,
                             'Surface::Filling PointsOnCurve setting.',
                             default='Surface::Filling default'),
        'tolerance_2d': P(Number(0, None, exclusive_min=True),
                          'Surface::Filling Tolerance2d (dimensionless).',
                          default='Surface::Filling default'),
        'tolerance_3d': P(LENGTH,
                          'Surface::Filling Tolerance3d, a length.',
                          default='Surface::Filling default'),
        'tolerance_g1': P(ANGLE,
                          'Surface::Filling angular (G1) tolerance, given as an angle.',
                          default='Surface::Filling default'),
        'tolerance_g2': P(Number(0, None, exclusive_min=True),
                          'Surface::Filling curvature (G2) tolerance (dimensionless).',
                          default='Surface::Filling default'),
        'wire': P(Integer(0, None),
                  '0-based index of the wire of boundary to fill (legacy path with a face-less '
                  'boundary, or filling path without boundaries).',
                  default='0'),
    },
    'DIRECT.FILL.ROUND': {
        'base': P(OBJECT,
                  'Internal Name of the solid whose fillet (round) faces are removed.',
                  required=True),
        'faces': P(INDICES,
                   '1-based indices of the round faces to remove, taken as given; when non-empty, '
                   'seed is ignored.'),
        'intent': P(Enum(source='direct.handlers:FILL_ROUND_INTENTS'),
                    "With seed: tangent_chain removes the seed's whole blend chain, single only "
                    'the seed face. Ignored when faces is given.',
                    default="'tangent_chain'"),
        'name': P(NAME, 'Internal Name requested for the new stack node.', default="'FillRound'"),
        'seed': P(INDEX,
                  '1-based index of one face of the round; the curved blend faces tangent to it '
                  'are removed. Used only when faces is empty or absent.'),
    },
    'DIRECT.IMPRINT': {
        'base': P(OBJECT,
                  'Internal Name of the body that receives the intersection edges.',
                  required=True),
        'name': P(NAME,
                  'Internal Name requested for the imprinted result object.',
                  default="'Imprint'"),
        'extend': P(BOOLEAN,
                    'Extend a face or plane cutter through base (a plane to a square larger than base, a '
                    'curved face over its whole surface).', default='False'),
        'tool': P(OBJECT,
                  'Internal Name of the body whose intersection with base is imprinted as edges; also a '
                  'datum or origin plane, or a one-face object.',
                  required=True),
        'tool_face': P(SUBELEMENT,
                       'Imprint with this face of tool only ("Face3"): base keeps one solid and gains the '
                       "section edges.", default='None (the whole tool)'),
    },
    'DIRECT.MOVE.BODY': {
        'anchor': P(Vector(LENGTH, 3),
                    "Pivot point in the body's own local coordinates that is placed at position "
                    '(and rotated about); with up_to it is the point moved onto the reference. The Move Body '
                    "panel's Pivot fills it and always sends it: the body's bounding-box centre (Pivot Centre) when only the "
                    'body is picked, the centre of a face, edge or vertex picked with it otherwise. Left out over '
                    'MCP it stays the local origin, so position keeps meaning where the origin goes; pass the '
                    'centre to move or turn the body as the panel does (BUG-3442).',
                    default='[0, 0, 0] (the local origin)'),
        'axis': P(PLACE_AXIS,
                  'Rotation axis for rotation, in the selected frame: X/Y/Z or a direction as '
                  'three numbers (not all zero).',
                  default="'Z'"),
        'base': P(OBJECT,
                  'Internal Name of the body to move (DIRECT convention); takes precedence over '
                  'target.'),
        'copy': P(BOOLEAN,
                  'Leave the body at its original placement and create count copies, each one '
                  'further step of the same move.',
                  default='False'),
        'count': P(Integer(1, 1000), 'Number of copies placed when copy is true.', default='1'),
        'frame': P(_FRAME,
                   "Frame in which position and axis are expressed: the parent's (Local), world, "
                   "or the reference object's placement.",
                   default="'Local'"),
        'name': P(Refused("a move keeps the body's name; copies are labelled '<Label> copy N'"),
                  "Not accepted by DIRECT.MOVE.BODY: a move keeps the body's name; copies are "
                  "labelled '<Label> copy N'."),
        'position': P(Vector(LENGTH, 3),
                      'Coordinates, in the selected frame, where the anchor is placed.',
                      default='None (anchor keeps its current position)'),
        'reference': P(OBJECT,
                       'Internal Name of the object whose placement defines the frame when '
                       "frame='Reference'.",
                       default='None'),
        'relative_rotation': P(BOOLEAN,
                               'If true, rotation turns the current orientation about axis (of the'
                               ' frame) around the anchor; if false, it sets the absolute '
                               'orientation.',
                               default='False'),
        'rotation': P(ANGLE,
                      'Rotation angle about axis (absolute orientation or relative turn, see '
                      'relative_rotation).',
                      default='None (orientation unchanged)'),
        'target': P(OBJECT,
                    'Internal Name of the body to move (CAD.ASSEMBLY.PLACE convention); used only '
                    'when base is absent.'),
        'up_to': P(OBJECT,
                   'Internal Name of a reference object; after placing, the body is translated '
                   "until its anchor reaches that object's point (see up_to_sub).",
                   default='None (feature off)'),
        'up_to_axis': P(_UP_TO_AXIS,
                        'Restricts the up-to translation to one world axis, or Free for the full '
                        'offset.',
                        default="'Free'"),
        'up_to_sub': P(_UP_TO_SUB,
                       'Element of the up_to object whose point is the goal: VertexN (its point), '
                       "EdgeN/FaceN (centre of mass); empty means the object's bounding-box "
                       'centre.',
                       default="'' (bounding-box centre)"),
    },
    'DIRECT.MOVE.COMPONENT': {
        'anchor': P(Vector(LENGTH, 3),
                    "Pivot point in the component's own local coordinates that is placed at "
                    'position (and rotated about); with up_to it is the point moved onto the '
                    'reference.',
                    default='[0, 0, 0] (the local origin)'),
        'axis': P(PLACE_AXIS,
                  'Rotation axis for rotation, in the selected frame: X/Y/Z or a direction as '
                  'three numbers (not all zero).',
                  default="'Z'"),
        'base': P(OBJECT,
                  'Internal Name of the component to move (DIRECT convention); takes precedence '
                  'over target.'),
        'copy': P(BOOLEAN,
                  'Leave the component at its original placement and create count copies, each one'
                  ' further step of the same move.',
                  default='False'),
        'count': P(Integer(1, 1000), 'Number of copies placed when copy is true.', default='1'),
        'frame': P(_FRAME,
                   "Frame in which position and axis are expressed: the parent's (Local), world, "
                   "or the reference object's placement.",
                   default="'Local'"),
        'position': P(Vector(LENGTH, 3),
                      'Coordinates, in the selected frame, where the anchor is placed.',
                      default='None (anchor keeps its current position)'),
        'reference': P(OBJECT,
                       'Internal Name of the object whose placement defines the frame when '
                       "frame='Reference'.",
                       default='None'),
        'relative_rotation': P(BOOLEAN,
                               'If true, rotation turns the current orientation about axis (of the'
                               ' frame) around the anchor; if false, it sets the absolute '
                               'orientation.',
                               default='False'),
        'rotation': P(ANGLE,
                      'Rotation angle about axis (absolute orientation or relative turn, see '
                      'relative_rotation).',
                      default='None (orientation unchanged)'),
        'target': P(OBJECT,
                    'Internal Name of the component to move (CAD.ASSEMBLY.PLACE convention); used '
                    'only when base is absent.'),
        'up_to': P(OBJECT,
                   'Internal Name of a reference object; after placing, the component is '
                   "translated until its anchor reaches that object's point (see up_to_sub).",
                   default='None (feature off)'),
        'up_to_axis': P(_UP_TO_AXIS,
                        'Restricts the up-to translation to one world axis, or Free for the full '
                        'offset.',
                        default="'Free'"),
        'up_to_sub': P(_UP_TO_SUB,
                       'Element of the up_to object whose point is the goal: VertexN (its point), '
                       "EdgeN/FaceN (centre of mass); empty means the object's bounding-box "
                       'centre.',
                       default="'' (bounding-box centre)"),
    },
    'DIRECT.MOVE.FACE': {
        'axis': P(_AXIS,
                  "Axis for a face tilt or feature rotation: X/Y/Z through the picked faces' "
                  'centre, or EdgeN, a straight edge of base.',
                  default="'X' for a face tilt, 'Z' for a feature move (feature=true)"),
        'base': P(OBJECT,
                  'Internal Name of the solid whose face (or hole/boss) is moved.',
                  required=True),
        'copy': P(BOOLEAN,
                  'With feature=true, keep the original hole/boss and add a moved copy.',
                  default='False'),
        'distance': P(LENGTH,
                      'Offset of the face along its normal: the move distance for a plain move, or'
                      ' the offset after a tilt.',
                      default='required for a plain move; 0 mm with a rotation'),
        'direction': P(AnyOf(Enum(source='direct.stack:AXES', extra=('Normal',), case_insensitive=True), SUBELEMENT, Vector(NUMBER, 3)),
                       'BUG-3671: a plain move translates every face by distance along this direction instead of '
                       'its own normal: X/Y/Z, [x, y, z], EdgeN (a straight edge of base) or FaceN (the axis of a '
                       'cylindrical or conical face of base, e.g. a shaft). A face turned against it removes '
                       'material; a face parallel to it does not change.',
                       default="'Normal' (each face along its own normal)"),
        'faces': P(INDICES,
                   '1-based indices of the faces of base to move; with feature=true only the first'
                   ' is used, as the hole/boss wall.'),
        'feature': P(BOOLEAN,
                     'If true, move/rotate/copy the whole hole or boss whose cylindrical wall is '
                     'the picked face, using translation and rotation.',
                     default='False'),
        'intent': P(_INTENT,
                    'How the seed face grows into the moved set; ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node.',
                  default="'MoveFace', 'RotateFace', 'MoveFeature' or 'CopyFeature' by mode"),
        'rotation': P(ANGLE,
                      'Tilt angle of the face about axis (or rotation of the hole/boss with '
                      'feature=true); non-zero switches to the tilt mode.',
                      default='0 deg'),
        'seed': P(INDEX,
                  '1-based seed face index, expanded by intent; used only when faces is empty or '
                  'absent.'),
        'translation': P(Vector(LENGTH, 3),
                         'World translation [x, y, z] of the hole/boss when feature=true.',
                         default='(0, 0, 0) in code, but that default is bare ints and to_mm refuses it'),
        'maintain_relations': P(BOOLEAN,
                                'Keep the design intent the faces carry (coaxial and concentric holes, bolt '
                                'circles, equal radii, mirrored pairs, tangent neighbours): faces related to the '
                                'edited ones move with them, the result is checked, and an edit that would break a '
                                'kept relation is refused. false skips the inference. With feature=true and no rotation or copy.',
                                default='True'),
        'relations': P(ListOf(STRING),
                       'Ids of the inferred relations to keep (they are listed in the direct_relations '
                       'artifact and in the Relations panel); the rest are released and reported if broken. '
                       'Absent keeps the defaults (all but the ties between a hole and the outer wall).',
                       default='the default relations'),
        'pitch_diameter': P(LENGTH,
                            'With feature=true: resize the bolt circle the picked hole belongs to (three or more '
                            'equal holes or bosses equally spaced on a circle) to this pitch diameter; every '
                            'member moves radially, so spacing and radii are kept. Needs maintain_relations.'),
    },
    'DIRECT.OFFSET.FACE': {
        'base': P(OBJECT, 'Internal Name of the solid whose faces are offset.', required=True),
        'distance': P(LENGTH,
                      'Offset of the faces along their outward normals (negative goes into the '
                      'material).',
                      required=True),
        'faces': P(INDICES,
                   '1-based indices of the faces of base to edit; when non-empty, seed and intent '
                   'are ignored.'),
        'intent': P(_INTENT,
                    'How the seed face grows into the edited set (single face, tangent chain, '
                    'coplanar set, ...); ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node (FoamCAD may suffix it; empty '
                  "string falls back to 'DirectEdit').",
                  default="'OffsetFace'"),
        'seed': P(INDEX,
                  '1-based index of one face of base, expanded by intent into the edited face set;'
                  ' used only when faces is empty or absent.'),
    },
    'DIRECT.PULL.CONICAL': {
        'base': P(OBJECT,
                  'Internal Name of the solid whose planar face is pulled with a draft.',
                  required=True),
        'distance': P(LENGTH,
                      'Pull distance along the face normal; positive adds material, negative '
                      'removes.',
                      required=True),
        'faces': P(INDICES,
                   '1-based indices of the faces of base to edit; when non-empty, seed and intent '
                   'are ignored.'),
        'intent': P(_INTENT,
                    'How the seed face grows into the edited set (single face, tangent chain, '
                    'coplanar set, ...); ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node (FoamCAD may suffix it; empty '
                  "string falls back to 'DirectEdit').",
                  default="'PullTaper'"),
        'seed': P(INDEX,
                  '1-based index of one face of base, expanded by intent into the edited face set;'
                  ' used only when faces is empty or absent.'),
        'taper': P(ANGLE,
                   'Draft angle of the pulled walls: positive narrows the pulled end, negative '
                   'widens it, zero is a plain planar pull.',
                   required=True),
    },
    'DIRECT.PULL.CYLINDRICAL': {
        'base': P(OBJECT,
                  'Internal Name of the solid whose cylindrical face is pulled.',
                  required=True),
        'distance': P(LENGTH,
                      "Change of the cylindrical face's radius along its outward normal.",
                      required=True),
        'faces': P(INDICES,
                   '1-based indices of the faces of base to edit; when non-empty, seed and intent '
                   'are ignored.'),
        'intent': P(_INTENT,
                    'How the seed face grows into the edited set (single face, tangent chain, '
                    'coplanar set, ...); ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node (FoamCAD may suffix it; empty '
                  "string falls back to 'DirectEdit').",
                  default="'PullRadius'"),
        'seed': P(INDEX,
                  '1-based index of one face of base, expanded by intent into the edited face set;'
                  ' used only when faces is empty or absent.'),
        'maintain_relations': P(BOOLEAN,
                                'Keep the design intent the faces carry (coaxial and concentric holes, bolt '
                                'circles, equal radii, mirrored pairs, tangent neighbours): faces related to the '
                                'edited ones move with them, the result is checked, and an edit that would break a '
                                'kept relation is refused. false skips the inference.',
                                default='True'),
        'relations': P(ListOf(STRING),
                       'Ids of the inferred relations to keep (they are listed in the direct_relations '
                       'artifact and in the Relations panel); the rest are released and reported if broken. '
                       'Absent keeps the defaults (all but the ties between a hole and the outer wall).',
                       default='the default relations'),
    },
    'DIRECT.PULL.EDGE_ROUND': {
        'base': P(OBJECT,
                  'Internal Name of the solid whose edges are rounded (or whose existing round is '
                  'resized).',
                  required=True),
        'distance': P(LENGTH, 'Alias of radius: used as the round radius when radius is absent.'),
        'distances': P(ListOf(LENGTH, min_items=2, max_items=2),
                       'Asymmetric (two-distance) round [d1, d2] (as CAD.FILLET).', default='None'),
        'face_fillet': P(Mapping({'faces': ListOf(INDEX, min_items=2, max_items=2), 'radius': LENGTH,
                                  'distances': ListOf(LENGTH, min_items=2, max_items=2), 'rho': NUMBER},
                                 required=('faces',), extra=False),
                         'Face fillet between two planar faces (as CAD.FILLET).', default='None'),
        'hold_line': P(AnyOf(DOTTED, OBJECT), 'Hold line curve the round touches (as CAD.FILLET).',
                       default='None'),
        'keep_features': P(INDICES, '1-based faces of a feature the round must not cut into (as CAD.FILLET).',
                           default='None'),
        'rho': P(Number(0, 1, exclusive_min=True, exclusive_max=True),
                 'Conic section shape with radius or distances (as CAD.FILLET).', default='None'),
        'setback': P(LENGTH, 'Vertex setback in mm at a convex corner of three picked edges (as CAD.FILLET).',
                     default='None (rounds meet at the vertex)'),
        'full_round': P(Mapping({'face': INDEX, 'sides': ListOf(INDEX, min_items=2, max_items=2)}, required=('face',), extra=False),
                        'Full round (as CAD.FILLET): replace the 1-based face with a round tangent to the two side faces.',
                        default='None'),
        'method': P(Enum(source='cad.fillet_suite:METHODS'),
                    "As CAD.FILLET: 'edge' (OCCT fillet) or 'rolling_ball'.",
                    default="'edge'"),
        'propagate': P(BOOLEAN, 'As CAD.FILLET: blend the whole tangent chain (True) or refuse a partial chain (False).',
                       default='True'),
        'rows': P(ListOf(Mapping({'edges': INDICES, 'faces': INDICES, 'radius': LENGTH, 'width': LENGTH,
                                  'radius_start': LENGTH, 'radius_end': LENGTH,
                                  'stations': ListOf(Mapping({'at': NUMBER, 'radius': LENGTH},
                                                             required=('at', 'radius'), extra=False), min_items=1),
                                  'distances': ListOf(LENGTH, min_items=2, max_items=2), 'rho': NUMBER,
                                  'hold_line': AnyOf(DOTTED, OBJECT)},
                                 extra=False), min_items=1),
                  'Radius rows blended in one pass (as CAD.FILLET).',
                  default='None (one row from radius or width)'),
        'width': P(LENGTH, 'Chordal width in mm (as CAD.FILLET), instead of radius.', default='None'),
        'edges': P(INDICES,
                   '1-based edge indices of base to fillet; when non-empty the op adds a new '
                   'fillet and faces/seed are ignored.',
                   default='None (with no faces/seed either: every non-seam edge)'),
        'faces': P(INDICES,
                   '1-based indices of faces of an existing round on base; with no edges, that '
                   "round's whole blend chain is resized to radius.",
                   default='None'),
        'name': P(NAME,
                  'Internal Name requested for the new fillet object, or for the resize stack '
                  'node.',
                  default="'Fillet' (new round) or 'ResizeRound' (resize)"),
        'radius': P(LENGTH,
                    'Round radius: of the new fillet on edges, or the new radius of the picked '
                    'round.'),
        'seed': P(INDEX,
                  '1-based index of one face of an existing round to resize (used when edges and '
                  'faces are absent).',
                  default='None'),
    },
    'DIRECT.PULL.PLANAR': {
        'base': P(OBJECT,
                  'Internal Name of the solid (or sheet/sketch) whose planar faces are pulled.',
                  required=True),
        'component_name': P(NAME,
                            'Label of the App::Part component created to hold the result when '
                            "result_policy='new_component'.",
                            default="'Component'"),
        'direction': P(_DIRECTION,
                       'Pull direction replacing the face normal: an axis letter with optional '
                       "sign, 'Object.EdgeN' (straight edge), 'Object.FaceN' (planar face normal),"
                       " a datum-line object, or three numbers; sense is flipped to the face's "
                       'outside.',
                       default='None (face normal)'),
        'distance': P(LENGTH,
                      'Pull distance along the face normal (or direction); positive adds material '
                      'outward, negative removes it.',
                      required=True),
        'faces': P(INDICES,
                   '1-based indices of the planar faces of base to pull; on the option/result-'
                   'policy paths these are the only face selection read.'),
        'intent': P(_INTENT,
                    'How the seed face grows into the pulled set; ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node or PullResult feature.',
                  default="'Pull' (stack node) or 'PullResult'"),
        'result_policy': P(_RESULT_POLICY,
                           "What the pull produces: 'modify' edits base (stack node, or Join/Cut "
                           'on base when options are set), or a new body, a join/cut into '
                           'target_body, a new component, or a copied face sheet.',
                           default="'modify'"),
        'seed': P(INDEX, '1-based seed face index, expanded by intent, when faces is not given.'),
        'symmetric': P(BOOLEAN,
                       'Pull both sides of the face by distance (on base itself: also moves the '
                       'opposite faces out).',
                       default='False'),
        'taper': P(ANGLE,
                   'Draft angle of the pulled walls (positive narrows the far end); cannot be '
                   'combined with thickness.',
                   default='0 deg (no draft)'),
        'target_body': P(OBJECT,
                         'Internal Name of the body joined into or cut from (result_policy '
                         'join/cut); for a sheet base, a hint for the automatic join/cut target.',
                         default='None'),
        'thickness': P(LENGTH,
                       'Thin-wall width: pulls a band of this width inside the face boundary '
                       'instead of the whole face; 0 is off.',
                       default='0 mm (off)'),
        'through_all': P(BOOLEAN,
                         'Extend the pull to the far side of every solid in the document; distance'
                         ' then only sets the side.',
                         default='False'),
        'maintain_relations': P(BOOLEAN,
                                'Keep the design intent the faces carry (coaxial and concentric holes, bolt '
                                'circles, equal radii, mirrored pairs, tangent neighbours): faces related to the '
                                'edited ones move with them, the result is checked, and an edit that would break a '
                                'kept relation is refused. false skips the inference. Honoured for the plain Modify pull only.',
                                default='True'),
        'relations': P(ListOf(STRING),
                       'Ids of the inferred relations to keep (they are listed in the direct_relations '
                       'artifact and in the Relations panel); the rest are released and reported if broken. '
                       'Absent keeps the defaults (all but the ties between a hole and the outer wall).',
                       default='the default relations'),
    },
    'DIRECT.PULL.REVOLVE': {
        'angle': P(ANGLE,
                   'Revolve angle about axis; negative revolves the other way, |angle| must be in '
                   '(0, 360].',
                   default='360 deg'),
        'axis': P(_AXIS,
                  'Revolve axis: X/Y/Z through the origin, or EdgeN, a straight edge of base at '
                  "any location; it must lie in the face's plane.",
                  default="'Z'"),
        'base': P(OBJECT, 'Internal Name of the solid whose planar face is revolved.', required=True),
        'cut': P(BOOLEAN, 'Remove the revolved material instead of adding it.', default='False'),
        'faces': P(INDICES,
                   '1-based indices of the faces of base to edit; when non-empty, seed and intent '
                   'are ignored.'),
        'intent': P(_INTENT,
                    'How the seed face grows into the edited set (single face, tangent chain, '
                    'coplanar set, ...); ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node (FoamCAD may suffix it; empty '
                  "string falls back to 'DirectEdit').",
                  default="'PullRevolve'"),
        'seed': P(INDEX,
                  '1-based index of one face of base, expanded by intent into the edited face set;'
                  ' used only when faces is empty or absent.'),
        'symmetric': P(BOOLEAN, 'Split the angle equally on both sides of the face.', default='False'),
    },
    'DIRECT.PULL.SKETCH_REGION': {
        'angle2': P(_ANGLE2,
                    'Not accepted by DIRECT.PULL.SKETCH_REGION: a sketch-region pull is a pad; its'
                    ' second size is length2.'),
        'axis': P(Refused('a sketch-region pull extrudes along the sketch normal (use direction)'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: a sketch-region pull extrudes along '
                  'the sketch normal (use direction).'),
        'axis_base': P(Refused('a sketch-region pull has no revolve axis'),
                       'Not accepted by DIRECT.PULL.SKETCH_REGION: a sketch-region pull has no revolve axis.'),
        'base': P(OBJECT,
                  'Internal Name of the sketch (or sheet/face body) whose closed regions are '
                  'pulled; on the pad path it also becomes profile when profile is absent.'),
        'body': P(OBJECT,
                  'Internal Name of an existing PartDesign Body to put the Pad in.',
                  default='None (Body found from profile/base, or created)'),
        'component_name': P(NAME,
                            'Label of the App::Part component created when '
                            "result_policy='new_component'.",
                            default="'Component'"),
        'depth2': P(_ANGLE2,
                    'Not accepted by DIRECT.PULL.SKETCH_REGION: a sketch-region pull is a pad; its'
                    ' second size is length2.'),
        'direction': P(_DIRECTION,
                       "Pull direction replacing the sketch normal (axis letter, 'Object.EdgeN', "
                       "'Object.FaceN', datum line, or three numbers).",
                       default='None (sketch normal)'),
        'distance': P(LENGTH,
                      'Pull distance; on the pad path it is renamed to length when length is '
                      'absent.'),
        'end_condition': P(Enum(source='cad.partdesign:_TYPES', extra=('dimension', 'length', 'blind', 'symmetric', 'mid_plane', 'two_sides', 'through_all', 'up_to_last', 'up_to_first', 'up_to_next', 'up_to_face'), case_insensitive=True),
                           'Pad end condition; anything but a plain dimension or symmetric builds '
                           'a PartDesign Pad in a Body.',
                           default="'dimension'"),
        'faces': P(INDICES,
                   '1-based face indices of base to pull on the result_policy path; absent on a '
                   'sketch base means every closed region.',
                   default='None (all closed sketch regions)'),
        'groove': P(Refused("a sketch-region pull is a pad; result_policy='cut' removes material"),
                    'Not accepted by DIRECT.PULL.SKETCH_REGION: a sketch-region pull is a pad; '
                    "result_policy='cut' removes material."),
        'length': P(LENGTH, "Pad length (CAD.PAD's name for distance)."),
        'length2': P(LENGTH,
                     "Second-side length when end_condition='two_sides'; any non-None value forces"
                     ' the Body path.'),
        'name': P(NAME,
                  'Internal Name requested for the Pad / PullResult feature.',
                  default="'Pad' or 'PullResult'"),
        'profile': P(OBJECT,
                     "Internal Name of the closed sketch/wire padded (CAD.PAD's name for base)."),
        'profile_faces': P(ListOf(INDEX, min_items=1),
                           '1-based regions of the sketch to pull (as CAD.PAD): faces of a region surface '
                           "(CAD.SKETCH.REGION.SYNC) or of the sketch's derived <Sketch>_Surface. Taken on "
                           'the CAD.PAD delegation (no result_policy).',
                           default='None (the whole closed profile)'),
        'result_policy': P(_RESULT_POLICY,
                           "Explicit result: 'modify' resolves Join/Cut/New body automatically; "
                           'the others create that result; absent delegates to CAD.PAD.',
                           default='absent (CAD.PAD delegation)'),
        'reversed': P(BOOLEAN,
                      'Reverse the Pad direction (PartDesign Body route only).',
                      default='unset (PartDesign default False)'),
        'symmetric': P(BOOLEAN,
                       'Extrude both sides of the sketch plane symmetrically.',
                       default='False'),
        'taper': P(ANGLE,
                   'Draft (taper) angle of the extruded walls. Without result_policy the pull is a pad: positive '
                   'widens it away from the sketch, negative narrows it, as in CAD.PAD. With result_policy it is '
                   'the opposite, as in DIRECT.PULL: positive narrows the pulled end, negative widens it.',
                   default='None (no draft)'),
        'target_body': P(OBJECT,
                         'Internal Name of the body joined/cut (or the automatic-policy hint).',
                         default='None'),
        'thickness': P(LENGTH, 'Thin-wall width of the pulled band; 0 is off.', default='0 mm (off)'),
        'through_all': P(BOOLEAN,
                         'Extend to the far side of every solid in the document.',
                         default='False'),
        'up_to_face': P(AnyOf(DOTTED, Vector(AnyOf(OBJECT, SUBELEMENT), 2)),
                        "Target face 'Object.FaceN' (or [object, 'FaceN']) for "
                        "end_condition='up_to_face'; any truthy value forces the Body path."),
        'merge': P(Refused('thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'scope': P(Refused('thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'start_offset': P(Refused('start_offset belongs to Pad and Pocket (a sketch-region pull starts on the sketch plane)'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: start_offset belongs to Pad and Pocket.'),
        'taper2': P(Refused('thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'thin': P(Refused('thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'thin_side': P(Refused('thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'thin_thickness': P(Refused('thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'up_to_body': P(Refused('thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'up_to_offset': P(Refused('thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
        'up_to_vertex': P(Refused('thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket'),
                  'Not accepted by DIRECT.PULL.SKETCH_REGION: thin, merge, scope, taper2 and the up-to-vertex/body/offset limits belong to Pad and Pocket.'),
    },
    'DIRECT.PULL.SWEEP': {
        'base': P(OBJECT, 'Internal Name of the solid whose face is swept along path.', required=True),
        'cut': P(BOOLEAN, 'Remove the swept material instead of adding it.', default='False'),
        'faces': P(INDICES,
                   '1-based indices of the faces of base to edit; when non-empty, seed and intent '
                   'are ignored.'),
        'frenet': P(BOOLEAN, 'Use the Frenet frame along the path (as CAD.SWEEP).', default='False'),
        'intent': P(_INTENT,
                    'How the seed face grows into the edited set (single face, tangent chain, '
                    'coplanar set, ...); ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node (FoamCAD may suffix it; empty '
                  "string falls back to 'DirectEdit').",
                  default="'PullSweep'"),
        'path': P(OBJECT,
                  'Internal Name of the separate wire/arc/line object the face is swept along '
                  '(linked, so editing it recomputes).',
                  required=True),
        'seed': P(INDEX,
                  '1-based index of one face of base, expanded by intent into the edited face set;'
                  ' used only when faces is empty or absent.'),
    },
    'DIRECT.PULL.UP_TO': {
        'base': P(OBJECT,
                  'Internal Name of the solid whose coplanar planar faces are pulled.',
                  required=True),
        'faces': P(INDICES,
                   '1-based indices of the faces of base to edit; when non-empty, seed and intent '
                   'are ignored.'),
        'intent': P(_INTENT,
                    'How the seed face grows into the edited set (single face, tangent chain, '
                    'coplanar set, ...); ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node (FoamCAD may suffix it; empty '
                  "string falls back to 'DirectEdit').",
                  default="'PullUpTo'"),
        'seed': P(INDEX,
                  '1-based index of one face of base, expanded by intent into the edited face set;'
                  ' used only when faces is empty or absent.'),
        'target': P(OBJECT,
                    'Internal Name of the object carrying the target face (this body or another).',
                    required=True),
        'target_face': P(INDEX,
                         '1-based index of the face of target to pull up to: any face, planar at any '
                         'angle or curved; a parallel plane keeps a Planar Pull node.',
                         required=True),
        'offset': P(LENGTH,
                    'Distance kept short of the target surface (negative: past it).',
                    default="'0 mm'"),
        'result_policy': P(_RESULT_POLICY,
                           "What the pull produces: 'modify' edits base (a stack node), or a new body, "
                           'a join/cut into target_body, or a new component, up to the target face.',
                           default="'modify'"),
        'target_body': P(OBJECT,
                         'Internal Name of the body joined into or cut from (result_policy join/cut).',
                         default='None'),
        'component_name': P(NAME,
                            'Label of the App::Part component created to hold the result when '
                            "result_policy='new_component'.",
                            default="'Component'"),
    },
    'DIRECT.REPLACE_FACE.ANALYTIC': {
        'base': P(OBJECT,
                  'Internal Name of the solid whose analytic faces are replaced.',
                  required=True),
        'faces': P(INDICES,
                   '1-based indices of the faces of base to edit; when non-empty, seed and intent '
                   'are ignored.'),
        'intent': P(_INTENT,
                    'How the seed face grows into the edited set (single face, tangent chain, '
                    'coplanar set, ...); ignored when faces is given.',
                    default="'single'"),
        'name': P(NAME,
                  'Internal Name requested for the new stack node (FoamCAD may suffix it; empty '
                  "string falls back to 'DirectEdit').",
                  default="'ReplaceFace'"),
        'offset': P(LENGTH,
                    'Without target: offset of the planar (or cylindrical, as a radius change) '
                    'faces along the outward normal; with target: extra offset from the target '
                    "face's plane.",
                    default='0 mm when target is given'),
        'seed': P(INDEX,
                  '1-based index of one face of base, expanded by intent into the edited face set;'
                  ' used only when faces is empty or absent.'),
        'target': P(OBJECT,
                    'Internal Name of the object whose face the selected faces are moved onto '
                    '(true replace-face mode).',
                    default='None (offset mode)'),
        'target_face': P(INDEX, '1-based index of the face of target to replace onto.'),
        'maintain_relations': P(BOOLEAN,
                                'Keep the design intent the faces carry (coaxial and concentric holes, bolt '
                                'circles, equal radii, mirrored pairs, tangent neighbours): faces related to the '
                                'edited ones move with them, the result is checked, and an edit that would break a '
                                'kept relation is refused. false skips the inference.',
                                default='True'),
        'relations': P(ListOf(STRING),
                       'Ids of the inferred relations to keep (they are listed in the direct_relations '
                       'artifact and in the Relations panel); the rest are released and reported if broken. '
                       'Absent keeps the defaults (all but the ties between a hole and the outer wall).',
                       default='the default relations'),
    },
    'DIRECT.REPLACE_FACE.NURBS': {
        'base': P(OBJECT,
                  'Internal Name of the body holding the complex (NURBS) face to replace.',
                  required=True),
        'boundary_tolerance': P(LENGTH,
                                "Largest allowed gap between the replacement face's boundary and "
                                'the opening it must fill.',
                                default='0.001 mm'),
        'face': P(INDEX,
                  '1-based index of the complex-surface face of base to replace.',
                  required=True),
        'max_deviation': P(LENGTH,
                           "Caller's limit on the certified deviation bound; the edit is refused "
                           'if the bound exceeds it.',
                           default='None (no limit; a warning is emitted)'),
        'name': P(NAME,
                  'Internal Name requested for the replacement feature.',
                  default="'ReplaceFaceNURBS'"),
        'replacement': P(OBJECT,
                         'Internal Name of the object supplying the replacement face.',
                         required=True),
        'replacement_face': P(INDEX, '1-based index of the face of replacement to use.', default='1'),
        'samples': P(Integer(2, None),
                     'Grid points per parameter direction for the sampled deviation measurement.',
                     default='12'),
    },
    'DIRECT.SECTION_EDIT': {
        'axis': P(Enum(source='direct.stack:AXES', case_insensitive=True),
                  'World axis normal to the section plane.',
                  default="'Z'"),
        'base': P(OBJECT, 'Internal Name of the solid cut by the section plane.', required=True),
        'distance': P(LENGTH, 'Alias of offset, used only when offset is absent.'),
        'keep_positive': P(BOOLEAN,
                           'Keep the material on the positive side of the plane (False keeps the '
                           'negative side); with normal, the side the normal points to.',
                           default='False'),
        'name': P(NAME, 'Internal Name requested for the new stack node.', default="'SectionEdit'"),
        'normal': P(Vector(NUMBER, 3),
                    'Normal [x, y, z] of a section plane at any angle (unitless, any length), with point; '
                    'not with axis/offset.'),
        'offset': P(LENGTH, 'Position of the section plane along axis, from the world origin.'),
        'point': P(Vector(LENGTH, 3), 'A point [x, y, z] on a section plane at any angle, with normal.'),
    },
    'DIRECT.SELECT': {
        'intent': P(_INTENT,
                    'How the seed face expands into the reported selection.',
                    default="'single'"),
        'seed': P(INDEX, '1-based index of the seed face on target.', default='1'),
        'seed_edge': P(INDEX,
                       '1-based index of a seed edge on target; given, the reply is its tangent edge chain '
                       '(intent is ignored) instead of a face expansion.'),
        'target': P(OBJECT,
                    'Internal Name of the object whose faces are selected (read-only).',
                    required=True),
    },
    'DIRECT.SELECT.RULE': {
        'entity_kind': P(Enum(source='semantic.rules:EntityKind', case_insensitive=True),
                         'What the rule selects; only face records are extracted, so other kinds '
                         'match nothing.',
                         default="'face'"),
        'explain': P(BOOLEAN,
                     'Add per-term admission counts to the result, to diagnose an empty match.',
                     default='False'),
        'internal': P(BOOLEAN,
                      'Filter: true keeps internal (bore) faces, false keeps external ones.',
                      default='None (no filter)'),
        'max_area': P(AnyOf(AREA, Number(quantity_only=True)),
                      'Upper area bound of matched faces (a dimensionless Quantity is read as '
                      'mm^2).',
                      default='None (unbounded)'),
        'max_radius': P(LENGTH,
                        'Upper radius bound of matched faces (faces without a radius never match).',
                        default='None (unbounded)'),
        'min_area': P(AnyOf(AREA, Number(quantity_only=True)),
                      'Lower area bound of matched faces (a dimensionless Quantity is read as '
                      'mm^2).',
                      default='None (unbounded)'),
        'min_radius': P(LENGTH, 'Lower radius bound of matched faces.', default='None (unbounded)'),
        'name': P(NAME,
                  'Display name given to the rule in the result (not a document object).',
                  default="''"),
        'normal_parallel_to': P(Vector(NUMBER, 3),
                                'Filter: faces whose normal is parallel (either sense) to this '
                                'world direction.',
                                default='None (no filter)'),
        'previous': P(ListOf(SUBELEMENT),
                      "An earlier match ('FaceN' references) to diff against, reporting faces "
                      'gained and lost.',
                      default='None (no diff)'),
        'rule': P(MAPPING,
                  'Serialized selection rule: a predicate tree mapping, or a full rule mapping '
                  "with 'predicate' and 'entity_kind'; combined (AND) with any legacy filter keys.",
                  default='None (legacy keys only)'),
        'surface_type': P(Enum(source='semantic.rules:_SURFACE_ALIASES', case_insensitive=True),
                          'Filter: faces of this surface type.',
                          default='None (no filter)'),
        'target': P(OBJECT,
                    'Internal Name of the object whose faces the rule is evaluated on (read-only).',
                    required=True),
    },
    'DIRECT.SHELL': {
        'base': P(OBJECT, 'Internal Name of the solid hollowed into a shell.', required=True),
        'face_thickness': P(ListOf(Mapping({'face': INDEX, 'thickness': LENGTH}, required=('face', 'thickness'), extra=False),
                                   min_items=1),
                            'Per-face wall thickness overrides [{face, thickness}] (see CAD.SHELL).',
                            default='None (one thickness)'),
        'faces': P(INDICES,
                   '1-based indices of the faces removed (opened); absent or empty makes a closed '
                   'hollow skin.',
                   default='() (closed shell)'),
        'inward': P(BOOLEAN,
                    'Grow the wall inward from the outer surface (False grows it outward).',
                    default='True'),
        'name': P(NAME,
                  'Internal Name requested for the shell feature or stack node.',
                  default="'Shell'"),
        'thickness': P(LENGTH, 'Wall thickness of the shell.', required=True),
    },
    'DIRECT.SPLIT.BODY': {
        'base': P(OBJECT, 'Internal Name of the body to split.', required=True),
        'extend': P(BOOLEAN,
                    'Extend a face or plane cutter through base (a plane to a square larger than base, a '
                    'curved face over its whole surface).', default='False'),
        'keep': P(Enum(source='direct.cutter:KEEP', case_insensitive=True),
                  'Which pieces to keep: both, first (the side the cutter normal points away from; outside a '
                  'body cutter) or second (the normal side; inside a body cutter).', default="'both'"),
        'name': P(NAME,
                  'With a tool: Internal Name of the split result compound. Without a tool: prefix'
                  ' for the per-solid bodies (prefix + 1, 2, ...).',
                  default="'Split' (with tool) or '<base Label>_' (prefix, no tool)"),
        'tool': P(OBJECT,
                  'Internal Name of the cutting body/surface, datum or origin plane; absent separates a '
                  'multi-solid base into one body per solid.',
                  default='None (separate solids)'),
        'tool_face': P(SUBELEMENT, 'Cut with this face of tool only ("Face3").', default='None (the whole tool)'),
    },
    'DIRECT.SPLIT.FACE': {
        'base': P(OBJECT, 'Internal Name of the body whose faces the tool divides.', required=True),
        'extend': P(BOOLEAN,
                    'Extend a face or plane cutter through base (a plane to a square larger than base, a '
                    'curved face over its whole surface).', default='False'),
        'faces': P(Refused('the faces split are the ones the tool crosses; pass base and tool'),
                   'Not accepted by DIRECT.SPLIT.FACE: the faces split are the ones the tool '
                   'crosses; pass base and tool.'),
        'name': P(NAME, 'Internal Name requested for the split result object.', default="'SplitFace'"),
        'tool': P(OBJECT,
                  "Internal Name of the body/surface whose intersection splits base's faces; also a datum "
                  'or origin plane.',
                  required=True),
        'tool_face': P(SUBELEMENT,
                       'Split with this face of tool only ("Face3"): base keeps one solid and its faces are '
                       'divided along the section.', default='None (the whole tool)'),
    },
    'DIRECT.STACK.REORDER': {
        'direction': P(Enum(source='direct.handlers:REORDER_DIRECTIONS', case_insensitive=True),
                       "'down' moves target one place earlier in its stack, 'up' one place later.",
                       default="'down'"),
        'target': P(OBJECT, 'Internal Name of the Direct Edit Stack node to move.', required=True),
    },
    'DIRECT.STACK.SUPPRESS': {
        'suppressed': P(BOOLEAN,
                        'True skips the edit (keeps it in the stack), False re-enables it.',
                        default='True'),
        'target': P(OBJECT,
                    'Internal Name of the Direct Edit Stack node to suppress or restore.',
                    required=True),
    },
    'DOC.CREATE': {
        'name': P(NAME,
                  "The bound document's display name (its Label, or its internal Name). DOC.CREATE records "
                  'the document it runs on; it never creates or renames one, so any other name is refused '
                  '(create the document first: New Project, or document_create name=X).'),
    },
    'DOC.EXPORT.3MF': {
        'binary': P(_BINARY,
                    'Not accepted by DOC.EXPORT.3MF: only DOC.EXPORT.STL is written binary or '
                    'ASCII.'),
        'deviation_mm': P(_DEVIATION_MM,
                          'Linear deviation passed to Mesh.export for the 3MF mesh.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(_FEATURE_ANGLE,
                           'Not accepted by DOC.EXPORT.3MF: only DOC.EXPORT.STL and DOC.EXPORT.OBJ'
                           ' split patches by feature angle.'),
        'frame': P(_EXPORT_FRAME,
                'Not accepted by DOC.EXPORT.3MF: only the exact formats (STEP, IGES, glTF, BREP) are written in a frame; a mesh export is re-oriented with up_axis.'),
        'objects': P(OBJECTS,
                     'Objects to export; absent exports every top-level shape.',
                     default='every top-level object with faces (datums and consumed operands excluded)'),
        'overwrite': P(BOOLEAN,
                       'Replace an existing output file (and extras) instead of refusing.',
                       default='False'),
        'path': P(PATH,
                  'Output file path; extension must be .3mf. A <file>.json receipt is written '
                  'beside it.',
                  required=True),
        'per_patch_files': P(_PER_PATCH_FILES,
                             'Not accepted by DOC.EXPORT.3MF: only DOC.EXPORT.STL and '
                             'DOC.EXPORT.OBJ write one file per patch.'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale applied to the written coordinates (a unit change, e.g. 0.001 for '
                   ' metres from mm). Written in the receipt.',
                   default='1.0 (no scaling)'),
        'schema': P(_SCHEMA,
                    'Not accepted by DOC.EXPORT.3MF: only DOC.EXPORT.STEP writes an application '
                    'protocol.'),
        'unit': P(_EXCHANGE_UNIT,
               'Not accepted by DOC.EXPORT.3MF: only STEP and IGES write a length unit; the mesh formats take scale.'),
        'up_axis': P(Enum(source='publish.handlers:UP_AXES', case_insensitive=True),
                     'Axis the file treats as up: Z keeps the model as it is, Y rotates it by -90 deg '
                     'about X (the convention of most game and viewer tools).',
                     default="'Z'"),
        'verify_roundtrip': P(_VERIFY,
                              'Not accepted by DOC.EXPORT.3MF: only DOC.EXPORT.STEP reads its file back '
                              'to verify it.'),
    },
    'DOC.EXPORT.BREP': {
        'binary': P(_BINARY,
                    'Not accepted by DOC.EXPORT.BREP: only DOC.EXPORT.STL is written binary or '
                    'ASCII.'),
        'deviation_mm': P(_DEVIATION_MM,
                          'Validated but has no effect: BREP is exact B-rep.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(_FEATURE_ANGLE,
                           'Not accepted by DOC.EXPORT.BREP: only DOC.EXPORT.STL and '
                           'DOC.EXPORT.OBJ split patches by feature angle.'),
        'frame': P(OBJECT,
                   'A placed object (coordinate system, datum, part) whose placement becomes the '
                   "file's origin and axes; absent writes in the document frame (BUG-1071). STEP/IGES/"
                   'glTF then write one product per placed body (no assembly tree).',
                   default='the document frame'),
        'objects': P(OBJECTS,
                     'Objects to export; absent exports every top-level shape.',
                     default='every top-level object with faces (datums and consumed operands excluded)'),
        'overwrite': P(BOOLEAN,
                       'Replace an existing output file (and extras) instead of refusing.',
                       default='False'),
        'path': P(PATH,
                  'Output file path; extension must be .brep/.brp. A <file>.json receipt is '
                  'written beside it.',
                  required=True),
        'per_patch_files': P(_PER_PATCH_FILES,
                             'Not accepted by DOC.EXPORT.BREP: only DOC.EXPORT.STL and '
                             'DOC.EXPORT.OBJ write one file per patch.'),
        'scale': P(_MESH_ONLY,
                   'Not accepted by DOC.EXPORT.BREP: only the mesh formats (STL, OBJ, 3MF, PLY) scale or '
                   're-orient what they write.'),
        'schema': P(_SCHEMA,
                    'Not accepted by DOC.EXPORT.BREP: only DOC.EXPORT.STEP writes an application '
                    'protocol.'),
        'unit': P(_EXCHANGE_UNIT,
               'Not accepted by DOC.EXPORT.BREP: only STEP and IGES write a length unit; the mesh formats take scale.'),
        'up_axis': P(_MESH_ONLY,
                     'Not accepted by DOC.EXPORT.BREP: only the mesh formats (STL, OBJ, 3MF, PLY) scale or '
                     're-orient what they write.'),
        'verify_roundtrip': P(_VERIFY,
                              'Not accepted by DOC.EXPORT.BREP: only DOC.EXPORT.STEP reads its file back '
                              'to verify it.'),
    },
    'DOC.EXPORT.GLTF': {
        'binary': P(_BINARY,
                    'Not accepted by DOC.EXPORT.GLTF: only DOC.EXPORT.STL is written binary or '
                    'ASCII.'),
        'deviation_mm': P(_DEVIATION_MM,
                          'Linear deviation used to tessellate faces before the glTF write.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(_FEATURE_ANGLE,
                           'Not accepted by DOC.EXPORT.GLTF: only DOC.EXPORT.STL and '
                           'DOC.EXPORT.OBJ split patches by feature angle.'),
        'frame': P(OBJECT,
                   'A placed object (coordinate system, datum, part) whose placement becomes the '
                   "file's origin and axes; absent writes in the document frame (BUG-1071). STEP/IGES/"
                   'glTF then write one product per placed body (no assembly tree).',
                   default='the document frame'),
        'objects': P(OBJECTS,
                     'Objects to export; absent exports every top-level shape (assembly roots when'
                     ' present).',
                     default='every top-level object with faces (datums and consumed operands excluded)'),
        'overwrite': P(BOOLEAN,
                       'Replace an existing output file (and extras) instead of refusing.',
                       default='False'),
        'path': P(PATH,
                  'Output file path; extension must be .glb/.gltf. A <file>.json receipt is '
                  'written beside it.',
                  required=True),
        'per_patch_files': P(_PER_PATCH_FILES,
                             'Not accepted by DOC.EXPORT.GLTF: only DOC.EXPORT.STL and '
                             'DOC.EXPORT.OBJ write one file per patch.'),
        'scale': P(_MESH_ONLY,
                   'Not accepted by DOC.EXPORT.GLTF: only the mesh formats (STL, OBJ, 3MF, PLY) scale or '
                   're-orient what they write.'),
        'schema': P(_SCHEMA,
                    'Not accepted by DOC.EXPORT.GLTF: only DOC.EXPORT.STEP writes an application '
                    'protocol.'),
        'unit': P(_EXCHANGE_UNIT,
               'Not accepted by DOC.EXPORT.GLTF: only STEP and IGES write a length unit; the mesh formats take scale.'),
        'up_axis': P(Enum(source='publish.handlers:UP_AXES', case_insensitive=True),
                     'Axis the file treats as up: Y (the glTF convention) turns the model Z-up to Y-up; '
                     'Z keeps its numbers as drawn under one root node turned back (BUG-1071).',
                     default="'Y'"),
        'verify_roundtrip': P(_VERIFY,
                              'Not accepted by DOC.EXPORT.GLTF: only DOC.EXPORT.STEP reads its file back '
                              'to verify it.'),
    },
    'DOC.EXPORT.IGES': {
        'binary': P(_BINARY,
                    'Not accepted by DOC.EXPORT.IGES: only DOC.EXPORT.STL is written binary or '
                    'ASCII.'),
        'deviation_mm': P(_DEVIATION_MM,
                          'Validated but has no effect: IGES is exact B-rep.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(_FEATURE_ANGLE,
                           'Not accepted by DOC.EXPORT.IGES: only DOC.EXPORT.STL and '
                           'DOC.EXPORT.OBJ split patches by feature angle.'),
        'frame': P(OBJECT,
                   'A placed object (coordinate system, datum, part) whose placement becomes the '
                   "file's origin and axes; absent writes in the document frame (BUG-1071). STEP/IGES/"
                   'glTF then write one product per placed body (no assembly tree).',
                   default='the document frame'),
        'objects': P(OBJECTS,
                     'Objects to export; absent exports every top-level shape (assembly roots when'
                     ' present).',
                     default='every top-level object with faces (datums and consumed operands excluded)'),
        'overwrite': P(BOOLEAN,
                       'Replace an existing output file (and extras) instead of refusing.',
                       default='False'),
        'path': P(PATH,
                  'Output file path; extension must be .iges/.igs. A <file>.json receipt is '
                  'written beside it.',
                  required=True),
        'per_patch_files': P(_PER_PATCH_FILES,
                             'Not accepted by DOC.EXPORT.IGES: only DOC.EXPORT.STL and '
                             'DOC.EXPORT.OBJ write one file per patch.'),
        'scale': P(_MESH_ONLY,
                   'Not accepted by DOC.EXPORT.IGES: only the mesh formats (STL, OBJ, 3MF, PLY) scale or '
                   're-orient what they write.'),
        'schema': P(_SCHEMA,
                    'Not accepted by DOC.EXPORT.IGES: only DOC.EXPORT.STEP writes an application '
                    'protocol.'),
        'unit': P(Enum(source='publish.handlers:EXCHANGE_UNITS', case_insensitive=True),
                  'Length unit the file is written in; coordinates are converted, not relabelled, '
                  'and the read-back surface area is checked (BUG-1070).',
                  default="'MM'"),
        'up_axis': P(_MESH_ONLY,
                     'Not accepted by DOC.EXPORT.IGES: only the mesh formats (STL, OBJ, 3MF, PLY) scale or '
                     're-orient what they write.'),
        'verify_roundtrip': P(_VERIFY,
                              'Not accepted by DOC.EXPORT.IGES: only DOC.EXPORT.STEP reads its file back '
                              'to verify it.'),
    },
    'DOC.EXPORT.OBJ': {
        'binary': P(_BINARY,
                    'Not accepted by DOC.EXPORT.OBJ: only DOC.EXPORT.STL is written binary or '
                    'ASCII.'),
        'deviation_mm': P(_DEVIATION_MM,
                          'Chordal deviation of the OBJ tessellation.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(ANGLE,
                           'Dihedral angle above which edges are written to <stem>_features.obj; '
                           'absent writes no feature file.',
                           default='None (no feature-edge file)'),
        'frame': P(_EXPORT_FRAME,
                'Not accepted by DOC.EXPORT.OBJ: only the exact formats (STEP, IGES, glTF, BREP) are written in a frame; a mesh export is re-oriented with up_axis.'),
        'objects': P(OBJECTS,
                     'Objects to export; absent exports every top-level shape.',
                     default='every top-level object with faces (datums and consumed operands excluded)'),
        'overwrite': P(BOOLEAN,
                       'Replace an existing output file (and extras) instead of refusing.',
                       default='False'),
        'path': P(PATH,
                  'Output file path; extension must be .obj. A <file>.json receipt is written '
                  'beside it.',
                  required=True),
        'per_patch_files': P(BOOLEAN,
                             'Also write one <stem>_<patch>.stl per surface region (ASCII STL).',
                             default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale applied to the written coordinates (a unit change, e.g. 0.001 for '
                   ' metres from mm). Written in the receipt.',
                   default='1.0 (no scaling)'),
        'schema': P(_SCHEMA,
                    'Not accepted by DOC.EXPORT.OBJ: only DOC.EXPORT.STEP writes an application '
                    'protocol.'),
        'unit': P(_EXCHANGE_UNIT,
               'Not accepted by DOC.EXPORT.OBJ: only STEP and IGES write a length unit; the mesh formats take scale.'),
        'up_axis': P(Enum(source='publish.handlers:UP_AXES', case_insensitive=True),
                     'Axis the file treats as up: Z keeps the model as it is, Y rotates it by -90 deg '
                     'about X (the convention of most game and viewer tools).',
                     default="'Z'"),
        'verify_roundtrip': P(_VERIFY,
                              'Not accepted by DOC.EXPORT.OBJ: only DOC.EXPORT.STEP reads its file back '
                              'to verify it.'),
    },
    'DOC.EXPORT.PLY': {
        'binary': P(_BINARY,
                    'Not accepted by DOC.EXPORT.PLY: only DOC.EXPORT.STL is written binary or '
                    'ASCII.'),
        'deviation_mm': P(_DEVIATION_MM,
                          'Linear deviation passed to Mesh.export for the PLY mesh.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(_FEATURE_ANGLE,
                           'Not accepted by DOC.EXPORT.PLY: only DOC.EXPORT.STL and DOC.EXPORT.OBJ'
                           ' split patches by feature angle.'),
        'frame': P(_EXPORT_FRAME,
                'Not accepted by DOC.EXPORT.PLY: only the exact formats (STEP, IGES, glTF, BREP) are written in a frame; a mesh export is re-oriented with up_axis.'),
        'objects': P(OBJECTS,
                     'Objects to export; absent exports every top-level shape.',
                     default='every top-level object with faces (datums and consumed operands excluded)'),
        'overwrite': P(BOOLEAN,
                       'Replace an existing output file (and extras) instead of refusing.',
                       default='False'),
        'path': P(PATH,
                  'Output file path; extension must be .ply. A <file>.json receipt is written '
                  'beside it.',
                  required=True),
        'per_patch_files': P(_PER_PATCH_FILES,
                             'Not accepted by DOC.EXPORT.PLY: only DOC.EXPORT.STL and '
                             'DOC.EXPORT.OBJ write one file per patch.'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale applied to the written coordinates (a unit change, e.g. 0.001 for '
                   ' metres from mm). Written in the receipt.',
                   default='1.0 (no scaling)'),
        'schema': P(_SCHEMA,
                    'Not accepted by DOC.EXPORT.PLY: only DOC.EXPORT.STEP writes an application '
                    'protocol.'),
        'unit': P(_EXCHANGE_UNIT,
               'Not accepted by DOC.EXPORT.PLY: only STEP and IGES write a length unit; the mesh formats take scale.'),
        'up_axis': P(Enum(source='publish.handlers:UP_AXES', case_insensitive=True),
                     'Axis the file treats as up: Z keeps the model as it is, Y rotates it by -90 deg '
                     'about X (the convention of most game and viewer tools).',
                     default="'Z'"),
        'verify_roundtrip': P(_VERIFY,
                              'Not accepted by DOC.EXPORT.PLY: only DOC.EXPORT.STEP reads its file back '
                              'to verify it.'),
    },
    'DOC.EXPORT.STEP': {
        'binary': P(_BINARY,
                    'Not accepted by DOC.EXPORT.STEP: only DOC.EXPORT.STL is written binary or '
                    'ASCII.'),
        'deviation_mm': P(_DEVIATION_MM,
                          'Validated but has no effect: STEP is exact B-rep.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(_FEATURE_ANGLE,
                           'Not accepted by DOC.EXPORT.STEP: only DOC.EXPORT.STL and '
                           'DOC.EXPORT.OBJ split patches by feature angle.'),
        'frame': P(OBJECT,
                   'A placed object (coordinate system, datum, part) whose placement becomes the '
                   "file's origin and axes; absent writes in the document frame (BUG-1071). STEP/IGES/"
                   'glTF then write one product per placed body (no assembly tree).',
                   default='the document frame'),
        'objects': P(OBJECTS,
                     'Objects to export; absent exports every top-level shape (assembly roots when'
                     ' present).',
                     default='every top-level object with faces (datums and consumed operands excluded)'),
        'overwrite': P(BOOLEAN,
                       'Replace an existing output file (and extras) instead of refusing.',
                       default='False'),
        'path': P(PATH,
                  'Output file path; extension must be .step/.stp. A <file>.json receipt is '
                  'written beside it.',
                  required=True),
        'per_patch_files': P(_PER_PATCH_FILES,
                             'Not accepted by DOC.EXPORT.STEP: only DOC.EXPORT.STL and '
                             'DOC.EXPORT.OBJ write one file per patch.'),
        'scale': P(_MESH_ONLY,
                   'Not accepted by DOC.EXPORT.STEP: only the mesh formats (STL, OBJ, 3MF, PLY) scale or '
                   're-orient what they write.'),
        'schema': P(Enum(source='publish.handlers:STEP_SCHEMAS'),
                    'STEP application protocol to write.',
                    default="'AP242'"),
        'unit': P(Enum(source='publish.handlers:EXCHANGE_UNITS', case_insensitive=True),
                  'Length unit the file is written in; coordinates are converted, not relabelled, '
                  'and the read-back surface area is checked (BUG-1070).',
                  default="'MM'"),
        'up_axis': P(_MESH_ONLY,
                     'Not accepted by DOC.EXPORT.STEP: only the mesh formats (STL, OBJ, 3MF, PLY) scale or '
                     're-orient what they write.'),
        'verify_roundtrip': P(BOOLEAN,
                              'Read the written file back (OCCT XDE and an independent reader) and '
                              'compare occurrences, names, placements, colours, layers and volumes '
                              'with the model; the verdict is the receipt\'s `roundtrip` block and '
                              'a mismatch is a warning.',
                              default='False'),
    },
    'DOC.EXPORT.STL': {
        'binary': P(BOOLEAN,
                    'Write binary STL (one attribute index per region) instead of ASCII.',
                    default='False'),
        'deviation_mm': P(_DEVIATION_MM,
                          'Chordal deviation of the STL tessellation.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(ANGLE,
                           'Dihedral angle above which edges are written to <stem>_features.obj; '
                           'absent writes no feature file.',
                           default='None (no feature-edge file)'),
        'frame': P(_EXPORT_FRAME,
                'Not accepted by DOC.EXPORT.STL: only the exact formats (STEP, IGES, glTF, BREP) are written in a frame; a mesh export is re-oriented with up_axis.'),
        'objects': P(OBJECTS,
                     'Objects to export; absent exports every top-level shape.',
                     default='every top-level object with faces (datums and consumed operands excluded)'),
        'overwrite': P(BOOLEAN,
                       'Replace an existing output file (and extras) instead of refusing.',
                       default='False'),
        'path': P(PATH,
                  'Output file path; extension must be .stl. A <file>.json receipt is written '
                  'beside it.',
                  required=True),
        'per_patch_files': P(BOOLEAN,
                             'Also write one <stem>_<patch>.stl per surface region (binary when '
                             'binary=True).',
                             default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale applied to the written coordinates (a unit change, e.g. 0.001 for '
                   ' metres from mm). Written in the receipt.',
                   default='1.0 (no scaling)'),
        'schema': P(_SCHEMA,
                    'Not accepted by DOC.EXPORT.STL: only DOC.EXPORT.STEP writes an application '
                    'protocol.'),
        'unit': P(_EXCHANGE_UNIT,
               'Not accepted by DOC.EXPORT.STL: only STEP and IGES write a length unit; the mesh formats take scale.'),
        'up_axis': P(Enum(source='publish.handlers:UP_AXES', case_insensitive=True),
                     'Axis the file treats as up: Z keeps the model as it is, Y rotates it by -90 deg '
                     'about X (the convention of most game and viewer tools).',
                     default="'Z'"),
        'verify_roundtrip': P(_VERIFY,
                              'Not accepted by DOC.EXPORT.STL: only DOC.EXPORT.STEP reads its file back '
                              'to verify it.'),
    },
    'DOC.HISTORY.REDO': {},
    'DOC.HISTORY.UNDO': {},
    'DOC.IMPORT.BREP': {
        'merge': P(BOOLEAN,
                   'Merge all imported bodies into one Part::Feature compound (named after the '
                   'file stem) when more than one body was imported.',
                   default='False'),
        'name': P(_NAME,
                  'Not accepted by DOC.IMPORT.BREP: imported bodies are named from the file (and '
                  'its product names).'),
        'path': P(PATH,
                  'Filesystem path of the .brep/.brp file to import; must exist, be non-empty and '
                  'carry a .brep/.brp extension (case-insensitive).',
                  required=True),
        'prepare': P(BOOLEAN,
                     'Prepare after import: heal, stitch and remove sliver faces from each imported '
                     'body in place within a 0.1 mm deviation limit, keeping any body the repair '
                     'would not improve; the rows are in the import report (`prepare`).',
                     default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale factor applied about the origin to every imported body (unit '
                   'correction, e.g. 1000 for a file in metres).',
                   default='1.0 (no scaling)'),
        'sew': P(BOOLEAN,
                 'Sew the imported open faces/shells and turn closed shells into solids after '
                 'import.',
                 default='False'),
        'structure': P(_STRUCTURE,
                       'Not accepted by DOC.IMPORT.BREP: only STEP and IGES carry an assembly '
                       'structure.'),
    },
    'DOC.IMPORT.GLTF': {
        'merge': P(BOOLEAN,
                   'Merge all imported bodies into one Part::Feature compound (named after the '
                   'file stem) when more than one body was imported.',
                   default='False'),
        'name': P(_NAME,
                  'Not accepted by DOC.IMPORT.GLTF: imported bodies are named from the file (and '
                  'its product names).'),
        'path': P(PATH,
                  'Filesystem path of the .glb/.gltf file to import; must exist, be non-empty and '
                  'carry a .glb/.gltf extension (case-insensitive).',
                  required=True),
        'prepare': P(BOOLEAN,
                     'Prepare after import: heal, stitch and remove sliver faces from each imported '
                     'body in place within a 0.1 mm deviation limit, keeping any body the repair '
                     'would not improve; the rows are in the import report (`prepare`).',
                     default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale factor applied about the origin to every imported body (unit '
                   'correction, e.g. 1000 for a file in metres).',
                   default='1.0 (no scaling)'),
        'sew': P(_SEW, 'Not accepted by DOC.IMPORT.GLTF: a mesh import is always sewn into a shell.'),
        'structure': P(_STRUCTURE,
                       'Not accepted by DOC.IMPORT.GLTF: only STEP and IGES carry an assembly '
                       'structure.'),
    },
    'DOC.IMPORT.IGES': {
        'merge': P(BOOLEAN,
                   'Merge all imported bodies into one Part::Feature compound (named after the '
                   'file stem) when more than one body was imported.',
                   default='False'),
        'name': P(_NAME,
                  'Not accepted by DOC.IMPORT.IGES: imported bodies are named from the file (and '
                  'its product names).'),
        'path': P(PATH,
                  'Filesystem path of the .iges/.igs file to import; must exist, be non-empty and '
                  'carry a .iges/.igs extension (case-insensitive).',
                  required=True),
        'prepare': P(BOOLEAN,
                     'Prepare after import: heal, stitch and remove sliver faces from each imported '
                     'body in place within a 0.1 mm deviation limit, keeping any body the repair '
                     'would not improve; the rows are in the import report (`prepare`).',
                     default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale factor applied about the origin to every imported body (unit '
                   'correction, e.g. 1000 for a file in metres).',
                   default='1.0 (no scaling)'),
        'sew': P(BOOLEAN,
                 'Sew the imported open faces/shells and turn closed shells into solids after '
                 'import.',
                 default='True'),
        'structure': P(BOOLEAN,
                       "Keep the file's assembly structure (App::Part groups, links, colours, "
                       'layers) instead of a flat import; ignored when merge is true. It also decides '
                       "the body names: with it the bodies carry the file's names (as Import IGES in "
                       'the GUI, which ticks it), without it they are named after the file.',
                       default='False'),
    },
    'DOC.IMPORT.MESH': {
        'merge': P(BOOLEAN,
                   'Merge all imported bodies into one Part::Feature compound (named after the '
                   'file stem) when more than one body was imported.',
                   default='False'),
        'name': P(_NAME,
                  'Not accepted by DOC.IMPORT.MESH: imported bodies are named from the file (and '
                  'its product names).'),
        'path': P(PATH,
                  'Filesystem path of the .ply/.3mf mesh file to import; must exist, be non-empty and '
                  'carry a .ply/.3mf extension (case-insensitive).',
                  required=True),
        'prepare': P(BOOLEAN,
                     'Prepare after import: heal, stitch and remove sliver faces from each imported '
                     'body in place within a 0.1 mm deviation limit, keeping any body the repair '
                     'would not improve; the rows are in the import report (`prepare`).',
                     default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale factor applied about the origin to every imported body (unit '
                   'correction, e.g. 1000 for a file in metres).',
                   default='1.0 (no scaling)'),
        'sew': P(_SEW, 'Not accepted by DOC.IMPORT.MESH: a mesh import is always sewn into a shell.'),
        'structure': P(_STRUCTURE,
                       'Not accepted by DOC.IMPORT.MESH: only STEP and IGES carry an assembly '
                       'structure.'),
    },
    'DOC.IMPORT.OBJ': {
        'merge': P(BOOLEAN,
                   'Merge all imported bodies into one Part::Feature compound (named after the '
                   'file stem) when more than one body was imported.',
                   default='False'),
        'name': P(_NAME,
                  'Not accepted by DOC.IMPORT.OBJ: imported bodies are named from the file (and '
                  'its product names).'),
        'path': P(PATH,
                  'Filesystem path of the .obj file to import; must exist, be non-empty and carry '
                  'a .obj extension (case-insensitive).',
                  required=True),
        'prepare': P(BOOLEAN,
                     'Prepare after import: heal, stitch and remove sliver faces from each imported '
                     'body in place within a 0.1 mm deviation limit, keeping any body the repair '
                     'would not improve; the rows are in the import report (`prepare`).',
                     default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale factor applied about the origin to every imported body (unit '
                   'correction, e.g. 1000 for a file in metres).',
                   default='1.0 (no scaling)'),
        'sew': P(_SEW, 'Not accepted by DOC.IMPORT.OBJ: a mesh import is always sewn into a shell.'),
        'structure': P(_STRUCTURE,
                       'Not accepted by DOC.IMPORT.OBJ: only STEP and IGES carry an assembly '
                       'structure.'),
    },
    'DOC.IMPORT.STEP': {
        'merge': P(BOOLEAN,
                   'Merge all imported bodies into one Part::Feature compound (named after the '
                   'file stem) when more than one body was imported.',
                   default='False'),
        'name': P(_NAME,
                  'Not accepted by DOC.IMPORT.STEP: imported bodies are named from the file (and '
                  'its product names).'),
        'path': P(PATH,
                  'Filesystem path of the .step/.stp file to import; must exist, be non-empty and '
                  'carry a .step/.stp extension (case-insensitive).',
                  required=True),
        'prepare': P(BOOLEAN,
                     'Prepare after import: heal, stitch and remove sliver faces from each imported '
                     'body in place within a 0.1 mm deviation limit, keeping any body the repair '
                     'would not improve; the rows are in the import report (`prepare`).',
                     default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale factor applied about the origin to every imported body (unit '
                   'correction, e.g. 1000 for a file in metres).',
                   default='1.0 (no scaling)'),
        'sew': P(BOOLEAN,
                 'Sew the imported open faces/shells and turn closed shells into solids after '
                 'import.',
                 default='False'),
        'structure': P(BOOLEAN,
                       "Keep the file's assembly structure (App::Part groups, links, colours, "
                       'layers) instead of a flat import; ignored when merge is true. Pass false '
                       'for the flat Part.insert read.',
                       default='True'),
    },
    'DOC.IMPORT.STL': {
        'merge': P(BOOLEAN,
                   'Merge all imported bodies into one Part::Feature compound (named after the '
                   'file stem) when more than one body was imported.',
                   default='False'),
        'name': P(_NAME,
                  'Not accepted by DOC.IMPORT.STL: imported bodies are named from the file (and '
                  'its product names).'),
        'path': P(PATH,
                  'Filesystem path of the .stl file to import; must exist, be non-empty and carry '
                  'a .stl extension (case-insensitive).',
                  required=True),
        'prepare': P(BOOLEAN,
                     'Prepare after import: heal, stitch and remove sliver faces from each imported '
                     'body in place within a 0.1 mm deviation limit, keeping any body the repair '
                     'would not improve; the rows are in the import report (`prepare`).',
                     default='False'),
        'scale': P(Number(0, None, exclusive_min=True),
                   'Uniform scale factor applied about the origin to every imported body (unit '
                   'correction, e.g. 1000 for a file in metres).',
                   default='1.0 (no scaling)'),
        'sew': P(_SEW, 'Not accepted by DOC.IMPORT.STL: a mesh import is always sewn into a shell.'),
        'structure': P(_STRUCTURE,
                       'Not accepted by DOC.IMPORT.STL: only STEP and IGES carry an assembly '
                       'structure.'),
    },
    'DOC.PACK_AND_GO': {
        'dry_run': P(BOOLEAN,
                     'Plan only: report what would be copied, renamed and missing, write nothing.',
                     default='False'),
        'flatten': P(BOOLEAN,
                     'Put every document in the target folder instead of keeping the folder structure.',
                     default='False'),
        'overwrite': P(BOOLEAN,
                       'Replace files that already exist in the target (a target that would overwrite a '
                       'source is always refused).',
                       default='False'),
        'prefix': P(STRING, 'Text put before every packed file name (also renames the links).', default="''"),
        'source': P(PATH,
                    'Top .foamcad to pack; absent packs the saved file of the open document.',
                    default='the open document'),
        'suffix': P(STRING, 'Text put after every packed file stem (also renames the links).', default="''"),
        'target': P(PATH,
                    'Folder to pack into; created when absent. The source files are never changed.',
                    required=True),
    },
    'DOC.RECOMPUTE': {},
    'DOC.REFERENCES.LOCATE': {
        'name': P(NAME,
                  'Object to link to inside the located file.',
                  default='the last-known name of the link'),
        'object': P(OBJECT,
                    'Object holding the unresolved link; absent repairs every unresolved link the folder can '
                    'answer.'),
        'path': P(PATH,
                  'The file the link should point at, or a folder searched for each missing file name.',
                  required=True),
    },
    'DOC.REFERENCES.QUERY': {
        'include_resolved': P(BOOLEAN, 'Also list the links that resolve.', default='False'),
        'source': P(PATH,
                    'Saved .foamcad to inspect; absent inspects the open document.',
                    default='the open document'),
    },
    'DOC.REIMPORT.DXF': {
        'anchor': P(Enum(source='cad.dxf_import:ANCHORS'),
                    "Which drawing point lands on origin: 'origin', 'center' or 'min' (as SKETCH.IMPORT.DXF). "
                    "Left out: as at the last (re)import.",
                    default="'origin'"),
        'file': P(PATH, 'Changed DXF file (DWG through a configured converter). Default: the file recorded '
                        'on the sketch by its last (re)import.',
                  default='the sketch ImportSource'),
        'layers': P(ListOf(STRING), 'Layer names to read; an empty list: all layers. Left out: as at the last '
                                      '(re)import.', default='all layers'),
        'open_chains': P(Enum(source='cad.dxf_import:OPEN_CHAINS'),
                         "Open chains become 'construction' (default) or stay 'model' geometry. "
                         "Left out: as at the last (re)import.",
                         default="'construction'"),
        'origin': P(Vector(LENGTH, 2), 'Position [x, y] in the sketch plane where the anchor point lands. '
                    'Left out: as at the last (re)import.',
                    default='[0, 0]'),
        'scale': P(Number(1e-9, 1e9), 'Extra scale factor applied on top of the unit conversion. '
                   'Left out: as at the last (re)import.', default='1'),
        'sync_regions': P(BOOLEAN, 'Refresh the derived region object after the update.',
                          default='True when the sketch has one'),
        'target': P(OBJECT, 'Sketch to update in place (its name, constraints and dependents stay).',
                    required=True),
        'tolerance': P(LENGTH, 'Merge tolerance (mm) for the file, and the match tolerance for joints on '
                               'features built from the sketch. Left out: the merge tolerance of the last '
                               '(re)import.', default='0.01 mm'),
        'units': P(Enum(source='cad.dxf_import:UNIT_CHOICES', case_insensitive=True),
                   "Drawing units: 'auto' reads $INSUNITS and refuses a unitless file; or a name. "
                   "Left out: as at the last (re)import.",
                   default="'auto'"),
        'unmapped': P(Enum(source='cad.assembly_tools:UNMAPPED_ACTIONS'),
                      'What to do with associations that are ambiguous or lost: suspend (update, joints '
                      'suspended, dimensions flagged), remove (also delete the joints) or refuse the update.',
                      default="'suspend'"),
    },
    'DOC.REIMPORT.STEP': {
        'path': P(PATH, 'Changed .step/.stp file. Default: the file recorded on the object by its last '
                        '(re)import.',
                  default='the object ImportSource'),
        'scale': P(Number(1e-9, 1e9), 'Scale factor for the file. Left out: as at the last (re)import.', default='1'),
        'solid': P(Integer(1, None), 'Which solid of the file this object comes from when the file holds '
                                     'several (1-based).', default='the only solid'),
        'target': P(OBJECT, 'Imported solid (a plain Part::Feature) to update in place; its name, mates, '
                            'drawing dimensions and regions stay.', required=True),
        'tolerance': P(LENGTH, 'Position tolerance when re-matching mate faces and edges.', default='0.01 mm'),
        'unmapped': P(Enum(source='cad.assembly_tools:UNMAPPED_ACTIONS'),
                      'What to do with associations that are ambiguous or lost: suspend (update, joints '
                      'suspended, dimensions flagged), remove (also delete the joints) or refuse the update.',
                      default="'suspend'"),
    },
    'DOC.REVERT': {
        'discard_unsaved': P(BOOLEAN,
                             'Must be true: reverting discards every change since the last save '
                             '(Std_Revert).',
                             required=True),
    },
    'DOC.REVISION.COMPARE': {},
    'DOC.REVISION.CREATE': {
        # M7 D-B027-9: an empty label is refused, as Mark Revision refuses it
        'label': P(String('a label of at most 255 characters with at least one letter, digit or sign', 255,
                          pattern=r'^\s*\S'),
                   'User-meaningful label recorded on the revision checkpoint artifact.',
                   required=True),
    },
    'DOC.SAVE': {},
    'DOC.SAVE_AS': {
        'overwrite': P(BOOLEAN,
                       'Replace the file if it exists; otherwise an existing path is refused.',
                       default='false'),
        'path': P(PATH,
                  'Absolute .foamcad file to save the document as; the document takes this file '
                  'name, as Save As does.',
                  required=True),
    },
    'DRAWING.BALLOON': {
        'bom': P(OBJECT, 'BOM table (DRAWING.BOM) whose item the balloon shows.', required=True),
        'item': P(INTEGER, 'BOM item number to point at; give item or part.', default='from part'),
        'name': P(NAME, 'Name of the created balloon.', default="'Balloon'"),
        'part': P(STRING, 'Source part (object name or label) to point at; the balloon follows the part when '
                          'the item numbers change and is flagged dangling if the part leaves the BOM.',
                  default='from item'),
        'view': P(OBJECT, 'Drawing view that shows the part.', required=True),
        'x': P(LENGTH, 'Balloon centre x on the sheet; give both x and y.', default='beside the part'),
        'y': P(LENGTH, 'Balloon centre y on the sheet.', default='beside the part'),
    },
    'DRAWING.BALLOON.AUTO': {
        'bom': P(OBJECT, 'BOM table (DRAWING.BOM) whose items the balloons show.',
                 default="the view's assembly's BOM table, on the same sheet first"),
        'view': P(OBJECT, 'Drawing view of an assembly; every BOM part drawn there without a balloon gets one, '
                          'placed in the free spot nearest the part, in one revision.', required=True),
    },
    'DRAWING.BOM': {
        'assembly': P(OBJECT, 'Native Assembly whose leaf occurrences are counted, one row per part with its '
                              'quantity; the active configuration decides which occurrences count.',
                      required=True),
        'name': P(NAME, 'Name of the table view (its data sheet is <name>Data).', default="'BOM'"),
        'sheet': P(OBJECT, 'Drawing sheet that receives the table.', required=True),
        'x': P(LENGTH, 'Table centre x on the sheet; give both x and y.', default='bottom right corner'),
        'y': P(LENGTH, 'Table centre y on the sheet.', default='bottom right corner'),
    },
    'DRAWING.DIMENSION': {
        'edge': P(DOTTED,
                  "Model edge to dimension, 'Object.EdgeN'; the object must be drawn in the view. A pick on the "
                  "sheet, 'View.EdgeN' (numbered from 0 as the page numbers it), is mapped to the model edge it "
                  "draws (PLAN-021 A5-20).",
                  required=True),
        'kind': P(Enum(source='drawing.model:DIMENSION_KINDS'),
                  "'length' for a straight edge, 'radius' or 'diameter' for "
                  "a circle; 'auto' picks length for a line and diameter for a circle; 'horizontal' and "
                  "'vertical' give the sheet-axis extent of an edge or between two references; 'distance' "
                  "the gap between two references; 'angle' the angle between two straight edges.",
                  default="'auto'"),
        'edge2': P(DOTTED, "Second reference, 'Object.EdgeN' or 'Object.VertexN'; needed by kind 'distance' and "
                           "'angle', optional for 'horizontal' and 'vertical' (the span between the two).",
                   default='none'),
        'measure': P(Enum(source='drawing.model:MEASURES'),
                     "'projected' measures what the view shows (the default); 'true' the 3D value "
                     "(the default for an angle).",
                     default="'projected', 'true' for an angle"),
        'name': P(NAME, 'Name of the created dimension.', default="'Dimension'"),
        'tol_minus': P(LENGTH, 'Lower deviation (a positive length; the sign is applied for you).',
                       default='no tolerance'),
        'tol_plus': P(LENGTH, 'Upper deviation; equal plus and minus make a symmetric +- tolerance.',
                      default='no tolerance'),
        'view': P(OBJECT, 'Drawing view that shows the dimension.', required=True),
        'x': P(LENGTH, 'Sheet X (mm from the sheet origin) of the dimension text, where it was clicked; needs y '
                       '(PLAN-021 A5-20).', default="TechDraw's placement"),
        'y': P(LENGTH, 'Sheet Y (mm) of the dimension text; needs x.', default="TechDraw's placement"),
    },
    'DRAWING.DIMENSION.RESOLVE': {
        'dimension': P(OBJECT, 'Dimension flagged for review whose edge you are choosing.', required=True),
        'edge': P(DOTTED, "The candidate edge to measure, 'Object.EdgeN' (the review message lists the candidates).",
                  required=True),
        'reference': P(INTEGER, 'Which reference of a two-reference dimension to re-pick (0 or 1).',
                       default='the first one under review'),
    },
    'DRAWING.DELETE': {
        'objects': P(AnyOf(OBJECT, ListOf(OBJECT, min_items=1)),
                     'Drawing sheets, views, dimensions or annotations to delete; whatever cannot live without them '
                     '(the views of a sheet, the sections of a base view, the dimensions of a view) goes too.',
                     required=True),
    },
    'DRAWING.MAKE': {
        'hidden_lines': P(BOOLEAN, 'Draw hidden edges as dashed lines in every view.', default='False'),
        'iso': P(BOOLEAN, 'Add an isometric view beside the three standard views.', default='True'),
        'name': P(NAME, 'Name of the sheet; its views are named <name>_Front, _Top, _Right and _Iso.',
                  default="'Drawing'"),
        'projection': P(Enum(source='drawing.model:PROJECTIONS'),
                        "Projection angle: 'first' (ISO) or 'third' (ASME).",
                        default="'first' for ISO templates, 'third' for ASME"),
        'scale': P(NUMBER, 'View scale factor (0.5 is 1:2); absent picks the largest standard scale that fits.',
                   default='best standard fit'),
        'source': P(OBJECTS, 'Model objects to draw.', required=True),
        'template': P(Enum(source='drawing.model:TEMPLATES'), 'Stock TechDraw sheet template (paper size and border).',
                      default="'A3_Landscape_titleblock' (A3 with a title block, as the forms)"),
    },
    'DRAWING.TITLEBLOCK.SET': {
        'fields': P(MAPPING, 'Title-block field name -> text, for fields of the sheet template (drawn_by, '
                    'date_of_issue, sheet_number...); a field the template does not have is refused.', required=True),
        'sheet': P(OBJECT, 'Drawing sheet whose title block is filled.', required=True),
    },
    'DRAWING.SHEET.RENAME': {
        'label': P(STRING, 'New label of the sheet (shown in its tab); it must be unique among sheets.', required=True),
        'sheet': P(OBJECT, 'Drawing sheet to rename.', required=True),
    },
    'DRAWING.VIEW.AUXILIARY': {
        'base': P(OBJECT, 'Drawing view that shows the inclined edge.', required=True),
        'edge': P(DOTTED, "Straight model edge 'Object.EdgeN' the view looks square onto; the view looks along the "
                          "normal of the edge in the base view's plane.", required=True),
        'gap': P(LENGTH, 'Space between the base view and the auxiliary view.', default='20 mm'),
        'name': P(NAME, 'Name of the created view.', default="'Auxiliary'"),
        'side': P(Enum(source='drawing.bom:SECTION_SIDES'),
                  "'+' looks from the left of the edge as the base view shows it, '-' from the right.", default="'+'"),
    },
    'DRAWING.VIEW.BROKEN': {
        'axis': P(Enum(source='drawing.model_ext:BREAK_AXES'),
                  "'horizontal' cuts a span out along the view's width, 'vertical' along its height.",
                  default="'horizontal'"),
        'base': P(OBJECT, 'Drawing view to shorten.', required=True),
        'end': P(LENGTH, 'Where the removed span ends, measured from the left (or bottom) of the part.', required=True),
        'gap': P(LENGTH, 'Space left between the two closed-up ends.', default='10 mm'),
        'hide_base': P(BOOLEAN, 'Hide the view that was broken, with its dimensions, so the broken view replaces it.',
                       default='True'),
        'name': P(NAME, 'Name of the created view.', default="'Broken'"),
        'start': P(LENGTH, 'Where the removed span starts, measured from the left (or bottom) of the part.',
                   required=True),
    },
    'DRAWING.VIEW.CROP': {
        'frame': P(BOOLEAN, 'Draw the window outline.', default='True'),
        'height': P(LENGTH, 'Height of the window.', required=True),
        'name': P(NAME, 'Name of the created crop.', default="'Crop'"),
        'views': P(AnyOf(OBJECT, ListOf(OBJECT, min_items=1)), 'Drawing views shown through the window.', required=True),
        'width': P(LENGTH, 'Width of the window.', required=True),
        'x': P(LENGTH, 'Window centre x on the sheet; give both x and y.', default='the first view'),
        'y': P(LENGTH, 'Window centre y on the sheet.', default='the first view'),
    },
    'DRAWING.DIMENSION.CALLOUT': {
        'count': P(INTEGER, 'Number of identical holes the callout covers (printed as 2X, 4X...).', default='1'),
        'depth': P(LENGTH, 'Hole or thread depth; a blind hole prints x depth DEEP.', default='none'),
        'edge': P(DOTTED, "Model edge the callout points at, 'Object.EdgeN': the rim circle of a hole or thread, the "
                          "slanted edge of a chamfer.", required=True),
        'kind': P(Enum(source='drawing.model_ext:CALLOUT_KINDS'),
                  "'hole' prints the diameter read from the circle, 'thread' a metric thread (M10, M10x1.5), "
                  "'chamfer' the legs of the chamfer (C2, or 2 x 30 deg).", default="'hole'"),
        'name': P(NAME, 'Name of the created callout text (its leader is <name>Leader).', default="'Callout'"),
        'pitch': P(LENGTH, 'Thread pitch printed after the diameter.', default='none'),
        'size': P(LENGTH, 'Thread major diameter, or the first chamfer leg when the edge is not slanted in the view.',
                  default='read from the edge'),
        'size2': P(LENGTH, 'Second chamfer leg.', default='size'),
        'through': P(BOOLEAN, 'A through hole prints THRU instead of a depth.', default='False'),
        'view': P(OBJECT, 'Drawing view that shows the edge.', required=True),
        'x': P(LENGTH, 'Label position x on the sheet; give both x and y.', default='beside the edge'),
        'y': P(LENGTH, 'Label position y on the sheet.', default='beside the edge'),
    },
    'DRAWING.DIMENSION.SERIES': {
        'axis': P(Enum(source='drawing.model_ext:SERIES_AXES'),
                  "'horizontal' measures along the view's width (dimension lines below or above the part), "
                  "'vertical' along its height.", default="'horizontal'"),
        'mode': P(Enum(source='drawing.model_ext:SERIES_MODES'),
                  "'chain' measures between neighbouring vertices in one row, 'baseline' from the first vertex to "
                  "every other in stacked rows, 'ordinate' from the first vertex to every other with each value "
                  "at its own vertex.", default="'chain'"),
        'name': P(NAME, 'Name prefix of the created dimensions (<name>1, <name>2, ...).', default="'Series'"),
        'points': P(ListOf(DOTTED, min_items=2), "Vertices to measure, 'Object.VertexN'; the first is the datum of a "
                                                 "baseline or ordinate series.", required=True),
        'side': P(Enum(source='drawing.bom:SECTION_SIDES'),
                  "'-' puts the dimensions below (horizontal) or left of (vertical) the part, '+' above or right.",
                  default="'-'"),
        'spacing': P(LENGTH, 'Distance between stacked baseline rows.', default='8 mm'),
        'view': P(OBJECT, 'Drawing view that shows the vertices.', required=True),
    },
    'DRAWING.DIMENSION.AUTO': {
        'holes': P(BOOLEAN, 'Add a diameter for each distinct round hole facing the view.', default='True'),
        'max_holes': P(INTEGER, 'Most hole diameters to add.', default='8'),
        'name': P(NAME, 'Name prefix of the created dimensions.', default="'Auto'"),
        'overall': P(BOOLEAN, 'Add the overall width and height between the extreme vertices.', default='True'),
        'view': P(OBJECT, 'Drawing view to dimension; a dimension that already exists is not repeated.', required=True),
    },
    'DRAWING.DIMENSION.IMPORT': {
        'name': P(NAME, 'Name prefix of the created dimensions.', default="'Imported'"),
        'source': P(OBJECT, 'Drawn model object whose sketches are read.', default='every object of the view'),
        'view': P(OBJECT, 'Drawing view that receives the dimensions.', required=True),
    },
    'DRAWING.ANNOTATE': {
        'all_around': P(BOOLEAN, 'Weld: all-around circle.', default='False'),
        'by': P(STRING, 'Revision: initials of the author.', default='empty'),
        'characteristic': P(Enum(source='drawing.model_ext:GDT_CHARACTERISTICS'),
                            'Frame: geometric characteristic (ISO 1101).', default='required for gdt_frame'),
        'date': P(STRING, 'Revision: date text.', default='today'),
        'datums': P(ListOf(STRING), "Frame: datum references, for example ['A', 'B'].", default='none'),
        'edge': P(DOTTED, "Model edge or vertex the annotation points at, 'Object.EdgeN'; needed by weld, centre_mark, "
                          "centre_line and cosmetic_thread, optional for the others (it then follows the edge).",
                  default='none'),
        'edge2': P(DOTTED, 'Second reference of a centre line: another parallel edge, or another circle.', default='none'),
        'edit': P(OBJECT, 'Weld: a placed weld symbol to change instead of making one; only the weld parameters given '
                          '(weld_type, side, size, text, all_around, field) change.', default='none: a new annotation'),
        'extension': P(LENGTH, 'Centre mark or line: how far it runs past the circle or edges.', default='3 mm'),
        'field': P(BOOLEAN, 'Weld: field weld flag.', default='False'),
        'font': P(STRING, 'Note, surface finish, frame or datum: font family of the text, for example Arial (BUG-4706).',
                  default="the sheet's standard font"),
        'kind': P(Enum(source='drawing.model_ext:ANNOTATION_KINDS'),
                  'note, surface_finish, weld, centre_mark, centre_line, cosmetic_thread, revision, gdt_frame or datum.',
                  required=True),
        'letter': P(STRING, 'Datum: one or two letters.', default='required for datum'),
        'name': P(NAME, 'Name of the created object.', default='by kind'),
        'process': P(Enum(source='drawing.model_ext:FINISH_PROCESSES'),
                     "Surface finish: 'any', 'machined' (material removal required) or 'no_removal'.", default="'any'"),
        'rev': P(STRING, 'Revision: revision letter.', default='the next letter'),
        'sheet': P(OBJECT, 'Drawing sheet, when the annotation belongs to no view.', default='the view sheet'),
        'side': P(Enum(source='drawing.model_ext:WELD_SIDES'), "Weld: 'arrow' side or 'other' side of the joint.",
                  default="'arrow'"),
        'size': P(STRING, 'Weld: size printed left of the symbol.', default='empty'),
        'text': P(STRING, 'Note text; surface roughness value (Ra 1.6); revision description; weld tail text.',
                  default='required for note and revision'),
        'text_height': P(LENGTH, 'Note, surface finish, frame or datum: letter height of the text; a symbol is scaled '
                         'with it (BUG-4706).',
                         default='note: the sheet label size (5 mm); symbols: 3.5 to 4 mm'),
        'tolerance': P(STRING, 'Frame: tolerance value, for example 0.05 or a diameter 0.1.', default='required for gdt_frame'),
        'view': P(OBJECT, 'Drawing view the annotation belongs to.', default='none'),
        'weld_type': P(Enum(source='drawing.model_ext:WELD_TYPES'), 'Weld: groove or fillet type.', default="'fillet'"),
        'x': P(LENGTH, 'Position x on the sheet; give both x and y.', default='beside the anchor'),
        'y': P(LENGTH, 'Position y on the sheet.', default='beside the anchor'),
    },
    'DRAFT.DRAW': {
        'closed': P(BOOLEAN, 'Wire, B-spline or Bezier: join the last point back to the first.', default='False'),
        'end_angle': P(ANGLE, 'Circle: where an arc of it ends, counter-clockwise from the x axis of its plane.',
                       default='none: a full circle'),
        'face': P(BOOLEAN, 'Rectangle, circle, arc, polygon, ellipse, or a closed wire, B-spline or Bezier '
                  'curve: fill it with a face.',
                  default='the Draft "Make face" setting (on), as the Draft tools (BUG-3361)'),
        'font': P(STRING, 'shapestring: a .ttf/.otf path or a file in the Windows Fonts folder. The Shape from '
                          "text panel starts with the system's arial.ttf; give font 'arial.ttf' for the same shape "
                          '(M7 D-B081-4).',
                  default='the bundled osifont'),
        'height': P(LENGTH, 'Rectangle height (y), or the shapestring letter size.',
                    default='required for a rectangle or a shapestring'),
        'kind': P(Enum(source='cad.draft_2d:DRAW_KINDS'), 'The Draft object to make.', default="'line'"),
        'label_type': P(Enum(source='cad.draft_2d:LABEL_TYPES'),
                        "label: what the label shows (Draft's label types; the Label tool remembers its last, "
                        "Custom at first).",
                        default="'Custom' with text, 'Label' with a target, else 'Position' (BUG-3362)"),
        'layer': P(OBJECT, 'Draft layer to put the new object on.', default='none'),
        'name': P(NAME, 'Label of the new object.', default='the Draft default'),
        'points': P(ListOf(ListOf(LENGTH, 2, 3), min_items=1),
                    'Points [x, y] or [x, y, z]: line 2, wire and B-spline 2 or more, arc 3 (start, through, end), '
                    'dimension 2 (+ the dimension line position); one for the origin or centre of the rest.',
                    required=True),
        'radius': P(LENGTH, 'Circle, polygon or ellipse (major) radius.', default='required for those kinds'),
        'radius2': P(LENGTH, 'Ellipse radius along y (radius is along x); the larger one is the major axis.',
                     default='required for an ellipse'),
        'rotation': P(ListOf(NUMBER, 4, 4), 'Rotation of the drawing plane as a quaternion [x, y, z, w] (the Draft '
                      'working plane the Drafting buttons draw on); points stay in world coordinates.',
                      default="identity, or the plane's"),
        'sides': P(Integer(3, None), 'Polygon side count.', default='required for a polygon'),
        'start_angle': P(ANGLE, 'Circle: where an arc of it starts, counter-clockwise from the x axis of its plane.',
                         default='none: a full circle'),
        'target': P(OBJECT, 'label: the object the label names (its Label is shown).', default='none'),
        'text': P(STRING, 'Text kind: the string; a newline starts another line. shapestring: the string. label: '
                          'custom text.', default='required for text and shapestring'),
        'width': P(LENGTH, 'Rectangle width (x).', default='required for a rectangle'),
    },
    'DRAFT.MODIFY': {
        'action': P(Enum(source='cad.draft_2d:MODIFY_ACTIONS'), 'The edit to make.', default="'move'"),
        'align': P(Enum(source='cad.draft_2d:PATH_ALIGN_MODES'),
                   "array_path: 'off' keeps the base's orientation; 'original', 'frenet' or 'tangent' turn each copy "
                   'with the path (Draft PathArray AlignMode).', default="'off'"),
        'angle': P(ANGLE, 'Rotate: the turn; polar array: the sweep.', default='required for rotate, 360 deg for an array'),
        'at': P(ListOf(LENGTH, 2, 3), 'split: the point [x, y] the wire is split at (its nearest point on the wire).',
                default='required for split'),
        'boundary': P(OBJECT, 'trim_extend: the object whose edges the wire end is carried to (extended or trimmed).',
                      default='None (give distance instead)'),
        'center': P(ListOf(LENGTH, 2, 3), 'Centre [x, y] of a rotation, scaling or polar array.', default='[0, 0, 0] mm'),
        'copy': P(BOOLEAN, 'Leave the original and make a transformed copy.', default='False'),
        'count': P(Integer(1, None), 'Array columns (orthogonal) or instances (polar or path, at least 2).',
                   default='2; 4 for a path array, as the Path array button (BUG-3360)'),
        'delta': P(ListOf(LENGTH, 2, 3), 'Move vector, the column step of an orthogonal array, or the stretch.',
                   default='required for move, array_ortho and stretch'),
        'delete': P(BOOLEAN, 'fillet: remove the two source objects (the fillet keeps their trimmed edges), default False (the Fillet card in the window starts with it on); upgrade, downgrade: remove the sources, default True as the Draft buttons do (BUG-2939).',
                    default='False'),
        'distance': P(LENGTH, "Offset distance; positive is to the left of the first segment's direction (inward on a counter-clockwise outline), negative to the right. trim_extend: how far the end moves on (negative shortens).", default='required for offset'),
        'end': P(Enum(source='cad.draft_2d:WIRE_ENDS'), 'trim_extend: which end of the wire moves.', default="'end'"),
        'factor': P(NUMBER, 'Uniform scale factor.', default='required for scale'),
        'fuse': P(BOOLEAN, 'array_ortho: fuse the copies that touch into one shape (the Ortho Array Fuse box).',
                  default='False'),
        'layer': P(OBJECT, 'Draft layer to put new copies (copy, mirror, clone, array) on.', default='none'),
        'link': P(BOOLEAN, 'Arrays: make a link array (lighter; copies follow the base) instead of a plain one.',
                  default='orthogonal and polar: the Draft "Link array" setting (on), as their task panel; '
                          'path and point: False, as their buttons (BUG-3359)'),
        'mirror_line': P(ListOf(ListOf(LENGTH, 2, 3), 2, 2), 'The mirror axis as two points.',
                         default='required for mirror'),
        'name': P(NAME, 'Label of a single new object.', default='the Draft default'),
        'objects': P(OBJECTS, 'Draft objects to edit (fillet takes two, join two or more, offset one).', required=True),
        'path': P(OBJECT, 'array_path: the wire or edge the copies follow.', default='required for array_path'),
        'path_edges': P(ListOf(STRING), "array_path: the edges of the path to follow, for example ['Edge1', 'Edge2'].",
                        default='the whole path'),
        'picked': P(ListOf(ListOf(LENGTH, 2, 3)),
                    'stretch: move only the points in the region that are at one of these [x, y, z] (an upright wire: '
                    'the region has no height).', default='every point in the region'),
        'point_object': P(OBJECT, 'array_point: the object whose points the copies are placed on.',
                          default='required for array_point'),
        'row_delta': P(ListOf(LENGTH, 2, 3), 'Orthogonal array row step.', default='[0, |delta|, 0]'),
        'radius': P(LENGTH, 'Fillet radius (or chamfer distance).', default='required for fillet'),
        'region': P(ListOf(ListOf(LENGTH, 2, 3), 2, 2),
                    'stretch: the box [[x, y], [x, y]] whose points move by delta (objects wholly inside move whole).',
                    default='required for stretch'),
        'chamfer': P(BOOLEAN, 'Fillet: cut a straight chamfer instead of an arc.', default='False'),
        'rows': P(Integer(1, None), 'Orthogonal array rows.', default='1'),
        'z_count': P(Integer(1, None), 'Orthogonal array layers along z.', default='1'),
        'z_delta': P(ListOf(LENGTH, 2, 3), 'Orthogonal array layer step.', default='[0, 0, 10] mm'),
    },
    'DRAFT.SKETCH.BRIDGE': {
        'autoconstraints': P(BOOLEAN, 'to_sketch: add coincident, horizontal and vertical constraints.', default='True'),
        'delete': P(BOOLEAN, 'Remove the source objects after converting.', default='False'),
        'layer': P(OBJECT, 'to_sketch: Draft layer to put the new sketch on.', default='none'),
        'direction': P(Enum(source='cad.draft_2d:BRIDGE_DIRECTIONS'),
                       "'to_sketch' turns Draft objects into one sketch; 'to_draft' turns a sketch into Draft objects.",
                       default="'to_sketch'"),
        'name': P(NAME, 'to_sketch: name of the new sketch.', default="'Sketch'"),
        'objects': P(OBJECTS, 'Draft objects (to_sketch) or the sketch (to_draft).', required=True),
    },
    'DRAFT.LAYER': {
        'action': P(Enum(source='cad.draft_2d:LAYER_ACTIONS'), "'create' a layer, 'add' objects to one, or 'lock' / 'unlock' one (a locked layer's objects cannot be picked or modified).", default="'create'"),
        'layer': P(OBJECT, 'add, lock, unlock: the Draft layer.', default='required for add, lock, unlock'),
        'line_color': P(Vector(NUMBER, 3), 'create: line colour [r, g, b], each 0 to 1 (GUI session only: a display '
                        'property, refused headless).', default='[0, 0, 0]'),
        'line_width': P(NUMBER, 'create: line width (GUI session only: a display property, refused headless).',
                        default='2'),
        'name': P(NAME, 'create: layer name.', default="'Layer'"),
        'objects': P(OBJECTS, 'add: objects to put on the layer.', default='required for add'),
        'shape_color': P(Vector(NUMBER, 3), 'create: face colour [r, g, b], each 0 to 1 (GUI session only: a '
                         'display property, refused headless).', default='[0.8, 0.8, 0.8]'),
    },
    'DRAFT.HATCH': {
        'layer': P(OBJECT, 'Draft layer to put the hatch on.', default='none'),
        'name': P(NAME, 'Label of the hatch.', default="'Hatch'"),
        'object': P(OBJECT, 'Closed Draft object (or any shape with a face) to hatch.', required=True),
        'pattern': P(Enum(source='cad.draft_2d:HATCH_PATTERNS'), 'Stock FCPAT hatch pattern (the same set DRAWING.HATCH offers).', default="'diagonal'"),
        'rotation': P(ANGLE, 'Pattern rotation.', default='0 deg'),
        'scale': P(NUMBER, 'Pattern spacing factor.', default='1'),
    },
    'DRAWING.HATCH': {
        'action': P(Enum(source='drawing.model_ext:HATCH_ACTIONS'), "'add' a hatch, 'edit' one, or 'remove' it.",
                    default="'add'"),
        'face': P(STRING, "The view's face to hatch, FaceN counted from Face0 (several separated by commas); a section "
                          "view's cut face is Face0.", default="'Face0'"),
        'hatch': P(OBJECT, 'The hatch to edit or remove.', default='required for edit and remove'),
        'name': P(NAME, 'Name of the created hatch.', default="'Hatch'"),
        'pattern': P(Enum(source='drawing.model_ext:HATCH_PATTERNS'), 'Hatch pattern.', default="'diagonal'"),
        'rotation': P(ANGLE, 'Pattern rotation.', default='0 deg'),
        'scale': P(NUMBER, 'Pattern spacing factor (1 is the pattern spacing: 4 mm for the diagonals).', default='1'),
        'view': P(OBJECT, 'Drawing view that owns the face.', default='required for add'),
    },
    'DRAWING.EXPORT.SVG': {
        'overwrite': P(BOOLEAN, 'Replace an existing file instead of refusing.', default='False'),
        'path': P(PATH, 'Output file; the extension must be .svg.', required=True),
        'sheet': P(OBJECT, 'Drawing sheet to export.', required=True),
    },
    'DRAWING.PRINT': {
        'margin': P(LENGTH, 'Unprintable margin of the paper.', default='5 mm'),
        'overwrite': P(BOOLEAN, 'Replace an existing file instead of refusing.', default='False'),
        'paper': P(Enum(source='drawing.export_ext:PAPER_CHOICES'),
                   "Paper size, or 'sheet' for the sheet's own size.", default="'sheet'"),
        'path': P(PATH, 'Output file; the extension must be .pdf.', required=True),
        'scale': P(STRING, "Print scale: 'fit', a ratio (1:1 keeps the sheet's size, 1:2 prints it half size, 2:1 double), "
                           "a percentage (50%) or a factor.", default="'1:1'"),
        'send_to_printer': P(BOOLEAN, 'After the PDF is written, also print the sheet on a real printer (the GUI '
                                      'session opens the system print dialog). A session with no GUI warns and '
                                      'keeps the PDF.', default='False'),
        'sheet': P(OBJECT, 'Drawing sheet to print.', required=True),
    },
    'DRAWING.EXPORT.DWG': {
        'converter': P(PATH, 'Program that turns a DXF into a DWG (ODA File Converter or LibreDWG dwg2dxf family).',
                       default='FOAMCAD_DWG_CONVERTER, then PATH, then Program Files'),
        'overwrite': P(BOOLEAN, 'Replace existing files instead of refusing.', default='False'),
        'path': P(PATH, 'Output file; the extension must be .dwg.', required=True),
        'sheet': P(OBJECT, 'Drawing sheet to export.', required=True),
    },
    'DRAWING.EXPORT.DXF': {
        'overwrite': P(BOOLEAN, 'Replace an existing file instead of refusing.', default='False'),
        'path': P(PATH, 'Output file; the extension must be .dxf.', required=True),
        'sheet': P(OBJECT, 'Drawing sheet to export.', required=True),
    },
    'DRAWING.EXPORT.PDF': {
        'overwrite': P(BOOLEAN, 'Replace an existing file instead of refusing.', default='False'),
        'path': P(PATH, 'Output file; the extension must be .pdf.', required=True),
        'sheet': P(OBJECT, 'Drawing sheet to export, one page.', required=True),
    },
    'DRAWING.NEW_SHEET': {
        'name': P(NAME, 'Name and label of the new sheet.', default="'Drawing'"),
        'projection': P(Enum(source='drawing.model:PROJECTIONS'),
                        "Projection angle of the sheet: 'first' (ISO) or 'third' (ASME).",
                        default="'first' for ISO templates, 'third' for ASME"),
        'template': P(Enum(source='drawing.model:TEMPLATES'),
                      'Stock TechDraw sheet template (paper size and border).',
                      default="'A3_Landscape_titleblock' (A3 with a title block, as the forms)"),
    },
    'DRAWING.REFRESH': {
        'sheet': P(OBJECT, 'Limit the check to this sheet.', default='every sheet'),
    },
    'DRAWING.VIEW.BASE': {
        'direction': P(Enum(source='drawing.model:BASE_VIEWS'),
                       "Viewing direction: 'front' (looking along +y), 'back', 'top', 'bottom', 'left', "
                       "'right' or 'iso'.",
                       default="'front'"),
        'assembly': P(OBJECT, 'Native Assembly to draw: its members minus those the active configuration hides; '
                              'the view follows the assembly. Give assembly or source.',
                      default='from source'),
        'hidden_lines': P(BOOLEAN, 'Draw hidden edges as dashed lines.', default='False'),
        'name': P(NAME, 'Name of the created view.', default="'View'"),
        'scale': P(NUMBER, 'View scale factor (0.5 is 1:2); absent picks the largest standard scale '
                           'that fits the base view and its neighbours on the sheet.',
                   default='best standard fit'),
        'sheet': P(OBJECT, 'Drawing sheet that receives the view.', required=True),
        'source': P(OBJECTS, 'Model objects drawn in the view; give source or assembly.', default='from assembly'),
        'x': P(LENGTH, 'View centre x on the sheet (mm from the lower-left corner); give both x and y.',
               default='centres the base view and its neighbours'),
        'y': P(LENGTH, 'View centre y on the sheet (mm from the lower-left corner).',
               default='centres the base view and its neighbours'),
    },
    'DRAWING.VIEW.DETAIL': {
        'at': P(Vector(_DETAIL_POINT, 3), 'Model point [x, y, z] the detail circle is centred on: length '
                'Quantities or plain numbers in mm (the document unit).', required=True),
        'base': P(OBJECT, 'Drawing view the detail magnifies.', required=True),
        'magnification': P(NUMBER, 'Detail scale relative to the base view (2 doubles it).', default='4'),
        'name': P(NAME, 'Name of the created view.', default="'Detail'"),
        'radius': P(LENGTH, 'Radius of the detail circle in model units.', required=True),
        'x': P(LENGTH, 'Detail centre x on the sheet; give both x and y.', default='top right corner'),
        'y': P(LENGTH, 'Detail centre y on the sheet.', default='top right corner'),
    },
    'DRAWING.VIEW.PROJECTED': {
        'base': P(OBJECT, 'Drawing view the new view is projected from.', required=True),
        'direction': P(Enum(source='drawing.model:PROJECTED_VIEWS'),
                       "Which neighbour: 'right', 'left', 'top', 'bottom' or 'back' (where the viewer "
                       "stands relative to the base view); the sheet's first/third angle decides the side "
                       "it is drawn on.",
                       required=True),
        'gap': P(LENGTH, 'Space between the base view and the new view on the sheet.', default='20 mm'),
        'name': P(NAME, 'Name of the created view.', default="'<base>_<Direction>'"),
    },
    'DRAWING.VIEW.SECTION': {
        'axis': P(Enum(source='drawing.bom:SECTION_AXES'),
                  'Model axis the cut plane is perpendicular to (kind planar and half).', default="'x'"),
        'base': P(OBJECT, 'Drawing view the section is cut from.', required=True),
        'gap': P(LENGTH, 'Space between the base view and the section view.', default='20 mm'),
        'half': P(Enum(source='drawing.model_ext:HALVES'),
                  "kind half: which half of the section view (as seen) is cut open; the other half stays exterior.",
                  default="'right'"),
        'kind': P(Enum(source='drawing.model_ext:SECTION_KINDS'),
                  "'planar' one straight plane; 'offset' a cutting line that steps through several parallel planes; "
                  "'aligned' a cutting line with an angled leg rotated into the plane; 'half' one half of the part "
                  "cut and one half left whole (cut it from the view that shows the cut line).",
                  default="'planar'"),
        'name': P(NAME, 'Name of the created view.', default="'Section'"),
        'points': P(ListOf(Vector(LENGTH, 3), min_items=2),
                    'kind offset / aligned: the model points [x, y, z] the cutting line bends through, in the plane '
                    'of the base view.', default='required for offset and aligned'),
        'offset': P(LENGTH, 'Where the plane cuts along the axis (model coordinate).', default='middle of the model'),
        'side': P(Enum(source='drawing.bom:SECTION_SIDES'),
                  "'+' looks from the positive side of the axis, '-' from the negative side; the material between "
                  'the viewer and the plane is removed.',
                  default="'+'"),
    },
    'PARAM.BIND.DIRECT_EDIT': {
        'object': P(OBJECT,
                    'Direct-edit stack node whose property the parameter drives.',
                    required=True),
        'parameter': P(STRING, 'Registered parameter to bind.', required=True),
        'property': P(STRING,
                      "Property path on the direct-edit node to drive (e.g. its 'Distance').",
                      required=True),
        'replace': P(BOOLEAN, 'false (default): the parameter keeps its earlier targets and also drives this one; '
                     'true: drop its earlier targets so only this one is driven.', default='false'),
    },
    'PARAM.BIND.PROPERTY': {
        'object': P(OBJECT, 'Document object whose property the parameter drives.', required=True),
        'parameter': P(STRING, 'Registered parameter to bind.', required=True),
        'property': P(STRING,
                      "Property path on the object to drive, e.g. 'Length' or 'Placement.Base.y'; for a spline, polyline "
                      "or pole curve (CAD.CURVE.CREATE) one coordinate of one stored point, 'Points[2].z' "
                      "(0-based), so a loft or sweep section built from it is parametric ('Points[i]' also reaches a "
                      "polyline's own 'Nodes').",
                      required=True),
        'replace': P(BOOLEAN, 'false (default): the parameter keeps its earlier targets and also drives this one; '
                     'true: drop its earlier targets so only this one is driven.', default='false'),
    },
    'PARAM.BIND.SKETCH': {
        'constraint': P(STRING, 'Name of the named sketch constraint to drive.', required=True),
        'object': P(OBJECT, 'Sketch whose named constraint the parameter drives.', required=True),
        'parameter': P(STRING, 'Registered parameter to bind.', required=True),
        'replace': P(BOOLEAN, 'false (default): the parameter keeps its earlier targets and also drives this one; '
                     'true: drop its earlier targets so only this one is driven.', default='false'),
    },
    'PARAM.BIND.SPREADSHEET': {
        'alias': P(STRING, 'Spreadsheet cell alias to drive.', required=True),
        'object': P(OBJECT, 'Spreadsheet whose alias the parameter drives.', required=True),
        'parameter': P(STRING, 'Registered parameter to bind.', required=True),
        'replace': P(BOOLEAN, 'false (default): the parameter keeps its earlier targets and also drives this one; '
                     'true: drop its earlier targets so only this one is driven.', default='false'),
    },
    'PARAM.COMPARE': {
        'baseline': P(Mapping({'objects': MAPPING, 'regions': MAPPING, 'revision': STRING}, required=('objects',)),
                      'geometry_snapshot payload from an earlier PARAM.COMPARE to diff against; '
                      'absent returns a fresh snapshot.',
                      default='None (snapshot mode)'),
    },
    'PARAM.CONFIG.ACTIVATE': {
        'name': P(STRING, 'Configuration to make the model state.', required=True),
    },
    'PARAM.CONFIG.ADD': {
        'from_config': P(STRING, 'Existing configuration to duplicate.',
                         default='None (a snapshot of the current parameter values)'),
        'name': P(STRING, 'Name of the new configuration.', required=True),
        'properties': P(MAPPING, 'Per-configuration {part_number, description, material}.',
                        default='{} (none)'),
        'suppressed': P(ListOf(STRING), 'Feature names this configuration suppresses.',
                        default='[] (none; or the source configuration set when duplicating)'),
        'values': P(MAPPING, '{parameter: value} overriding the snapshot or the duplicated values.',
                    default='{} (no overrides)'),
    },
    'PARAM.CONFIG.DELETE': {
        'name': P(STRING, 'Configuration to forget; the active one is refused while others remain.',
                  required=True),
    },
    'PARAM.CONFIG.FROM_TABLE': {
        'table': P(STRING, 'Design table as CSV text (comma, semicolon or tab separated): header row, first '
                           'column the configuration name; other columns are parameters (unit in the header '
                           'or the cell), suppressed (; separated), part_number, description, material. '
                           'Existing names are updated, new names added; any bad row changes nothing.',
                   required=True),
    },
    'PARAM.CONFIG.UPDATE': {
        'name': P(STRING, 'Configuration to change.', required=True),
        'new_name': P(STRING, 'New name (rename).'),
        'properties': P(MAPPING, '{part_number, description, material} entries to change.'),
        'suppressed': P(ListOf(STRING), 'Replaces the feature names this configuration suppresses.'),
        'values': P(MAPPING, '{parameter: value} entries to change in this configuration only.'),
    },
    'PARAM.EDIT.BEGIN': {
        'label': P(STRING, 'Name of the undo step the edit becomes.',
                   default="'Drag <parameter names>'"),
        'parameters': P(ListOf(STRING, single_ok=True),
                        'Parameters the edit moves (export name, ID or display name); none may be driven by a '
                        'formula. Returns the token that PARAM.REGENERATE coalesce= and PARAM.EDIT.COMMIT / '
                        'CANCEL take.',
                        required=True),
    },
    'PARAM.EDIT.CANCEL': {
        'token': P(STRING, 'Token PARAM.EDIT.BEGIN returned; the values at BEGIN and the model come back, and no '
                           'undo step is left.', required=True),
    },
    'PARAM.EDIT.COMMIT': {
        'token': P(STRING, 'Token PARAM.EDIT.BEGIN returned; everything the edit did becomes one undo step.',
                   required=True),
    },
    'PARAM.REGENERATE': {
        'coalesce': P(STRING,
                      'Edit token from PARAM.EDIT.BEGIN: this regenerate is one tick of that edit and amends its one '
                      'undo step; only what the moved parameters drive is rebuilt, and a refused tick leaves the '
                      'model at the last good value.',
                      default='None (an undo step of its own)'),
        'values': P(MAPPING,
                    'Design point: {parameter export name / ID / display name: value}; each value '
                    "is converted by the parameter's dimension.",
                    default='{} (no values changed; bound objects still recomputed)'),
    },
    'PARAM.STUDY.RUN': {
        'configurations': P(ListOf(STRING, single_ok=True),
                            'Configurations to run every point in; each point is applied on top of that '
                            "configuration's values and suppression.",
                            default='None (the model as it stands)'),
        'density_g_per_mm3': P(Number(0, None, exclusive_min=True),
                               'Material density in grams per cubic millimetre; required by the mass measure.',
                               default='None'),
        'export_path': P(PATH, 'Write the table here: .csv (one row per point) or .json (the whole result).',
                         default='None (not written)'),
        'grid': P(MAPPING, '{parameter: [values] or {start, stop, count}}; the points are the cartesian '
                           'product, parameters in sorted order, the last varying fastest.',
                  default='None (give points instead)'),
        'max_points': P(Integer(1, 5000), 'Most design points (points x configurations) one run may hold.',
                        default='500'),
        'measures': P(ListOf(Enum(source='param.study:MEASURES'), single_ok=True),
                      'Measures recorded per point, summed over the measured objects.',
                      default="['volume', 'area']"),
        'objects': P(OBJECTS, 'Objects measured; default every top-level object that has a shape.',
                     default='None (all top-level shapes)'),
        'points': P(ListOf(MAPPING, min_items=1),
                    'Explicit design points [{parameter: value}, ...], run in the order given.',
                    default='None (give grid instead)'),
    },
    'PARAM.REGISTER': {
        'choices': P(ListOf(AnyOf(NUMBER, STRING, BOOLEAN)),  # BUG-265: typed (was Opaque)
                     'Allowed values for a discrete or categorical parameter.',
                     default='()'),
        'constraints': P(ListOf(STRING),
                         'Constraint expressions (formula grammar) every design point must '
                         'satisfy.',
                         default='()'),
        'default': P(_VALUE,
                     'Default value of the parameter; also the initial value when `value` is '
                     'absent.',
                     default='`value`, else 0'),
        'description': P(TEXT, 'Free-text description of the parameter.', default="''"),
        'dimension': P(Enum(source='param.handlers:_CONVERTERS'),
                       'Dimension that decides how Quantity values are converted (length->mm, '
                       'angle->deg, area->mm2, volume->mm3, scalar).',
                       default="inferred from the value's Quantity unit, else 'scalar'"),
        'formula': P(STRING,
                     'Expression that drives the value from other parameters, with unit literals (e.g. '
                     "'2*width + 10 mm'); dimensions are checked at definition. Non-empty makes the "
                     'parameter driven.',
                     default="'' (not driven)"),
        'group': P(TEXT,  # BUG-2734
                   'Part or category the parameter is filed under: shown in the Parameters dialog Group '
                   'column and returned as `group` by the parameter list (at most 80 characters).',
                   default="'' (no group)"),
        'impact': P(Mapping({'authoring_recompute': BOOLEAN, 'exact_geometry': BOOLEAN, 'semantic_membership': BOOLEAN, 'geometry_validation': BOOLEAN, 'publication': BOOLEAN, 'tessellation': BOOLEAN, 'mesh_generation': BOOLEAN, 'solver_setup': BOOLEAN, 'solver_execution': BOOLEAN, 'result_extraction': BOOLEAN, 'report_generation': BOOLEAN}, extra=False, classes=('ImpactDeclaration',)),
                    'What a change of this parameter invalidates (ImpactDeclaration flags).',
                    default='ImpactDeclaration.everything() (all flags True)'),
        'maximum': P(AnyOf(LENGTH, ANGLE, AREA, VOLUME, NUMBER),
                     "Upper bound of the value, in the parameter's dimension.",
                     default='None (unbounded)'),
        'may_change_topology': P(BOOLEAN,
                                 'Declares that changing this parameter may change topology '
                                 '(design points then need review).',
                                 default='False'),
        'may_invalidate_names': P(BOOLEAN,
                                  'Declares that changing this parameter may invalidate named '
                                  'regions.',
                                  default='False'),
        'minimum': P(AnyOf(LENGTH, ANGLE, AREA, VOLUME, NUMBER),
                     "Lower bound of the value, in the parameter's dimension.",
                     default='None (unbounded)'),
        'name': P(NAME,
                  'Display name of the new parameter; its export name is derived from it.',
                  required=True),
        'requires_remeshing': P(BOOLEAN,
                                'Declares that changing this parameter requires remeshing.',
                                default='True'),
        'type': P(Enum(source='param.registry:ParameterType'),
                  'Parameter value type.',
                  default="'continuous'"),
        'unit': P(NEW_NAME,
                  'Display unit recorded on the parameter.',
                  default="unit of a Quantity value/default, else ''"),
        'value': P(_VALUE, 'Initial value of the parameter.', default='`default`, else 0'),
    },
    'PARAM.REGISTER.BATCH': {
        'parameters': P(ListOf(MAPPING, min_items=1),
                        'Parameters to register in one command and one revision (BUG-2329): each entry is the '
                        'params of one PARAM.REGISTER ({name, value, dimension, formula, ...}), checked by the '
                        'same contract and registered in order; one refused entry registers none.',
                        required=True),
    },
    'PARAM.RENAME': {
        'new_name': P(NAME, 'New display name; the export name is derived from it and must be free.',
                      required=True),
        'parameter': P(STRING, 'Registered parameter to rename (export name, id or display name).',
                       required=True),
    },
    'PARAM.REPLACE': {
        'choices': P(ListOf(AnyOf(NUMBER, STRING, BOOLEAN)),  # BUG-265: typed (was Opaque)
                     'New allowed values for a discrete/categorical parameter.'),
        'constraints': P(ListOf(STRING), 'New constraint expressions.'),
        'default': P(_VALUE, "New default value, in the parameter's dimension."),
        'description': P(TEXT, 'New description.'),
        'dimension': P(Enum(source='param.dimensions:BY_NAME', case_insensitive=True),
                       'New dimension (BUG-602: fixes a legacy scalar that holds a length formula); '
                       'the unit follows the canonical unit of the new dimension.'),
        'formula': P(STRING, "New formula; '' frees a driven parameter."),
        'group': P(TEXT, "New group (BUG-2734); '' takes the parameter out of its group."),
        'maximum': P(AnyOf(LENGTH, ANGLE, AREA, VOLUME, NUMBER),
                     "New upper bound, converted by the parameter's dimension."),
        'minimum': P(AnyOf(LENGTH, ANGLE, AREA, VOLUME, NUMBER),
                     "New lower bound, converted by the parameter's dimension."),
        'parameter': P(STRING, 'Registered parameter whose definition is replaced.', required=True),
        'value': P(_VALUE, "New value, in the parameter's dimension."),
    },
    'PARAM.SET': {
        'parameter': P(STRING, 'Registered parameter to set.', required=True),
        'rebuild': P(BOOLEAN,
                     'Also write the value to what the parameter drives and recompute in the same '
                     'step (BUG-603); a rebuild that fails rolls the whole set back.',
                     default='False (the model follows at PARAM.REGENERATE)'),
        'value': P(_VALUE, 'New value for the parameter, in its own dimension.', required=True),
    },
    'PARAM.STUDY_CONTRACT': {
        'output_dir': P(PATH,
                        'Directory to write study-contract.json into; absent returns the contract '
                        'only in the artifact.',
                        default='None (no file written)'),
    },
    'PARAM.UNBIND': {
        'object': P(STRING, 'Name of the object the parameter stops driving; it need not exist any more. Absent: every '
                    'object.'),
        'parameter': P(STRING, 'Registered parameter that loses the binding (PLAN-038).', required=True),
        'target': P(STRING, 'Property path, constraint name or cell alias of the binding to remove. Absent: every one.'),
    },
    'PARAM.UNREGISTER': {
        'parameter': P(STRING, 'Registered parameter to remove.', required=True),
    },
    'PREP.ANALYZE': {
        'gap': P(LENGTH,
                 'Thin-gap threshold (mm after conversion) for the IB-06 GEOM.THIN_GAP check '
                 "between the target's solids.",
                 default='target_size when given, else a fraction (RELATIVE_GAP) of the combined bounding diagonal'),
        'interference': P(BOOLEAN,
                          'Run the IB-06 self-intersection / overlap / thin-gap checks between the'
                          " target's solids.",
                          default='True'),
        'min_draft': P(ANGLE,
                       'Minimum draft angle a face must reach to count as positive/negative in the'
                       ' draft surface-quality check.',
                       default='1 deg (surface_quality.DEFAULT_MIN_DRAFT_DEG)'),
        'min_feature': P(LENGTH,
                         'The smallest feature that matters (mm after conversion): short edges are '
                         'those under it and slivers those under its square, in place of the '
                         'size-relative thresholds.',
                         default='None (thresholds from target_size or the bounding diagonal)'),
        'pull_direction': P(Vector(NUMBER, 3),
                            'Pull (demolding) direction [x, y, z] the draft check measures face '
                            'angles against; unitless direction.'),
        'reference': P(OBJECT,
                       'Internal Name of the reference body the deviation surface-quality check '
                       'measures sampled distances to.'),
        'samples': P(Integer(1, 64),
                     'UV grid size per face side for the surface-quality samplers.',
                     default='8 (surface_quality.DEFAULT_SAMPLES)'),
        'surface_quality': P(ListOf(Enum(source='prep.surface_quality:KINDS', case_insensitive=True)),
                             'Which read-only surface-quality artifacts to produce in addition to '
                             'the diagnosis.',
                             default='None (no surface-quality artifacts)'),
        'target': P(OBJECT,
                    'Internal Name of the body to analyse (read-only); the result is a new object '
                    'and the source is hidden.',
                    required=True),
        'target_size': P(LENGTH,
                         'Intended mesh cell size (mm after conversion); thresholds (short edge, '
                         'sliver, gap) are scaled to it instead of the bounding diagonal.',
                         default='None (bounding-diagonal basis)'),
    },
    'PREP.CAP_OPENING': {
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'name': P(NAME,
                  'Name for the new result object created by PREP.CAP_OPENING.',
                  default="'Capped'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the repair runs at '
                       '(sewing/fix precision).',
                       default='policy budget: 0.01 mm (declared_tolerance/unbounded), 1e-7 mm (kernel_tolerance), 0 mm (structural_only)'),
    },
    'PREP.DEFEATURE.FILLET': {
        'faces': P(INDICES,
                   'Explicit 1-based indices of the blend faces to remove; full-turn cylinders '
                   '(bores/bosses) are refused.'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'max_radius': P(LENGTH,
                        'Remove whole blend chains whose every member radius is at most this; also'
                        ' the default deviation ceiling.'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.DEFEATURE.FILLET.',
                  default="'FilletRemoved'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the repair runs at '
                       '(sewing/fix precision).',
                       default='policy budget: 0.01 mm (declared_tolerance/unbounded), 1e-7 mm (kernel_tolerance), 0 mm (structural_only)'),
    },
    'PREP.DEFEATURE.HOLE': {
        'faces': P(INDICES,
                   'Explicit 1-based indices of the cylindrical hole faces to fill; when given, '
                   'max_diameter and keep_through are not used for selection.'),
        'hole_type': P(Enum(source='prep.handlers:HOLE_TYPES'),
                       'When auto-selecting holes, which kind: any, blind only (material beyond '
                       'one end) or through only; keep_through is the older spelling of blind.',
                       default="'any'"),
        'keep_through': P(BOOLEAN,
                          'When auto-selecting holes, leave through passages (bores that can carry'
                          ' flow) in place.',
                          default='False'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'max_diameter': P(LENGTH,
                          'Only auto-select full-turn internal cylindrical holes whose diameter is'
                          ' at most this; also sets the default deviation ceiling (diameter/2).',
                          default='None (every full-turn internal cylinder qualifies)'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.DEFEATURE.HOLE.',
                  default="'Defeatured'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'similar': P(BOOLEAN,
                     'With explicit faces: also remove every other hole of the same diameter and '
                     'kind (blind or through), i.e. the whole pattern of like holes.',
                     default='False'),
        'similar_by': P(Enum(source='prep.handlers:SIMILAR_BY'),
                        "With similar: 'size' takes every hole of the same diameter and kind; "
                        "'pattern' only the holes of each picked hole's bolt circle, row or grid "
                        "(BUG-1021).",
                        default="'size'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the repair runs at '
                       '(sewing/fix precision).',
                       default='policy budget: 0.01 mm (declared_tolerance/unbounded), 1e-7 mm (kernel_tolerance), 0 mm (structural_only)'),
    },
    'PREP.DEFEATURE.RULE': {
        'exclude_faces': P(INDICES,
                           'Candidate features that contain any of these 1-based faces are left '
                           'alone (the unticked rows of the candidate list).'),
        'feature_sense': P(Enum(source='prep.defeature_rules:SENSES', case_insensitive=True),
                           'Limit the round and chamfer rules to convex features (outside edges), concave '
                           'ones (inside corners), or any.',
                           default="'any'"),
        'hole_type': P(Enum(source='prep.handlers:HOLE_TYPES'),
                       'With the hole rule: which kind of hole matches (any, blind only, through only).',
                       default="'any'"),
        'keep_through': P(BOOLEAN,
                          'With max_hole_diameter, leave through passages out of the matched '
                          'holes.',
                          default='False'),
        'max_boss_diameter': P(LENGTH,
                               'Rule: match raised flat-topped cylindrical bosses with diameter at most this.'),
        'max_chamfer_width': P(LENGTH,
                               'Rule: match chamfer faces (planar bevels between two non-parallel planar '
                               'faces) no wider than this.'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'max_emboss_depth': P(LENGTH,
                              'Rule: match recessed flat-floored features (engraved text and logos, '
                              'shallow pockets) no deeper than this.'),
        'max_hole_diameter': P(LENGTH,
                               'Rule: match full-turn internal cylindrical holes with diameter at '
                               'most this.'),
        'max_protrusion_height': P(LENGTH,
                                   'Rule: match raised flat-topped features (pads, ribs, embossed logos) '
                                   'standing no higher than this above their base face.'),
        'max_round_radius': P(LENGTH,
                              'Rule: match whole blend chains (rounds and fillets) whose members are all '
                              'within this radius.'),
        'max_step_height': P(LENGTH,
                             'Rule: match planar step walls no taller than this between two parallel '
                             'same-facing faces.'),
        'min_aspect_ratio': P(NUMBER,
                              'Rule: match long thin faces whose length / width is at least this (and '
                              'whose width is under 1% of the model diagonal).'),
        'min_face_area': P(AnyOf(AREA, Number(quantity_only=True)),
                           'Rule: match faces whose area is below this area (a dimensionless '
                           'Quantity is read as mm^2).'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.DEFEATURE.RULE.',
                  default="'RuleDefeatured'"),
        'plan_only': P(BOOLEAN,
                       'Stop after the plan: the matched features and how many faces they would remove, '
                       'with nothing applied (the live count of the Defeature tool).',
                       default='False'),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'size': P(LENGTH,
                  'One size for every feature type: holes and bosses up to this diameter, rounds up '
                  'to half of it as a radius, chamfers, steps, protrusions and emboss up to this '
                  'width, height or depth. An explicit max_* rule overrides it.'),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the repair runs at '
                       '(sewing/fix precision).',
                       default='policy budget: 0.01 mm (declared_tolerance/unbounded), 1e-7 mm (kernel_tolerance), 0 mm (structural_only)'),
    },
    'PREP.FILL_HOLES': {
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'max_hole_size': P(LENGTH,
                           'Only fill holes whose boundary box diagonal is at most this (mm after '
                           'conversion); larger openings are listed and left open.',
                           default='None (every closed hole)'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.FILL_HOLES.',
                  default="'Filled'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the faces are sewn at '
                       'before the holes are found.',
                       default='0.01 mm'),
    },
    'PREP.FIX': {
        'exclude': P(_INSTANCES,
                     'Instances of Check findings to leave alone (Exclude): each {finding, element} as in '
                     "Check's diagnosis (element is a FaceN/EdgeN the finding lists; none = the whole "
                     'finding). An unknown instance is refused; a finding fixed on the whole body '
                     '(every one but GEOM.SLIVER_FACES) refuses a partial limit as UNSUPPORTED_OPERATION.',
                     default='None (nothing excluded)'),
        'findings': P(ListOf(STRING, min_items=1, single_ok=True),
                      'Finding ids from Check (for example GEOM.FREE_EDGES) to fix; a finding with no '
                      'automatic fix is refused. Absent: every fixable finding (Fix all).',
                      default='every fixable finding'),
        'instances': P(_INSTANCES,
                       'Fix only these instances of the findings they name (Fix this one), each '
                       '{finding, element} as for exclude; the findings they name are fixed when findings '
                       'is absent. Same refusals as exclude.',
                       default='None (every instance of each finding)'),
        'max_deviation': P(LENGTH,
                           'Ceiling (mm after conversion) on how far each fix stage may move geometry.',
                           default='10 x tolerance'),
        'min_feature': P(LENGTH,
                         'The smallest feature that matters (mm after conversion): Check reports, and '
                         'the small-feature stage removes, edges under it and faces under its square.',
                         default='None (size-relative thresholds)'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.FIX.',
                  default="'Fixed'"),
        'refuse_unchanged': P(BOOLEAN,
                              'True: a run in which every stage found nothing to do or was refused is refused '
                              '(nothing committed, the findings still open named) instead of committing an '
                              'unchanged revision.',
                              default='False'),
        'target': P(OBJECT,
                    'Internal Name of the body to fix; the result is a new object and the source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the heal and stitch stages run at.',
                       default='0.01 mm'),
    },
    'PREP.FIX_INEXACT_EDGES': {
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'name': P(NAME,
                  'Name for the new result object created by PREP.FIX_INEXACT_EDGES.',
                  default="'ExactEdges'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the repair runs at '
                       '(sewing/fix precision).',
                       default='policy budget: 0.01 mm (declared_tolerance/unbounded), 1e-7 mm (kernel_tolerance), 0 mm (structural_only)'),
    },
    'PREP.FIX_TOPOLOGY': {
        'anchor': P(Integer(1, None),
                    'mode gap: 1-based number of the solid that stays put (BUG-1022); the others snap '
                    'nearest-first onto the bodies already placed.',
                    default='None (the first solid stays; later ones snap onto earlier ones)'),
        'close_gaps': P(LENGTH,
                        'mode gap: the largest gap to close (mm after conversion); wider gaps are left '
                        'alone and listed.'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'mode': P(Enum(source='prep.repair_extra:MODES'),
                  'non_manifold: split a shell sharing an edge between more than two faces into '
                  'manifold pieces; self_intersection: solidify each lump of a shell that crosses '
                  'itself and fuse them; overlap: trim later solids against earlier ones; gap: snap '
                  'later solids onto earlier ones across gaps up to close_gaps.',
                  default="'non_manifold'"),
        'name': P(NAME,
                  'Name for the new result object created by PREP.FIX_TOPOLOGY.',
                  default="'Manifold' / 'Resolved' / 'OverlapTrimmed' / 'GapsClosed' by mode"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm).',
                       default='0.01 mm'),
    },
    'PREP.HEAL': {
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'name': P(NAME, 'Name for the new result object created by PREP.HEAL.', default="'Healed'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the repair runs at '
                       '(sewing/fix precision).',
                       default='policy budget: 0.01 mm (declared_tolerance/unbounded), 1e-7 mm (kernel_tolerance), 0 mm (structural_only)'),
    },
    'PREP.MERGE_FACES': {
        'angular_tolerance': P(ANGLE,
                               'Also merge faces whose surfaces differ by up to this angle (and by '
                               'up to `tolerance` in distance); 0 or absent merges only faces on '
                               'exactly one geometry. The deviation is measured against max_deviation.',
                               default='0 deg (exact same-domain faces only)'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) an angular merge may '
                           'move geometry by.',
                           default='tolerance'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.MERGE_FACES.',
                  default="'FacesMerged'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far a tolerant merge may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Distance (mm after conversion) within which near-coincident faces count as '
                       'one geometry; giving it selects the tolerant merge.',
                       default='absent (exact same-domain merge)'),
    },
    'PREP.MESH_TO_SOLID': {
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'max_hole_edges': P(INTEGER,
                            'Holes bounded by up to this many edges are filled before conversion; '
                            'larger openings stay open and cause a refusal.',
                            default='20 (MESH_HOLE_EDGES)'),
        'name': P(NAME,
                  'Name of the new solid Part::Feature.',
                  default="the mesh file stem, else 'MeshSolid'"),
        'path': P(PATH,
                  'Filesystem path of the triangle mesh (STL or any format Mesh.Mesh reads) to '
                  'repair and convert to a solid; must exist and be non-empty.',
                  required=True),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'refine': P(BOOLEAN,
                    'Merge coplanar triangles of the built solid (removeSplitter).',
                    default='True'),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the repair runs at '
                       '(sewing/fix precision).',
                       default='policy budget: 0.01 mm (declared_tolerance/unbounded), 1e-7 mm (kernel_tolerance), 0 mm (structural_only)'),
    },
    'PREP.WRAP.ENVELOPE': {
        'export_path': P(PATH,
                         'Also write the envelope as a binary STL here (the hand-off to PREP.MESH_TO_SOLID, '
                         'a separate step). Never written by a preview.',
                         default='no file'),
        'gap_close': P(LENGTH,
                       'Gaps between facets up to this size are bridged (never less than twice the '
                       'resolution); wider gaps stay open and separate components.',
                       default='0 mm (the 2 x resolution minimum applies)'),
        'max_deviation': P(LENGTH,
                           'Declared ceiling for the sampled Hausdorff deviation between envelope and input; '
                           'a wrap beyond it is refused.',
                           default='about 2.1 x resolution + gap_close / 2 (the closing bound)'),
        'memory_budget_mb': P(NUMBER,
                              'Memory budget in MB; a grid that would exceed it is refused with a '
                              'workable resolution suggested.',
                              default='1024'),
        'name': P(NAME,
                  'Name of the new tessellated envelope object.',
                  default="'Envelope'"),
        'overwrite': P(BOOLEAN, 'Replace an existing file at export_path.', default='False'),
        'passages': P(ListOf(Mapping({'name': STRING, 'point': Vector(LENGTH, 3), 'min': Vector(LENGTH, 3),
                                      'max': Vector(LENGTH, 3)}, extra=False)),
                      'Protected passages that must stay open to the exterior: each is a name plus a '
                      'point, or a min/max box. A passage that would close fails the wrap, naming it.',
                      default='none'),
        'representation': P(Enum(source='prep.wrap:REPRESENTATIONS', case_insensitive=True),
                            'auto makes a Part shell of triangular faces up to 6000 triangles and a Mesh '
                            'object above (sewing a shell is superlinear); shell or mesh forces one.',
                            default="'auto'"),
        'resolution': P(POSITIVE_LENGTH,
                        'Voxel size of the wrap (the feature size it resolves); channels narrower than '
                        'about 4 x resolution close.',
                        required=True),
        'targets': P(ListOf(OBJECT, min_items=1, single_ok=True),
                     'Internal Names of the bodies or meshes to wrap; the originals are kept (hidden).',
                     required=True),
    },
    'PREP.AUTO': {
        'fill_holes': P(BOOLEAN,
                        'Fill small holes (the preset decides when absent).',
                        default='the preset'),
        'max_deviation': P(LENGTH,
                           'Declared ceiling (mm after conversion) for any one defeature stage; '
                           'heal and sew are held to at most ten times the working tolerance.',
                           default='largest preset removal reach + the working tolerance'),
        'max_fillet_radius': P(LENGTH,
                               'Remove rounds up to this radius; 0 keeps every round.',
                               default='the preset (a fraction of the bounding diagonal)'),
        'max_hole_diameter': P(LENGTH,
                               'Fill holes up to this diameter.',
                               default='the preset (a fraction of the bounding diagonal)'),
        'min_face_area': P(AnyOf(AREA, Number(quantity_only=True)),
                           'Area below which faces are removed as slivers; a dimensionless '
                           'Quantity is read as mm^2.',
                           default='1e-4 x (bounding-box diagonal)^2, never below 1e-6 mm^2'),
        'name': P(NAME,
                  'Label for the prepared body; the original is kept, hidden.',
                  default="'Prepared'"),
        'preset': P(Enum(source='prep.presets:PRESETS'),
                    'CFD intent: external_aero, internal_flow or cht.',
                    default="'external_aero'"),
        'protect_faces': P(INDICES,
                           '1-based faces to add to the protected set of the body before the run; '
                           'the set persists on the result.'),
        'protect_label': P(NAME, 'Name for the faces given in protect_faces (one passage).'),
        'protect_regions': P(ListOf(REGION, single_ok=True),
                             'Semantic regions whose faces on the target join the protected set.'),
        'remove_rounds': P(BOOLEAN,
                           'Remove small rounds (the preset decides when absent).',
                           default='the preset'),
        'remove_small_faces': P(BOOLEAN,
                                'Remove sliver faces.',
                                default='True'),
        'target': P(OBJECT,
                    'Internal Name of the body to prepare; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance (mm after conversion) for heal and sew.',
                       default='0.01 mm'),
    },
    'PREP.PROTECT': {
        'action': P(Enum(source='prep.auto:ACTIONS'),
                    'add (default), remove, clear or list the protected set of the body.',
                    default="'add'"),
        'faces': P(INDICES,
                   '1-based face indices to add or remove.'),
        'label': P(NAME, 'Name for the faces added in this call (one passage); remove can select by it.'),
        'regions': P(ListOf(REGION, single_ok=True),
                     'Semantic regions whose faces on the target are added or removed.'),
        'target': P(OBJECT,
                    'Internal Name of the body whose protected set is changed.',
                    required=True),
    },
    'PREP.ORIENT_FIX': {
        'name': P(NAME,
                  'Name for the new result object created by PREP.ORIENT_FIX.',
                  default="'Oriented'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
    },
    'PREP.REMOVE_DUPLICATES': {
        'angular_tolerance': P(ANGLE,
                               'Also merge faces whose surfaces differ by up to this angle (and by '
                               'up to `tolerance` in distance) when no exact repeated part was found; '
                               '0 or absent merges only faces on exactly one geometry. The deviation is '
                               'measured against max_deviation.',
                               default='0 deg (exact same-domain faces only)'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) an angular merge may '
                           'move geometry by.',
                           default='tolerance'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.REMOVE_DUPLICATES.',
                  default="'DuplicatesRemoved'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far a tolerant merge may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Distance (mm after conversion) within which near-coincident faces count as '
                       'one geometry; giving it selects the tolerant merge.',
                       default='absent (exact same-domain merge)'),
    },
    'PREP.REMOVE_EXTRA_EDGES': {
        'angular_tolerance': P(ANGLE,
                               'Also merge faces whose surfaces differ by up to this angle (and by '
                               'up to `tolerance` in distance); 0 or absent merges only faces on '
                               'exactly one geometry. The deviation is measured against max_deviation.',
                               default='0 deg (exact same-domain faces only)'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) an angular merge may '
                           'move geometry by.',
                           default='tolerance'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.REMOVE_EXTRA_EDGES.',
                  default="'ExtraEdgesRemoved'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far a tolerant merge may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Distance (mm after conversion) within which near-coincident faces count as '
                       'one geometry; giving it selects the tolerant merge.',
                       default='absent (exact same-domain merge)'),
    },
    'PREP.REMOVE_SMALL': {
        'faces': P(INDICES,
                   '1-based faces of target the face pass may remove; the other small faces are left '
                   'alone (and a coplanar merge that would swallow one is not taken). The edge pass '
                   'is not limited.',
                   default='None (every face)'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'min_area': P(AnyOf(AREA, Number(quantity_only=True)),
                      'Area threshold below which faces are removed as slivers; a dimensionless '
                      'Quantity is read as mm^2.',
                      default='1e-4 x (bounding-box diagonal)^2, never below 1e-6 mm^2 (prep.handlers.default_small_area_mm2)'),
        'min_edge': P(LENGTH,
                      'Collapse edges shorter than this (mm after conversion) to a vertex; given '
                      'alone, faces are left untouched. The deviation ceiling defaults to this length.',
                      default='None (no edge pass)'),
        'min_feature': P(LENGTH,
                         'One number for both criteria: edges shorter than it are collapsed and faces '
                         'smaller than its square removed (min_edge / min_area override either half).',
                         default='None'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.REMOVE_SMALL.',
                  default="'Simplified'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the repair runs at '
                       '(sewing/fix precision).',
                       default='policy budget: 0.01 mm (declared_tolerance/unbounded), 1e-7 mm (kernel_tolerance), 0 mm (structural_only)'),
    },
    'PREP.SEW': {
        'close_gaps': P(LENGTH,
                        'Close gaps up to this width (mm after conversion): the stitching distance and '
                        'the declared ceiling on how far a face may move to close it (max_deviation '
                        'overrides the ceiling). Replaces tolerance for the one-field Stitch.',
                        default='None (tolerance / policy budget)'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) the result may move '
                           'geometry by; overrides the policy budget.',
                           default="None (the policy's own budget is the ceiling)"),
        'name': P(NAME, 'Name for the new result object created by PREP.SEW.', default="'Sewn'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far the operation may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'solid': P(BOOLEAN,
                   'Demand a closed solid: refuse instead of committing an open sewn shell.',
                   default='False'),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Working tolerance in length units (converted to mm) the repair runs at '
                       '(sewing/fix precision).',
                       default='policy budget: 0.01 mm (declared_tolerance/unbounded), 1e-7 mm (kernel_tolerance), 0 mm (structural_only)'),
    },
    'PREP.SHARE_TOPOLOGY': {
        'auto_tolerance': P(BOOLEAN,
                            'Estimate the tolerance from the gaps between the bodies (1.1 x the largest '
                            'joint gap up to 1e-3 of the model diagonal) instead of using tolerance.',
                            default='False'),
        'bodies': P(ListOf(OBJECT, min_items=2),
                    'Internal Names of two or more distinct solid bodies to imprint so touching '
                    'faces become shared, conformal interfaces.',
                    default='every visible solid body that touches another'),
        'name_interfaces': P(BOOLEAN,
                             'Create an interface_side surface region per side and an interface '
                             'pairing them for every touching pair.',
                             default='True'),
        'overlap_owner': P(Enum(source='cfd.solver_hints:OVERLAP_OWNERS', case_insensitive=True),
                           "Who keeps an overlap: 'refuse' (default) refuses it, 'first' keeps it in the "
                           "earlier listed body and cuts it from the other, 'last' the reverse.",
                           default="'refuse'"),
        'tolerance': P(LENGTH,
                       'Fuzzy value (mm after conversion) for the generalFuse and the touching '
                       'test.',
                       default='0 mm'),
    },
    'PREP.SIMPLIFY': {
        'angular_tolerance': P(ANGLE,
                               'Also merge faces whose surfaces differ by up to this angle (and by '
                               'up to `tolerance` in distance); 0 or absent merges only faces on '
                               'exactly one geometry. The deviation is measured against max_deviation.',
                               default='0 deg (exact same-domain faces only)'),
        'max_deviation': P(LENGTH,
                           'Declared maximum deviation (mm after conversion) an angular merge may '
                           'move geometry by.',
                           default='tolerance'),
        'name': P(NAME,
                  'Name for the new result object created by PREP.SIMPLIFY.',
                  default="'Simplified'"),
        'policy': P(Enum(source='prep.policy:RepairPolicy'),
                    'Repair policy that bounds how far a tolerant merge may move geometry (9.3).',
                    default="'declared_tolerance'"),
        'target': P(OBJECT,
                    'Internal Name of the body to repair; the result is a new object and the '
                    'source is hidden.',
                    required=True),
        'tolerance': P(LENGTH,
                       'Distance (mm after conversion) within which near-coincident faces count as '
                       'one geometry; giving it selects the tolerant merge.',
                       default='absent (exact same-domain merge)'),
    },
    'PUB.CFD_GEOMETRY': {
        'combined': P(BOOLEAN,
                      'Also write one combined STL holding every written region as its own solid.',
                      default='True'),
        'combined_name': P(STRING,
                           'File stem of the combined STL.',
                           default="'geometry' (openfoam_snappy) or 'combined' (per_patch)"),
        'deviation_mm': P(_DEVIATION_MM,
                          'Maximum chordal deviation of the tessellation (an upper bound; the '
                          'angular criterion may refine further).',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'format': P(Enum(source='publish.cfd_geometry:FORMATS'),
                    'STL encoding of every file written.',
                    default="the preset's ('ascii')"),
        'output_dir': P(PATH,
                        'Directory the set is written into (created if missing); the manifest '
                        'cfd_geometry.json goes in it.',
                        required=True),
        'preset': P(Enum(source='publish.cfd_geometry:PRESETS'),
                    'openfoam_snappy: constant/triSurface/<region>.stl in metres; per_patch: a flat '
                    'folder in millimetres.',
                    default="'openfoam_snappy'"),
        'regions': P(ListOf(STRING, single_ok=True),
                     'Export names of the regions to write; absent writes every published surface '
                     'region.',
                     default='all published surface regions'),
        'require_fluid_volume': P(BOOLEAN,
                                  'Require at least one published fluid volume for the set to '
                                  'pass the publication gates.',
                                  default='True'),
        'units': P(Enum(source='publish.cfd_geometry:UNITS'),
                   'Length unit of the written coordinates.',
                   default="the preset's ('m' or 'mm')"),
    },
    'PUB.IFC_EXPORT': {
        'assignments': P(Mapping(),
                         'Per object: {"Wall1": {"class": "IfcWall", "storey": "Level 1", "name": "...", '
                         '"psets": {"Pset_X": {"Prop": value}}, "classifications": [{"system": "...", '
                         '"reference": "...", "name": "..."}]}}. Class, storey and the other settings are '
                         'stored on the object and used again on the next export; an empty storey '
                         'takes the stored one away.',
                         default='none: every object is an IfcBuildingElementProxy unless it carries an '
                                 'IfcClass or stock IfcType property'),
        'building_name': P(STRING, 'Name of the IfcBuilding.', default="'Building'"),
        'crs_name': P(STRING,
                      'Name of the projected CRS written with an IfcMapConversion (no datum or '
                      'projection is defined).',
                      default="'FoamCAD:local'"),
        'deviation_mm': P(_DEVIATION_MM,
                          'Maximum chordal deviation of the tessellated bodies.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'objects': P(OBJECTS,
                     'Internal Names of the objects to export; absent writes every top-level shape.',
                     default='every top-level shape'),
        'offset_mode': P(Enum(source='publish.ifc_export:OFFSET_MODES'),
                         'Where a large-coordinate shift is carried: the IfcSite placement or an '
                         'IfcMapConversion. Ignored when no coordinate is large.',
                         default="'site_placement'"),
        'overwrite': P(BOOLEAN, 'Replace an existing file.', default='False'),
        'path': P(PATH, 'The .ifc file to write; <path>.report.json is written beside it.', required=True),
        'persist': P(BOOLEAN,
                     'Store GlobalIds and assignments on the objects so a re-export keeps them.',
                     default='True'),
        'project_name': P(STRING, 'Name of the IfcProject.', default='the document label'),
        'schema': P(Enum(source='publish.ifc_writer:SCHEMAS'),
                    'IFC4 or IFC4X3 (IFC4X3_ADD2).',
                    default="'IFC4'"),
        'site_name': P(STRING, 'Name of the IfcSite.', default="'Site'"),
        'site_offset': P(Vector(LENGTH, 3),
                         'Large-coordinate shift [x, y, z] subtracted from every placement.',
                         default='chosen per axis when a coordinate exceeds 1 km'),
        'storey_elevations': P(Mapping(),
                               'Storey name -> elevation (length), replacing the computed one.',
                               default="the lowest point of the storey's objects"),
        'storey_height': P(LENGTH, 'Storey height for storey_mode by_elevation.', default='3000 mm'),
        'storey_mode': P(Enum(source='publish.ifc_export:STOREY_MODES'),
                         'single: one storey; by_group: one per containing group/part; by_elevation: '
                         'one per storey_height band. A stored or assigned storey always wins.',
                         default="'single'"),
        'units': P(Enum(source='publish.ifc_writer:UNITS'), 'Length unit of the file.', default="'mm'"),
    },
    'PUB.IFC_CLASSIFY': {
        'apply': P(BOOLEAN,
                   'Store each proposed class on its object as IfcClass (the property PUB.IFC_EXPORT reads); '
                   'false only reports the proposals.',
                   default='True'),
        'objects': P(OBJECTS,
                     'Internal Names of the objects to classify; absent classifies every top-level shape.',
                     default='every top-level shape'),
        'overwrite': P(BOOLEAN,
                       'Propose a class again for objects that already carry IfcClass or a stock IfcType, '
                       'replacing it when apply is true.',
                       default='False'),
    },
    'PUB.IFC_IMPORT': {
        'group_by_storey': P(BOOLEAN,
                             'Put the imported solids of each IfcBuildingStorey in a document group named after it.',
                             default='True'),
        'path': P(PATH,
                  'The .ifc file to read; its elements become Part::Feature solids in the active document, '
                  'with IfcGlobalId, IfcClass, IfcStorey and IfcAttributes stored on them.',
                  required=True),
    },
    'PUB.EXPORT_FOR_SOLVER': {
        'combined': P(BOOLEAN, 'Also write one combined STL (as PUB.CFD_GEOMETRY).', default='True'),
        'combined_name': P(STRING, 'File stem of the combined STL.', default="the preset's"),
        'deviation_mm': P(_DEVIATION_MM, 'Maximum chordal deviation of the tessellation.',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'format': P(Enum(source='publish.cfd_geometry:FORMATS'), 'STL encoding.', default="the preset's"),
        'output_dir': P(PATH, 'Folder receiving the geometry set, the package sub-folder and the summary.',
                        required=True),
        'package': P(BOOLEAN, 'Also write the exact+tessellated+manifest package into foamcad_package/.',
                     default='True'),
        'preset': P(Enum(source='publish.cfd_geometry:PRESETS'),
                    'openfoam_snappy (constant/triSurface, metres) or per_patch (flat, millimetres).',
                    default="'openfoam_snappy'"),
        'project_id': P(STRING, 'Project identifier recorded in the package manifest.', default="'foamcad'"),
        'regions': P(ListOf(STRING, single_ok=True), 'Export names of the regions to write.',
                     default='all published surface regions'),
        'require_fluid_volume': P(BOOLEAN, 'Require a published fluid volume for the validation gates.',
                                  default='True'),
        'units': P(Enum(source='publish.cfd_geometry:UNITS'), 'Length unit of the STL files.',
                   default="the preset's"),
    },
    'PUB.GENERATE_EXACT': {
        'output_dir': P(PATH,
                        'Directory geometry.step is written into (created if missing).',
                        required=True),
        'require_fluid_volume': P(BOOLEAN,
                                  'Require at least one published fluid volume for the package to '
                                  'pass the publication gates.',
                                  default='True'),
    },
    'PUB.GENERATE_MANIFEST': {
        'output_dir': P(PATH,
                        'Directory manifest.json is written into (created if missing).',
                        required=True),
        'project_id': P(STRING, 'Project identifier recorded in manifest.json.', default="'foamcad'"),
        'require_fluid_volume': P(BOOLEAN,
                                  'Require at least one published fluid volume for the package to '
                                  'pass the publication gates.',
                                  default='True'),
    },
    'PUB.GENERATE_TESSELLATION': {
        'deviation_mm': P(_DEVIATION_MM,
                          'Maximum chordal deviation of the STL tessellation (an upper bound; the '
                          'angular criterion may refine further).',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(ANGLE,
                           'Dihedral angle above which edges are written to geometry_features.obj;'
                           ' absent writes no feature file.',
                           default='None (no feature-edge file)'),
        'output_dir': P(PATH,
                        'Directory geometry.stl (and optional extras) is written into (created if '
                        'missing).',
                        required=True),
        'per_patch_files': P(BOOLEAN,
                             'Also write one geometry_<patch>.stl per surface region.',
                             default='False'),
        'require_fluid_volume': P(BOOLEAN,
                                  'Require at least one published fluid volume for the package to '
                                  'pass the publication gates.',
                                  default='True'),
    },
    'PUB.PUBLISH_PACKAGE': {
        'deviation_mm': P(_DEVIATION_MM,
                          'Maximum chordal deviation of the STL tessellation (an upper bound; the '
                          'angular criterion may refine further).',
                          default='model bounding-box diagonal x 2e-5, clamped to [0.1, 10] mm'),
        'feature_angle': P(ANGLE,
                           'Dihedral angle above which edges are written to geometry_features.obj;'
                           ' absent writes no feature file.',
                           default='None (no feature-edge file)'),
        'output_dir': P(PATH,
                        'Package directory receiving geometry.step, geometry.stl, manifest.json '
                        'and package.json.',
                        required=True),
        'per_patch_files': P(BOOLEAN,
                             'Also write one geometry_<patch>.stl per surface region.',
                             default='False'),
        'project_id': P(STRING, 'Project identifier recorded in manifest.json.', default="'foamcad'"),
        'require_fluid_volume': P(BOOLEAN,
                                  'Require at least one published fluid volume for the package to '
                                  'pass the publication gates.',
                                  default='True'),
    },
    'PUB.VALIDATE_PACKAGE': {
        'require_fluid_volume': P(BOOLEAN,
                                  'Require at least one published fluid volume for the package to '
                                  'pass the publication gates.',
                                  default='True'),
    },
    'SEM.AUTO_GROUP': {
        'limit': P(COUNT, 'Maximum number of candidate groups returned.', default='20'),
        'target': P(OBJECT,
                    'Name of the document object whose unnamed faces are grouped into candidate '
                    'regions.',
                    default='None (no entities)'),
    },
    'SEM.BOUNDARY_GROUP.CREATE': {
        'lock_after_review': P(Refused('only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it'),
                               'Not accepted by SEM.BOUNDARY_GROUP.CREATE: only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it.'),
        'description': P(TEXT,
                         'Free-text description stored on the new published boundary group '
                         '(surface region).',
                         default="''"),
        'export_name': P(NAME,
                         'Downstream (mesh patch) identifier for the new published boundary group '
                         '(surface region); validated against the export-name profile and must be '
                         'unique in the model.',
                         default='normalized from name'),
        'intent': P(_INTENT_2,
                    'Publication intent of the new published boundary group (surface region) '
                    '(whether and how it is published downstream).',
                    default="'publish_as_surface'"),
        'members': P(_MEMBERS,
                     'Initial members of the new published boundary group (surface region): '
                     "'Object.FaceN' face references, or a bare object name for a whole-object "
                     '(volume) member.',
                     default='None (region created empty)'),
        'name': P(NAME,
                  'Display name of the new published boundary group (surface region); the export '
                  'name is derived from it unless export_name is given.',
                  required=True),
        'role': P(_ROLE,
                  'Engineering role of the new published boundary group (surface region).',
                  default="'wall'"),
    },
    'SEM.BULK_RENAME': {
        'find': P(STRING,
                  'Text (or regex for operation=find_replace with regex=True) to find in display '
                  'names.',
                  default='None (no find/replace)'),
        'group_by': P(Enum(source='semantic.bulk:_SUBJECT_FIELDS'),
                      'Subject field whose value restarts the numbering '
                      '(operation=number_sequentially).',
                      default='None (one sequence)'),
        'ignore_case': P(BOOLEAN,
                         'Case-insensitive matching of `find` (operation=find_replace only).',
                         default='False'),
        'operation': P(Enum(source='semantic.bulk:BULK_OPERATIONS'),
                       'Named §12.12 bulk operation to run; absent runs the legacy find/replace + '
                       'prefix/suffix path on display names.',
                       default='None (legacy find/replace then prefix/suffix)'),
        'overwrite': P(BOOLEAN,
                       'Replace names that already exist (operation=copy_imported_names or '
                       'generate_export_names).',
                       default='False for copy_imported_names, True for generate_export_names'),
        'pairs': P(ListOf(Mapping({'region_a': SEMANTIC_ID, 'region_b': SEMANTIC_ID, 'side_a': STRING, 'side_b': STRING}, required=('region_a', 'region_b', 'side_a', 'side_b'))),
                   'Interface pairs for operation=interface_pairs: the two region IDs and the side'
                   " names used in 'interface_{side_a}_to_{side_b}'."),
        'prefix': P(STRING,
                    'Text prepended to each display name (legacy path or operation=prefix_suffix).',
                    default="''"),
        'regex': P(BOOLEAN,
                   'Treat `find` as a regular expression (operation=find_replace only).',
                   default='False'),
        'regions': P(ListOf(SEMANTIC_ID),
                     'Stable IDs of the regions the bulk rename applies to.',
                     required=True),
        'replace': P(STRING, 'Replacement text for `find`.', default="''"),
        'start': P(INTEGER, 'First index for operation=number_sequentially.', default='1'),
        'step': P(INTEGER,
                  'Index increment for operation=number_sequentially; must be non-zero.',
                  default='1'),
        'suffix': P(STRING,
                    'Text appended to each display name (legacy path or operation=prefix_suffix).',
                    default="''"),
        'template': P(STRING,
                      'Name template ({name}, {role}, {component}, {index:02}, ...) for the '
                      'template-driven operations.',
                      default="per operation: number_sequentially/by_disconnected_component '{name}_{index:02}', from_component_and_role '{role}_{component}', from_volume_and_surface_role '{volume}_{surface_role}', generate_export_names None (normalized display name)"),
        'values': P(MAPPING,
                    'Per-region overrides of naming fields: {sem_id: {field: value}}; known '
                    'NamingSubject fields override, other keys become template extras.',
                    default='{} (no overrides)'),
    },
    'SEM.CELL_ZONE_INTENT.CREATE': {
        'lock_after_review': P(Refused('only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it'),
                               'Not accepted by SEM.CELL_ZONE_INTENT.CREATE: only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it.'),
        'description': P(TEXT,
                         'Free-text description stored on the new cell-zone mesh intent (volume '
                         'region).',
                         default="''"),
        'export_name': P(NAME,
                         'Downstream (mesh patch) identifier for the new cell-zone mesh intent '
                         '(volume region); validated against the export-name profile and must be '
                         'unique in the model.',
                         default='normalized from name'),
        'intent': P(_INTENT_2,
                    'Publication intent of the new cell-zone mesh intent (volume region) (whether '
                    'and how it is published downstream).',
                    default="'publish_as_mesh_intent'"),
        'members': P(_MEMBERS,
                     'Initial members of the new cell-zone mesh intent (volume region): '
                     "'Object.FaceN' face references, or a bare object name for a whole-object "
                     '(volume) member.',
                     default='None (region created empty)'),
        'name': P(NAME,
                  'Display name of the new cell-zone mesh intent (volume region); the export name '
                  'is derived from it unless export_name is given.',
                  required=True),
        'role': P(_ROLE,
                  'Engineering role of the new cell-zone mesh intent (volume region).',
                  default="'fluid_volume'"),
    },
    'SEM.DETECT_OVERLAP': {},
    'SEM.FACE_ZONE_INTENT.CREATE': {
        'lock_after_review': P(Refused('only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it'),
                               'Not accepted by SEM.FACE_ZONE_INTENT.CREATE: only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it.'),
        'description': P(TEXT,
                         'Free-text description stored on the new face-zone mesh intent (surface '
                         'region).',
                         default="''"),
        'export_name': P(NAME,
                         'Downstream (mesh patch) identifier for the new face-zone mesh intent '
                         '(surface region); validated against the export-name profile and must be '
                         'unique in the model.',
                         default='normalized from name'),
        'intent': P(_INTENT_2,
                    'Publication intent of the new face-zone mesh intent (surface region) (whether'
                    ' and how it is published downstream).',
                    default="'publish_as_mesh_intent'"),
        'members': P(_MEMBERS,
                     'Initial members of the new face-zone mesh intent (surface region): '
                     "'Object.FaceN' face references, or a bare object name for a whole-object "
                     '(volume) member.',
                     default='None (region created empty)'),
        'name': P(NAME,
                  'Display name of the new face-zone mesh intent (surface region); the export name'
                  ' is derived from it unless export_name is given.',
                  required=True),
        'role': P(_ROLE,
                  'Engineering role of the new face-zone mesh intent (surface region).',
                  default="'analysis_group'"),
    },
    'SEM.FIND_UNASSIGNED': {},
    'SEM.INTERFACE.CREATE': {
        'lock_after_review': P(Refused('only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it'),
                               'Not accepted by SEM.INTERFACE.CREATE: only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it.'),
        'description': P(TEXT,
                         'Free-text description stored on the new interface region.',
                         default="''"),
        'export_name': P(NAME,
                         'Downstream (mesh patch) identifier for the new interface region; '
                         'validated against the export-name profile and must be unique in the '
                         'model.',
                         default='normalized from name'),
        'intent': P(_INTENT_2,
                    'Publication intent of the new interface region (whether and how it is '
                    'published downstream).',
                    default="'publish_as_interface'"),
        'kind': P(STRING,
                  "Interface kind recorded on the pairing (e.g. 'interface', 'periodic', "
                  "'coupled').",
                  default="'interface'"),
        'members': P(_MEMBERS,
                     "Initial members of the new interface region: 'Object.FaceN' face references,"
                     ' or a bare object name for a whole-object (volume) member.',
                     default='None (region created empty)'),
        'name': P(NAME,
                  'Display name of the new interface region; the export name is derived from it '
                  'unless export_name is given.',
                  required=True),
        'role': P(_ROLE, 'Engineering role of the new interface region.', default="'interface_side'"),
        'side_a': P(SEMANTIC_ID,
                    'Stable ID of the region forming side A of the interface (surface or volume '
                    'region with members).',
                    required=True),
        'side_b': P(SEMANTIC_ID,
                    'Stable ID of the region forming side B of the interface.',
                    required=True),
    },
    'SEMANTIC.REFERENCES.CHECK': {
        'region': P(SEMANTIC_ID,
                    'Stable ID of one region to check; absent checks every region with face members.',
                    default='None (all regions)'),
    },
    'SEMANTIC.REFERENCES.REPAIR': {
        'auto_safe': P(BOOLEAN,
                       'Refresh members classified same or moved onto their current faces.',
                       default='True'),
        'dispositions': P(MAPPING,
                          "{region id: {'decision': accept|reject|keep_dangling, 'candidates': [face "
                          "keys from the check preview]}}; members of a region without a disposition "
                          'are left unchanged.',
                          default='{}'),
        'region': P(SEMANTIC_ID,
                    'Stable ID of one region to repair; absent repairs every region with face members.',
                    default='None (all regions)'),
    },
    'SEM.REMAP': {
        'after': P(MAPPING,
                   "New revision's geometry: {reference string ('Object.FaceN'): "
                   'GeometricSignature}.',
                   default="None (the document's current face signatures)"),
        'force': P(BOOLEAN,
                   'Not supported: any truthy value is refused; accepted only as false/absent.',
                   default='False'),
        'from_revision': P(SEMANTIC_ID,
                           'Stable ID of the earlier revision whose region memberships are '
                           'reconciled into the current one.',
                           required=True),
        'lineage': P(MAPPING,
                     'Operation lineage: {old reference: [new references]} used by the '
                     "reconciler's rungs 1-2.",
                     default='{}'),
        'rule_matches': P(MAPPING,
                          'Rule re-evaluation results: {sem_id: [after references]} used by rung '
                          '7.',
                          default='{}'),
    },
    'SEM.RENAME.DISPLAY': {
        'name': P(NAME, 'New display name; export name and ID are not changed.', required=True),
        'region': P(SEMANTIC_ID, 'Stable ID of the region to relabel.', required=True),
    },
    'SEM.RENAME.EXPORT': {
        'name': P(NAME,
                  'New export (downstream patch) name; must satisfy the export-name profile and be'
                  ' unique.',
                  required=True),
        'region': P(SEMANTIC_ID, 'Stable ID of the region whose export name changes.', required=True),
    },
    'SEM.REGION.DELETE': {
        'force': P(BOOLEAN,
                   'Delete a region an interface pairs, or whose faces record it as their parent volume; '
                   'an interface that loses a side is deleted with it, any other such reference is cleared. '
                   'A locked region is never deleted.',
                   default='False'),
        'regions': P(ListOf(SEMANTIC_ID, min_items=1, single_ok=True),
                     'Stable IDs of the regions to delete; their faces that no other region names become '
                     'unassigned.',
                     required=True),
    },
    'SEM.REGION.SET_COLOR': {
        'color': P(Vector(Number(0, 1), 3),
                   'Colour [r, g, b], each 0..1, the regions are drawn in (Color by Region, the Named Regions '
                   'list). Display only: not published, review state unchanged.',
                   default="None (each region's default palette colour)"),
        'regions': P(ListOf(SEMANTIC_ID, min_items=1, single_ok=True),
                     'Stable IDs of the regions to colour.',
                     required=True),
    },
    'SEM.REGIONS.EXPORT_CSV': {},
    'SEM.REGIONS.IMPORT_CSV': {
        'csv': P(STRING,
                 'CSV text with the header sem_id plus display_name and/or export_name; rows are matched by '
                 'stable id and a blank cell leaves that name alone. The whole file is refused if any row is '
                 'invalid.',
                 required=True),
    },
    'SEM.REVIEW.ACCEPT_ALL': {
        'note': P(TEXT_OPT, "Reviewer's note recorded in the review_accept_all artifact.", default="''"),
        'regions': P(ListOf(SEMANTIC_ID),
                     'Limit acceptance to these regions; absent accepts every region awaiting review that has '
                     'members.',
                     default='None (all awaiting review)'),
    },
    'SEM.REVIEW.LIST': {
        'state': P(Enum(source='semantic.region:ReviewState'),
                   'Review state to list; absent lists pending_review and invalidated regions.',
                   default='None (pending_review + invalidated)'),
    },
    'SEM.REVIEW.RESOLVE': {
        'decision': P(Enum(source='naming.handlers:REVIEW_DECISIONS', case_insensitive=True),
                      "Reviewer's decision on the region's mapping.",
                      required=True),
        'note': P(TEXT_OPT, "Reviewer's note recorded in the review_decision artifact.", default="''"),
        'region': P(SEMANTIC_ID, 'Stable ID of the region awaiting review.', required=True),
    },
    'SEM.RULE.EVALUATE': {
        'explain': P(BOOLEAN,
                     "Include a per-entity explanation of the rule's verdict.",
                     default='False'),
        'previous': P(ListOf(STRING),
                      'Earlier match (entity references) to diff the current match against.',
                      default='None (no diff)'),
        'rule': P(_RULE,
                  'Selection rule to preview: a SelectionRuleDefinition dict whose `predicate` is '
                  'a predicate tree, or the predicate tree itself '
                  '({"predicate": "surface_type", "surface_type": "cylinder"}).',
                  required=True),
        'target': P(OBJECT,
                    'Name of the document object whose faces the rule is evaluated over.',
                    default='None (rule evaluated over no entities)'),
    },
    'SEM.SELECT_ADJACENT': {
        'region': P(SEMANTIC_ID, 'Stable id of the seed region (its faces). Give this or seed_faces.',
                    default='None'),
        'rings': P(Integer(1, 20), 'How many rings of neighbours to take (1 = touching the seed).',
                   default='1'),
        'save_as': P(NAME, 'Also save the result as a named selection of this name.', default='None'),
        'seed_faces': P(ListOf(FACE_DOTTED, min_items=1, single_ok=True),
                        "Seed faces ('Object.FaceN'); the faces touching them are returned. Give this or region.",
                        default='None'),
    },
    'SEM.SELECTION.SAVE': {
        'description': P(TEXT, 'Free-text description of the saved selection.', default="''"),
        'members': P(ListOf(STRING),
                     "Entity references ('Object.FaceN') the selection holds.",
                     default='() (none)'),
        'name': P(NAME,
                  'Name of the saved selection; re-saving an existing name replaces it and keeps '
                  'its ID.',
                  required=True),
        'rule': P(_RULE,
                  'Rule the selection is recomputed from (rule-based or hybrid selection).',
                  default='None (static selection)'),
    },
    'SEM.SUGGEST_NAMES': {
        'flow_direction': P(Vector(NUMBER, 3),
                            'Flow direction vector (model axes) used to suggest inlet/outlet; '
                            'absent disables those suggestions.',
                            default='None'),
        'limit': P(COUNT, 'Maximum number of suggestions returned.', default='5'),
        'target': P(OBJECT,
                    'Name of the document object whose faces get name suggestions.',
                    default='None (no entities, empty suggestion list)'),
    },
    'SEM.SURFACE.ADD_MEMBER': {
        'members': P(_MEMBERS,
                     "Face references ('Object.FaceN') or whole-object names to add to the region.",
                     required=True),
        'region': P(SEMANTIC_ID, 'Stable ID of the existing region to extend.', required=True),
    },
    'SEM.SURFACE.CLASSIFY': {
        'region': P(SEMANTIC_ID, 'Stable ID of the surface region to reclassify.', required=True),
        'role': P(Enum(source='naming.handlers:SURFACE_ROLES'),
                  'New surface role for the region (inlet, outlet, wall, symmetry, ...); never '
                  'inferred from the name.',
                  required=True),
    },
    'SEM.SURFACE.CREATE': {
        'description': P(TEXT, 'Free-text description stored on the new surface region.', default="''"),
        'export_name': P(NAME,
                         'Downstream (mesh patch) identifier for the new surface region; validated'
                         ' against the export-name profile and must be unique in the model.',
                         default='normalized from name'),
        'intent': P(_INTENT_2,
                    'Publication intent of the new surface region (whether and how it is published'
                    ' downstream).',
                    default="'publish_as_surface'"),
        'lock_after_review': P(BOOLEAN,
                               'Lock the new region as a reviewed definition (its names and role cannot then change '
                               'until it is unlocked deliberately).',
                               default='False'),
        'members': P(_MEMBERS,
                     "Initial members of the new surface region: 'Object.FaceN' face references, "
                     'or a bare object name for a whole-object (volume) member.',
                     default='None (region created empty)'),
        'name': P(NAME,
                  'Display name of the new surface region; the export name is derived from it '
                  'unless export_name is given.',
                  required=True),
        'remainder_of': P(_SOURCES,
                          'Rule-based membership (BUG-2296): the region means every face of these objects that '
                          'no other region claims. Without members it takes those faces when it is created '
                          '(BUG-2326); given members are kept as given. After a parametric edit it is re-derived '
                          'from the rule and accepted without review when the number of faces it covers is '
                          'unchanged; an empty rule region is filled by the next edit.',
                          default='None (members stay a fixed face list)'),
        'role': P(_ROLE, 'Engineering role of the new surface region.', default="'wall'"),
    },
    'SEM.SURFACE.CREATE.BATCH': {
        'regions': P(ListOf(Mapping({'description': TEXT, 'export_name': NAME, 'members': _MEMBERS, 'name': NAME,
                                     'role': _ROLE},
                                    required=('name', 'members'), extra=False,
                                    text='the params of one SEM.SURFACE.CREATE (an object with keys name, '
                                         'members; role, export_name and description optional)'),
                            min_items=1),
                     'The surface regions to create, each as one SEM.SURFACE.CREATE (role defaults to wall, '
                     "export_name to one normalized from name, description to ''). All or nothing: an entry with no members, a "
                     'clashing export name or a face another entry claims refuses the batch.',
                     required=True),
    },
    'SEM.SURFACE.MERGE': {
        'into': P(SEMANTIC_ID, 'Stable ID of the region that absorbs the others.', required=True),
        'regions': P(AnyOf(SEMANTIC_ID, ListOf(SEMANTIC_ID)),
                     'Stable IDs of the regions to fold into `into`; they are deleted after '
                     'merging.',
                     required=True),
    },
    'SEM.SURFACE.REMOVE_MEMBER': {
        'members': P(_MEMBERS,
                     "Face references ('Object.FaceN') or whole-object names to remove from the region; each "
                     'must be a member, and at least one member must stay (delete the region instead).',
                     required=True),
        'region': P(SEMANTIC_ID, 'Stable ID of the region to shrink.', required=True),
    },
    'SEM.SURFACE.SPLIT': {
        'lock_after_review': P(Refused('only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it'),
                               'Not accepted by SEM.SURFACE.SPLIT: only SEM.SURFACE.CREATE and SEM.VOLUME.CREATE lock a region as they create it.'),
        'description': P(TEXT,
                         'Free-text description stored on the new new surface region that receives'
                         ' the split-out faces.',
                         default="''"),
        'export_name': P(NAME,
                         'Downstream (mesh patch) identifier for the new new surface region that '
                         'receives the split-out faces; validated against the export-name profile '
                         'and must be unique in the model.',
                         default='normalized from name'),
        'intent': P(_INTENT_2,
                    'Publication intent of the new new surface region that receives the split-out '
                    'faces (whether and how it is published downstream).',
                    default="source region's intent"),
        'members': P(AnyOf(DOTTED, ListOf(DOTTED)),
                     "Faces ('Object.FaceN') to move out of the source region into the new region;"
                     ' each must already belong to the source and not all of them may move.',
                     required=True),
        'name': P(NAME,
                  'Display name of the new new surface region that receives the split-out faces; '
                  'the export name is derived from it unless export_name is given.',
                  required=True),
        'region': P(SEMANTIC_ID, 'Stable ID of the existing surface region to split.', required=True),
        'role': P(_ROLE,
                  'Engineering role of the new new surface region that receives the split-out '
                  'faces.',
                  default="source region's role"),
    },
    'SEM.VALIDATE': {
        'require_fluid_volume': P(BOOLEAN,
                                  'Require at least one published fluid volume for the model to be'
                                  ' publishable.',
                                  default='True'),
        'stage': P(Enum(source='naming.handlers:VALIDATION_STAGES'),
                   "Gate set to run: 'publication' blocks on completeness gates, 'authoring' only "
                   'warns.',
                   default="'publication'"),
    },
    'SEM.VOLUME.CLASSIFY': {
        'region': P(SEMANTIC_ID, 'Stable ID of the volume region to reclassify.', required=True),
        'role': P(Enum(source='naming.handlers:VOLUME_ROLES'),
                  'New volume role for the region.',
                  required=True),
    },
    'SEM.VOLUME.CREATE': {
        'description': P(TEXT, 'Free-text description stored on the new volume region.', default="''"),
        'export_name': P(NAME,
                         'Downstream (mesh patch) identifier for the new volume region; validated '
                         'against the export-name profile and must be unique in the model.',
                         default='normalized from name'),
        'intent': P(_INTENT_2,
                    'Publication intent of the new volume region (whether and how it is published '
                    'downstream).',
                    default="'fluid_volume'"),
        'lock_after_review': P(BOOLEAN,
                               'Lock the new region as a reviewed definition (its names and role cannot then change '
                               'until it is unlocked deliberately).',
                               default='False'),
        'members': P(_MEMBERS,
                     "Initial members of the new volume region: 'Object.FaceN' face references, or"
                     ' a bare object name for a whole-object (volume) member.',
                     default='None (region created empty)'),
        'name': P(NAME,
                  'Display name of the new volume region; the export name is derived from it '
                  'unless export_name is given.',
                  required=True),
        'role': P(_ROLE, 'Engineering role of the new volume region.', default="'fluid_volume'"),
    },
    'SKETCH.EXPORT.DXF': {
        'construction': P(Enum(source='cad.dxf_export:CONSTRUCTION_MODES', case_insensitive=True),
                          "Construction geometry: 'layer' (layer CONSTRUCTION), 'skip' or 'include'.",
                          default="'layer'"),
        'curve_tolerance': P(LENGTH, 'Maximum deviation of a sampled curve from the true one (mm).',
                             default='0.01 mm'),
        'file': P(PATH, 'Output .dxf path.', required=True),
        'overwrite': P(BOOLEAN, 'Replace an existing file.', default='False'),
        'sketch': P(OBJECT, 'Sketcher::SketchObject to export.', required=True),
        'units': P(Enum(source='cad.dxf_export:UNITS', case_insensitive=True),
                   'Unit of the written coordinates; $INSUNITS is set to match.',
                   default="'mm'"),
        'version': P(Enum(source='cad.dxf_export:VERSIONS', case_insensitive=True),
                     "'R12' writes ellipses and splines as sampled polylines (widest compatibility); "
                     "'R2000' writes true ELLIPSE and SPLINE entities.",
                     default="'R12'"),
    },
    'SKETCH.IMPORT.DXF': {
        'anchor': P(Enum(source='cad.dxf_import:ANCHORS'),
                    "Which drawing point lands on origin: 'origin' (the DXF origin), 'center' (the "
                    "drawing's bounding-box centre) or 'min' (its lower-left corner).",
                    default="'origin'"),
        'extrude': P(BOOLEAN,
                     'Also extrude the closed regions in the same command (one undo step).',
                     default='False'),
        'extrude_direction': P(Enum(source='cad.dxf_import:EXTRUDE_DIRECTIONS'),
                               "Along the sketch normal ('normal'), against it ('reverse'), or "
                               "'auto': normal for add, into the material (reverse) for cut.",
                               default="'auto'"),
        'extrude_distance': P(LENGTH,
                              'Extrusion distance (mm); the total thickness when symmetric.',
                              default='required when extrude is true'),
        'extrude_name': P(NAME, 'Name of the created extrusion (or cut).',
                          default="'DXFExtrude' ('DXFCut' for a cut)"),
        'extrude_operation': P(Enum(source='cad.dxf_import:OPERATIONS'),
                               "'add' makes a new solid; 'cut' removes it from extrude_target.",
                               default="'add'"),
        'extrude_regions': P(ListOf(Integer(0, None), min_items=1),
                             'Closed regions to extrude, by index in the import report (largest '
                             'first); nested loops are holes of their region.',
                             default='all closed regions'),
        'extrude_symmetric': P(BOOLEAN,
                               'Extrude both sides of the sketch plane, extrude_distance in total.',
                               default='False'),
        'extrude_target': P(OBJECT,
                            'Solid a cut removes material from.',
                            default='the object the sketch face belongs to'),
        'file': P(PATH, 'DXF file to import (ASCII DXF R12-2018; DWG through a configured converter).',
                  required=True),
        'layers': P(ListOf(STRING, min_items=1),
                    'Layer names to import.', default='all layers'),
        'name': P(NAME, 'Name of the created sketch.', default="'DXFSketch'"),
        'offset': P(LENGTH, 'Stand-off in mm along the sketch normal.', default='0 mm'),
        'open_chains': P(Enum(source='cad.dxf_import:OPEN_CHAINS'),
                         "Open chains become 'construction' geometry (default; closed loops still "
                         "make regions) or stay 'model' geometry.",
                         default="'construction'"),
        'origin': P(Vector(LENGTH, 2),
                    'Position [x, y] in the sketch plane where the anchor point lands.',
                    default='[0, 0]'),
        'plane': P(_PLANE, 'Global datum plane for an unattached sketch.', default="'XY'"),
        'position': P(Vector(LENGTH, 3), 'Global origin [x, y, z] of an unattached sketch.',
                      default='None'),
        'scale': P(Number(1e-9, 1e9),
                   'Extra scale factor applied on top of the unit conversion.', default='1'),
        'support': P(OBJECT, 'Object (solid with a planar face, or a datum plane) the sketch attaches to.',
                     default='None (unattached plane sketch)'),
        'support_face': P(INDEX, '1-based planar face index on support.'),
        'support_ref': P(SUPPORT_REFERENCE, 'Full support descriptor for the attachment.', default='None'),
        'sync_regions': P(BOOLEAN,
                          'Refresh the derived region object (CAD.SKETCH.REGION.SYNC) after the import.',
                          default='True, or False when extrude is true'),
        'tolerance': P(LENGTH,
                       'Merge tolerance (mm): endpoints closer than this are joined, shorter '
                       'entities are dropped, gaps up to it are healed.',
                       default='0.01 mm'),
        'units': P(Enum(source='cad.dxf_import:UNIT_CHOICES', case_insensitive=True),
                   "Drawing units: 'auto' reads $INSUNITS and refuses a unitless file; or a name.",
                   default="'auto'"),
    },
}

from .param_spec_bim import BIM_SPEC  # noqa: E402 -- BUG-1001: the CAD.BIM.* operations
SPEC.update(BIM_SPEC)
from .param_spec_4d import DRAFT_DRAW_PLANE, DRAFT_LAYER_ROW, SPEC_4D  # noqa: E402 -- PLAN-024 4-D: BUG-2765 Draft, BUG-3008
SPEC.update(SPEC_4D)
from .param_spec_link import LINK_SPEC  # noqa: E402 -- PLAN-029 D3 (P29-171): link arrays
SPEC.update(LINK_SPEC)
SPEC['DRAFT.DRAW'].update(DRAFT_DRAW_PLANE)
SPEC['DRAFT.LAYER'].update(DRAFT_LAYER_ROW)  # PLAN-024 4-D FU: the Layer Manager row (T245)
from .param_spec_scene import SCENE_SPEC  # noqa: E402 -- PLAN-028: the CAD.SCENE.* operations
SPEC.update(SCENE_SPEC)

# BUG-2329: each PARAM.REGISTER.BATCH entry is typed key by key as one PARAM.REGISTER, before the handler.
SPEC['PARAM.REGISTER.BATCH']['parameters'] = P(
    ListOf(Mapping({key: p.type for key, p in SPEC['PARAM.REGISTER'].items()}, required=('name',),
                   extra=False, text='the params of one PARAM.REGISTER (an object with key name)'),
           min_items=1),
    SPEC['PARAM.REGISTER.BATCH']['parameters'].description, required=True)
from .param_spec_p29e import SPEC_P29E  # noqa: E402 -- PLAN-029 lane E
for _op, _keys in SPEC_P29E.items():
    SPEC[_op].update(_keys)

#: BUG-265: keys needed on one path only (value_types.Rule); params.check
#: enforces them and discovery publishes them as the input_schema's allOf.
RULES: dict[str, tuple[Rule, ...]] = {
    'DRAFT.DRAW': (
        RequiredWhen('kind', ('rectangle',), ('width', 'height')),
        RequiredWhen('kind', ('circle', 'polygon', 'ellipse'), ('radius',)),
        RequiredWhen('kind', ('ellipse',), ('radius2',)),
        RequiredWhen('kind', ('polygon',), ('sides',)),
        RequiredWhen('kind', ('text',), ('text',)),
        RequiredWhen('kind', ('shapestring',), ('text', 'height')),
    ),
    'DRAFT.MODIFY': (
        RequiredWhen('action', ('move', 'array_ortho'), ('delta',), default='move'),
        RequiredWhen('action', ('rotate',), ('angle',)),
        RequiredWhen('action', ('scale',), ('factor',)),
        RequiredWhen('action', ('offset',), ('distance',)),
        RequiredWhen('action', ('mirror',), ('mirror_line',)),
        RequiredWhen('action', ('array_polar',), ('count',)),
        RequiredWhen('action', ('fillet',), ('radius',)),
        RequiredWhen('action', ('stretch',), ('region', 'delta')),
        RequiredWhen('action', ('split',), ('at',)),
        RequiredWhen('action', ('array_path',), ('path',)),
        RequiredWhen('action', ('array_point',), ('point_object',)),
    ),
    'DRAFT.LAYER': (
        RequiredWhen('action', ('add',), ('layer', 'objects')),
        RequiredWhen('action', ('lock', 'unlock'), ('layer',)),
    ),
    'CAD.SKETCH.TEXT': (
        AnyRequired(('text', 'height'), 'edit'),
    ),
    'DRAWING.BALLOON': (
        AnyRequired('item', 'part'),
    ),
    'DRAWING.VIEW.BASE': (
        AnyRequired('source', 'assembly'),
    ),
    'CAD.ASSEMBLY.INSERT': (
        AnyRequired('source', 'sources'),
    ),
    'CAD.CURVE.PROJECT': (
        RequiredWhen('mode', ('direction', 'normal'), ('targets',), default='direction', case_insensitive=True),
        RequiredWhen('mode', ('curve',), ('target',), case_insensitive=True),
    ),
    'CAD.SKETCH3D.EDIT': (
        RequiredWhen('action', ('add', 'move_point', 'delete'), ('element',), case_insensitive=True),
        RequiredWhen('action', ('move_point',), ('point', 'to'), case_insensitive=True),
        RequiredWhen('action', ('constrain', 'unconstrain'), ('constraint',), case_insensitive=True),
    ),
    'CAD.BOOLEAN.FUSE': (
        AnyRequired('tool', 'tools'),
    ),
    'CAD.CHAMFER': (
        RequiredWhen('mode', ('distance_angle',), ('angle',), case_insensitive=True),
        OnlyWhen('angle', 'mode', ('distance_angle',), default='equal', case_insensitive=True),
    ),
    'CAD.FILLET': (
        AnyRequired('radius', 'width', 'rows', 'full_round', 'distances', 'hold_line', 'face_fillet'),
    ),
    'CAD.HOLE': (
        AnyRequired('diameter', 'size', 'thread', 'series'),
    ),
    'CAD.DRAFT': (
        RequiredWhen('draft_mode', ('neutral',), ('neutral_face',), default='neutral', case_insensitive=True),
    ),
    'CAD.PATTERN.DRIVEN': (
        RequiredWhen('driver', ('curve',), ('reference', 'count'), case_insensitive=True),
        RequiredWhen('driver', ('fill',), ('reference', 'spacing'), case_insensitive=True),
    ),
    'CAD.PATTERN.LINEAR': (
        AnyRequired('count', 'spacings', 'up_to'),
    ),
    'CAD.PATTERN.CIRCULAR': (
        AnyRequired('count', 'up_to'),
    ),
    'CAD.LOFT': (
        AnyRequired('sections', 'target'),
    ),
    'CAD.MEASURE': (
        AnyRequired('target', 'entities'),
    ),
    'CAD.SKETCH.CONSTRAINT.ADD': (
        RequiredWhen('constraint', ('coincident',), ('other_geometry',), case_insensitive=True),
        RequiredWhen('constraint', ('coincident',), ('point',), case_insensitive=True, unless=('pole', 'knot')),
        RequiredWhen('constraint', ('coincident',), ('other_point',), case_insensitive=True, unless=('other_pole', 'other_knot')),
        RequiredWhen('constraint', ('parallel', 'perpendicular', 'tangent', 'equal', 'collinear', 'concentric',
                                    'point_on_object', 'midpoint', 'symmetric'), ('other_geometry',), case_insensitive=True),
        RequiredWhen('constraint', ('point_on_object', 'midpoint', 'symmetric', 'lock'), ('point',), case_insensitive=True, unless=('pole', 'knot')),
        RequiredWhen('constraint', ('symmetric',), ('about_geometry',), case_insensitive=True),
        RequiredWhen('constraint', ('symmetric',), ('other_point',), case_insensitive=True, unless=('other_pole', 'other_knot')),
        RequiredWhen('constraint', ('distance', 'distance_x', 'distance_y', 'radius', 'diameter', 'angle', 'major_radius', 'minor_radius'), ('value',), case_insensitive=True),
        RequiredWhen('constraint', ('distance_x', 'distance_y'), ('point',), case_insensitive=True, unless=('pole', 'knot')),
    ),
    'CAD.SKETCH.FILLET': (
        AnyRequired('corners', ('edges', 'points')),
    ),
    'CAD.SURFACE.THICKEN': (
        OneRequired('thickness', 'offset1'),
        OnlyWith('side', 'thickness'),
        OnlyWith('offset2', 'offset1'),
        OnlyWith('reverse', 'offset1'),
        RequiredWhen('walls', ('direction',), ('wall_direction',), case_insensitive=True),
        OnlyWhen('wall_direction', 'walls', ('direction',), case_insensitive=True),
        SumAbove(('thickness', 'offset1', 'offset2'), 'tolerance', 0.01),
        RequiredWhen('result', ('add', 'cut'), ('target',), case_insensitive=True),
        OnlyWhen('target', 'result', ('add', 'cut'), case_insensitive=True),
    ),
    'CFD.POROUS_REGION': (
        RequiredWhen('zone', ('cylinder',), ('radius', 'height'), default='cylinder', unless='axis_from'),
        RequiredWhen('zone', ('box',), ('lengths',)),
    ),
    'CFD.ROTATING_REGION': (
        RequiredWhen('zone', ('cylinder',), ('radius', 'height'), default='cylinder', unless='axis_from'),
        RequiredWhen('zone', ('box',), ('lengths',)),
    ),
    'CFD.SUBTRACT_OBSTACLE': (
        OneRequired('obstacle', 'obstacles'),
    ),
    'DIRECT.COMBINE.MERGE': (
        AnyRequired('tool', 'tools'),
    ),
    'DIRECT.MOVE.BODY': (
        AnyRequired('base', 'target'),
    ),
    'DIRECT.MOVE.COMPONENT': (
        AnyRequired('base', 'target'),
    ),
    'DIRECT.MOVE.FACE': (
        AnyRequired('distance', 'rotation', 'feature'),
    ),
    'DIRECT.REPLACE_FACE.ANALYTIC': (
        AnyRequired('target', 'offset'),
    ),
    'PREP.ANALYZE': (
        RequiredWhen('surface_quality', ('deviation',), ('reference',), contains=True, case_insensitive=True),
        RequiredWhen('surface_quality', ('draft',), ('pull_direction',), contains=True, case_insensitive=True),
    ),
    'PREP.FIX_TOPOLOGY': (
        RequiredWhen('mode', ('gap',), ('close_gaps',)),
    ),
    'SEM.BULK_RENAME': (
        RequiredWhen('operation', ('find_replace',), ('find',)),
        RequiredWhen('operation', ('interface_pairs',), ('pairs',)),
        RequiredWhen('operation', ('apply_template',), ('template',)),
    ),
}

from .param_spec_bim import BIM_RULES  # noqa: E402 -- BUG-1052: rules of the mate-reference operations
RULES.update(BIM_RULES)
from .param_spec_4d import RULES_4D  # noqa: E402 -- PLAN-024 4-D
RULES.update(RULES_4D)
from .param_spec_link import LINK_RULES  # noqa: E402 -- PLAN-029 D3
RULES.update(LINK_RULES)
from .param_spec_fmh_a import SPEC_FMH_A  # noqa: E402 -- FoamMesh hand-off lane A
for _op, _keys in SPEC_FMH_A.items():
    SPEC.setdefault(_op, {}).update(_keys)
from .param_spec_fmh_b import SPEC_FMH_B  # noqa: E402 -- FoamMesh hand-off lane B
for _op, _keys in SPEC_FMH_B.items():
    SPEC.setdefault(_op, {}).update(_keys)
