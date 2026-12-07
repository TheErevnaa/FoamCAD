# SPDX-License-Identifier: LGPL-2.1-or-later
"""Stable semantic identifiers.

Master Plan 12.2: every published named entity carries an immutable machine
identity that survives renaming, geometry edits, and regeneration.

A ULID is used rather than a UUID4 because it sorts lexicographically by
creation time, which makes journals and manifests readable in creation order
without a separate timestamp field. The format is fixed by 12.2's examples:

    surfreg_01J2M6W3JK8N8R4ZVX2E0B7H1A
    volreg_01J2M70DKX2R8C1MM8K3N8AYG4
    interface_01J2M71NCDXGE6Y8BP1FQK7V3P

The prefix is part of the identity, not decoration: it makes a mis-typed
reference (a volume ID passed where a surface ID belongs) a parse error rather
than a silent lookup miss.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from enum import Enum

# Crockford base32: excludes I, L, O, U to avoid transcription ambiguity.
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_DECODE = {c: i for i, c in enumerate(_ALPHABET)}

_TIME_LEN = 10  # 48 bits
_RAND_LEN = 16  # 80 bits
_ULID_LEN = _TIME_LEN + _RAND_LEN


class IdKind(str, Enum):
    """Entity kinds that carry a stable semantic identity.

    Values are the wire prefixes from Master Plan 12.2.
    """

    SURFACE_REGION = "surfreg"
    VOLUME_REGION = "volreg"
    INTERFACE = "interface"
    SELECTION_RULE = "selrule"
    PARAMETER = "param"
    REVISION = "rev"
    PUBLICATION = "pub"
    OPERATION = "op"
    PROJECT = "proj"
    REFERENCE = "ref"


_PATTERN = re.compile(
    r"^(?P<kind>[a-z]+)_(?P<ulid>[{}]{{{}}})$".format(_ALPHABET, _ULID_LEN)
)


def _encode(value: int, length: int) -> str:
    out = []
    for _ in range(length):
        out.append(_ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(out))


def _new_ulid(now_ms: int | None = None, randomness: bytes | None = None) -> str:
    """Build a ULID. Both components are injectable so tests are deterministic."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    if now_ms < 0 or now_ms >= (1 << 48):
        raise ValueError(f"timestamp out of 48-bit ULID range: {now_ms}")
    if randomness is None:
        randomness = os.urandom(10)
    if len(randomness) != 10:
        raise ValueError(f"ULID randomness must be 10 bytes, got {len(randomness)}")
    return _encode(now_ms, _TIME_LEN) + _encode(
        int.from_bytes(randomness, "big"), _RAND_LEN
    )


@dataclass(frozen=True, order=True)
class SemanticId:
    """An immutable, prefixed, time-sortable identity.

    Frozen and hashable so it can key the membership and mapping tables of
    Contract C without defensive copying.
    """

    kind: IdKind
    ulid: str

    def __post_init__(self) -> None:
        if len(self.ulid) != _ULID_LEN:
            raise ValueError(
                f"ULID must be {_ULID_LEN} characters, got {len(self.ulid)}: {self.ulid!r}"
            )
        bad = set(self.ulid) - set(_ALPHABET)
        if bad:
            raise ValueError(
                f"ULID contains non-Crockford-base32 characters {sorted(bad)}: {self.ulid!r}"
            )

    @classmethod
    def new(
        cls,
        kind: IdKind,
        *,
        now_ms: int | None = None,
        randomness: bytes | None = None,
    ) -> "SemanticId":
        return cls(kind=kind, ulid=_new_ulid(now_ms, randomness))

    @classmethod
    def parse(cls, text: str) -> "SemanticId":
        """Parse a wire-format ID.

        Raises ValueError on anything malformed. Callers reading manifests are
        expected to let this propagate: a corrupt ID in a published package is
        not something to paper over with a fallback.
        """
        match = _PATTERN.match(text)
        if not match:
            raise ValueError(f"malformed semantic ID: {text!r}")
        try:
            kind = IdKind(match.group("kind"))
        except ValueError:
            known = ", ".join(k.value for k in IdKind)
            raise ValueError(
                f"unknown semantic ID kind {match.group('kind')!r} in {text!r} "
                f"(known kinds: {known})"
            ) from None
        return cls(kind=kind, ulid=match.group("ulid"))

    @property
    def timestamp_ms(self) -> int:
        """Creation time in epoch milliseconds, recovered from the ULID."""
        value = 0
        for char in self.ulid[:_TIME_LEN]:
            value = (value << 5) | _DECODE[char]
        return value

    def __str__(self) -> str:
        return f"{self.kind.value}_{self.ulid}"


def new_surface_region_id(**kw) -> SemanticId:
    return SemanticId.new(IdKind.SURFACE_REGION, **kw)


def new_volume_region_id(**kw) -> SemanticId:
    return SemanticId.new(IdKind.VOLUME_REGION, **kw)


def new_interface_id(**kw) -> SemanticId:
    return SemanticId.new(IdKind.INTERFACE, **kw)


def new_selection_rule_id(**kw) -> SemanticId:
    """A saved selection rule or named selection (§12.7, §12.8).

    Rules carry an identity for the same reason regions do: §6.1 requires
    converting a saved selection into a dynamic rule and reinvoking it later,
    and a named region that points at "the rule called 'outer faces'" breaks
    the moment someone renames the rule.
    """
    return SemanticId.new(IdKind.SELECTION_RULE, **kw)


def new_revision_id(**kw) -> SemanticId:
    return SemanticId.new(IdKind.REVISION, **kw)


def new_publication_id(**kw) -> SemanticId:
    return SemanticId.new(IdKind.PUBLICATION, **kw)


def new_reference_id(**kw) -> SemanticId:
    """A durable reference to a model face or edge (identity.DurableRef): what a mate, a drawing
    dimension or a CFD region keeps instead of a ``FaceN`` index."""
    return SemanticId.new(IdKind.REFERENCE, **kw)
