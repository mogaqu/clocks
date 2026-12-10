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


SEGMENTED_BODY = bytes.fromhex(
    # tests/zvd5 fixture: rle_key, w=8 h=6 split=4 ub=2 (то же, что в тестах плеера)
    "0002040002020107010502020106010701000101010001010400020004010200")


class SegmentedKeyValidationTests(unittest.TestCase):
    def write_key_file(self, path: Path, body: bytes) -> None:
        palette = [0xF800, 0x001F]
        payload = struct.pack("<H", len(palette)) + b"".join(struct.pack("<H", v) for v in palette) + body
        header = bytearray(152)
        header[0:5] = b"ZVD5\x05"
        header[6] = 6  # fps
        struct.pack_into("<HH", header, 8, 8, 6)
        struct.pack_into("<I", header, 12, 1)
        struct.pack_into("<HH", header, 16, 0, 2)
        struct.pack_into("<I", header, 20, len(payload))
        struct.pack_into("<HH", header, 24, 0xF800, 0x001F)
        chunk = bytes([6]) + len(payload).to_bytes(3, "little") + payload
        path.write_bytes(bytes(header) + chunk)

    def test_valid_segmented_key_is_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key.zvd"
            self.write_key_file(path, SEGMENTED_BODY)
            self.assertEqual(inspect_zvd(path)["frames"], 1)

    def test_segmented_key_with_bad_block_size_is_rejected(self):
        body = bytearray(SEGMENTED_BODY)
        body[1] = 3  # 8 % 3 != 0
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key.zvd"
            self.write_key_file(path, bytes(body))
            with self.assertRaises(ZvdFormatError):
                inspect_zvd(path)

    def test_segmented_key_with_split_beyond_frame_is_rejected(self):
        body = bytearray(SEGMENTED_BODY)
        body[2], body[3] = 0xFC, 0x00  # split = 252 > height 6
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key.zvd"
            self.write_key_file(path, bytes(body))
            with self.assertRaises(ZvdFormatError):
                inspect_zvd(path)
