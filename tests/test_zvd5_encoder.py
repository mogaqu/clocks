import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from server.app.zvd import inspect_zvd

ROOT = Path(__file__).resolve().parents[1]
ENCODER = ROOT / "encoder" / "zvd5_stream_encoder.py"


class Zvd5EncoderTests(unittest.TestCase):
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
