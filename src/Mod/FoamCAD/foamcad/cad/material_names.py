# SPDX-License-Identifier: LGPL-2.1-or-later
"""The 18 names of FoamCAD's earlier material table, and their one-time mapping to library ids (PLAN-034 R4b).

``OLD_TABLE`` is the table ``materials.py`` held until the library replaced it: name, the density it gave
(kg/m^3), its colour (sRGB 0-255) and note. Three things read it: ``Distribution/materials_merge.py`` (rule
D9 (3), the handbook value, and the colours), ``Test/test_material_library.py``, and the mapping below.

A file saved before the library names a material by one of these names (``FoamCADMaterial``) and may hold
the earlier density (``FoamCADDensity``). ``map_document`` gives each such part its library id
(``FoamCADMaterialId``) once, moves a density that is still the earlier table's to the library's value, and
returns what it did; ``install`` runs it whenever a document has been opened and writes the report to the
Report view. A density the user typed (any value other than the earlier table's) is kept and said so.
"""

from __future__ import annotations

from . import material_library

OLD_TABLE = (
    ("Steel", 7850.0, (140, 145, 150), "carbon steel"),
    ("Stainless Steel 304", 8000.0, (190, 195, 200), ""),
    ("Aluminium 6061", 2700.0, (200, 205, 210), ""),
    ("Aluminium 7075", 2810.0, (195, 200, 208), ""),
    ("Titanium Ti-6Al-4V", 4430.0, (160, 160, 165), ""),
    ("Copper", 8960.0, (184, 115, 51), ""),
    ("Brass", 8500.0, (200, 170, 70), ""),
    ("Cast Iron", 7200.0, (95, 98, 102), ""),
    ("ABS", 1040.0, (230, 225, 210), ""),
    ("Nylon PA6", 1140.0, (235, 235, 225), ""),
    ("Polycarbonate", 1200.0, (210, 225, 235), ""),
    ("PLA", 1240.0, (220, 90, 60), ""),
    ("Carbon Fibre Laminate", 1600.0, (40, 40, 45), ""),
    ("Glass", 2500.0, (170, 210, 220), ""),
    ("Oak", 750.0, (160, 120, 70), ""),
    ("Concrete", 2400.0, (170, 170, 165), ""),
    ("Water", 1000.0, (90, 150, 220), ""),
    ("Air", 1.204, (225, 235, 245), "20 C, 1 atm"),
)
OLD_NAMES = tuple(row[0] for row in OLD_TABLE)
OLD_DENSITY = {row[0].casefold(): row[1] for row in OLD_TABLE}

MATERIAL_PROPERTY = "FoamCADMaterial"
MATERIAL_ID_PROPERTY = "FoamCADMaterialId"
DENSITY_PROPERTY = "FoamCADDensity"
#: The domain fluid's library id (CAD.MATERIAL.FLUID.SET) is a property of a hidden document object, as the
#: named cameras are (BUG-3070): a change to it is in the command's transaction, so it is one undo step, marks
#: the document changed and is saved with the file.
STORE_OBJECT = "FoamCADMaterials"
DOMAIN_FLUID_PROPERTY = "FoamCADDomainFluid"
#: Its name beside the id (F-10-11): a user material's id may mean another material on another computer.
DOMAIN_FLUID_NAME_PROPERTY = "FoamCADDomainFluidName"


def _stored(doc, prop) -> str:
    getter = getattr(doc, "getObject", None)
    store = getter(STORE_OBJECT) if getter is not None else None
    return str(getattr(store, prop, "") or "") if store is not None else ""


def domain_fluid(doc) -> str:
    """The library id of *doc*'s domain fluid, or "" when none is set."""
    return _stored(doc, DOMAIN_FLUID_PROPERTY)


def domain_fluid_entry(doc) -> tuple:
    """``(library material, "")`` of *doc*'s domain fluid; ``(None, reason)`` when this computer's library does not
    have it, or has a solid or a fluid of another name under its id; ``(None, "")`` when none is set (F-10-11)."""
    ident, name = domain_fluid(doc), _stored(doc, DOMAIN_FLUID_NAME_PROPERTY)
    if not ident:
        return None, ""
    entry = material_library.library().get(ident)
    if entry is None:
        return None, ("The domain fluid '%s' is not in this computer's material library. The hand-off has no fluid. "
                      "Choose the fluid again." % (name or ident))
    if entry.kind != "fluid":
        return None, ("'%s' in this computer's library is a solid, not the domain fluid of this document. The hand-off "
                      "has no fluid. Choose the fluid again." % entry.name)
    if entry.user and name and not entry.answers_to(name):
        return None, ("The domain fluid of this document is '%s', but in this computer's library its id %s belongs to "
                      "'%s'. The hand-off has no fluid. Choose the fluid again." % (name, entry.id, entry.name))
    return entry, ""


_OUTPUT_NO_RECOMPUTE = 8 | 16


def _same(a, b) -> bool:
    return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(b)))


def name_mapping(library=None) -> list[dict]:
    """The 18 rows of the mapping: earlier name, library id and name, earlier and library density, source."""
    library = library or material_library.library()
    rows = []
    for name, old_density, _rgb, _note in OLD_TABLE:
        entry = library.get(library.old_name_id(name))
        rows.append({"old_name": name, "id": entry.id, "name": entry.name, "old_density": old_density,
                     "density": entry.density_kg_m3, "changed": not _same(old_density, entry.density_kg_m3),
                     "source": entry.source_text(), "state": entry.state})
    return rows


def map_document(doc, library=None) -> list[dict]:
    """Give every part of *doc* that names an earlier material, and has no library id yet, its id.

    One row per part mapped: ``object``, ``material`` (the name, unchanged), ``id``, ``old_density`` (what the
    mass figures used before), ``density`` (what they use now) and ``density_action``:
    ``"library"`` (the earlier table's value moved to the library's), ``"same"`` (both agree) or ``"kept"`` (a
    density typed on the part stays). A part that already has ``FoamCADMaterialId`` is not touched: the
    mapping happens once.
    """
    library = library or material_library.library()
    rows = []
    for obj in getattr(doc, "Objects", None) or ():
        own = getattr(obj, "PropertiesList", None) or ()  # its own properties: a link shows its part's too
        name = str(getattr(obj, MATERIAL_PROPERTY, "") or "").strip() if MATERIAL_PROPERTY in own else ""
        if not name or MATERIAL_ID_PROPERTY in own:
            continue
        ident = library.old_name_id(name)
        entry = library.get(ident) if ident else None
        if entry is None:
            continue
        old = OLD_DENSITY[name.casefold()] if name.casefold() in OLD_DENSITY else None
        stored = float(getattr(obj, DENSITY_PROPERTY, 0.0) or 0.0) if DENSITY_PROPERTY in own else 0.0
        obj.addProperty("App::PropertyString", MATERIAL_ID_PROPERTY, "FoamCAD BOM",
                        "Id of the part's material in FoamCAD's material library", _OUTPUT_NO_RECOMPUTE)
        setattr(obj, MATERIAL_ID_PROPERTY, entry.id)
        row = {"object": obj.Name, "label": str(getattr(obj, "Label", obj.Name)), "material": name,
               "id": entry.id, "name": entry.name, "source": entry.source_text(), "state": entry.state}
        if stored > 0.0 and old is not None and not _same(stored, old):
            row.update(old_density=stored, density=stored, density_action="kept")
        else:  # the earlier table's value, stored on the part or read from the table when mass was computed
            new = entry.density_kg_m3
            if stored > 0.0 and new is not None and not _same(stored, new):
                setattr(obj, DENSITY_PROPERTY, new)
            row.update(old_density=old, density=new,
                       density_action="same" if old is not None and new is not None and _same(old, new)
                       else "library")
        rows.append(row)
    return rows


def report_lines(doc_label, rows) -> list[str]:
    """The report of ``map_document`` as the user reads it (empty when nothing was mapped)."""
    if not rows:
        return []
    changed = [r for r in rows if r["density_action"] == "library"]
    lines = ["%s: %d part(s) named a material of the earlier FoamCAD table; each now has its material "
             "library id%s." % (doc_label, len(rows),
                                 ", and %d changed density, so their mass changes" % len(changed)
                                 if changed else "")]
    for r in rows:
        at = " at %s" % r["state"] if r["state"] else ""
        if r["density_action"] == "library":
            density = "density %g -> %g kg/m³%s (%s)" % (r["old_density"], r["density"], at, r["source"])
        elif r["density_action"] == "kept":
            density = "density %g kg/m³ kept (typed on the part; the library has %s)" % (
                r["density"], r["source"])
        else:
            density = "density %g kg/m³%s unchanged" % (r["density"], at)
        lines.append("  %s: material %r -> id %s (%s); %s" % (r["label"], r["material"], r["id"], r["name"],
                                                              density))
    return lines


#: Document name -> the rows of its last mapping (the GUI check and a panel read it).
REPORTS: dict = {}


class _Observer:
    """Maps a document once it has been read from its file.

    BUG-4715: Python document observers never get ``slotFinishRestoreDocument`` (the core's Python observer
    has no such slot), so the mapping never ran. They do get ``slotCreatedDocument`` (before the file is
    read) and ``slotActivateDocument``, which both open paths send once the file is read
    (``Application::openDocuments`` and the stepped restore). A created document is therefore mapped at its
    first activation, or recompute, at which it is not being read and has objects.
    """

    def __init__(self):
        self._created: set = set()

    def slotCreatedDocument(self, doc):  # noqa: N802 - observer API
        self._created.add(getattr(doc, "Name", ""))

    def _read(self, doc):
        if getattr(doc, "Name", "") not in self._created or getattr(doc, "Restoring", False) \
                or not getattr(doc, "Objects", None):
            return
        touched = {obj.Name for obj in doc.Objects if "Touched" in (getattr(obj, "State", None) or ())}
        self.slotFinishRestoreDocument(doc)
        for row in REPORTS.get(doc.Name, ()):  # as when read from the file: the mapping asks for no recompute
            obj = doc.getObject(row["object"])
            if obj is not None and obj.Name not in touched:
                obj.purgeTouched()

    slotActivateDocument = slotRecomputedDocument = _read

    def slotFinishRestoreDocument(self, doc):  # noqa: N802 - observer API
        self._created.discard(getattr(doc, "Name", ""))
        if getattr(doc, "ApplyingChangeSet", False):  # a replica's change set carries the master's values
            return
        try:
            rows = map_document(doc)
        except Exception as exc:  # noqa: BLE001 - a mapping failure must not stop a file from opening
            _warn("[FoamCAD] material mapping of %s failed: %s\n" % (getattr(doc, "Label", "?"), exc))
            return
        if rows:
            REPORTS[doc.Name] = rows
            lines = report_lines(doc.Label, rows)
            _warn("".join("[FoamCAD] %s\n" % line for line in lines), lines[0])

    def slotDeletedDocument(self, doc):  # noqa: N802 - observer API
        self._created.discard(getattr(doc, "Name", ""))
        REPORTS.pop(getattr(doc, "Name", ""), None)


#: Set by the GUI (``Gui/commands_material.py``): ``callable(summary, text)`` that also shows the summary in
#: the status bar. Without it (headless) the report goes to the console / Report view alone.
REPORTER: list = [None]


def _warn(text, summary=""):  # pragma: no cover - application integration
    if REPORTER[0] is not None and summary:
        try:
            REPORTER[0](summary, text)
            return
        except Exception:  # noqa: BLE001 - the report is still written below
            pass
    import FoamApp  # noqa: PLC0415

    FoamApp.Console.PrintWarning(text)


_OBSERVER: list = []


def install():  # pragma: no cover - application integration
    if not _OBSERVER:
        import FoamApp  # noqa: PLC0415

        _OBSERVER.append(_Observer())
        FoamApp.addDocumentObserver(_OBSERVER[0])
    return _OBSERVER[0]
