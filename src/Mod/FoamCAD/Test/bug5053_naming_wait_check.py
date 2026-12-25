# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5053 native check (FoamCADCmd): a change set whose element names give a warning does not stop FoamCAD for good.

A change set's element names are parsed on a thread of their own (BUG-4511) and the apply waits for that thread. The
apply runs inside Python and keeps Python's lock; the parse asked for the same lock to print a warning, so both waited
for ever. It depended on whether the warning came before the apply; here the applying thread never gives the lock away
between the start of the parse and the apply (`sys.setswitchinterval`), so it happens every time.

Each apply runs in a FoamCADCmd of its own, which this check ends at LIMIT_S: a stand-still is a red row.
Run:  FoamCADCmd Test/bug5053_naming_wait_check.py
"""
import io
import os
import re
import subprocess
import sys
import tempfile
import zipfile

import FoamApp
import Part

CHILD = "FOAMCAD_BUG5053_CHANGESET"
LIMIT_S = 60


def entries(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return [(info.filename, archive.read(info)) for info in archive.infolist()]


def apply_in_child(path):
    """In the child: start the parse as `replica/changeset_api.FoamAppApi.prepare` does, and apply at once."""
    with open(path, "rb") as handle:
        data = handle.read()
    files = [content for _, content in entries(data)]
    table, = [c for c in files if c.startswith(b"StringTableStart")]
    maps = [c for c in files if c.startswith(b"BeginElementMap")]
    replica = FoamApp.newDocument("B5053R")
    import Sketcher  # noqa: F401, PLC0415  loaded by the apply otherwise, and reading a module gives the lock away
    sys.setswitchinterval(1000)
    token = Part.prefetchNaming(table, maps)
    replica.applyChangeSet(data)
    sys.setswitchinterval(0.005)
    print("APPLIED token %d faces %d" % (token, len(replica.getObject("Loft").Shape.Faces)), flush=True)


def missing_id(entry):
    """A string id that the table does not have."""
    return entry + b".7ffffff"


def wrong_postfix(entry):
    """A postfix number beyond the list."""
    parts = entry.split(b".")
    parts[2 if entry.startswith(b":") else 1] = b"7ffffff"
    return b".".join(parts)


def spoiled(data, change):
    """The change set with the first name of every element map changed by *change*; and how many were."""
    out, count = io.BytesIO(), 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries(data):
            if content.startswith(b"BeginElementMap"):
                head, mark, names = content.partition(b"NameCount")   # the lines before it are the list of postfixes
                names, n = re.subn(rb"(?m)^[:;$]\S+", lambda m: change(m.group(0)), names, count=1)
                content, count = head + mark + names, count + n
            archive.writestr(name, content)
    return out.getvalue(), count


def run_child(path):
    exe = os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
    child = subprocess.Popen([exe, os.path.abspath(__file__)], env=dict(os.environ, **{CHILD: path}),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace")
    try:
        return child.communicate(timeout=LIMIT_S)[0], True
    except subprocess.TimeoutExpired:
        child.kill()
        return child.communicate()[0], False


def main():
    from _bugfix_env import Env, check, finish, mm  # noqa: PLC0415
    env = Env("B5053M")
    sections = []
    for height, size in ((0, 10), (20, 6)):
        sketch = env.run("CAD.SKETCH.CREATE", name="S%d" % height, plane="XY",
                         position=[mm(0), mm(0), mm(height)]).created[0].identifier
        corners = [(-size, -size), (size, -size), (size, size), (-size, size)]
        for start, end in zip(corners, corners[1:] + corners[:1]):
            env.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sketch, geometry="line",
                    start=[mm(v) for v in start], end=[mm(v) for v in end])
        sections.append(sketch)
    env.run("CAD.LOFT", sections=sections, solid=True, ruled=False, name="Loft")
    data, _ = env.doc.exportChangeSet(0)
    faces = len(env.obj("Loft").Shape.Faces)
    check(sum(c.startswith(b"StringTableStart") for _, c in entries(data)) == 1, "fixture: the loft's names use a string table")
    folder = tempfile.mkdtemp(prefix="b5053_")
    for what, change, warning in (
            ("sound names", None, None),
            ("a string id that is missing", missing_id, "Invalid element name string id"),
            ("a postfix that is missing", wrong_postfix, "Invalid element postfix index")):
        sent, changed = (data, 0) if change is None else spoiled(data, change)
        check(change is None or changed > 0, "%s: the change set is prepared (%d element maps changed)" % (what, changed))
        path = os.path.join(folder, "set.zip")
        with open(path, "wb") as handle:
            handle.write(sent)
        said, ended = run_child(path)
        check(ended, "%s: the apply comes back within %d s" % (what, LIMIT_S))
        check("APPLIED token" in said and "faces %d" % faces in said, "%s: the loft arrives with its %d faces (%s)"
              % (what, faces, "; ".join(line for line in said.splitlines() if "APPLIED" in line or "Error" in line)[-200:]))
        if ended and warning:
            check(warning in said, "%s: the parse warned about it" % what)
    FoamApp.closeDocument(env.doc.Name)
    finish("BUG5053")


if os.environ.get(CHILD):
    apply_in_child(os.environ[CHILD])
else:
    main()
