"""Генерирует cool-project/tests/fixtures/rc-chunks.json для JS-теста декодера.

Фикстура: чанки типов 7/8, закодированные Python-энкодером (encoder/zvd_rc.py),
и прямоугольники, которые обязан выдать декодер на часах. Запуск из корня:

    python tests/gen_rc_fixture.py
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from encoder import zvd_rc as rc  # noqa: E402


def synthetic(rng: random.Random, w: int, h: int, colors: int, blobs: int) -> np.ndarray:
    grid = np.full((h, w), rng.randrange(colors), dtype=np.uint8)
    for _ in range(blobs):
        x0, y0 = rng.randrange(w), rng.randrange(h)
        x1, y1 = min(w, x0 + rng.randint(1, w // 2 + 1)), min(h, y0 + rng.randint(1, h // 2 + 1))
        grid[y0:y1, x0:x1] = rng.randrange(colors)
    noise = rng.randint(0, 40)
    for _ in range(noise):
        grid[rng.randrange(h), rng.randrange(w)] = rng.randrange(colors)
    return grid


def key_case(seed: int, w: int, h: int, ub: int, split: int, colors: int) -> dict:
    rng = random.Random(seed)
    up = synthetic(rng, w // ub, split // ub, colors, 6) if split else np.zeros((0, w // ub), np.uint8)
    band = synthetic(rng, w, h - split, colors, 4) if h - split else np.zeros((0, w), np.uint8)
    body = rc.key_body(ub, split, up, band, colors)
    rects = []
    for y in range(up.shape[0]):
        x = 0
        while x < up.shape[1]:
            e = x + 1
            while e < up.shape[1] and up[y, e] == up[y, x]:
                e += 1
            rects.append([x * ub, y * ub, (e - x) * ub, ub, int(up[y, x])])
            x = e
    for y in range(band.shape[0]):
        x = 0
        while x < band.shape[1]:
            e = x + 1
            while e < band.shape[1] and band[y, e] == band[y, x]:
                e += 1
            rects.append([x, split + y, e - x, 1, int(band[y, x])])
            x = e
    return {"w": w, "h": h, "colors": colors, "hex": body.hex(), "rects": rects}


def delta_case(seed: int, w: int, h: int, colors: int, regions: int) -> dict:
    rng = random.Random(seed)
    parts = []
    expected = []
    for _ in range(regions):
        bw, bh = rng.randint(1, w), rng.randint(1, h)
        bx, by = rng.randint(0, w - bw), rng.randint(0, h - bh)
        ops, pos, total = [], 0, bw * bh
        while True:
            skip = rng.choice([0, 0, 1, 2, 5, 17, 40, 300]) if rng.random() < 0.9 else rng.randint(0, 900)
            cnt = rng.choice([1, 1, 1, 2, 3, 9, 30])
            col = rng.randrange(colors)
            start = pos + skip
            col0 = start % bw
            if start >= total or col0 + cnt > bw:
                break
            ops.append((skip, cnt, col))
            expected.append([bx + col0, by + start // bw, cnt, 1, col])
            pos = start + cnt
        parts.append((bx, by, bw, bh, ops))
    body = rc.encode_delta_rc(parts, w, h, colors)
    assert [list(r) for r in rc.decode_delta_rc(body, w, h)] == expected
    return {"w": w, "h": h, "colors": colors, "hex": body.hex(), "rects": expected}


def main() -> None:
    out = {"keys": [], "deltas": []}
    for seed, (w, h, ub, split, colors) in enumerate([
        (240, 160, 2, 128, 64), (240, 160, 1, 128, 64), (240, 160, 4, 128, 37),
        (240, 160, 8, 0, 64), (96, 64, 2, 64, 5), (96, 64, 1, 0, 2), (24, 16, 2, 8, 16),
    ]):
        case = key_case(seed + 1, w, h, ub, split, colors)
        decoded, _ = rc.decode_key_rc(bytes.fromhex(case["hex"]), w, h)
        assert decoded.shape == (h, w)
        out["keys"].append(case)
    for seed, (w, h, colors, regions) in enumerate([
        (240, 160, 64, 4), (240, 160, 64, 1), (240, 160, 9, 6), (96, 64, 2, 2), (300, 200, 64, 3),
    ]):
        out["deltas"].append(delta_case(seed + 100, w, h, colors, regions))
    target = ROOT / "cool-project" / "tests" / "fixtures" / "rc-chunks.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(out), encoding="utf-8")
    print("written", target, target.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
