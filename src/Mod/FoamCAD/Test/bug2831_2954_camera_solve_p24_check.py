# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-F, BUG-2831 and BUG-2954: CAD.CAMERA.SOLVE over MCP.

BUG-2831 (PLAN-023 M2-012): the free-fov solve of exact data (7 box corners, box 100x60x40, eye (250,-300,150),
fov 40, 800x600) failed "no valid focal length; the points are nearly coplanar"; with fov=40 it solved. The fit
had landed on the mirror camera with a negative focal length.
BUG-2954 (PLAN-023A A-L4-001): six made-up picks on a 100x100 image committed a camera 5e8 mm away with a 7e-6 deg
field of view and no warning.
Pass: the exact data solves without fov to fov 40 and the true eye, and is stored; the degenerate picks are refused
with a reason naming the field of view and store nothing; the A4 well-posed case still solves exactly.
Run: python Distribution/run_checks.py --filter bug2831_2954_camera_solve_p24_check --no-units --no-native
"""
import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("bug2831_2954_camera_solve_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-2831-")) / "bug2831_2954"
S = J.step

AUDIT_PTS = [[0, 0, 0], [100, 0, 0], [100, 60, 0], [0, 60, 0], [0, 0, 40], [100, 0, 40], [100, 60, 40]]
AUDIT_PIX = [[283.86, 337.587], [461.498, 380.047], [516.278, 337.961], [351.5, 304.435], [280.161, 260.876],
             [463.73, 294.172], [519.986, 261.169]]
SYN_PTS = [[0, 0, 0], [40, 0, 0], [40, 40, 0], [0, 40, 0], [0, 0, 40], [40, 0, 40]]
SYN_PIX = [[10, 90], [60, 85], [65, 40], [12, 45], [10, 60], [62, 55]]


def a4_wellposed():
    E, T, W, H, fov = (150.0, -120.0, 100.0), (20.0, 20.0, 20.0), 800, 600, 40.0
    sub = lambda a, b: [a[i] - b[i] for i in range(3)]  # noqa: E731
    dot = lambda a, b: sum(a[i] * b[i] for i in range(3))  # noqa: E731
    cross = lambda a, b: [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]  # noqa
    norm = lambda a: [x / math.sqrt(dot(a, a)) for x in a]  # noqa: E731
    f = norm(sub(T, E))
    rt = norm(cross(f, [0, 0, 1]))
    up = cross(rt, f)
    fp = (H / 2) / math.tan(math.radians(fov) / 2)
    pts = [[0, 0, 0], [40, 0, 0], [40, 40, 0], [0, 40, 0], [0, 0, 40], [40, 0, 40], [40, 40, 40], [0, 40, 40]]
    pix = []
    for p in pts:
        v = sub(p, E)
        z = dot(v, f)
        pix.append([W / 2 + fp * dot(v, rt) / z, H / 2 - fp * dot(v, up) / z])
    return pts, pix, E


A4_PTS, A4_PIX, A4_EYE = a4_wellposed()
CASES = [
    ("audit_free_fov", dict(name="Free", points=AUDIT_PTS, pixels=AUDIT_PIX, width=800, height=600), (250, -300, 150)),
    ("audit_fov40", dict(name="Known", points=AUDIT_PTS, pixels=AUDIT_PIX, width=800, height=600, fov=40),
     (250, -300, 150)),
    ("a4_wellposed", dict(name="Good", points=A4_PTS, pixels=A4_PIX, width=800, height=600), A4_EYE),
    ("a4_six_synthetic", dict(name="Solve2", points=SYN_PTS, pixels=SYN_PIX, width=100, height=100), None),
]

results = {}
c = J.Client(OUT / "session", checkpoints=False, reply_timeout=180)
try:
    for case, params, eye in CASES:
        result, error = J.run_recipe(c, case, [S("CAD.CAMERA.SOLVE", "S", **params)])
        ok = bool(isinstance(result, dict) and result.get("ok") and not error)
        payload = J.artifact(result, "camera") if ok else None
        camera = (payload or {}).get("camera") or {}
        message = str(((result or {}).get("error") or {}).get("message", ""))
        stored, _ = c.tool("document_inspect")
        results[case] = {"ok": ok, "camera": camera, "rms": (payload or {}).get("rms_px"), "message": message}
        if eye is not None:
            lane.check(ok, f"{case}: CAD.CAMERA.SOLVE commits", message[:300])
            got = camera.get("eye") or [math.nan] * 3
            lane.check(all(abs(float(a) - b) < 0.5 for a, b in zip(got, eye)),
                       f"{case}: solved eye is the true eye {eye}", got)
            lane.check(abs(float(camera.get("fov", math.nan)) - 40.0) < 0.01, f"{case}: solved fov is 40 deg",
                       camera.get("fov"))
            lane.check((payload or {}).get("rms_px", 1e9) < 0.01, f"{case}: rms below 0.01 px",
                       (payload or {}).get("rms_px"))
        else:
            lane.check(not ok and "field of view" in message and "could not be used" not in message,
                       f"{case}: degenerate picks refused with a reason", message[:300] or json.dumps(camera))
    listed, _ = J.run_recipe(c, "list", [S("CAD.CAMERA.GET", "G")])
    names = json.dumps(listed, default=str)
    results["stored"] = names[:2000]
    lane.check('"Solve2"' not in names and "Free" in names, "the refused camera is not stored; the solved ones are")
finally:
    c.close()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
