# SPDX-License-Identifier: LGPL-2.1-or-later
"""RG6 evidence collection: performance measurements, no verdict.

RG6's question (artifact 6 §8): what loading and simplification strategy
meets performance targets? Its pass criteria require the §20.7 model classes
to be DEFINED AND MEASURED, thresholds established from evidence and then
frozen, and the O(n²) signature-matching risk measured rather than assumed
away.

**This file measures first, enforces second.** §20.7 freezes thresholds FROM
measurements, so measurements had to exist before any decision. Before the
freeze this ran in pure measurement mode -- a [FAIL] meant the harness broke,
never that a model was slow -- and its numbers in corpus/perf/evidence/ are
what RG6's owners froze from (see Plan/decisions/ADR-RG6-001.md).

Now that Resources/performance-thresholds.json carries `frozen: true`, this
check ALSO enforces those ceilings: a measured dimension over its frozen class
ceiling is a real RG6 regression and reports a [FAIL]. If the file is missing
or still provisional, the check falls back to measurement-only mode.

What is measured, per class, chosen for the known hot paths:

  * build + recompute        -- baseline document cost
  * document_signatures      -- the per-command face walk (every semantically
                                active Facade command pays this today)
  * snapshot capture + diff  -- RG3 criterion 5's number: the Observer
                                fallback's cost on large models
  * one governed command     -- full Facade lifecycle including
                                reconciliation with named regions present
  * validation               -- the §12.16 gates at scale

Run:  foamcadcmd Test/rg6_benchmark_check.py
      FOAMCAD_RG6_CLASSES=small,medium,large,very_large to override; the
      default omits very_large (thousands of OCCT solids; run it deliberately,
      not incidentally). What was not run is reported, never implied.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import evidence_dir  # noqa: E402
from _native import reference_seconds, timing_verdict  # noqa: E402  BUG-2390

# Source-owned corpus, discovered by anchor (corpus/ + src/ at the repo root)
# rather than a fixed parents[n] depth. Fallback keeps _CORPUS a Path.
_CORPUS = evidence_dir("perf") or (_HERE / "corpus" / "perf")
sys.path.insert(0, str(_CORPUS / "authoring"))

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.dispatch import document_signatures  # noqa: E402
# document_signatures imports these lazily; imported here, the [small] class's walk (signatures_walk_s) does not
# also price their one-time import (~0.1 s at load 1.2x, more than the walk itself)
import foamcad.direct.handlers  # noqa: E402,F401
import foamcad.semantic.identity  # noqa: E402,F401
import foamcad.semantic.region  # noqa: E402,F401
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.observer.observer import (  # noqa: E402
    DocumentSnapshot,
    ObjectSnapshot,
    diff,
)
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.validate import validate_publication  # noqa: E402

from generate import CLASSES, build  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def _timed(fn):
    start = time.perf_counter()
    value = fn()
    return value, round(time.perf_counter() - start, 6)


def capture_snapshot(doc) -> DocumentSnapshot:
    """The Observer fallback's capture, against a real document.

    This helper IS part of what RG3 criterion 5 prices: the shipped strategy
    hashes shape bytes per object, and the honest cost of that on a large
    model is exactly what this measures. BREP serialisation is the strongest
    content hash available and therefore the upper bound; if RG6's numbers
    condemn it, a cheaper geometric-summary hash is the first candidate --
    a *decision* for the gate's owners, recorded here as context only.
    """
    snapshot = DocumentSnapshot()
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        payload = b""
        if shape is not None and not shape.isNull():
            payload = shape.exportBrepToString().encode("utf-8")
        placement = getattr(obj, "Placement", None)
        snapshot.add(
            ObjectSnapshot.of(
                obj.Name,
                obj.TypeId,
                shape_bytes=payload,
                placement=(
                    tuple(placement.Base) + tuple(placement.Rotation.Q)
                    if placement is not None
                    else ()
                ),
            )
        )
    return snapshot


def measure_class(class_name: str) -> dict:
    doc = FoamApp.newDocument(f"rg6_{class_name}")
    record: dict = {"class": class_name, "parts": CLASSES[class_name]}

    _, record["build_s"] = _timed(lambda: build(doc, class_name))
    _, record["recompute_s"] = _timed(doc.recompute)

    signatures, record["document_signatures_s"] = _timed(
        lambda: document_signatures(doc)
    )
    record["faces"] = len(signatures or {})

    before, record["snapshot_capture_s"] = _timed(lambda: capture_snapshot(doc))
    # A realistic native edit: move one part, then pay the fallback's price.
    doc.Objects[0].Placement.Base = FoamApp.Vector(1.0, 0.0, 0.0)
    doc.recompute()
    after, second_capture = _timed(lambda: capture_snapshot(doc))
    changes, record["snapshot_diff_s"] = _timed(lambda: diff(before, after))
    record["snapshot_recapture_s"] = second_capture
    record["changes_detected"] = len(changes)

    # A governed command with named regions present: the full lifecycle,
    # reconciliation included, which is what a user actually pays per click.
    regions = RegionTable()
    facade = Facade(
        graph=(graph := RevisionGraph(root_actor="user")),
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_naming(facade)

    def run(command_id, key, **params):
        return facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key=f"rg6-{class_name}-{key}",
                params=params,
            )
        )

    # Name a slice of the model (every 10th part's first face), so the
    # reconciler has real work: congruent members against a wide candidate
    # field is precisely the O(n x candidates) risk criterion 4 names.
    members = [
        f"{obj.Name}.Face1" for obj in doc.Objects[:: max(1, len(doc.Objects) // 10)]
    ]
    result, record["name_command_s"] = _timed(
        lambda: run("SEM.SURFACE.CREATE", "create", name="Sampled walls",
                    role="wall", members=members)
    )
    record["named_members"] = len(members)

    result, record["reconciling_command_s"] = _timed(
        lambda: run(
            "SEM.SURFACE.ADD_MEMBER", "readd", region=next(
                str(r.sem_id) for r in regions.regions.values()
            ), members=members[:1],
        )
    )
    record["reconcile_status"] = result.status.value

    _, record["validation_s"] = _timed(
        lambda: validate_publication(regions, graph.head, require_fluid_volume=False)
    )

    # Import/open/save latency and a persistence-size proxy for memory. The
    # .FCStd is the model's on-disk footprint; its load time is what a user
    # waits for on open. (True process RSS needs psutil; the file size is the
    # portable, deterministic proxy §20.7 can freeze a limit against.)
    import tempfile as _tf  # noqa: PLC0415

    fcstd = Path(_tf.mkdtemp(prefix="rg6save_")) / f"{class_name}.FCStd"
    _, record["save_s"] = _timed(lambda: doc.saveAs(str(fcstd)))
    record["fcstd_bytes"] = fcstd.stat().st_size
    doc_name = doc.Name
    FoamApp.closeDocument(doc_name)
    reopened, record["open_s"] = _timed(lambda: FoamApp.openDocument(str(fcstd)))
    FoamApp.closeDocument(reopened.Name)
    return record


def load_thresholds() -> "dict | None":
    """The frozen §20.7 ceilings, if RG6 has been frozen. Returns None when
    the file is absent or still provisional (frozen != true), which keeps this
    check in pure measurement mode."""
    path = _HERE / "Resources" / "performance-thresholds.json"
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return None
    return data if data.get("frozen") is True else None


# measured record key -> frozen ceiling key. name_command and reconciling are
# both full governed round-trips; each must sit under the governed ceiling.
_CEILING_MAP = (
    ("document_signatures_s", "signatures_walk_s"),
    ("name_command_s", "governed_command_s"),
    ("reconciling_command_s", "governed_command_s"),
    ("snapshot_capture_s", "snapshot_capture_s"),
    ("save_s", "save_s"),
    ("open_s", "open_s"),
    ("fcstd_bytes", "fcstd_bytes"),
)


def enforce(record: dict, thresholds: dict, load: float = 1.0) -> None:
    """Assert each measured dimension is within its frozen class ceiling.
    A breach is a real RG6 regression, reported through check() as a [FAIL].

    BUG-2390: the ceilings were frozen on a quiet machine. A time is judged against its ceiling times the load
    the same run measured on a reference workload (Test/_native.timing_verdict): other processes slow both and
    are divided out, a slower product slows only the measurement and still fails. Sizes are not times."""
    cls = thresholds.get("classes", {}).get(record["class"])
    if cls is None:
        return
    for measured_key, ceil_key in _CEILING_MAP:
        ceil = cls.get(ceil_key)
        if ceil is None or measured_key not in record:
            continue
        val = record[measured_key]
        if ceil_key == "fcstd_bytes":
            check(val <= ceil, f"[{record['class']}] {measured_key}={val:.4g} within {ceil} frozen ceiling ({ceil_key})")
            continue
        verdict = timing_verdict(val, ceil, load)
        check(
            verdict == "pass",
            f"[{record['class']}] {measured_key}={val:.4g}s within "
            f"{ceil}s frozen ceiling ({ceil_key}) at machine load {load:.2f}x"
            + (" -- INCONCLUSIVE: the machine is too loaded to judge" if verdict == "inconclusive" else ""),
        )


def main() -> int:
    thresholds = load_thresholds()
    mode = "ENFORCING frozen §20.7 ceilings" if thresholds else "measurements only -- no thresholds"
    print("=" * 72)
    print(f"RG6 benchmark ({mode})")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    requested = os.environ.get("FOAMCAD_RG6_CLASSES", "small,medium,large")
    class_names = [c.strip() for c in requested.split(",") if c.strip()]
    unknown = [c for c in class_names if c not in CLASSES]
    if not check(not unknown, f"requested classes are defined ({class_names})"):
        return 1

    skipped = sorted(set(CLASSES) - set(class_names))
    if skipped:
        print(f"{INFO} NOT measured this run: {skipped} -- set FOAMCAD_RG6_CLASSES")
        print(f"{INFO} to include them. Unmeasured is unmeasured, not fine.")

    calibration = (thresholds or {}).get("calibration", {}).get("reference_s")
    if thresholds and not calibration:
        print(f"{INFO} no calibration.reference_s in the thresholds: ceilings judged as frozen (no load guard)")
    records = []
    for class_name in class_names:
        print(f"\n[{class_name}] {CLASSES[class_name]} parts")
        before = reference_seconds() if calibration else None
        record = measure_class(class_name)
        if calibration:  # BUG-2390: the load on this machine around this class's measurements
            record["reference_s"] = round((before + reference_seconds()) / 2, 4)
            record["load"] = round(max(1.0, record["reference_s"] / calibration), 3)
            print(f"{INFO} {'machine load':>26}: {record['load']:>10.2f} x "
                  f"(reference {record['reference_s']:.4f} s, quiet {calibration} s)")
        records.append(record)
        for key in (
            "build_s", "recompute_s", "document_signatures_s",
            "snapshot_capture_s", "snapshot_diff_s", "name_command_s",
            "reconciling_command_s", "validation_s", "save_s", "open_s",
        ):
            print(f"{INFO} {key:>26}: {record[key]:>10.4f} s")
        print(f"{INFO} {'faces':>26}: {record['faces']:>10}")
        print(f"{INFO} {'fcstd_bytes':>26}: {record['fcstd_bytes']:>10}")
        check(
            record["changes_detected"] >= 1,
            "the moved part was detected by the snapshot diff",
        )
        if thresholds:
            enforce(record, thresholds, record.get("load", 1.0))

    evidence_dir = _CORPUS / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "gate": "RG6",
        "purpose": (
            "evidence for the RG6 decision; also RG3 criterion 5 "
            "(snapshot cost). No thresholds are asserted here."
        ),
        "runtime": {
            "exe": FoamApp.ConfigGet("ExeName") or "FoamCAD",
            "core": ".".join(FoamApp.Version()[0:3]),
            "build_revision": FoamApp.ConfigGet("BuildRevision"),
        },
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "classes_defined": CLASSES,
        "classes_measured": class_names,
        "classes_skipped": skipped,
        "measurements": records,
    }
    out = evidence_dir / "measurements.json"
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    check(out.exists(), f"evidence written to {out}")

    print("\n" + "=" * 72)
    if _failures:
        label = "REGRESSION/HARNESS FAILURE(S)" if thresholds else "HARNESS FAILURE(S)"
        print(f"RG6 BENCHMARK: {len(_failures)} {label}")
        for failure in _failures:
            print(f"  - {failure}")
    elif thresholds:
        print("RG6 BENCHMARK: all measurements within the FROZEN §20.7 ceilings")
    else:
        print("RG6 BENCHMARK: MEASUREMENTS RECORDED (the gate stays OPEN)")
    print("=" * 72)
    if thresholds:
        print("\nThresholds were established from evidence and FROZEN (§20.7); this")
        print("run enforces them. See Resources/performance-thresholds.json and")
        print("Plan/decisions/ADR-RG6-001.md for the supported-size decision.")
    else:
        print("\nRG6 is a decision about strategy and thresholds, taken from these")
        print("numbers by its owners -- not by this harness. §20.7: thresholds are")
        print("established from evidence, THEN frozen.")
    return 1 if _failures else 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
