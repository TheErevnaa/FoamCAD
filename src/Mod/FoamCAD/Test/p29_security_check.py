# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 W0-a: hostile documents must not resolve external input or write outside their folders.

Every case builds its hostile file in a fresh temp folder from a document this check saves itself,
opens it, and checks that nothing was resolved or written where it must not be:

  xxe_external_dtd       Document.xml names an external DTD that declares an entity used in a Label
                         (Base/Reader.cpp: external DTD loading off, 7d1b8f5806)
  xxe_parameter_entity   the internal subset pulls the same declaration in through a parameter entity
                         (Base/Reader.cpp: default entity resolution off, 7d1b8f5806)
  include_dotdot         a PropertyFileIncluded names "../<marker>" (App/PropertyFile.cpp, f19b18b7d9)
  include_backslash      the same with "..\\<marker>"
  zipslip_vrml           a VRML resource named "<object>/../../<marker>" (App/VRMLObject.cpp with
                         FileInfo::safeArchiveEntryPath, 6860539487 + 995a40179e + 5cfbdc88ec)
  loadfile_doc_quote     FoamApp.loadFile() with a document name that closes the quote and runs code
                         (App/ApplicationPy.cpp repr() quoting, 0061953691)
  loadfile_path_quote    FoamApp.loadFile() with a quote and spaces in the file name

An escaped file would land beside the document's transient folder (its parent) or in the app temp
folder; both are checked for every marker, and the temp folder of the check must hold only the
files the check wrote. Prints [PASS]/[FAIL] lines. Run with FoamCADCmd (run_checks.py); like every
FoamCADCmd script it runs as a module named after the file, so the code is at top level.
"""
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import FoamApp

SECRET = "P29_ENTITY_RESOLVED"
_failures = []
_passes = 0
_root = Path(tempfile.mkdtemp(prefix="p29_security_"))
_written = set()  # files this check itself put in _root


def report(name, ok, detail):
    global _passes
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)
    if ok:
        _passes += 1
    else:
        _failures.append(name)


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.write_bytes(data)
    _written.add(path.resolve())
    return path


def rewrite_fcstd(src, dst, edit_xml, rename=None):
    """Copy an FCStd, passing Document.xml through edit_xml and renaming entries per `rename`."""
    rename = rename or {}
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            name = info.filename
            if name == "Document.xml":
                data = edit_xml(data.decode("utf-8")).encode("utf-8")
            entry = zipfile.ZipInfo(rename.get(name, name), date_time=info.date_time)
            entry.filename = rename.get(name, name)  # ZipInfo turns os.sep into "/"; keep the hostile name
            zout.writestr(entry, data)
    _written.add(Path(dst).resolve())
    return Path(dst)


def save_base(name, build):
    """Save a fresh document built by `build(doc)` into _root and return its path."""
    doc = FoamApp.newDocument(name)
    try:
        build(doc)
        doc.recompute()
        path = _root / f"{name}.FCStd"
        doc.saveAs(str(path))
    finally:
        FoamApp.closeDocument(doc.Name)
    _written.add(path.resolve())
    return path


def open_hostile(path):
    """(document or None, error text). A refusal to open is an acceptable outcome."""
    before = set(FoamApp.listDocuments())
    try:
        doc = FoamApp.openDocument(str(path))
        return doc, ""
    except Exception as exc:  # the reader may reject the file outright
        for name in set(FoamApp.listDocuments()) - before:
            FoamApp.closeDocument(name)
        return None, f"{type(exc).__name__}: {exc}"


def escape_dirs(doc):
    dirs = {Path(FoamApp.getTempPath())}
    if doc is not None and doc.TransientDir:
        transient = Path(doc.TransientDir)
        dirs.add(transient.parent)
        dirs.add(transient.parent.parent)
    return dirs


def escaped(doc, marker):
    """Paths outside the document's own folders where `marker` turned up (removed when found)."""
    hits = []
    for folder in escape_dirs(doc):
        candidate = folder / marker
        if candidate.exists():
            hits.append(str(candidate))
            try:
                candidate.unlink()
            except OSError:
                pass
    return hits


def close(doc):
    if doc is not None and doc.Name in FoamApp.listDocuments():
        FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ XXE


def _label_doc(doc):
    doc.addObject("App::FeaturePython", "Probe").Label = "P29LabelSlot"


label_base = save_base("P29Label", _label_doc)
dtd = write(_root / "p29_leak.dtd", f'<!ENTITY p29leak "{SECRET}">\n')


def _with_doctype(doctype):
    def edit(xml):
        assert 'value="P29LabelSlot"' in xml, "saved Label not found"
        xml = xml.replace('value="P29LabelSlot"', 'value="&p29leak;"', 1)
        return xml.replace("<Document ", doctype + "\n<Document ", 1)
    return edit


for case, doctype in (
    ("xxe_external_dtd", f'<!DOCTYPE Document SYSTEM "{dtd.as_uri()}">'),
    ("xxe_parameter_entity",
     f'<!DOCTYPE Document [<!ENTITY % p29ext SYSTEM "{dtd.as_uri()}"> %p29ext;]>'),
):
    hostile = rewrite_fcstd(label_base, _root / f"{case}.FCStd", _with_doctype(doctype))
    doc, error = open_hostile(hostile)
    try:
        if doc is None:
            report(case, True, f"open refused ({error.splitlines()[0][:120] if error else 'no error'})")
        else:
            labels = [o.Label for o in doc.Objects]
            ok = not any(SECRET in label for label in labels)
            report(case, ok, f"opened; labels {labels} {'hold' if not ok else 'do not hold'} the DTD entity")
    finally:
        close(doc)


# ------------------------------------------------------------------ ../ in an included file


def _include_doc(doc):
    holder = doc.addObject("App::FeaturePython", "Holder")
    holder.addProperty("App::PropertyFileIncluded", "File")
    holder.File = str(write(_root / "payload.txt", "P29 payload\n"))


include_base = save_base("P29Include", _include_doc)
with zipfile.ZipFile(include_base) as z:
    _included = re.search(r'<FileIncluded file="([^"]+)"/>', z.read("Document.xml").decode("utf-8"))
if not _included:
    report("include_setup", False, "saved document has no <FileIncluded file=...> entry")
else:
    stored = _included.group(1)
    for case, hostile_name, marker in (
        ("include_dotdot", "../p29_include_marker.txt", "p29_include_marker.txt"),
        ("include_backslash", "..\\p29_include_bs_marker.txt", "p29_include_bs_marker.txt"),
    ):
        hostile = rewrite_fcstd(
            include_base,
            _root / f"{case}.FCStd",
            lambda xml, n=hostile_name: xml.replace(
                f'<FileIncluded file="{stored}"/>', f'<FileIncluded file="{n}"/>', 1),
            rename={stored: hostile_name},
        )
        doc, error = open_hostile(hostile)
        try:
            hits = escaped(doc, marker)
            value = ""
            if doc is not None and doc.getObject("Holder") is not None:
                value = doc.getObject("Holder").File or ""
            ok = not hits and marker not in os.path.basename(value)
            report(case, ok, f"escaped to {hits}" if hits else
                   f"no file outside the transient folder; File={value!r}"
                   + (f"; open refused ({error[:80]})" if doc is None else ""))
        finally:
            close(doc)


# ------------------------------------------------------------------ ZipSlip in a VRML resource


vrml_base = save_base("P29Vrml", lambda doc: doc.addObject("App::VRMLObject", "Vrml"))
_zipslip_marker = "p29_zipslip_marker.txt"
_zipslip_entry = f"Vrml/../../{_zipslip_marker}"


def _vrml_edit(xml):
    block = re.compile(r'(<Property name="Resources" type="App::PropertyStringList"[^>]*>\s*)'
                       r'<StringList count="0">\s*</StringList>')
    assert block.search(xml), "saved Resources list not found"
    return block.sub(lambda m: m.group(1) + '<StringList count="1">\n<String value="%s"/>\n</StringList>'
                     % _zipslip_entry, xml, count=1)


with zipfile.ZipFile(vrml_base) as z:
    _names = z.namelist()
hostile = _root / "zipslip_vrml.FCStd"
with zipfile.ZipFile(vrml_base) as zin, zipfile.ZipFile(hostile, "w", zipfile.ZIP_DEFLATED) as zout:
    for name in _names:
        data = zin.read(name)
        if name == "Document.xml":
            data = _vrml_edit(data.decode("utf-8")).encode("utf-8")
        zout.writestr(name, data)
    zout.writestr(zipfile.ZipInfo(_zipslip_entry), b"P29 zip slip\n")
_written.add(hostile.resolve())
doc, error = open_hostile(hostile)
try:
    hits = escaped(doc, _zipslip_marker)
    report("zipslip_vrml", not hits, f"escaped to {hits}" if hits else
           "no file outside the transient folder" + (f"; open refused ({error[:80]})" if doc is None else ""))
finally:
    close(doc)


# ------------------------------------------------------------------ quotes in loadFile() arguments


probe_dir = _root / "probe"
write(probe_dir / "p29_probe_importer.py",
      "calls = []\n\n\ndef insert(path, doc):\n    calls.append((path, doc))\n")
sys.path.insert(0, str(probe_dir))
import p29_probe_importer  # noqa: E402

injected = _root / "p29_injected_marker.txt"
hostile_doc = "x');open(%r,'w').close()#" % str(injected)
plain = write(_root / "plain.txt", "P29\n")
try:
    FoamApp.loadFile(str(plain), hostile_doc, "p29_probe_importer")
    error = ""
except Exception as exc:
    error = f"{type(exc).__name__}: {exc}"
ran = injected.exists()
got = p29_probe_importer.calls[-1] if p29_probe_importer.calls else None
report("loadfile_doc_quote", not ran and got == (str(plain), hostile_doc),
       "injected code ran" if ran else f"insert() got {got!r}" + (f" ({error[:80]})" if error else ""))

quoted = write(_root / "it's a \\ name.txt" if os.name != "nt" else _root / "it's a name.txt", "P29\n")
try:
    FoamApp.loadFile(str(quoted), "Doc", "p29_probe_importer")
    error = ""
except Exception as exc:
    error = f"{type(exc).__name__}: {exc}"
got = p29_probe_importer.calls[-1] if p29_probe_importer.calls else None
report("loadfile_path_quote", got == (str(quoted), "Doc"),
       f"insert() got {got!r}" + (f" ({error[:80]})" if error else ""))
sys.path.remove(str(probe_dir))


# ------------------------------------------------------------------ nothing else in the temp folder


stray = sorted(str(p) for p in _root.rglob("*")
               if p.is_file() and p.resolve() not in _written and "__pycache__" not in p.parts)
report("temp_folder_clean", not stray, f"unexpected files {stray}" if stray else "only the check's own files")

shutil.rmtree(_root, ignore_errors=True)
print(f"p29_security: {_passes} passed, {len(_failures)} failed", flush=True)
if _failures:
    sys.exit(1)
