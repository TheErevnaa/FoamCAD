# SPDX-License-Identifier: LGPL-2.1-or-later
"""Build the corpus/select and corpus/measure fixtures, and name faces by geometry.

WHY THIS IS SHARED
------------------
`select_corpus_check.py` and `measure_corpus_check.py` certify the same four
composite fixtures from opposite sides: one asks which faces a predicate
selects, the other asks what the whole solid measures. Both goldens are derived
from the *same* construction arithmetic in the authoring scripts, so if the two
checks built the geometry from two copies of the recipe, a drift in one copy
would silently invalidate one set of goldens while the other kept passing. One
builder, read from the case's own `fixture` block, removes that failure mode.

The builders take their dimensions from `truth.json` rather than holding them,
so a case can change a dimension without a check edit -- and so that the
dimensions the golden was computed from are provably the dimensions the
geometry was built from.

NAMING FACES
------------
`resolve_faces` is the other half of the contract. A case never says "Face7":
OCCT's face numbering is an artefact of the modelling history, and a corpus
that hard-codes it certifies the numbering rather than the operation. A case
names the geometric property that makes a face unique -- surface type, outward
normal, area, radius, plane offset, or a centroid half-space -- and the check
asserts that exactly the expected number of faces have it. When a selector is
declared unique and two faces match, that is a failure: the case's arithmetic
was wrong about the fixture, and it must not go on to certify anything.
"""

from __future__ import annotations

import math

_TOL_ABS = 1e-6
_TOL_REL = 1e-9


# ------------------------------------------------------------------ builders


def _q(facade_quantity, value):
    return facade_quantity(float(value), "mm")


class FixtureBuilder:
    """Builds a corpus fixture through the governed Facade, never behind it.

    Every fixture is created with the same `CAD.*` operations a user would
    issue. A fixture assembled by poking `doc.addObject` directly would be
    geometry the product cannot itself produce, and certifying a selection over
    it would prove nothing about the shipped path.

    One exception, declared rather than quietly taken: `_open_shell_box` drops
    a face from a Facade-built box, because FoamCAD authors no open shell and
    an open shell is exactly the geometry §12.8's opening and free-edge
    predicates exist for. The reasoning is on that method.
    """

    def __init__(self, run, quantity, document):
        self._run = run              # run(command_id, **params) -> OperationResult
        self._q = quantity           # the Facade's Quantity type
        self._doc = document
        self._cache = {}

    # -- primitives

    def _primitive(self, name, params):
        kind = str(params["type"])
        kw = {"kind": kind, "name": name}
        if kind == "box":
            kw.update(length=_q(self._q, params["length"]),
                      width=_q(self._q, params["width"]),
                      height=_q(self._q, params["height"]))
        elif kind == "cylinder":
            kw.update(radius=_q(self._q, params["radius"]),
                      height=_q(self._q, params["height"]))
        elif kind == "sphere":
            kw.update(radius=_q(self._q, params["radius"]))
        elif kind == "cone":
            kw.update(radius1=_q(self._q, params.get("radius1", params.get("radius"))),
                      radius2=_q(self._q, params.get("radius2", 0)),
                      height=_q(self._q, params["height"]))
        elif kind == "torus":
            kw.update(radius1=_q(self._q, params["radius1"]),
                      radius2=_q(self._q, params["radius2"]))
        else:  # pragma: no cover - a case would have to invent a primitive
            raise ValueError(f"unhandled primitive type {kind!r}")
        if "position" in params:
            kw["position"] = tuple(_q(self._q, c) for c in params["position"])
        result = self._run("CAD.PRIMITIVE.CREATE", **kw)
        if not result.succeeded:
            raise RuntimeError(f"CAD.PRIMITIVE.CREATE {name}: {result.message}")
        return result.created[0].identifier

    def _box(self, name, spec):
        params = dict(spec)
        params["type"] = "box"
        return self._primitive(name, params)

    # -- composites

    def _box_cut(self, tag, spec):
        base = self._box(f"BC{tag}", spec["base"])
        tool = self._box(f"BT{tag}", spec["tool"])
        result = self._run("CAD.BOOLEAN.CUT", base=base, tool=tool, name=f"BX{tag}")
        if not result.succeeded:
            raise RuntimeError(f"CAD.BOOLEAN.CUT {tag}: {result.message}")
        return result.created[0].identifier

    def _box_fillet_vertical(self, tag, spec):
        base = self._box(f"FB{tag}", spec["base"])
        edges = self._vertical_edges(base)
        if len(edges) != 4:
            raise RuntimeError(
                f"fillet fixture {tag}: expected 4 vertical edges on a box, "
                f"found {len(edges)}"
            )
        result = self._run("CAD.FILLET", base=base, name=f"FL{tag}",
                           radius=_q(self._q, spec["radius"]), edges=edges)
        if not result.succeeded:
            raise RuntimeError(f"CAD.FILLET {tag}: {result.message}")
        return result.created[0].identifier

    def _plate_bores(self, tag, spec):
        current = self._box(f"PB{tag}", spec["base"])
        height = float(spec["base"]["height"])
        for i, bore in enumerate(spec["bores"]):
            # The drill over-runs the plate in both directions so the cut is a
            # clean through bore rather than a face-coincident boolean.
            drill = self._primitive(f"PD{tag}{i}", {
                "type": "cylinder", "radius": bore["radius"],
                "height": height + 2 * height,
                "position": [bore["x"], bore["y"], -height],
            })
            result = self._run("CAD.BOOLEAN.CUT", base=current, tool=drill,
                               name=f"PC{tag}{i}")
            if not result.succeeded:
                raise RuntimeError(f"CAD.BOOLEAN.CUT bore {i} of {tag}: {result.message}")
            current = result.created[0].identifier
        return current

    def _open_shell_box(self, tag, spec):
        """A box with one face dropped: the open shell §12.8 selects openings on.

        The one fixture here whose final step is not a Facade operation, and
        the reason is worth stating rather than hiding. FoamCAD authors solids;
        it has no command that produces an open shell, because an open shell is
        not something an engineer asks for -- it is what arrives from a STEP
        file, which is why §9.1 lists it as a condition to *diagnose* and §12.8
        gives rules an opening/free-edge predicate to select it with. Certifying
        those predicates needs geometry of that class on the table, and the case
        declares it as such (`source: imported`).

        The box itself is still built through `CAD.PRIMITIVE.CREATE`, so its
        dimensions -- and therefore every area the case derives -- come from the
        governed path. Only the removal of one face is direct, and the face to
        remove is named by its outward normal, never by index: OCCT numbering is
        an artefact of the modelling history, and `prep_corpus_check` drops a
        face the same way for the same reason.
        """
        import Part  # noqa: PLC0415 - kernel access, as in prep_corpus_check

        base = self._box(f"OB{tag}", spec["base"])
        source = self._doc.getObject(base)
        axis = {"x": 0, "y": 1, "z": 2}[str(spec["open_face"])[0].lower()]
        want = 1.0 if str(spec["open_face"]).endswith("max") else -1.0

        kept = [
            face for face in source.Shape.Faces
            if abs(face.normalAt(0, 0)[axis] - want) > 1e-6
        ]
        if len(kept) != len(source.Shape.Faces) - 1:
            raise RuntimeError(
                f"open shell fixture {tag}: dropping the {spec['open_face']} face "
                f"left {len(kept)} of {len(source.Shape.Faces)}; the selector is "
                f"not naming exactly one face"
            )

        obj = self._doc.addObject("Part::Feature", f"OS{tag}")
        obj.Shape = Part.Shell(kept)
        source.Visibility = False
        self._doc.recompute()
        if obj.Shape.isClosed():
            raise RuntimeError(
                f"open shell fixture {tag}: the shell came out closed, so it "
                f"has no free edges and would certify nothing"
            )
        return obj.Name

    def _cyl_cone_fuse(self, tag, spec):
        shaft = self._primitive(f"SC{tag}", {
            "type": "cylinder", "radius": spec["radius"],
            "height": spec["cylinder_height"]})
        tip = self._primitive(f"SK{tag}", {
            "type": "cone", "radius1": spec["radius"], "radius2": 0,
            "height": spec["cone_height"],
            "position": [0, 0, spec["cylinder_height"]]})
        result = self._run("CAD.BOOLEAN.FUSE", base=shaft, tool=tip, name=f"SP{tag}")
        if not result.succeeded:
            raise RuntimeError(f"CAD.BOOLEAN.FUSE {tag}: {result.message}")
        return result.created[0].identifier

    _BUILDERS = {
        "box_cut": "_box_cut",
        "box_fillet_vertical": "_box_fillet_vertical",
        "plate_bores": "_plate_bores",
        "cyl_cone_fuse": "_cyl_cone_fuse",
        "open_shell_box": "_open_shell_box",
    }

    def build(self, fixture):
        """Build (or return the cached) object identifier for a fixture block.

        Fixtures are cached by id: the corpus reuses one fixture across many
        cases, and rebuilding a filleted block per case would turn a fast check
        into a slow one for no extra evidence -- every case here is read-only,
        so a shared instance cannot be contaminated by an earlier case.
        """
        fixture_id = str(fixture["id"])
        if fixture_id in self._cache:
            return self._cache[fixture_id]

        builder = str(fixture["builder"])
        tag = str(abs(hash(fixture_id)) % 100000)
        if builder == "primitive":
            ident = self._primitive(f"PR{tag}", fixture["params"])
        else:
            method = self._BUILDERS.get(builder)
            if method is None:  # pragma: no cover - a case would have to invent one
                raise ValueError(f"unhandled fixture builder {builder!r}")
            ident = getattr(self, method)(tag, fixture)

        self._cache[fixture_id] = ident
        return ident

    # -- helpers

    def _vertical_edges(self, ident):
        """1-based indices of edges parallel to Z, found geometrically."""
        shape = self._doc.getObject(ident).Shape
        out = []
        for i, edge in enumerate(shape.Edges, start=1):
            vs = edge.Vertexes
            if len(vs) != 2:
                continue
            a, b = vs
            if (abs(a.X - b.X) < 1e-7 and abs(a.Y - b.Y) < 1e-7
                    and abs(a.Z - b.Z) > 1e-7):
                out.append(i)
        return out

    def object(self, ident):
        """The document object a fixture identifier names.

        Needed by any check that asks what the *extraction* read rather than
        what a predicate selected: `all_face_info` takes the owner to fill in
        §12.8's parent body and component, and only the document has it.
        """
        return self._doc.getObject(ident)

    def faces(self, ident):
        from foamcad.direct.handlers import all_face_info  # noqa: PLC0415
        obj = self._doc.getObject(ident)
        return all_face_info(obj.Shape, obj)


# ----------------------------------------------------------------- selectors


def _close(a, b, tol_rel=_TOL_REL, tol_abs=_TOL_ABS):
    if a is None or b is None:
        return False
    return abs(a - b) <= max(tol_abs, tol_rel * abs(b))


def _matches(face, selector):
    """Does one face satisfy every clause of a geometric selector?"""
    want_type = selector.get("surface_type")
    if want_type is not None and face.surface_type != want_type:
        return False

    want_normal = selector.get("normal")
    if want_normal is not None:
        if face.normal is None:
            return False
        dot = sum(a * b for a, b in zip(face.normal, want_normal))
        norm = math.sqrt(sum(c * c for c in want_normal))
        if norm == 0 or abs(dot / norm - 1.0) > 1e-6:
            return False

    want_area = selector.get("area")
    if want_area is not None and not _close(face.area, float(want_area)):
        return False

    want_radius = selector.get("radius")
    if want_radius is not None and not _close(face.radius, float(want_radius)):
        return False

    want_offset = selector.get("plane_offset")
    if want_offset is not None and not _close(face.plane_offset, float(want_offset)):
        return False

    below = selector.get("centroid_below")
    if below is not None:
        for value, limit in zip(face.centroid, below):
            if limit is not None and value >= float(limit):
                return False

    above = selector.get("centroid_above")
    if above is not None:
        for value, limit in zip(face.centroid, above):
            if limit is not None and value <= float(limit):
                return False

    return True


def resolve_faces(faces, selector):
    """Every face satisfying *selector*, in stable index order."""
    return [f for f in faces if _matches(f, selector)]


def resolve_one(faces, selector):
    """The single face satisfying *selector*, or None if it is not unique.

    Returning None rather than the first match is deliberate: a selector the
    case declared unique that in fact matches two faces means the case's
    arithmetic misdescribes the fixture, and certifying against either match
    would hide that.
    """
    found = resolve_faces(faces, selector)
    return found[0] if len(found) == 1 else None
