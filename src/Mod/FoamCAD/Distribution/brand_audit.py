# SPDX-License-Identifier: LGPL-2.1-or-later
"""Brand audit: find every mention of the upstream product name that is not
on the licensing allowlist (PLAN-018 section 5).

Three modes, one report format:

  source  <tree>   tracked files (``git ls-files``): text, file and folder
                   names, members of zip containers (.FCStd, .zip, .3mf) and
                   - unless ``--no-source-binaries`` - printable strings of
                   tracked binary files (compiled translations etc.)
  install <dir>    an installed tree: names, text files, printable strings
                   (ASCII, UTF-16 LE and BE, >= 6 chars) of every binary file
                   (.dll/.pyd/.exe and the rest), zip members
  output  <dir>    exported files: text, zip containers (.FCStd, .3mf), the
                   JSON chunk of .glb, binary strings

The source never contains the literal brand word: the pattern is assembled
from fragments, so this file passes its own audit.

What counts as a match
----------------------
Case-insensitive.  Two forms:

  compact    the two halves joined, no boundary needed on either side, so
             identifiers such as ``<Brand>Gui``, ``<BRAND>_DIR`` and
             ``lib<brand>`` all hit;
  separated  the two halves split by ONE space, tab, ``_`` or ``-``.  Because
             ordinary English also contains "free" followed by "cad...", the
             separated form is guarded: it must not be preceded by a letter,
             digit or ``-`` (so a longer word or hyphenated compound ending
             in the first half does not hit) and must not be followed by a
             letter (so words such as "cadence" after it do not hit).
             Underscore and hyphen spellings still hit.  The guard is
             documented, not perfect: the plain English phrase (adjective
             followed by the abbreviation) is a hit and must be reworded.

Allowlist (each category is counted separately in the report)
-------------------------------------------------------------
  header          the leading licence/copyright comment block(s) of a source
                  file.  Styles: ``#``, ``//``, ``/* */``, ``<!-- -->``, ``;``,
                  ``rem``/``::``.  A leading block counts when it contains
                  copyright, licence/license, LGPL/GPL or SPDX text; the whole
                  block is allowed.  Up to MAX_HEADER_BLOCKS consecutive
                  qualifying blocks (blank lines between them) are taken,
                  because many files carry an SPDX line block followed by a
                  boxed licence block.  ``#`` lines that are C preprocessor
                  directives are not comments; ``#`` is not a comment marker
                  in Markdown/reStructuredText.
  license         ``LICENSE*``/``LICENCE*``/``NOTICE*``/``COPYING*`` files
                  (not source code with such a name), anything below a
                  ``LICENSES`` folder, and the README section whose heading
                  contains "Origins and licence" (up to the next heading of
                  the same or a higher level; fenced code is ignored).
                  The README section is reported as its own category,
                  ``readme_section``.
  artwork         contents and names of images, ``.qss``, anything below
                  ``Stylesheets`` or ``PreferencePacks``; and any string
                  (quoted literal, tag text, binary string) equal to the stem
                  of an artwork file whose name contains the brand word, or
                  to a resource path ending in such a stem
                  (``:/icons/<stem>.svg``).  Stem comparison is case
                  sensitive.  Accepted forms: a path ending in an artwork
                  extension, a Qt resource path (``:/...``), or a bare
                  lower-case stem that is the whole string literal.  Bare
                  stems are the weakest form, so the most frequent allowed
                  strings are listed in the report for review.
  exception       NAMED_EXCEPTIONS plus any ``--exceptions file.json``
                  entries; each needs a reason.

Exit code is non-zero when the number of violation hits exceeds
``--max-violations`` (default 0).

Stdlib only.  Runs on ordinary CPython.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import fnmatch
import io
import itertools
import json
import os
import re
import struct
import subprocess
import sys
import time
import zipfile

# --------------------------------------------------------------------------
# The match.  Built from fragments so the literal word never appears here.
# --------------------------------------------------------------------------
_A = "fr" + "ee"
_B = "ca" + "d"

BRAND_PATTERN = (
    r"(?:" + _A + _B + r"|(?<![a-z0-9\-])" + _A + r"[ \t_\-]" + _B + r"(?![a-z]))"
)
BRAND_RE = re.compile(BRAND_PATTERN, re.IGNORECASE)
_SEP_RE = re.compile(r"[ \t_\-]")

# Cheap byte-level prefilters (supersets of BRAND_RE).  A file that matches
# none of them cannot contain a hit and is never decoded.
_SEP = r"[ \t_\-]"
PRE_ASCII = re.compile(
    (_A + r"(?:" + _SEP + r")?" + _B).encode("ascii"), re.IGNORECASE)


def _u16(le: bool) -> "re.Pattern[bytes]":
    def lit(chars: str) -> str:
        return "".join((c + r"\x00") if le else (r"\x00" + c) for c in chars)
    sep = (_SEP + r"\x00") if le else (r"\x00" + _SEP)
    return re.compile((lit(_A) + r"(?:" + sep + r")?" + lit(_B)).encode("ascii"),
                      re.IGNORECASE)


PRE_U16LE = _u16(True)
PRE_U16BE = _u16(False)

MIN_STRING = 6
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_HEADER_BLOCKS = 3

# --------------------------------------------------------------------------
# Allowlist data
# --------------------------------------------------------------------------
ART_EXTS = {".svg", ".png", ".ico", ".jpg", ".jpeg", ".gif", ".bmp", ".qss"}
ART_DIRS = {"stylesheets", "preferencepacks"}

LICENSE_NAME_RE = re.compile(r"^(licen[sc]e|notice|copying)(s)?([\-.].*)?$", re.IGNORECASE)
LICENSE_DIRS = {"licenses"}
# Source files that merely have a licence-like name are not licence files.
CODE_EXTS = {
    ".py", ".pyw", ".pyi", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx",
    ".cmake", ".bat", ".cmd", ".ps1", ".sh", ".js", ".ts", ".ui", ".nsi", ".nsh",
    ".json", ".xml", ".toml", ".yml", ".yaml", ".qrc", ".in", ".cs", ".java",
}
README_HEADING_RE = re.compile(r"origins\s+and\s+licen[sc]e", re.IGNORECASE)

ZIP_EXTS = {".fcstd", ".zip", ".3mf", ".fcstd1", ".whl"}

# Named exception files: path is an fnmatch pattern against the path relative
# to the audited tree (forward slashes).  Every entry needs a reason.  An entry
# with a "line" regex excuses only the matching lines of that file.
NAMED_EXCEPTIONS = [
    {
        "path": "src/App/FoamLegacyNames.py",
        "reason": ("Legacy alias map (PLAN-018 D3).  It maps the historic module "
                   "and package names onto the FoamCAD ones so that user "
                   "macros written for the old names keep running.  It is the "
                   "only file allowed to spell them."),
    },
    {
        "path": "src/Mod/FoamCAD/Distribution/branding.xml",
        "reason": ("CopyrightInfo (lines 49-50) is the required LGPL notice: it "
                   "must name the upstream project and its contributors."),
    },
    {
        "path": "src/Mod/FoamCAD/Gui/startpage.py",
        "line": r"modified distribution based on",
        "reason": ("Start page attribution sentence: the licence-required notice naming "
                   "the upstream project (BUG-2273), same text as CopyrightInfo."),
    },
    {
        "path": "src/Mod/FoamCAD/Distribution/license_audit.py",
        "reason": ("Licence inventory: the upstream project is a licence-required "
                   "attribution rule, named with its source URL."),
    },
    {
        "path": "src/Mod/FoamCAD/Distribution/release_evidence.py",
        "reason": "Checks that the shipped notices name the upstream project (licence requirement).",
    },
    {
        "path": "src/Mod/FoamCAD/Test/fc1_distribution_check.py",
        "reason": ("Asserts that CopyrightInfo keeps the required LGPL notice naming "
                   "the upstream project."),
    },
    {
        "path": "src/Mod/FoamCAD/Test/test_brand_audit.py",
        "reason": "Tests of this audit; they need the old name as input data.",
    },
    # Third-party code keeps its own names and file formats.
    {"path": "src/3rdParty/3Dconnexion/*", "reason": "Vendored third-party code; not ours to rename."},
    {"path": "src/3rdParty/OndselSolver/*",
     "reason": "Vendored third-party solver; its ASMT file magic and docs name the upstream project."},
    # Licence header blocks the header detector cannot see (lexer sources).
    {"path": "src/App/Expression.l", "line": r"juergen-riegel|part of the .{7} CAx",
     "reason": "Verbatim licence header (author address and LGPL project line)."},
    {"path": "src/App/Expression.lex.c", "line": r"juergen-riegel|part of the .{7} CAx",
     "reason": "Generated from Expression.l; carries its verbatim licence header."},
    {"path": "src/Main/CMakeLists.txt", "line": r"MAIN_LEGAL_COPYRIGHT",
     "reason": "Executable LegalCopyright resource: required upstream attribution."},
    # Styling kept unchanged (PLAN-018 user constraint): stock preference
    # packs, stylesheet and icon-theme names are keys, not display branding.
    {"path": "src/Gui/Application.cpp", "line": r'QStringLiteral\("\w+"\)\) \{',
     "reason": "Accepts the stock style name stored by the unchanged preference packs."},
    {"path": "src/Gui/StartupProcess.cpp", "line": r'"\w+ (Light|Dark|Classic)(\.qss)?"|icons/\w+-default"',
     "reason": "Stock preference-pack, stylesheet and icon-theme keys (styling kept unchanged)."},
    {"path": "src/Mod/FoamCAD/Distribution/gui_profile/user.cfg",
     "line": r'Name="(Theme|OverlayActiveStyleSheet)">\w+ (Light|Dark|Classic|Overlay\.qss)<',
     "reason": ("BUG-4060 GUI-evidence profile: the stock preference-pack and overlay stylesheet keys "
                "it selects (styling kept unchanged).")},
    {"path": "src/Gui/PreferencePages/*.ui", "line": r":/icons/\w+-default/",
     "reason": "Stock icon-theme path (styling kept unchanged)."},
    {"path": "src/Mod/Start/Gui/ThemeSelectorWidget.cpp", "line": r'"\w+ (Light|Dark|Classic)"',
     "reason": "Stock preference-pack keys (styling kept unchanged)."},
    {"path": "src/Gui/Icons/index.theme", "reason": "Stock icon theme name (artwork kept unchanged)."},
    {"path": "src/Gui/Icons/resource.qrc", "line": r"<file>\w+[\w.-]*</file>|-default",
     "reason": "Stock artwork file names and icon-theme prefix (artwork kept unchanged)."},
    {"path": "src/MacAppBundle/*", "line": r"\w+(-doc|-script)?\.icns",
     "reason": "Stock icon artwork file names (artwork kept unchanged)."},
    {"path": "src/Mod/TechDraw/Gui/*", "line": r"Y14\.5-\w+\.ttf",
     "reason": "Bundled font file name; the font is third-party artwork."},
    {"path": "src/Mod/TechDraw/Gui/Resources/fonts/Y14.5-*.ttf",
     "reason": "Third-party font; its internal family names are part of the font."},
    {"path": "src/MacAppBundle/*.icns", "reason": "Stock icon artwork (artwork kept unchanged)."},
    # Reading legacy data (PLAN-018 D3).
    {"path": "src/Mod/BIM/importers/importIFCHelper.py", "line": r"_LEGACY_PARAMETRIC_PREFIX = ",
     "reason": "Reads IFC property sets written by the upstream program."},
    {"path": "tests/src/App/VRMLObject.cpp", "line": r'std::string\("\w+/\w+\d\.png"\)',
     "reason": "Expected texture paths stored inside the legacy TestVRMLTextures fixture."},
    # Upstream example and test documents: object data inside them names the
    # program that wrote them.  Only header text was rewritten (wave 2 L10).
    {"path": "data/examples/ArchDetail.FCStd", "reason": "Legacy example document object data."},
    {"path": "data/examples/BIMExample.FCStd", "reason": "Legacy example document object data."},
    {"path": "data/examples/draft_test_objects.FCStd", "reason": "Legacy example document object data."},
    {"path": "data/tests/*.FCStd", "reason": "Legacy test fixtures; they prove old documents still open."},
    {"path": "data/tests/*.fcstd", "reason": "Legacy test fixtures; they prove old documents still open."},
    # Licence text (allowed by PLAN-018): fixture NOTICE files must carry the
    # upstream credit, which the licence audit checks for.
    {"path": "src/Mod/FoamCAD/Distribution/lifecycle_matrix.py", "line": r'"NOTICE\.txt": b"FoamCAD ',
     "reason": "Fixture bundle NOTICE carrying the required upstream credit."},
    {"path": "src/Mod/FoamCAD/Test/test_release_lab.py", "line": r'"NOTICE\.txt": b"FoamCAD ',
     "reason": "Fixture bundle NOTICE carrying the required upstream credit."},
    # Verbatim LGPL header boilerplate that the header detector misses
    # (after a leading comment, inside a docstring, or in a header template).
    {"path": "*", "line": r"This file is part of (the )?\w+( CAx development system)?\.|"
                          r"\b\w+ is (free software|distributed in the hope)|License along with \w+[;.]",
     "reason": "Verbatim LGPL licence header lines (licence text is the allowed exception)."},
    # Data-format identifiers kept so existing drawings and templates still read.
    {"path": "src/Mod/Draft/*", "line": r"\b" + _A + _B + r":\w+",
     "reason": "Draft SVG namespace attributes (skip, used, basepoint ...) in existing SVG files."},
    {"path": "src/Mod/TechDraw/*", "line": r"\b" + _A + _B + r":\w+|(xmlns:|namespace )" + _A + _B + r"|title=Svg_Namespace",
     "reason": ("TechDraw SVG namespace: every existing page template marks its fields with "
                "editable/autofill attributes under this namespace URI; it is an identifier, not a link.")},
    {"path": "src/Mod/TechDraw/CSVdata/FillTemplateFields.csv", "line": r'"\w+_drawing"',
     "reason": "Field-name synonym matching older user templates."},
    # ---- Install mode: the staged package (paths relative to the package root).
    # The same allowances as above, at their installed paths.  Stock artwork
    # is compiled into the binaries and *_rc.py modules, so it is matched by
    # its SVG metadata and file names rather than by the files on disk.
    {"path": "*", "line": r"<dc:(title|relation|identifier)>|</dc:title>|<cc:Agent>|rdf:about=|id=\"title\d+\">",
     "reason": "SVG metadata of stock icon artwork embedded in resources (artwork kept unchanged)."},
    {"path": "Mod/*_rc.py", "reason": "Generated Qt resource module: stock SVG artwork stored byte for byte."},
    {"path": "bin/*", "line": r"(^|[^\w])'?[gGt]?" + _A + _B + r"(-doc|splash\d*|about\w*)?(_2x)?(\.png|\.svg)?$|"
                              r":/icons/\w+[\w./-]*|^(Name=)?\w+-default$|Default \w+ icon theme|"
                              r"^\w+ (Light|Dark|Classic)$",
     "reason": "Stock artwork resource names, icon-theme name and preference-pack keys."},
    {"path": "bin/FoamCADGui.dll", "line": r"^" + _A[0].upper() + _A[1:] + _B.upper() + r"$",
     "reason": "Stock style name stored by the unchanged preference packs (setStyle accepts it)."},
    {"path": "Mod/*Gui.pyd", "line": r":/icons/\w+[\w./-]*|^\w+ (Light|Dark|Classic)$|Y14\.5-\w+\.ttf",
     "reason": "Stock artwork resource names, preference-pack keys and the bundled font name."},
    {"path": "Mod/BIM/bimcommands/BimLibrary.py", "line": r":icons/\w+-doc\.png",
     "reason": "Stock artwork resource name."},
    {"path": "bin/FoamCAD*.exe", "line": r"Based on \w+, \(C\) \w+ contributors",
     "reason": "Executable LegalCopyright resource: required upstream attribution."},
    {"path": "bin/branding.xml", "reason": "CopyrightInfo: the required LGPL notice naming the upstream project."},
    {"path": "bin/FoamCADApp.dll", "line": r"^.*$",
     "reason": "Embedded copy of src/App/FoamLegacyNames.py (the legacy alias map)."},
    {"path": "bin/App_tests_run.exe", "line": r"\w+/\w+\d\.png",
     "reason": "Test binary: texture paths inside the legacy TestVRMLTextures fixture."},
    {"path": "bundle-manifest.json", "line": r"PreferencePacks/|Stylesheets/|Y14\.5-\w+\.ttf",
     "reason": "File list naming the stock preference packs, stylesheets and font (styling kept unchanged)."},
    {"path": "data/Mod/TechDraw/Resources/fonts/Y14.5-*.ttf",
     "reason": "Third-party font; its internal family names are part of the font."},
    {"path": "data/Mod/TechDraw/CSVdata/FillTemplateFields.csv", "line": r'"\w+_drawing"',
     "reason": "Field-name synonym matching older user templates."},
    {"path": "Mod/BIM/importers/importIFCHelper.py", "line": r"_LEGACY_PARAMETRIC_PREFIX = ",
     "reason": "Reads IFC property sets written by the upstream program."},
    {"path": "Mod/Draft/*", "line": r"\b" + _A + _B + r":\w+",
     "reason": "Draft SVG namespace attributes in existing SVG files."},
    {"path": "Mod/TechDraw/*", "line": r"\b" + _A + _B + r":\w+|(xmlns:|namespace )" + _A + _B + r"|title=Svg_Namespace",
     "reason": "TechDraw SVG namespace used by every existing page template; an identifier, not a link."},
    {"path": "Mod/FoamCAD/Distribution/license_audit.py", "reason": "Licence inventory: required upstream attribution rule."},
    {"path": "Mod/FoamCAD/Distribution/lifecycle_matrix.py", "line": r'"NOTICE\.txt": b"FoamCAD ',
     "reason": "Fixture bundle NOTICE carrying the required upstream credit."},
    {"path": "Mod/FoamCAD/Test/test_release_lab.py", "line": r'"NOTICE\.txt": b"FoamCAD ',
     "reason": "Fixture bundle NOTICE carrying the required upstream credit."},
    {"path": "Mod/FoamCAD/Test/fc1_distribution_check.py",
     "reason": "Asserts that CopyrightInfo keeps the required LGPL notice naming the upstream project."},
]

HEADER_WORDS_RE = re.compile(r"copyright|licen[sc]e|lgpl|gpl|spdx", re.IGNORECASE)
_C_DIRECTIVE_RE = re.compile(
    r"#(include|define|if|ifdef|ifndef|else|elif|endif|pragma|undef|error|warning|line|import)\b")
_REM_RE = re.compile(r"(@?rem\b|::)", re.IGNORECASE)
_TOKEN_DELIMS = frozenset(" \t\"'<>()[]{},;=|`")

CATEGORIES = ("header", "license", "readme_section", "artwork", "artwork_string",
              "exception")


# --------------------------------------------------------------------------
# Header block detection
# --------------------------------------------------------------------------
def _block_end(lines, i, ext):
    """End (exclusive) of the comment block starting at line i, or None."""
    first = lines[i].lstrip()
    if first.startswith("/*"):
        j = i
        rest = first[2:]
        while True:
            if "*/" in rest:
                return j + 1
            j += 1
            if j >= len(lines):
                return j
            rest = lines[j]
    if first.startswith("<!--"):
        j = i
        rest = first[4:]
        while True:
            if "-->" in rest:
                return j + 1
            j += 1
            if j >= len(lines):
                return j
            rest = lines[j]
    if first.startswith("//"):
        j = i
        while j < len(lines) and lines[j].lstrip().startswith("//"):
            j += 1
        return j
    if first.startswith("#") and ext not in (".md", ".markdown", ".rst"):
        j = i
        while (j < len(lines) and lines[j].lstrip().startswith("#")
               and not _C_DIRECTIVE_RE.match(lines[j].lstrip())):
            j += 1
        return j if j > i else None
    if first.startswith(";"):
        j = i
        while j < len(lines) and lines[j].lstrip().startswith(";"):
            j += 1
        return j
    if _REM_RE.match(first):
        j = i
        while j < len(lines) and _REM_RE.match(lines[j].lstrip()):
            j += 1
        return j
    return None


def header_line_set(lines, ext):
    """0-based indexes of lines inside the leading licence/copyright block(s)."""
    n = len(lines)
    i = 0
    # prelude that is not a comment: XML declaration, DOCTYPE, '@echo off'
    while i < n:
        s = lines[i].strip()
        if (not s or s.startswith("<?xml") or s.lower().startswith("<!doctype")
                or s.lower() == "@echo off"):
            i += 1
        else:
            break
    out = set()
    blocks = 0
    while i < n and blocks < MAX_HEADER_BLOCKS:
        end = _block_end(lines, i, ext)
        if end is None or end <= i:
            break
        if not HEADER_WORDS_RE.search("\n".join(lines[i:end])):
            break
        out.update(range(i, end))
        blocks += 1
        i = end
        while i < n and not lines[i].strip():
            i += 1
    return out


def readme_section_lines(lines):
    """0-based indexes inside the 'Origins and licence' README section."""
    out = set()
    fence = False
    cur_level = None
    for idx, line in enumerate(lines):
        s = line.lstrip()
        if s.startswith("```") or s.startswith("~~~"):
            fence = not fence
            if cur_level is not None:
                out.add(idx)
            continue
        if not fence:
            m = re.match(r"(#{1,6})\s+(.*)$", s)
            if m:
                level = len(m.group(1))
                if cur_level is not None and level <= cur_level:
                    cur_level = None
                if cur_level is None and README_HEADING_RE.search(m.group(2)):
                    cur_level = level
        if cur_level is not None:
            out.add(idx)
    return out


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def area_of(rel: str) -> str:
    rel = rel.split("!", 1)[0]
    parts = [p for p in rel.split("/") if p]
    if not parts:
        return "(root)"
    if len(parts) == 1:
        return "(root)"
    if parts[0] == "src" and parts[1] == "Mod" and len(parts) >= 4:
        return "/".join(parts[:3])
    if parts[0] == "src" and len(parts) >= 3:
        return "/".join(parts[:2])
    if parts[0] in ("Mod", "Ext", "lib", "bin") and len(parts) >= 3:
        return "/".join(parts[:2])
    return parts[0]


def ext_of(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    if "." not in base:
        return "(none)"
    return "." + base.rsplit(".", 1)[1].lower()


def _excerpt(line: str, m_start: int, width: int = 160) -> str:
    s = line.strip()
    if len(s) <= width:
        return s
    off = line.find(s[:1]) if s else 0
    pos = max(0, m_start - off)
    lo = max(0, pos - width // 2)
    return ("..." if lo else "") + s[lo:lo + width] + "..."


class Audit:
    def __init__(self, mode, tree, exceptions=None, max_listed=1000,
                 binary_strings=True):
        self.mode = mode
        self.tree = tree
        self.exceptions = list(NAMED_EXCEPTIONS) + list(exceptions or [])
        for e in self.exceptions:
            if not e.get("path") or not e.get("reason"):
                raise ValueError("every named exception needs a path and a reason: %r" % (e,))
        self.max_listed = max_listed
        self.binary_strings = binary_strings
        self.stems = set()
        # counters
        self.files_scanned = 0
        self.files_with_hits = set()
        self.skipped = collections.Counter()
        self.hits = 0
        self.lines = 0
        self.forms = collections.Counter()
        self.allowed = {c: {"hits": 0, "lines": 0, "files": set()} for c in CATEGORIES}
        self.v_hits = 0
        self.v_lines = 0
        self.by_area = {}
        self.by_ext = {}
        self.by_kind = {}
        self.violations = []
        self.art_strings = collections.Counter()

    # ---- classification ------------------------------------------------
    def file_cat(self, rel: str):
        """File-level allowlist category for a path, or None."""
        low = rel.lower()
        for e in self.exceptions:
            if "line" not in e and fnmatch.fnmatchcase(rel, e["path"]):
                return "exception"
        parts = low.split("/")
        base = parts[-1]
        ext = ext_of(base)
        if ext in ART_EXTS or any(p in ART_DIRS for p in parts[:-1]):
            return "artwork"
        if any(p in LICENSE_DIRS for p in parts[:-1]):
            return "license"
        if LICENSE_NAME_RE.match(base) and ext not in CODE_EXTS:
            return "license"
        return None

    def dir_cat(self, rel: str):
        parts = rel.lower().split("/")
        for e in self.exceptions:
            if "line" not in e and fnmatch.fnmatchcase(rel, e["path"]):
                return "exception"
        if any(p in ART_DIRS for p in parts):
            return "artwork"
        if any(p in LICENSE_DIRS for p in parts):
            return "license"
        return None

    def collect_stems(self, rels):
        for rel in rels:
            base = rel.rsplit("/", 1)[-1]
            if not BRAND_RE.search(base):
                continue
            parts = rel.lower().split("/")
            ext = ext_of(base)
            if ext in ART_EXTS or any(p in ART_DIRS for p in parts[:-1]):
                stem = base.rsplit(".", 1)[0] if "." in base else base
                self.stems.add(stem)

    def art_token_ok(self, s: str, lo: int = 0, hi: int = None) -> bool:
        """Is s[lo:hi] an artwork reference?  A path-like token (has a slash,
        a colon or an artwork extension) may sit anywhere; a bare stem only
        counts when it is the whole string: quote/angle bracket on both
        sides, or the whole string."""
        if not self.stems:
            return False
        if hi is None:
            hi = len(s)
        t = s[lo:hi].strip()
        if "://" in t:
            return False                     # a URL is not a resource name
        base = re.split(r"[/\:]", t)[-1]
        if "." in base and ext_of(base) in ART_EXTS:
            return base.rsplit(".", 1)[0] in self.stems
        if t.startswith(":") and base in self.stems:
            return True                      # Qt resource path, no extension
        # bare stem: must be the whole string, and lower-case (an icon id);
        # a capitalised stem would let the product name in prose through
        if t != s[lo:hi] or t not in self.stems or t != t.lower():
            return False
        before = s[lo - 1] if lo > 0 else None
        after = s[hi] if hi < len(s) else None
        return before in (None, '"', "'", ">") and after in (None, '"', "'", "<")

    # ---- sink ----------------------------------------------------------
    def emit(self, file, loc, kind, excerpt, cats, forms):
        """One reporting line with several matches. cats: category or None each."""
        n = len(cats)
        self.hits += n
        self.lines += 1
        for f in forms:
            self.forms[f] += 1
        self.files_with_hits.add(file)
        seen = set()
        viol = 0
        for c in cats:
            if c is None:
                viol += 1
            else:
                a = self.allowed[c]
                a["hits"] += 1
                a["files"].add(file)
                if c not in seen:
                    a["lines"] += 1
                    seen.add(c)
        if viol:
            self.v_hits += viol
            self.v_lines += 1
            area = area_of(file)
            ext = ext_of(file.split("!", 1)[0])
            for table, key in ((self.by_area, area), (self.by_ext, ext), (self.by_kind, kind)):
                d = table.setdefault(key, {"hits": 0, "lines": 0, "files": set()})
                d["hits"] += viol
                d["lines"] += 1
                d["files"].add(file)
            if len(self.violations) < self.max_listed:
                self.violations.append({"file": file, "loc": loc, "kind": kind,
                                        "hits": viol, "excerpt": excerpt})

    # ---- names ---------------------------------------------------------
    def scan_name(self, rel, is_dir, kind="path", cat_override=None):
        base = rel.rsplit("/", 1)[-1]
        ms = list(BRAND_RE.finditer(base))
        if not ms:
            return
        cat = cat_override or (self.dir_cat(rel) if is_dir else self.file_cat(rel))
        forms = ["separated" if _SEP_RE.search(m.group()) else "compact" for m in ms]
        self.emit(rel + ("/" if is_dir else ""), "name", kind, rel, [cat] * len(ms), forms)

    # ---- content -------------------------------------------------------
    def scan_text(self, display, text, kind, ext, base, fcat):
        ms = list(BRAND_RE.finditer(text))
        if not ms:
            return
        lines = text.split("\n")
        offs = [0] + list(itertools.accumulate(len(l) + 1 for l in lines))
        header = readme = ()
        if fcat is None:
            header = header_line_set(lines, ext)
            if base.lower().startswith("readme") and ext in (".md", ".markdown"):
                readme = readme_section_lines(lines)
        line_exc = [re.compile(e["line"]) for e in self.exceptions
                    if "line" in e and fnmatch.fnmatchcase(display, e["path"])]
        per_line = collections.OrderedDict()
        for m in ms:
            li = bisect.bisect_right(offs, m.start()) - 1
            per_line.setdefault(li, []).append(m)
        for li, mlist in per_line.items():
            line = lines[li]
            cats = []
            forms = []
            for m in mlist:
                forms.append("separated" if _SEP_RE.search(m.group()) else "compact")
                if fcat:
                    cats.append(fcat)
                elif li in header:
                    cats.append("header")
                elif li in readme:
                    cats.append("readme_section")
                elif any(rx.search(line) for rx in line_exc):
                    cats.append("exception")
                else:
                    col = m.start() - offs[li]
                    lo = col
                    while lo > 0 and line[lo - 1] not in _TOKEN_DELIMS:
                        lo -= 1
                    hi = m.end() - offs[li]
                    while hi < len(line) and line[hi] not in _TOKEN_DELIMS:
                        hi += 1
                    tok = line[lo:hi]
                    if self.art_token_ok(line, lo, hi):
                        cats.append("artwork_string")
                        self.art_strings[tok] += 1
                    else:
                        cats.append(None)
            first = mlist[0].start() - offs[li]
            self.emit(display, li + 1, kind, _excerpt(line, first), cats, forms)

    def scan_binary_strings(self, display, data, kind, fcat):
        runs = {}
        for pat, enc in ((PRE_ASCII, "ascii"), (PRE_U16LE, "le"), (PRE_U16BE, "be")):
            for m in pat.finditer(data):
                s, e = m.start(), m.end()
                if enc == "ascii":
                    while s > 0 and e - s < 8192 and 0x20 <= data[s - 1] <= 0x7e:
                        s -= 1
                    while e < len(data) and e - s < 8192 and 0x20 <= data[e] <= 0x7e:
                        e += 1
                    text = data[s:e].decode("ascii")
                elif enc == "le":
                    while s >= 2 and 0x20 <= data[s - 2] <= 0x7e and data[s - 1] == 0:
                        s -= 2
                    while e + 1 < len(data) and 0x20 <= data[e] <= 0x7e and data[e + 1] == 0:
                        e += 2
                    text = data[s:e].decode("utf-16-le", "replace")
                else:
                    while s >= 2 and data[s - 2] == 0 and 0x20 <= data[s - 1] <= 0x7e:
                        s -= 2
                    while e + 1 < len(data) and data[e] == 0 and 0x20 <= data[e + 1] <= 0x7e:
                        e += 2
                    text = data[s:e].decode("utf-16-be", "replace")
                if len(text) >= MIN_STRING:
                    runs[(s, e, enc)] = text
        line_exc = [re.compile(e["line"]) for e in self.exceptions
                    if "line" in e and fnmatch.fnmatchcase(display, e["path"])]
        prev_end = -1
        for (s, e, enc), text in sorted(runs.items()):
            # a UTF-16 LE string also matches the BE prefilter one byte
            # shifted (and vice versa): keep the first of overlapping runs
            if s < prev_end:
                continue
            prev_end = e
            ms = list(BRAND_RE.finditer(text))
            if not ms:
                continue
            forms = ["separated" if _SEP_RE.search(m.group()) else "compact" for m in ms]
            cats = []
            for m in ms:
                if fcat:
                    cats.append(fcat)
                    continue
                if any(rx.search(text) for rx in line_exc):
                    # a binary string run counts as one line
                    cats.append("exception")
                    continue
                lo, hi = m.start(), m.end()
                while lo > 0 and text[lo - 1] not in _TOKEN_DELIMS:
                    lo -= 1
                while hi < len(text) and text[hi] not in _TOKEN_DELIMS:
                    hi += 1
                if self.art_token_ok(text) or self.art_token_ok(text, lo, hi):
                    cats.append("artwork_string")
                    self.art_strings[text[lo:hi]] += 1
                else:
                    cats.append(None)
            self.emit(display, "@0x%x" % s, kind, _excerpt(text, ms[0].start(), 120), cats, forms)

    def scan_blob(self, display, data, kind, name, fcat):
        """Scan raw bytes.  kind is the kind to report for text hits."""
        if not (PRE_ASCII.search(data) or PRE_U16LE.search(data) or PRE_U16BE.search(data)):
            return
        base = name.rsplit("/", 1)[-1]
        ext = ext_of(base)
        text = None
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            try:
                text = data.decode("utf-16")
            except UnicodeDecodeError:
                text = None
        elif b"\x00" not in data[:8192]:
            text = data.decode("utf-8-sig", "replace")
        if text is not None:
            self.scan_text(display, text, kind, ext, base, fcat)
        elif self.binary_strings:
            self.scan_binary_strings(display, data, "archive" if kind == "archive" else "binary", fcat)
        else:
            self.skipped["binary_not_scanned"] += 1

    def scan_zip(self, display, data, fcat, depth=0):
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            self.skipped["bad_zip"] += 1
            return False
        with zf:
            if zf.comment:
                # saved documents carry text in the archive comment; a
                # member-only scan would miss it
                self.scan_blob(display + "!<zip comment>", zf.comment, "archive",
                               "zip-comment.txt", fcat)
            for info in zf.infolist():
                member = info.filename
                mdisp = display + "!" + member
                is_dir = member.endswith("/")
                mname = member.rstrip("/")
                mcat = fcat or self.file_cat(mname)
                self.scan_name_archive(mdisp, mname, mcat)
                if is_dir or info.file_size > MAX_FILE_BYTES:
                    continue
                try:
                    blob = zf.read(info)
                except Exception:  # corrupt/encrypted member
                    self.skipped["unreadable_member"] += 1
                    continue
                if ext_of(mname) in ZIP_EXTS and depth < 2 and blob[:2] == b"PK":
                    if self.scan_zip(mdisp, blob, mcat, depth + 1):
                        continue
                self.scan_blob(mdisp, blob, "archive", mname, mcat)
        return True

    def scan_name_archive(self, mdisp, mname, mcat):
        base = mname.rsplit("/", 1)[-1]
        ms = list(BRAND_RE.finditer(base))
        if ms:
            forms = ["separated" if _SEP_RE.search(m.group()) else "compact" for m in ms]
            self.emit(mdisp, "name", "archive", mname, [mcat] * len(ms), forms)

    def scan_glb(self, display, data, fcat):
        if len(data) >= 20 and data[:4] == b"glTF":
            clen, ctype = struct.unpack("<I4s", data[12:20])
            if ctype == b"JSON":
                self.scan_blob(display, data[20:20 + clen], "text", "scene.json", fcat)
                return
        self.scan_blob(display, data, "text", "scene.glb", fcat)

    def scan_file(self, abs_path, rel):
        try:
            size = os.path.getsize(abs_path)
        except OSError:
            self.skipped["unreadable"] += 1
            return
        if size > MAX_FILE_BYTES:
            self.skipped["too_large"] += 1
            return
        try:
            with open(abs_path, "rb") as fh:
                data = fh.read()
        except OSError:
            self.skipped["unreadable"] += 1
            return
        self.files_scanned += 1
        fcat = self.file_cat(rel)
        ext = ext_of(rel)
        if ext in ZIP_EXTS and data[:2] == b"PK":
            if self.scan_zip(rel, data, fcat):
                return
        if ext == ".glb":
            self.scan_glb(rel, data, fcat)
            return
        self.scan_blob(rel, data, "text", rel, fcat)

    # ---- drivers -------------------------------------------------------
    def run_source(self):
        out = subprocess.run(["git", "-C", self.tree, "ls-files", "-z"],
                             capture_output=True, check=True)
        rels = [p.decode("utf-8", "surrogateescape") for p in out.stdout.split(b"\0") if p]
        files = [r for r in rels if os.path.isfile(os.path.join(self.tree, r))]
        self.skipped["tracked_not_regular_file"] = len(rels) - len(files)
        self.collect_stems(files)
        dirs = set()
        for r in files:
            d = r.rsplit("/", 1)[0] if "/" in r else ""
            while d:
                if d in dirs:
                    break
                dirs.add(d)
                d = d.rsplit("/", 1)[0] if "/" in d else ""
        for d in sorted(dirs):
            self.scan_name(d, True)
        for r in files:
            self.scan_name(r, False)
            self.scan_file(os.path.join(self.tree, r), r)

    def run_walk(self):
        entries = []
        dirs = []
        for root, dnames, fnames in os.walk(self.tree):
            relroot = os.path.relpath(root, self.tree).replace(os.sep, "/")
            if relroot == ".":
                relroot = ""
            for d in dnames:
                dirs.append((relroot + "/" + d) if relroot else d)
            for f in fnames:
                entries.append(((relroot + "/" + f) if relroot else f, os.path.join(root, f)))
        self.collect_stems([r for r, _ in entries])
        for d in sorted(dirs):
            self.scan_name(d, True)
        for rel, ab in entries:
            self.scan_name(rel, False)
            self.scan_file(ab, rel)

    # ---- report --------------------------------------------------------
    def report(self, elapsed):
        def tab(t):
            return {k: {"hits": v["hits"], "lines": v["lines"], "files": len(v["files"])}
                    for k, v in sorted(t.items(), key=lambda kv: -kv[1]["hits"])}
        allowed_total = sum(a["hits"] for a in self.allowed.values())
        return {
            "tool": "brand_audit",
            "mode": self.mode,
            "tree": self.tree,
            "elapsed_s": round(elapsed, 1),
            "files_scanned": self.files_scanned,
            "files_with_hits": len(self.files_with_hits),
            "skipped": dict(self.skipped),
            "totals": {
                "hits": self.hits,
                "lines": self.lines,
                "allowed": allowed_total,
                "violations": self.v_hits,
                "violation_lines": self.v_lines,
                "forms": dict(self.forms),
            },
            "allowed_by_category": {c: {"hits": a["hits"], "lines": a["lines"],
                                        "files": len(a["files"])}
                                    for c, a in self.allowed.items()},
            "violations_by_area": tab(self.by_area),
            "violations_by_extension": tab(self.by_ext),
            "violations_by_kind": tab(self.by_kind),
            "violations": self.violations,
            "violations_truncated": self.v_lines > len(self.violations),
            "artwork_stems": sorted(self.stems),
            "top_artwork_strings": self.art_strings.most_common(50),
            "named_exceptions": self.exceptions,
        }


def run_audit(mode, tree, exceptions=None, max_listed=1000, binary_strings=None):
    tree = os.path.abspath(tree)
    if not os.path.isdir(tree):
        raise SystemExit("not a directory: %s" % tree)
    if binary_strings is None:
        binary_strings = True
    a = Audit(mode, tree, exceptions, max_listed, binary_strings)
    t0 = time.time()
    if mode == "source":
        a.run_source()
    else:
        a.run_walk()
    return a.report(time.time() - t0)


def render_markdown(rep, max_lines=50):
    t = rep["totals"]
    o = []
    o.append("# Brand audit: %s mode" % rep["mode"])
    o.append("")
    o.append("- tree: `%s`" % rep["tree"])
    o.append("- files scanned: %d (with hits: %d), %.1f s" %
             (rep["files_scanned"], rep["files_with_hits"], rep["elapsed_s"]))
    if rep["skipped"]:
        o.append("- skipped: " + ", ".join("%s=%d" % kv for kv in sorted(rep["skipped"].items())))
    o.append("")
    o.append("## Totals")
    o.append("")
    o.append("| | hits | lines |")
    o.append("|---|---:|---:|")
    o.append("| all matches | %d | %d |" % (t["hits"], t["lines"]))
    o.append("| allowed | %d | |" % t["allowed"])
    o.append("| **violations** | **%d** | **%d** |" % (t["violations"], t["violation_lines"]))
    o.append("")
    o.append("Forms: " + ", ".join("%s=%d" % kv for kv in sorted(t["forms"].items())))
    o.append("")
    o.append("## Allowed, by category")
    o.append("")
    o.append("| category | hits | lines | files |")
    o.append("|---|---:|---:|---:|")
    for c, v in rep["allowed_by_category"].items():
        o.append("| %s | %d | %d | %d |" % (c, v["hits"], v["lines"], v["files"]))
    for title, key, lim in (("Violations by area", "violations_by_area", 40),
                            ("Violations by extension", "violations_by_extension", 30),
                            ("Violations by kind", "violations_by_kind", 10)):
        o.append("")
        o.append("## " + title)
        o.append("")
        o.append("| key | hits | lines | files |")
        o.append("|---|---:|---:|---:|")
        for k, v in list(rep[key].items())[:lim]:
            o.append("| `%s` | %d | %d | %d |" % (k, v["hits"], v["lines"], v["files"]))
    o.append("")
    o.append("## Violation lines (first %d of %d listed)" % (
        min(max_lines, len(rep["violations"])), t["violation_lines"]))
    o.append("")
    o.append("```")
    for v in rep["violations"][:max_lines]:
        o.append("%s:%s: %s" % (v["file"], v["loc"], v["excerpt"]))
    o.append("```")
    if rep["top_artwork_strings"]:
        o.append("")
        o.append("## Most frequent artwork strings allowed (review)")
        o.append("")
        for s, n in rep["top_artwork_strings"][:15]:
            o.append("- `%s` x%d" % (s, n))
    return "\n".join(o) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("mode", choices=("source", "install", "output"))
    ap.add_argument("tree")
    ap.add_argument("--json", help="write the full report as JSON")
    ap.add_argument("--md", help="write the Markdown summary")
    ap.add_argument("--max-violations", type=int, default=0,
                    help="exit non-zero when violation hits exceed this (default 0)")
    ap.add_argument("--max-listed", type=int, default=1000,
                    help="violation lines kept in the JSON (counts are always complete)")
    ap.add_argument("--max-lines", type=int, default=50,
                    help="violation lines printed in the Markdown")
    ap.add_argument("--exceptions", help="JSON list of {path, reason} named exceptions")
    ap.add_argument("--no-source-binaries", action="store_true",
                    help="source mode: skip strings in tracked binary files")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    extra = None
    if args.exceptions:
        with open(args.exceptions, encoding="utf-8") as fh:
            extra = json.load(fh)
    bs = not (args.mode == "source" and args.no_source_binaries)
    rep = run_audit(args.mode, args.tree, extra, args.max_listed, bs)
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, indent=1)
    md = render_markdown(rep, args.max_lines)
    if args.md:
        os.makedirs(os.path.dirname(os.path.abspath(args.md)), exist_ok=True)
        with open(args.md, "w", encoding="utf-8") as fh:
            fh.write(md)
    if not args.quiet:
        sys.stdout.write(md)
    return 1 if rep["totals"]["violations"] > args.max_violations else 0


if __name__ == "__main__":
    sys.exit(main())
