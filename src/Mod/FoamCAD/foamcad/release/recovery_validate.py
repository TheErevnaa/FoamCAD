# SPDX-License-Identifier: LGPL-2.1-or-later
"""Checks on a recovery payload before it is promoted to a checkpoint record.

A bad recovery file looks fine until the day it is needed, so a payload written by
the sliced save-copy session (``Document.beginSaveCopy``) is verified against the
manifest taken when the session began:

* the archive is a readable zip whose every member passes its CRC;
* ``Document.xml`` is well-formed XML to the end;
* its object list has the manifest's object count and its ``name|type|id`` digest.

:func:`validate_payload` needs only files and runs on the store's worker thread. The
reload-and-compare debug mode needs FoamCAD and lives in ``Gui/autosave_verify.py``.
"""

from __future__ import annotations

import re
import time
import zipfile
import zlib
from pathlib import Path
from xml.parsers import expat

from .recovery import RecoveryError

_CHUNK = 1 << 20
#: Document.xml is parsed in pieces this size, pausing between them: pyexpat and the regular
#: expressions hold the GIL for a whole call, and this runs on a worker thread while the GUI
#: thread needs the interpreter between slices (measured: 1 MiB pieces cost the GUI a 127 ms gap).
_XML_CHUNK = 1 << 16
_YIELD_S = 0.001
_FNV_OFFSET = 14695981039346656037
_FNV_PRIME = 1099511628211
_MASK = (1 << 64) - 1
_OBJECT = re.compile(rb'<Object type="([^"]*)" name="([^"]*)" id="(\d+)"')
_OBJECTS_COUNT = re.compile(rb'<Objects Count="(\d+)"')
_DATA_COUNT = re.compile(rb'<ObjectData Count="(\d+)"')
_DATA_OBJECT = re.compile(rb'<Object name="[^"]*"(?: Extensions="True")?>')
#: Longest tag the regular expressions above must see whole across a chunk boundary.
_OVERLAP = 4096


def _fnv(digest: int, data: bytes) -> int:
    for byte in data:
        digest = ((digest ^ byte) * _FNV_PRIME) & _MASK
    return digest


def validate_payload(payload, manifest) -> dict:
    """Raise :class:`RecoveryError` unless ``payload`` matches ``manifest``.

    ``manifest`` is ``{"objects": int, "digest": "%016x"}`` from ``beginSaveCopy``.
    Returns what was checked, for the evidence record.
    """
    path = Path(payload)
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise RecoveryError(f"recovery payload is not a readable archive: {exc}") from exc
    with archive:
        names = archive.namelist()
        if "Document.xml" not in names:
            raise RecoveryError("recovery payload has no Document.xml")
        entries = 0
        for info in archive.infolist():
            if info.filename == "Document.xml":
                continue
            # Reading to the end checks the CRC; a short or damaged member raises.
            try:
                with archive.open(info) as member:
                    while member.read(_CHUNK):
                        pass
            except (OSError, zipfile.BadZipFile, EOFError, RuntimeError, zlib.error) as exc:
                raise RecoveryError(f"recovery payload member {info.filename} is damaged: {exc}") from exc
            entries += 1
        try:
            found = _scan_document(archive)
        except (OSError, zipfile.BadZipFile, EOFError, RuntimeError, zlib.error) as exc:
            raise RecoveryError(f"Document.xml is damaged: {exc}") from exc
    if found["listed"] != manifest["objects"] or found["declared"] != manifest["objects"]:
        raise RecoveryError(
            "recovery payload object count %d (declared %d) differs from the %d objects "
            "when the snapshot began" % (found["listed"], found["declared"], manifest["objects"]))
    if found["data"] != manifest["objects"]:
        raise RecoveryError(
            "recovery payload has %d object records, expected %d" % (found["data"], manifest["objects"]))
    if found["digest"] != str(manifest["digest"]):
        raise RecoveryError(
            "recovery payload object list digest %s differs from the snapshot manifest %s"
            % (found["digest"], manifest["digest"]))
    found["entries"] = entries + 1
    return found


def _scan_document(archive: zipfile.ZipFile) -> dict:
    parser = expat.ParserCreate()
    state = {"listed": 0, "data": 0, "digest": _FNV_OFFSET}
    declared = None

    def count(buffer, limit):
        for match in _OBJECT.finditer(buffer):
            if match.start() >= limit:
                break
            kind, name, ident = match.groups()
            state["digest"] = _fnv(state["digest"], name + b"|" + kind + b"|" + ident + b"\n")
            state["listed"] += 1
        for match in _DATA_OBJECT.finditer(buffer):
            if match.start() >= limit:
                break
            state["data"] += 1

    carry = b""
    with archive.open("Document.xml") as member:
        while True:
            chunk = member.read(_XML_CHUNK)
            time.sleep(_YIELD_S)
            try:
                parser.Parse(chunk, not chunk)  # well-formedness, to the closing tag
            except expat.ExpatError as exc:
                raise RecoveryError(f"Document.xml is not well-formed: {exc}") from exc
            if not chunk:
                break
            buffer = carry + chunk
            if declared is None:
                found = _OBJECTS_COUNT.search(buffer)
                if found:
                    declared = int(found.group(1))
            # A tag that starts in the last _OVERLAP bytes is finished with the next chunk.
            limit = max(0, len(buffer) - _OVERLAP)
            count(buffer, limit)
            carry = buffer[limit:]
    count(carry, len(carry) + 1)
    if declared is None:
        raise RecoveryError("Document.xml has no object list")
    return {"listed": state["listed"], "declared": declared, "data": state["data"],
            "digest": "%016x" % state["digest"]}
