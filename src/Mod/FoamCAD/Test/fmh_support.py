# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared set-up for the FoamMesh hand-off lane A tests (Test/test_fmh_*.py). Plain CPython.

Until the lead merges `facade/param_spec_fmh_a.py` into `param_spec.py` and its CAPABILITY_ROWS into the
capability matrix, `facade()` merges both here (only what is missing), so the tests run on the lane branch
and keep passing after the merge.
"""

from __future__ import annotations

import contextlib
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.capability.registry import default_matrix_path  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade import dispatch, params  # noqa: E402
from foamcad.facade.param_spec_fmh_a import CAPABILITY_ROWS, SPEC_FMH_A  # noqa: E402
from foamcad.naming import register_all  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.ids import SemanticId  # noqa: E402
from foamcad.semantic.region import GeometricSignature, SurfaceType  # noqa: E402

_REGISTRY = None


def _merge_spec() -> None:
    for op, keys in SPEC_FMH_A.items():
        spec = params.SPEC.setdefault(op, {})
        for key, value in keys.items():
            spec.setdefault(key, value)
        params.DECLARED[op] = frozenset(spec)


def registry() -> CapabilityRegistry:
    global _REGISTRY  # noqa: PLW0603
    if _REGISTRY is None:
        base = CapabilityRegistry.from_csv()
        missing = [row for row in CAPABILITY_ROWS.splitlines() if row and row.split(",")[0] not in base._by_id]
        if missing:
            text = default_matrix_path().read_text(encoding="utf-8").rstrip("\n") + "\n" + "\n".join(missing) + "\n"
            path = Path(tempfile.mkdtemp(prefix="fmh_a_")) / "matrix.csv"
            path.write_text(text, encoding="utf-8")
            base = CapabilityRegistry.from_csv(path)
        _REGISTRY = base
    return _REGISTRY


def sig(area, centroid, normal=None, kind=SurfaceType.PLANE, radius=None, body=""):
    return GeometricSignature(surface_type=kind, area=float(area), centroid=tuple(float(c) for c in centroid),
                              normal=tuple(float(n) for n in normal) if normal is not None else None,
                              radius=radius, parent_body=body)


@contextlib.contextmanager
def faces(signatures: dict):
    """Serve `signatures` ({"Obj.FaceN": GeometricSignature}) as the document's faces."""
    saved = dispatch.document_signatures
    dispatch.document_signatures = lambda document: dict(signatures)
    try:
        yield
    finally:
        dispatch.document_signatures = saved


class Harness:
    """A Facade with the naming handlers, and a command runner."""

    def __init__(self):
        _merge_spec()
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=registry(),
                             journal=OperationJournal())
        register_all(self.facade)
        self._keys = 0

    def run(self, command_id, **kwargs):
        self._keys += 1
        return self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                           expected_revision=self.graph.head,
                                           idempotency_key=f"fmh-{self._keys}", params=kwargs))

    def ok(self, command_id, **kwargs):
        result = self.run(command_id, **kwargs)
        assert result.succeeded, f"{command_id}: {result.message}"
        return result

    def payload(self, result, kind):
        return next(a.payload for a in result.artifacts if a.kind == kind)

    def create(self, op, name, **kwargs):
        result = self.ok(op, name=name, **kwargs)
        return self.regions.get_region(result.semantic_impacts[0].sem_id)

    def region(self, sem_id):
        return self.regions.get_region(dispatch.SemanticId.parse(str(sem_id))) if not hasattr(sem_id, "kind") \
            else self.regions.get_region(sem_id)
