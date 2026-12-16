#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Is build/release/Mod/FoamCAD the copy of src/Mod/FoamCAD that CMake would make?

`fc_copy_sources` is `cmake -E copy` driven by ninja mtimes only. A copy of a
half-written source with an equal or newer mtime is never refreshed (BUG-272),
and a build interrupted between two copies leaves a tree that imports with an
ImportError (BUG-414). Checks then run stale code silently.

This module reads the file lists that `src/Mod/FoamCAD/CMakeLists.txt` hands to
`fc_copy_sources`, hashes src and build copies and reports, per file:

  missing  the build copy does not exist
  empty    the build copy is 0 bytes and the source is not (the BUG-272 signature)
  stale    the contents differ

`write_manifest` records path -> sha256 of the build copies (and one tree digest)
in `<build>/Mod/FoamCAD/.build_manifest.json`; locked_build calls it after a
build. `repair_copies` deletes divergent build copies so the next ninja run
copies them again whatever their mtime.

    python Distribution/build_integrity.py             # check, exit 1 when not identical
    python Distribution/build_integrity.py --write     # check, then write the manifest
    python Distribution/build_integrity.py --repair    # delete divergent copies

Consumers that must refuse a stale tree call `require_fresh(...)`.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

MANIFEST_NAME = ".build_manifest.json"
REBUILD_COMMAND = "python src/Mod/FoamCAD/Distribution/locked_build.py FoamCAD"
REPAIR_COMMAND = "python src/Mod/FoamCAD/Distribution/locked_build.py --repair-copies"
_SET_RE = re.compile(r"^\s*set\(\s*(FoamCAD_\w+)\s*$", re.I)
_FILE_RE = re.compile(r"^\s*([A-Za-z0-9_./\-]+)\s*(?:#.*)?$")
# The lists FoamCAD_All_SRCS is made of; Gui is appended when FOAMCAD_BUILD_GUI.
_ALWAYS = ("FoamCAD_Core_SRCS", "FoamCAD_Root_SRCS", "FoamCAD_Test_SRCS", "FoamCAD_Test_Data_SRCS",
           "FoamCAD_Resources", "FoamCAD_Branding_SRCS", "FoamCAD_Translation_SRCS", "FoamCAD_TechDrawIcon_SRCS", "FoamCAD_Schema_SRCS", "FoamCAD_Host_SRCS",
           "FoamCAD_Distribution_SRCS", "FoamCAD_Documentation_SRCS", "FoamCAD_SceneIcon_SRCS",
           "FoamCAD_FoamMeshIcon_SRCS", "FoamCAD_FoamCADIcon_SRCS", "FoamCAD_Material_SRCS")


def default_paths(foamcad_src=None):
    """(source module dir, build module dir, build tree) for a foamcad-src checkout."""
    root = Path(foamcad_src) if foamcad_src else Path(__file__).resolve().parents[3].parent
    return (root / "src" / "Mod" / "FoamCAD", root / "build" / "release" / "Mod" / "FoamCAD",
            root / "build" / "release")


def _gui_enabled(build_tree):
    try:
        text = (Path(build_tree) / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    m = re.search(r"^FOAMCAD_PROFILE:\w+=(\w+)", text, re.M)
    return not (m and m.group(1) == "worker")


def copied_files(src_dir, build_tree=None):
    """Sorted relative paths that CMakeLists.txt copies into the build tree."""
    lists, current = {}, None
    text = (Path(src_dir) / "CMakeLists.txt").read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if current is None:
            m = _SET_RE.match(line)
            if m:
                current = lists.setdefault(m.group(1), [])
            continue
        if line.strip().startswith(")"):
            current = None
            continue
        if line.strip().startswith("#") or "${" in line:
            continue
        m = _FILE_RE.match(line)
        if m:
            current.append(m.group(1))
    names = list(_ALWAYS)
    if build_tree is None or _gui_enabled(build_tree):
        names.append("FoamCAD_Gui_SRCS")
    return sorted({f for n in names for f in lists.get(n, [])})


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def compare(src_dir, build_dir, files=None, build_tree=None):
    """{"missing": [...], "empty": [...], "stale": [...], "nosrc": [...], "checked": n}."""
    files = copied_files(src_dir, build_tree) if files is None else files
    out = {"missing": [], "empty": [], "stale": [], "nosrc": [], "checked": 0}
    for rel in files:
        s, b = Path(src_dir) / rel, Path(build_dir) / rel
        if not s.is_file():
            out["nosrc"].append(rel)
            continue
        out["checked"] += 1
        if not b.is_file():
            out["missing"].append(rel)
            continue
        ss, bs = s.stat().st_size, b.stat().st_size
        if bs == 0 and ss != 0:
            out["empty"].append(rel)
        elif ss != bs or s.read_bytes() != b.read_bytes():
            out["stale"].append(rel)
    return out


def is_fresh(result):
    return not (result["missing"] or result["empty"] or result["stale"])


def describe(result, limit=15):
    lines = ["build/release differs from src for %d of %d tracked FoamCAD files:" % (
        len(result["missing"]) + len(result["empty"]) + len(result["stale"]), result["checked"])]
    for kind in ("missing", "empty", "stale"):
        for rel in result[kind][:limit]:
            lines.append("  %-7s %s" % (kind.upper(), rel))
        if len(result[kind]) > limit:
            lines.append("  %-7s ... and %d more" % (kind.upper(), len(result[kind]) - limit))
    lines.append("Rebuild:  " + REBUILD_COMMAND)
    lines.append("If a file stays stale after that (equal mtime, BUG-272):  " + REPAIR_COMMAND)
    return "\n".join(lines)


def tree_digest(hashes):
    h = hashlib.sha256()
    for rel in sorted(hashes):
        h.update(("%s=%s\n" % (rel, hashes[rel])).encode())
    return h.hexdigest()


def source_revision(src_dir, run=subprocess.run):
    """(HEAD commit, whether src_dir has uncommitted changes) of the checkout holding src_dir; ("", False) when
    git cannot tell. BUG-4063: the revision the build copies were made from, which the exe's BuildRevision is not
    (that comes from bin/branding.xml, stamped with git HEAD only when CMake last configured)."""
    try:
        head = run(["git", "-C", str(src_dir), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=60)
        if head.returncode != 0:
            return "", False
        status = run(["git", "-C", str(src_dir), "status", "--porcelain", "--untracked-files=no", "--", "."],
                     capture_output=True, text=True, timeout=60)
        return head.stdout.strip(), bool(status.returncode == 0 and status.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return "", False


def write_manifest(src_dir, build_dir, files=None, build_tree=None, revision=source_revision):
    """Record sha256 of every build copy, and the source revision they were copied from. Returns (manifest dict,
    compare result)."""
    files = copied_files(src_dir, build_tree) if files is None else files
    result = compare(src_dir, build_dir, files)
    hashes = {rel: _sha(Path(build_dir) / rel) for rel in files
              if (Path(build_dir) / rel).is_file() and rel not in result["nosrc"]}
    head, dirty = revision(src_dir)
    manifest = {"schema": 1, "tree_digest": tree_digest(hashes), "identical_to_src": is_fresh(result),
                "source_revision": head, "source_dirty": dirty, "files": hashes}
    target = Path(build_dir) / MANIFEST_NAME
    tmp = target.with_name(MANIFEST_NAME + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=0, sort_keys=True), encoding="utf-8")
    os.replace(tmp, target)
    return manifest, result


def repair_copies(src_dir, build_dir, files=None, build_tree=None, report=print):
    """Delete divergent build copies so ninja copies them again. Returns the deleted paths."""
    result = compare(src_dir, build_dir, files, build_tree)
    removed = []
    for rel in result["empty"] + result["stale"]:
        os.remove(Path(build_dir) / rel)
        removed.append(rel)
        report("build_integrity: removed divergent build copy %s" % rel)
    return removed


def require_fresh(foamcad_src=None, report=print):
    """None when fresh (or not checkable); else the refusal text. Typically < 1 s."""
    src, bld, tree = default_paths(foamcad_src)
    if not (src / "CMakeLists.txt").is_file() or not bld.is_dir():
        return None  # installed/packaged tree: nothing to compare against
    result = compare(src, bld, build_tree=tree)
    return None if is_fresh(result) else describe(result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--foamcad-src", help="checkout root (default: this file's checkout)")
    parser.add_argument("--write", action="store_true", help="write %s after checking" % MANIFEST_NAME)
    parser.add_argument("--repair", action="store_true", help="delete divergent build copies")
    args = parser.parse_args(argv)
    src, bld, tree = default_paths(args.foamcad_src)
    if args.repair:
        repair_copies(src, bld, build_tree=tree)
    if args.write:
        manifest, result = write_manifest(src, bld, build_tree=tree)
        print("build_integrity: wrote %s (%d files, tree %s)" % (
            bld / MANIFEST_NAME, len(manifest["files"]), manifest["tree_digest"][:16]))
    else:
        result = compare(src, bld, build_tree=tree)
    if is_fresh(result):
        print("build_integrity: build/release identical to src (%d files)" % result["checked"])
        return 0
    print(describe(result), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
