# SPDX-License-Identifier: LGPL-2.1-or-later
"""Reader of FoamCAD's material library (PLAN-034 R4b, D8 to D11). Pure Python: no FoamCAD or GUI import.

The shipped library is ``Resources/materials/index.json`` (written by ``Distribution/materials_merge.py``).
A user's own materials are JSON files in a user folder (``<user data>/materials``), never in the shipped
folder. One ``Library`` holds both: get by id, resolve a typed name (id, one of the 18 names of FoamCAD's
earlier table, or a name or alias only one material has), and search.

Ids: a shipped material keeps its id (FoamFlow's, for a material taken from FoamFlow). Every user material's
id starts with ``user.``, so it can never take a shipped id; a user file that gives a shipped id, or no
prefix, is loaded under ``user.<id>``, and a second user file with the same id is left out. Both are listed
in ``Library.notes``.

A name is not an id: "Air" names the fluid ``Air``, the mixture ``Air_mix`` and the incompressible
``INCOMP_Air``. ``resolve`` answers a name only when one material has it (or it is an earlier FoamCAD
name); ``candidates`` lists the materials an ambiguous name could mean.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path

SHIPPED_FOLDER = Path(__file__).resolve().parents[2] / "Resources" / "materials"
SHIPPED_INDEX = SHIPPED_FOLDER / "index.json"
SCHEMA = "foamcad-material-library/1"
USER_SCHEMA = "foamcad-user-material/1"
USER_PREFIX = "user."
KINDS = ("solid", "fluid")
#: Class words of FoamFlow's design-value names ("Metals, steel"); the label shown drops them (GUI only).
_CLASS_WORDS = ("Metals", "Plastics", "Rubber")
#: Fluid values a material can carry, with the unit shown.
FLUID_UNITS = (("rho", "kg/m³"), ("mu", "Pa·s"), ("cp", "J/(kg·K)"), ("kappa", "W/(m·K)"))


class MaterialError(ValueError):
    """A material that cannot be read, named or saved; the message says why."""


def _key(text) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(text or ""))).strip().casefold()


def friendly_label(name: str) -> str:
    """"Metals, steel" -> "Steel"; any other name as it is. The id and the stored name do not change."""
    head, sep, rest = str(name).partition(", ")
    if sep and head in _CLASS_WORDS and rest:
        return rest[0].upper() + rest[1:]
    return str(name)


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    category: str
    aliases: tuple = ()
    subcategory: str = ""
    origin: str = ""
    licence: str = ""
    density_kg_m3: float | None = None
    density_source: str = ""
    citation: str = ""
    note: str = ""
    state: str = ""  # "20 °C, 1 atm" for a fluid's values; "" for a solid's design value
    fluid: dict | None = field(default=None, compare=False)
    colour: tuple | None = None  # sRGB 0-1
    user: bool = False
    file: str = field(default="", compare=False)  # a user material's file name

    @property
    def kind(self) -> str:
        return "solid" if self.category == "solid" else "fluid"

    @property
    def label(self) -> str:
        return friendly_label(self.name)

    def answers_to(self, text) -> bool:
        """Whether *text* is this material's id, name, label or one of its aliases (case and spacing ignored)."""
        wanted = _key(text)
        return bool(wanted) and wanted in {_key(v) for v in (self.id, self.name, self.label, *self.aliases)}

    def density_text(self) -> str:
        """The density as shown: value, the state for a fluid, and where the value comes from."""
        if self.density_kg_m3 is None:
            return "no density at %s (%s)" % (self.state or "room temperature", self.note or "not in the source")
        at = " at %s" % self.state if self.state else ""
        return "%g kg/m³%s (%s)" % (self.density_kg_m3, at, self.source_text())

    def source_text(self) -> str:
        return ": ".join(part for part in (self.density_source, self.citation) if part) or "no source given"

    def record(self) -> dict:
        """Plain data for an operation result or an MCP answer."""
        out = {"id": self.id, "name": self.name, "label": self.label, "kind": self.kind,
               "category": self.category, "subcategory": self.subcategory, "aliases": list(self.aliases),
               "density_kg_m3": self.density_kg_m3, "density_source": self.density_source,
               "citation": self.citation, "state": self.state, "origin": self.origin,
               "licence": self.licence, "user": self.user}
        if self.note:
            out["note"] = self.note
        if self.fluid:
            out["fluid"] = {key: self.fluid.get(key) for key in ("phase", *(k for k, _u in FLUID_UNITS))
                            if self.fluid.get(key) is not None}
        return out


#: Fluid value -> the words shown for it.
FLUID_WORDS = {"rho": "Density", "mu": "Dynamic viscosity", "cp": "Specific heat", "kappa": "Thermal conductivity"}


def row_text(entry: Entry) -> str:
    """One list row: label, density and id ("Steel   7800 kg/m³   [metals_steel]")."""
    density = "%g kg/m³" % entry.density_kg_m3 if entry.density_kg_m3 is not None else "no density"
    return "%s   %s   [%s]" % (entry.label, density, entry.id)


def detail_lines(entry: Entry) -> list[str]:
    """Everything the library holds about *entry*, each value with its source."""
    named = entry.label if entry.label == entry.name else "%s (%s)" % (entry.label, entry.name)
    lines = [named, "Id: %s" % entry.id,
             "Class: %s" % " / ".join(part for part in (entry.category, entry.subcategory) if part)]
    source = entry.source_text()
    lines.append("Density: %s" % entry.density_text())
    if entry.fluid:
        at = " at %s" % entry.state if entry.state else ""
        if entry.fluid.get("phase"):
            lines.append("Phase%s: %s" % (at, entry.fluid["phase"]))
        for key, unit in FLUID_UNITS[1:]:
            value = entry.fluid.get(key)
            if value is not None:
                lines.append("%s: %g %s%s (%s)" % (FLUID_WORDS[key], value, unit, at, source))
    if entry.note:
        lines.append("Note: %s" % entry.note)
    if entry.aliases:
        lines.append("Also called: %s" % ", ".join(entry.aliases))
    if entry.licence:
        lines.append("Data licence: %s" % entry.licence)
    return lines


def _entry(raw: dict, state_label: str, *, user: bool = False) -> Entry:
    ident = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not ident or not name:
        raise MaterialError("a material needs an id and a name")
    category = str(raw.get("category") or "solid")
    density = raw.get("density")
    if not isinstance(density, dict):  # a user file may give the number alone
        density = {"value": density}
    value = density.get("value")
    if value is not None:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise MaterialError("%s: density must be a number of kg/m^3 above 0" % ident)
        value = float(value)
    fluid = raw.get("fluid") if isinstance(raw.get("fluid"), dict) else None
    rgb = raw.get("colour_rgb")
    colour = tuple(float(c) / 255.0 for c in rgb) if isinstance(rgb, (list, tuple)) and len(rgb) == 3 else None
    return Entry(
        id=ident, name=name, category=category,
        aliases=tuple(str(a) for a in raw.get("aliases") or ()),
        subcategory=str(raw.get("subcategory") or ""), origin=str(raw.get("origin") or ("user" if user else "")),
        licence=str(raw.get("licence") or ""), density_kg_m3=value,
        density_source=str(density.get("source") or ("user" if user else "")),
        citation=str(density.get("citation") or ""), note=str(density.get("note") or ""),
        state="" if category == "solid" else state_label, fluid=fluid, colour=colour, user=user)


class Library:
    """The shipped library plus the materials of one user folder (None: shipped only)."""

    def __init__(self, shipped: Path | str | None = None, user_folder: Path | str | None = None):
        shipped = Path(shipped) if shipped is not None else SHIPPED_INDEX
        data = json.loads(shipped.read_text(encoding="utf-8"))
        if data.get("schema") != SCHEMA:
            raise MaterialError("%s is not a FoamCAD material library (%s)" % (shipped, SCHEMA))
        self.state = dict(data.get("state") or {})
        self.state_label = str(self.state.get("label") or "")
        self.foamflow_version = str((data.get("foamflow") or {}).get("version") or "")
        self.old_names = {str(k): str(v) for k, v in (data.get("foamcad_names") or {}).items()}
        self.user_folder = Path(user_folder) if user_folder else None
        self.notes: list[str] = []
        self.entries: list[Entry] = [_entry(raw, self.state_label) for raw in data["materials"]]
        self._by_id = {e.id.casefold(): e for e in self.entries}
        self._old = {_key(name): ident for name, ident in self.old_names.items()}
        self._load_user()
        self._by_name: dict[str, list[Entry]] = {}
        for entry in self.entries:
            for text in {_key(v) for v in (entry.name, entry.label, *entry.aliases)}:
                self._by_name.setdefault(text, []).append(entry)

    # ------------------------------------------------------------------ user folder

    def _load_user(self) -> None:
        folder = self.user_folder
        if folder is None or not folder.is_dir():
            return
        for path in sorted(folder.glob("*.json"), key=lambda p: p.name.casefold()):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                rows = raw if isinstance(raw, list) else [raw]
                for row in rows:
                    if not isinstance(row, dict):
                        raise MaterialError("not a material record")
                    self._add_user(dict(row), path.name)
            except (OSError, ValueError) as exc:  # MaterialError and a JSON error are ValueErrors
                self.notes.append("user material file %s left out: %s" % (path.name, exc))

    def _add_user(self, row: dict, file_name: str) -> None:
        given = str(row.get("id") or "").strip()
        ident = given if given.casefold().startswith(USER_PREFIX) else USER_PREFIX + given
        if given and given.casefold() in self._by_id:
            self.notes.append("user material %s (%s): the id belongs to a library material, loaded as %s"
                              % (given, file_name, ident))
        row["id"] = ident if given else ""
        entry = replace(_entry(row, self.state_label, user=True), file=file_name)
        if entry.id.casefold() in self._by_id:
            self.notes.append("user material %s (%s) left out: another user file already has this id"
                              % (entry.id, file_name))
            return
        self.entries.append(entry)
        self._by_id[entry.id.casefold()] = entry

    # ------------------------------------------------------------------ lookup

    def get(self, ident) -> Entry | None:
        """The material with this id (case ignored), or None."""
        return self._by_id.get(str(ident or "").strip().casefold())

    def candidates(self, text) -> list[Entry]:
        """Every material *text* could mean: by id, by earlier FoamCAD name, else by name, label or alias."""
        found = self.get(text)
        if found is not None:
            return [found]
        old = self._old.get(_key(text))
        if old is not None and self.get(old) is not None:
            return [self.get(old)]
        return list(self._by_name.get(_key(text), ()))

    def resolve(self, text) -> Entry | None:
        """The one material *text* names, or None when none or several do (see ``candidates``)."""
        found = self.candidates(text)
        return found[0] if len(found) == 1 else None

    def old_name_id(self, name) -> str | None:
        """The library id of one of the 18 names of FoamCAD's earlier table, or None."""
        return self._old.get(_key(name))

    def search(self, text="", kind=None, limit=None) -> list[Entry]:
        """Materials whose id, name, label, aliases or class hold every word of *text*, best match first.

        ``kind``: "solid" or "fluid" (None: both). Order: the earlier FoamCAD name's material, then an exact name,
        then a name that starts with the text, then the rest; alphabetical by label within each.
        """
        if kind is not None and kind not in KINDS:
            raise MaterialError("kind must be one of %s" % ", ".join(KINDS))
        wanted = _key(text)
        words = wanted.split()
        exact = self._old.get(wanted)
        hits = []
        for entry in self.entries:
            if kind is not None and entry.kind != kind:
                continue
            names = [_key(v) for v in (entry.label, entry.name, entry.id, *entry.aliases)]
            haystack = " ".join((*names, entry.subcategory.casefold(), entry.category.casefold()))
            if not all(word in haystack for word in words):
                continue
            if not wanted:
                rank = 3
            elif entry.id == exact:
                rank = -1
            elif wanted in names:
                rank = 0
            elif any(n.startswith(wanted) for n in names):
                rank = 1
            else:
                rank = 2
            hits.append((rank, entry.label.casefold(), entry.id, entry))
        hits.sort(key=lambda hit: hit[:3])
        found = [hit[3] for hit in hits]
        return found if limit is None else found[:max(0, int(limit))]


# ---------------------------------------------------------------------- the library in use

_CACHE: dict = {}
#: BUG-4717: the host's user material folder, handed to its worker processes (``Host/supervisor.py``). A worker
#: runs with a trimmed environment (no FOAMCAD_USER_HOME, no APPDATA), so its own user data folder is not the
#: session's: it read, and would write, another ``materials`` folder than the GUI. A folder name only.
USER_FOLDER_ENV = "FOAMCAD_USER_MATERIALS"


def default_user_folder() -> Path | None:
    """``<user data>/materials`` of this installation, or None outside FoamCAD (plain CPython). A worker
    process takes its host's folder (``USER_FOLDER_ENV``)."""
    if os.environ.get(USER_FOLDER_ENV):
        return Path(os.environ[USER_FOLDER_ENV])
    try:
        import FoamApp  # noqa: PLC0415 - absent in plain CPython

        return Path(FoamApp.getUserAppDataDir()) / "materials"
    except Exception:  # noqa: BLE001 - no application: the shipped library alone
        return None


def library(user_folder=None, *, reload: bool = False) -> Library:
    """The library with the user's materials (``user_folder``: None takes ``default_user_folder()``).

    Read once and kept until a file of the user folder is added, changed or removed (BUG-4717: a material
    saved in the GUI is then known to the process that runs CAD.MATERIAL.SET too); ``reload`` reads the
    files again in any case."""
    folder = Path(user_folder) if user_folder else default_user_folder()
    key = str(folder) if folder else ""
    stamp = _user_files(folder)
    if reload or key not in _CACHE or _CACHE[key][0] != stamp:
        _CACHE[key] = (stamp, Library(user_folder=folder))
    return _CACHE[key][1]


def _user_files(folder) -> tuple:
    """Name, size and change time of every user material file: what the kept library was read from."""
    try:
        return tuple(sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in folder.glob("*.json")))
    except (AttributeError, OSError):  # no folder
        return ()


# ---------------------------------------------------------------------- user materials


#: Longest id made from a name; the numbers of ``_free_slot`` come on top.
_SLUG_LENGTH = 60


def slug(name) -> str:
    """The ASCII id made from a name (F-10-10): accents are dropped ("Öl" -> "ol"), a letter that has no ASCII form is
    written as its code ("钢" -> "u94a2"), all else is "_". Two names may still give one id: ``user_material_slot``."""
    out = []
    for char in unicodedata.normalize("NFC", str(name or "")).casefold():
        plain = "".join(c for c in unicodedata.normalize("NFKD", char) if not unicodedata.combining(c))
        out.append(plain if plain.isascii() else "u%04x" % ord(char) if char.isalnum() else "_")
    text = re.sub(r"[^a-z0-9]+", "_", "".join(out)).strip("_")[:_SLUG_LENGTH].rstrip("_")
    if not text:
        raise MaterialError("a material needs a name with at least one letter or digit")
    return text


def user_material_record(name, kind="solid", density=None, source="", *, ident=None, fluid=None,
                         colour_rgb=None, aliases=()) -> dict:
    """The JSON record of a user material; raises MaterialError for values that cannot be kept."""
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    if not name:
        raise MaterialError("a material needs a name")
    if kind not in KINDS:
        raise MaterialError("kind must be one of %s" % ", ".join(KINDS))
    if isinstance(density, bool) or not isinstance(density, (int, float)) or density <= 0:
        raise MaterialError("density must be a number of kg/m^3 above 0")
    given = str(ident or "").strip()
    given = given[len(USER_PREFIX):] if given.casefold().startswith(USER_PREFIX) else given
    record = {"schema": USER_SCHEMA, "id": USER_PREFIX + slug(given or name), "name": name,
              "aliases": [str(a) for a in aliases], "category": "solid" if kind == "solid" else "fluid/user",
              "origin": "user", "licence": "user data",
              "density": {"value": float(density), "source": "user",
                          "citation": str(source or "").strip() or "typed by the user, no source given"}}
    if kind == "fluid":
        values = {"phase": str((fluid or {}).get("phase") or ""), "rho": float(density)}
        for key in ("mu", "cp", "kappa"):
            value = (fluid or {}).get(key)
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                    raise MaterialError("%s must be a number above 0" % key)
                values[key] = float(value)
        record["fluid"] = values
    if colour_rgb is not None:
        record["colour_rgb"] = [int(c) for c in colour_rgb]
    return record


def _free_slot(library: Library, folder: Path, name: str) -> tuple[str, Path]:
    """An id and a file for a new material *name* that no other material and no other file has."""
    base, number = slug(name), 1
    while True:
        text = base if number == 1 else "%s_%d" % (base, number)
        path = folder / (text + ".json")
        if library.get(USER_PREFIX + text) is None and not path.exists():
            return USER_PREFIX + text, path
        number += 1


def user_material_slot(folder, name, ident=None) -> tuple[str, Path, Entry | None]:
    """F-10-10: the id and the file a user material *name* is saved under, and the material it changes (None: a new one).

    A material of that name keeps its id and file; *ident* names the material to change, which may give it a new name.
    A new material never takes the id or the file of another one."""
    folder = Path(folder)
    library = Library(user_folder=folder)
    mine = [entry for entry in library.entries if entry.user]
    same = [entry for entry in mine if _key(entry.name) == _key(name)]
    if ident:
        old = library.get(ident)
        if old is None or not old.user:
            raise MaterialError("no material of your own has the id %s" % ident)
        other = next((entry for entry in same if entry.id != old.id), None)
        if other is not None:
            raise MaterialError("another material of yours is already named '%s' (%s)" % (other.name, other.id))
    elif len(same) > 1:
        raise MaterialError("%d materials of yours are named '%s'; give the id of the one to change: %s"
                            % (len(same), same[0].name, ", ".join(entry.id for entry in same)))
    elif not same:
        return (*_free_slot(library, folder, name), None)
    else:
        old = same[0]
    path = folder / old.file
    if not isinstance(json.loads(path.read_text(encoding="utf-8")), dict):
        raise MaterialError("'%s' is in the file %s, which can hold several materials and was not written by FoamCAD; "
                            "change it in that file" % (old.name, old.file))
    return old.id, path, old


def save_user_material(folder, record: dict, ident=None) -> Path:
    """Write *record* (``user_material_record``) into the user folder, under the id and file of ``user_material_slot``;
    ``record["id"]`` is that id afterwards. *ident*: the material to change, also when *record* gives it a new name.

    What the file of a changed material holds besides (aliases, a colour, a fluid's phase) stays. The shipped folder
    is refused."""
    if not folder:
        raise MaterialError("no user material folder (FoamCAD's user data folder is not known here)")
    folder = Path(folder)
    if folder.resolve() == SHIPPED_FOLDER.resolve() or SHIPPED_FOLDER.resolve() in folder.resolve().parents:
        raise MaterialError("user materials are never written into the shipped library folder")
    _entry(dict(record), "", user=True)  # the record reads back
    folder.mkdir(parents=True, exist_ok=True)
    record["id"], path, old = user_material_slot(folder, record["name"], ident)
    if old is not None:
        before = json.loads(path.read_text(encoding="utf-8"))
        kept = {key: value for key, value in before.items() if key not in record and key != "fluid"}
        record.update(kept, aliases=record["aliases"] or list(before.get("aliases") or ()))
        if "fluid" in record and isinstance(before.get("fluid"), dict):
            record["fluid"]["phase"] = record["fluid"]["phase"] or str(before["fluid"].get("phase") or "")
    fresh = path.with_name(path.name + ".tmp")  # a write that fails leaves the old file whole
    fresh.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(fresh, path)
    return path


def name_note(entry: Entry | None) -> str:
    """What to say when a library material also has the name of the user material *entry* ("" when none has)."""
    found = library().candidates(entry.name) if entry is not None else []
    if not any(not other.user for other in found):
        return ""
    if len(found) == 1:
        return ("A library material is also named '%s'. By name the library one is used; choose yours from the list."
                % entry.name)
    return ("A library material is also named '%s', so the name alone does not say which one is meant; choose yours "
            "from the list." % entry.name)


__all__ = ["Entry", "Library", "MaterialError", "SHIPPED_FOLDER", "SHIPPED_INDEX", "USER_PREFIX", "KINDS",
           "FLUID_UNITS", "default_user_folder", "friendly_label", "library", "name_note", "save_user_material", "slug",
           "user_material_record", "user_material_slot"]
