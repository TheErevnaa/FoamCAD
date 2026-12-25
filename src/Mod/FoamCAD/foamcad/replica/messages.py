# SPDX-License-Identifier: LGPL-2.1-or-later
"""Replica sync messages (P2-DES section 2).

Every message is a JSON header plus, for the ones that carry data, a payload file whose sha256 is in the header
(the `preview_pool` directory handoff). `to_wire(msg)` gives `(header dict, payload bytes | None)`;
`from_wire(header, payload)` rebuilds and verifies it. Pure data: no FoamApp, no I/O.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import MISSING, dataclass, field, fields
from typing import Any

from .errors import PayloadCorrupt, ProtocolMismatch

PROTO = 1


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


sha256 = _sha


@dataclass(frozen=True)
class Hello:
    """Master -> replica: the master's state. With `adopt`, the replica that has the same content adopts `seq`."""
    doc_uuid: str
    seq: int
    root_digest: str = ""
    adopt: bool = False
    proto: int = PROTO
    #: BUG-2219 (b): >= 0 = adopt only at this seq (where the forwarded change set left it), else resync
    expect_seq: int = -1
    KIND = "hello"


@dataclass(frozen=True)
class ChangeSetMsg:
    """Master -> replica: everything that changed between `base_seq` and `to_seq`."""
    base_seq: int
    to_seq: int
    n_objects: int
    n_deleted: int
    payload: bytes = field(repr=False, default=b"")
    payload_sha256: str = ""
    proto: int = PROTO
    #: P3 (BUG-2197): the replica first takes `base_seq` as its own seq. Used after it ran a task whose result the
    #: master merged next to other commits: the replica's content already holds the task's changes (re-applying
    #: them is a fixed point), and the master's export from `base_seq` brings the commits it lacks.
    rewind: bool = False
    KIND = "changeset"

    @classmethod
    def make(cls, base_seq, to_seq, n_objects, n_deleted, payload: bytes):
        return cls(int(base_seq), int(to_seq), int(n_objects), int(n_deleted), bytes(payload), _sha(payload))


@dataclass(frozen=True)
class Ack:
    """Replica -> master: the replica's seq and root digest after applying."""
    seq: int
    root_digest: str
    proto: int = PROTO
    KIND = "ack"


@dataclass(frozen=True)
class ResyncRequest:
    """Replica -> master: send a Snapshot. `reason` is one of errors.RESYNC_REASONS."""
    reason: str
    have_seq: int = -1
    detail: str = ""
    proto: int = PROTO
    KIND = "resync"


@dataclass(frozen=True)
class Snapshot:
    """Master -> replica: a `saveCopy` .FCStd at `path` (ids preserved); the replica adopts `seq`.

    BUG-2586: with `blank_uid` there is no file (`path` and `sha256` are empty): the base is a new, empty document,
    the state of a never-saved document at seq 0. The replica answers to `blank_uid` as that document's uuid (a
    document's Uid cannot be set)."""
    seq: int
    path: str
    sha256: str
    proto: int = PROTO
    blank_uid: str = ""
    #: BUG-4773: copies of the files the document links to, opened before it: [path, document name, Uid, date] each
    companions: list = field(default_factory=list)
    KIND = "snapshot"


@dataclass(frozen=True)
class TaskResult:
    """Replica -> master: what a task changed, relative to `base_seq` (the master seq the replica was at)."""
    base_seq: int
    changeset: bytes = field(repr=False, default=b"")
    changeset_sha256: str = ""
    n_objects: int = 0
    n_deleted: int = 0
    proto: int = PROTO
    KIND = "taskresult"

    @classmethod
    def make(cls, base_seq, changeset: bytes, n_objects=0, n_deleted=0):
        return cls(int(base_seq), bytes(changeset), _sha(changeset), int(n_objects), int(n_deleted))


@dataclass(frozen=True)
class TaskRequest:
    """Master -> worker (P3): run `body["command"]` on the replica of `doc_uuid`, which must stand at `base_seq`.

    `body` is JSON: the encoded command and the state mirror (`foamcad.sched.state_mirror.export_state`).
    `id_base` is the first object id the worker may allocate (a block the master reserved, so ids it mints
    cannot collide with the master's).

    BUG-2668: `blobs` (the payload file) carries the command's large parameters, packed
    (`result_codec.split_large_params`), so the JSON header the master writes on the GUI thread stays small. Empty
    for most requests, and then no payload file is written."""
    task_id: str
    doc_uuid: str
    base_seq: int
    body: dict = field(default_factory=dict)
    occt_threads: int = 0
    id_base: int = 0
    deadline_s: float = 0.0
    proto: int = PROTO
    blobs: bytes = field(repr=False, default=b"")
    blobs_sha256: str = ""
    KIND = "taskrequest"


@dataclass(frozen=True)
class TaskReport:
    """Worker -> master (P3): how a task ended. `status`: done | resync (replica not at base_seq) | error.

    `report` is JSON (encoded `CommandResult`, the outcome of `state_mirror.export_outcome`, timings);
    `changeset` is what the task changed in the replica, relative to `base_seq`, empty unless `committed`."""
    task_id: str
    status: str
    base_seq: int = -1
    committed: bool = False
    report: dict = field(default_factory=dict)
    changeset: bytes = field(repr=False, default=b"")
    changeset_sha256: str = ""
    n_objects: int = 0
    n_deleted: int = 0
    proto: int = PROTO
    KIND = "taskreport"

    @classmethod
    def make(cls, task_id, status, base_seq=-1, committed=False, report=None, changeset=b"", n_objects=0, n_deleted=0):
        return cls(task_id, status, int(base_seq), bool(committed), report or {}, bytes(changeset),
                   _sha(bytes(changeset)), int(n_objects), int(n_deleted))


@dataclass(frozen=True)
class SaveRequest:
    """Master -> replica (P6-SAVE): write the document at `seq` to `tmp_path` (the path exactly, BUG-2220).

    `header` carries the document-level properties a change set does not (`foamcad.replica.header`): name ->
    {sha, type, group, value?}; `value` is present only when the master believes the replica lacks it, and the
    replica answers `need_header` for a hash it cannot match. `sidecar` is a zip the GUI wrote (GuiDocument.xml,
    thumbnail); its entries are appended to the finished archive (`foamcad.replica.zip_append`)."""
    save_id: str
    doc_uuid: str
    seq: int
    tmp_path: str
    header: dict = field(default_factory=dict)
    sidecar: str = ""
    proto: int = PROTO
    linked: list = field(default_factory=list)   # BUG-4773: names of the documents it links to (all must be there)
    KIND = "saverequest"


@dataclass(frozen=True)
class SaveReport:
    """Replica -> master (P6-SAVE): `status` is done | resync (not at `seq`) | need_header | error."""
    save_id: str
    status: str
    seq: int = -1
    size: int = 0
    sha256: str = ""
    need: list = field(default_factory=list)
    detail: str = ""
    seconds: float = 0.0
    proto: int = PROTO
    KIND = "savereport"


@dataclass(frozen=True)
class RelaySet:
    """Master -> replica (BUG-2240): the change sets of one parallel run's merged bins, each exported by its own
    worker from `base_seq`, laid end to end in `payload`; `sets` is [[to_seq, n_objects, n_deleted, length], ...] in
    the master's merge order. The replica applies every set but `skip` (the one it produced and holds already), each
    after a rewind to `base_seq`, then adopts `seq`, the master's (under a `root_digest`, only when its content
    matches). One message (one file) replaces the master's export of every merged result, which every replica
    decoded again, its own result included."""
    base_seq: int
    seq: int
    sets: list = field(default_factory=list)
    skip: int = -1
    root_digest: str = ""
    payload: bytes = field(repr=False, default=b"")
    payload_sha256: str = ""
    proto: int = PROTO
    KIND = "relayset"

    @classmethod
    def make(cls, base_seq, seq, sets, chunks, skip=-1, root_digest=""):
        payload = b"".join(bytes(c) for c in chunks)
        return cls(int(base_seq), int(seq), [list(map(int, s)) for s in sets], int(skip), root_digest, payload,
                   _sha(payload))

    def chunks(self):
        """(index, to_seq, change set bytes) of every set, in order."""
        offset = 0
        for index, (to_seq, _objects, _deleted, length) in enumerate(self.sets):
            yield index, to_seq, self.payload[offset:offset + length]
            offset += length


MESSAGE_TYPES = {cls.KIND: cls for cls in (Hello, ChangeSetMsg, Ack, ResyncRequest, Snapshot, TaskResult,
                                           TaskRequest, TaskReport, SaveRequest, SaveReport, RelaySet)}
_PAYLOAD_FIELD = {"changeset": "payload", "taskresult": "changeset", "taskreport": "changeset", "taskrequest": "blobs",
                  "relayset": "payload"}
#: BUG-2668: kinds whose payload may be absent (empty): no payload file is written or needed for them.
_OPTIONAL_PAYLOAD = {"taskrequest"}


def to_wire(msg) -> tuple[dict, bytes | None]:
    cls = type(msg)
    if getattr(cls, "KIND", None) not in MESSAGE_TYPES:
        raise ProtocolMismatch(f"not a replica message: {cls.__name__}")
    payload_name = _PAYLOAD_FIELD.get(cls.KIND)
    header: dict[str, Any] = {"kind": cls.KIND}
    payload = None
    for f in fields(cls):
        value = getattr(msg, f.name)
        if f.name == payload_name:
            payload = value
        else:
            header[f.name] = value
    if cls.KIND in _OPTIONAL_PAYLOAD and not payload:
        payload = None
    return header, payload


def from_wire(header: dict, payload: bytes | None = None):
    """Rebuild a message; raises ProtocolMismatch (malformed / unknown proto) or PayloadCorrupt (sha)."""
    if not isinstance(header, dict) or header.get("kind") not in MESSAGE_TYPES:
        raise ProtocolMismatch(f"unknown message kind: {header.get('kind') if isinstance(header, dict) else header!r}")
    cls = MESSAGE_TYPES[header["kind"]]
    if header.get("proto") != PROTO:
        raise ProtocolMismatch(f"protocol {header.get('proto')!r} is not {PROTO}")
    payload_name = _PAYLOAD_FIELD.get(cls.KIND)
    values = {}
    for f in fields(cls):
        if f.name == payload_name:
            continue
        if f.name in header:
            values[f.name] = header[f.name]
        elif f.default is MISSING and f.default_factory is MISSING:
            raise ProtocolMismatch(f"{cls.KIND}: missing field {f.name!r}")
    if payload_name:
        expected = header.get("payload_sha256" if payload_name == "payload" else f"{payload_name}_sha256", "")
        if cls.KIND in _OPTIONAL_PAYLOAD and not expected and not payload:
            payload = b""   # none was sent
        elif payload is None:
            raise ProtocolMismatch(f"{cls.KIND}: payload missing")
        elif _sha(payload) != expected:
            raise PayloadCorrupt(f"{cls.KIND}: payload sha256 does not match its header")
        values[payload_name] = bytes(payload)
    try:
        return cls(**values)
    except TypeError as exc:
        raise ProtocolMismatch(f"{cls.KIND}: {exc}") from exc


def header_json(header: dict) -> str:
    return json.dumps(header, sort_keys=True, separators=(",", ":"))


def header_from_json(text: str) -> dict:
    try:
        value = json.loads(text)
    except ValueError as exc:
        raise ProtocolMismatch(f"header is not JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ProtocolMismatch("header is not an object")
    return value
