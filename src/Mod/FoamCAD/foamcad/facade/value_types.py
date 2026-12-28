# SPDX-License-Identifier: LGPL-2.1-or-later
"""Value types for the Facade's parameter spec table (MCP plan P1, decision D3).

One definition per shared value form: a length, an angle, an object
reference, a list of face indices, an enum read from a handler table. Each
type answers two questions:

- ``accepts(value)``: is this decoded Python value (after the agent codec has
  turned ``{"$type": "quantity", ...}`` into a Quantity) of this form? The
  Facade asks before any handler runs, so a wrong-typed value is refused as
  INVALID_INPUT with the parameter named, not deep inside OCCT.
- ``schema()``: the JSON Schema of the same value on the wire (the MCP
  ``input_schema``), in the workflow codec's encoding.

``text`` is the phrase used in a refusal: "{op}: {key} must be {text}".

Types are deliberately no stricter than the handlers. Where a handler accepts
several forms (an axis letter or a vector), the type is an ``AnyOf`` of them.
"""

from __future__ import annotations

import importlib
import os
import re
from typing import Any, Iterable

#: Longest object name or label, in characters (see params.MAX_NAME_LENGTH).
MAX_NAME_LENGTH = 255
#: Longest single path component (file or directory name) on the file systems
#: FoamCAD writes to. A 10 000-character output_dir used to reach the OS and
#: come back as "[WinError 206]" (BUG-229).
MAX_PATH_COMPONENT = 255
#: BUG-2910: why a relative path is refused, the same words wherever a path is taken.
RELATIVE_PATH = "a relative path is refused: give the full path"

_QUANTITY_TAG = {"const": "quantity"}


def _is_quantity(value) -> bool:
    # By name: foamcad is purged and re-imported at runtime (see params._is_quantity).
    return type(value).__name__ == "Quantity"


def _real(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _units():
    from ..cad import units  # noqa: PLC0415 -- lazy: cad imports facade
    return units


class ValueType:
    """A value form: ``accepts`` (decoded Python value), ``schema`` (wire JSON Schema)."""

    text = "a value"
    #: False: None is refused even for an optional key (names, text: a handler
    #: passes them on to FoamCAD, which raised TypeError on None, BUG-231).
    nullable = True
    #: True for ``Opaque``: described but not type-constrained.
    opaque = False

    def accepts(self, value) -> bool:  # pragma: no cover - abstract
        raise NotImplementedError

    def schema(self) -> dict:  # pragma: no cover - abstract
        raise NotImplementedError

    def reason(self, value) -> str:
        """Which part of a refused ``value`` is wrong, when ``text`` alone does
        not say (a dict's bad key, a list's bad item); "" otherwise."""
        return ""

    @property
    def plural(self) -> str:
        """The text for several of these ("1-based integer indices")."""
        return getattr(self, "_plural_text", None) or _plural(self.text)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.text!r})"


class QuantityType(ValueType):
    """A Quantity of one dimension; ``bare_ok`` also takes a plain number."""

    _TEXT = {"length": "a length Quantity (e.g. 10 mm)", "angle": "an angle Quantity (e.g. 45 deg)",
             "volume": "a volume Quantity (e.g. 1 mm3)", "area": "an area Quantity (e.g. 1 mm2)"}

    def __init__(self, dimension: str, bare_ok: bool = False, bare_meaning: str = "",
                 positive: bool = False):
        self.dimension = dimension
        self.bare_ok = bare_ok
        #: BUG-292: strictly greater than zero, in the schema and when checked.
        self.positive = positive
        self.text = self._TEXT[dimension]
        if positive:
            self.text = self.text.replace("a ", "a positive ", 1)
        self._plural_text = f"{dimension} Quantities"
        if bare_ok:
            self.text += " or a plain number" + (f" ({bare_meaning})" if bare_meaning else "")
            self._plural_text += " or plain numbers"

    def _unit_ok(self, unit: str) -> bool:
        units = _units()
        unit = unit.strip()
        if self.dimension == "length":
            return unit in units._LENGTH_TO_MM or unit.lower() in units._LENGTH_TO_MM
        if self.dimension == "angle":
            return unit in units._ANGLE_TO_DEG or unit.lower() in units._ANGLE_TO_DEG
        power = "3" if self.dimension == "volume" else "2"
        for suffix in ("^" + power, "³" if power == "3" else "²", power):
            if unit.endswith(suffix) and unit[: -len(suffix)] in units._LENGTH_TO_MM:
                return True
        return False

    def unit_names(self) -> list[str]:
        units = _units()
        table = units._ANGLE_TO_DEG if self.dimension == "angle" else units._LENGTH_TO_MM
        names = sorted(u for u in table if u.isascii() and u != '"')
        if self.dimension in ("volume", "area"):
            power = "3" if self.dimension == "volume" else "2"
            names = [u + power for u in names]
        return names

    def accepts(self, value) -> bool:
        if _is_quantity(value):
            return (_real(value.value) and isinstance(value.unit, str) and self._unit_ok(value.unit)
                    and (not self.positive or value.value > 0))
        return self.bare_ok and _real(value) and (not self.positive or value > 0)

    def reason(self, value) -> str:
        """BUG-3636: a plain number or a text such as "40 mm" is not a Quantity on the wire; show the form."""
        if not (isinstance(value, str) or (_real(value) and not self.bare_ok)):
            return ""
        unit = "deg" if self.dimension == "angle" else "mm" + {"volume": "3", "area": "2"}.get(self.dimension, "")
        number = value if _real(value) else 10
        return f'send {{"$type": "quantity", "value": {number}, "unit": "{unit}"}}'

    def schema(self) -> dict:
        number = {"type": "number", "exclusiveMinimum": 0} if self.positive else {"type": "number"}
        quantity = {"type": "object",
                    "properties": {"$type": _QUANTITY_TAG, "value": number,
                                   "unit": {"type": "string", "enum": self.unit_names()}},
                    "required": ["$type", "value", "unit"], "additionalProperties": False}
        if self.bare_ok:
            return {"anyOf": [quantity, {"type": "number"}]}
        return quantity


class Number(ValueType):
    """A plain number or a dimensionless Quantity (units.to_scalar)."""

    def __init__(self, minimum: float | None = None, maximum: float | None = None,
                 exclusive_min: bool = False, exclusive_max: bool = False,
                 quantity_only: bool = False):
        self.minimum, self.maximum = minimum, maximum
        self.exclusive_min, self.exclusive_max = exclusive_min, exclusive_max
        #: True where the handler reads the value with to_scalar(bare_ok=False):
        #: only a dimensionless Quantity works there; a plain number is refused.
        self.quantity_only = quantity_only
        bounds = []
        if minimum is not None:
            bounds.append(f"{'>' if exclusive_min else '>='} {minimum:g}")
        if maximum is not None:
            bounds.append(f"{'<' if exclusive_max else '<='} {maximum:g}")
        self.text = ("a dimensionless Quantity (e.g. 2 ratio)" if quantity_only else "a number") \
            + (f" ({', '.join(bounds)})" if bounds else "")

    def accepts(self, value) -> bool:
        if _is_quantity(value):
            if not (isinstance(value.unit, str) and value.unit.strip() in _units()._SCALAR_UNITS):
                return False
            value = value.value
        elif self.quantity_only:
            return False
        if not _real(value):
            return False
        if self.minimum is not None and (
                value <= self.minimum if self.exclusive_min else value < self.minimum):
            return False
        return self.maximum is None or not (
            value >= self.maximum if self.exclusive_max else value > self.maximum)

    def schema(self) -> dict:
        number = {"type": "number"}
        if self.minimum is not None:
            number["exclusiveMinimum" if self.exclusive_min else "minimum"] = self.minimum
        if self.maximum is not None:
            number["exclusiveMaximum" if self.exclusive_max else "maximum"] = self.maximum
        scalar = {"type": "object",
                  "properties": {"$type": _QUANTITY_TAG, "value": number,
                                 "unit": {"type": "string",
                                          "enum": sorted(_units()._SCALAR_UNITS)}},
                  "required": ["$type", "value", "unit"], "additionalProperties": False}
        return scalar if self.quantity_only else {"anyOf": [number, scalar]}


class Integer(ValueType):
    """An int (bool excluded); ``digits`` also takes a string of digits.

    ``quantity_ok`` also takes a whole-numbered dimensionless Quantity
    (``6 count``): the handler reads the key through units.to_scalar, as
    CAD.PATTERN.* ``count`` does (features._count), so the agent API's
    Quantity(6, "count") and the options dock's plain 6 are the same request.
    """

    def __init__(self, minimum: int | None = None, maximum: int | None = None, digits: bool = False,
                 quantity_ok: bool = False):
        self.minimum, self.maximum, self.digits = minimum, maximum, digits
        self.quantity_ok = quantity_ok
        bounds = []
        if minimum is not None:
            bounds.append(f">= {minimum}")
        if maximum is not None:
            bounds.append(f"<= {maximum}")
        self.text = "an integer" + (f" ({', '.join(bounds)})" if bounds else "")
        if quantity_ok:
            self.text += ", plain or as a dimensionless Quantity (e.g. 6 count)"
            self._plural_text = ("integers" + (f" ({', '.join(bounds)})" if bounds else "")
                                 + ", plain or as dimensionless Quantities")

    def accepts(self, value) -> bool:
        if self.quantity_ok and _is_quantity(value):
            if not (isinstance(value.unit, str) and value.unit.strip() in _units()._SCALAR_UNITS):
                return False
            value = value.value
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return False
        if self.digits and isinstance(value, str) and value.strip().isdigit():
            value = int(value)
        if isinstance(value, float) and value.is_integer():
            value = int(value)  # a spin box's 3.0; the handlers int() it
        if not isinstance(value, int) or isinstance(value, bool):
            return False
        return ((self.minimum is None or value >= self.minimum)
                and (self.maximum is None or value <= self.maximum))

    def schema(self) -> dict:
        integer = {"type": "integer"}
        if self.minimum is not None:
            integer["minimum"] = self.minimum
        if self.maximum is not None:
            integer["maximum"] = self.maximum
        forms = [integer]
        if self.digits:
            forms.append({"type": "string", "pattern": r"^\s*[0-9]+\s*$"})
        if self.quantity_ok:
            forms.append({"type": "object",
                          "properties": {"$type": _QUANTITY_TAG, "value": integer,
                                         "unit": {"type": "string", "enum": sorted(_units()._SCALAR_UNITS)}},
                          "required": ["$type", "value", "unit"], "additionalProperties": False})
        return forms[0] if len(forms) == 1 else {"anyOf": forms}


class Boolean(ValueType):
    """True or False; 0 and 1 too (the handlers test truthiness, and a Qt
    check state arrives as an int). Anything else -- a dict, a Quantity, a
    string -- is a caller's mistake that truthiness silently read as True."""

    text = "true or false"

    def __init__(self, strict: bool = False):
        #: strict: only true / false (a handler that refuses 0 and 1 itself).
        self.strict = strict
        if strict:
            self.text = "true or false (not 0 or 1)"

    def accepts(self, value) -> bool:
        return isinstance(value, bool) or (not self.strict and type(value) is int and value in (0, 1))

    def schema(self) -> dict:
        return {"type": "boolean"}


class String(ValueType):
    """A string; ``max_length`` bounds it, ``pattern`` constrains it."""

    def __init__(self, text: str = "a string", max_length: int | None = None,
                 pattern: str | None = None, nullable: bool = True):
        self.text, self.max_length, self.pattern, self.nullable = text, max_length, pattern, nullable
        self._regex = re.compile(pattern) if pattern else None

    def accepts(self, value) -> bool:
        if not isinstance(value, str):
            return False
        if self.max_length is not None and len(value) > self.max_length:
            return False
        return self._regex is None or bool(self._regex.match(value))

    def schema(self) -> dict:
        schema = {"type": "string"}
        if self.max_length is not None:
            schema["maxLength"] = self.max_length
        if self.pattern:
            schema["pattern"] = self.pattern
        return schema


def _absolute(value: str) -> bool:
    """Not resolved against the working folder: a full path, or one rooted at the drive (a leading slash or backslash)."""
    return os.path.isabs(value) or value.startswith(("/", "\\"))


class Path(ValueType):
    """A filesystem path: an absolute path whose every component fits a file name.

    BUG-2910: a relative path was resolved against whatever folder the server process ran in, so DOC.EXPORT.* wrote
    files nobody asked for there. Every path-taking operation and MCP tool refuses one, with the same message."""

    text = f"an absolute file or folder path (each component at most {MAX_PATH_COMPONENT} characters)"

    def accepts(self, value) -> bool:
        if _is_pathlike(value):
            value = str(value)
        if not isinstance(value, str) or not value.strip() or not _absolute(value):
            return False
        return all(len(part) <= MAX_PATH_COMPONENT for part in re.split(r"[\\/]", value))

    def reason(self, value) -> str:
        if _is_pathlike(value):
            value = str(value)
        if isinstance(value, str) and value.strip() and not _absolute(value):
            return RELATIVE_PATH
        return ""

    def schema(self) -> dict:
        return {"type": "string", "minLength": 1}


def _is_pathlike(value) -> bool:
    return hasattr(value, "__fspath__") and not isinstance(value, (str, bytes))


class Enum(ValueType):
    """One of a fixed set of strings, read from the handler's own table.

    ``source`` is ``"module.path:NAME"`` (relative to ``foamcad``); NAME may be
    a dict (its keys) or any iterable of strings. It is resolved on first use,
    so the spec never retypes a handler's choices and cannot drift from them.
    ``values`` gives inline choices where the handler has no table.
    """

    def __init__(self, values: Iterable[str] = (), source: str | tuple[str, ...] = "",
                 case_insensitive: bool = False, extra: Iterable[str] = (), signed: bool = False,
                 exact: bool = False, aliases: Iterable[str] = ()):
        self._values = tuple(values)
        #: legacy names the handler still maps to a value: accepted, never listed in the text or schema.
        self.aliases = tuple(aliases)
        #: exact: leading / trailing blanks are refused (a handler that only lower-cases).
        self.exact = exact
        self.sources = (source,) if isinstance(source, str) else tuple(source)
        self.sources = tuple(s for s in self.sources if s)
        self.case_insensitive = case_insensitive
        self._extra = tuple(extra)
        #: A value may carry a leading "+" or "-" ("+x", "-z"); a bare "x" means "+x".
        self.signed = signed
        self._resolved: tuple[str, ...] | None = None

    @staticmethod
    def table(source: str) -> list[str]:
        """The values of one ``"module:NAME"`` or ``"module:NAME['key']"`` table."""
        module, _, name = source.partition(":")
        key = None
        match = re.match(r"^(\w+)\[['\"](\w+)['\"]\]$", name)
        if match:
            name, key = match.groups()
        table = getattr(importlib.import_module("foamcad." + module), name)
        if key is not None:
            table = table[key]
        # A str-valued enum class gives its members' values, not "Role.WALL".
        values = [str(getattr(v, "value", v)) for v in table]
        return sorted(values) if isinstance(table, (set, frozenset)) else values

    @property
    def values(self) -> tuple[str, ...]:
        if self._resolved is None:
            values = list(self._values)
            for source in self.sources:
                values.extend(self.table(source))
            values.extend(self._extra)
            values = [v for v in values if v]
            if self.signed:
                values = [sign + v for v in values for sign in ("+", "-")]
            self._resolved = tuple(dict.fromkeys(values))
        return self._resolved

    def _key(self, value: str) -> str:
        if not self.case_insensitive:
            return value
        value = value.strip().casefold()
        return value[:1] + value[1:].replace("-", "_").replace(" ", "_")

    @property
    def text(self) -> str:  # type: ignore[override]
        shown = ", ".join(repr(v) for v in self.values[:12])
        more = ", ..." if len(self.values) > 12 else ""
        return f"one of {shown}{more}" + (" (any case)" if self.case_insensitive else "")

    def accepts(self, value) -> bool:
        if not isinstance(value, str) or (self.exact and value != value.strip()):
            return False
        if self.signed and value.strip()[:1] not in ("+", "-"):
            value = "+" + value.strip()
        return self._key(value) in {self._key(v) for v in self.values + self.aliases}

    def schema(self) -> dict:
        schema = {"type": "string", "enum": list(self.values)}
        if self.case_insensitive:
            schema["description"] = "case-insensitive"
        return schema


class ObjectRef(ValueType):
    """An existing document object by its internal name; ``qualified`` also
    takes a {document, object} reference.

    BUG-259: a qualified reference to an object in another open document is a
    name too, where the handler resolves it (assembly_operations._source, for
    CAD.ASSEMBLY.DUPLICATE / COPY.INDEPENDENT targets). Every other handler
    str()s the value into a name, so a dict there became its repr ("no object
    named \"{'document': ...}\"") and is refused (BUG-264 NEW-2).
    """

    def __init__(self, qualified: bool = False):
        self.qualified = qualified
        if qualified:
            self.text = "an object name or a {document, object} reference"
            self._plural_text = "object names or {document, object} references"
        else:
            self.text = f"an object name (a string of at most {MAX_NAME_LENGTH} characters)"
            self._plural_text = f"object names (strings of at most {MAX_NAME_LENGTH} characters)"

    def accepts(self, value) -> bool:
        if self.qualified and isinstance(value, dict):
            value = value.get("object", value.get("source"))
        return isinstance(value, str) and len(value) <= MAX_NAME_LENGTH

    def schema(self) -> dict:
        name = {"type": "string", "maxLength": MAX_NAME_LENGTH}
        if not self.qualified:
            return name
        return {"anyOf": [name, {"type": "object", "properties": {"document": {"type": "string"},
                                                                 "object": {"type": "string"}},
                                 "required": ["object"]}]}


class Index(ValueType):
    """A 1-based face/edge index: an int >= 1 or a string of its digits.

    0 and negative numbers are refused: the handlers index a Python list with
    ``n - 1``, so 0 silently meant the last face and -1 the one before it.
    """

    text = "a 1-based integer index"

    def accepts(self, value) -> bool:
        if isinstance(value, bool):
            return False
        if isinstance(value, str) and value.strip().isdigit():
            value = int(value)
        return isinstance(value, int) and value >= 1

    def schema(self) -> dict:
        return {"anyOf": [{"type": "integer", "minimum": 1},
                          {"type": "string", "pattern": r"^\s*0*[1-9][0-9]*\s*$"}]}


class ListOf(ValueType):
    """A list (or tuple) of ``item``; ``single_ok`` also takes one bare item."""

    def __init__(self, item: ValueType, min_items: int = 0, max_items: int | None = None,
                 single_ok: bool = False, text: str = ""):
        self.item, self.min_items, self.max_items, self.single_ok = item, min_items, max_items, single_ok
        self._text = text

    @property
    def text(self) -> str:  # type: ignore[override]
        if self._text:
            return self._text
        low, high = self.min_items, self.max_items
        if low and low == high:
            count = f"{low} "
        elif low > 1 and high is not None:
            count = f"{low} to {high} "
        elif low > 1:
            count = f"at least {low} "
        elif high is not None:
            count = f"at most {high} "
        else:
            count = ""
        listed = f"a {'non-empty ' if low == 1 and high is None else ''}list of {count}{self.item.plural}"
        if self.single_ok:
            return f"{self.item.text}, or {listed}"
        return listed

    @property
    def plural(self) -> str:
        text = self.text
        if self._text or self.single_ok or not text.startswith("a "):
            return super().plural
        return text[2:].replace("list of", "lists of", 1)

    def accepts(self, value) -> bool:
        if self.single_ok and self.item.accepts(value):
            return True
        if not isinstance(value, (list, tuple)):
            return False
        if len(value) < self.min_items or (self.max_items is not None and len(value) > self.max_items):
            return False
        return all(self.item.accepts(v) for v in value)

    def reason(self, value) -> str:
        if not isinstance(value, (list, tuple)):
            return ""
        if len(value) < self.min_items or (self.max_items is not None and len(value) > self.max_items):
            return f"it has {len(value)} item{'' if len(value) == 1 else 's'}"
        for index, item in enumerate(value):
            if not self.item.accepts(item):
                inner = self.item.reason(item)
                return f"item [{index}] is {describe(item)}" + (
                    f": {inner}" if inner else f", not {self.item.text}")
        return ""

    def schema(self) -> dict:
        array = {"type": "array", "items": self.item.schema()}
        if self.min_items:
            array["minItems"] = self.min_items
        if self.max_items is not None:
            array["maxItems"] = self.max_items
        if self.single_ok:
            return {"anyOf": [self.item.schema(), array]}
        return array


class Vector(ListOf):
    """A fixed-size list of ``item`` (a point [x, y, z] of lengths, a direction)."""

    def __init__(self, item: ValueType, size: int = 3, text: str = ""):
        super().__init__(item, size, size, text=text)

    @property
    def text(self) -> str:  # type: ignore[override]
        return self._text or f"a list of {self.min_items} {self.item.plural}"


class Mapping(ValueType):
    """A dict; ``properties`` types its known keys, ``extra`` allows others.

    ``classes`` names in-process objects the handler also takes in place of
    the dict (an ImpactDeclaration for its flags); they have no wire form.
    """

    def __init__(self, properties: dict | None = None, required: Iterable[str] = (),
                 extra: bool = True, text: str = "", classes: Iterable[str] = ()):
        self.properties = dict(properties or {})
        self.required = tuple(required)
        self.extra = extra
        self._text = text
        self.classes = tuple(classes)

    @property
    def text(self) -> str:  # type: ignore[override]
        if self._text:
            return self._text
        return f"an object (dict){self._keys_text()}"

    def _keys_text(self) -> str:
        if not self.required:
            return ""
        return f" with key{'s' if len(self.required) > 1 else ''} {', '.join(self.required)}"

    @property
    def plural(self) -> str:
        if self._text:
            return super().plural
        return f"objects (dicts){self._keys_text()}"

    def accepts(self, value) -> bool:
        if type(value).__name__ in self.classes:
            return True
        if not isinstance(value, dict):
            return False
        if any(key not in value for key in self.required):
            return False
        if not self.extra and set(value) - set(self.properties):
            return False
        return all(spec.accepts(value[key]) for key, spec in self.properties.items()
                   if key in value and not (value[key] is None and spec.nullable))

    def reason(self, value) -> str:
        if not isinstance(value, dict):
            return ""
        missing = [key for key in self.required if key not in value]
        if missing:
            return f"missing key{'s' if len(missing) > 1 else ''} {', '.join(missing)}"
        unknown = sorted((str(key) for key in set(value) - set(self.properties)), key=str)             if not self.extra else []
        if unknown:
            return f"unknown key{'s' if len(unknown) > 1 else ''} {', '.join(unknown)}; "                    f"allowed: {', '.join(self.properties)}"
        for key, spec in self.properties.items():
            if key in value and not (value[key] is None and spec.nullable) and not spec.accepts(value[key]):
                inner = spec.reason(value[key])
                return f"{key} must be {spec.text}; got {describe(value[key])}" + (f": {inner}" if inner else "")
        return ""

    def schema(self) -> dict:
        schema = {"type": "object"}
        if self.properties:
            schema["properties"] = {key: spec.schema() for key, spec in self.properties.items()}
        if self.required:
            schema["required"] = list(self.required)
        if not self.extra:
            schema["additionalProperties"] = False
        return schema


class Tagged(ValueType):
    """A codec-tagged object (support-reference, semantic id...) or its Python class.

    ``classes`` are class names (matched by name: foamcad is re-imported at
    runtime); ``plain`` is a ValueType for an untagged form the handler also
    takes (a SemanticId's string, a SupportReference's dict).
    """

    def __init__(self, tag: str, classes: Iterable[str], text: str, plain: ValueType | None = None):
        self.tag, self.classes, self.text, self.plain = tag, tuple(classes), text, plain

    def accepts(self, value) -> bool:
        if type(value).__name__ in self.classes:
            return True
        return self.plain is not None and self.plain.accepts(value)

    def schema(self) -> dict:
        tagged = {"type": "object", "properties": {"$type": {"const": self.tag}},
                  "required": ["$type"]}
        if self.plain is None:
            return tagged
        return {"anyOf": [tagged, self.plain.schema()]}


class AnyOf(ValueType):
    """Any one of several forms."""

    def __init__(self, *types: ValueType, text: str = ""):
        self.types = types
        self._text = text
        self.nullable = all(t.nullable for t in types)

    @property
    def text(self) -> str:  # type: ignore[override]
        # Lazy: an Enum member resolves its handler table on first use.
        return self._text or " or ".join(t.text for t in self.types)

    @property
    def plural(self) -> str:
        if self._text or getattr(self, "_plural_text", None):
            return super().plural
        return " or ".join(t.plural for t in self.types)

    def accepts(self, value) -> bool:
        return any(t.accepts(value) for t in self.types)

    def reason(self, value) -> str:
        # Only when one alternative has the value's shape (the dict form, the list form).
        reasons = [why for why in (t.reason(value) for t in self.types) if why]
        return reasons[0] if len(reasons) == 1 else ""

    def schema(self) -> dict:
        return {"anyOf": [t.schema() for t in self.types]}


_QUANTITY_TEXT = re.compile(r"^\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*(\S.*?)\s*$")


def coerce_quantities(kind: ValueType, value):
    """BUG-3636/BUG-3691: where a Quantity is declared, take "40 mm" and {"value": 40, "unit": "mm"} as one.

    Both name their unit, so Contract A.3 (no implied unit) holds; a bare number stays refused.
    Anything that does not parse, or names a unit of the wrong dimension, is returned unchanged
    and refused as before.
    """
    if isinstance(kind, QuantityType):
        number = unit = None
        if isinstance(value, str):
            match = _QUANTITY_TEXT.match(value)
            if match:
                number, unit = float(match.group(1)), match.group(2)
        elif isinstance(value, dict) and set(value) == {"value", "unit"} and _real(value["value"]) \
                and isinstance(value["unit"], str):
            number, unit = value["value"], value["unit"]
        if unit is not None and kind._unit_ok(unit):
            from .envelope import Quantity  # noqa: PLC0415 -- lazy, as _units
            return Quantity(number, unit.strip())
        return value
    if isinstance(kind, ListOf) and isinstance(value, (list, tuple)):
        items = [coerce_quantities(kind.item, item) for item in value]
        return value if all(a is b for a, b in zip(items, value)) else type(value)(items)
    if isinstance(kind, Mapping) and isinstance(value, dict):  # BUG-5239: each declared key (margins, padding)
        items = {key: coerce_quantities(kind.properties[key], item) if key in kind.properties else item
                 for key, item in value.items()}
        return value if all(items[key] is value[key] for key in value) else items
    if isinstance(kind, AnyOf) and not kind.accepts(value):
        for option in kind.types:
            coerced = coerce_quantities(option, value)
            if coerced is not value and option.accepts(coerced):
                return coerced
    return value


class Opaque(ValueType):
    """A value the spec describes but cannot constrain (typed by its target).

    Used only where the handler itself decides the type from the document
    (CAD.FEATURE.SET ``value`` follows the target property) or the key is
    accepted and ignored. Counted separately from typed keys.
    """

    opaque = True
    #: As a list item ("a list of values"), the text is the key's description.
    _plural_text = "values of any type"

    def __init__(self, text: str):
        self.text = text

    def accepts(self, value) -> bool:
        return True

    def schema(self) -> dict:
        return {"description": self.text}


class Refused(ValueType):
    """A key the operation declares but must not be given (BUG-264 NEW-9).

    The handler never reads it on this operation (a CUT's ``tools``, a PAD's
    ``angle2``), so a value was accepted and silently ignored. It stays in the
    key set (a sibling operation's shared handler reads it) but every value
    is refused, with ``why`` saying what to pass instead. None is "absent".
    """

    def __init__(self, why: str):
        self.why = why
        self.text = f"left out ({why})"

    def accepts(self, value) -> bool:
        return False

    def schema(self) -> dict:
        return {"not": {}, "description": f"not accepted: {self.why}"}


def describe(value) -> str:
    """A refused value as a refusal message shows it ("int 3", "a 900-character string")."""
    if isinstance(value, str) and len(value) > 40:
        return f"a {len(value)}-character string"
    text = repr(value)
    return f"{type(value).__name__} {text[:60]}{'...' if len(text) > 60 else ''}"


def _plural(text: str) -> str:
    if text.startswith("one of "):  # an enum
        return f"values, each {text}"
    head, sep, tail = text.partition(" (")  # "an integer (>= 0)": pluralize the noun
    for article in ("a ", "an "):
        if head.startswith(article):
            head = head[len(article):]
            if head.endswith("index"):
                head = head[:-len("index")] + "indices"
            elif not head.endswith("s"):
                head += "s"
            return head + sep + tail
    return text


# -- the shared value types (one definition each) ----------------------------

LENGTH = QuantityType("length")
ANGLE = QuantityType("angle")
VOLUME = QuantityType("volume")
AREA = QuantityType("area")
NUMBER = Number()
INTEGER = Integer()
COUNT = Integer(minimum=1)
BOOLEAN = Boolean()
STRING = String()
NAME = String(f"a string of at most {MAX_NAME_LENGTH} characters", MAX_NAME_LENGTH, nullable=False)
TEXT = String("a string", nullable=False)
PATH = Path()


def path_problem(where: str, key: str, value) -> "str | None":
    """BUG-2910: the refusal for a path argument that is not an absolute path, worded as `params.validate` words a
    refused operation parameter ("DOC.EXPORT.STL: path must be an absolute file or folder path ...; got ... (a
    relative path is refused: give the full path)"); None when ``value`` is fine."""
    if PATH.accepts(value):
        return None
    why = PATH.reason(value)
    return f"{where}: {key} must be {PATH.text}; got {describe(value)}" + (f" ({why})" if why else "")
OBJECT = ObjectRef()
#: An object in this or another open document (assembly occurrences, BUG-259).
QUALIFIED_OBJECT = ObjectRef(qualified=True)
OBJECTS = ListOf(OBJECT, single_ok=True)
INDEX = Index()
#: A list only: every handler iterates it, so a bare 3 raised "'int' object
#: is not iterable" (BUG-264 NEW-3); no handler wraps a scalar.
INDICES = ListOf(INDEX)
SUBELEMENT = String('a sub-element name such as "Face3", "Edge2" or "Vertex1"',
                    MAX_NAME_LENGTH, pattern=r"^(Face|Edge|Vertex)[0-9]+$")
SUBELEMENT._plural_text = 'sub-element names such as "Face3", "Edge2" or "Vertex1"'
DOTTED = String('an "Object.Face3" / "Object.Edge2" / "Object.Vertex1" reference', 2 * MAX_NAME_LENGTH,
                pattern=r"^[^.\s][^.]*\.(Face|Edge|Vertex)[0-9]+$")
DOTTED._plural_text = '"Object.Face3" / "Object.Edge2" / "Object.Vertex1" references'
#: BUG-292: a size that must be above zero (a Thicken tolerance).
POSITIVE_LENGTH = QuantityType("length", positive=True)
#: BUG-292: a whole object by name; an object name has no dot, so "Obj.Edge1" is not one.
WHOLE_OBJECT = String(f"an object name (a string of at most {MAX_NAME_LENGTH} characters)",
                      MAX_NAME_LENGTH, pattern=r"^[^.]+$")
WHOLE_OBJECT._plural_text = f"object names (strings of at most {MAX_NAME_LENGTH} characters)"
#: BUG-292: a face reference only; Edge and Vertex refs are not faces to thicken.
FACE_DOTTED = String('an "Object.Face3" reference', 2 * MAX_NAME_LENGTH,
                     pattern=r"^[^.\s][^.]*\.Face[0-9]+$")
FACE_DOTTED._plural_text = '"Object.Face3" references'
POINT = Vector(LENGTH, text="a point [x, y, z] of length Quantities")
SUPPORT_REFERENCE = Tagged("support-reference", ("SupportReference",),
                           "a support reference {schema, document, object, subelement}",
                           Mapping({"schema": String(), "document": String(), "object": String(),
                                    "subelement": String()}, required=("schema", "document", "object")))
SEMANTIC_ID = Tagged("semantic", ("SemanticId",), "a semantic id (string or tagged)", String(max_length=MAX_NAME_LENGTH))
#: A new name or label that may be left out (None = the op's default name).
NEW_NAME = String(f"a string of at most {MAX_NAME_LENGTH} characters", MAX_NAME_LENGTH)
TEXT_OPT = String("a string")
#: A dict whose keys are free (described per key).
MAPPING = Mapping()
#: Accepted for compatibility and never read by the handler.
IGNORED = Opaque("accepted for compatibility and ignored by this operation")
#: A semantic region: its id, or its display/export name.
REGION = AnyOf(SEMANTIC_ID, String(max_length=MAX_NAME_LENGTH), text="a semantic region id or name")
ENTITY_REF = Tagged("entity", ("EntityRef", "TopologicalEntityRef"), "an entity reference {kind, identifier}")
SIGNATURE = Tagged("geometric-signature", ("GeometricSignature",), "a geometric signature")
#: A signed axis "+x" / "-y" (a bare "z" is "+z"); cfd.domain.parse_axis.
SIGNED_AXIS = Enum(source="cfd.domain:_AXES", case_insensitive=True, signed=True)
_NUMERIC = r"[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
#: cad.features._place_axis (CAD.ASSEMBLY.PLACE, DIRECT.MOVE.*, CAD.CURVE.*):
#: an axis letter, or any direction as three numbers -- a list (numbers,
#: numeric text, or Quantities whose unit it ignores) or the Place panel's
#: "x, y, z" text. The handler itself refuses a zero direction.
PLACE_AXIS = AnyOf(
    Enum(source="cad.features:_AXES", case_insensitive=True),
    Vector(AnyOf(NUMBER, String("numeric text", pattern=rf"^\s*{_NUMERIC}\s*$"),
                 Tagged("quantity", ("Quantity",), "a Quantity")), 3),
    String('"x, y, z" text', pattern=rf"^\s*{_NUMERIC}\s*,\s*{_NUMERIC}\s*,\s*{_NUMERIC}\s*$"),
    text='X, Y or Z, or a direction as three numbers ([x, y, z] or "x, y, z" text)')


# -- conditional requirements across keys (BUG-265) --------------------------
#
# A key a handler needs on some paths only ("angle when mode=distance_angle",
# "one of obstacle / obstacles") is optional in the table; the op's rules in
# param_spec.RULES say when it is needed. Each rule is checked by
# params.check after the per-key types and published in the op's
# input_schema as an ``allOf`` fragment. A rule is a necessary condition the
# handler states; the handler stays the final judge of the call.


def _given(params: dict, key: str) -> bool:
    value = params.get(key)
    return value is not None and not (isinstance(value, (list, tuple)) and not value)


def _alternative_text(alternative: tuple[str, ...]) -> str:
    return " + ".join(alternative)


class Rule:
    """One conditional requirement on an operation's keys."""

    text = ""

    def violation(self, params: dict) -> str:
        """Why ``params`` breaks the rule ("" when it holds)."""
        raise NotImplementedError  # pragma: no cover

    def conflict(self, params: dict) -> str:
        """``violation`` for a draft (a recipe step still being written): only what the keys
        given already contradict, never what a later edit may still add."""
        return self.violation(params)

    def schema(self) -> dict:
        raise NotImplementedError  # pragma: no cover

    @property
    def keys(self) -> set[str]:
        raise NotImplementedError  # pragma: no cover

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.text!r})"


class AnyRequired(Rule):
    """At least one alternative is given; an alternative is a key or a tuple
    of keys given together (``("edges", "points")``). An empty list is absent."""

    def __init__(self, *alternatives: str | tuple[str, ...]):
        self.alternatives = tuple((a,) if isinstance(a, str) else tuple(a) for a in alternatives)
        self.text = "one of " + " / ".join(_alternative_text(a) for a in self.alternatives)

    @property
    def keys(self) -> set[str]:
        return {k for a in self.alternatives for k in a}

    def violation(self, params: dict) -> str:
        if any(all(_given(params, k) for k in a) for a in self.alternatives):
            return ""
        return f"needs {self.text}"

    def conflict(self, params: dict) -> str:
        return ""  # only missing keys can break it

    def schema(self) -> dict:
        return {"anyOf": [{"required": list(a)} for a in self.alternatives]}


class OneRequired(AnyRequired):
    """Exactly one of the keys is given."""

    def __init__(self, *keys: str):
        super().__init__(*keys)
        self.text = "exactly one of " + " / ".join(keys)

    def violation(self, params: dict) -> str:
        given = [a[0] for a in self.alternatives if _given(params, a[0])]
        if len(given) == 1:
            return ""
        return f"needs {self.text}" + (f"; got {' and '.join(given)}" if given else "")

    def conflict(self, params: dict) -> str:
        # A step may still lack its other keys when recorded, but a step that names none of
        # the alternatives (or several) can never run.
        return self.violation(params)

    def schema(self) -> dict:
        return {"oneOf": [{"required": list(a)} for a in self.alternatives]}


class RequiredWhen(Rule):
    """``keys`` are needed when ``field`` (``default`` when absent) is one of
    ``values``; ``contains``: when the list ``field`` holds one of them."""

    def __init__(self, field: str, values: Iterable[str], keys: Iterable[str], *,
                 default: str | None = None, contains: bool = False, case_insensitive: bool = False,
                 unless: str | tuple | None = None):
        self.field, self.values, self.needed = field, tuple(values), tuple(keys)
        self.default, self.contains, self.case_insensitive = default, contains, case_insensitive
        #: the rule does not apply when this key (or one of these keys) is given (it replaces ``keys``)
        self.unless = (unless,) if isinstance(unless, str) else tuple(unless or ())
        shown = ", ".join(repr(v) for v in self.values)
        which = f"includes {shown}" if contains else (
            f"is {shown}" if len(self.values) == 1 else f"is one of {shown}")
        self.text = f"{' and '.join(self.needed)} when {field} {which}"

    @property
    def keys(self) -> set[str]:
        return {self.field, *self.needed, *self.unless}

    def _norm(self, value) -> str:
        text = str(value)
        return text.strip().casefold() if self.case_insensitive else text

    def applies(self, params: dict) -> bool:
        if any(_given(params, key) for key in self.unless):
            return False
        value = params.get(self.field)
        if value is None:
            value = self.default
        if value is None:
            return False
        wanted = {self._norm(v) for v in self.values}
        if self.contains:
            items = value if isinstance(value, (list, tuple)) else (value,)
            return any(self._norm(v) in wanted for v in items)
        return self._norm(value) in wanted

    def violation(self, params: dict) -> str:
        if not self.applies(params):
            return ""
        missing = [k for k in self.needed if not _given(params, k)]
        if not missing:
            return ""
        return f"needs {' and '.join(missing)} when {self.field} " + self.text.split(f" when {self.field} ", 1)[1]

    def conflict(self, params: dict) -> str:
        return ""  # only missing keys can break it

    def schema(self) -> dict:
        match = {"enum": list(self.values)}
        condition = {"properties": {self.field: {"contains": match} if self.contains else match}}
        if self.default is None or self.default not in self.values:
            condition["required"] = [self.field]
        if self.unless:
            condition = {"allOf": [condition, *({"not": {"required": [key]}} for key in self.unless)]}
        return {"if": condition, "then": {"required": list(self.needed)}}


class OnlyWith(Rule):
    """``key`` is given only together with ``partner`` (Thicken: side only
    with thickness; offset2 / reverse only with offset1)."""

    def __init__(self, key: str, partner: str):
        self.key, self.partner = key, partner
        self.text = f"{key} only with {partner}"

    @property
    def keys(self) -> set[str]:
        return {self.key, self.partner}

    def violation(self, params: dict) -> str:
        if _given(params, self.key) and not _given(params, self.partner):
            return f"takes {self.key} only together with {self.partner}"
        return ""

    def schema(self) -> dict:
        return {"if": {"required": [self.key]}, "then": {"required": [self.partner]}}


class OnlyWhen(Rule):
    """``key`` is given only when ``field`` (``default`` when absent) is one of
    ``values`` (Thicken: wall_direction only with walls=direction; target only
    with result=add or cut). Null is absent."""

    def __init__(self, key: str, field: str, values: Iterable[str], *,
                 default: str | None = None, case_insensitive: bool = False):
        self.key, self.field, self.values = key, field, tuple(values)
        self.default, self.case_insensitive = default, case_insensitive
        shown = ", ".join(repr(v) for v in self.values)
        self.text = f"{key} only when {field} is " + (shown if len(self.values) == 1 else f"one of {shown}")

    @property
    def keys(self) -> set[str]:
        return {self.key, self.field}

    def _norm(self, value) -> str:
        text = str(value)
        return text.strip().casefold() if self.case_insensitive else text

    def violation(self, params: dict) -> str:
        if not _given(params, self.key):
            return ""
        value = params.get(self.field)
        if value is None:
            value = self.default
        if value is not None and self._norm(value) in {self._norm(v) for v in self.values}:
            return ""
        return f"takes {self.text}" + ("" if value is None else f"; {self.field} is {value!r}")

    def conflict(self, params: dict) -> str:
        # A draft may still gain the field; only a field already given and different contradicts.
        return self.violation(params) if params.get(self.field) is not None or self.default is not None else ""

    def schema(self) -> dict:
        return {"if": {"required": [self.key]},
                "then": {"properties": {self.field: {"enum": list(self.values)}}}
                if self.default is not None and self.default in self.values else
                {"required": [self.field], "properties": {self.field: {"enum": list(self.values)}}}}


class SumAbove(Rule):
    """The lengths of ``keys`` (an absent one counts 0) add up to more than the
    ``floor_key`` length (``floor_mm`` when it is absent). Thicken: the solid
    must be thicker than the tolerance (offset1 + offset2, or the legacy
    thickness, > tolerance). A value that is not a length is the type check's."""

    def __init__(self, keys: tuple[str, ...], floor_key: str, floor_mm: float):
        self.sum_keys, self.floor_key, self.floor_mm = tuple(keys), floor_key, floor_mm
        self.text = f"{' + '.join(keys)} greater than {floor_key} (default {floor_mm:g} mm)"

    @property
    def keys(self) -> set[str]:
        return {*self.sum_keys, self.floor_key}

    def _mm(self, params: dict, key: str, absent: float) -> float | None:
        value = params.get(key)
        if value is None:
            return absent
        if not _is_quantity(value) or not _real(value.value) or not isinstance(value.unit, str):
            return None
        table = _units()._LENGTH_TO_MM
        factor = table.get(value.unit.strip(), table.get(value.unit.strip().lower()))
        return None if factor is None else float(value.value) * factor

    def violation(self, params: dict) -> str:
        parts = [self._mm(params, key, 0.0) for key in self.sum_keys]
        floor = self._mm(params, self.floor_key, self.floor_mm)
        if floor is None or any(part is None for part in parts) or not any(k in params for k in self.sum_keys):
            return ""
        total = sum(parts)
        if total > floor:
            return ""
        return (f"needs {' + '.join(self.sum_keys)} greater than {self.floor_key}: the sum is {total:g} mm, "
                f"{self.floor_key} {floor:g} mm")

    def schema(self) -> dict:
        return {"description": f"needs {self.text}"}
