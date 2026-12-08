import struct
import tempfile
import unittest
from pathlib import Path

from server.app.zvd import ZvdFormatError, inspect_zvd


PNG_SIG = b"\x89PNG\r\n\x1a\n"


def write_minimal_inline_zvd(path: Path, png_signature: bytes = PNG_SIG):
    payload = struct.pack("<I", len(png_signature)) + png_signature
    header = bytearray(b"ZVD4")
    header += bytes([4, 1, 6, 0])
    header += struct.pack("<HH", 4, 4)
    header += struct.pack("<I", 1)
    header += struct.pack("<HH", 8, 1)
    header += struct.pack("<I", len(payload))
    header += struct.pack("<H", 0xFFFF)
    assert len(header) == 26
    path.write_bytes(bytes(header) + bytes([5]) + len(payload).to_bytes(3, "little") + payload)


class InspectZvdTests(unittest.TestCase):
    def test_accepts_single_frame_inline_key(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "valid.zvd"
            write_minimal_inline_zvd(path)
            info = inspect_zvd(path)
            self.assertEqual(info["width"], 4)
            self.assertEqual(info["height"], 4)
            self.assertEqual(info["frames"], 1)
            self.assertEqual(info["inlinePngChunks"], 1)
            self.assertEqual(len(info["sha256"]), 64)

    def test_rejects_bad_inline_png_signature(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.zvd"
            write_minimal_inline_zvd(path, b"not-a-png")
            with self.assertRaises(ZvdFormatError):
                inspect_zvd(path)

    def test_rejects_truncated_chunk(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "truncated.zvd"
            write_minimal_inline_zvd(path)
            path.write_bytes(path.read_bytes()[:-1])
            with self.assertRaises(ZvdFormatError):
                inspect_zvd(path)


if __name__ == "__main__":
    unittest.main()
