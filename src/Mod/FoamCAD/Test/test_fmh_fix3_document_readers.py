# SPDX-License-Identifier: LGPL-2.1-or-later
"""Every reader of a user's document takes the encrypted .foamcad (FoamMesh hand-off F10), plain CPython.

1. No source opens a document as a bare zip: a scan of src/App, src/Gui, src/Mod and src/Ext for direct zip opens
   (Python zipfile.ZipFile / is_zipfile, C++ zipios ZipFile / ZipInputStream / ZipTools::open) fails on any file
   or count not in the allow-list, each entry saying why it is not a document read.
2. The BIM readers (OfflineRenderingUtils getGuiData / extract / the GuiDocument append) and foamext's
   project_utility.extractDocument read and write a sealed file; ArchReference takes .foamcad in its picker.
"""

import io
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.dirname(HERE)
SRC = os.path.normpath(os.path.join(MOD, "..", ".."))
sys.path.insert(0, MOD)

from foamcad.publish import foammesh_container as fc  # noqa: E402

PY_OPEN = re.compile(r"\bZipFile\(|\bis_zipfile\(")
CPP_OPEN = re.compile(r"make_unique<zipios::(?:ZipFile|ZipInputStream|ZipHeader)>\(|new zipios::ZipInputStream\("
                      r"|zipios::(?:ZipFile|ZipInputStream)\s+\w+\(|ZipTools::open\(")

#: path (relative to src, forward slashes) -> (direct opens allowed, why it is not a read of a user's document)
ALLOWED = {
    # the container itself and in-memory archives
    "Mod/FoamCAD/foamcad/publish/foammesh_container.py": (3, "the container: opens decrypted bytes / plain zips"),
    "Mod/FoamCAD/foamcad/cad/pack_and_go.py": (1, "writes the rewritten copy (then seal_like)"),
    "Mod/FoamCAD/foamcad/cad/linked_edit.py": (1, "in-memory LinkedObject property content"),
    "Mod/FoamCAD/foamcad/replica/changeset_api.py": (2, "in-memory change-set blobs"),
    "Mod/FoamCAD/foamcad/replica/digest.py": (1, "in-memory blob"),
    "Mod/FoamCAD/foamcad/replica/zip_append.py": (2, "the worker's plain tmp before finishExternalSave seals it"),
    "Mod/FoamCAD/Gui/save_driver.py": (2, "the worker's plain tmp and sidecar before the seal"),
    "Mod/FoamCAD/foamcad/addons.py": (2, "add-on packages: pack writes one, install unpacks one (PLAN-034 R3b)"),
    "Mod/FoamCAD/foamcad/release/recovery_validate.py": (1, "the plain saveCopy payload"),
    "Mod/FoamCAD/foamcad/release/staging.py": (3, "release bundles"),
    "Mod/FoamCAD/foamcad/release/control_bundle.py": (3, "release bundles"),
    "Mod/FoamCAD/foamcad/release/support_bundle.py": (2, "support bundle"),
    "Mod/FoamCAD/foamcad/release/source_material.py": (1, "source bundle"),
    "Mod/FoamCAD/Distribution/package_qualification.py": (2, "package archives"),
    "Mod/FoamCAD/Distribution/artifact_reproducibility.py": (2, "package archives"),
    "Mod/FoamCAD/Distribution/brand_audit.py": (1, "package archives"),
    "Mod/BIM/bimcommands/BimLibrary.py": (2, "a downloaded online-library file; dead `if False:` preview block"),
    "Mod/BIM/bimcommands/BimSetup.py": (1, "downloaded IfcOpenShell archive"),
    "Mod/BIM/utils/buildPsets.py": (1, "IFC property-set download"),
    "Mod/BIM/importers/importSH3DHelper.py": (1, "Sweet Home 3D files"),
    "Mod/Spreadsheet/importXLSX.py": (2, "xlsx files"),
    "Mod/Import/stepZ.py": (2, "zipped STEP files"),
    "Ext/foamext/utils_zip.py": (2, "generic zip copy helper"),
    "Ext/foamext/project_utility.py": (1, "createDocument writes a new archive from extracted files"),
    # C++
    "App/Document.cpp": (1, "restores from Document::openArchive's stream"),
    "App/RestoreSession.cpp": (1, "restores from Document::openArchive's stream"),
    "App/ProjectFile.cpp": (9, "every open goes through zipPath() (the plain copy of a sealed file)"),
    "App/MergeDocuments.cpp": (1, "reads the stream its callers open with Document::openArchive"),
    "Gui/MergeDocuments.cpp": (1, "reads the stream its callers open with Document::openArchive"),
    "App/ChangeSet.cpp": (1, "in-memory change set"),
    "Gui/DocumentRecovery.cpp": (2, "isValidProject passes the plainArchiveCopy path"),
    "Gui/Thumbnail.cpp": (1, "the plainArchiveCopy path"),
    "Mod/Mesh/App/Core/IO/Reader3MF.cpp": (2, "3MF mesh files"),
}

SKIP_DIRS = {".git", "__pycache__", "Test", "3rdParty"}


def _scan():
    found = {}
    for top in ("App", "Gui", "Mod", "Ext"):
        for root, dirs, files in os.walk(os.path.join(SRC, top)):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith("Test")]
            for name in files:
                low = name.lower()
                if low.endswith(".py"):
                    pattern = PY_OPEN
                elif low.endswith((".cpp", ".cxx", ".cc", ".h", ".hpp")):
                    pattern = CPP_OPEN
                else:
                    continue
                if low.startswith("test_"):
                    continue
                path = os.path.join(root, name)
                with open(path, encoding="utf-8", errors="replace") as handle:
                    count = len(pattern.findall(handle.read()))
                if count:
                    found[os.path.relpath(path, SRC).replace(os.sep, "/")] = count
    return found


class NoDirectDocumentZipOpen(unittest.TestCase):
    def test_every_direct_zip_open_is_allowed(self):
        found = _scan()
        unexpected = {p: n for p, n in found.items() if n > ALLOWED.get(p, (0, ""))[0]}
        self.assertEqual(unexpected, {}, "a source opens a zip directly: route a document read through "
                                         "open_document_zip / Document::openArchive / plainArchiveCopy, or "
                                         "allow-list it with the reason")

    def test_allow_list_is_not_stale(self):
        found = _scan()
        stale = {p: n for p, (n, _why) in ALLOWED.items() if found.get(p, 0) < n}
        self.assertEqual(stale, {}, "an allow-listed open went away: lower its count")


def _inner(entries) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _aes() -> bool:
    try:
        fc.seal(b"PK")
        return True
    except fc.FoamCadFileError:
        return False


GUI_XML = ('<?xml version="1.0" encoding="utf-8"?>\n<Document SchemaVersion="1"><ViewProviderData Count="1">'
           '<ViewProvider name="Box" expanded="0"><Properties Count="1">'
           '<Property name="Visibility" type="App::PropertyBool"><Bool value="false"/></Property>'
           '</Properties></ViewProvider></ViewProviderData></Document>\n')


@unittest.skipUnless(_aes(), "no AES-GCM (OpenSSL libcrypto) in this Python")
class SealedBimAndExtReaders(unittest.TestCase):
    def setUp(self):
        sys.path[:0] = [os.path.join(SRC, "Mod", "BIM"), os.path.join(SRC, "Ext")]
        self.tmp = tempfile.mkdtemp(prefix="fmh-fix3-")
        self.sealed = os.path.join(self.tmp, "model.foamcad")
        fc.write_document_bytes(self.sealed, _inner({"Document.xml": "<Document/>", "GuiDocument.xml": GUI_XML}),
                                flags=fc.FLAG_HAS_FOAMMESH)

    def tearDown(self):
        for path in (os.path.join(SRC, "Mod", "BIM"), os.path.join(SRC, "Ext")):
            if path in sys.path:
                sys.path.remove(path)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_offline_rendering_reads_and_appends(self):
        import OfflineRenderingUtils as oru

        self.assertIn("Box", oru.getGuiData(self.sealed))
        self.assertEqual(oru.extract(self.sealed, "Document.xml"), b"<Document/>")
        extra = os.path.join(self.tmp, "c.txt")
        with open(extra, "wb") as handle:
            handle.write(b"colours")
        oru._append_files(self.sealed, [(extra, "colours.txt")])
        self.assertEqual(fc.kind_of_file(self.sealed), "container")
        with open(self.sealed, "rb") as handle:
            self.assertEqual(fc.parse_header(handle.read(fc.HEADER_BYTES))["flags"], fc.FLAG_HAS_FOAMMESH)
        with fc.open_document_zip(self.sealed) as archive:
            self.assertEqual(archive.read("colours.txt"), b"colours")

    def test_project_utility_extracts_a_container(self):
        from foamext import project_utility

        out = os.path.join(self.tmp, "x")
        os.mkdir(out)
        project_utility.extractDocument(self.sealed, out.replace(os.sep, "/"))
        with open(os.path.join(out, "Document.xml"), "rb") as handle:
            self.assertEqual(handle.read(), b"<Document/>")

    def test_arch_reference_takes_a_foamcad(self):
        with open(os.path.join(SRC, "Mod", "BIM", "ArchReference.py"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn('endswith(".fcstd")', text)
        self.assertIn("*.foamcad", text)
        self.assertEqual(text.count("= _open_document(filename)"), 4)


class SamplesGenerator(unittest.TestCase):
    """Test/foammesh_samples_make.py (FoamCADCmd) writes the five samples and never touches a key."""

    def test_source(self):
        with open(os.path.join(HERE, "foammesh_samples_make.py"), encoding="utf-8") as handle:
            text = handle.read()
        compile(text, "foammesh_samples_make.py", "exec")
        self.assertIn('os.environ.get("FOAMCAD_SAMPLES_OUT")', text)
        self.assertIn('globals().get("__spec__") is None', text)   # runs as a FoamCADCmd module
        for name in ("periodic_sector", "rotating_zone", "fluid_solid", "legacy_pk", "blocking_finding"):
            self.assertIn(f'"{name}', text)
        for key_access in ("content_keys", "CONTENT_KEYS", "foammesh_content_keys", "keyBase64"):
            self.assertNotIn(key_access, text)


if __name__ == "__main__":
    unittest.main()
