# SPDX-License-Identifier: LGPL-2.1-or-later
"""Lossless, data-only workflow values. Unknown types are errors, never strings."""
from dataclasses import dataclass
import math

from ..facade.envelope import Quantity, EntityRef
from ..semantic.ids import SemanticId
from ..semantic.region import GeometricSignature
from ..revision.persistence import _encode_signature, _decode_signature
from ..cad.support_reference import SupportReference


@dataclass(frozen=True)
class OutputRef:
    """Output ``index`` of step ``step``; a negative index counts from its last output (-1: the last)."""
    step: str
    index: int = 0


FACE_FORMS = ("index", "subname", "dotted", "support")


@dataclass(frozen=True)
class FaceQuery:
    """A recorded face, re-found by ``resolve_reference`` at replay time.

    ``body`` is an object name or OutputRef; ``query`` is the reference query
    without its body; ``form`` is how the op takes the face (FACE_FORMS).
    """
    body: object
    query: dict
    form: str


def encode(value):
    if isinstance(value, Quantity):
        return {"$type": "quantity", "value": encode(value.value), "unit": value.unit}
    if isinstance(value, EntityRef):
        return {"$type": "entity", "kind": value.kind, "identifier": value.identifier}
    if isinstance(value, SupportReference):
        return {"$type": "support-reference", "value": value.to_dict()}
    if isinstance(value, SemanticId):
        return {"$type": "semantic", "value": str(value)}
    if isinstance(value, GeometricSignature):
        # SEM.REMAP journals its `after` evidence as typed signatures. Reuse
        # the document metadata schema so journal and region persistence
        # cannot disagree about face identity evidence after reopen.
        return {"$type": "geometric-signature", "value": encode(_encode_signature(value))}
    if isinstance(value, OutputRef):
        return {"$type": "output", "step": value.step, "index": value.index}
    if isinstance(value, FaceQuery):
        return {"$type": "face-query", "body": encode(value.body), "query": encode(value.query), "form": value.form}
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Workflow numbers must be finite")
        return value
    if isinstance(value, tuple):
        return {"$type": "tuple", "items": [encode(v) for v in value]}
    if isinstance(value, list):
        return [encode(v) for v in value]
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return {"$type": "mapping", "items": {k: encode(v) for k, v in value.items()}}
    raise TypeError(f"Unsupported workflow value: {type(value).__name__}")


#: The fields each tagged value carries (required, optional). ISSUE-28: a key
#: beside a wrapper (a client adding ``"depth": 5`` next to ``$type``/``items``)
#: used to be ignored silently, so the step replayed with its old value.
_FIELDS = {
    "quantity": ({"value", "unit"}, set()),
    "entity": ({"kind", "identifier"}, set()),
    "support-reference": ({"value"}, set()),
    "semantic": ({"value"}, set()),
    "geometric-signature": ({"value"}, set()),
    "output": ({"step"}, {"index"}),
    "face-query": ({"body", "query", "form"}, set()),
    "tuple": ({"items"}, set()),
    "mapping": ({"items"}, set()),
}


def _check_fields(tag, value):
    if tag not in _FIELDS:
        raise ValueError(f"Unknown workflow value type: {tag!r}; expected one of {', '.join(sorted(_FIELDS))}")
    required, optional = _FIELDS[tag]
    keys = set(value) - {"$type"}
    missing, extra = sorted(required - keys), sorted(keys - required - optional)
    if missing or extra:
        problems = ([f"missing {', '.join(missing)}"] if missing else []) + (
            [f"unknown field(s) {', '.join(extra)}"] if extra else [])
        raise ValueError(
            f"Invalid {tag!r} value: {'; '.join(problems)}. A {tag!r} value has exactly "
            f"$type, {', '.join(sorted(required | optional))}; to change a value, edit it "
            "inside the wrapper (for a mapping, inside 'items')")
    if tag == "tuple" and not isinstance(value["items"], list):
        raise ValueError("Invalid 'tuple' value: 'items' must be a list")
    if tag == "mapping" and not (isinstance(value["items"], dict)
                                 and all(isinstance(k, str) for k in value["items"])):
        raise ValueError("Invalid 'mapping' value: 'items' must be an object with string keys")


def decode(value):
    if isinstance(value, list):
        return [decode(v) for v in value]
    if not isinstance(value, dict):
        encode(value)  # reject nonfinite and non-JSON values
        return value
    tag = value.get("$type")
    if tag is not None or "$type" in value:
        _check_fields(tag, value)
    if tag == "quantity":
        magnitude = decode(value["value"])
        if isinstance(magnitude, bool) or not isinstance(magnitude, (int, float)) or not isinstance(value["unit"], str):
            raise ValueError("Invalid quantity")
        return Quantity(magnitude, value["unit"])
    if tag == "entity":
        return EntityRef(value["kind"], value["identifier"])
    if tag == "support-reference":
        return SupportReference.from_value(value["value"])
    if tag == "semantic":
        return SemanticId.parse(value["value"])
    if tag == "geometric-signature":
        return _decode_signature(decode(value["value"]))
    if tag == "output":
        index = value.get("index")
        index = 0 if index is None else index  # null means absent (BUG-2283)
        # a negative index counts from the step's last output, as ``resolve`` indexes it: -1 is the object the
        # step created last (BUG-4215: the feature re-edit's CAD.BATCH names its re-run result so)
        if not isinstance(value["step"], str) or type(index) is not int:
            raise ValueError("Invalid output reference")
        return OutputRef(value["step"], index)
    if tag == "face-query":
        body, query = decode(value["body"]), decode(value["query"])
        if not isinstance(body, (str, OutputRef)) or not isinstance(query, dict) or value["form"] not in FACE_FORMS:
            raise ValueError("Invalid face query")
        return FaceQuery(body, query, value["form"])
    if tag == "tuple":
        return tuple(decode(v) for v in value["items"])
    if tag == "mapping":
        return {k: decode(v) for k, v in value["items"].items()}
    return {k: decode(v) for k, v in value.items()}


def decode_rows(value):
    """`decode(value)` as a generator that yields after each item when *value* is a list (BUG-4523: a long history
    is decoded a row at a time between GUI turns)."""
    if not isinstance(value, list):
        return decode(value)
    rows = []
    for item in value:
        rows.append(decode(item))
        yield
    return rows


def decode_mapping_rows(value, key):
    """`decode(value)` for a tagged mapping whose *key* holds rows, which `decode_rows` decodes a row at a time; any
    other value is decoded at once."""
    if not (isinstance(value, dict) and value.get("$type") == "mapping"):
        return decode(value)
    _check_fields("mapping", value)
    decoded = {}
    for name, item in value["items"].items():
        decoded[name] = (yield from decode_rows(item)) if name == key else decode(item)
    return decoded


def batch_children(command_id, params):
    """The ids of a CAD.BATCH step's children, which its children's OutputRefs may name."""
    steps = params.get("steps") if command_id == "CAD.BATCH" and isinstance(params, dict) else None
    if not isinstance(steps, (list, tuple)):
        return frozenset()
    return frozenset(s["id"] for s in steps if isinstance(s, dict) and isinstance(s.get("id"), str))


def resolve_step(command_id, params, outputs, facade=None):
    """``resolve`` for one workflow step. BUG-150: a CAD.BATCH child may name
    an earlier child by OutputRef; that ref, and a face query on it, are left
    for the batch to resolve once the child has run."""
    local = batch_children(command_id, params)
    if not local:
        return resolve(params, outputs, facade)
    rest = resolve({k: v for k, v in params.items() if k != "steps"}, outputs, facade)
    return {**rest, "steps": resolve(params["steps"], outputs, None, local)}


def resolve(value, outputs, facade=None, local=frozenset()):
    """Replace OutputRefs by identifiers. With a facade, FaceQuerys are
    re-resolved against its document; without one they keep their query and
    only their body is resolved (a later resolve with a facade finishes them).
    OutputRefs to the ``local`` step ids are kept as they are."""
    if isinstance(value, OutputRef) and value.step in local:
        return value
    if isinstance(value, OutputRef):
        try:
            return outputs[value.step][value.index].identifier
        except (KeyError, IndexError) as exc:
            raise ValueError(f"Unavailable output {value.step}[{value.index}]") from exc
    if isinstance(value, FaceQuery):
        body = resolve(value.body, outputs, local=local)
        return FaceQuery(body, value.query, value.form) if facade is None else _face(facade, body, value)
    if isinstance(value, dict):
        return {k: resolve(v, outputs, facade, local) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return type(value)(resolve(v, outputs, facade, local) for v in value)
    return value


def _face(facade, body, face):
    from .errors import CadApiError  # noqa: PLC0415
    from .references import resolve_reference  # noqa: PLC0415

    try:
        answer = resolve_reference(facade.document, {**face.query, "body": body}, facade=facade)
    except CadApiError as exc:
        raise ValueError(f"{exc.code.value}: {exc}") from exc
    ref = answer["reference"]
    if face.form == "index":
        return int(ref[4:])
    if face.form == "dotted":
        return f"{body}.{ref}"
    if face.form == "support":
        return SupportReference(facade.document.Name, body, ref)
    return ref
