# SPDX-License-Identifier: LGPL-2.1-or-later
"""The encrypted .foamcad container (FoamMesh hand-off F10), plain CPython.

Old "PK" files still open; a wrong, damaged or changed file is refused whole with a clear message; the C++ key
table (src/App/FoamCadContentKeys.h, the one C++ copy) equals the Python one. No key value is printed by these tests.
"""

import io
import os
import re
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.dirname(HERE)
sys.path.insert(0, MOD)

from foamcad.publish import foammesh_container as fc  # noqa: E402
from foamcad.publish import foammesh_content_keys as keys  # noqa: E402

DOCUMENT_CPP = os.path.join(MOD, "..", "..", "App", "Document.cpp")
KEYS_H = os.path.join(MOD, "..", "..", "App", "FoamCadContentKeys.h")
SRC = os.path.normpath(os.path.join(MOD, "..", ".."))


def _zip(entries) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _aes_available() -> bool:
    try:
        fc.seal(b"PK", flags=0)
        return True
    except fc.FoamCadFileError:
        return False


AES = _aes_available()


class KeyTable(unittest.TestCase):
    def test_python_key_is_256_bit(self):
        table = keys.content_keys()
        self.assertIn(keys.write_key_id(), table)
        for value in table.values():
            self.assertEqual(len(value), 32)

    def test_cpp_table_equals_python_table(self):
        with open(KEYS_H, encoding="utf-8") as handle:
            block = handle.read()
        with open(DOCUMENT_CPP, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("FoamCadContentKeys::keyBase64(keyId)", text, "Document.cpp reads the shared table")
        cpp = {int(k): v for k, v in re.findall(r'case\s+(\d+)u?\s*:\s*return\s+"([A-Za-z0-9+/=]+)"', block)}
        python = keys.CONTENT_KEYS["foamcad"]
        self.assertEqual(sorted(cpp), sorted(python), "key ids differ between FoamCadContentKeys.h and the Python table")
        same = all(cpp[k] == python[k] for k in python)
        self.assertTrue(same, "a key differs between FoamCadContentKeys.h and foammesh_content_keys.py")
        m = re.search(r"writeKeyId\s*=\s*(\d+)", text)
        self.assertIsNotNone(m)
        self.assertEqual(int(m.group(1)), keys.write_key_id())

    def test_no_other_cpp_copy_of_a_key(self):
        """The C++ table lives in one header; any other C/C++ source holding a key is a stray copy."""
        python = set(keys.CONTENT_KEYS["foamcad"].values())
        stray = []
        for top in ("App", "Base", "Gui", "Main", "Mod", "Tools"):
            for root, dirs, files in os.walk(os.path.join(SRC, top)):
                dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
                for name in files:
                    if not name.lower().endswith((".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx")):
                        continue
                    path = os.path.join(root, name)
                    if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(KEYS_H)):
                        continue
                    with open(path, encoding="utf-8", errors="replace") as handle:
                        text = handle.read()
                    if any(value in text for value in python):
                        stray.append(os.path.relpath(path, SRC))
        self.assertEqual(stray, [], "a key is copied outside App/FoamCadContentKeys.h")

    def test_explorer_thumbnail_provider_reads_a_container(self):
        """Tools/ThumbnailProvider decrypts a sealed .foamcad with the shared table (Windows CNG AES-GCM)."""
        with open(os.path.join(SRC, "Tools", "ThumbnailProvider", "ThumbnailProvider.cpp"), encoding="utf-8") as h:
            text = h.read()
        self.assertIn("#include <App/FoamCadContentKeys.h>", text)
        self.assertIn("FoamCadContentKeys::keyBase64(keyId)", text)
        self.assertIn("BCRYPT_CHAIN_MODE_GCM", text)
        self.assertIn("info.cbAuthData = (ULONG)containerHeaderBytes;", text)   # the header is the AAD


@unittest.skipUnless(AES, "no AES-GCM (OpenSSL libcrypto) in this Python")
class Container(unittest.TestCase):
    def setUp(self):
        self.inner = _zip({"Document.xml": "<Document/>", "FoamMesh/handoff.json": "{}"})
        self.tmp = tempfile.mkdtemp(prefix="fmh-b-")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_round_trip_and_header(self):
        sealed = fc.seal(self.inner, flags=fc.FLAG_HAS_FOAMMESH)
        self.assertEqual(sealed[:8], b"FOAMCAD\0")
        self.assertEqual(len(sealed), fc.HEADER_BYTES + len(self.inner) + fc.TAG_BYTES)
        head = fc.parse_header(sealed)
        self.assertEqual((head["version"], head["flags"], head["key_id"]), (1, 1, keys.write_key_id()))
        plain, flags = fc.unseal(sealed)
        self.assertEqual(plain, self.inner)
        self.assertEqual(flags, fc.FLAG_HAS_FOAMMESH)
        self.assertNotIn(b"Document.xml", sealed, "the archive's names must not be readable in the file")

    def test_fresh_nonce_per_write(self):
        self.assertNotEqual(fc.seal(self.inner)[16:28], fc.seal(self.inner)[16:28])

    def test_legacy_zip_still_opens(self):
        path = os.path.join(self.tmp, "old.foamcad")
        with open(path, "wb") as handle:
            handle.write(self.inner)
        self.assertEqual(fc.kind_of_file(path), "legacy_zip")
        with fc.open_document_zip(path) as archive:
            self.assertEqual(archive.read("Document.xml"), b"<Document/>")

    def test_container_opens_through_the_same_reader(self):
        path = os.path.join(self.tmp, "new.foamcad")
        fc.write_document_bytes(path, self.inner, flags=fc.FLAG_HAS_FOAMMESH)
        self.assertEqual(fc.kind_of_file(path), "container")
        self.assertFalse(os.path.exists(path + ".writing"))
        with fc.open_document_zip(path) as archive:
            self.assertEqual(sorted(archive.namelist()), ["Document.xml", "FoamMesh/handoff.json"])

    def _refused(self, data, code):
        with self.assertRaises(fc.FoamCadFileError) as caught:
            fc.unseal(data)
        self.assertEqual(caught.exception.code, code)
        self.assertTrue(str(caught.exception))
        return caught.exception

    def test_changed_body_is_refused_whole(self):
        sealed = bytearray(fc.seal(self.inner))
        sealed[fc.HEADER_BYTES + 5] ^= 0x01
        error = self._refused(bytes(sealed), "damaged")
        self.assertIn("damaged or was changed outside FoamCAD", str(error))

    def test_changed_header_is_refused(self):
        sealed = bytearray(fc.seal(self.inner))
        sealed[10] ^= 0x01   # the flags are authenticated (the header is the AAD)
        self._refused(bytes(sealed), "damaged")

    def test_changed_tag_and_truncation_are_refused(self):
        sealed = fc.seal(self.inner)
        self._refused(sealed[:-1] + bytes([sealed[-1] ^ 0x80]), "damaged")
        self._refused(sealed[:fc.HEADER_BYTES + 4], "damaged")

    def test_unknown_key_and_version_are_refused(self):
        sealed = bytearray(fc.seal(self.inner))
        sealed[12] = 0x7F
        self.assertIn("content key", str(self._refused(bytes(sealed), "unknown_key")))
        sealed = bytearray(fc.seal(self.inner))
        sealed[8] = 9
        self._refused(bytes(sealed), "unsupported_container")

    def test_other_files_are_refused(self):
        self._refused(b"%PDF-1.7 not a document", "not_a_foamcad_file")
        path = os.path.join(self.tmp, "x.foamcad")
        with open(path, "wb") as handle:
            handle.write(b"ISO-10303-21;")
        with self.assertRaises(fc.FoamCadFileError) as caught:
            fc.open_document_zip(path)
        self.assertEqual(caught.exception.code, "not_a_foamcad_file")

    def test_wrong_key_is_refused(self):
        other = {keys.write_key_id(): bytes(range(32))}
        sealed = fc.seal(self.inner, keys=other)
        self._refused(sealed, "damaged")

    def test_sealed_non_zip_is_refused_as_damaged(self):
        path = os.path.join(self.tmp, "y.foamcad")
        fc.write_document_bytes(path, b"not a zip at all")
        with self.assertRaises(fc.FoamCadFileError) as caught:
            fc.open_document_zip(path)
        self.assertEqual(caught.exception.code, "damaged")


class CoreSource(unittest.TestCase):
    """What the C++ side must do, pinned in its source (it cannot run here without a build)."""

    @classmethod
    def setUpClass(cls):
        with open(DOCUMENT_CPP, encoding="utf-8") as handle:
            cls.text = handle.read()

    def test_libcrypto_is_loaded_at_run_time(self):
        self.assertIn("QLibrary", self.text)
        self.assertIn("EVP_aes_256_gcm", self.text)

    def test_only_a_foamcad_name_is_sealed(self):
        self.assertIn("sealsAsContainer", self.text)
        self.assertIn('".foamcad"', self.text)

    def test_restore_opens_through_open_archive(self):
        self.assertIn("Document::openArchive", self.text)
        self.assertIn("This is not a FoamCAD document (.foamcad).", self.text)

    def test_no_freecad_name_added(self):
        start = self.text.index("FoamCadContainer")
        end = self.text.index("namespace App", start)
        self.assertNotIn("FreeCAD", self.text[start:end])


if __name__ == "__main__":
    unittest.main()
