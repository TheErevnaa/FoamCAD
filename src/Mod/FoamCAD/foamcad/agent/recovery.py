# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2721: the kernel child's side of MCP crash isolation.

`Host/mcp_supervisor.py` runs the headless MCP server as a child process and passes it ``--recovery DIR``. The
child keeps a recovery point there: after the first tool call and after every one that changed the document (its
name, its revision or its workflow property), the document is saved as a native copy and ``head.json`` is replaced atomically, before the
call's reply is written. A reply the client received is therefore on disk. When the child dies in a call, the
supervisor starts a new one with the same ``--recovery DIR``; it opens the copy instead of ``--document`` and
serves on.

The child also tells the supervisor two things on its protocol stream, as private lines the supervisor does not
forward (they start with ``{"foamcad/``): ``ready`` once it serves, and ``step`` before each recipe step runs, so
a crash is reported with the step it happened in.

``FOAMCAD_MCP_TEST_CRASH`` (tests only; read in a supervised child, nowhere else) names a step id, command id or
object: the child reads a null pointer when that step starts, a real access violation.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

from .persistence import PROPERTY

TEST_CRASH = "FOAMCAD_MCP_TEST_CRASH"


class Recovery:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.record = None  # the head.json this process opened its document from
        self.signature = None
        self.target = None

    def open(self, open_document):
        """The document of the last recovery point, opened with *open_document(path)*; None when none was
        written yet."""
        head = self.directory / "head.json"
        if not head.is_file():
            return None
        self.record = json.loads(head.read_text(encoding="utf-8"))
        document = open_document(str(self.directory / self.record["file"]))
        document.FileName = self.record["filename"]  # the copy stands in for the document it was saved from
        return document

    def _signature(self, service):
        document = service.facade.document
        return (document.Name, str(service.facade.head), getattr(document, PROPERTY, ""))

    def start(self, service, target):
        """Bind to the served *service*; private lines go to *target*, the protocol stream."""
        from . import job
        self.target = target
        document = service.facade.document
        if self.record is not None and self.record.get("checkpoints"):
            service.checkpoint_directory = self.record["checkpoints"]  # workflow_open_bundle had moved it
        if document is not None:
            self.signature = self._signature(service)
        job.STEP_OBSERVER = self._step
        self._tell("ready", {"document": getattr(document, "Name", None), "revision": str(service.facade.head),
                             "recovered": self.record is not None})

    def _tell(self, kind, payload):
        try:
            self.target.write(json.dumps({"foamcad/" + kind: payload}) + "\n")
            self.target.flush()
        except (OSError, ValueError):  # BUG-4176: the client left and its stream closed; nobody to tell
            pass

    def _step(self, step_id, index, step):
        from .step_errors import object_of
        target = object_of(step.command_id, step.params)
        self._tell("step", {"step_id": step_id, "step_index": index, "kind": step.command_id, "object": target})
        wanted = os.environ.get(TEST_CRASH)
        if wanted and wanted in (step_id, step.command_id, target):
            import faulthandler
            faulthandler._read_null()  # noqa: SLF001 - a native access violation, as a kernel fault is

    def after(self, message, service):
        """Called after each dispatched message, before its reply is written: save when the document changed."""
        if not isinstance(message, dict) or message.get("method") != "tools/call" or service.facade.document is None:
            return
        try:
            # The first call writes one too: a document that was never saved has a revision only this
            # process knows, and a restart must bring that revision back.
            if self.record is None or self._signature(service) != self.signature:
                self._save(service)
        except Exception as exc:  # the call itself succeeded; the next one tries again
            print(f"[FoamCAD MCP] recovery point not written: {exc}", file=sys.stderr)

    def _save(self, service):
        from .workflow import _fast_native_copy, persist
        document = service.facade.document
        persist(service.facade)
        generation = uuid.uuid4().hex
        (self.directory / generation).mkdir(parents=True)
        # Under the document's own name: a document opened from a file is named after it.
        path = self.directory / generation / (document.Name + ".foamcad")
        with _fast_native_copy():
            document.saveCopy(str(path), True)  # it is opened from this folder
        checkpoints = service.checkpoint_directory
        record = {"file": f"{generation}/{path.name}", "document": document.Name, "filename": document.FileName,
                  "revision": str(service.facade.head), "checkpoints": str(checkpoints) if checkpoints else None}
        temporary = self.directory / (generation + ".json")
        temporary.write_text(json.dumps(record), encoding="utf-8")
        previous = self.record
        os.replace(temporary, self.directory / "head.json")
        self.record, self.signature = record, self._signature(service)
        if previous is not None:
            shutil.rmtree(self.directory / Path(previous["file"]).parent, ignore_errors=True)
