# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-275: a handler's worded input refusal is INVALID_INPUT, a geometry failure stays uncoded."""
import unittest

from foamcad.facade import params


class GeometryError(RuntimeError):  # stands in for any handler family's error class
    pass


class TestRefusalCodes(unittest.TestCase):
    def code(self, op, message, exc_type=GeometryError):
        return params.classify_failure(op, {}, exc_type(message))[0]

    def test_worded_input_refusals_are_invalid_input(self):
        self.assertEqual(self.code("CAD.APPEARANCE.SET", "CAD.APPEARANCE.SET: give color, transparency or both"),
                         params.INVALID_INPUT)
        self.assertEqual(self.code("CAD.SURFACE.CONTINUITY",
                                   "CAD.SURFACE.CONTINUITY needs either edge, or first and second face references"),
                         params.INVALID_INPUT)
        self.assertEqual(self.code("CAD.PAD", "CAD.PAD: pass a sketch or a face to extrude"), params.INVALID_INPUT)

    def test_geometry_failures_are_not_recoded(self):
        self.assertEqual(self.code("CAD.FILLET", "CAD.FILLET: the kernel could not build the fillet"), "")
        self.assertEqual(self.code("CAD.SHELL", "CAD.SHELL: wall thickness leaves a self-intersecting solid"), "")

    def test_the_phrase_must_follow_the_operation_id(self):
        # a geometry failure that merely contains a trigger word later in the sentence stays uncoded
        self.assertEqual(self.code("CAD.FILLET", "CAD.FILLET: the radius needs more room than the edge has"), "")
        self.assertEqual(self.code("CAD.FILLET", "the boolean needs a bigger tolerance"), "")

    def test_value_refusals_anywhere_in_the_message_are_invalid_input(self):
        # BUG-230 residual: worded value checks the ET-22 run still saw as INVALID_GEOMETRY
        for op, message in (
                ("CAD.VISIBILITY.SET", "CAD.VISIBILITY.SET: visible and isolate must be true or false"),
                ("CAD.HOLE", "CAD.HOLE: diameter must be positive, got -5 mm"),
                ("CAD.ASSEMBLY.PLACE", "CAD.ASSEMBLY.PLACE: frame must be Local, World, or Reference"),
                ("SEM.SURFACE.CREATE", "SEM.SURFACE.CREATE: invalid export name 'A': 'A' is not lower_snake_case"),
                ("DOC.IMPORT.STEP", "DOC.IMPORT.STEP: no such file: Box"),
                ("CAD.SHELL", "CAD.SHELL: face 9 does not exist; Box has 6 faces (1-based)"),
                ("CFD.SUBTRACT_OBSTACLE", "CFD.SUBTRACT_OBSTACLE: the enclosure and the obstacle are the same "
                                          "object (Box); the result would be empty"),
                ("CAD.SKETCH", "unknown sketch plane 'QQ'; supported: XY, XZ, YZ"),
                ("CAD.HOLE", "CAD.HOLE: a standard hole needs face=; select the face to drill"),
                ("PREP.DEFEATURE.RULE", "PREP.DEFEATURE.RULE: no rules given. Pass max_hole_diameter and/or "
                                        "min_face_area."),
                ("CAD.FEATURE.SET", "Box has no property Length"),
                ("DATUM.CREATE", "datum kind 'x' is not supported; supported: plane, axis, point, lcs")):
            with self.subTest(message=message):
                self.assertEqual(self.code(op, message), params.INVALID_INPUT)

    def test_a_reference_to_nothing_is_missing_reference(self):
        self.assertEqual(self.code("SEM.SUGGEST_NAMES", "SEM.SUGGEST_NAMES: no object 'Zz' in this document"),
                         params.MISSING_REFERENCE)
        self.assertEqual(self.code("CAD.PAD", "Direction reference 'Zz' is not a shape in this document"),
                         params.MISSING_REFERENCE)

    def test_et22_leftovers_that_judge_the_callers_input_are_recoded(self):
        # BUG-230: of the 171 ET-22 rows left as INVALID_GEOMETRY, these judge a value or reference the
        # caller gave (a missing tool, a wrong face kind, a face that no longer exists), not the kernel.
        for op, message, want in (
                ("DIRECT.SPLIT.BODY", "DIRECT.SPLIT.BODY: Box holds 1 solid(s); without a tool there is "
                                      "nothing to separate.", params.INVALID_INPUT),
                ("DIRECT.SELECT.RULE", "DIRECT.SELECT.RULE: predicate mapping has no 'predicate' key: ['a']",
                 params.INVALID_INPUT),
                ("SEM.VALIDATE", "SEM.VALIDATE: stage must be 'authoring' or 'publication', got 'None'",
                 params.INVALID_INPUT),
                ("DIRECT.PULL.CYLINDRICAL", "DIRECT.PULL.CYLINDRICAL: Pull Radius works on cylindrical faces only, "
                                            "and Face1 is a flat face. Select the wall of a hole or boss.",
                 params.INVALID_INPUT),
                ("PREP.DEFEATURE.HOLE", "Face1 is a Plane, not a cylinder; only cylindrical holes can be filled "
                                        "by plugging. Use DIRECT.FILL.FACE_SET for other faces.",
                 params.INVALID_INPUT),
                ("CFD.BAFFLE_DEFINE", "CFD.BAFFLE_DEFINE: Box is a solid. A baffle is a zero-thickness surface "
                                      "the flow sees from both sides.", params.INVALID_INPUT),
                ("DIRECT.MOVE.FACE", "DIRECT.MOVE.FACE: Face999999 no longer exists: the shape has 6 faces, and "
                                     "this edit stores no signature to relink by. Recreate the edit.",
                 params.MISSING_REFERENCE),
                ("DIRECT.REPLACE_FACE.ANALYTIC", "DIRECT.REPLACE_FACE.ANALYTIC: Face999999 not found",
                 params.MISSING_REFERENCE),
                ("CAD.CURVE.ANALYZE", "Box has 12 edges; no edge [999999]", params.MISSING_REFERENCE),
                ("PARAM.REGENERATE", "PARAM.REGENERATE: the design point was rejected and no value was applied: "
                                     "no parameter 'a'; known: []", params.MISSING_REFERENCE)):
            with self.subTest(message=message):
                self.assertEqual(self.code(op, message), want)

    def test_empty_selections_are_invalid_input(self):
        # BUG-230 second audit: a rule or size filter that matches nothing is the caller's input
        for op, message in (("PREP.REMOVE_SMALL", "PREP.REMOVE_SMALL: no faces smaller than 1e-6 mm^2 in Box"),
                            ("PREP.DEFEATURE.FILLET", "PREP.DEFEATURE.FILLET: no fillet faces matched"),
                            ("PREP.DEFEATURE.RULE", "PREP.DEFEATURE.RULE: no features matched any rule; nothing to do"),
                            ("CAD.REVOLVE", "CAD.REVOLVE: Revolution failed to recompute (state: ['Touched']) -- "
                                            "Revolution: Solids are not Processed. The previous revision is")):
            with self.subTest(message=message):
                self.assertEqual(self.code(op, message), params.INVALID_INPUT)

    def test_kernel_and_state_failures_stay_uncoded(self):
        for op, message in (
                ("CAD.PAD", "CAD.PAD: Pad failed to recompute (state: ['Touched', 'Invalid']) -- Pad: Can't find "
                            "normal direction, because the shape is not on a plane."),
                ("DIRECT.IMPRINT", "DIRECT.IMPRINT: GeneralFuse failed"),
                ("PREP.CAP_OPENING", "PREP.CAP_OPENING: Box has no free edges, so it has no opening to cap"),
                ("DIRECT.SPLIT.BODY", "DIRECT.SPLIT.BODY: the tool did not divide Box (0 solid(s) result). The tool "
                                      "must pass through the body."),
                ("PUB.GENERATE_EXACT", "PUB.GENERATE_EXACT: 19 blocking finding(s); Contract E.4 refuses.")):
            with self.subTest(message=message):
                self.assertEqual(self.code(op, message), "")

    def test_an_explicit_code_still_wins(self):
        exc = GeometryError("CAD.PAD: give a sketch")
        exc.error_code = params.INVALID_GEOMETRY if hasattr(params, "INVALID_GEOMETRY") else "INVALID_GEOMETRY"
        self.assertEqual(params.classify_failure("CAD.PAD", {}, exc)[0], exc.error_code)


if __name__ == "__main__":
    unittest.main()
