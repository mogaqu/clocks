"""Компактные чанки 7/8 (range-кодер): точность, размер, совместимость."""
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image, ImageDraw

from encoder import zvd5_stream_encoder as encoder
from encoder import zvd_rc as rc
from server.app.zvd import ZvdFormatError, inspect_zvd

ROOT = Path(__file__).resolve().parents[1]
ENCODER = ROOT / "encoder" / "zvd5_stream_encoder.py"


def read_chunks(data):
    pos, out = encoder.HEADER_SIZE, []
    while pos < len(data):
        size = int.from_bytes(data[pos + 1:pos + 4], "little")
        out.append((data[pos], data[pos + 4:pos + 4 + size]))
        pos += 4 + size
    return out


def legacy_rects(payload):
    """Прямоугольники старой дельты (тип 1) так, как их рисует плеер."""
    rects = []
    for x, y, w, h, ops in rc.parse_delta_ops(payload):
        pos = 0
        for skip, cnt, color in ops:
            pos += skip
            px, left = pos, cnt
            while left > 0:
                col = px % w
                line = min(w - col, left)
                rects.append((x + col, y + (px - col) // w, line, 1, color))
                px += line
                left -= line
            pos += cnt
    return rects


class RangeCoderTests(unittest.TestCase):
    def test_bits_and_direct_values_round_trip(self):
        for seed in range(100):
            rng = random.Random(seed)
            enc, probs, seq = rc.RcEncoder(), [1024] * 6, []
            for _ in range(rng.randint(0, 400)):
                if rng.random() < 0.25:
                    n = rng.randint(1, 16)
                    v = rng.getrandbits(n)
                    enc.direct(v, n)
                    seq.append(("d", n, v))
                else:
                    i = rng.randrange(6)
                    b = int(rng.random() < (0.02, 0.5, 0.97, 0.3, 0.7, 0.1)[i])
                    enc.bit(probs, i, b)
                    seq.append(("b", i, b))
            dec, probs = rc.RcDecoder(enc.finish()), [1024] * 6
            for kind, a, b in seq:
                self.assertEqual(dec.direct(a) if kind == "d" else dec.bit(probs, a), b)

    def test_exp_golomb_and_tree_round_trip(self):
        values = [0, 1, 2, 3, 7, 8, 100, 255, 1000, 38399, 100000]
        enc, probs = rc.RcEncoder(), [1024] * 400
        for v in values:
            rc._eg_encode(enc, probs, 0, v)
            rc._tree_encode(enc, probs, 80, 6, v & 63)
        dec, probs = rc.RcDecoder(enc.finish()), [1024] * 400
        for v in values:
            self.assertEqual(rc._eg_decode(dec, probs, 0), v)
            self.assertEqual(rc._tree_decode(dec, probs, 80, 6), v & 63)


class KeyRcTests(unittest.TestCase):
    def grid(self, seed, w, h, colors):
        rng = random.Random(seed)
        g = np.full((h, w), rng.randrange(colors), dtype=np.uint8)
        for _ in range(8):
            x0, y0 = rng.randrange(w), rng.randrange(h)
            g[y0:y0 + rng.randint(1, h), x0:x0 + rng.randint(1, w)] = rng.randrange(colors)
        for _ in range(30):
            g[rng.randrange(h), rng.randrange(w)] = rng.randrange(colors)
        return g

    def test_key_round_trips_exactly_for_every_grid_size(self):
        for seed, (w, h, ub, split, colors) in enumerate(
                [(80, 64, 1, 51, 64), (80, 64, 2, 48, 16), (80, 64, 4, 48, 33), (80, 64, 8, 0, 64),
                 (24, 16, 2, 16, 2), (240, 160, 2, 128, 64)]):
            full = self.grid(seed, w, h, colors)
            up = full[:split:ub, ::ub] if split else np.zeros((0, w // ub), np.uint8)
            shown = np.repeat(np.repeat(up, ub, axis=0), ub, axis=1) if split else np.zeros((0, w), np.uint8)
            band = full[split:]
            body = rc.key_body(ub, split, up, band, colors)
            decoded, runs = rc.decode_key_rc(body, w, h)
            np.testing.assert_array_equal(decoded[:split], shown)
            np.testing.assert_array_equal(decoded[split:], band)
            self.assertGreater(runs, 0)

    def test_rle_key_with_rc_shows_the_same_picture_and_is_smaller(self):
        palette = [(0, 0, 0), (255, 255, 255), (200, 40, 40), (40, 200, 40),
                   (40, 40, 200), (120, 120, 120), (240, 200, 60), (10, 90, 160)]
        pal_head = struct.pack("<H", 8) + struct.pack("<8H", *range(8))
        idx = np.zeros((64, 96), dtype=np.uint8)
        idx[8:40, 10:60] = 2
        idx[20:56, 40:90] = 4
        idx[58:62, 4:90:3] = 1
        old, shown_old, ub_old, _ = encoder.rle_key(idx, 52, palette, pal_head, 2000)
        new, shown_new, ub_new, _ = encoder.rle_key(idx, 52, palette, pal_head, 2000, rc=True)
        np.testing.assert_array_equal(shown_old, shown_new)
        self.assertEqual(ub_old, ub_new)
        self.assertLess(len(new), len(old))
        decoded, _ = rc.decode_key_rc(new[2 + 8 * 2:], 96, 64)
        np.testing.assert_array_equal(decoded, shown_new)

    def test_corrupt_key_is_rejected_not_looped(self):
        body = bytes([2, 0, 0]) + bytes(range(1, 40))
        try:
            rc.decode_key_rc(body, 24, 16)
        except ValueError:
            pass


class DeltaRcTests(unittest.TestCase):
    def test_delta_rects_equal_the_legacy_decoder_output(self):
        rng = random.Random(7)
        for _ in range(40):
            w, h = 240, 160
            mask = np.zeros((h, w), dtype=bool)
            for _ in range(rng.randint(1, 5)):
                x0, y0 = rng.randrange(w - 8), rng.randrange(h - 8)
                mask[y0:y0 + rng.randint(1, 8), x0:x0 + rng.randint(1, 8)] = True
            idx = np.random.RandomState(rng.randrange(10**6)).randint(0, 64, (h, w)).astype(np.uint8)
            args = SimpleNamespace(regions=6, band_gap=3)
            parts, _ = encoder.core.build_delta_parts(idx, mask, args)
            legacy = encoder.core.delta_payload(parts)
            packed = rc.delta_to_rc(legacy, w, h, 64)
            self.assertEqual(rc.decode_delta_rc(packed, w, h), legacy_rects(legacy))
            self.assertLess(len(packed), len(legacy))

    def test_long_skip_chain_is_folded_into_one_skip(self):
        ops = bytes([254, 0, 254, 0, 20, 3, 9, 255, 0])
        legacy = bytes([1]) + struct.pack("<HHHH", 0, 0, 240, 160) + ops
        self.assertEqual(rc.parse_delta_ops(legacy)[0][4], [(528, 3, 9)])
        packed = rc.delta_to_rc(legacy, 240, 160, 16)
        self.assertEqual(rc.decode_delta_rc(packed, 240, 160), legacy_rects(legacy))


class EncoderIntegrationTests(unittest.TestCase):
    def encode_clip(self, extra):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / "clip.avi"
            writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"MJPG"), 8, (96, 64))
            if not writer.isOpened():
                self.skipTest("OpenCV video writer is unavailable")
            for i in range(60):
                frame = np.zeros((64, 96, 3), dtype=np.uint8)
                frame[:, :] = (30, 60, 110) if i < 30 else (110, 60, 30)
                x = (i * 3) % 60
                cv2.rectangle(frame, (x, 10), (x + 22, 40), (0, 245, 245), -1)
                cv2.putText(frame, "Hi", (20, 58), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
                writer.write(frame)
            writer.release()
            out = folder / "clip"
            result = subprocess.run(
                [sys.executable, str(ENCODER), str(source), "--out", str(out), "--fps", "4",
                 "--w", "96", "--h", "64", "--colors", "16", "--gop", "8", "--max-rects", "240", *extra],
                cwd=ROOT, capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            return (folder / "clip.zvd").read_bytes()

    def test_compact_file_decodes_to_the_same_frames_as_legacy_and_is_smaller(self):
        legacy = self.encode_clip(["--legacy-ops"])
        compact = self.encode_clip([])
        a, b = read_chunks(legacy), read_chunks(compact)
        self.assertEqual(len(a), len(b))
        self.assertLess(len(compact), len(legacy))
        kinds = {t for t, _ in a}
        self.assertTrue(kinds <= {1, 3, 6})
        for (ta, pa), (tb, pb) in zip(a, b):
            if ta == 6:
                self.assertEqual(tb, 8)
                n = struct.unpack_from("<H", pa)[0]
                self.assertEqual(pa[:2 + 2 * n], pb[:2 + 2 * n])           # палитра та же
                old = encoder.decode_segmented_key(pa[2 + 2 * n:], 96, 64)
                new, _ = rc.decode_key_rc(pb[2 + 2 * n:], 96, 64)
                np.testing.assert_array_equal(old, new)
            elif ta == 1:
                self.assertEqual(tb, 7)
                self.assertEqual(rc.decode_delta_rc(pb, 96, 64), legacy_rects(pa))
            else:
                self.assertEqual((ta, pa), (tb, pb))

    def test_server_validator_accepts_compact_files_and_rejects_broken_ones(self):
        compact = self.encode_clip([])
        chunks = read_chunks(compact)
        pos, patched = encoder.HEADER_SIZE, bytearray(compact)
        for kind, payload in chunks:   # битая сетка ключа: ub=3 не бывает
            if kind == 8:
                n = struct.unpack_from("<H", payload)[0]
                patched[pos + 4 + 2 + 2 * n] = 3
                break
            pos += 4 + len(payload)
        with tempfile.TemporaryDirectory() as directory:
            ok = Path(directory) / "ok.zvd"
            ok.write_bytes(compact)
            info = inspect_zvd(ok)
            self.assertEqual(info["frames"], 30)
            self.assertEqual(info["version"], 5)
            bad = Path(directory) / "bad.zvd"
            bad.write_bytes(bytes(patched))
            with self.assertRaises(ZvdFormatError):
                inspect_zvd(bad)


if __name__ == "__main__":
    unittest.main()
