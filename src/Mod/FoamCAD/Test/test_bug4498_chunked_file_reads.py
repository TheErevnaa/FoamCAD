# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4498: a stepped open read each data file in one slice; the airliner's 2.2-2.8 MB shape files took 43-80 ms
each, and a prefetched 9.7 MB .brp 88 ms headless (build 676a93ecbc). The bytes were inflated and copied one at a
time (istreambuf_iterator, one sbumpc DLL call per byte) inside that slice. The session (RestoreSession.cpp) now
inflates every file it does not read in steps in 256 KiB chunks over the slices and restores it from memory once it
is whole; PropertyPartShape copies its bytes in blocks.

The C++ needs a build; Test/p27s11j_brp_chunks_check.py times the slices (FoamCADCmd). This checks the source keeps
the rules. Plain CPython; skipped where the C++ sources are not next to the module (build tree)."""
import pathlib
import re
import unittest

SRC = pathlib.Path(__file__).resolve().parents[3]


def text(relative):
    path = SRC / relative
    if not path.is_file():
        raise unittest.SkipTest("C++ source not found at %s (build tree)" % path)
    return path.read_text(encoding="utf-8")


def body(source, signature):
    start = source.index(signature)
    end = re.compile(r"\n}\n").search(source, start)
    return source[start:end.end()]


class ChunkedFileReads(unittest.TestCase):
    def test_the_session_reads_a_plain_file_in_chunks_with_a_time_check(self):
        source = text("App/RestoreSession.cpp")
        chunks = body(source, "bool readFileChunks(")
        self.assertIn("while (!timeUp());", chunks)
        self.assertIn("256 * 1024", chunks)
        files = body(source, "bool stepFiles(")
        self.assertIn("else if (readFileChunks(s, timeUp)) {", files)
        self.assertIn("std::istringstream bytes(std::move(s.fileBytes)", files)
        self.assertIn("fileEntry.Object->RestoreDocFile(buffered);", files)
        self.assertNotIn("RestoreDocFile(*s.fileReader)", files)  # never the whole inflate inside one slice
        self.assertIn("local = buffered.getLocalReader();", files)
        self.assertIn("s.fileBytes.clear();", files[files.index("catch (...)"):])

    def test_the_shape_copies_its_bytes_in_blocks(self):
        source = text("Mod/Part/App/PropertyTopoShape.cpp")
        restore = body(source, "void PropertyPartShape::RestoreDocFile(Base::Reader& reader)")
        self.assertNotIn("istreambuf_iterator", restore)
        self.assertEqual(restore.count("readAllBytes(reader)"), 2)
        self.assertIn("in.read(bytes.data() + size", body(source, "std::string readAllBytes(std::istream& in)"))

    def test_the_slice_check_is_installed(self):
        self.assertIn("Test/p27s11j_brp_chunks_check.py", text("Mod/FoamCAD/CMakeLists.txt"))


if __name__ == "__main__":
    unittest.main()
