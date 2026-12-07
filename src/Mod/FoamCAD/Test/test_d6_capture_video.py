# SPDX-License-Identifier: LGPL-2.1-or-later
"""D6 R5-m78: the turntable PNG sequence can be joined into an MP4 when a video encoder (ffmpeg) is present."""

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import capture  # noqa: E402


class VideoCommand(unittest.TestCase):
    def test_command_reads_the_numbered_sequence_and_forces_even_sizes(self):
        names = capture.turntable_names("C:/out", "turntable", 36)
        command = capture.video_command("ffmpeg", "C:/out", "turntable", 36, 24, "C:/out/turntable.mp4")
        self.assertEqual(command[0], "ffmpeg")
        self.assertIn(os.path.join("C:/out", "turntable_%03d.png"), command)
        self.assertEqual(command[command.index("-framerate") + 1], "24")
        self.assertEqual(command[-1], "C:/out/turntable.mp4")
        self.assertIn("yuv420p", command)
        self.assertTrue(any("trunc(iw/2)*2" in part for part in command))
        self.assertEqual(len(names), 36)

    def test_the_sequence_pattern_follows_the_name_width(self):
        command = capture.video_command("ffmpeg", "d", "t", 1200, 30, "d/t.mp4")
        self.assertIn(os.path.join("d", "t_%04d.png"), command)

    def test_frame_rate_and_frames_are_validated(self):
        for fps in (0, -1, 241):
            with self.assertRaises(ValueError):
                capture.video_command("ffmpeg", "d", "t", 36, fps, "d/t.mp4")
        with self.assertRaises(ValueError):
            capture.video_command("ffmpeg", "d", "t", 1, 24, "d/t.mp4")
        with self.assertRaises(ValueError):
            capture.video_command("ffmpeg", "d", "t", 36, 24, "d/t.avi")


class FindEncoder(unittest.TestCase):
    def test_a_binary_in_a_listed_folder_is_found_and_none_gives_none(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(capture.find_encoder(extra_dirs=[folder], use_path=False))
            name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
            exe = Path(folder) / name
            exe.write_text("")
            exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
            self.assertEqual(Path(capture.find_encoder(extra_dirs=[folder], use_path=False)), exe)

    def test_make_video_without_an_encoder_says_why(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError) as caught:
                capture.make_video(folder, "turntable", 6, 24, encoder=None)
            self.assertIn("ffmpeg", str(caught.exception))
            self.assertIn("PNG", str(caught.exception))

    def test_make_video_reports_the_encoders_own_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError) as caught:
                capture.make_video(folder, "turntable", 6, 24, encoder=sys.executable)
            self.assertIn("encoder", str(caught.exception).lower())


class GifFallback(unittest.TestCase):
    """BUG-1072: without ffmpeg the turntable becomes an animated GIF written in plain Python."""

    def _frames(self, width, height, colours, count=3):
        import random
        rng = random.Random(7)
        return [([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(colours)],
                 bytes(rng.randrange(colours) for _ in range(width * height))) for _ in range(count)]

    def test_structure_loops_and_has_one_image_per_frame(self):
        data = capture.gif_bytes(self._frames(20, 10, 5), 20, 10, 12)
        self.assertTrue(data.startswith(b"GIF89a") and data.endswith(b"\x3b"))
        self.assertIn(b"NETSCAPE2.0", data)
        self.assertEqual(data.count(b"\x21\xf9\x04"), 3)

    def test_pixels_round_trip_through_an_independent_decoder(self):
        try:
            from PIL import Image, ImageSequence
        except ImportError:
            self.skipTest("Pillow is not installed (only used to decode the GIF in this test)")
        import io
        for width, height, colours in ((40, 30, 256), (200, 150, 256), (64, 64, 2), (5, 3, 3)):
            frames = self._frames(width, height, colours)
            image = Image.open(io.BytesIO(capture.gif_bytes(frames, width, height, 24)))
            decoded = [list(f.convert("RGB").getdata()) for f in ImageSequence.Iterator(image)]
            self.assertEqual(decoded, [[pal[v] for v in idx] for pal, idx in frames], (width, height, colours))

    def test_bad_input_is_refused(self):
        frames = self._frames(4, 4, 2)
        for args in ((frames[:1], 4, 4, 12), (frames, 4, 4, 0), (frames, 5, 4, 12)):
            with self.assertRaises(ValueError):
                capture.gif_bytes(*args)


if __name__ == "__main__":
    unittest.main()
