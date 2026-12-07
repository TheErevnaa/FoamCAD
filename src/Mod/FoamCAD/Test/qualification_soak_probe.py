# SPDX-License-Identifier: LGPL-2.1-or-later
"""Small deterministic real-kernel journey for release soak repetition."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

import FoamApp
import Part

from foamcad import __version__ as FOAMCAD_VERSION
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Actor, Command, Facade, Quantity, Source
from foamcad.cad.handlers import register_all
from foamcad.revision import OperationJournal, RevisionGraph, SoftwareStamp
from foamcad.semantic import RegionTable


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    workspace = Path(os.environ["FOAMCAD_SOAK_WORKSPACE"]).resolve()
    document = FoamApp.newDocument("QualificationSoak")
    graph = RevisionGraph(
        root_actor="agent",
        software=SoftwareStamp(
            foamcad=FOAMCAD_VERSION,
            core=".".join(FoamApp.Version()[0:3]),
            occt="bundled",
        ),
    )
    facade = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=document,
    )
    register_all(facade)
    result = facade.execute(Command(
        command_id="CAD.PRIMITIVE.CREATE",
        actor=Actor.AGENT,
        source=Source.API,
        expected_revision=graph.head,
        idempotency_key="qualification-soak-box",
        params={
            "kind": "box",
            "name": "SoakBox",
            "length": Quantity(10.0, "mm"),
            "width": Quantity(20.0, "mm"),
            "height": Quantity(30.0, "mm"),
        },
    ))
    if result.status.value != "COMMITTED":
        print("[FAIL] governed primitive did not commit", result.status.value)
        return 1
    box = document.getObject("SoakBox")
    if box is None or not box.Shape.isValid() or abs(box.Shape.Volume - 6000.0) > 1e-9:
        print("[FAIL] kernel geometry is invalid")
        return 1
    brep = workspace / "result.brep"
    box.Shape.exportBrep(str(brep))
    summary = {
        "format": "foamcad.qualification-soak-result",
        "version": 1,
        "operation": "CAD.PRIMITIVE.CREATE",
        "shape_valid": box.Shape.isValid(),
        "solid_count": len(box.Shape.Solids),
        "volume_mm3": box.Shape.Volume,
        "area_mm2": box.Shape.Area,
        "bbox_mm": [
            box.Shape.BoundBox.XLength,
            box.Shape.BoundBox.YLength,
            box.Shape.BoundBox.ZLength,
        ],
        "brep_sha256": _hash(brep),
    }
    (workspace / "result.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", "utf-8"
    )
    FoamApp.closeDocument(document.Name)
    print("[PASS] qualification soak deterministic geometry", summary["brep_sha256"])
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None:
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
