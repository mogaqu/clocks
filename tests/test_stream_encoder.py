import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from server.app.zvd import inspect_zvd

ROOT = Path(__file__).resolve().parents[1]
ENCODER = ROOT / "encoder" / "zvd_stream_encoder.py"


class StreamEncoderTests(unittest.TestCase):
    def test_outputs_self_contained_zvd_without_png_sidecars(self):
        with tempfile.TemporaryDirectory(prefix="wristvault-test-") as directory:
            folder = Path(directory)
            source = folder / "synthetic.avi"
            output_prefix = folder / "test-video"
            writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"MJPG"), 8, (80, 64))
            if not writer.isOpened():
                self.skipTest("OpenCV video writer is unavailable")
            for i in range(24):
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
                    "--samples",
                    "8",
                    "--colors",
                    "16",
                    "--max-rects",
                    "64",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            output = Path(str(output_prefix) + ".zvd")
            info = inspect_zvd(output)
            self.assertEqual(info["frames"], 12)
            self.assertGreater(info["inlinePngChunks"], 0)
            self.assertFalse(list(folder.glob("test-video_kf*.png")))


if __name__ == "__main__":
    unittest.main()
