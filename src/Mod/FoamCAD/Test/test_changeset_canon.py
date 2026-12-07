"""Plain-CPython unit tests for Test/changeset_canon.py (PLAN-019 P2-TEST)."""
import io
import os
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import changeset_canon as cc  # noqa: E402


def _zip(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for k, v in members.items():
            zf.writestr(k, v)
    return buf.getvalue()


class FakeBox:
    def __init__(self, d=1.0):
        self.DiagonalLength = d
        self.XMin = self.YMin = self.ZMin = 0.0
        self.XMax = self.YMax = self.ZMax = d


class FakeShape:
    def __init__(self, volume=1000.0, faces=6, null=False):
        self.Volume, self.Area, self.Length = volume, 600.0, 120.0
        self.ShapeType = "Solid"
        self.BoundBox = FakeBox(17.3)
        self.Faces = [self] * faces
        self.Edges = [self] * 12
        self.Vertexes = [0] * 8
        for n in ("Compounds", "CompSolids", "Solids", "Shells", "Wires"):
            setattr(self, n, [0])
        self._null = null
        self.Surface = object()
        self.Curve = object()

    def isNull(self):
        return self._null

    class _C:
        x = y = z = 5.0
    CenterOfMass = _C()


class FakeObj:
    def __init__(self, oid, name, props, state=(), status=""):
        self.ID, self.Name, self.TypeId = oid, name, "App::Fake"
        self.State, self._status = list(state), status
        self._props = props          # name -> (type, value, {member: bytes})
        self.PropertiesList = list(props)

    def getStatusString(self):
        return self._status

    def getTypeIdOfProperty(self, name):
        return self._props[name][0]

    def getPropertyStatus(self, name):
        return self._props[name][3] if len(self._props[name]) > 3 else []

    def dumpPropertyContent(self, name, Compression=0):
        return _zip(self._props[name][2])

    def __getattr__(self, name):
        if name.startswith("_") or name not in self.__dict__.get("_props", {}):
            raise AttributeError(name)
        return self._props[name][1]


class FakeDoc:
    def __init__(self, *objs):
        self.Objects = list(objs)


def scalar(v):
    return ("App::PropertyFloat", v, {"Persistence.xml": "<Float value='%s'/>" % v})


def shape_prop(shape, binary=b"BIN", mapping=b"map"):
    return ("Part::PropertyPartShape", shape,
            {"Persistence.xml": "<x/>", "O.Shape.bin": binary, "O.Shape.Map.txt": mapping})


def make(v=1.0, volume=1000.0, binary=b"BIN", mapping=b"map", order=(2, 1)):
    objs = {1: FakeObj(1, "A", {"Length": scalar(v), "Shape": shape_prop(FakeShape(volume), binary, mapping)}),
            2: FakeObj(2, "B", {"Width": scalar(2.0)})}
    return FakeDoc(*[objs[i] for i in order])


class CanonTests(unittest.TestCase):
    def test_equal_documents_equal_form_and_object_order_irrelevant(self):
        a, b = cc.canon(make(order=(1, 2))), cc.canon(make(order=(2, 1)))
        self.assertEqual(a, b)
        self.assertEqual([e["id"] for e in a["objects"]], [1, 2])
        self.assertEqual(cc.diff(a, b), [])
        self.assertEqual(cc.root_digest(a), cc.root_digest(b))

    def test_scalar_difference_reported_with_path(self):
        a, b = cc.canon(make(1.0)), cc.canon(make(1.5))
        self.assertNotEqual(a, b)
        d = cc.diff(a, b)
        self.assertEqual(len(d), 1)
        self.assertIn("object 1 (A).Length", d[0])
        self.assertNotEqual(cc.root_digest(a), cc.root_digest(b))

    def test_shape_binary_blob_is_not_part_of_the_content_digest(self):
        a, b = cc.canon(make(binary=b"AAAA")), cc.canon(make(binary=b"BBBB"))
        self.assertEqual(a, b)

    def test_shape_volume_and_element_map_matter(self):
        base = cc.canon(make())
        vol = cc.canon(make(volume=1000.0 * (1 + 1e-6)))
        self.assertIn("volume", cc.diff(base, vol)[0])
        mp = cc.canon(make(mapping=b"other"))
        self.assertIn("element-map/side files only", cc.diff(base, mp)[0])

    def test_volume_noise_below_quantum_is_equal(self):
        # 1e-12 relative is far below the 1e-9 lattice
        self.assertEqual(cc.canon(make()), cc.canon(make(volume=1000.0 * (1 + 1e-12))))

    def test_missing_and_extra_objects(self):
        a = cc.canon(make())
        b = cc.canon(FakeDoc(make().Objects[1]))
        d = cc.diff(a, b)
        self.assertIn("only in left", d[0])

    def test_state_flags_and_ignore_touched(self):
        plain = FakeDoc(FakeObj(1, "A", {"Length": scalar(1)}))
        touched = FakeDoc(FakeObj(1, "A", {"Length": scalar(1)}, state=["Touched"]))
        self.assertNotEqual(cc.canon(plain), cc.canon(touched, ignore_touched=False))
        self.assertEqual(cc.canon(plain), cc.canon(touched, ignore_touched=True))
        bad = FakeDoc(FakeObj(1, "A", {"Length": scalar(1)}, state=["Invalid"], status="boom"))
        self.assertTrue(any("invalid" in x or "error" in x for x in cc.diff(cc.canon(plain), cc.canon(bad), flags=True)))
        self.assertEqual(cc.diff(cc.canon(plain), cc.canon(bad)), [])      # default: a recompute outcome, not content

    def test_transient_properties_are_skipped(self):
        d = FakeDoc(FakeObj(1, "A", {"Length": scalar(1),
                                     "Tmp": ("App::PropertyFloat", 3, {"Persistence.xml": "x"}, ["Transient"])}))
        self.assertEqual(list(cc.canon(d)["objects"][0]["props"]), ["Length"])

    def test_null_shape_and_dump_error_do_not_raise(self):
        class Boom(FakeObj):
            def dumpPropertyContent(self, name, Compression=0):
                raise RuntimeError("no")
        o = Boom(1, "A", {"Shape": shape_prop(FakeShape(null=True)), "Length": scalar(1)})
        e = cc.canon(FakeDoc(o))["objects"][0]["props"]
        self.assertTrue(e["Shape"]["digest"].startswith("DUMPERR"))
        self.assertTrue(e["Length"]["digest"].startswith("DUMPERR"))
        n = cc.canon(FakeDoc(FakeObj(1, "A", {"Shape": shape_prop(FakeShape(null=True))})))
        self.assertTrue(n["objects"][0]["props"]["Shape"]["detail"]["sig"]["null"])


class MapNormalisationTests(unittest.TestCase):
    A = b"1 PostfixCount\nElementMap 1 1 2\nname1\nname2\n"
    B = b"0 PostfixCount\nElementMap 1 0 2\nname1\nname2\n"

    def test_header_numbers_are_blanked_names_kept(self):
        self.assertEqual(cc.normalise_map_text(self.A), cc.normalise_map_text(self.B))
        self.assertNotEqual(cc.normalise_map_text(self.A),
                            cc.normalise_map_text(self.B.replace(b"name2", b"nameX")))

    def test_canon_equal_but_strict_differs(self):
        a = make(mapping=self.A)
        b = make(mapping=self.B)
        ca, cb = cc.canon(a), cc.canon(b)
        self.assertEqual(cc.diff(ca, cb), [])
        self.assertEqual(cc.strict_only_differences(ca, cb), ["1.Shape"])
        self.assertEqual(cc.strict_only_differences(ca, ca), [])


class PayloadTests(unittest.TestCase):
    ZERO = bytes(8)
    NEG_ZERO = bytes(7) + b"\x80"

    def test_identical(self):
        c = cc.classify_payload_diff(b"abc" + self.ZERO, b"abc" + self.ZERO)
        self.assertTrue(c["identical"])
        self.assertEqual(cc.payloads_identical({"1.Shape": b"x"}, {"1.Shape": b"x"}), [])

    def test_zero_sign_difference_is_explained(self):
        a = b"\x01\x02" + b"\x00\x00\x00\x00\x00\x00\xf0\x3f" + self.ZERO + b"tail"
        b = b"\x01\x02" + b"\x00\x00\x00\x00\x00\x00\xf0\x3f" + self.NEG_ZERO + b"tail"
        c = cc.classify_payload_diff(a, b)
        self.assertEqual((c["differing"], c["zero_sign"], c["unexplained"]), (1, 1, []))
        r = cc.compare_payloads({"1.Shape": a}, {"1.Shape": b})
        self.assertEqual((r["zero_sign_bytes"], r["problems"]), (1, []))
        self.assertTrue(cc.payloads_identical({"1.Shape": a}, {"1.Shape": b}))   # strict one still objects

    def test_other_differences_are_unexplained(self):
        a = self.ZERO + b"x" + self.ZERO
        for b in (self.ZERO + b"y" + self.ZERO,                               # not a sign byte
                  b"\x01" + self.ZERO[1:] + b"x" + self.ZERO,                 # 00 -> 01 at the front
                  self.ZERO + b"x" + bytes([0, 0, 1, 0, 0, 0, 0, 0x80])):     # sign flip, non-zero mantissa
            self.assertTrue(cc.classify_payload_diff(a, b)["unexplained"])
        self.assertEqual(cc.classify_payload_diff(b"ab", b"abc")["unexplained"], ["length 2 != 3"])

    def test_one_ulp_double_is_explained(self):
        import struct
        x = 0.7071067811865475
        a = b"hd" + struct.pack("<d", x) + b"tl"
        b = b"hd" + struct.pack("<d", x + 1.2e-16) + b"tl"
        c = cc.classify_payload_diff(a, b)
        self.assertEqual((c["ulp"], c["unexplained"]), (1, []))
        far = b"hd" + struct.pack("<d", x * 1.001) + b"tl"
        self.assertTrue(cc.classify_payload_diff(a, far)["unexplained"])

    def test_missing_key(self):
        self.assertTrue(cc.compare_payloads({"1.Shape": b"x"}, {})["problems"])

    def test_quantise(self):
        self.assertEqual(cc.quantise(1.0, 1.0), 10 ** 9)
        self.assertEqual(cc.quantise(1.0 + 1e-12, 1.0), 10 ** 9)

    def test_shape_payloads_picks_only_bin_of_shape_properties(self):
        d = make()
        self.assertEqual(cc.shape_payloads(d), {"1.Shape": b"BIN"})


if __name__ == "__main__":
    unittest.main()
