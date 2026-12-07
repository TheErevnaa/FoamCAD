# SPDX-License-Identifier: LGPL-2.1-or-later
"""An exact, serialisable camera: eye, target, up, projection, field of view, image size and scale.

Pure Python (numpy only for ``solve``): no FoamCAD, Qt or Coin import, so the same maths serves the facade
(``DOC.CAMERA.*``), the headless renderer (``render.py``), the GUI Camera panel and the Match Photo tool.

Conventions: world millimetres, right-handed. The camera looks from ``eye`` toward ``target``; ``up`` is made
square to the view direction. Pixels start at the top-left of the image, x to the right, y down.
``fov`` is the *vertical* field of view in degrees (perspective); ``focal_length`` (mm on a ``sensor_height``
mm tall sensor, 24 mm by default: a full-frame 36 x 24 sensor) is the photographer's way to state the same
thing and sets ``fov``. An orthographic camera shows ``ortho_height`` mm across the image height, or is
given a ``scale`` in pixels per millimetre; a perspective camera given a ``scale`` is moved along its view
line until the plane through ``target`` has exactly that scale.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

PROJECTIONS = ("perspective", "orthographic")
DEFAULT_SENSOR_HEIGHT = 24.0
DEFAULT_SIZE = (1280, 960)
_KEYS = ("eye", "target", "up", "projection", "fov", "focal_length", "sensor_height", "ortho_height", "scale",
         "width", "height")


class CameraError(ValueError):
    """The camera description is not usable; the message names the field."""


def _length(value) -> float:
    """A point coordinate in mm: a plain number (mm), a length Quantity, or its codec form
    ``{"$type": "quantity", "value": .., "unit": ..}`` read in its unit (BUG-2824)."""
    if isinstance(value, dict) and value.get("$type") == "quantity":
        from ..facade import Quantity  # noqa: PLC0415 - pure value type

        value = Quantity(float(value["value"]), str(value["unit"]))
    if hasattr(value, "unit") and hasattr(value, "value") and not isinstance(value, (int, float)):
        from .units import UnitError, to_mm  # noqa: PLC0415 - pure unit table

        try:
            return to_mm(value)
        except UnitError as exc:
            raise ValueError(str(exc)) from None
    if isinstance(value, bool):
        raise ValueError("true/false is not a coordinate")
    return float(value)


def _vec(value, name: str, lengths: bool = False) -> tuple[float, float, float]:
    """Three numbers; with *lengths* each may also be a length Quantity (a point: eye, target)."""
    try:
        items = tuple(_length(v) if lengths else float(v) for v in value)
    except (TypeError, ValueError, KeyError):
        if lengths:
            raise CameraError(f"{name} must be three lengths [x, y, z]: numbers in mm or length "
                              "Quantities") from None
        raise CameraError(f"{name} must be three numbers [x, y, z]") from None
    if len(items) != 3 or not all(math.isfinite(v) for v in items):
        raise CameraError(f"{name} must be three finite numbers [x, y, z]")
    return items


def default_up(eye, target) -> tuple[float, float, float]:
    """+Z, or +Y when the view looks along Z (BUG-2903): a camera given no up still gets one."""
    view = _sub(target, eye)
    length = _norm(view)
    if length > 1e-9 and abs(view[2]) / length > 1.0 - 1e-9:
        return (0.0, 1.0, 0.0)
    return (0.0, 0.0, 1.0)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a, what: str):
    n = _norm(a)
    if n < 1e-12:
        raise CameraError(what)
    return (a[0] / n, a[1] / n, a[2] / n)


def fov_from_focal(focal_length: float, sensor_height: float = DEFAULT_SENSOR_HEIGHT) -> float:
    """Vertical field of view (degrees) of a lens of `focal_length` mm on a `sensor_height` mm sensor."""
    return math.degrees(2.0 * math.atan(sensor_height / (2.0 * focal_length)))


def focal_from_fov(fov: float, sensor_height: float = DEFAULT_SENSOR_HEIGHT) -> float:
    return sensor_height / (2.0 * math.tan(math.radians(fov) / 2.0))


@dataclass(frozen=True)
class Camera:
    eye: tuple[float, float, float]
    target: tuple[float, float, float]
    up: tuple[float, float, float] = (0.0, 0.0, 1.0)
    projection: str = "perspective"
    fov: float = 45.0
    ortho_height: float = 100.0
    width: int = DEFAULT_SIZE[0]
    height: int = DEFAULT_SIZE[1]
    sensor_height: float = DEFAULT_SENSOR_HEIGHT

    # -- construction ----------------------------------------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict) -> "Camera":
        """Validate and build a camera from the wire form (the keys of ``_KEYS``)."""
        if not isinstance(data, dict):
            raise CameraError("a camera is an object with eye, target, ...")
        unknown = sorted(set(data) - set(_KEYS))
        if unknown:
            raise CameraError(f"unknown camera field(s) {unknown}; fields are {list(_KEYS)}")
        if "eye" not in data or "target" not in data:
            raise CameraError("a camera needs eye and target")
        projection = str(data.get("projection", "perspective")).lower()
        if projection not in PROJECTIONS:
            raise CameraError(f"projection must be one of {PROJECTIONS}, got {projection!r}")
        width = int(data.get("width", DEFAULT_SIZE[0]))
        height = int(data.get("height", DEFAULT_SIZE[1]))
        if not (1 <= width <= 16384 and 1 <= height <= 16384):
            raise CameraError("width and height must be 1..16384 pixels")
        sensor = float(data.get("sensor_height", DEFAULT_SENSOR_HEIGHT))
        if not sensor > 0:
            raise CameraError("sensor_height must be positive")
        if "fov" in data and "focal_length" in data:
            raise CameraError("give fov or focal_length, not both")
        if "ortho_height" in data and "scale" in data:
            raise CameraError("give ortho_height or scale, not both")
        fov = 45.0
        if "fov" in data:
            fov = float(data["fov"])
        elif "focal_length" in data:
            focal = float(data["focal_length"])
            if not focal > 0:
                raise CameraError("focal_length must be positive")
            fov = fov_from_focal(focal, sensor)
        if projection == "perspective" and not 0.1 <= fov <= 170.0:
            raise CameraError(f"fov must be between 0.1 and 170 degrees, got {fov:g}")
        ortho = float(data.get("ortho_height", 100.0))
        if "scale" in data:
            scale = float(data["scale"])
            if not (math.isfinite(scale) and scale > 0):
                raise CameraError("scale (pixels per millimetre) must be positive")
            ortho = height / scale
        if not (math.isfinite(ortho) and ortho > 0):
            raise CameraError("ortho_height must be positive")
        eye, target = _vec(data["eye"], "eye", lengths=True), _vec(data["target"], "target", lengths=True)
        up = _vec(data["up"], "up") if "up" in data else default_up(eye, target)
        camera = cls(eye=eye, target=target, up=up, projection=projection, fov=fov,
                     ortho_height=ortho, width=width, height=height, sensor_height=sensor)
        camera.basis()  # refuses eye == target and up parallel to the view
        camera = camera.validated_distance()
        if "scale" in data and projection == "perspective":
            camera = camera.with_scale(float(data["scale"]))
        return camera

    def validated_distance(self) -> "Camera":
        if self.distance < 1e-9:
            raise CameraError("eye and target are the same point")
        return self

    def to_dict(self) -> dict:
        out = {"eye": list(self.eye), "target": list(self.target), "up": list(self.up),
               "projection": self.projection, "width": self.width, "height": self.height,
               "sensor_height": self.sensor_height}
        if self.projection == "perspective":
            out["fov"] = self.fov
            out["focal_length"] = focal_from_fov(self.fov, self.sensor_height)
        else:
            out["ortho_height"] = self.ortho_height
        out["scale"] = self.scale_at_target
        return out

    # -- geometry ---------------------------------------------------------------------------------------
    @property
    def distance(self) -> float:
        return _norm(_sub(self.target, self.eye))

    @property
    def aspect(self) -> float:
        return self.width / self.height

    def basis(self):
        """(right, up, back): back points from the target to the eye, the camera looks along -back."""
        back = _unit(_sub(self.eye, self.target), "eye and target are the same point")
        right = _cross(self.up, back)
        if _norm(right) < 1e-9:
            raise CameraError("up is parallel to the view direction; give another up vector")
        right = _unit(right, "up is parallel to the view direction")
        return right, _cross(back, right), back

    @property
    def scale_at_target(self) -> float:
        """Pixels per millimetre on the plane through `target` square to the view."""
        if self.projection == "orthographic":
            return self.height / self.ortho_height
        return self.height / (2.0 * self.distance * math.tan(math.radians(self.fov) / 2.0))

    def with_scale(self, scale: float) -> "Camera":
        """The camera showing `scale` pixels per millimetre on the plane through `target`.

        Orthographic: the visible height changes. Perspective: the eye moves along the view line.
        """
        if not (math.isfinite(scale) and scale > 0):
            raise CameraError("scale (pixels per millimetre) must be positive")
        if self.projection == "orthographic":
            return replace(self, ortho_height=self.height / scale)
        distance = self.height / (2.0 * scale * math.tan(math.radians(self.fov) / 2.0))
        _, _, back = self.basis()
        eye = tuple(self.target[i] + back[i] * distance for i in range(3))
        return replace(self, eye=eye)

    def with_size(self, width: int, height: int) -> "Camera":
        return replace(self, width=int(width), height=int(height))

    def project(self, point) -> tuple[float, float, float]:
        """(pixel x, pixel y, depth) of a world point; depth is the distance along the view direction."""
        right, up, back = self.basis()
        rel = _sub(point, self.eye)
        x, y, depth = _dot(rel, right), _dot(rel, up), -_dot(rel, back)
        if self.projection == "orthographic":
            per_mm = self.height / self.ortho_height
            return (self.width / 2.0 + x * per_mm, self.height / 2.0 - y * per_mm, depth)
        if depth <= 1e-9:
            return (math.nan, math.nan, depth)
        focal_px = self.height / (2.0 * math.tan(math.radians(self.fov) / 2.0))
        return (self.width / 2.0 + focal_px * x / depth, self.height / 2.0 - focal_px * y / depth, depth)

    def fit(self, box, margin: float = 1.05) -> "Camera":
        """The same direction and projection, moved/zoomed so the world box (xmin, ymin, zmin, xmax, ymax, zmax)
        fills the image."""
        low, high = box[:3], box[3:]
        centre = tuple((a + b) / 2.0 for a, b in zip(low, high))
        right, up, back = self.basis()
        corners = [(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
        half_w = max(abs(_dot(_sub(c, centre), right)) for c in corners)
        half_h = max(abs(_dot(_sub(c, centre), up)) for c in corners)
        half_d = max(abs(_dot(_sub(c, centre), back)) for c in corners)
        need_h = max(half_h, half_w / self.aspect) * margin
        moved = replace(self, target=centre)
        if self.projection == "orthographic":
            distance = max(self.distance, half_d * 2.0 + 1.0)
            return replace(moved, eye=tuple(centre[i] + back[i] * distance for i in range(3)),
                           ortho_height=2.0 * need_h)
        tan_half = math.tan(math.radians(self.fov) / 2.0)
        tan_half_h = tan_half
        tan_half_w = tan_half * self.aspect
        distance = max(half_h * margin / tan_half_h, half_w * margin / tan_half_w) + half_d
        return replace(moved, eye=tuple(centre[i] + back[i] * distance for i in range(3)))

    def clip_range(self, box) -> tuple[float, float]:
        """Near and far distances along the view direction that hold the world box."""
        _, _, back = self.basis()
        low, high = box[:3], box[3:]
        depths = [-_dot(_sub((x, y, z), self.eye), back)
                  for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
        far = max(max(depths) * 1.01, 1e-3)
        near = max(min(depths) * 0.99, far * 1e-4) if self.projection == "perspective" else min(depths) * 1.01 - 1.0
        return near, far


# -- pinhole (K, R, t) camera ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PinholeCamera:
    """A calibrated pinhole camera, ``x = K (R X + t)`` with X in world mm.

    Camera frame: x right, y down, z forward (the camera looks along +z); a point is in front when its camera
    z is positive. Image: u = x/z, v = y/z after K, pixels from the top-left with y down, and the centre of
    pixel (i, j) at (u, v) = (i, j) (the OpenCV convention: pixel i covers u in [i - 0.5, i + 0.5)).
    `K`, `R` are 3x3 nested lists (rows), `t` three numbers in mm; R must be a rotation (orthonormal, det +1).
    """

    K: tuple
    R: tuple
    t: tuple
    width: int
    height: int

    @classmethod
    def from_dict(cls, data: dict, *, max_size: int = 16384) -> "PinholeCamera":
        if not isinstance(data, dict):
            raise CameraError("a camera is an object {K, R, t, width, height}")
        unknown = sorted(set(data) - {"K", "R", "t", "width", "height"})
        if unknown:
            raise CameraError(f"unknown camera field(s) {unknown}; fields are K, R, t, width, height")
        missing = [key for key in ("K", "R", "t", "width", "height") if key not in data]
        if missing:
            raise CameraError(f"camera needs {', '.join(missing)}")

        def matrix(value, name):
            try:
                rows = tuple(tuple(float(v) for v in row) for row in value)
            except (TypeError, ValueError):
                raise CameraError(f"{name} must be a 3x3 matrix of numbers (a list of three rows)") from None
            if len(rows) != 3 or any(len(row) != 3 for row in rows) or not all(
                    math.isfinite(v) for row in rows for v in row):
                raise CameraError(f"{name} must be a 3x3 matrix of finite numbers (a list of three rows)")
            return rows

        K, R = matrix(data["K"], "K"), matrix(data["R"], "R")
        t = _vec(data["t"], "t")
        size = []
        for key in ("width", "height"):
            value = data[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
                raise CameraError(f"{key} must be a whole number of pixels")
            if not 1 <= int(value) <= max_size:
                raise CameraError(f"width and height must be 1..{max_size} pixels")
            size.append(int(value))
        if not (K[0][0] > 0 and K[1][1] > 0 and K[1][0] == 0 and K[2][0] == 0 and K[2][1] == 0 and K[2][2] == 1):
            raise CameraError("K must be upper triangular [[fx, s, cx], [0, fy, cy], [0, 0, 1]] with fx, fy > 0")
        for i in range(3):
            for j in range(3):
                dot = sum(R[i][k] * R[j][k] for k in range(3))
                if abs(dot - (1.0 if i == j else 0.0)) > 1e-6:
                    raise CameraError("R must be a rotation matrix (orthonormal rows)")
        det = (R[0][0] * (R[1][1] * R[2][2] - R[1][2] * R[2][1]) - R[0][1] * (R[1][0] * R[2][2] - R[1][2] * R[2][0])
               + R[0][2] * (R[1][0] * R[2][1] - R[1][1] * R[2][0]))
        if det < 0:
            raise CameraError("R must be a rotation (determinant +1), not a reflection")
        return cls(K=K, R=R, t=t, width=size[0], height=size[1])

    @classmethod
    def from_camera(cls, camera: Camera) -> "PinholeCamera":
        """The same view as a perspective `Camera` (same pixels: its pixel centres sit at i + 0.5)."""
        if camera.projection != "perspective":
            raise CameraError("only a perspective camera has a pinhole form")
        right, up, back = camera.basis()
        rows = (right, tuple(-v for v in up), tuple(-v for v in back))  # x right, y down, z forward
        t = tuple(-_dot(row, camera.eye) for row in rows)
        f = camera.height / (2.0 * math.tan(math.radians(camera.fov) / 2.0))
        K = ((f, 0.0, camera.width / 2.0 - 0.5), (0.0, f, camera.height / 2.0 - 0.5), (0.0, 0.0, 1.0))
        return cls(K=K, R=rows, t=t, width=camera.width, height=camera.height)

    @property
    def center(self) -> tuple[float, float, float]:
        """The camera centre in world mm, -R^T t."""
        R, t = self.R, self.t
        return tuple(-sum(R[k][i] * t[k] for k in range(3)) for i in range(3))

    def to_camera_frame(self, points):
        """(N, 3) world mm -> (N, 3) camera frame (x right, y down, z forward), numpy."""
        import numpy as np

        return np.asarray(points, dtype=float) @ np.array(self.R).T + np.array(self.t)

    def project(self, points):
        """(N, 3) world mm -> ((N,) u, (N,) v, (N,) z): pixels and camera depth (NaN pixels behind the camera)."""
        import numpy as np

        cam = self.to_camera_frame(points)
        z = cam[:, 2]
        safe = np.where(z > 1e-9, z, np.nan)
        K = self.K
        x, y = cam[:, 0] / safe, cam[:, 1] / safe
        return K[0][0] * x + K[0][1] * y + K[0][2], K[1][1] * y + K[1][2], z

    def to_dict(self) -> dict:
        return {"K": [list(row) for row in self.K], "R": [list(row) for row in self.R], "t": list(self.t),
                "width": self.width, "height": self.height}


# -- scale bar ----------------------------------------------------------------------------------------------


def nice_length(target_mm: float) -> float:
    """The 1 / 2 / 5 x 10^n length at or below `target_mm`."""
    if not target_mm > 0:
        raise CameraError("a scale bar needs a positive length")
    exponent = math.floor(math.log10(target_mm))
    for step in (5.0, 2.0, 1.0):
        value = step * 10.0 ** exponent
        if value <= target_mm * (1 + 1e-9):
            return value
    return 10.0 ** exponent


def scale_bar(camera: Camera, length_mm: float | None = None, max_fraction: float = 0.25) -> dict:
    """The bar the capture draws: its length in mm and in pixels at the target plane.

    Without `length_mm` the longest 1/2/5 x 10^n mm bar no wider than `max_fraction` of the image width.
    """
    per_mm = camera.scale_at_target
    if length_mm is None:
        length_mm = nice_length(camera.width * max_fraction / per_mm)
    length_mm = float(length_mm)
    if not length_mm > 0:
        raise CameraError("scale bar length must be positive")
    pixels = length_mm * per_mm
    if pixels > camera.width * 0.95:
        raise CameraError(f"a {length_mm:g} mm scale bar is {pixels:.0f} px wide, wider than the image")
    return {"length_mm": length_mm, "length_px": pixels, "pixels_per_mm": per_mm,
            "label": f"{length_mm:g} mm"}


# -- solving a camera from a photo ---------------------------------------------------------------------------


_MIN_FOV, _MAX_FOV = 0.1, 170.0  # the range Camera.from_dict accepts


def solve(points, pixels, width: int, height: int, *, fov: float | None = None, projection: str = "perspective",
          sensor_height: float = DEFAULT_SENSOR_HEIGHT) -> tuple["Camera", float]:
    """The camera that puts the world `points` at the picked image `pixels`; returns (camera, rms error px).

    Needs at least 4 correspondences when `fov` is given (position and orientation are solved) and 6
    non-coplanar ones when it is not (the field of view is solved too). Points are world mm, pixels are
    image pixels from the top-left. The principal point is the image centre. Raises `CameraError` when the
    points cannot determine a camera (too few, collinear, or a solve that does not converge).
    """
    import numpy as np

    if projection != "perspective":
        raise CameraError("solve fits a perspective camera (a photograph)")
    pts = np.array([_vec(p, "point") for p in points], dtype=float)
    pix = np.array([[float(a), float(b)] for a, b in pixels], dtype=float)
    if len(pts) != len(pix):
        raise CameraError("points and pixels must have the same number of entries")
    need = 4 if fov is not None else 6
    if len(pts) < need:
        raise CameraError(f"{need} point/pixel pairs are needed {'with a known fov' if fov else 'to also solve the fov'};"
                          f" got {len(pts)}")
    spread = np.linalg.svd(pts - pts.mean(axis=0), compute_uv=False)
    if spread[1] < 1e-9 * max(spread[0], 1.0):
        raise CameraError("the points lie on a line; they cannot fix a camera")
    cx, cy = width / 2.0, height / 2.0

    def rodrigues(r):
        angle = float(np.linalg.norm(r))
        if angle < 1e-12:
            return np.eye(3)
        k = r / angle
        kx = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
        return np.eye(3) + math.sin(angle) * kx + (1 - math.cos(angle)) * (kx @ kx)

    def residual(params, free_fov):
        rot = rodrigues(params[:3])
        trans = params[3:6]
        focal = params[6] if free_fov else height / (2.0 * math.tan(math.radians(fov) / 2.0))
        cam = pts @ rot.T + trans  # camera space: x right, y up, z back (OpenGL); depth = -z
        z = -cam[:, 2]
        if np.any(z <= 1e-9):
            return np.full(2 * len(pts), 1e6)
        u = cx + focal * cam[:, 0] / z
        v = cy - focal * cam[:, 1] / z
        return np.concatenate([u - pix[:, 0], v - pix[:, 1]])

    # start: look at the centroid from a distance that makes the points span the picked pixels
    centre = pts.mean(axis=0)
    radius = float(np.max(np.linalg.norm(pts - centre, axis=1))) or 1.0
    span = float(np.max(np.linalg.norm(pix - pix.mean(axis=0), axis=1))) or 1.0
    focal0 = height / (2.0 * math.tan(math.radians(fov if fov is not None else 40.0) / 2.0))
    free_fov = fov is None
    best = None
    for yaw in range(0, 360, 45):
        for pitch in (-35, 0, 35):
            y, p = math.radians(yaw), math.radians(pitch)
            back = np.array([math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), math.sin(p)])
            rot = _look_rotation(back)
            dist = max(focal0 * radius / span, radius * 1.1)
            trans = -rot @ (centre + back * dist)
            r0 = _rotvec(rot)
            params = np.concatenate([r0, trans, [focal0]])
            params, error = _levenberg_marquardt(lambda q: residual(q, free_fov), params)
            if best is None or error < best[1]:
                best = (params, error)
    params, error = best
    if not math.isfinite(error):
        raise CameraError("the solve did not converge; check the picked points")
    rot = rodrigues(params[:3])
    trans = params[3:6]
    focal = params[6] if free_fov else height / (2.0 * math.tan(math.radians(fov) / 2.0))
    if free_fov and focal < 0:
        # A negative focal length with the camera turned half a turn about its axis projects every point to the
        # same pixel as the positive one (x and y both change sign), so the fit can land on it (BUG-2831).
        # Turn it back: the same camera, the same residual, a real lens.
        flip = np.diag([-1.0, -1.0, 1.0])
        rot, trans, focal = flip @ rot, flip @ trans, -focal
        params = np.concatenate([_rotvec(rot), trans, [focal]])
    if focal <= 0:
        raise CameraError("the solve found no valid focal length; the points are nearly coplanar")
    eye = -rot.T @ trans
    forward = -rot[2]  # the camera looks along -back
    up = rot[1]
    solved_fov = math.degrees(2.0 * math.atan(height / (2.0 * focal)))
    if free_fov and not _MIN_FOV <= solved_fov <= _MAX_FOV:
        # The picks fit only a camera at the edge of what a lens can be: a field of view near 0 is a camera
        # infinitely far away (the picks show no perspective), near 180 one inside the points (BUG-2954).
        raise CameraError(f"the picks do not fix a camera: the best fit has a {solved_fov:.3g} deg field of view "
                          f"(a real lens is {_MIN_FOV:g} to {_MAX_FOV:g} deg); give the known fov, or pick points "
                          "spread in depth whose pixels show the perspective")
    dist = float(np.linalg.norm(eye - centre))
    target = eye + forward * dist
    camera = Camera(eye=tuple(float(v) for v in eye), target=tuple(float(v) for v in target),
                    up=tuple(float(v) for v in up), projection="perspective", fov=solved_fov,
                    width=int(width), height=int(height), sensor_height=sensor_height)
    rms = float(math.sqrt(np.mean(residual(params, free_fov) ** 2) * 2.0))
    return camera, rms


def _look_rotation(back):
    """World-to-camera rotation whose rows are the camera's right, up and back directions."""
    import numpy as np

    helper = np.array([0.0, 0.0, 1.0]) if abs(back[2]) < 0.99 else np.array([0.0, 1.0, 0.0])
    right = np.cross(helper, back)
    right /= np.linalg.norm(right)
    up = np.cross(back, right)
    return np.array([right, up, back])


def _rotvec(rot):
    import numpy as np

    cos = (np.trace(rot) - 1.0) / 2.0
    angle = math.acos(max(-1.0, min(1.0, cos)))
    if angle < 1e-12:
        return np.zeros(3)
    if abs(angle - math.pi) < 1e-6:
        axis = np.sqrt(np.maximum((np.diag(rot) + 1.0) / 2.0, 0.0))
        return axis * angle
    axis = np.array([rot[2, 1] - rot[1, 2], rot[0, 2] - rot[2, 0], rot[1, 0] - rot[0, 1]]) / (2.0 * math.sin(angle))
    return axis * angle


def _levenberg_marquardt(fun, x0, iterations: int = 200):
    import numpy as np

    x = np.array(x0, dtype=float)
    lam = 1e-3
    r = fun(x)
    cost = float(r @ r)
    for _ in range(iterations):
        jac = np.empty((len(r), len(x)))
        for i in range(len(x)):
            step = 1e-6 * max(1.0, abs(x[i]))
            moved = x.copy()
            moved[i] += step
            jac[:, i] = (fun(moved) - r) / step
        gradient = jac.T @ r
        hessian = jac.T @ jac
        improved = False
        for _ in range(12):
            try:
                delta = np.linalg.solve(hessian + lam * np.diag(np.maximum(np.diag(hessian), 1e-9)), -gradient)
            except np.linalg.LinAlgError:
                lam *= 10
                continue
            trial = x + delta
            rt = fun(trial)
            trial_cost = float(rt @ rt)
            if trial_cost < cost:
                x, r, improved = trial, rt, True
                done = cost - trial_cost < 1e-12 * max(cost, 1.0)
                cost = trial_cost
                lam = max(lam / 3.0, 1e-12)
                break
            lam *= 4.0
        if not improved or (improved and done):
            break
    return x, math.sqrt(cost / max(len(r), 1)) if math.isfinite(cost) else math.inf
