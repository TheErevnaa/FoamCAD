# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2226 (R31 part B G1a-c), plain CPython: plate900's first frame after a show was one 52-64 ms render pass.

Lane H run 5 probes h19/h19n (ERE-3, R32 build) split it: the object's bounding box 16-18 ms, the face set 30-40 ms
with UseVBO on (renderArrays building its runs, about 12 ms, then drawing, plus a 12 ms vertex-buffer slice), 20-24 ms
with it off, and the edge set's first pass 19-20 ms. The buffer slice now waits for the next frame, once per node
change: that frame draws the vertex arrays, which it did anyway while the buffer was incomplete.

Probe h22 (R33) then timed the face set's bounding box after a change at 13.6 ms (2.1 M corner indices), the edge
set's at 1.9 ms. Part::DisplayMesh::computeFaceBounds runs the same loop with the mesh (off the GUI thread) and
fillNodes hands the result to SoBrepFaceSet::presetBBox, which computeBBox uses while neither the face set nor the
coordinate node has changed since.

Probe h25 (R33) touched each field on its own: the edge coordIndex alone costs the edge set 17-18 ms on the next
render (Coin's SoIndexedLineSet rebuilds its vertex-array index then), the face coordIndex or the coordinates cost
nothing there. So the first plain render after a coordIndex change draws the edges as Coin's own fallback does
(line strips, about 2 ms) and Coin builds its index on the next frame."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_bug4490_face_arrays import SRC, body, text  # noqa: E402

FACESET = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.cpp"
HEADER = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.h"
MESH = SRC / "Mod" / "Part" / "App" / "DisplayMesh.cpp"
MESH_H = SRC / "Mod" / "Part" / "App" / "DisplayMesh.h"
VIEW = SRC / "Mod" / "Part" / "Gui" / "ViewProviderExt.cpp"
EDGES = SRC / "Mod" / "Part" / "Gui" / "SoBrepEdgeSet.cpp"
EDGES_H = SRC / "Mod" / "Part" / "Gui" / "SoBrepEdgeSet.h"


def loop_of(code):
    """The corner loop's body (from the `if (idx < 0)` test to `++numpts;`), whitespace-free."""
    start = code.index("if (idx < 0)")
    end = code.index("++numpts;", start)
    return "".join(code[start:end].split())


def frames(changes, faces_arrays=True, arrays_take=True):
    """Model of the deferral: one face set drawn over frames; ``changes`` = frames where its node id changes. Returns
    per frame whether a buffer slice ran. renderArrays builds the runs (arrayKey = node id) when it can take the
    shape (``arrays_take``)."""
    node, array_key, deferred_for, out = 1, 0, 0, []
    for f in range(12):
        if f in changes:
            node += 1
        runs_due = faces_arrays and array_key != node
        defer = runs_due and deferred_for != node
        if defer:
            deferred_for = node
        out.append(not defer)
        if faces_arrays and arrays_take:
            array_key = node
    return out


class DeferralModel(unittest.TestCase):
    def test_one_frame_per_change(self):
        self.assertEqual(frames({0, 5}), [f not in (0, 5) for f in range(12)])

    def test_arrays_that_never_take_the_shape_skip_one_frame_only(self):
        # renderArrays may decline (material binding, a bound buffer...): its runs never get built, the buffer must
        # still be built, so the slice waits once per node id, not for ever
        self.assertEqual(frames({0}, arrays_take=False), [f != 0 for f in range(12)])

    def test_arrays_off_never_defers(self):
        self.assertEqual(frames({0, 3}, faces_arrays=False), [True] * 12)


class SourceRules(unittest.TestCase):
    def test_slice_waits_while_runs_are_due(self):
        self.assertIn("SbUniqueId vboDeferredFor = 0;", text(HEADER))
        src = text(FACESET)
        self.assertIn("const double remaining = deferSlice ? 0.0 : frame.budget - frame.spent;", src)
        code = body(src, "void SoBrepFaceSet::renderShape(")
        self.assertIn("faceArraysOn && !texture && vertexindices == this->coordIndex.getValues(0)", code)
        self.assertIn("arrayKey != this->getNodeId() || arrayVertexCount != vertexlist->getNum()", code)
        self.assertIn("PRIVATE(this)->deferSlice = runsDue && vboDeferredFor != this->getNodeId();", code)
        # set before the buffer's render call, which reads it
        self.assertLess(code.index("PRIVATE(this)->deferSlice ="), code.index("PRIVATE(this)->render("))

    def test_a_deferred_frame_asks_for_the_next(self):
        # with no slice the build is not done: the incomplete path posts the redraw that builds the next slice
        code = body(text(FACESET), "bool SoBrepFaceSet::VBO::render(")
        rest = code[code.index("deferSlice ? 0.0"):]
        self.assertIn("if (!done) {", rest)
        self.assertIn("widget->update();", rest[rest.index("if (!done) {"):])


class PresetBoundingBox(unittest.TestCase):
    def test_same_loop_as_compute_bbox(self):
        mesh = body(text(MESH), "void DisplayMesh::computeFaceBounds()")
        faces = body(text(FACESET), "void SoBrepFaceSet::computeBBox(")
        # the only difference: where the corner's three floats come from
        a = loop_of(mesh).replace("constfloat*v=coords.data()+3*static_cast<size_t>(idx);", "")
        b = loop_of(faces).replace("constfloat*v=points[idx].getValue();", "")
        self.assertEqual(a.replace("return;", "FALLBACK"), b.replace("inherited::computeBBox(action,box,center);return;", "FALLBACK"))
        self.assertIn("const float* v = coords.data() + 3 * static_cast<size_t>(idx);", mesh)
        self.assertIn("faceBoundsValid = true;", mesh)
        self.assertLess(mesh.index("faceBoundsValid = false;"), mesh.index("for (const int32_t idx : faceIndex)"))
        self.assertIn("bool faceBoundsValid = false;", text(MESH_H))

    def test_centre_made_as_coin_makes_it(self):
        faces = body(text(FACESET), "void SoBrepFaceSet::computeBBox(")
        preset = faces[faces.index("presetFor != 0"):faces.index("return;", faces.index("presetFor != 0"))]
        self.assertIn("center.setValue(presetSum[0], presetSum[1], presetSum[2]);", preset)
        self.assertIn("center /= float(presetCorners);", preset)
        # used only for the node ids it was made for (any later change of either node falls back to the loop)
        self.assertIn("presetFor == this->getNodeId() && coords->getNodeId() == presetCoordsFor", preset)
        self.assertIn("numcoords == presetNumCoords", preset)
        # after the vertexProperty / 2D-coordinates check, so those cases still go to Coin
        self.assertLess(faces.index("this->vertexProperty.getValue() || !coords->is3D()"), faces.index("presetFor != 0"))

    def test_fill_nodes_presets_after_the_last_field_change(self):
        fill = body(text(VIEW), "void fillNodes(")
        at = fill.index("faceset->presetBBox(mesh.faceBounds, mesh.faceSum, mesh.faceCorners, coords);")
        for change in ("setVectors(coords->point", "setInts(faceset->coordIndex", "setInts(faceset->partIndex",
                       "faceset->setMovingMesh(nullptr);"):
            self.assertLess(fill.index(change), at)
        self.assertIn("result->computeFaceBounds();", text(MESH))


def strips(index, numcoords):
    """The strips drawFreshStrips sends: one list of points per glBegin(GL_LINE_STRIP)."""
    out, k = [], 0
    while k < len(index):
        i = index[k]
        k += 1
        if i < 0:
            continue
        out.append([])
        if i >= numcoords:
            break
        while i >= 0:
            if i >= numcoords:
                break
            out[-1].append(i)
            i = index[k] if k < len(index) else -1
            k += 1
    return out


def coin_lines(index):
    """The segments Coin's vertex-array index holds: one per consecutive pair inside a -1-ended run."""
    out, run = [], []
    for i in list(index) + [-1]:
        if i < 0:
            out += list(zip(run, run[1:]))
            run = []
        else:
            run.append(i)
    return out


class FreshEdgeStrips(unittest.TestCase):
    def test_strips_draw_the_segments_coin_draws(self):
        index = [0, 1, 2, -1, 3, 4, -1, 5, 6, 7, 8, -1, 9, 10]
        drawn = [seg for strip in strips(index, 11) for seg in zip(strip, strip[1:])]
        self.assertEqual(drawn, coin_lines(index))

    def test_a_bad_first_index_stops_the_draw(self):
        self.assertEqual(strips([0, 1, -1, 9, 2, -1, 3, 4, -1], 5), [[0, 1], []])

    def test_only_the_first_plain_render_after_a_coordindex_change(self):
        cpp = text(EDGES)
        notify = body(cpp, "void SoBrepEdgeSet::notify(")
        self.assertIn("list->getLastField() == &this->coordIndex", notify)
        self.assertIn("indexFresh = true;", notify)
        self.assertIn("inherited::notify(list);", notify)
        self.assertIn("else if (!indexFresh || !drawFreshStrips(action)) {", body(cpp, "void SoBrepEdgeSet::GLRender("))
        draw = body(cpp, "bool SoBrepEdgeSet::drawFreshStrips(")
        # cleared on every path that lets Coin render, kept only when shouldGLRender says skip
        self.assertEqual(draw.count("indexFresh = false;"), 2)
        self.assertLess(draw.index("if (!this->shouldGLRender(action)) {"), draw.rindex("indexFresh = false;"))
        self.assertIn("bool indexFresh = false;", text(EDGES_H))

    def test_cases_coin_draws_otherwise_go_to_coin(self):
        draw = body(text(EDGES), "bool SoBrepEdgeSet::drawFreshStrips(")
        gate = draw[:draw.index("return false;")]
        for rule in ("this->vertexProperty.getValue()", "!element->is3D()",
                     "SoMaterialBindingElement::get(state) != SoMaterialBindingElement::OVERALL",
                     "SoDrawStyleElement::get(state) == SoDrawStyleElement::POINTS",
                     "SoLinePatternElement::get(state) != 0xffff",
                     "SoNormalElement::getInstance(state)->getNum() > 0", "lastTextureUnit >= 0"):
            self.assertIn(rule, gate)

    def test_coin_fallback_state(self):
        draw = body(text(EDGES), "bool SoBrepEdgeSet::drawFreshStrips(")
        order = ["SoMaterialBundle mb(action);", "SoLazyElement::setLightModel(state, SoLazyElement::BASE_COLOR);",
                 "mb.sendFirst();", "glNormal3f(0.0F, 0.0F, 1.0F);", "glBegin(GL_LINE_STRIP);", "state->pop();",
                 "SoGLCacheContextElement::incNumShapes(state);"]
        at = [draw.index(x) for x in order]
        self.assertEqual(at, sorted(at))


if __name__ == "__main__":
    unittest.main()
