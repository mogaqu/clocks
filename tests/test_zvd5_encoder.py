import io
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageDraw

from encoder import zvd5_stream_encoder as encoder
from server.app.zvd import inspect_zvd

ROOT = Path(__file__).resolve().parents[1]
ENCODER = ROOT / "encoder" / "zvd5_stream_encoder.py"


class Zvd5EncoderTests(unittest.TestCase):
    def test_gop_palette_weights_bottom_fifth_for_subtitle_detail(self):
        frame = Image.new("RGB", (20, 20), (20, 30, 40))
        for y in range(16, 20):
            for x in range(4, 16):
                frame.putpixel((x, y), (245, 245, 245))
        captured = {}

        def capture_palette(frame_iter, width, height, colors, **kwargs):
            captured["frames"] = list(frame_iter)
            captured["kwargs"] = kwargs
            return [(0, 0, 0), (255, 255, 255)], None

        with patch.object(encoder.core, "build_palette", side_effect=capture_palette):
            encoder.build_local_palette([frame], 2, 0)

        # Кадры передаются как есть — строки палитры выровнены с кадром,
        # дубль-полоса больше не приклеивается внизу вразрез с рамкой.
        self.assertEqual(len(captured["frames"]), 1)
        np.testing.assert_array_equal(np.asarray(captured["frames"][0]), np.asarray(frame))
        # Вес субтитров теперь внутри выборки build_palette: row в масштабе
        # прореженного кадра (::2) = 16 // 2 = 8.
        mask_fn = captured["kwargs"].get("boost_mask_fn")
        self.assertIsNotNone(mask_fn)
        self.assertEqual(mask_fn(20), 8)

    def test_subtitle_rows_get_their_own_palette_colors(self):
        """Тонкие субтитры — доли процента кадра; палитра GOP должна держать
        их отдельный яркий цвет, а не сливаться с тёмным фоном."""
        background = (12, 14, 20)
        frames = []
        for i in range(6):
            frame = Image.new("RGB", (80, 64), background)
            if i % 2:
                ImageDraw.Draw(frame).rectangle([20, 56, 58, 62], fill=(250, 250, 250))
            frames.append(frame)

        def contrast(palette):
            return max(min(abs(r - 12), abs(g - 14), abs(b - 20)) for (r, g, b) in palette)

        with_band = encoder.build_local_palette(frames, 4, 1, detail_start=51)[0]
        without = encoder.build_local_palette(frames, 4, 1, detail_start=64)[0]
        self.assertGreaterEqual(contrast(with_band), contrast(without))
        self.assertGreater(contrast(with_band), 90)

    def test_subtitle_band_starts_above_padding(self):
        args = SimpleNamespace(subtitle_band_pct=20, subs_lift=40, keep_subs=True)
        self.assertEqual(encoder.subtitle_start(160, args), 96)
        args.keep_subs = False
        self.assertEqual(encoder.subtitle_start(160, args), 128)
        args.subtitle_band_pct = 0
        self.assertEqual(encoder.subtitle_start(160, args), 160)

    def test_overlay_reuses_unchanged_glyph_and_clears_removed_glyph(self):
        clear = Image.new("RGB", (80, 64), (0, 0, 0))
        glyph = clear.copy()
        glyph.putpixel((16, 55), (255, 255, 255))
        chunks = self.encode_protected([clear, glyph, glyph, clear, clear], max_rects=16)
        self.assertEqual([kind for kind, _ in chunks], [5, 1, 3, 1, 3])
        self.assertEqual(chunks[3][1], b"\x00")
        x, y, width, height = struct.unpack_from("<HHHH", chunks[1][1], 1)
        self.assertEqual((x, y, width, height), (16, 55, 1, 1))

    def test_overlay_overflow_rekeys_and_preserves_bottom_rows(self):
        clear = Image.new("RGB", (80, 64), (0, 0, 0))
        glyph = clear.copy()
        draw = ImageDraw.Draw(glyph)
        for x in range(1, 50, 2):
            draw.point((x, 55), fill=(255, 255, 255))
        chunks = self.encode_protected([clear, glyph, clear], max_rects=16)
        self.assertEqual([kind for kind, _ in chunks], [5, 5, 5])
        for (_, payload), frame in zip(chunks, (clear, glyph, clear)):
            count = struct.unpack_from("<H", payload)[0]
            with Image.open(io.BytesIO(payload[6 + count * 2:])) as key:
                self.assertEqual(key.size, frame.size)
                np.testing.assert_array_equal(np.asarray(key)[51:], np.asarray(frame)[51:])

    def encode_protected(self, frames, max_rects):
        args = SimpleNamespace(colors=2, kmeans=0, dither="off", diff_thresh=32,
                               residue_pct=4.5, max_rects=max_rects, regions=6, band_gap=3, block="avg")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.zvd"
            writer = encoder.Writer5(path)
            palette = encoder.encode_gop(frames, writer, args, 80, 64)
            writer.finish(80, 64, 6, len(frames), palette, overlay_deltas=True)
            data = path.read_bytes()
        self.assertEqual(data[7], 1)
        chunks = []
        pos = encoder.HEADER_SIZE
        while pos < len(data):
            kind = data[pos]
            size = int.from_bytes(data[pos + 1:pos + 4], "little")
            chunks.append((kind, data[pos + 4:pos + 4 + size]))
            pos += 4 + size
        return chunks

    def test_outputs_zvd5_with_gop_palettes_and_rgb_keys(self):
        with tempfile.TemporaryDirectory(prefix="wristvault-test5-") as directory:
            folder = Path(directory)
            source = folder / "synthetic.avi"
            output_prefix = folder / "test-video5"
            writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"MJPG"), 8, (80, 64))
            if not writer.isOpened():
                self.skipTest("OpenCV video writer is unavailable")
            for i in range(48):
                frame = np.zeros((64, 80, 3), dtype=np.uint8)
                frame[:, :] = (30, 60, 110)
                x = (i * 3) % 55
                cv2.rectangle(frame, (x, 12), (x + 20, 48), (0, 245, 245), -1)
                writer.write(frame)
            writer.release()

            result = subprocess.run(
                [
                    sys.executable,
                    str(ENCODER),
                    str(source),
                    "--out",
                    str(output_prefix),
                    "--fps",
                    "4",
                    "--w",
                    "80",
                    "--h",
                    "64",
                    "--colors",
                    "16",
                    "--gop",
                    "6",
                    "--dither",
                    "off",
                    "--max-rects",
                    "240",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            output = Path(str(output_prefix) + ".zvd")
            data = output.read_bytes()
            self.assertEqual(data[:4], b"ZVD5")
            self.assertEqual(data[7], 1)
            info = inspect_zvd(output)
            self.assertEqual(info["version"], 5)
            self.assertEqual(info["frames"], 24)
            self.assertGreater(info["inlinePngChunks"], 0)
            self.assertFalse(list(folder.glob("test-video5_kf*.png")))

            # first chunk: INLINE_PNG with GOP palette header + RGB8 PNG
            pos = 152
            chunk_type = data[pos]
            self.assertEqual(chunk_type, 5)
            pal_count = struct.unpack_from("<H", data, pos + 4)[0]
            self.assertGreater(pal_count, 0)
            png_off = pos + 4 + 2 + pal_count * 2 + 4
            self.assertEqual(data[png_off : png_off + 8], b"\x89PNG\r\n\x1a\n")
            bit_depth, color_type = struct.unpack_from(">BB", data, png_off + 24)
            self.assertEqual((bit_depth, color_type), (8, 2))  # RGB8, watch-friendly
