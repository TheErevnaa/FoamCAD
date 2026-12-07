# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
"""The texture gallery's pictures, generated (PLAN-028 PI): colour, normal and roughness maps of six materials.

Every map is drawn from fixed seeds by ``maps(name, size)``, so the same size gives the same pixels every time,
and every map tiles: the noise is white noise shaped in the Fourier domain, which is periodic by construction,
and every pattern (growth rings, weave, checker) repeats a whole number of times a tile. No photo or image file
goes in. ``Distribution/make_textures.py`` writes the shipped PNGs (``Resources/textures``) the gallery loads;
``textures.gallery_png`` draws one here only when no shipped file has the asked size.

numpy only; never imports Gui.
"""

from __future__ import annotations

import struct
import zlib

import numpy as np

#: gallery name -> file stem of its maps (<stem>.png colour, <stem>-normal.png, <stem>-roughness.png)
STEMS = {"Wood": "wood", "Brushed metal": "brushed-metal", "Concrete": "concrete", "Carbon fibre": "carbon-fibre",
         "Plastic grain": "plastic-grain", "Checker": "checker"}
#: side of the shipped maps, pixels
SHIPPED_PIXELS = 1024
#: how strongly each material's height bends its normals (normal-map strength)
_BUMP = {"Wood": 2.5, "Brushed metal": 1.2, "Concrete": 4.0, "Carbon fibre": 3.0, "Plastic grain": 3.5,
         "Checker": 0.0}


# ------------------------------------------------------------------------------------------------ noise

def _freqs(size):
    f = np.fft.fftfreq(size) * size  # cycles per tile
    return f[None, :], f[:, None]   # fx along x (columns), fy along y (rows)


def _shaped(rng, size, along_x, along_y):
    """Tileable Gaussian-shaped noise: features about size/along_x wide in x and size/along_y in y; mean 0, std 1."""
    fx, fy = _freqs(size)
    white = rng.standard_normal((size, size))
    spectrum = np.fft.fft2(white) * np.exp(-0.5 * ((fx / along_x) ** 2 + (fy / along_y) ** 2))
    out = np.real(np.fft.ifft2(spectrum))
    out -= out.mean()
    return out / (out.std() or 1.0)


def _fbm(rng, size, base, octaves, aspect=1.0, gain=0.5):
    """Octaves of `_shaped` noise from `base` cycles a tile up, each twice as fine and `gain` as strong."""
    total, amplitude, weight = np.zeros((size, size)), 1.0, 0.0
    for k in range(octaves):
        cycles = base * 2 ** k
        total += amplitude * _shaped(rng, size, cycles, cycles * aspect)
        weight += amplitude
        amplitude *= gain
    return total / weight


def _smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _grid(size):
    y, x = np.mgrid[0:size, 0:size].astype(np.float64)
    return x / size, y / size  # 0..1 across the tile


def _torus_d2(u, v, cu, cv, sx=1.0, sy=1.0):
    """Squared distance to (cu, cv) on the tile wrapped as a torus (so a knot near an edge tiles)."""
    du = (u - cu + 0.5) % 1.0 - 0.5
    dv = (v - cv + 0.5) % 1.0 - 0.5
    return (du / sx) ** 2 + (dv / sy) ** 2


def _colour(level, low, high):
    """level 0..1 between two RGB colours -> float (h, w, 3)."""
    low, high = np.asarray(low, float), np.asarray(high, float)
    return low + (high - low) * level[..., None]


# ------------------------------------------------------------------------------------------ materials
# Each returns (rgb 0..255 float (h, w, 3), height 0..1, roughness 0..1).

def _wood(size):
    rng = np.random.default_rng(1101)
    u, v = _grid(size)
    # Growth rings run along the board (x): their phase climbs across it (y), bent by long, slow noise.
    warp = 0.8 * _shaped(rng, size, 1.0, 1.0) + 0.2 * _shaped(rng, size, 2.0, 3.0)
    phase = v * 16.0 + warp * 0.8
    # Knots: the rings bulge round a few points; inside each, tight dark rings (torus distance: they tile).
    knot_dark = np.zeros((size, size))
    for cu, cv, r in ((0.27, 0.36, 0.035), (0.71, 0.78, 0.028), (0.86, 0.17, 0.022)):
        d2 = _torus_d2(u, v, cu, cv, 2.6, 1.0)
        phase += 1.6 * np.exp(-d2 / (r * r * 7))
        core = np.exp(-d2 / (r * r))
        knot_dark = np.maximum(knot_dark, core * (0.75 + 0.25 * np.cos(np.sqrt(d2) / r * 9)))
    ring = phase % 1.0
    # earlywood (light, open) grades into latewood (dark, dense) and ends sharply at the next ring
    late = _smoothstep(0.45, 0.93, ring) * (1 - _smoothstep(0.96, 1.0, ring))
    late = late ** 1.6
    # fine grain streaks along the board and pores (short dark dashes)
    streaks = _shaped(rng, size, 5.0, 300.0) + 0.5 * _shaped(rng, size, 12.0, 120.0)
    pores = _smoothstep(1.9, 2.8, _shaped(rng, size, 90.0, 380.0))
    hue = _shaped(rng, size, 2.0, 2.0)
    level = np.clip(0.8 * late + 0.09 * streaks + 0.45 * pores + 0.85 * knot_dark + 0.08 * hue, 0, 1.2)
    rgb = _colour(np.clip(level, 0, 1), (214, 166, 112), (124, 74, 38))
    rgb *= (1.0 + 0.05 * hue)[..., None]
    height = 0.6 - 0.25 * late + 0.06 * streaks - 0.35 * pores - 0.2 * knot_dark
    rough = 0.55 + 0.12 * late + 0.15 * pores
    return rgb, height, rough


def _brushed_metal(size):
    rng = np.random.default_rng(2202)
    u, v = _grid(size)
    # thousands of fine parallel streaks along x: noise long in x, a pixel or two thin in y, at three scales
    fine = _shaped(rng, size, 2.0, size / 2.2)
    mid = _shaped(rng, size, 1.0, size / 8.0)
    coarse = _shaped(rng, size, 0.6, 40.0)
    # scratches: a few hundred brighter or darker lines of random length along the brushing (wrapping: they tile)
    scratch = np.zeros((size, size))
    for _ in range(420):
        row = int(rng.integers(0, size))
        start, length = int(rng.integers(0, size)), int(rng.integers(size // 16, size // 2))
        cols = (start + np.arange(length)) % size
        fade = np.sin(np.linspace(0, np.pi, length))
        scratch[row, cols] += rng.choice((-1.0, 1.0)) * rng.uniform(0.4, 1.0) * fade
    blotch = _shaped(rng, size, 1.5, 1.5)
    level = 0.55 + 0.11 * fine + 0.07 * mid + 0.05 * coarse + 0.10 * scratch + 0.03 * blotch
    rgb = _colour(np.clip(level, 0, 1), (88, 92, 99), (236, 238, 242))
    height = 0.5 + 0.25 * fine + 0.12 * mid + 0.2 * scratch
    rough = 0.32 + 0.06 * fine - 0.04 * scratch + 0.03 * blotch
    return rgb, height, rough


def _concrete(size):
    rng = np.random.default_rng(3303)
    base = _fbm(rng, size, 3.0, 6, gain=0.55)
    # aggregate: small stones a few pixels across, lighter or darker than the cement, a little warm or cool
    stones = _smoothstep(1.6, 2.3, _shaped(rng, size, 70.0, 70.0))
    stone_tone = _shaped(rng, size, 40.0, 40.0)
    # pores: air holes, dark and sunk
    pores = _smoothstep(2.5, 3.2, _shaped(rng, size, 110.0, 110.0))
    stain = _smoothstep(0.2, 1.8, _shaped(rng, size, 1.5, 1.5))
    sand = _shaped(rng, size, size / 3.0, size / 3.0)
    level = 0.55 + 0.12 * base + 0.05 * sand + stones * 0.12 * np.sign(stone_tone) - 0.45 * pores - 0.10 * stain
    rgb = _colour(np.clip(level, 0, 1), (54, 52, 50), (212, 208, 200))
    rgb[..., 0] += 6 * stain + 5 * stones * (stone_tone > 0)
    rgb[..., 2] -= 4 * stain
    height = 0.5 + 0.18 * base + 0.08 * sand + 0.15 * stones - 0.6 * pores
    rough = 0.85 + 0.05 * sand - 0.1 * stones + 0.1 * pores
    return rgb, height, rough


def _carbon_fibre(size):
    rng = np.random.default_rng(4404)
    cells = 16  # tows a tile, a multiple of 4: the 2x2 twill repeats every 4 cells
    x, y = np.mgrid[0:size, 0:size].astype(np.float64)
    cx, cy = x * cells / size, y * cells / size
    i, j = np.floor(cx).astype(int), np.floor(cy).astype(int)
    fx, fy = cx - i, cy - j
    k = (i - j) % 4
    warp_on_top = k < 2  # 2x2 twill: over two, under two, one step along each row
    # position along the float (two cells) and across the tow
    along = np.where(warp_on_top, (k + fx) / 2.0, ((3 - k) + fy) / 2.0)
    across = np.where(warp_on_top, fy, fx)
    tow = np.sin(np.pi * np.clip(across, 0, 1)) ** 0.6            # round tow section
    dip = np.sin(np.pi * np.clip(along, 0, 1)) ** 0.5              # the tow dives under at the float ends
    # fibres: fine streaks running with each tow
    fibre_x = _shaped(rng, size, 4.0, size / 3.0)
    fibre_y = _shaped(rng, size, size / 3.0, 4.0)
    fibre = np.where(warp_on_top, fibre_x, fibre_y)
    gap = 0.45 + 0.55 * _smoothstep(0.0, 0.05, across) * _smoothstep(0.0, 0.05, 1 - across)
    gloss = tow * dip
    # the weave gloss: tows of one direction catch the light more than the other (as under a clear coat)
    sheen = np.where(warp_on_top, 1.0, 0.62)
    level = gap * (0.08 + 0.42 * gloss * sheen + 0.05 * fibre * tow)
    rgb = _colour(np.clip(level, 0, 1), (14, 15, 18), (190, 194, 204))
    height = 0.15 + 0.7 * gloss * gap + 0.03 * fibre
    rough = 0.18 + 0.05 * (1 - gap) + 0.02 * fibre
    return rgb, height, rough


def _plastic_grain(size):
    rng = np.random.default_rng(5505)
    # moulded stipple: a band of fine bumps a few pixels across, over a much softer orange-peel wave
    stipple = _shaped(rng, size, size / 9.0, size / 9.0) - 0.6 * _shaped(rng, size, size / 22.0, size / 22.0)
    stipple /= stipple.std()
    peel = _shaped(rng, size, 18.0, 18.0)
    tone = _shaped(rng, size, 2.0, 2.0)
    level = 0.5 + 0.09 * stipple + 0.035 * peel + 0.015 * tone
    rgb = _colour(np.clip(level, 0, 1), (22, 23, 26), (98, 100, 106))
    height = 0.5 + 0.22 * stipple + 0.1 * peel
    rough = 0.55 - 0.06 * stipple
    return rgb, height, rough


def _checker(size):
    cells = 8
    x, y = np.mgrid[0:size, 0:size]
    dark = ((x * cells // size) + (y * cells // size)) % 2 == 1
    rgb = np.where(dark[..., None], np.array((64.0, 68.0, 77.0)), np.array((226.0, 228.0, 222.0)))
    height = np.full((size, size), 0.5)
    rough = np.where(dark, 0.45, 0.5)
    return rgb, height, rough


_MATERIALS = {"Wood": _wood, "Brushed metal": _brushed_metal, "Concrete": _concrete, "Carbon fibre": _carbon_fibre,
              "Plastic grain": _plastic_grain, "Checker": _checker}


# ------------------------------------------------------------------------------------------------- maps

def _normal_map(height, strength):
    """Tangent-space normal map (RGB 0..255) of a tileable height field: wrapped central differences."""
    dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 0.5 * strength
    dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 0.5 * strength
    # image rows run down; the map's green points up the picture (OpenGL convention)
    n = np.stack((-dx, dy, np.ones_like(height)), axis=-1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    return (n * 0.5 + 0.5) * 255.0


def maps(name: str, size: int = SHIPPED_PIXELS) -> dict:
    """{"color": uint8 (h, w, 3), "normal": uint8 (h, w, 3), "roughness": uint8 (h, w)} of gallery `name`."""
    if name not in _MATERIALS:
        raise KeyError(name)
    rgb, height, rough = _MATERIALS[name](int(size))
    # scale the bump with the picture: the same relief at every size (pixel steps shrink as size grows)
    normal = _normal_map(height, _BUMP[name] * size / 64.0)
    as8 = lambda a: np.clip(np.rint(a), 0, 255).astype(np.uint8)  # noqa: E731
    return {"color": as8(rgb * _relief(normal)[..., None]), "normal": as8(normal),
            "roughness": as8(np.clip(rough, 0, 1) * 255.0)}


_LIGHT = np.array((-0.5, 0.5, 1.0)) / np.linalg.norm((-0.5, 0.5, 1.0))  # from the upper left, as on screen


def _relief(normal):
    """Brightness factor that bakes the normal map's relief into the colour, lit from the upper left. The viewer's
    fixed-function Coin has no working per-pixel bump (SoBumpMap draws the normal map as the colour on the
    reference machine), so the relief lives in the picture; a flat normal gives 1.0, and the factor tiles as the
    normal map does."""
    unit = normal / 127.5 - 1.0
    unit /= np.maximum(np.linalg.norm(unit, axis=-1, keepdims=True), 1e-9)
    return np.clip(1.0 + 1.2 * (unit @ _LIGHT - _LIGHT[2]), 0.55, 1.4)


def png(pixels) -> bytes:
    """An 8-bit PNG of a uint8 array, (h, w) grey or (h, w, 3) RGB."""
    pixels = np.ascontiguousarray(pixels, dtype=np.uint8)
    height, width = pixels.shape[:2]
    colour = 2 if pixels.ndim == 3 else 0
    rows = pixels.reshape(height, -1)
    raw = np.concatenate((np.zeros((height, 1), np.uint8), rows), axis=1).tobytes()

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, colour, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def map_files(name: str) -> dict:
    """{"color": file name, "normal": ..., "roughness": ...} of the shipped maps of gallery `name`."""
    stem = STEMS[name]
    return {"color": stem + ".png", "normal": stem + "-normal.png", "roughness": stem + "-roughness.png"}


#: per material, the mean of its roughness map at the shipped size (0 mirror .. 1 matt). Coin's fixed-function
#: shading has one shininess a material and no per-pixel roughness, so the viewer uses this value
#: (Test/test_p28_pi_scene_art.py checks it against the maps).
ROUGHNESS = {"Wood": 0.58, "Brushed metal": 0.32, "Concrete": 0.85, "Carbon fibre": 0.18, "Plastic grain": 0.55,
             "Checker": 0.48}
