# SPDX-License-Identifier: LGPL-2.1-or-later
"""Readers of the user's file take the encrypted .foamcad as they take a plain zip (F10), plain CPython.

layout_model.read_fcstd, pack_and_go (Document.xml reads and the rewritten copy), history.write_view_state,
interrupted_save.is_complete_document, the container's append/seal helpers, and the save-time session lookup.
The C++ readers (ProjectFile, DocumentRecovery, Thumbnail, merge) are pinned in their source.
"""

import io
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.dirname(HERE)
SRC = os.path.normpath(os.path.join(MOD, "..", ".."))
sys.path.insert(0, MOD)

from foamcad.publish import foammesh_container as fc  # noqa: E402

DOC_XML = (b'<?xml version="1.0" encoding="utf-8"?>\n<Document SchemaVersion="4" FileVersion="1">'
           b'<Properties Count="1"><Property name="Uid" type="App::PropertyUUID">'
           b'<Uuid value="11111111-2222-3333-4444-555555555555"/></Property></Properties>'
           b'<Objects Count="0"></Objects></Document>\n')


def _inner(extra=None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Document.xml", DOC_XML)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _aes() -> bool:
    try:
        fc.seal(b"PK")
        return True
    except fc.FoamCadFileError:
        return False


@unittest.skipUnless(_aes(), "no AES-GCM (OpenSSL libcrypto) in this Python")
class SealedReaders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fmh-b-readers-")
        self.sealed = os.path.join(self.tmp, "model.foamcad")
        fc.write_document_bytes(self.sealed, _inner({"FoamMesh/handoff.json": b"{}"}), flags=fc.FLAG_HAS_FOAMMESH)
        self.plain = os.path.join(self.tmp, "old.foamcad")
        with open(self.plain, "wb") as handle:
            handle.write(_inner())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _tampered(self):
        with open(self.sealed, "rb") as handle:
            data = bytearray(handle.read())
        data[-20] ^= 0x01
        path = os.path.join(self.tmp, "changed.foamcad")
        with open(path, "wb") as handle:
            handle.write(bytes(data))
        return path

    def test_layout_model_reads_both(self):
        from foamcad.cad import layout_model

        for path in (self.sealed, self.plain):
            info = layout_model.read_fcstd(path)
            self.assertIsNotNone(info, path)
            self.assertEqual(info["uid"], "11111111-2222-3333-4444-555555555555")
        self.assertIsNone(layout_model.read_fcstd(self._tampered()))

    def test_pack_and_go_reads_and_keeps_the_copy_sealed(self):
        from foamcad.cad import pack_and_go as pg

        self.assertEqual(pg._read_document_xml(self.sealed), DOC_XML)
        self.assertEqual(b"".join(pg._document_xml_chunks(self.sealed, 64)), DOC_XML)
        dest = os.path.join(self.tmp, "copy.foamcad")
        pg._write_rewritten(self.sealed, dest, None)
        self.assertEqual(fc.kind_of_file(dest), "container")
        with open(dest, "rb") as handle:
            self.assertEqual(fc.parse_header(handle.read(fc.HEADER_BYTES))["flags"], fc.FLAG_HAS_FOAMMESH)
        with fc.open_document_zip(dest) as archive:
            self.assertEqual(sorted(archive.namelist()), ["Document.xml", "FoamMesh/handoff.json"])
        plain_dest = os.path.join(self.tmp, "copy_old.foamcad")
        pg._write_rewritten(self.plain, plain_dest, None)
        self.assertEqual(fc.kind_of_file(plain_dest), "legacy_zip")

    def test_interrupted_save_checks_the_tag(self):
        from foamcad.support import interrupted_save

        self.assertTrue(interrupted_save.is_complete_document(self.sealed))
        self.assertTrue(interrupted_save.is_complete_document(self.plain))
        self.assertFalse(interrupted_save.is_complete_document(self._tampered()))

    def test_write_view_state_into_a_container(self):
        from foamcad.facade import history

        doc = SimpleNamespace(Objects=[SimpleNamespace(Name="Box", TypeId="Part::Box", Visibility=False)])
        saved = sys.modules.get("FoamApp")
        sys.modules["FoamApp"] = SimpleNamespace(GuiUp=False)
        try:
            self.assertTrue(history.write_view_state(doc, self.sealed))
            self.assertFalse(history.write_view_state(doc, self.sealed), "written once only")
        finally:
            if saved is None:
                sys.modules.pop("FoamApp", None)
            else:
                sys.modules["FoamApp"] = saved
        self.assertEqual(fc.kind_of_file(self.sealed), "container")
        with fc.open_document_zip(self.sealed) as archive:
            self.assertIn(b'name="Box"', archive.read("GuiDocument.xml"))
            self.assertIn("FoamMesh/handoff.json", archive.namelist())

    def test_append_and_seal_like(self):
        fc.append_to_document(self.plain, {"a.txt": b"1"})
        self.assertEqual(fc.kind_of_file(self.plain), "legacy_zip")
        with zipfile.ZipFile(self.plain) as archive:
            self.assertEqual(archive.read("a.txt"), b"1")
        copy = os.path.join(self.tmp, "rewritten.zip")
        with open(copy, "wb") as handle:
            handle.write(_inner())
        self.assertFalse(fc.seal_like(copy, self.plain))
        self.assertTrue(fc.seal_like(copy, self.sealed))
        with open(copy, "rb") as handle:
            self.assertEqual(fc.unseal(handle.read())[1], fc.FLAG_HAS_FOAMMESH)


class SessionLookup(unittest.TestCase):
    def test_live_facade_is_used(self):
        from foamcad.publish import foammesh_handoff as fh

        table = object()
        facade = SimpleNamespace(_regions=table, head="rev_HEAD")
        saved = fh.SESSION_LOOKUP
        fh.SESSION_LOOKUP = lambda doc: facade
        try:
            self.assertEqual(fh.regions_and_revision(SimpleNamespace()), (table, "rev_HEAD"))
        finally:
            fh.SESSION_LOOKUP = saved

    def test_gui_sets_the_lookup_without_creating_sessions(self):
        with open(os.path.join(MOD, "Gui", "commands.py"), encoding="utf-8") as handle:
            text = handle.read()
        register = text[text.index("def register() -> list[str]:"):]
        self.assertIn("foammesh_handoff.SESSION_LOOKUP = _live_session", register[:1500])
        live = text[text.index("def _live_session(doc):"):]
        self.assertIsNone(re.search(r"\bsession\(", live[:live.index("def _watch_property_writes")]))


class CoreReaders(unittest.TestCase):
    """Every C++ reader of a user's document goes through the container (built and run by the lead)."""

    def _read(self, rel):
        with open(os.path.join(SRC, rel), encoding="utf-8", errors="replace") as handle:
            return handle.read()

    def test_project_file_reads_a_plain_copy_and_reseals(self):
        text = self._read("App/ProjectFile.cpp")
        self.assertNotIn("zipios::ZipFile project(stdFile)", text)
        self.assertNotIn("ZipTools::open(stdFile)", text)
        self.assertIn("Document::plainArchiveCopy", text)
        self.assertIn("Document::sealArchiveLike", text)

    def test_merge_and_recovery_and_thumbnail(self):
        for rel in ("Gui/CommandDoc.cpp", "Gui/DocumentPyImp.cpp", "App/DocumentPyImp.cpp"):
            text = self._read(rel)
            at = text.index("md.importObjects(")
            self.assertIn("openArchive(", text[at - 600:at], rel)
        self.assertIn("App::Document::plainArchiveCopy", self._read("Gui/DocumentRecovery.cpp"))
        self.assertIn("App::Document::plainArchiveCopy", self._read("Gui/Thumbnail.cpp"))

    def test_document_declares_the_helpers(self):
        header = self._read("App/Document.h")
        for name in ("openArchive", "isSealedArchive", "plainArchiveCopy", "sealArchiveLike"):
            self.assertIn(name, header)


if __name__ == "__main__":
    unittest.main()
