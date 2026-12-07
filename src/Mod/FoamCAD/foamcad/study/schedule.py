# SPDX-License-Identifier: LGPL-2.1-or-later
"""Design-point scheduling (Master Plan §18.5, §2.3, §20.5).

§2.3 gives FoamStudy "design-point scheduling". This module is not that
scheduler -- it is the shape a schedule has to have before FoamCAD will run
it, plus the ordinary generators (sweep, full factorial, an explicit table) a
test double or a real study can both produce.

Two properties are load-bearing and neither is decoration:

  * **A design point has a stable identity.** `point_id` is a digest of the
    canonical value map, so the same point requested twice by two different
    products is the same point, and a result filed against `dp_9f3c...` can be
    matched to the request that produced it without trusting an ordinal. It is
    also what makes the Facade's idempotency key derivable (§15.2, Contract
    A.5): a retried worker replays a key rather than inventing one.
  * **A schedule is deterministic.** §20.5 requires repeated processing of the
    same revision to be identical. A schedule ordered by dict iteration would
    make a study's point 7 differ between runs, and "design point 7 failed" is
    a sentence somebody will write in a report.

Screening happens here, at scheduling time, not at run time. A point the
design space certainly refuses never becomes a scheduled point at all -- it is
recorded in `Schedule.refused` with its reasons. That is FC8 exit criterion 3
("invalid variants never reach the mesher") enforced at the earliest place it
can be: such a point never reaches a kernel, let alone a mesher.

Pure. No FoamCAD, no clock, no randomness that is not seeded and reproducible.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass, field

from .space import DesignSpace, StudyError


def _canonical(values: dict) -> str:
    """The value map as one deterministic string.

    `sort_keys` plus `repr`-free JSON: two products must agree on the digest
    of a point, and Python's dict order is not a wire format.
    """
    return json.dumps(values, sort_keys=True, separators=(",", ":"), default=str)


def point_id(values: dict) -> str:
    """A stable ID for a design point, derived from its values alone.

    Content-addressed on purpose. Two studies that ask for the same geometry
    ask for the same point, and a cache (§14.5) keyed on an ordinal would miss
    that. Truncated to 16 hex characters: collision-free at any study size a
    human will schedule, and short enough to read in a directory name.
    """
    digest = hashlib.sha256(_canonical(values).encode("utf-8")).hexdigest()
    return f"dp_{digest[:16]}"


@dataclass(frozen=True)
class DesignPoint:
    """One point in the design space (§18.5's "FoamStudy selects design point").

    Frozen, and the values are a sorted tuple of pairs rather than a dict, so
    a point cannot be edited after it has been scheduled, digested, and handed
    to a worker. A point that mutated between its ID and its execution would
    make every provenance chain that cites it a lie.
    """

    point_id: str
    index: int
    items: tuple = ()
    origin: str = ""

    @classmethod
    def of(cls, values: dict, *, index: int = 0, origin: str = "") -> "DesignPoint":
        items = tuple(sorted((str(k), v) for k, v in values.items()))
        return cls(
            point_id=point_id(dict(items)),
            index=index,
            items=items,
            origin=origin,
        )

    @property
    def values(self) -> dict:
        return dict(self.items)

    def idempotency_key(self, *, study_id: str, step: object = "") -> str:
        """Contract A.5's key, derived rather than invented.

        Same study, same point, same step -> same key, so a worker that
        crashed after committing and retries gets the original result back
        instead of executing twice (§15.7).
        """
        suffix = f"-{step}" if step != "" else ""
        return f"{study_id}-{self.point_id}{suffix}"

    def to_dict(self) -> dict:
        return {
            "point_id": self.point_id,
            "index": self.index,
            "values": self.values,
            "origin": self.origin,
        }


@dataclass(frozen=True)
class RefusedPoint:
    """A point the design space refused before anything ran (FC8 criterion 3)."""

    point_id: str
    values: dict
    reasons: tuple[str, ...]
    origin: str = ""

    def to_dict(self) -> dict:
        return {
            "point_id": self.point_id,
            "values": dict(self.values),
            "reasons": list(self.reasons),
            "origin": self.origin,
        }


@dataclass
class Schedule:
    """An ordered, screened, deduplicated list of design points."""

    study_id: str = "study"
    points: list = field(default_factory=list)
    refused: list = field(default_factory=list)
    duplicates: list = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.points)

    def __iter__(self):
        return iter(self.points)

    def get(self, point_id: str) -> DesignPoint:
        for point in self.points:
            if point.point_id == point_id:
                return point
        raise StudyError(f"no scheduled point {point_id!r}")

    def to_dict(self) -> dict:
        return {
            "study_id": self.study_id,
            "scheduled": [p.to_dict() for p in self.points],
            "refused": [r.to_dict() for r in self.refused],
            "duplicates": list(self.duplicates),
            "counts": {
                "scheduled": len(self.points),
                "refused": len(self.refused),
                "duplicates": len(self.duplicates),
            },
        }


# ----------------------------------------------------------- generators


def explicit(rows) -> list[dict]:
    """A design table exactly as given. The DOE a study computed elsewhere."""
    out = []
    for row in rows:
        if not isinstance(row, dict):
            raise StudyError(
                f"a design table row is a mapping of variable -> value, got "
                f"{type(row).__name__}"
            )
        out.append(dict(row))
    return out


def sweep(baseline: dict, name: str, values) -> list[dict]:
    """One-at-a-time: move `name` through `values`, hold everything else.

    The commonest geometry study there is, and the one FC8's own check drives.
    """
    rows = []
    for value in values:
        row = dict(baseline)
        row[str(name)] = value
        rows.append(row)
    return rows


def full_factorial(levels: dict) -> list[dict]:
    """Every combination of the given levels, in a deterministic order.

    Sorted by variable name before the product is taken, so the ordering of
    the `levels` mapping cannot change which point is number 7.
    """
    names = sorted(levels)
    if not names:
        return []
    columns = [list(levels[n]) for n in names]
    return [dict(zip(names, combo)) for combo in itertools.product(*columns)]


# ------------------------------------------------------------ scheduling


def schedule(
    space: DesignSpace,
    rows,
    *,
    study_id: str = "study",
    deduplicate: bool = True,
) -> Schedule:
    """Screen, deduplicate, and order a set of candidate points.

    The three things that happen here, and why each is here rather than in the
    runner:

      1. **Screen** (§14.5). A point the space certainly refuses is recorded
         as refused and never scheduled. Doing it here means an inadmissible
         point costs no document, no kernel, and no worker.
      2. **Deduplicate** by content ID. A factorial crossed with a sweep
         repeats its baseline; running it twice produces two identical
         revisions and a study comparison with a phantom data point.
      3. **Order** deterministically -- by the order the caller gave, with
         index assigned after screening, so the surviving points are numbered
         1..n with no gaps. A gap would invite the reader to wonder what
         happened to point 4, and the answer is in `refused` where it belongs.
    """
    result = Schedule(study_id=str(study_id))
    seen: dict = {}

    for row in rows:
        values = dict(row)
        reasons = space.screen(values)
        identifier = point_id(values)
        if reasons:
            result.refused.append(
                RefusedPoint(
                    point_id=identifier,
                    values=values,
                    reasons=tuple(reasons),
                    origin="screened",
                )
            )
            continue
        if deduplicate and identifier in seen:
            result.duplicates.append(identifier)
            continue
        seen[identifier] = True
        result.points.append(
            DesignPoint.of(values, index=len(result.points) + 1, origin=study_id)
        )

    return result
