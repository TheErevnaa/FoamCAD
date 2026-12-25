# SPDX-License-Identifier: LGPL-2.1-or-later
"""Display mesh blob (PLAN-019 P4): the byte format shared by Part.buildDisplayMesh (worker) and
Part.registerDisplayMesh (host), written by Part/App/DisplayMesh.cpp.

Plain CPython part (always runs): a reference reader/writer built from the layout comment in DisplayMesh.cpp, a
round trip, the rejection of malformed blobs, and a check that the constants in the C++ source still match this
reference (so a format change there fails here until both are updated).

Application part (runs only where `import Part` has buildDisplayMesh, i.e. under FoamCADCmd.exe; otherwise it is
skipped with that reason): real shapes through the real builder.
"""
import pathlib
import re
import struct
import unittest

HEADER_BYTES = 72
VERSION = 1
MAGIC = b"FDMB"
SOURCE = pathlib.Path(__file__).resolve().parents[2] / "Part" / "App" / "DisplayMesh.cpp"

try:  # only inside the application
    import FoamApp
    import Part
    HAVE_BUILDER = hasattr(Part, "buildDisplayMesh")
    SKIP_REASON = "Part.buildDisplayMesh is missing: build the Part target first"
except ImportError:
    FoamApp = Part = None
    HAVE_BUILDER = False
    SKIP_REASON = "not running inside FoamCADCmd (no Part module)"


def write_blob(mesh):
    """mesh: dict(coords, normals, faceIndex, partIndex, lineIndex, vertexStart, deflection, angularDeg)."""
    counts = [len(mesh[k]) for k in ("coords", "normals", "faceIndex", "partIndex", "lineIndex")]
    head = struct.pack("<4sIiIddQQQQQ", MAGIC, VERSION, mesh["vertexStart"], 0, mesh["deflection"],
                       mesh["angularDeg"], *counts)
    assert len(head) == HEADER_BYTES
    body = struct.pack("<%df" % counts[0], *mesh["coords"]) + struct.pack("<%df" % counts[1], *mesh["normals"])
    body += struct.pack("<%di" % counts[2], *mesh["faceIndex"]) + struct.pack("<%di" % counts[3], *mesh["partIndex"])
    body += struct.pack("<%di" % counts[4], *mesh["lineIndex"])
    return head + body


def read_blob(data):
    if len(data) < HEADER_BYTES or data[:4] != MAGIC:
        raise ValueError("not a display mesh blob")
    _, version, vertex_start, _flags, deflection, angular, *counts = struct.unpack("<4sIiIddQQQQQ", data[:HEADER_BYTES])
    if version != VERSION:
        raise ValueError("version")
    n_coords, n_normals, n_face, n_part, n_line = counts
    if (sum(counts) * 4 + HEADER_BYTES != len(data) or n_coords % 3 or n_normals % 3 or n_face % 4):
        raise ValueError("sizes")
    at = HEADER_BYTES
    out = {"vertexStart": vertex_start, "deflection": deflection, "angularDeg": angular}
    for key, count, code in (("coords", n_coords, "f"), ("normals", n_normals, "f"), ("faceIndex", n_face, "i"),
                             ("partIndex", n_part, "i"), ("lineIndex", n_line, "i")):
        out[key] = list(struct.unpack_from("<%d%s" % (count, code), data, at))
        at += count * 4
    return out


TRIANGLE = {"coords": [0, 0, 0, 1, 0, 0, 0, 1, 0, 0.5, 0.5, 0.5], "normals": [0, 0, 1, 0, 0, 1, 0, 0, 1],
            "faceIndex": [0, 1, 2, -1], "partIndex": [1], "lineIndex": [0, 1, 2, 0, -1], "vertexStart": 3,
            "deflection": 0.25, "angularDeg": 28.5}


class BlobFormat(unittest.TestCase):
    def test_round_trip(self):
        blob = write_blob(TRIANGLE)
        self.assertEqual(len(blob), HEADER_BYTES + 4 * (12 + 9 + 4 + 1 + 5))
        back = read_blob(blob)
        self.assertEqual(back["vertexStart"], 3)
        self.assertEqual(back["deflection"], 0.25)
        for key in ("coords", "normals", "faceIndex", "partIndex", "lineIndex"):
            self.assertEqual(back[key], TRIANGLE[key], key)

    def test_empty_mesh(self):
        empty = {"coords": [], "normals": [], "faceIndex": [], "partIndex": [], "lineIndex": [], "vertexStart": 0,
                 "deflection": 0.0, "angularDeg": 28.5}
        blob = write_blob(empty)
        self.assertEqual(len(blob), HEADER_BYTES)
        self.assertEqual(read_blob(blob)["coords"], [])

    def test_malformed_blobs_are_rejected(self):
        blob = write_blob(TRIANGLE)
        for bad, why in ((blob[:HEADER_BYTES - 1], "short"), (b"XXXX" + blob[4:], "magic"),
                         (blob[:4] + struct.pack("<I", 2) + blob[8:], "version"), (blob[:-4], "truncated"),
                         (blob + b"\0\0\0\0", "trailing bytes")):
            with self.assertRaises(ValueError, msg=why):
                read_blob(bad)

    def test_constants_match_the_cpp_source(self):
        if not SOURCE.exists():
            self.skipTest("Part/App/DisplayMesh.cpp not found at %s" % SOURCE)
        text = SOURCE.read_text(encoding="utf-8")
        self.assertEqual(int(re.search(r"kBlobHeaderBytes\s*=\s*(\d+);", text).group(1)), HEADER_BYTES)
        self.assertEqual(int(re.search(r"kBlobVersion\s*=\s*(\d+);", text).group(1)), VERSION)
        self.assertEqual(re.search(r'kBlobMagic\[5\]\s*=\s*"(\w+)";', text).group(1).encode(), MAGIC)


@unittest.skipUnless(HAVE_BUILDER, SKIP_REASON)
class BuilderOnRealShapes(unittest.TestCase):
    def check_consistent(self, shape, mesh):
        faces = len(shape.Faces)
        self.assertEqual(len(mesh["partIndex"]), faces)
        triangles = len(mesh["faceIndex"]) // 4
        self.assertEqual(sum(mesh["partIndex"]), triangles)
        nodes = len(mesh["coords"]) // 3
        self.assertGreater(triangles, 0)
        self.assertTrue(all(i == -1 or 0 <= i < nodes for i in mesh["faceIndex"]))
        self.assertTrue(all(mesh["faceIndex"][k] == -1 for k in range(3, len(mesh["faceIndex"]), 4)))
        self.assertTrue(all(i == -1 or 0 <= i < nodes for i in mesh["lineIndex"]))
        # vertices come last in coords
        self.assertEqual(nodes - mesh["vertexStart"], len(shape.Vertexes))
        for k in range(0, len(mesh["normals"]), 3):
            length = sum(c * c for c in mesh["normals"][k:k + 3]) ** 0.5
            self.assertTrue(abs(length - 1.0) < 1e-4 or length == 0.0, "normal %d has length %g" % (k // 3, length))

    def test_box(self):
        box = Part.makeBox(10, 20, 30)
        mesh = read_blob(Part.buildDisplayMesh(box))
        self.check_consistent(box, mesh)
        self.assertEqual(mesh["partIndex"], [2] * 6)

    def test_plate_with_holes(self):
        base = Part.makeBox(100, 100, 10)
        holes = [Part.makeCylinder(3, 30, FoamApp.Vector(15 + 20 * i, 15 + 20 * j, -10)) for i in range(4) for j in range(4)]
        plate = base.cut(Part.makeCompound(holes))
        mesh = read_blob(Part.buildDisplayMesh(plate))
        self.check_consistent(plate, mesh)
        self.assertEqual(len(plate.Faces), 22)  # 6 box faces + 16 hole walls

    def test_copy_equals_in_place_and_is_repeatable(self):
        base = Part.makeBox(50, 50, 10)
        plate = base.cut(Part.makeCylinder(8, 30, FoamApp.Vector(25, 25, -10)))
        in_place = Part.buildDisplayMesh(plate.copy())
        self.assertEqual(Part.buildDisplayMesh(plate.copy()), in_place, "two builds of equal shapes differ")
        self.assertEqual(Part.buildDisplayMesh(plate, copy=True), in_place, "a build on a copy differs")

    def test_parameters_change_the_mesh(self):
        # The preferences cap both values (BUG-2268: 5 degrees and 2 mm unless set), so a coarse mesh needs them off.
        prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part")
        for name in ("MeshAngularDeflectionMax", "MeshDeviationMaxAbsolute"):
            if name in (prefs.GetFloats() or ()):
                self.addCleanup(prefs.SetFloat, name, prefs.GetFloat(name))
            else:
                self.addCleanup(prefs.RemFloat, name)
            prefs.SetFloat(name, 0.0)
        sphere = Part.makeSphere(10)
        coarse = read_blob(Part.buildDisplayMesh(sphere.copy(), deviation=5.0, angular=60.0))
        fine = read_blob(Part.buildDisplayMesh(sphere.copy(), deviation=0.1, angular=10.0))
        self.assertGreater(len(fine["faceIndex"]), len(coarse["faceIndex"]))
        prefs.SetFloat("MeshAngularDeflectionMax", 10.0)
        capped = read_blob(Part.buildDisplayMesh(sphere.copy(), deviation=5.0, angular=60.0))
        self.assertGreater(len(capped["faceIndex"]), len(coarse["faceIndex"]), "the cap of the preference is not used")

    def test_register_and_cache_stats(self):
        box = Part.makeBox(1, 2, 3)
        before = Part.displayMeshCacheStats()
        blob = Part.buildDisplayMesh(box)
        self.assertTrue(Part.registerDisplayMesh(box, blob))
        after = Part.displayMeshCacheStats()
        self.assertEqual(after["entries"], before["entries"] + 1)
        self.assertGreater(after["bytes"], before["bytes"])
        with self.assertRaises(Exception):
            Part.registerDisplayMesh(box, blob[:-4])

    def test_empty_shape(self):
        mesh = read_blob(Part.buildDisplayMesh(Part.Shape()))
        self.assertEqual(mesh["coords"], [])
        self.assertEqual(mesh["partIndex"], [])


if __name__ == "__main__":
    unittest.main()
