# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2741 (High): plain File > Export to STL/OBJ/PLY/3MF/glTF writes the file.

Baseline fault (PLAN-023 L1-013): File > Export to .stl fails: "parameter 'deviation_mm' is a bare number (0.1)...
must be a Quantity"; no file written; STEP and BREP work. Cause inferred by the lane: Gui/commands_export.py:167-168.
Acceptance (PLAN-024 wave 1, lane 1-G): plain Export to STL/OBJ/PLY/3MF/GLTF works.

This builds the parameters with the GUI's own functions in the order ``Export.Activated`` calls them for a Save in
the file dialog (no Options dock, fresh tool memory): ``option_fields`` -> ``quick_values`` -> ``export_params``, and
runs the resulting facade command on a 10 mm box. The live File menu route needs the native file dialog, which agents
cannot drive (PLAN-024 rule 13); ``commands_export.inject_path`` is the hook a live check would use.
Run: python Distribution/run_checks.py --filter bug2741_plain_export_p24_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, finish  # noqa: E402
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
from Gui import commands_export as CE  # noqa: E402  (imports headless: the functions used are pure)

folder = Path(tempfile.mkdtemp(prefix="p24_2741_"))
for op, ext in (("DOC.EXPORT.STL", ".stl"), ("DOC.EXPORT.OBJ", ".obj"), ("DOC.EXPORT.PLY", ".ply"),
                ("DOC.EXPORT.3MF", ".3mf"), ("DOC.EXPORT.GLTF", ".gltf"), ("DOC.EXPORT.STEP", ".step")):
    env = Env("P24Exp2741" + ext[1:])
    register_publish(env.facade)
    env.box("Box", 10, 10, 10)
    path = folder / ("box" + ext)
    looked_up, path_str = CE.operation_for(str(path))
    fields = CE.option_fields(op, has_selection=False, exists=False, deviation=0.1)
    values = CE.quick_values(fields, None)
    params = CE.export_params(op, values, [])
    r = env.run(op, quiet=True, path=path_str, **params)
    written = os.path.exists(path_str) and os.path.getsize(path_str) > 0
    print(f"    {op}: params={params} -> {'committed' if r.succeeded else str(r.message)[:220]}; file={written}")
    check(looked_up == op, f"{ext} maps to {op} in the Export file dialog (got {looked_up})")
    check(r.succeeded and written, f"plain Export to {ext} writes the file")
# Lane 1-G: the facade route (what MCP sends) takes deviation_mm as a plain number in mm or a Quantity, on every
# format; a non-positive value is refused with a reason.
from foamcad.facade import Quantity  # noqa: E402

for op, ext in (("DOC.EXPORT.STL", ".stl"), ("DOC.EXPORT.OBJ", ".obj"), ("DOC.EXPORT.PLY", ".ply"),
                ("DOC.EXPORT.3MF", ".3mf"), ("DOC.EXPORT.GLTF", ".gltf"), ("DOC.EXPORT.STEP", ".step")):
    for tag, value in (("bare", 0.1), ("int", 1), ("qty", Quantity(0.01, "cm"))):
        env = Env("P24Dev2741" + ext[1:] + tag)
        register_publish(env.facade)
        env.box("Box", 10, 10, 10)
        path = str(folder / f"dev_{tag}{ext}")
        r = env.run(op, quiet=True, path=path, overwrite=True, deviation_mm=value)
        written = os.path.exists(path) and os.path.getsize(path) > 0
        print(f"    {op} deviation_mm={value!r} -> {'committed' if r.succeeded else str(r.message)[:200]}; file={written}")
        check(r.succeeded and written, f"{op} takes deviation_mm={value!r} and writes the file")
    env = Env("P24Dev2741" + ext[1:] + "zero")
    register_publish(env.facade)
    env.box("Box", 10, 10, 10)
    r = env.run(op, quiet=True, path=str(folder / f"dev_zero{ext}"), overwrite=True, deviation_mm=0.0)
    check(not r.succeeded and "positive" in str(r.message), f"{op} refuses deviation_mm=0.0 with a reason ({str(r.message)[:120]})")
finish("bug2741_plain_export_p24_check")
