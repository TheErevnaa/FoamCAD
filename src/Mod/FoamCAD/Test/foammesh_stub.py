# SPDX-License-Identifier: LGPL-2.1-or-later
"""A stub FoamMesh.exe for live checks of "Publish to FoamMesh" (mcp_live_window_gui_check, foammesh_gui_check).

The stub is pip's own GUI script launcher (w64.exe from distlib) with a shebang and a zipped ``__main__.py``, as pip
builds a console script; started, it runs the given Python on the script, which writes its argv, pid and cwd to a
JSON record and exits. Nothing is downloaded and no new binary is written by hand.
"""

import io
import json
import sys
import time
import zipfile
from pathlib import Path

STUB_SCRIPT = (
    "import json, os, sys\n"
    "with open({record!r}, 'w', encoding='utf-8') as handle:\n"
    "    json.dump({{'argv': sys.argv, 'pid': os.getpid(), 'cwd': os.getcwd()}}, handle)\n"
)


def make_stub(folder, python, record):
    """``folder/FoamMesh.exe``; started, it writes ``{argv, pid, cwd}`` to *record* (run by *python*'s pythonw)."""
    try:
        import pip._vendor.distlib as distlib  # noqa: PLC0415 - the launcher binaries ship inside it
    except ImportError:
        raise RuntimeError("NOT RUN HERE: the stand-in FoamMesh.exe is made with pip, which this Python (%s, the "
                           "installed program's) does not have; run this check on a machine with the pixi environment"
                           % sys.base_prefix) from None

    launcher = (Path(distlib.__file__).parent / "w64.exe").read_bytes()
    pythonw = Path(python).with_name("pythonw.exe")
    exe = str(pythonw if pythonw.is_file() else python)
    shebang = ("#!%s\n" % (('"%s"' % exe) if " " in exe else exe)).encode("utf-8")
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("__main__.py", STUB_SCRIPT.format(record=str(record)))
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stub = folder / "FoamMesh.exe"
    stub.write_bytes(launcher + shebang + stream.getvalue())
    return stub


def read_record(record, seconds=30.0, pump=None):
    """The stub's record once it exists (``{}`` after *seconds*); *pump()* is called while waiting (GUI thread)."""
    record = Path(record)
    end = time.monotonic() + seconds
    while time.monotonic() < end and not record.is_file():
        if pump is not None:
            pump()
        else:
            time.sleep(0.25)
    try:
        return json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
    except ValueError:  # the stub is still writing it
        time.sleep(0.5)
        return json.loads(record.read_text(encoding="utf-8"))
