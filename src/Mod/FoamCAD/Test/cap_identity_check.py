# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD-backed evidence for topology-safe PREP.CAP_OPENING identity."""

from __future__ import annotations

import sys
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.prep import register_all  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


#: Bracketed because `Distribution/run_checks.py` tallies a run by counting
#: `[PASS]` and `[FAIL]` markers and cross-examines that tally against the
#: return code.  Unbracketed prose is invisible to it, and a check it counts as
#: zero assertions is a check that proved nothing.
_FAILURES: list[str] = []


def check(condition, message):
    if condition:
        print("  [PASS] %s" % message)
        return True
    print("  [FAIL] %s" % message)
    _FAILURES.append(message)
    return False


def command(facade, target, key):
    return Command(
        command_id="PREP.CAP_OPENING",
        actor=Actor.USER,
        source=Source.GUI,
        expected_revision=facade.head,
        idempotency_key=key,
        params={"target": target},
    )


def main():
    doc = FoamApp.newDocument("CapIdentityEvidence")
    try:
        # Reverse the source face order so the test does not inherit the box's
        # natural ordering.  The missing top has centroid (10, 15, 40).
        box = Part.makeBox(20, 30, 40)
        source = doc.addObject("Part::Feature", "OpenShell")
        source.Shape = Part.Shell(list(reversed(box.Faces[:5])))
        doc.recompute()

        facade = Facade(
            graph=RevisionGraph(),
            regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=doc,
        )
        register_all(facade)
        result = facade.execute(command(facade, source.Name, "cap-identity"))
        check(result.succeeded or result.needs_review, "cap operation applied")

        artifacts = [a for a in result.artifacts if a.kind == "opening_caps"]
        check(len(artifacts) == 1, "one opening_caps artifact returned")
        payload = artifacts[0].payload
        check(payload["complete"] is True, "all cap identities resolved")
        check(payload["expected_count"] == payload["resolved_count"] == 1,
              "one opening maps to one result face")

        cap = payload["caps"][0]
        check(cap["evidence"]["method"] == "unique_exact_coincident_area",
              "identity uses exact geometry, not appended face order")
        check(bool(cap["signature"]["content_hash"]),
              "artifact carries persisted signature evidence")

        capped = doc.getObject(payload["target"])
        index = int(cap["subelement"][4:])
        face = capped.Shape.Faces[index - 1]
        centre = face.CenterOfMass
        check(abs(centre.x - 10.0) < 1e-7 and abs(centre.y - 15.0) < 1e-7
              and abs(centre.z - 40.0) < 1e-7,
              "artifact reference resolves to the constructed top cap")
        check(abs(face.Area - 600.0) < 1e-7,
              "resolved cap has the opening's exact area")
        check(cap["member"].endswith(f"#{capped.Name}.{cap['subelement']}"),
              "member is revision-local address paired with stable evidence")

    finally:
        FoamApp.closeDocument(doc.Name)

    if _FAILURES:
        print("\nCAP IDENTITY CHECK: %d FAILED" % len(_FAILURES))
        for message in _FAILURES:
            print("  - %s" % message)
        return 1
    print("\nCAP IDENTITY CHECK: topology-safe opening-cap identity confirmed")
    return 0


# Run when launched directly, and under both runners that execute a check as a
# non-__main__ module: the release runner's runpy wrapper (run_checks.py's
# _SINGLE_EXECUTION_WRAPPER) and the GUI evidence driver's exec, which both set
# __name__ to the file's stem. Without the second clause the exit never fired
# and the check exited 0 while reporting failures.
#
# `__spec__` is the discriminator because only the import system sets it. A
# plain import -- a sibling check reusing a helper, or a unit test using this
# file as a fixture -- therefore does not run the check, while both runners,
# which exec the source with no spec, do. Keying on sys.argv[0] instead is
# wrong: the GUI driver leaves argv[0] pointing at the FoamCAD host, so the
# check would silently do nothing there.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
