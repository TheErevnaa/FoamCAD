# SPDX-License-Identifier: LGPL-2.1-or-later
"""IO-6: image and turntable capture of the 3D view, and the save-picture guard.

The pure part (presets, size and format rules, turntable angles and file names,
the safe renderer choice) lives here; ``commands_views`` runs it against the live
view with ``View3DInventorPy.saveImage``.
"""

from __future__ import annotations

import os
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: (label, size) -- None means "the size of the window".
RESOLUTION_PRESETS = (
    ("Current window", None),
    ("HD 1280 x 720", (1280, 720)),
    ("Full HD 1920 x 1080", (1920, 1080)),
    ("4K 3840 x 2160", (3840, 2160)),
    ("Square 2048 x 2048", (2048, 2048)),
    ("Poster 7680 x 4320", (7680, 4320)),
)
BACKGROUNDS = ("Current", "White", "Black", "Transparent")  # i18n-ok: choice values
MIN_SIDE = 16
MAX_SIDE = 16384
MAX_MEGAPIXELS = 100.0  # one 100 MP RGBA frame is 400 MB of buffer

#: Save-picture methods that do not make the next rubber-band selection fault
#: (BUG-347/365). Anything else (empty = Qt's offscreen FBO, the Coin renderer)
#: is replaced by the first one.
SAFE_SAVE_PICTURE = ("FramebufferObject", "GrabFramebuffer")


def validate_size(width, height) -> tuple[int, int]:
    width, height = int(width), int(height)
    if min(width, height) < MIN_SIDE:
        raise ValueError(tr(
                "An image must be at least {MIN_SIDE} x {MIN_SIDE} pixels (asked {width} x {height}).").format(
                             MIN_SIDE=MIN_SIDE, width=width, height=height))
    if max(width, height) > MAX_SIDE:
        raise ValueError(tr("The longest side is limited to {MAX_SIDE} pixels (asked {width} x {height}).").format(
                             MAX_SIDE=MAX_SIDE, width=width, height=height))
    if width * height / 1.0e6 > MAX_MEGAPIXELS:
        raise ValueError(tr("{width} x {height} is {value:.0f} megapixel; the limit is {MAX_MEGAPIXELS:.0f} "
                            "megapixel. Pick a smaller size.").format(
                             width=width, height=height, value=width * height / 1e6, MAX_MEGAPIXELS=MAX_MEGAPIXELS))
    return width, height


def background_arg(name: str) -> str:
    """The ``saveImage`` background argument for a background choice."""
    if name not in BACKGROUNDS:
        raise ValueError(tr("Background must be one of {items}.").format(
            items=', '.join(BACKGROUNDS)))  # i18n-ok: the choice values
    return name


def check_format(path: str, background: str) -> None:
    """Transparency needs an alpha channel, so only PNG can carry it."""
    extension = os.path.splitext(str(path))[1].lower()
    if background == "Transparent" and extension != ".png":
        raise ValueError(tr("A transparent background needs a PNG file (use a .png name, or pick another "
                            "background for {value}).").format(
                             value=extension or tr("this format")))


def turntable_angles(frames: int, degrees: float = 360.0) -> list[float]:
    """Camera turn (degrees) at each frame; a full turn never repeats its first frame."""
    frames = int(frames)
    if frames < 2:
        raise ValueError(tr("A turntable needs at least 2 frames."))
    if not 0.0 < float(degrees) <= 720.0:
        raise ValueError(tr("The turn must be more than 0 and at most 720 degrees."))
    step = float(degrees) / frames
    return [index * step for index in range(frames)]


def turntable_names(folder: str, stem: str, frames: int) -> list[str]:
    width = max(3, len(str(int(frames))))
    return [os.path.join(folder, f"{stem}_{index:0{width}d}.png") for index in range(1, int(frames) + 1)]


def safe_save_picture(value: str, transparent: bool = False) -> str:
    """The save-picture method to run with: *value* when it is safe, else FramebufferObject.

    A transparent background needs an alpha channel, which GrabFramebuffer does not return
    (it writes RGB32), so a transparent capture always uses FramebufferObject.
    """
    if transparent:
        return SAFE_SAVE_PICTURE[0]
    return value if value in SAFE_SAVE_PICTURE else SAFE_SAVE_PICTURE[0]


# ------------------------------------------------------------------ video (R5-m78)

def find_encoder(extra_dirs=(), use_path: bool = True):
    """Path of an ffmpeg binary, or None. FoamCAD ships no encoder of its own: the one in the PATH, beside the
    running Python / FoamCAD (the pixi/conda ``Library/bin``), or in *extra_dirs* is used when it exists;
    ``use_path=False`` looks in *extra_dirs* only."""
    import shutil
    import sys

    names = ("ffmpeg.exe", "ffmpeg") if os.name == "nt" else ("ffmpeg",)  # i18n-ok: executable name
    folders = [*extra_dirs]
    prefix = os.environ.get("PYTHONHOME") or sys.prefix
    if use_path:
        folders += [os.path.join(prefix, "Library", "bin"),  # i18n-ok: folder names, not display text
                    os.path.join(prefix, "bin"), os.path.dirname(sys.executable)]
    for folder in folders:
        for name in names:
            candidate = os.path.join(folder, name)
            if os.path.isfile(candidate):
                return candidate
    return shutil.which("ffmpeg") if use_path else None


def video_command(encoder: str, folder: str, stem: str, frames: int, fps: int, out: str) -> list[str]:
    """The ffmpeg arguments that join ``<stem>_001.png ...`` into an MP4 (H.264, even sides, yuv420p)."""
    if int(frames) < 2:
        raise ValueError(tr("A video needs at least 2 frames."))
    if not 1 <= int(fps) <= 240:
        raise ValueError(tr("The frame rate must be between 1 and 240 frames per second."))
    if not str(out).lower().endswith(".mp4"):
        raise ValueError(tr("The video file must end in .mp4."))
    width = max(3, len(str(int(frames))))
    pattern = os.path.join(folder, f"{stem}_%0{width}d.png")
    return [encoder, "-y", "-loglevel", "error", "-framerate", str(int(fps)), "-i", pattern,
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p", out]


def _video_failure(returncode, out: str, stderr: str, stdout: str) -> str | None:
    """The user-facing error for a finished encoder run, or None when ``out`` is a usable file."""
    if returncode != 0 or not os.path.isfile(out) or os.path.getsize(out) == 0:
        tail = (stderr or stdout or "no output").strip().splitlines()[-3:]
        return tr("The video encoder failed: {tail}").format(tail=" | ".join(tail))
    return None


def make_video(folder: str, stem: str, frames: int, fps: int, encoder="auto", out: str | None = None) -> str:
    """Join the turntable PNGs into ``<folder>/<stem>.mp4`` and return its path.

    Blocking (headless and test use only). The GUI uses ``start_video`` (BUG-2190): ffmpeg must never run on the
    GUI thread.
    """
    import subprocess

    if encoder == "auto":
        encoder = find_encoder()
    if not encoder:
        raise ValueError(tr("No video encoder (ffmpeg) was found, so only the PNG sequence was written. "
                         "Install ffmpeg or put it on the PATH to get an MP4."))
    out = out or os.path.join(folder, f"{stem}.mp4")
    command = video_command(encoder, folder, stem, frames, fps, out)
    done = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=600,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    failure = _video_failure(done.returncode, out, done.stderr, done.stdout)
    if failure:
        raise ValueError(failure)
    return out


def start_video(folder: str, stem: str, frames: int, fps: int, encoder: str, on_done, out: str | None = None,
                parent=None, timeout_ms: int = 600000):  # pragma: no cover - Qt
    """BUG-2190: run the encoder as a ``QProcess`` and call ``on_done(path, error)`` from its Qt signal.

    Nothing waits on the GUI thread. ``error`` is None on success, else the message ``make_video`` would raise.
    Returns the process (kept alive by *parent*); a 600 s timer kills a stuck encoder.
    """
    from PySide6 import QtCore  # noqa: PLC0415

    out = out or os.path.join(folder, f"{stem}.mp4")
    command = video_command(encoder, folder, stem, frames, fps, out)  # raises ValueError before anything starts
    process = QtCore.QProcess(parent)
    timer = QtCore.QTimer(process)
    timer.setSingleShot(True)
    state = {"done": False}

    def finish(error):
        if state["done"]:
            return
        state["done"] = True
        timer.stop()
        on_done(None if error else out, error)
        process.deleteLater()

    def on_finished(code, _status):
        text = bytes(process.readAllStandardError()).decode("utf-8", "replace")
        text_out = bytes(process.readAllStandardOutput()).decode("utf-8", "replace")
        finish(_video_failure(code, out, text, text_out))

    def on_error(err):
        if err == QtCore.QProcess.FailedToStart:
            finish("The video encoder failed: it could not be started (%s)" % encoder)

    process.finished.connect(on_finished)
    process.errorOccurred.connect(on_error)
    timer.timeout.connect(process.kill)  # kill -> finished(crashed) -> "encoder failed"
    timer.start(timeout_ms)
    process.start(command[0], command[1:])
    return process


# ------------------------------------------------------------------ animated GIF fallback (BUG-1072)
# ffmpeg is GPL and not shipped. Without it the turntable can still become one shareable file: an animated GIF,
# written here in plain Python (GIF89a + LZW) from Qt's own 8-bit palette conversion of each PNG frame.

GIF_MAX_SIDE = 640  # a GIF is a preview; full-size frames stay in the PNG sequence


def _lzw(indices: bytes, min_code_size: int) -> bytes:
    """GIF LZW of *indices*, packed into 255-byte sub-blocks (with the terminator)."""
    clear, end = 1 << min_code_size, (1 << min_code_size) + 1
    table = {bytes([i]): i for i in range(clear)}
    size, next_code = min_code_size + 1, end + 1
    out, bits, nbits = bytearray(), 0, 0

    def emit(code):
        nonlocal bits, nbits
        bits |= code << nbits
        nbits += size
        while nbits >= 8:
            out.append(bits & 0xFF)
            bits >>= 8
            nbits -= 8

    emit(clear)
    prefix = b""
    for value in indices:
        candidate = prefix + bytes((value,))
        if candidate in table:
            prefix = candidate
            continue
        emit(table[prefix])
        if next_code < 4096:
            table[candidate] = next_code
            next_code += 1
            if next_code > (1 << size) and size < 12:
                size += 1
        else:
            emit(clear)
            table = {bytes([i]): i for i in range(clear)}
            size, next_code = min_code_size + 1, end + 1
        prefix = bytes((value,))
    if prefix:
        emit(table[prefix])
    emit(end)
    if nbits:
        out.append(bits & 0xFF)
    blocks = bytearray()
    for start in range(0, len(out), 255):
        chunk = out[start:start + 255]
        blocks.append(len(chunk))
        blocks += chunk
    return bytes(blocks) + b"\x00"


def gif_bytes(frames, width: int, height: int, fps: int) -> bytes:
    """An endlessly looping GIF89a of *frames*: ``[(palette [(r, g, b), ...] <= 256, indices bytes), ...]``."""
    import struct

    if len(frames) < 2:
        raise ValueError(tr("An animation needs at least 2 frames."))
    if not 1 <= int(fps) <= 240:
        raise ValueError(tr("The frame rate must be between 1 and 240 frames per second."))
    delay = max(2, round(100 / int(fps)))  # hundredths of a second; browsers clamp below 2
    data = bytearray(b"GIF89a" + struct.pack("<HHBBB", width, height, 0, 0, 0))
    data += b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"  # loop forever
    for palette, indices in frames:
        if len(indices) != width * height:
            raise ValueError(tr("A frame does not match the animation size."))
        depth = max(1, (max(len(palette), 2) - 1).bit_length())
        colours = list(palette) + [(0, 0, 0)] * ((1 << depth) - len(palette))
        data += b"\x21\xf9\x04\x04" + struct.pack("<H", delay) + b"\x00\x00"
        data += b"\x2c" + struct.pack("<HHHHB", 0, 0, width, height, 0x80 | (depth - 1))
        data += bytes(c for rgb in colours for c in rgb)
        min_code = max(2, depth)
        data.append(min_code)
        data += _lzw(bytes(indices), min_code)
    data += b"\x3b"
    return bytes(data)


def make_gif(folder: str, stem: str, frames: int, fps: int, out: str | None = None) -> str:  # pragma: no cover - Qt
    """Join ``<stem>_001.png ...`` into ``<folder>/<stem>.gif`` (longest side <= GIF_MAX_SIDE); its path."""
    from PySide6 import QtCore, QtGui  # noqa: PLC0415

    out = out or os.path.join(folder, f"{stem}.gif")  # i18n-ok: file name
    decoded, size = [], None
    for name in turntable_names(folder, stem, frames):
        image = QtGui.QImage(os.path.join(folder, name))
        if image.isNull():
            raise ValueError(tr("The frame {name} could not be read.").format(name=name))
        if max(image.width(), image.height()) > GIF_MAX_SIDE:
            image = image.scaled(GIF_MAX_SIDE, GIF_MAX_SIDE, QtCore.Qt.KeepAspectRatio,
                                 QtCore.Qt.SmoothTransformation)
        size = size or (image.width(), image.height())
        if (image.width(), image.height()) != size:
            image = image.scaled(size[0], size[1])
        image = image.convertToFormat(QtGui.QImage.Format_RGB32).convertToFormat(
            QtGui.QImage.Format_Indexed8, QtCore.Qt.DiffuseDither)
        palette = [((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF) for c in image.colorTable()]
        line = image.bytesPerLine()
        raw = bytes(image.constBits())[:line * size[1]]
        indices = b"".join(raw[y * line:y * line + size[0]] for y in range(size[1]))
        decoded.append((palette, indices))
    with open(out, "wb") as handle:
        handle.write(gif_bytes(decoded, size[0], size[1], fps))
    return out
