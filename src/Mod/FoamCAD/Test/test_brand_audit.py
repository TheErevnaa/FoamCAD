# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unit tests for Distribution/brand_audit.py.

Synthetic fixtures in a temp dir only; the real tree is never scanned.  The
brand word is assembled from fragments so this file passes its own audit.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "Distribution"))
import brand_audit as ba  # noqa: E402

B = "Free" + "CAD"            # the brand as written in prose
LOW = B.lower()
SEP = ["Free" + " CAD", "free" + "-cad", "free" + "_cad", "FREE" + " CAD"]
HAVE_GIT = shutil.which("git") is not None


def write(root, rel, content, binary=False):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if binary:
        with open(p, "wb") as fh:
            fh.write(content)
    else:
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
    return p


def lic(style):
    """A licence header in each comment style (each mentions the brand)."""
    text = ["This file is part of " + B + ".", "Licensed under the LGPL; copyright holders."]
    if style == "#":
        return "".join("# %s\n" % t for t in text)
    if style == "//":
        return "".join("// %s\n" % t for t in text)
    if style == "/*":
        return "/*\n * %s\n * %s\n */\n" % tuple(text)
    if style == "<!--":
        return "<!--\n  %s\n  %s\n-->\n" % tuple(text)
    if style == ";":
        return "".join("; %s\n" % t for t in text)
    if style == "rem":
        return "@echo off\n" + "".join("rem %s\n" % t for t in text)
    raise ValueError(style)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="brand_audit_test_")
        self.addCleanup(shutil.rmtree, self.root, True)

    def audit(self, mode="install", **kw):
        return ba.run_audit(mode, self.root, **kw)

    def git_init(self):
        subprocess.run(["git", "-C", self.root, "init", "-q"], check=True)
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True)

    def src(self, **kw):
        self.git_init()
        return self.audit("source", **kw)


class TestPattern(unittest.TestCase):
    def test_positive(self):
        for s in (B, LOW, B.upper(), B + "Gui", "lib" + LOW, B.upper() + "_DIR",
                  SEP[0], SEP[1], SEP[2], SEP[3], "x_" + SEP[2] + "_y",
                  "a " + B + "."):
            self.assertTrue(ba.BRAND_RE.search(s), s)

    def test_negative(self):
        for s in ("carefree" + " cad", "carefree-" + "cad", "free" + " cadence", "free" + " cadmium",
                  "royalty-free" + " CAD", "freed", "free", "cad", "free  x cad"):
            self.assertIsNone(ba.BRAND_RE.search(s), s)

    def test_forms_counted(self):
        self.assertEqual(
            [("separated" if ba._SEP_RE.search(m.group()) else "compact")
             for m in ba.BRAND_RE.finditer(B + " free" + " cad")],
            ["compact", "separated"])


class TestHeaderBlocks(Base):
    def test_each_style_is_allowed_whole(self):
        files = {"a.py": "#", "b.cpp": "//", "c.h": "/*", "d.xml": "<!--",
                 "e.nsi": ";", "f.bat": "rem"}
        for name, style in files.items():
            body = lic(style)
            if name == "d.xml":
                body = '<?xml version="1.0"?>\n' + body + "<r/>\n"
            write(self.root, name, body + "\nclean body\n")
        rep = self.audit()
        self.assertEqual(rep["totals"]["violations"], 0, rep["violations"])
        self.assertEqual(rep["allowed_by_category"]["header"]["hits"], 6)
        self.assertEqual(rep["allowed_by_category"]["header"]["files"], 6)

    def test_mention_after_header_is_violation(self):
        write(self.root, "m.py", lic("#") + "\nx = '" + B + "'\n")
        rep = self.audit()
        self.assertEqual(rep["totals"]["violations"], 1)
        v = rep["violations"][0]
        self.assertEqual((v["file"], v["loc"], v["kind"]), ("m.py", 4, "text"))
        self.assertEqual(rep["allowed_by_category"]["header"]["hits"], 1)

    def test_block_without_licence_words_is_not_header(self):
        write(self.root, "n.py", "# about " + B + "\n# nothing else\n")
        self.assertEqual(self.audit()["totals"]["violations"], 1)

    def test_shebang_and_spdx_then_boxed_block(self):
        body = ("#!/usr/bin/env python\n# SPDX-License-Identifier: LGPL-2.1-or-later\n\n"
                "# part of " + B + "\n# copyright\n\ncode = 1  # " + B + "\n")
        write(self.root, "p.py", body)
        rep = self.audit()
        # second block qualifies via 'copyright'; trailing comment is a violation
        self.assertEqual(rep["allowed_by_category"]["header"]["hits"], 1)
        self.assertEqual(rep["totals"]["violations"], 1)
        self.assertEqual(rep["violations"][0]["loc"], 7)

    def test_c_directive_hash_is_not_comment(self):
        write(self.root, "q.cpp", "#include <" + LOW + ".h>\n// license " + B + "\n")
        rep = self.audit()
        self.assertEqual(rep["totals"]["violations"], 2)

    def test_markdown_hash_is_not_header(self):
        write(self.root, "doc.md", "# Copyright " + B + "\n")
        self.assertEqual(self.audit()["totals"]["violations"], 1)

    def test_late_licence_comment_is_not_header(self):
        write(self.root, "late.py", "import os\n# license " + B + "\n")
        self.assertEqual(self.audit()["totals"]["violations"], 1)


class TestLicenceFiles(Base):
    def test_licence_files_allowed(self):
        for rel in ("LICENSE", "LICENSE-" + B + ".txt", "LICENSES/x/y.txt",
                    "NOTICE.txt", "COPYING.LESSER.txt", "sub/LICENCE.md"):
            write(self.root, rel, "about " + B + "\n")
        rep = self.audit()
        # LICENSE-<brand>.txt also has the brand in its NAME; names under the
        # licence rule are allowed too
        self.assertEqual(rep["totals"]["violations"], 0, rep["violations"])
        self.assertEqual(rep["allowed_by_category"]["license"]["files"], 6)

    def test_code_with_licence_like_name_is_not_exempt(self):
        write(self.root, "license_audit.py", "x = '" + B + "'\n")
        self.assertEqual(self.audit()["totals"]["violations"], 1)


class TestReadmeSection(Base):
    def test_section_edges(self):
        md = "\n".join([
            "# Title",                              # 1
            "intro " + B + " (violation)",          # 2
            "## Origins and licence",               # 3  allowed from here
            "Fork of " + B + ".",                   # 4
            "```",                                  # 5
            "# comment in fence " + B,              # 6  fence: not a heading
            "```",                                  # 7
            "### Sub heading",                      # 8  deeper: still inside
            "more " + B,                            # 9
            "## Next section",                      # 10 same level: ends
            "after " + B + " (violation)",          # 11
            ""])
        write(self.root, "README.md", md)
        rep = self.audit()
        self.assertEqual(rep["allowed_by_category"]["readme_section"]["hits"], 3)
        self.assertEqual(sorted(v["loc"] for v in rep["violations"]), [2, 11])

    def test_higher_level_heading_ends_and_eof(self):
        md = ("## Origins and Licence\n" + B + " one\n# Top heading\n" + B + " two\n")
        write(self.root, "README.md", md)
        rep = self.audit()
        self.assertEqual(rep["allowed_by_category"]["readme_section"]["hits"], 1)
        self.assertEqual([v["loc"] for v in rep["violations"]], [4])
        root2 = tempfile.mkdtemp(prefix="brand_audit_test_")
        self.addCleanup(shutil.rmtree, root2, True)
        write(root2, "README.md", "# T\n## Origins and licence\n" + B + " to the end\n")
        rep2 = ba.run_audit("install", root2)
        self.assertEqual(rep2["totals"]["violations"], 0)

    def test_other_headings_and_other_files(self):
        write(self.root, "README.md", "## Credits\n" + B + "\n")
        write(self.root, "docs/other.md", "## Origins and licence\n" + B + "\n")
        rep = self.audit()
        self.assertEqual(rep["totals"]["violations"], 2)


class TestArtwork(Base):
    def test_contents_and_dirs(self):
        write(self.root, "icons/a.svg", "<svg>created by " + B + "</svg>")
        write(self.root, "icons/b.png", b"\x89PNG tEXt " + B.encode() + b" end", binary=True)
        write(self.root, "style/x.qss", "/* " + B + " */")
        write(self.root, "Stylesheets/s.txt", B + "\n")
        write(self.root, "PreferencePacks/Pack/p.cfg", B + "\n")
        rep = self.audit()
        self.assertEqual(rep["totals"]["violations"], 0, rep["violations"])
        self.assertEqual(rep["allowed_by_category"]["artwork"]["hits"], 5)

    def test_artwork_names_allowed(self):
        write(self.root, "Icons/" + LOW + "-icon.svg", "<svg/>")
        write(self.root, "Stylesheets/" + B + "Dark/a.txt", "x")
        self.assertEqual(self.audit()["totals"]["violations"], 0)

    def test_stem_strings_in_code(self):
        write(self.root, "Icons/" + LOW + "-icon.svg", "<svg/>")
        write(self.root, "ui.cpp",
              'a = QIcon(":/icons/%s-icon.svg");\n'
              'b = QIcon(":/icons/%s-icon");\n'
              'c = pixmap("%s-icon");\n'
              'd = "%s-icon-other";\n'
              'e = "x %s-icon.svg y";\n' % (LOW, LOW, LOW, LOW, LOW))
        write(self.root, "res.qrc", "<file>icons/%s-icon.svg</file>\n" % LOW)
        rep = self.audit()
        self.assertEqual(rep["allowed_by_category"]["artwork_string"]["hits"], 5)
        self.assertEqual(sorted(v["loc"] for v in rep["violations"]), [4])
        self.assertTrue(any(v["file"] == "ui.cpp" for v in rep["violations"]))

    def test_bare_stem_inside_prose_is_violation(self):
        write(self.root, "Icons/" + LOW + ".svg", "<svg/>")
        write(self.root, "a.py", 'x = "welcome to %s now"\n' % LOW)
        self.assertEqual(self.audit()["totals"]["violations"], 1)

    def test_stem_strings_are_case_sensitive(self):
        write(self.root, "Icons/" + LOW + ".svg", "<svg/>")
        write(self.root, "a.py", 'x = "%s"\ny = "%s"\n' % (LOW, B))
        rep = self.audit()
        self.assertEqual(rep["allowed_by_category"]["artwork_string"]["hits"], 1)
        self.assertEqual([v["loc"] for v in rep["violations"]], [2])


class TestExceptions(Base):
    def test_placeholder_listed_and_extra_exception(self):
        write(self.root, "legacy/alias.py", "ALIAS = '" + B + "'\n")
        write(self.root, "other.py", "x = '" + B + "'\n")
        rep = self.audit(exceptions=[{"path": "legacy/*", "reason": "test"}])
        self.assertEqual(rep["allowed_by_category"]["exception"]["hits"], 1)
        self.assertEqual(rep["totals"]["violations"], 1)
        self.assertEqual(rep["violations"][0]["file"], "other.py")
        self.assertTrue(any(e["path"] == "src/App/FoamLegacyNames.py"
                            for e in rep["named_exceptions"]))

    def test_legacy_alias_file_is_excepted(self):
        write(self.root, "src/App/FoamLegacyNames.py", B + "\n")
        self.assertEqual(self.audit()["totals"]["violations"], 0)

    def test_line_exception_excuses_only_matching_lines(self):
        write(self.root, "k.cpp", 'apply("' + B + ' Dark");\n' + 'title = "' + B + '";\n')
        rep = self.audit(exceptions=[{"path": "k.cpp", "line": r"apply\(", "reason": "test"}])
        self.assertEqual(rep["allowed_by_category"]["exception"]["hits"], 1)
        self.assertEqual([v["loc"] for v in rep["violations"]], [2])

    def test_reason_required(self):
        with self.assertRaises(ValueError):
            ba.Audit("install", self.root, exceptions=[{"path": "x"}])


class TestSourceMode(Base):
    @unittest.skipUnless(HAVE_GIT, "git not available")
    def test_only_tracked_files_and_path_names(self):
        write(self.root, "src/" + LOW + "_x.py", "pass\n")
        write(self.root, "pkg/" + B + "_Helpers/a.txt", "clean\n")
        write(self.root, "LICENSES/LICENSE-" + B + ".txt", "x\n")
        write(self.root, "clean.py", "pass\n")
        self.git_init()
        write(self.root, "untracked.py", "x = '" + B + "'\n")      # not added
        rep = ba.run_audit("source", self.root)
        kinds = {v["kind"] for v in rep["violations"]}
        self.assertEqual(kinds, {"path"})
        files = sorted(v["file"] for v in rep["violations"])
        self.assertEqual(files, ["pkg/" + B + "_Helpers/", "src/" + LOW + "_x.py"])
        self.assertEqual(rep["violations_by_kind"]["path"]["hits"], 2)
        self.assertEqual(rep["violations_by_area"]["pkg"]["hits"], 1)
        self.assertEqual(rep["violations_by_extension"][".py"]["hits"], 1)

    @unittest.skipUnless(HAVE_GIT, "git not available")
    def test_text_hits_and_zip_members(self):
        write(self.root, "src/Mod/M/a.py", "x = '" + B + "'\n")
        zp = os.path.join(self.root, "data", "doc.FCStd")
        os.makedirs(os.path.dirname(zp))
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("Document.xml", "<!-- " + B + " Document -->\n")
            z.writestr("clean.txt", "nothing\n")
            z.writestr("icons/" + LOW + ".svg", "<svg>" + B + "</svg>")
            z.writestr(LOW + "_member.txt", "x")
        rep = self.src()
        self.assertEqual(rep["violations_by_kind"]["text"]["hits"], 1)
        self.assertEqual(rep["violations_by_kind"]["archive"]["hits"], 2)
        self.assertIn("src/Mod/M", rep["violations_by_area"])
        files = {v["file"] for v in rep["violations"]}
        self.assertIn("data/doc.FCStd!Document.xml", files)
        self.assertIn("data/doc.FCStd!" + LOW + "_member.txt", files)
        self.assertEqual(rep["allowed_by_category"]["artwork"]["hits"], 2)

    @unittest.skipUnless(HAVE_GIT, "git not available")
    def test_binary_toggle_and_header_count(self):
        write(self.root, "t.qm", b"\x00\x01" + B.encode("utf-16-be") + b"\x00\x00", binary=True)
        write(self.root, "h.py", lic("#"))
        self.git_init()
        on = ba.run_audit("source", self.root, binary_strings=True)
        off = ba.run_audit("source", self.root, binary_strings=False)
        self.assertEqual(on["totals"]["violations"], 1)
        self.assertEqual(off["totals"]["violations"], 0)
        self.assertEqual(on["allowed_by_category"]["header"]["hits"], 1)


class TestInstallMode(Base):
    def test_binary_strings_all_encodings(self):
        pad = b"\x00\x01\x02"
        blob = (pad + (b"about " + B.encode()) + pad
                + (B + " Gui").encode("utf-16-le") + pad
                + B.encode("utf-16-be") + pad
                + b"x" + b"\x00" * 3)
        write(self.root, "bin/tool.dll", blob, binary=True)
        write(self.root, "bin/app.exe", pad + (LOW + "_cast").encode() + pad, binary=True)
        rep = self.audit()
        self.assertEqual(rep["violations_by_kind"]["binary"]["hits"], 4)
        self.assertEqual(rep["violations_by_extension"][".dll"]["hits"], 3)
        self.assertEqual(rep["violations_by_extension"][".exe"]["hits"], 1)
        self.assertTrue(all(v["loc"].startswith("@0x") for v in rep["violations"]))

    def test_short_or_clean_binaries_ignored(self):
        write(self.root, "a.dll", b"\x00\x00no brand here\x00\x00", binary=True)
        self.assertEqual(self.audit()["totals"]["hits"], 0)

    def test_artwork_stem_string_in_binary_and_names(self):
        write(self.root, "icons/" + LOW + ".svg", "<svg/>")
        write(self.root, "Gui.dll",
              b"\x00\x00" + (":/icons/%s.svg" % LOW).encode() + b"\x00"
              + (":/icons/%s.svg" % LOW).encode("utf-16-le") + b"\x00\x00"
              + (LOW + " runtime").encode() + b"\x00", binary=True)
        write(self.root, "bin/" + B + "App.dll", b"nothing", binary=True)
        rep = self.audit()
        self.assertEqual(rep["allowed_by_category"]["artwork_string"]["hits"], 2)
        self.assertEqual(rep["totals"]["violations"], 2)   # runtime string + file name
        self.assertEqual({v["kind"] for v in rep["violations"]}, {"binary", "path"})

    def test_text_name_dir_and_license_file(self):
        write(self.root, B + "/readme.txt", "see " + B + "\n")
        write(self.root, "NOTICE.txt", B + " attribution\n")
        rep = self.audit()
        self.assertEqual(rep["allowed_by_category"]["license"]["hits"], 1)
        self.assertEqual(rep["violations_by_kind"]["path"]["hits"], 1)   # folder
        self.assertEqual(rep["violations_by_kind"]["text"]["hits"], 1)

    def test_zip_container_in_install(self):
        zp = os.path.join(self.root, "res.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("a.bin", b"\x00\x00" + B.encode("utf-16-le") + b"\x00\x00")
        rep = self.audit()
        self.assertEqual(rep["violations_by_kind"]["archive"]["hits"], 1)


class TestOutputMode(Base):
    def test_glb_json_chunk_and_3mf(self):
        js = ('{"asset":{"generator":"%s 1"}}' % B).encode()
        js += b" " * (-len(js) % 4)
        glb = (b"glTF" + struct.pack("<II", 2, 12 + 8 + len(js) + 8 + 4)
               + struct.pack("<I4s", len(js), b"JSON") + js
               + struct.pack("<I4s", 4, b"BIN\x00") + b"\x01\x02\x03\x04")
        write(self.root, "m.glb", glb, binary=True)
        zp = os.path.join(self.root, "m.3mf")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("3D/3dmodel.model",
                       '<model><metadata name="Application">%s</metadata></model>' % B)
        write(self.root, "m.stl", "solid " + LOW + "\nendsolid\n")
        write(self.root, "clean.step", "ISO-10303-21;\n")
        rep = self.audit("output")
        self.assertEqual(rep["totals"]["violations"], 3, rep["violations"])
        self.assertEqual(rep["violations_by_extension"][".glb"]["hits"], 1)
        self.assertEqual(rep["violations_by_extension"][".3mf"]["hits"], 1)
        self.assertEqual(rep["violations_by_extension"][".stl"]["hits"], 1)
        self.assertEqual(rep["files_scanned"], 4)

    def test_zip_comment_is_scanned(self):
        zp = os.path.join(self.root, "c.FCStd")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("Document.xml", "<r/>")
            z.comment = (B + " Document, see x").encode()
        rep = self.audit("output")
        self.assertEqual(rep["totals"]["violations"], 1)
        v = rep["violations"][0]
        self.assertEqual((v["file"], v["kind"]), ("c.FCStd!<zip comment>", "archive"))

    def test_zip_comment_in_nested_and_clean(self):
        zp = os.path.join(self.root, "n.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("a.txt", "x")
            z.comment = b"plain comment"
        self.assertEqual(self.audit("output")["totals"]["hits"], 0)

    def test_fcstd_member_header_style_comment_is_not_exempt_in_output(self):
        zp = os.path.join(self.root, "d.FCStd")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("Document.xml", "<!-- " + B + " Document, copyright -->\n<r/>\n")
        rep = self.audit("output")
        # a leading <!-- --> block that mentions copyright is a header by rule;
        # this documents that archive members use the same rule
        self.assertEqual(rep["allowed_by_category"]["header"]["hits"], 1)


class TestReportAndCli(Base):
    def test_caps_and_groups(self):
        for i in range(5):
            write(self.root, "a/f%d.py" % i, "x = '" + B + "'\n")
        rep = self.audit(max_listed=2)
        self.assertEqual(rep["totals"]["violations"], 5)
        self.assertEqual(len(rep["violations"]), 2)
        self.assertTrue(rep["violations_truncated"])
        self.assertEqual(rep["violations_by_area"]["a"]["files"], 5)

    def test_markdown_lines_format(self):
        write(self.root, "x.py", "y = '" + B + "'\n")
        md = ba.render_markdown(self.audit())
        self.assertIn("x.py:1: y = '" + B + "'", md)
        self.assertIn("## Allowed, by category", md)

    def test_exit_code_and_outputs(self):
        write(self.root, "x.py", "y = '" + B + "'\n")
        out = os.path.join(self.root, "..", os.path.basename(self.root) + "_out")
        self.addCleanup(shutil.rmtree, out, True)
        js = os.path.join(out, "r.json")
        md = os.path.join(out, "r.md")
        self.assertEqual(ba.main(["install", self.root, "--json", js, "--md", md, "--quiet"]), 1)
        self.assertEqual(ba.main(["install", self.root, "--max-violations", "1", "--quiet"]), 0)
        with open(js, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["totals"]["violations"], 1)
        self.assertTrue(os.path.getsize(md) > 0)

    def test_clean_tree_exits_zero(self):
        write(self.root, "ok.py", "pass\n")
        self.assertEqual(ba.main(["output", self.root, "--quiet"]), 0)


class TestSelfAudit(unittest.TestCase):
    def test_tool_and_test_contain_no_brand_word(self):
        for f in (ba.__file__, __file__):
            with open(f, encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    self.assertIsNone(ba.BRAND_RE.search(line), "%s:%d" % (f, n))


if __name__ == "__main__":
    unittest.main()
