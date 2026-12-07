# SPDX-License-Identifier: LGPL-2.1-or-later
"""DOC.EXPORT after PREP.SHARE_TOPOLOGY: the bodies, with their names (ISSUE-25).

Drives the facade, headless, on two touching boxes (Fluid, Solid) with an
"inlet" on Fluid's -X face and an "outlet" on Solid's +X face, joined by
PREP.SHARE_TOPOLOGY:

  * a default export writes the two bodies, not the hidden SharedTopology
    compound, in STEP, IGES, glTF (.glb and .gltf) and BREP;
  * each file is read back and the names found where they belong: STEP
    product and face names; IGES 406 name properties on the bodies and on the
    right faces (the plane each named face lies on); glTF node names and
    primitive ``extras.name`` on the primitive whose vertices lie on that face;
  * a .gltf ends with its buffer as <stem>.bin, referenced by that name, and
    no staging file left behind;
  * BREP keeps the shared face one face (11 faces for the two boxes, not 12).

Run:  python Distribution/run_checks.py --filter export_names
"""

from __future__ import annotations

import json
import os
import re
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def session():
    doc = FoamApp.newDocument("exportnames")
    graph = RevisionGraph(root_actor="user")
    f = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    for register in (register_cad, register_prep, register_cfd, register_naming, register_publish):
        register(f)

    def run(command_id, **params):
        _n[0] += 1
        return f.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                mode=ExecutionMode.EXECUTE,
                idempotency_key=f"exportnames-{_n[0]}",
                params=params,
            )
        )

    return doc, run


def add(doc, name, label, shape) -> str:
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    obj.Label = label
    doc.recompute()
    return obj.Name


def face(doc, name, normal) -> str:
    shape = doc.getObject(name).Shape
    return next(f"{name}.Face{i}" for i, f in enumerate(shape.Faces, 1)
                if (f.normalAt(0.5, 0.5) - V(*normal)).Length < 1e-6)


def iges_entities(path) -> dict:
    """{DE pointer: parameter list} from the P section (data in columns 1-64,
    the owning DE pointer in 65-72, "P" in 73)."""
    text: dict[int, str] = {}
    with open(path, encoding="latin-1") as handle:
        for line in handle:
            if line[72:73] == "P":
                de = int(line[64:72])
                text[de] = text.get(de, "") + line[:64]
    return {de: t.split(";")[0].replace(" ", "").split(",") for de, t in text.items()}


def iges_named_planes(path) -> tuple[set, dict]:
    """(names on non-face entities, {face name: x of the YZ plane it lies on}).

    A 406 name (``406,1,<n>H<name>``) hangs off an entity through the
    entity's trailing property pointers (``...,1,<DE of the 406>``). For a
    trimmed face (144) the first parameter is its surface; a plane (108) is
    ``A,B,C,D`` with ``Ax+By+Cz=D``.
    """
    entities = iges_entities(path)
    names = {}
    for de, params in entities.items():
        if params[0] == "406" and params[1] == "1":
            raw = ",".join(params[2:])  # "<n>H<name>", the name may hold commas
            m = re.match(r"(\d+)H", raw)
            names[de] = raw[m.end():m.end() + int(m.group(1))]
    bodies, planes = set(), {}
    for de, params in entities.items():
        if params[0] == "406" or len(params) < 3 or params[-2] != "1":
            continue
        name = names.get(int(params[-1]) if params[-1].isdigit() else -1)
        if name is None:
            continue
        surface = entities.get(int(params[1])) if params[0] == "144" else None
        if surface and surface[0] == "108":
            a, b, c, d = (float(x.replace("D", "E")) for x in surface[1:5])
            if abs(abs(a) - 1.0) < 1e-9 and abs(b) < 1e-9 and abs(c) < 1e-9:
                planes[name] = d / a
            else:
                planes[name] = None
        else:
            bodies.add(name)
    return bodies, planes


def glb_json(path):
    data = Path(path).read_bytes()
    size = struct.unpack("<I", data[12:16])[0]
    body = data[20 + size:]
    return json.loads(data[20:20 + size]), body[8:8 + struct.unpack("<I", body[:4])[0]]


def gltf_xs(gltf, binary, accessor) -> list[float]:
    acc = gltf["accessors"][accessor]
    view = gltf["bufferViews"][acc["bufferView"]]
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = view.get("byteStride", 12)
    return [struct.unpack_from("<f", binary, start + k * stride)[0] for k in range(acc["count"])]


def main() -> int:
    print("\nDOC.EXPORT after PREP.SHARE_TOPOLOGY")
    doc, run = session()
    a = add(doc, "A", "Fluid", Part.makeBox(10, 10, 10))
    b = add(doc, "B", "Solid", Part.makeBox(10, 10, 10, V(10, 0, 0)))
    run("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=[face(doc, a, (-1, 0, 0))])
    run("SEM.SURFACE.CREATE", name="outlet", role="outlet", members=[face(doc, b, (1, 0, 0))])
    r = run("PREP.SHARE_TOPOLOGY", bodies=[a, b])
    check("PREP.SHARE_TOPOLOGY commits", r.succeeded, r.message[:200])

    out = tempfile.mkdtemp(prefix="foamcad-export-names-")
    receipts = {}
    for command_id, ext in (("DOC.EXPORT.STEP", "step"), ("DOC.EXPORT.IGES", "igs"),
                            ("DOC.EXPORT.GLTF", "glb"), ("DOC.EXPORT.GLTF", "gltf"),
                            ("DOC.EXPORT.BREP", "brep")):
        path = os.path.join(out, "m." + ext)
        r = run(command_id, path=path)
        check(f"{ext}: exports", r.succeeded, r.message[:200])
        receipt = json.loads(Path(path + ".json").read_text("utf-8")) if r.succeeded else {}
        receipts[ext] = receipt
        check(f"{ext}: the bodies are written, not the SharedTopology compound",
              receipt.get("objects") == [a, b], str(receipt.get("objects")))
        if ext != "brep":
            check(f"{ext}: names read back from the file", receipt.get("names_verified") is True)

    step = Path(out, "m.step").read_text("latin-1") if receipts["step"] else ""
    check("step: body and face names in the file",
          all(f"'{n}'" in step for n in ("Fluid", "Solid"))
          and all(f"FACE('{n}'" in step for n in ("inlet", "outlet")))

    if receipts["igs"]:
        bodies, planes = iges_named_planes(os.path.join(out, "m.igs"))
        check("igs: body names", {"Fluid", "Solid"} <= bodies, str(sorted(bodies)))
        check("igs: 'inlet' names the face on x = 0", planes.get("inlet") == 0.0, str(planes))
        check("igs: 'outlet' names the face on x = 20", planes.get("outlet") == 20.0, str(planes))

    if receipts["glb"]:
        gltf, binary = glb_json(os.path.join(out, "m.glb"))
        check("glb: nodes named after the bodies",
              {"Fluid", "Solid"} <= {n.get("name") for n in gltf.get("nodes", [])})
        prims = {p.get("extras", {}).get("name"): p
                 for m in gltf.get("meshes", []) for p in m["primitives"]}
        every = [x for p in prims.values() for x in gltf_xs(gltf, binary, p["attributes"]["POSITION"])]
        for name, want in (("inlet", min(every, default=0.0)), ("outlet", max(every, default=0.0))):
            xs = gltf_xs(gltf, binary, prims[name]["attributes"]["POSITION"]) if name in prims else []
            check(f"glb: {name!r} primitive lies on the model's {'-X' if name == 'inlet' else '+X'} end",
                  bool(xs) and all(abs(x - want) < 1e-6 for x in xs), f"{len(xs)} vertices")

    if receipts["gltf"]:
        gltf = json.loads(Path(out, "m.gltf").read_text("utf-8"))
        uris = [b.get("uri") for b in gltf.get("buffers", [])]
        left = sorted(n for n in os.listdir(out) if "pending" in n)
        check("gltf: the buffer is m.bin and the file points at it",
              uris == ["m.bin"] and os.path.isfile(os.path.join(out, "m.bin")), str(uris))
        check("gltf: no staging file left", not left, str(left))

    if receipts["brep"]:
        shape = Part.read(os.path.join(out, "m.brep"))
        check("brep: two solids sharing one face (11 faces)",
              len(shape.Solids) == 2 and len(shape.Faces) == 11,
              f"{len(shape.Solids)} solids, {len(shape.Faces)} faces")

    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
