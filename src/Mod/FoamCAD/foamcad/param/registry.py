# SPDX-License-Identifier: LGPL-2.1-or-later
"""The parameter registry (Master Plan §14.2, §14.5, FC8).

§14.2's metadata list, as a data model, plus the ordering and constraint rules
that make a design point either valid or refused.

Pure, like `semantic`. A parameter is data: FoamStudy has to reason about one
without opening a document (§14.5 -- "so FoamStudy and FoamAgent can reason
about it for safe caching without executing anything"), and a registry that
needed a kernel could not be asked offline.

Three properties carry FC8's exit criteria and are worth naming here:

  * `may_change_topology` decides whether a design point can be accepted
    automatically. A parameter that only stretches a pad keeps every face; one
    that can merge two faces can silently move an inlet onto a wall.
  * `may_invalidate_names` is what "critical boundary names remain valid or
    block the failed design point" is checked against.
  * `impact` is §14.5's declaration, reused from the Observer rather than
    reinvented, so caching and invalidation agree with the rest of the product.
"""

from __future__ import annotations

import ast
import bisect
import heapq
import itertools
import os
import weakref
from dataclasses import dataclass, field
from enum import Enum

from ..observer.dependency import ImpactDeclaration
from ..semantic.ids import IdKind, SemanticId
from ..semantic.names import WRITES, NameTriple, wrote
from . import dimensions as D
from .formula import (
    FormulaError,
    dependencies,
    dimension_of,
    evaluate_typed,
    parse,
)


class ParameterError(ValueError):
    """A parameter is not usable as declared."""


class IncrementalMismatch(AssertionError):
    """BUG-2328 verification: an incremental result differs from the full one. A bug, never a user error."""


def verify_incremental() -> bool:
    """FOAMCAD_VERIFY_INCREMENTAL=1 (run_checks and the unit suite): check every incremental shortcut."""
    return os.environ.get("FOAMCAD_VERIFY_INCREMENTAL") == "1"


#: BUG-2328: evaluation orders by the (export name, formula) pairs that alone decide them.
_ORDER_MEMO: dict[tuple, tuple] = {}
#: BUG-2328: Parameter content stamps, one per field write, never reused in a process.
_STAMPS = itertools.count(1)
#: BUG-2328: this process, so a `parameters_stamp` cache restored from another process never matches.
_EPOCH = int.from_bytes(os.urandom(8), "little")
#: BUG-2328: Parameter field writes and `parameters` dict changes; with `names.WRITES` (in-place NameTriple and
#: Binding writes) it decides when `parameters_stamp` takes a fresh value.
WRITES_OWN = [0]
#: BUG-2328: the writes `_Index` depends on: the parameters dict, and the Parameter fields in `_INDEXED_FIELDS`.
STRUCTURE = [0]
#: BUG-2328: the Parameter fields `_Index` reads (ids, export names, formulas, dimensions, constraints). A bind writes
#: `binding` / `extra_bindings` and a regenerate writes `value`; neither rebuilds the index.
_INDEXED_FIELDS = frozenset({"param_id", "names", "formula", "dimension", "constraints"})
#: BUG-2328: id(registry) -> (weakref to the registry, (STRUCTURE, names.WRITES) when valid, _Index). Weak (BUG-2533):
#: a closed document's registry, and the parameters its index holds, go with it.
_INDEXES: dict = {}
#: BUG-3512: (id, weakref) of registries that died. The weakref callback runs whenever the garbage collector does,
#: including inside `next(reversed(_INDEXES))` in `_index`; deleting there raised "dictionary changed size during
#: iteration" out of PARAM.REGISTER. The callback only notes the death; `_purge_dead` removes the entries.
_DEAD: list = []


def _index_entry(registry, key, index) -> tuple:
    def drop(ref, number=id(registry)):
        _DEAD.append((number, ref))
    return (weakref.ref(registry, drop), key, index)


def _purge_dead() -> None:
    """Remove the entries of registries that died (BUG-3512), outside any iteration over `_INDEXES`."""
    while _DEAD:
        number, ref = _DEAD.pop()
        entry = _INDEXES.get(number)
        if entry is not None and entry[0] is ref:
            del _INDEXES[number]
#: BUG-2328: Parameters written in place and `parameters` keys changed since the facade's last snapshot
#: (`dispatch._freeze` empties both), so a snapshot recopies only those. Capped like `names.DIRTY`; LOST counts
#: what the cap dropped and the bulk changes (clear, update) that name no key, and then everything is recopied.
DIRTY_PARAMETERS: list = []
DIRTY_KEYS: list = []
LOST = [0]
#: BUG-2328: the parameter ids written (a Parameter field write, a `parameters` key change) in order, for head_state's
#: per-registry pieces. Unlike DIRTY_PARAMETERS the facade never clears it: a reader keeps its own position.
#: LOG_BASE[0] is the position of LOG[0]; past LOG_LIMIT the older half is dropped and readers behind it start over.
#: LOG_UNKNOWN stands for a change that names no id (a bulk dict change, an id rewrite): readers start over. Ids only,
#: never the Parameters, so the log keeps no document alive (BUG-2533).
LOG: list = []
LOG_BASE = [0]
LOG_LIMIT = 8192
LOG_UNKNOWN = object()


#: On only while revision.persistence keeps a registry's pieces (the log's one reader): with no reader, nothing is
#: logged, and a reader trims what it has read, so the log does not hold parameter ids across documents (q19 on
#: build 7: +170 SemanticIds per airliner cycle kept here pinned pymalloc arenas).
LOG_ON = [False]


def _log(item) -> None:
    if not LOG_ON[0]:
        return
    LOG.append(item)
    if len(LOG) > LOG_LIMIT:
        drop = len(LOG) // 2
        del LOG[:drop]
        LOG_BASE[0] += drop


def log_on() -> None:
    LOG_ON[0] = True


def log_off() -> None:
    """No reader is left: stop logging and drop what was logged (positions stay monotonic)."""
    LOG_ON[0] = False
    LOG_BASE[0] += len(LOG)
    LOG.clear()


def trim_log(position: int) -> None:
    """Drop the entries before `position` (every reader has read them)."""
    drop = position - LOG_BASE[0]
    if drop > 0:
        del LOG[:drop]
        LOG_BASE[0] += drop


def _dirty(entries: list, item) -> None:
    if len(entries) < 4096:
        entries.append(item)
    else:
        LOST[0] += 1


class _StampedDict(dict):
    """`ParameterRegistry.parameters`: every mutation counts as a write for `parameters_stamp` (BUG-2328).
    Copies and pickles rebuild through `dict(...)`, which writes nothing."""

    def __setitem__(self, key, value):
        dict.__setitem__(self, key, value)
        _wrote_key(key)

    def __delitem__(self, key):
        dict.__delitem__(self, key)
        _wrote_key(key)

    def pop(self, key, *default):
        _wrote_key(key)
        return dict.pop(self, key, *default)

    def popitem(self):
        key, value = dict.popitem(self)
        _wrote_key(key)
        return key, value

    def clear(self):
        dict.clear(self)
        _wrote_key(None)

    def update(self, *args, **kwargs):
        dict.update(self, *args, **kwargs)
        _wrote_key(None)

    def setdefault(self, key, default=None):
        _wrote_key(key)
        return dict.setdefault(self, key, default)

    def __ior__(self, other):
        dict.update(self, other)
        _wrote_key(None)
        return self

    def __reduce__(self):
        return _StampedDict, (dict(self),)


class StampedBuilt(dict):
    """`ParameterRegistry.built`: `stamp` is process-unique and taken afresh on every change, so head_state keys
    the dict by it in O(1) (BUG-2328). Like a Parameter's own stamp it does not see a value changed in place.
    `writes` lists the keys changed, in order (None: keys not named), so head_state re-encodes only those; past
    4096 it starts over in a new `generation`. Copies and pickles rebuild through `dict(...)` and take a fresh stamp."""

    def __init__(self, *args, **kwargs):
        dict.__init__(self, *args, **kwargs)
        self.stamp = next(_STAMPS)
        self.generation, self.writes = 0, []

    def _moved(self, key):
        self.stamp = next(_STAMPS)
        if len(self.writes) >= 4096:
            self.generation, self.writes = self.generation + 1, []
        self.writes.append(key)

    def __setitem__(self, key, value):
        dict.__setitem__(self, key, value)
        self._moved(key)

    def __delitem__(self, key):
        dict.__delitem__(self, key)
        self._moved(key)

    def pop(self, key, *default):
        self._moved(key)
        return dict.pop(self, key, *default)

    def popitem(self):
        self._moved(None)
        return dict.popitem(self)

    def clear(self):
        dict.clear(self)
        self._moved(None)

    def update(self, *args, **kwargs):
        dict.update(self, *args, **kwargs)
        self._moved(None)

    def setdefault(self, key, default=None):
        self._moved(key)
        return dict.setdefault(self, key, default)

    def __ior__(self, other):
        dict.update(self, other)
        self._moved(None)
        return self

    def __reduce__(self):
        return StampedBuilt, (dict(self),)


def _wrote_key(key) -> None:
    """A `parameters` dict changed at `key` (None: at keys not named)."""
    WRITES_OWN[0] += 1
    STRUCTURE[0] += 1
    if key is None:
        LOST[0] += 1
        _log(LOG_UNKNOWN)
    else:
        _dirty(DIRTY_KEYS, key)
        _log(key)


def _reads(text: str, names) -> bool:
    """True when the condition `text` names one of `names`, or cannot be parsed (then it is checked)."""
    try:
        return not dependencies(text).isdisjoint(names)
    except FormulaError:
        return True


class ParameterType(str, Enum):
    """§14.2: continuous, integer, discrete, Boolean, or categorical."""

    CONTINUOUS = "continuous"
    INTEGER = "integer"
    DISCRETE = "discrete"
    BOOLEAN = "boolean"
    CATEGORICAL = "categorical"


class BindingKind(str, Enum):
    """Where a parameter's value actually lands (§14.1, §14.4).

    `DIRECT_EDIT` is the §14.4 case and is deliberately distinct: those are
    "FoamCAD parameters wrapped around direct edits, not recovered original CAD
    intent", and the distinction has to survive into the data or a user will
    read a recovered feature tree that does not exist.
    """

    NONE = "none"
    PROPERTY = "property"
    SKETCH = "sketch"
    SPREADSHEET = "spreadsheet"
    DIRECT_EDIT = "direct_edit"


def new_parameter_id(**kw) -> SemanticId:
    """A stable parameter ID (§14.2, §12.2's wire prefix `param`)."""
    return SemanticId.new(IdKind.PARAMETER, **kw)


@dataclass
class Binding:
    """The document property a parameter drives (§14.2: source document property)."""

    kind: BindingKind = BindingKind.NONE
    object_name: str = ""
    #: A property name, a sketch constraint name, or a spreadsheet alias.
    target: str = ""

    def __setattr__(self, name, value) -> None:
        if name in self.__dict__:
            wrote(self)  # BUG-2328: `p.binding.target = ...` moves `parameters_stamp`
        object.__setattr__(self, name, value)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind.value,
            "object_name": self.object_name,
            "target": self.target,
        }


@dataclass
class Parameter:
    """§14.2's metadata, in full.

    Every field on that list is here. The ones that look like bookkeeping are
    not: `may_change_topology` is the difference between a design point that
    can be accepted unattended and one that must be reviewed, and getting it
    wrong is how a study publishes a case whose inlet moved.
    """

    param_id: SemanticId
    names: NameTriple
    kind: ParameterType = ParameterType.CONTINUOUS
    description: str = ""

    unit: str = ""
    dimension: str = ""

    value: object = 0.0
    default: object = 0.0
    minimum: float | None = None
    maximum: float | None = None
    #: For DISCRETE and CATEGORICAL.
    choices: tuple = ()

    formula: str = ""
    constraints: tuple[str, ...] = ()
    binding: Binding = field(default_factory=Binding)
    #: Further targets driven by the same value (BUG-2277); `binding` stays the first.
    extra_bindings: tuple[Binding, ...] = ()

    may_change_topology: bool = False
    requires_remeshing: bool = True
    may_invalidate_names: bool = False
    impact: ImpactDeclaration = field(default_factory=ImpactDeclaration.everything)
    #: BUG-2734: the part or category the parameter is filed under in the Parameters dialog ("" = none).
    group: str = ""

    def __setattr__(self, name, value) -> None:
        """BUG-2328: every field write takes a fresh stamp, so `head_state` can reuse this parameter's
        encoded piece while the stamp is unchanged. A copy or an unpickled snapshot keeps the stamp of the
        content it copied; nested NameTriple and Binding fields are read on each use, not stamped."""
        if name in self.__dict__:
            WRITES_OWN[0] += 1  # construction is not a write: a new Parameter reaches a registry by a dict write
            if name in _INDEXED_FIELDS:
                STRUCTURE[0] += 1
            _dirty(DIRTY_PARAMETERS, self)
            _log(LOG_UNKNOWN if name == "param_id" else self.param_id)
        object.__setattr__(self, name, value)
        object.__setattr__(self, "_stamp", next(_STAMPS))

    def __post_init__(self) -> None:
        if self.param_id.kind is not IdKind.PARAMETER:
            raise ParameterError(
                f"a Parameter needs an ID of kind 'param', got "
                f"{self.param_id.kind.value!r}"
            )
        if self.kind in (ParameterType.DISCRETE, ParameterType.CATEGORICAL):
            if not self.choices:
                raise ParameterError(
                    f"{self.display_name!r} is {self.kind.value} but lists no "
                    f"choices; there is nothing it could be set to"
                )
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ParameterError(
                f"{self.display_name!r} has minimum {self.minimum} above "
                f"maximum {self.maximum}"
            )
        if self.formula:
            dependencies(self.formula)  # raises FormulaError on a bad grammar

    @property
    def display_name(self) -> str:
        return self.names.display_name

    @property
    def export_name(self) -> str:
        return self.names.export_name

    @property
    def dims(self) -> tuple:
        """This parameter's dimension as an exponent vector (length, angle)."""
        return D.vector_of(self.dimension)

    @property
    def all_bindings(self) -> tuple[Binding, ...]:
        """Every target this parameter drives, the first binding first (BUG-2277)."""
        first = (self.binding,) if self.binding.kind is not BindingKind.NONE else ()
        return first + tuple(b for b in self.extra_bindings if b.kind is not BindingKind.NONE)

    @property
    def is_driven(self) -> bool:
        """True when a formula owns this value, so a user may not set it."""
        return bool(self.formula)

    def dependencies(self) -> set[str]:
        return dependencies(self.formula) if self.formula else set()

    def formula_fits(self, got: tuple) -> bool:
        """True when a formula of dimension `got` may drive this parameter.

        BUG-2325: a formula of bare numbers only ('-14 - 4', '0') is a scalar; it takes the parameter's
        declared dimension, read in the canonical unit (mm, deg, mm2, mm3) as BUG-600 reads a bare number.
        """
        return got == self.dims or (got == D.SCALAR and not self.dependencies())

    def coerce(self, value):
        """Bring a value to this parameter's type, or refuse it.

        Refusing is the point. A study driving `count=3.5` on an integer
        parameter has made an error, and rounding it silently produces a
        design point nobody chose -- which then gets meshed, solved and
        reported as if it were the one requested.
        """
        if self.kind is ParameterType.BOOLEAN:
            if isinstance(value, bool):
                return value
            raise ParameterError(
                f"{self.display_name!r} is boolean; {value!r} is not True or False"
            )
        if self.kind is ParameterType.CATEGORICAL:
            if value in self.choices:
                return value
            raise ParameterError(
                f"{self.display_name!r} is categorical; {value!r} is not one of "
                f"{list(self.choices)}"
            )
        if self.kind is ParameterType.INTEGER:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ParameterError(
                    f"{self.display_name!r} is an integer parameter; {value!r} "
                    f"is not a number"
                )
            if float(value) != int(value):
                raise ParameterError(
                    f"{self.display_name!r} is an integer parameter; {value!r} "
                    f"is not whole. Rounding it would run a design point "
                    f"nobody asked for."
                )
            return int(value)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ParameterError(
                f"{self.display_name!r} is numeric; {value!r} is not a number"
            )
        value = float(value)
        if self.kind is ParameterType.DISCRETE and value not in [
            float(c) for c in self.choices
        ]:
            raise ParameterError(
                f"{self.display_name!r} is discrete; {value} is not one of "
                f"{list(self.choices)}"
            )
        return value

    def check_range(self, value) -> None:
        """§14.2's minimum and maximum."""
        if self.kind in (ParameterType.BOOLEAN, ParameterType.CATEGORICAL):
            return
        if self.minimum is not None and value < self.minimum:
            raise ParameterError(
                f"{self.display_name!r} = {value} is below its minimum "
                f"{self.minimum}"
            )
        if self.maximum is not None and value > self.maximum:
            raise ParameterError(
                f"{self.display_name!r} = {value} is above its maximum "
                f"{self.maximum}"
            )

    def to_dict(self) -> dict:
        return {
            "param_id": str(self.param_id),
            "display_name": self.display_name,
            "export_name": self.export_name,
            "description": self.description,
            "type": self.kind.value,
            "unit": self.unit,
            "dimension": self.dimension,
            "value": self.value,
            "default": self.default,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "choices": list(self.choices),
            "formula": self.formula,
            "dependencies": sorted(self.dependencies()),
            "constraints": list(self.constraints),
            "binding": self.binding.to_dict(),
            "extra_bindings": [b.to_dict() for b in self.extra_bindings],
            "may_change_topology": self.may_change_topology,
            "requires_remeshing": self.requires_remeshing,
            "may_invalidate_names": self.may_invalidate_names,
            "impact": sorted(a.value for a in self.impact.affected_artifacts()),
            "group": self.group,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Parameter":
        from ..observer.dependency import Artifact

        impact_fields = {
            Artifact.AUTHORING_DOCUMENT.value: ("authoring_recompute",),
            Artifact.EVALUATED_GEOMETRY.value: ("exact_geometry",),
            Artifact.SEMANTIC_MEMBERSHIPS.value: ("semantic_membership",),
            Artifact.VALIDATION_EVIDENCE.value: ("geometry_validation",),
            Artifact.GEOMETRY_PUBLICATION.value: ("publication", "tessellation"),
            Artifact.MESH_REVISION.value: ("mesh_generation",),
            Artifact.SOLVER_CASE_REVISION.value: ("solver_setup",),
            Artifact.RESULT_REVISION.value: ("solver_execution", "result_extraction"),
            Artifact.REPORT_REVISION.value: ("report_generation",),
        }
        flags = {}
        for artifact in data.get("impact", ()):
            for name in impact_fields.get(artifact, ()):
                flags[name] = True
        binding = data.get("binding") or {}
        return cls(
            param_id=SemanticId.parse(data["param_id"]),
            names=NameTriple(display_name=data["display_name"],
                             export_name=data["export_name"]),
            kind=ParameterType(data.get("type", ParameterType.CONTINUOUS.value)),
            description=data.get("description", ""),
            unit=data.get("unit", ""),
            dimension=data.get("dimension", ""),
            value=data.get("value", 0.0),
            default=data.get("default", 0.0),
            minimum=data.get("minimum"),
            maximum=data.get("maximum"),
            choices=tuple(data.get("choices", ())),
            formula=data.get("formula", ""),
            constraints=tuple(data.get("constraints", ())),
            binding=Binding(kind=BindingKind(binding.get("kind", BindingKind.NONE.value)),
                            object_name=binding.get("object_name", ""),
                            target=binding.get("target", "")),
            extra_bindings=tuple(
                Binding(kind=BindingKind(b.get("kind", BindingKind.NONE.value)),
                        object_name=b.get("object_name", ""), target=b.get("target", ""))
                for b in data.get("extra_bindings", ())),
            may_change_topology=bool(data.get("may_change_topology", False)),
            requires_remeshing=bool(data.get("requires_remeshing", True)),
            may_invalidate_names=bool(data.get("may_invalidate_names", False)),
            impact=ImpactDeclaration(**flags),
            group=str(data.get("group", "") or ""),
        )


class _Index:
    """BUG-2328: what a registry's names and formulas decide, kept across value writes (`ParameterRegistry._index`):
    parameters by export name, each one's dependencies and dimension, who reads each name, the names whose formula
    reads an undefined name, those with constraints, the evaluation order (names) and the ids in `__iter__`
    order (both None until asked)."""

    __slots__ = ("by_name", "deps", "readers", "dims", "unresolved", "constrained", "order", "ids")

    def __init__(self, parameters) -> None:
        self.by_name, self.deps, self.readers, self.dims = {}, {}, {}, {}
        self.constrained, self.order, self.ids = set(), None, None
        for parameter in parameters:
            self._note(parameter)
        known = self.by_name.keys()
        self.unresolved = {name for name, deps in self.deps.items() if not deps <= known}

    def _note(self, parameter) -> None:
        name = parameter.export_name
        self.by_name[name] = parameter
        deps = self.deps[name] = frozenset(dependencies(parameter.formula)) if parameter.formula else frozenset()
        for dep in deps:
            self.readers.setdefault(dep, set()).add(name)
        self.dims[name] = parameter.dims
        if parameter.constraints:
            self.constrained.add(name)

    def added(self, parameter) -> None:
        """`parameter` (a new export name) was added to the dict this index describes."""
        self._note(parameter)
        if self.ids is not None:
            bisect.insort(self.ids, parameter.param_id, key=str)
        name, known = parameter.export_name, self.by_name.keys()
        if not self.deps[name] <= known:
            self.unresolved.add(name)
        readers = self.readers.get(name, ())
        for reader in readers:
            if reader in self.unresolved and self.deps[reader] <= known:
                self.unresolved.discard(reader)
        if self.order is not None:
            if readers:  # a forward reference now resolves: the order around it changes
                self.order = None
                return
            # Kahn pops the smallest ready name. The new name has no readers, so it only joins the ready set once
            # its last input is out, and is popped at the first step whose old pick sorts after it.
            order = self.order
            at = max((order.index(d) + 1 for d in self.deps[name] if d in known and d != name), default=0)
            while at < len(order) and order[at] < name:
                at += 1
            order.insert(at, name)


@dataclass
class ParameterRegistry:
    """Every parameter in a project (§14.2).

    Keyed by stable ID; export names are unique, because formulas refer to them
    and two parameters answering to one name is an expression whose meaning
    depends on dict order.
    """

    parameters: dict[SemanticId, Parameter] = field(default_factory=dict)
    #: PM-5 part configurations, in creation order (see param/configs.py): each
    #: {"name", "values": {export_name: value}, "suppressed": [object names],
    #: "properties": {part_number, description, material}, "suppressed_ids": {object name: object id}}.
    configurations: list = field(default_factory=list)
    #: Name of the configuration the model currently shows; "" when none.
    active_configuration: str = ""
    #: F-12-22: {object name: object id} of the features the configurations suppressed last; None: never recorded (a
    #: file of an older version, see `configs.adopt`).
    config_suppressed: dict | None = None
    #: What `configs.adopt` has to say about such a file; not saved.
    config_notes: list = field(default_factory=list, repr=False)
    #: BUG-2478: {export_name: value} the model was last built with (PARAM.REGISTER, a design point that rebuilt).
    #: A value that differs is set but not regenerated yet: PARAM.SET without rebuild, or a refused PARAM.REGENERATE.
    built: dict = field(default_factory=dict)
    #: F-12-4: {object name: id of the object the bindings to that name mean}; see `param/targets.py`.
    targets: dict = field(default_factory=dict)
    #: Export names whose stored dimension `from_dict` corrected (BUG-602); not saved.
    migrated: list = field(default_factory=list, repr=False)

    def __setattr__(self, name, value) -> None:
        if name == "parameters":
            value = value if value.__class__ is _StampedDict else _StampedDict(value)
            WRITES_OWN[0] += 1
            STRUCTURE[0] += 1
            _log(LOG_UNKNOWN)
        elif name == "built" and value.__class__ is not StampedBuilt:
            value = StampedBuilt(value)  # BUG-2328: keyed by its stamp, not read entry by entry per command
        object.__setattr__(self, name, value)

    @property
    def parameters_stamp(self) -> int:
        """BUG-2328 (PERF/2328-counter-api.md): a process-unique int that moves whenever anything a parameter
        of `parameters` encodes may have changed: a Parameter, Binding or NameTriple field write, or any change
        to the dict. Over-bumps (any such write anywhere) are allowed; equal values mean equal content."""
        seen = (_EPOCH, WRITES_OWN[0], WRITES[0])
        mine = self.__dict__.get("_parameters_stamp")
        if mine is None or mine[0] != seen:
            mine = (seen, next(_STAMPS))
            object.__setattr__(self, "_parameters_stamp", mine)
        return mine[1]

    def _index(self) -> _Index:
        """BUG-2328: the names-and-formulas index, rebuilt only after a write it depends on."""
        key = (STRUCTURE[0], WRITES[0])
        if _DEAD:
            _purge_dead()
        hit = _INDEXES.get(id(self))
        if hit is not None and hit[0]() is self and hit[1] == key:
            if next(reversed(_INDEXES)) != id(self):  # most recently used last: the facade's copies age out first
                _INDEXES[id(self)] = _INDEXES.pop(id(self))
            return hit[2]
        index = _Index(self.parameters.values())
        _INDEXES.pop(id(self), None)
        while len(_INDEXES) >= 64:  # BUG-2328: drop the least recently used, not the live registry's index too
            del _INDEXES[next(iter(_INDEXES))]
        _INDEXES[id(self)] = _index_entry(self, key, index)
        return index

    def __len__(self) -> int:
        return len(self.parameters)

    def __iter__(self):
        index = self._index()  # BUG-2328: the sorted ids are kept by the index, not sorted per call
        if index.ids is None:
            index.ids = sorted(self.parameters, key=str)
        parameters = self.parameters
        return iter([parameters[pid] for pid in index.ids])

    def add(self, parameter: Parameter) -> None:
        index = self._index()
        clash = index.by_name.get(parameter.export_name)
        if clash is not None:
            raise ParameterError(
                f"export name {parameter.export_name!r} is already used by "
                f"{clash.display_name!r}. Formulas refer to parameters by "
                f"export name, so two would make an expression's meaning depend "
                f"on iteration order."
            )
        replaces = parameter.param_id in self.parameters
        self.parameters[parameter.param_id] = parameter
        if replaces:
            _INDEXES.pop(id(self), None)
        else:  # BUG-2328: the index follows the one new name instead of being rebuilt
            index.added(parameter)
            _INDEXES[id(self)] = _index_entry(self, (STRUCTURE[0], WRITES[0]), index)
            if verify_incremental():
                full = _Index(self.parameters.values())
                if (full.unresolved, full.readers, full.deps) != (index.unresolved, index.readers, index.deps):
                    raise IncrementalMismatch(f"the parameter index after adding {parameter.export_name!r} "
                                              f"differs from a rebuilt one")
                if index.order is not None and index.order != self._kahn(full):
                    raise IncrementalMismatch(f"the evaluation order after adding {parameter.export_name!r} "
                                              f"differs from a full one: {index.order}")
        try:
            # BUG-2328: a new name can only break itself, what reads it, or a cycle through it.
            self.validate(only={parameter.export_name})
        except ParameterError:
            # A refused definition leaves nothing behind.
            del self.parameters[parameter.param_id]
            raise

    def get(self, param_id: SemanticId) -> Parameter:
        try:
            return self.parameters[param_id]
        except KeyError:
            raise KeyError(f"no parameter {param_id}") from None

    def find_by_export_name(self, export_name: str) -> Parameter | None:
        for parameter in self.parameters.values():
            if parameter.export_name == export_name:
                return parameter
        return None

    def values(self) -> dict[str, object]:
        """Current values, keyed by export name -- a formula's scope."""
        return {p.export_name: p.value for p in self.parameters.values()}

    def mark_built(self, names=None) -> None:
        """BUG-2478: the model now holds the current values (of `names`, or of every parameter)."""
        if names is not None and len(names) <= 1:  # BUG-2328: one name needs no scan (nor an order)
            for name in names:
                parameter = self._index().by_name.get(name)
                if parameter is not None:
                    self.built[name] = parameter.value
            return
        for p in self.parameters.values():
            if names is None or p.export_name in names:
                self.built[p.export_name] = p.value

    def pending(self, set_only: bool = False) -> dict[str, object]:
        """BUG-2478: {export_name: value the model is built with} for each parameter whose value differs from it,
        i.e. set but not regenerated. `set_only` leaves out formula-driven ones (they follow what they read)."""
        return {p.export_name: self.built[p.export_name] for p in self.parameters.values()
                if p.export_name in self.built and self.built[p.export_name] != p.value
                and not (set_only and p.is_driven)}

    # -- ordering ------------------------------------------------------

    def validate(self, only=None) -> None:
        """Refuse a definition set that has a cycle or a dimension mismatch.

        Called whenever a parameter is added or its formula changes. A formula
        whose names are not all defined yet (a forward reference) is checked
        again when the missing name is added.

        `only` (BUG-2328, `add`): the names just added to a registry that was valid.
        Only those, the formulas and constraints that read them, and a cycle through
        them are checked; FOAMCAD_VERIFY_INCREMENTAL=1 also runs the full check.
        """
        if only is not None and verify_incremental():
            try:
                self.validate()
                full = None
            except ParameterError as exc:
                full = str(exc)
            try:
                self._validate(only)
            except ParameterError as exc:
                if str(exc) != full:
                    raise IncrementalMismatch(f"validate(only={sorted(only)}): {exc} != {full}") from None
                raise
            if full is not None:
                raise IncrementalMismatch(f"validate(only={sorted(only)}) passed; the full check says {full}")
            return
        self._validate(only)

    def _cycle_through(self, names) -> bool:
        index = self._index()
        by_name, deps = index.by_name, index.deps
        for start in names:
            seen, todo = set(), list(deps[start] if start in by_name else ())
            while todo:
                name = todo.pop()
                if name == start:
                    return True
                if name not in seen and name in by_name:
                    seen.add(name)
                    todo.extend(deps[name])
        return False

    def _validate(self, only) -> None:
        if only is None or self._cycle_through(only):
            self._assert_acyclic()  # raises the full check's message
        index = self._index()
        known = index.dims
        if only is None:
            checked = constrained = sorted(self.parameters.values(), key=lambda p: p.export_name)
        else:  # BUG-2328: only the names added and their direct readers, from the index
            names = set(only).union(*(index.readers.get(name, ()) for name in only))
            checked = sorted((index.by_name[n] for n in names if n in index.by_name), key=lambda p: p.export_name)
            constrained = [index.by_name[n] for n in sorted(index.constrained)]
        for parameter in checked:
            if not parameter.formula or not index.deps[parameter.export_name] <= known.keys():
                continue
            try:
                got = dimension_of(parameter.formula, known)
            except FormulaError as exc:
                raise ParameterError(f"{parameter.display_name!r}: {exc}") from None
            if not parameter.formula_fits(got):
                raise ParameterError(
                    f"{parameter.display_name!r} is a {D.name_of(parameter.dims)} "
                    f"but its formula {parameter.formula!r} is a {D.name_of(got)}"
                )
        for parameter in constrained:
            for constraint in parameter.constraints:
                if only is None or parameter.export_name in only or _reads(constraint, only):
                    self._check_constraint(parameter, constraint, known)

    def _check_constraint(self, parameter: Parameter, constraint: str, known) -> None:
        """BUG-601: a constraint is a dimension-checked condition, like a formula."""
        problem = constraint_problem(constraint, known, forward_ok=True)
        if problem:
            raise ParameterError(
                f"{parameter.display_name!r}: constraint {constraint!r}: {problem}"
            )

    def infer_dimension(self, formula: str) -> str:
        """The dimension name a formula yields over the registered parameters."""
        known = self._index().dims  # BUG-2328
        try:
            got = dimension_of(formula, known)
        except FormulaError as exc:
            raise ParameterError(str(exc)) from None
        name = D.name_of(got)
        if name not in D.BY_NAME:
            raise ParameterError(
                f"{formula!r} is a {name}, which a parameter cannot hold; "
                f"supported: length, angle, area, volume, scalar"
            )
        return name

    def _find_cycle(self, by_name, remaining) -> list[str]:
        """One actual cycle among `remaining`, as a closed path: a, b, a."""
        for start in sorted(remaining):
            path = [start]
            while True:
                nxt = sorted(d for d in by_name[path[-1]].dependencies() if d in remaining)
                if not nxt:
                    break
                step = nxt[0]
                if step in path:
                    return path[path.index(step):] + [step]
                path.append(step)
        return sorted(remaining)

    def _assert_acyclic(self) -> None:
        """A formula cycle is a hang, so it is refused at registration.

        Found when the parameter is added rather than when the study runs at
        3am: `a = b + 1` and `b = a + 1` is a definition with no value, and
        evaluating it would recurse until the stack ends.
        """
        self.evaluation_order()

    def evaluation_order(self) -> list[Parameter]:
        """Parameters in dependency order, driven ones after their inputs.

        Kahn's algorithm over export names. Sorted at each step so the order is
        deterministic: §20.5 wants repeated processing of the same revision to
        be identical, and an evaluation order that depended on dict iteration
        would make a formula's rounding differ between runs.
        """
        index = self._index()
        if index.order is None:  # BUG-2328: kept by the index across value writes, extended by `add`
            index.order = self._kahn(index)
        by_name = index.by_name
        return [by_name[name] for name in index.order]

    def evaluation_names(self) -> list[str]:
        """The export names of `evaluation_order()`, without a lookup per name (BUG-2328)."""
        index = self._index()
        if index.order is None:
            index.order = self._kahn(index)
        return list(index.order)

    def _kahn(self, index) -> list[str]:
        by_name = index.by_name
        # BUG-2328: the order depends only on the names and formulas, so it is memoised by them.
        key = tuple((name, p.formula) for name, p in by_name.items())
        known = _ORDER_MEMO.get(key)
        if known is not None:
            return list(known)
        incoming = {name: {d for d in index.deps[name] if d in by_name} for name in by_name}
        # BUG-2328: a reverse map and a heap give the same smallest-ready-name-first
        # order as re-sorting after every step, in O(P log P) instead of O(P^2).
        dependents: dict[str, list[str]] = {}
        for name, deps in incoming.items():
            for dep in deps:
                dependents.setdefault(dep, []).append(name)

        ready = [name for name, deps in incoming.items() if not deps]
        heapq.heapify(ready)
        order: list[str] = []
        while ready:
            name = heapq.heappop(ready)
            order.append(name)
            for other in dependents.get(name, ()):
                deps = incoming[other]
                deps.discard(name)
                if not deps:
                    heapq.heappush(ready, other)

        if len(order) < len(by_name):
            cycle = self._find_cycle(by_name, set(by_name) - set(order))
            raise ParameterError(
                f"the formulas of {sorted(set(cycle))} form a cycle: "
                f"{' -> '.join(cycle)}. Each waits on another, so none has a "
                f"value. Evaluating it would not terminate."
            )
        while len(_ORDER_MEMO) >= 64:  # BUG-2328: least recently stored first
            del _ORDER_MEMO[next(iter(_ORDER_MEMO))]
        _ORDER_MEMO[key] = tuple(order)
        return order

    def unresolved_names(self) -> set[str]:
        """The names formulas read that no parameter exports (BUG-2328: from the index, not every formula)."""
        index = self._index()
        known = index.by_name.keys()
        return {d for name in index.unresolved for d in index.deps[name]} - known

    def dependents_of(self, names) -> list[Parameter]:
        """`names` and every parameter whose formula reads them, directly or not, in evaluation order (BUG-2328)."""
        index = self._index()
        readers, by_name = index.readers, index.by_name
        hit, todo = set(), list(names)
        while todo:
            name = todo.pop()
            if name not in hit:
                hit.add(name)
                todo.extend(readers.get(name, ()))
        if index.order is None:
            self.evaluation_order()
        order = index.order
        if len(hit) * 8 < len(order):  # a few names: place them, rather than scan the whole order
            return [by_name[n] for n in sorted((n for n in hit if n in by_name), key=order.index)]
        return [by_name[n] for n in order if n in hit]

    # -- evaluation ----------------------------------------------------

    def evaluate(self, only=None) -> dict[str, object]:
        """Resolve every formula, in order. Returns the resulting values.

        Does not write them back: a caller decides whether to accept the
        result, and a registry that mutated itself mid-evaluation could not be
        rolled back on a failed constraint.

        `only` (BUG-2328): resolve just those export names and their dependents; the
        others keep their current values. The same result as a full evaluation when
        those values are current, which FOAMCAD_VERIFY_INCREMENTAL=1 checks.
        """
        if only is not None:
            values = self.values()
            values.update(self.evaluate_changes(only))
            return values
        values = self.values()
        dims = self._index().dims
        # BUG-2328: one scope kept current, not a fresh copy of every value per formula.
        scope = {name: (value, dims[name]) for name, value in values.items()}
        for parameter in self.evaluation_order():
            if parameter.formula:
                values[parameter.export_name] = self._resolve(parameter, scope, dims)
        return values

    def evaluate_changes(self, only) -> dict[str, object]:
        """BUG-2328: {export name: value} for the formulas `evaluate(only=...)` resolves, i.e. those among `only`
        and their dependents; the others keep their current values. The scope holds just the names those formulas
        read, so the cost follows them rather than the registry. FOAMCAD_VERIFY_INCREMENTAL=1 compares the result
        with a full evaluation."""
        index = self._index()
        by_name, deps, dims = index.by_name, index.deps, index.dims
        scope, changes = {}, {}
        if verify_incremental():
            try:
                full = self.evaluate()
            except ParameterError as exc:
                full = exc
        for parameter in self.dependents_of(only):
            if not parameter.formula:
                continue
            for name in deps[parameter.export_name]:
                if name not in scope and name in by_name:
                    scope[name] = (by_name[name].value, dims[name])
            changes[parameter.export_name] = self._resolve(parameter, scope, dims)
        if verify_incremental():
            values = self.values()
            values.update(changes)
            if values != full:
                raise IncrementalMismatch(f"evaluate(only={sorted(only)}) differs from a full evaluation: {full!r}")
        return changes

    @staticmethod
    def _resolve(parameter, scope, dims):
        """`parameter`'s formula over `scope`, coerced; the result is put in `scope` for its readers."""
        try:
            raw, got = evaluate_typed(parameter.formula, scope)
        except FormulaError as exc:
            raise ParameterError(
                f"{parameter.display_name!r}: {exc}"
            ) from None
        if not parameter.formula_fits(got):
            raise ParameterError(
                f"{parameter.display_name!r} is a {D.name_of(parameter.dims)} "
                f"but its formula {parameter.formula!r} is a {D.name_of(got)}"
            )
        value = parameter.coerce(raw)
        scope[parameter.export_name] = (value, dims[parameter.export_name])
        return value

    def violations(self, values: dict[str, object] | None = None) -> list[str]:
        """Every constraint and range a set of values breaks (§14.2).

        All of them, not the first: a design point failing four constraints
        should be reported once, not four times in a row as each is fixed.
        """
        values = self.values() if values is None else values
        failures: list[str] = []
        dims = {p.export_name: p.dims for p in self.parameters.values()}
        scope = {name: (value, dims.get(name, D.SCALAR)) for name, value in values.items()}

        for parameter in sorted(
            self.parameters.values(), key=lambda p: p.export_name
        ):
            value = values.get(parameter.export_name, parameter.value)
            try:
                parameter.check_range(value)
            except ParameterError as exc:
                failures.append(str(exc))

            for constraint in parameter.constraints:
                try:
                    ok = evaluate_typed(constraint, scope)[0]
                except FormulaError as exc:
                    failures.append(
                        f"{parameter.display_name!r}: constraint {constraint!r} "
                        f"could not be evaluated: {exc}"
                    )
                    continue
                if not ok:
                    failures.append(
                        f"{parameter.display_name!r}: constraint {constraint!r} "
                        f"is not satisfied at {value}"
                    )
        return failures

    def to_dict(self) -> dict:
        return {"parameters": [p.to_dict() for p in self], **self.to_dict_header()}

    def to_dict_header(self, order: bool = True, built: bool = True) -> dict:
        """`to_dict` without the parameter list (BUG-2328: `head_state` memoises each parameter's part, and with
        `order=False` / `built=False` fills those two fields in itself)."""
        return {
            "evaluation_order": self.evaluation_names() if order else None,
            "configurations": [
                {"name": c["name"], "values": dict(c["values"]),
                 "suppressed": list(c["suppressed"]), "properties": dict(c["properties"]),
                 **({"suppressed_ids": dict(c["suppressed_ids"])} if c.get("suppressed_ids") else {})}
                for c in self.configurations
            ],
            "active_configuration": self.active_configuration,
            **({} if self.config_suppressed is None else {"config_suppressed": dict(self.config_suppressed)}),
            "built": dict(self.built) if built else None,
            **({"targets": dict(self.targets)} if self.targets else {}),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ParameterRegistry":
        registry = cls()
        for entry in data.get("parameters", ()):
            parameter = Parameter.from_dict(entry)
            registry.parameters[parameter.param_id] = parameter
        registry._assert_acyclic()
        registry.configurations = [
            {"name": c["name"], "values": dict(c.get("values", {})),
             "suppressed": list(c.get("suppressed", ())),
             "properties": dict(c.get("properties", {})),
             **({"suppressed_ids": dict(c["suppressed_ids"])} if c.get("suppressed_ids") else {})}
            for c in data.get("configurations", ())
        ]
        registry.active_configuration = str(data.get("active_configuration", ""))
        held = data.get("config_suppressed")
        registry.config_suppressed = None if held is None else dict(held)
        registry.built = dict(data.get("built", {}))
        registry.targets = {str(k): int(v) for k, v in data.get("targets", {}).items()}
        registry._migrate_dimensions()
        return registry

    def _migrate_dimensions(self) -> None:
        """BUG-602: an older document stored a driven length as 'scalar'.

        A scalar parameter whose formula is plainly a length/angle/area/volume
        takes that dimension (and its canonical unit) instead of refusing the
        next Set/Apply. Only the legacy scalar spellings are touched.
        """
        self.migrated = []
        for parameter in self.evaluation_order():
            if not parameter.formula or parameter.dims != D.SCALAR:
                continue
            known = {p.export_name: p.dims for p in self.parameters.values()}
            try:
                got = dimension_of(parameter.formula, known)
            except FormulaError:
                continue
            name = D.name_of(got)
            if got != D.SCALAR and name in D.BY_NAME:
                parameter.dimension = name
                parameter.unit = parameter.unit or D.CANONICAL_UNIT.get(name, "")
                self.migrated.append(parameter.export_name)


#: Where a project's registry is parked: an attribute on the Facade's region
#: table. Named once because two modules reach for it -- `param.handlers` to
#: create and write it, `Facade.parameters()` to read it -- and a literal in
#: each is a typo away from the read side reporting an empty parameter set on
#: a document that has three.
REGISTRY_ATTRIBUTE = "__foamcad_parameters__"


def registry_of(regions) -> ParameterRegistry | None:
    """The parameter registry attached to `regions`, or None if there is none.

    The read-only half of `param.handlers._registry`, which attaches one on
    first use. This must not: it is what `Facade.parameters()` calls to answer
    a panel refresh, and a read that attached state to the region table would
    be a query with a side effect -- exactly what §15.9's read side exists to
    make impossible.

    None rather than an empty registry, so a caller can tell "no parameter has
    ever been registered in this document" from "the registry is empty", which
    are the same list of rows and different facts.
    """
    return getattr(regions, REGISTRY_ATTRIBUTE, None)


def constraint_problem(constraint: str, known: dict, forward_ok: bool = False) -> str:
    """Why `constraint` is not a usable condition over `known` ({name: dims}); '' when it is.

    A condition is a comparison, `and`/`or` or `not`, with the same dimension
    rules as a formula ('radius < 50' is refused: write '50 mm'). With
    `forward_ok`, a name that is not defined yet is accepted (checked again
    when it is added).
    """
    try:
        tree = parse(constraint)
        deps = dependencies(constraint)
    except FormulaError as exc:
        return str(exc)
    if not isinstance(tree.body, (ast.Compare, ast.BoolOp)) and not (
        isinstance(tree.body, ast.UnaryOp) and isinstance(tree.body.op, ast.Not)
    ):
        return "it is not a condition; write a comparison such as 'x < 50 mm' or 'a > b'"
    missing = deps - set(known)
    if missing:
        return "" if forward_ok else f"refers to undefined {sorted(missing)}"
    try:
        dimension_of(constraint, known)
    except FormulaError as exc:
        return str(exc)
    return ""


def check_constraints(text: str, rows) -> str:
    """Why the constraint lines in `text` cannot hold over `rows`; '' when all can.

    The dialogs call this on every keystroke (BUG-601), like `check_formula`.
    """
    dims = {r["export_name"]: D.vector_of(r.get("dimension", "")) for r in rows}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        problem = constraint_problem(line, dims)
        if problem:
            return f"constraint {line!r}: {problem}"
    return ""


def row_errors(rows) -> dict[str, str]:
    """Why each parameter row is not currently sound; '' when it is.

    Pure, over `Parameter.to_dict()` rows (what `Facade.parameters()` returns),
    so the Parameters table can show an Error column without evaluating
    anything itself: formula dimension mismatch, undefined names, and a value
    outside its range.
    """
    rows = list(rows)
    dims = {r["export_name"]: D.vector_of(r.get("dimension", "")) for r in rows}
    out: dict[str, str] = {}
    for row in rows:
        problems: list[str] = []
        formula = row.get("formula", "")
        mine = D.vector_of(row.get("dimension", ""))
        if formula:
            try:
                missing = dependencies(formula) - set(dims)
                if missing:
                    problems.append(f"refers to undefined {sorted(missing)}")
                else:
                    got = dimension_of(formula, dims)
                    if got != mine and not (got == D.SCALAR and not dependencies(formula)):  # BUG-2325
                        problems.append(
                            f"formula is a {D.name_of(got)}, parameter is a "
                            f"{D.name_of(mine)}"
                        )
            except FormulaError as exc:
                problems.append(str(exc))
        value = row.get("value")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if row.get("minimum") is not None and value < row["minimum"]:
                problems.append(f"{value} is below its minimum {row['minimum']}")
            if row.get("maximum") is not None and value > row["maximum"]:
                problems.append(f"{value} is above its maximum {row['maximum']}")
        out[row["export_name"]] = "; ".join(problems)
    return out


def check_formula(text: str, dimension: str, rows, own: str = "") -> str:
    """Why `text` cannot be `own`'s formula over `rows`; '' when it can.

    The dialogs call this on every keystroke so a bad expression is refused
    inline, before PARAM.REGISTER / PARAM.REPLACE is ever invoked. It is the
    same grammar, dimension and cycle rules the registry enforces; the facade
    still re-checks on commit.
    """
    text = (text or "").strip()
    if not text:
        return ""
    rows = list(rows)
    try:
        deps = dependencies(text)
    except FormulaError as exc:
        return str(exc)
    graph: dict[str, set[str]] = {}
    dims = {}
    for row in rows:
        name = row["export_name"]
        dims[name] = D.vector_of(row.get("dimension", ""))
        try:
            graph[name] = dependencies(row["formula"]) if row.get("formula") else set()
        except FormulaError:
            graph[name] = set()
    if own:
        graph[own] = deps
        dims[own] = D.vector_of(dimension)
    missing = deps - set(graph)
    if missing:
        return f"refers to undefined {sorted(missing)}; defined: {sorted(graph)}"
    if own:
        stack = [(own, [own])]
        seen: set[str] = set()
        while stack:
            node, path = stack.pop()
            for dep in sorted(graph.get(node, ()), reverse=True):
                if dep == own:
                    return "would form a cycle: " + " -> ".join(path + [own])
                if dep not in seen:
                    seen.add(dep)
                    stack.append((dep, path + [dep]))
    try:
        got = dimension_of(text, dims)
    except FormulaError as exc:
        return str(exc)
    want = D.vector_of(dimension)
    if got != want and not (got == D.SCALAR and not deps):  # BUG-2325: bare numbers take the dimension
        return f"the expression is a {D.name_of(got)}, the parameter is a {D.name_of(want)}"
    return ""
