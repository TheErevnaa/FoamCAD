# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh vocabulary for semantic regions and pairs (hand-off spec part 1, table 4.4).

Pure data and lookups: which OpenFOAM patch type a surface gets from its role, which FoamMesh relation
kind a pair kind is, and whether a volume is fluid or solid. FoamCAD keeps its own roles; these are the
words FoamMesh stores them under, so neither side translates.

Decided (Q4): a `symmetry` face defaults to `symmetryPlane`; `wedge` and `empty` are patch-type
overrides on a surface, not roles. Coupled types (cyclic, mapped and their non-conformal forms) are
never typed by hand: a surface whose type comes from a pair has no patch type here (None).
"""

from __future__ import annotations

from .region import SemanticRole

#: The patch types a person may set on a surface (F2).
PATCH_TYPES = ("patch", "wall", "symmetry", "symmetryPlane", "empty", "wedge")

#: The pair kinds FoamMesh understands (F3), and the legacy kinds older documents carry.
PAIR_KINDS = ("cyclic", "cyclicNonConformal", "slidingInterface", "mapped", "regionInterface")
LEGACY_PAIR_KINDS = ("interface", "periodic", "coupled")
ALL_PAIR_KINDS = PAIR_KINDS + LEGACY_PAIR_KINDS

#: A legacy kind read as the FoamMesh kind it meant: a periodic pair is a conformal cyclic, an
#: interface a conformal region interface, a coupled pair a non-conformal (mapped) one.
LEGACY_KIND = {"periodic": "cyclic", "interface": "regionInterface", "coupled": "mapped"}

#: Pair kind -> FoamMesh relation kind (table 4.4 / section 3.1).
RELATION_KIND = {
    "cyclic": "periodic",
    "cyclicNonConformal": "periodic",
    "slidingInterface": "slidingInterface",
    "mapped": "regionInterfaceNonConformal",
    "regionInterface": "regionInterfaceConformal",
}

#: The transform types a pair may carry.
TRANSFORM_TYPES = ("coincident", "translational", "rotational")

#: Role -> (surfaceRole, boundaryCategory, meshPatchType). meshPatchType None: from the pair.
_ROLE_TABLE = {
    SemanticRole.WALL: ("externalBoundary", "wall", "wall"),
    SemanticRole.GROUND: ("externalBoundary", "wall", "wall"),
    SemanticRole.INLET: ("externalBoundary", "inlet", "patch"),
    SemanticRole.OUTLET: ("externalBoundary", "outlet", "patch"),
    SemanticRole.SYMMETRY: ("externalBoundary", "symmetry", "symmetryPlane"),
    SemanticRole.FARFIELD: ("externalBoundary", "far_field", "patch"),
    SemanticRole.EXTERNAL_BOUNDARY: ("externalBoundary", "unclassified", "patch"),
    SemanticRole.UNCLASSIFIED: ("externalBoundary", "unclassified", "patch"),
    SemanticRole.PERIODIC_SIDE: ("externalBoundary", "interface", None),
    SemanticRole.INTERFACE_SIDE: ("regionInterfaceConformal", "interface", None),
    SemanticRole.BAFFLE: ("blockingBaffle", "wall", "wall"),
    SemanticRole.THIN_WALL: ("blockingBaffle", "wall", "wall"),
    SemanticRole.POROUS_JUMP: ("jumpSurface", "interface", None),
    SemanticRole.FAN_DISK: ("jumpSurface", "interface", None),
}

#: Roles whose patch type comes from a pair, never from the role or a hand-set type.
PAIR_TYPED_ROLES = frozenset(role for role, row in _ROLE_TABLE.items() if row[2] is None)

#: The boundary category an override implies (table 4.4's last row).
_OVERRIDE_CATEGORY = {"wedge": "wedge", "empty": "unclassified"}

#: Volume roles that are solid; every other volume role is fluid.
SOLID_ROLES = frozenset({SemanticRole.SOLID_VOLUME})
REGION_TYPES = ("fluid", "solid")


def _is_surface(region) -> bool:
    return region.sem_id.kind.value == "surfreg"


def paired_surfaces(table) -> set:
    """The sem_ids of every surface that is a side of some pair in `table`."""
    sides = set()
    for region in table.regions.values():
        if region.pair is not None:
            sides.update(region.pair.sides)
    return sides


def patch_type_for(region, table=None) -> str | None:
    """The OpenFOAM patch type of a surface region: its override, else its role's default (table 4.4).

    None for a surface whose type comes from a pair (a pair-typed role, or, when `table` is given, a side
    of a pair), and for anything that is not a surface region.
    """
    if not _is_surface(region) or region.role in PAIR_TYPED_ROLES:
        return None
    if table is not None and region.sem_id in paired_surfaces(table):
        return None
    if region.mesh_patch_type:
        return region.mesh_patch_type
    row = _ROLE_TABLE.get(region.role)
    return row[2] if row else None


def surface_role_for(region) -> str | None:
    """FoamMesh's `surfaceRole` for a surface region (table 4.4); None for a non-surface."""
    if not _is_surface(region):
        return None
    row = _ROLE_TABLE.get(region.role)
    return row[0] if row else "externalBoundary"


def boundary_category_for(region) -> str | None:
    """FoamMesh's `boundaryCategory` for a surface region (table 4.4); a wedge/empty override sets it."""
    if not _is_surface(region):
        return None
    if region.mesh_patch_type in _OVERRIDE_CATEGORY and region.role not in PAIR_TYPED_ROLES:
        return _OVERRIDE_CATEGORY[region.mesh_patch_type]
    row = _ROLE_TABLE.get(region.role)
    return row[1] if row else "unclassified"


def canonical_kind(kind: str) -> str:
    """A pair kind as one of `PAIR_KINDS` (a legacy kind read as the kind it meant)."""
    kind = LEGACY_KIND.get(kind, kind)
    if kind not in PAIR_KINDS:
        raise ValueError(f"unknown pair kind {kind!r}; expected one of {list(ALL_PAIR_KINDS)}")
    return kind


def relation_kind(kind: str) -> str:
    """FoamMesh's relation kind for a pair kind (table 4.4); legacy kinds are read too."""
    return RELATION_KIND[canonical_kind(kind)]


def region_type_for(region) -> str | None:
    """"fluid" or "solid" for a volume region: its stored type, else from its role; None otherwise."""
    if region.sem_id.kind.value != "volreg":
        return None
    if region.region_type:
        return region.region_type
    return "solid" if region.role in SOLID_ROLES else "fluid"
