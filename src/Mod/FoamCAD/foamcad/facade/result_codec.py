# SPDX-License-Identifier: LGPL-2.1-or-later
"""Lossless JSON codec for `CommandResult` and `Command` (PLAN-019 P3: a worker answers, the master adopts).

A result crosses a process boundary as JSON. Every dataclass the facade puts into a result is registered by
name; anything else is written as a `$lossy` string and counted, so a parity test can fail on a type the codec
does not know instead of the GUI silently showing a string. Pure data: no FoamApp, no I/O.
"""

from __future__ import annotations

import base64
import dataclasses
import enum
import json
import struct
import sys
from array import array
from dataclasses import fields, is_dataclass
from itertools import chain
from typing import Any

from ..semantic.ids import SemanticId
from ..semantic.validate import Finding, Severity
from .envelope import (
    Actor, Command, CommandResult, EntityRef, ExecutionMode, LifecycleState, OperationArtifact, Quantity,
    RecoveryInfo, SemanticImpact, Source,
)

_DATACLASSES = {c.__name__: c for c in (EntityRef, SemanticImpact, OperationArtifact, RecoveryInfo, Finding)}
_ENUMS = {c.__name__: c for c in (LifecycleState, Severity, Actor, Source, ExecutionMode)}


class Lossy:
    """Counter of values the codec could only write as text (a test asserts it stays 0)."""
    count = 0
    last = ""


def encode(value: Any) -> Any:
    if isinstance(value, enum.Enum):
        if type(value).__name__ in _ENUMS:
            return {"$enum": type(value).__name__, "v": value.value}
        return {"$enumv": encode(value.value)}
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, SemanticId):
        return {"$sid": str(value)}
    if isinstance(value, Quantity):
        return {"$q": [encode(value.value), value.unit]}
    if is_dataclass(value) and not isinstance(value, type) and type(value).__name__ in _DATACLASSES:
        return {"$dc": type(value).__name__, "f": {f.name: encode(getattr(value, f.name)) for f in fields(value)}}
    if isinstance(value, tuple):
        return {"$t": [encode(v) for v in value]}
    if isinstance(value, (set, frozenset)):
        return {"$set": [encode(v) for v in sorted(value, key=repr)], "frozen": isinstance(value, frozenset)}
    if isinstance(value, list):
        return [encode(v) for v in value]
    if isinstance(value, (bytes, bytearray)):
        return {"$b": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, dict):
        if all(isinstance(k, str) and not k.startswith("$") for k in value):
            return {k: encode(v) for k, v in value.items()}
        return {"$map": [[encode(k), encode(v)] for k, v in value.items()]}
    Lossy.count += 1
    Lossy.last = type(value).__name__
    return {"$lossy": repr(value), "type": type(value).__name__}


def decode(value: Any) -> Any:
    if isinstance(value, list):
        return [decode(v) for v in value]
    if not isinstance(value, dict):
        return value
    if "$enum" in value:
        return _ENUMS[value["$enum"]](value["v"])
    if "$enumv" in value:
        return decode(value["$enumv"])
    if "$sid" in value:
        return SemanticId.parse(value["$sid"])
    if "$q" in value:
        return Quantity(decode(value["$q"][0]), value["$q"][1])
    if "$dc" in value:
        cls = _DATACLASSES[value["$dc"]]
        return cls(**{k: decode(v) for k, v in value["f"].items()})
    if "$t" in value:
        return tuple(decode(v) for v in value["$t"])
    if "$set" in value:
        items = [decode(v) for v in value["$set"]]
        return frozenset(items) if value.get("frozen") else set(items)
    if "$b" in value:
        return base64.b64decode(value["$b"])
    if "$map" in value:
        return {decode(k): decode(v) for k, v in value["$map"]}
    if "$lossy" in value:
        return value["$lossy"]
    return {k: decode(v) for k, v in value.items()}


def encode_result(result: CommandResult) -> dict:
    return {f.name: encode(getattr(result, f.name)) for f in fields(result)}


def decode_result(data: dict) -> CommandResult:
    return CommandResult(**{k: decode(v) for k, v in data.items()})


#: BUG-2668: a parameter with more items than this (list, tuple and dict members, counted to any depth) travels
#: packed (`_pack`) in the task request's payload file, not in its JSON header: the master writes that header on the GUI
#: thread, and a CAD.CURVATURE read of the pavilion's 59027 view vertices took a 325 ms GUI turn in json.dumps.
LARGE_ITEMS = 512


def _items_over(value, limit: int) -> bool:
    """Whether `value` holds more than `limit` items; stops counting as soon as it does."""
    stack, seen = [value], 0
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            item = list(item.values())
        elif not isinstance(item, (list, tuple)):
            continue
        seen += len(item)
        if seen > limit:
            return True
        stack.extend(item)
    return False


_PLAIN = (int, str, bool, type(None))
_PLAIN_TYPES = set(_PLAIN)


def _pack(value, arrays: list):
    """BUG-2668: `value` as a small JSON-able skeleton; its float vectors and float matrices (all rows the same
    length) go into `arrays` as binary doubles, built in C (no per-number Python work, no json.dumps of them).

    Exact types only (list, tuple, dict with int / str keys, float, int, str, bool, None), so the worker gets back
    exactly what was sent; anything else (an EntityRef, a Quantity, an enum...) raises ValueError and the value stays
    in the header. Skeleton lists start with a tag: L / T (list / tuple), D (dict: key, value, ...), AL / AT (a
    float vector: array index), M<outer><inner> (a float matrix: array index, row length)."""
    kind = type(value)
    if kind is list or kind is tuple:
        tag = "L" if kind is list else "T"
        types = set(map(type, value))
        if types == {float}:
            arrays.append(array("d", value).tobytes())
            return ["A" + tag, len(arrays) - 1]
        if types == {list} or types == {tuple}:
            widths = set(map(len, value))
            if len(widths) == 1 and set(map(type, chain.from_iterable(value))) == {float}:
                arrays.append(array("d", chain.from_iterable(value)).tobytes())
                return ["M" + tag + ("L" if types == {list} else "T"), len(arrays) - 1, widths.pop()]
        if types <= _PLAIN_TYPES:
            return [tag, *value]
        return [tag, *[_pack(item, arrays) for item in value]]
    if kind is dict:
        out = ["D"]
        for key, item in value.items():
            if type(key) is not str and type(key) is not int:
                raise ValueError("a %s key cannot travel in the payload" % type(key).__name__)
            out += [key, _pack(item, arrays)]
        return out
    if kind is float or kind in _PLAIN:
        return value
    raise ValueError("a %s cannot travel in the payload" % kind.__name__)


def _unpack(node, arrays: list):
    if not isinstance(node, list):
        return node
    tag = node[0]
    if tag == "L":
        return [_unpack(item, arrays) for item in node[1:]]
    if tag == "T":
        return tuple(_unpack(item, arrays) for item in node[1:])
    if tag == "D":
        return {node[i]: _unpack(node[i + 1], arrays) for i in range(1, len(node), 2)}
    if tag in ("AL", "AT"):
        flat = arrays[node[1]].tolist()
        return flat if tag == "AL" else tuple(flat)
    if len(tag) == 3 and tag[0] == "M" and tag[1] in "LT" and tag[2] in "LT":
        flat, width = arrays[node[1]].tolist(), node[2]
        rows = [flat[i:i + width] for i in range(0, len(flat), width)]
        if tag[2] == "T":
            rows = [tuple(row) for row in rows]
        return rows if tag[1] == "L" else tuple(rows)
    raise ValueError("unknown payload tag %r" % (tag,))


def split_large_params(params, limit: int = LARGE_ITEMS) -> tuple[list, bytes]:
    """BUG-2668: the names of the large parameters of `params` and their values, packed (b"" when none).

    The payload is a 4-byte length, a JSON head (byte order, one `_pack` skeleton per parameter, the array sizes)
    and the arrays' doubles: a few ms for the pavilion's 59027 vertices, against about 100 ms of json.dumps. A value
    `_pack` cannot carry stays in the header. The worker runs each value through the params codec
    (`decode_command`), so it is checked exactly as an inline one."""
    names, skeletons, arrays = [], [], []
    for name, value in params.items():
        if isinstance(value, (list, tuple, dict)) and _items_over(value, limit):
            mark = len(arrays)
            try:
                skeletons.append(_pack(value, arrays))
            except ValueError:
                del arrays[mark:]
                continue
            names.append(name)
    if not names:
        return names, b""
    head = json.dumps({"order": sys.byteorder, "values": skeletons, "arrays": [len(a) for a in arrays]},
                      separators=(",", ":")).encode("utf-8")
    return names, struct.pack("<I", len(head)) + head + b"".join(arrays)


def _unpack_blob(blob: bytes) -> list:
    """The parameter values `split_large_params` packed (ValueError on a payload that does not parse)."""
    try:
        (size,) = struct.unpack_from("<I", blob)
        head = json.loads(blob[4:4 + size].decode("utf-8"))
        at, arrays = 4 + size, []
        for length in head["arrays"]:
            if length % 8 or at + length > len(blob):
                raise ValueError("payload array out of bounds")
            values = array("d")
            values.frombytes(blob[at:at + length])
            if head["order"] != sys.byteorder:
                values.byteswap()
            arrays.append(values)
            at += length
        if at != len(blob):
            raise ValueError("payload has %d trailing bytes" % (len(blob) - at))
        return [_unpack(node, arrays) for node in head["values"]]
    except (struct.error, KeyError, TypeError, IndexError, UnicodeDecodeError) as exc:
        raise ValueError("the request's payload does not parse: %s" % exc) from exc


def encode_command(command: Command, omit=()) -> dict:
    """A command as JSON. The cancellation token and confirmation do not travel (a worker is cancelled by kill).

    `omit`: parameters sent in the request's payload instead (BUG-2668); their names go in ``blob_params``."""
    from ..agent.codec import encode as encode_param  # noqa: PLC0415 - agent.codec is the params contract
    params = {k: v for k, v in command.params.items() if k not in omit} if omit else dict(command.params)
    data = {
        "command_id": command.command_id, "actor": command.actor.value, "source": command.source.value,
        "expected_revision": str(command.expected_revision), "idempotency_key": command.idempotency_key,
        "params": encode_param(params), "mode": command.mode.value,
        "confirmed_by": command.confirmation.granted_by if command.confirmation else None,
        "confirmed_reason": command.confirmation.reason if command.confirmation else "",
        "timeout_s": command.timeout_s,
    }
    if omit:
        data["blob_params"] = list(omit)
    return data


def _with_blobs(params: dict, names, blob: bytes) -> dict:
    """BUG-2668: the encoded params with the payload's parameters put back, each through the params codec."""
    from ..agent.codec import encode as encode_param  # noqa: PLC0415
    values = _unpack_blob(blob) if blob else []
    if len(values) != len(names):
        raise ValueError("the request carries %d large parameter(s), its command names %d" % (len(values), len(names)))
    items = dict(params["items"])
    for name, value in zip(names, values):
        items[name] = encode_param(value)
    return {**params, "items": items}


def decode_command(data: dict, blob: bytes = b"") -> Command:
    from ..agent.codec import decode as decode_param  # noqa: PLC0415
    from .envelope import Confirmation  # noqa: PLC0415
    if data.get("blob_params"):
        data = {**data, "params": _with_blobs(data["params"], data["blob_params"], blob)}
    confirmation = None
    if data.get("confirmed_by"):
        confirmation = Confirmation(granted_by=data["confirmed_by"], reason=data.get("confirmed_reason", ""))
    return Command(
        command_id=data["command_id"], actor=Actor(data["actor"]), source=Source(data["source"]),
        expected_revision=SemanticId.parse(data["expected_revision"]), idempotency_key=data["idempotency_key"],
        params=decode_param(data["params"]), mode=ExecutionMode(data["mode"]), confirmation=confirmation,
        timeout_s=float(data.get("timeout_s", 300.0)))


def result_equal(a: CommandResult, b: CommandResult, *, ignore=("journal_entry", "new_revision", "timings")) -> bool:
    """Structural equality of two results, leaving out ids minted per process and wall-clock timings."""
    return all(getattr(a, f.name) == getattr(b, f.name) for f in dataclasses.fields(a) if f.name not in ignore)
