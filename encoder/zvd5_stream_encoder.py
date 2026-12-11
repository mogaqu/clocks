#!/usr/bin/env python3
"""ZVD-5 stream encoder: локальные палитры по GOP + умные ключевые кадры.

Чем отличается от ZVD-4 (zvd_stream_encoder.py):
- одна глобальная палитра на весь ролик заменена палитрами по GOP
  (6 секунд): тёмная сцена и светлая больше не делят 32 цвета пополам;
- первый кадр GOP — полный ключ, остальные кадры GOP описываются дельтами
  в локальной палитре;
- ключ — RLE по индексам палитры GOP (тип 6, сегментированный), без PNG:
  часы рисуют его прямоугольниками на канвасе и не держат картинок в памяти
  (PNG-ключи копились в памяти часов, см. README). Полоса субтитров всегда
  по пикселю, верх уплотняется, только если не укладывается в --key-runs;
- палитра едет в заголовке каждого ключевого чанка, поэтому перемотка на
  любой ключ самодостаточна по цвету;
- нижняя полоса по умолчанию сохраняет чёткие субтитры: без сглаживания
  при подгонке, дизеринга, пропущенных изменений и снижения разрешения.

1.2.4: ключи и дельты по умолчанию пишутся компактными чанками типов 8 и 7
(адаптивный range-кодер, см. zvd_rc.py): тот же кадр на часах, файл в 2.5-2.8
раза меньше. --legacy-ops возвращает типы 6 и 1 (плоский RLE).

Формат ZVD5: фиксированный заголовок 152 байта (24 + 64*2, палитра
первого GOP + нулевой хвост), чанки как в ZVD4 плюс тип 6 = BLOCK
с заголовком палитры [u16 palCount][палитра]. Тело типа 6 либо обычный
блок [cw][ch][ops], либо сегментированный полный ключ [0][ub][u16 split]
[ops верха на сетке ub][ops полосы 1x1]. INLINE_PNG (тип 5) — только для
--exact-keys (legacy, картинки на часах).
"""
from __future__ import annotations

import argparse
import os
import struct
import zlib
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

import numpy as np
from PIL import Image

try:
    import zvd_encoder_v5 as core
    import zvd_rc as rcodec
except ModuleNotFoundError:  # imported as encoder.zvd5_stream_encoder in tests
    from . import zvd_encoder_v5 as core
    from . import zvd_rc as rcodec

try:
    import cv2

    cv2.setNumThreads(1)
except Exception:
    pass

HEADER_SIZE = 24 + 64 * 2  # фиксированный заголовок ZVD5
DEFAULT_SUBTITLE_BAND_PCT = 20


def subtitle_start(height, args):
    percent = getattr(args, "subtitle_band_pct", DEFAULT_SUBTITLE_BAND_PCT)
    if percent == 0:
        return height
    lift = min(getattr(args, "subs_lift", 0), height // 4) if getattr(args, "keep_subs", True) else 0
    return (height - max(0, lift)) * (100 - percent) // 100


def png_bytes(rgb_arr: np.ndarray) -> bytes:
    """RGB8 PNG в памяти (тот же фильтр-перебор, что в write_pal_png)."""
    rgb = np.ascontiguousarray(rgb_arr, dtype=np.uint8)
    h, w, _ = rgb.shape
    best = None
    for raw in core._png_rgb_scanlines(rgb, try_filters=True, adaptive=True):
        idat = zlib.compress(raw, 9)
        if best is None or len(idat) < len(best):
            best = idat
    out = bytearray(b"\x89PNG\r\n\x1a\n")
    out += core._png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    out += core._png_chunk(b"IDAT", best)
    out += core._png_chunk(b"IEND", b"")
    return bytes(out)


def png_bytes_from_idx(idx, pal888) -> bytes:
    pal = np.asarray(pal888, dtype=np.uint8)
    rgb = pal[np.clip(np.asarray(idx), 0, len(pal) - 1)]
    return png_bytes(rgb)


def palette_header(pal565) -> bytes:
    return struct.pack("<H", len(pal565)) + struct.pack("<%dH" % len(pal565), *pal565)


DEFAULT_KEY_RUNS = 2000        # сколько прямоугольников можно на верх ключа
KEY_UPPER_BLOCKS = (1, 2, 4, 8)  # ub верхней части ключа: пиксели, затем грубее


def key_run_budget(args) -> int:
    return int(getattr(args, "key_runs", DEFAULT_KEY_RUNS))


def rle_key(idx, split, palette, pal_head, budget, rc=False):
    """Полный ключевой кадр без PNG: сегментированный чанк типа 6.

    Тело: [0][ub][u16 split] + ops верхней части (сетка ub x ub, строки
    [0, split)) + ops полосы субтитров (по пикселю, строки [split, H)).
    Верх берётся самым мелким ub из KEY_UPPER_BLOCKS, при котором его
    прямоугольников не больше budget; если ни один не влезает — самый
    грубый. Полоса всегда точная.

    rc=True пишет тот же ключ чанком типа 8 (range-кодер, см. zvd_rc.py) —
    в 2-3 раза короче, картинка на часах та же; иначе тип 6 (плоский RLE).

    Возвращает (payload, shown, ub, rects): shown — то, что увидят часы;
    дельты следующих кадров строятся относительно него.
    """
    th, tw = idx.shape
    split = max(0, min(th, int(split)))
    upper = None
    for ub in KEY_UPPER_BLOCKS:
        if tw % ub or split % ub:
            continue
        if split == 0:
            grid = np.zeros((0, tw), dtype=np.uint8)
        elif ub == 1:
            grid = np.ascontiguousarray(idx[:split], dtype=np.uint8)
        else:
            grid = core.blockify(idx[:split], ub, len(palette), palette, "avg")[0]
        ops_up, rects_up = core.pack_block_ops(grid, grid.shape[1], grid.shape[0])
        upper = (ub, grid, bytes(ops_up), rects_up)
        if rects_up <= budget:
            break
    ub, grid, ops_up, rects_up = upper

    band = np.ascontiguousarray(idx[split:], dtype=np.uint8)
    ops_band, rects_band = b"", 0
    if band.shape[0]:
        packed, rects_band = core.pack_block_ops(band, tw, band.shape[0])
        ops_band = bytes(packed)

    shown_up = grid if ub == 1 else np.repeat(np.repeat(grid, ub, axis=0), ub, axis=1)
    shown = np.vstack([shown_up, band]) if band.shape[0] else shown_up
    if rc:
        payload = pal_head + rcodec.key_body(ub, split, grid, band, len(palette))
    else:
        payload = pal_head + bytes([0, ub]) + struct.pack("<H", split) + ops_up + ops_band
    return payload, np.ascontiguousarray(shown, dtype=np.uint8), ub, rects_up + rects_band


def decode_segmented_key(body: bytes, w: int, h: int) -> np.ndarray:
    """Эталонный разбор тела полного ключа (после заголовка палитры)."""
    if len(body) < 4 or body[0] != 0:
        raise ValueError("не сегментированный ключ")
    ub, split = body[1], body[2] | (body[3] << 8)
    if ub < 1 or w % ub or split % ub or split > h:
        raise ValueError("битая сетка ключа")
    out = np.zeros((h, w), dtype=np.uint8)
    q = 4

    def next_op():
        nonlocal q
        if q + 1 >= len(body):
            raise ValueError("ключ обрывается")
        cnt, color = body[q], body[q + 1]
        q += 2
        return cnt, color

    cols = w // ub
    up_total = cols * (split // ub)
    pos = 0
    while pos < up_total:
        cnt, color = next_op()
        left = cnt
        while left > 0 and pos < up_total:
            col, row = pos % cols, pos // cols
            line = min(cols - col, left)
            out[row * ub:(row + 1) * ub, col * ub:(col + line) * ub] = color
            pos += line
            left -= line
    band_total = w * (h - split)
    pos = 0
    while pos < band_total:
        cnt, color = next_op()
        left = cnt
        while left > 0 and pos < band_total:
            col, row = pos % w, pos // w
            line = min(w - col, left)
            out[split + row, col:col + line] = color
            pos += line
            left -= line
    return out


def use_rc(args) -> bool:
    """Компактные чанки 7/8 по умолчанию; --legacy-ops возвращает типы 1/6."""
    return not getattr(args, "legacy_ops", False)


def emit_delta(writer, payload, args, width, height, palette_count):
    """Пишет дельту: тип 7 (rc) или тип 1 (плоские ops)."""
    if use_rc(args):
        writer.chunk(rcodec.CHUNK_DELTA_RC,
                     rcodec.delta_to_rc(payload, width, height, palette_count))
    else:
        writer.chunk(core.CHUNK_DELTA, payload)


def emit_rle_key(writer, payload, ub, rects, ctype=6):
    """Пишет ключ типа 6; его прямоугольники не идут в maxRects заголовка:
    часы рисуют ключ на канвасе, пул виджетов нужен только дельтам."""
    writer._last_rects = 0
    writer.chunk(ctype, payload)
    st = writer.stats
    st["keys"] = st.get("keys", 0) + 1
    st["key_runs_max"] = max(st.get("key_runs_max", 0), rects)
    hist = st.setdefault("key_ub", {})
    hist[ub] = hist.get(ub, 0) + 1


class Writer5:
    """Минималистичный писатель ZVD5: заголовок фиксированного размера
    дописывается в конце одним seek'ом в начало."""

    def __init__(self, path: Path):
        self.f = open(path, "wb")
        self.f.write(b"\x00" * HEADER_SIZE)
        self.stats = {"rects_max": 0, "chunk_max": 0}
        self._last_rects = 0

    def chunk(self, ctype: int, payload: bytes = b"") -> None:
        size = len(payload)
        self.f.write(bytes([ctype, size & 255, (size >> 8) & 255, (size >> 16) & 255]))
        if size:
            self.f.write(payload)
        self.stats["chunk_max"] = max(self.stats["chunk_max"], size)
        if ctype in (1, 2, 6, 7):
            self.stats["rects_max"] = max(self.stats["rects_max"], self._last_rects)

    def finish(self, w, h, fps, frames, first_pal565, *, overlay_deltas=False) -> None:
        self.f.seek(0)
        hdr = bytearray()
        hdr += b"ZVD5"
        hdr += bytes([5, 1, min(255, fps), int(overlay_deltas)])
        hdr += struct.pack("<HH", w, h)
        hdr += struct.pack("<I", frames)
        hdr += struct.pack("<HH", self.stats["rects_max"], len(first_pal565))
        hdr += struct.pack("<I", self.stats["chunk_max"])
        assert len(hdr) == 24
        self.f.write(bytes(hdr))
        self.f.write(struct.pack("<%dH" % len(first_pal565), *first_pal565))
        self.f.write(b"\x00" * (HEADER_SIZE - 24 - 2 * len(first_pal565)))
        self.f.close()


def fitted_frames(path: str, args, tw: int, th: int):
    is_gif = path.lower().endswith(".gif")
    source = core.iter_gif(path, args.fps) if is_gif else core.iter_video(path, args.fps)
    for i, frame in enumerate(source):
        if args.limit and i >= args.limit:
            break
        yield core.fit_to_target(
            frame,
            tw,
            th,
            args.keep_subs,
            args.subs_lift,
            args.subs_trim,
            args.sharp,
            detail_start=subtitle_start(th, args),
        )


def build_local_palette(frames, colors: int, kmeans_iters: int, detail_start=None):
    """GOP palette with extra weight on the subtitle band.

    core.build_palette itself weights the subtitle rows (boost_mask_fn), so the
    band is no longer blended as a separate pasted tile: the exact rows line up
    with the frame and k-means gets more sample pixels there.
    """
    width, height = frames[0].size
    if detail_start is None:
        detail_start = height * (100 - DEFAULT_SUBTITLE_BAND_PCT) // 100
    protected = detail_start < height
    # build_palette берёт каждый 2-й пиксель (a[::2,::2]) и весу требует
    # row уже в его масштабе
    rgbs, _ = core.build_palette(
        iter(frames), width, height, colors,
        max_samples=48, kmeans_iters=kmeans_iters, boost=2,
        boost_mask_fn=(lambda sample_h: max(0, min(sample_h - 1, detail_start // 2))) if protected else None,
    )
    pal565_all, snapped = core.snap_to_rgb565(rgbs)
    if protected:
        rgbs = snapped
    seen = set()
    pal888, pal565 = [], []
    for rgb, value in zip(rgbs, pal565_all):
        if value not in seen:
            seen.add(value)
            pal888.append(rgb)
            pal565.append(value)
    return pal888, pal565


def encode_overlays(frames, key, raw_key_band, pal_rgb565, palette, pal_head,
                    dist_lut, writer, args, detail_start):
    """Encode replacement overlays on an immutable PNG until a new key."""
    residue_limit = max(200, int(key.size * args.residue_pct / 100.0))
    last_overlay = b"\x00"
    for idx in frames:
        dist = dist_lut[idx, key]
        band_changes = idx[detail_start:] != key[detail_start:]
        if raw_key_band is not None:
            band_changes = (pal_rgb565[idx[detail_start:]] != raw_key_band).any(axis=2)

        overlay = None
        significant = dist > args.diff_thresh
        significant[detail_start:] = band_changes
        if np.count_nonzero(significant) <= key.size * 0.55:
            for multiplier in (1.0, 1.7, 2.9, 5.0, 8.0, 13.0):
                mask = core.remove_isolated(core.remove_isolated(dist > args.diff_thresh * multiplier))
                mask[detail_start:] = band_changes
                if np.count_nonzero(significant & ~mask) > residue_limit:
                    break
                parts, rects = core.build_delta_parts(idx, mask, args)
                if rects <= args.max_rects:
                    overlay = core.delta_payload(parts)
                    break

        if overlay == last_overlay:
            writer.chunk(core.CHUNK_EMPTY)
            continue
        if overlay is not None:
            writer._last_rects = rects
            emit_delta(writer, overlay, args, key.shape[1], key.shape[0], len(palette))
            last_overlay = overlay
            continue

        # Полный ключ без PNG: верх уплотняется по бюджету, полоса точная.
        payload, key, ub, rects = rle_key(idx, detail_start, palette, pal_head,
                                          key_run_budget(args), rc=use_rc(args))
        emit_rle_key(writer, payload, ub, rects, 8 if use_rc(args) else 6)
        last_overlay = b"\x00"
        raw_key_band = None


def encode_gop(frames, writer: Writer5, args, tw: int, th: int):
    """Кодирует один GOP; возвращает палитру GOP (RGB565 список)."""
    detail_start = subtitle_start(th, args)
    protected = detail_start < th
    pal888, pal565 = build_local_palette(frames, args.colors, args.kmeans, detail_start)
    pal_img = core.make_palette_img(pal888)
    dist_lut = core.make_dist_lut(pal888)
    pal_head = palette_header(pal565)
    idx_frames = []
    for frame in frames:
        idx = core.quantize_frame(frame, pal_img, tw, th, args.dither)
        if protected and args.dither != "off":
            band = frame.crop((0, detail_start, tw, th))
            idx[detail_start:] = core.quantize_frame(band, pal_img, tw, th - detail_start)
        idx_frames.append(idx)

    # Первый кадр GOP — RGB-ключ. По умолчанию квантованный в палитру GOP
    # (плоские цвета жмутся в разы лучше точного RGB с градиентами/шумом,
    # а дельты всё равно идут в квантованном пространстве); --exact-keys
    # пишет точный кадр оригинала ценой +50% к размеру файла.
    raw_key_band = None
    rgb565_mask = np.array([248, 252, 248], dtype=np.uint8)
    pal_rgb565 = np.asarray(pal888, dtype=np.uint8) & rgb565_mask
    if getattr(args, 'exact_keys', False):
        # legacy: точный RGB PNG — картинка на часах, растёт в памяти (README)
        first_rgb = np.asarray(frames[0])
        png = png_bytes(first_rgb)
        if protected:
            # The PNG background can contain colors outside the GOP palette.
            # Track the actual RGB565 pixels until a frame repaints them.
            raw_key_band = first_rgb[detail_start:] & rgb565_mask
        writer._last_rects = 0
        writer.chunk(5, pal_head + struct.pack("<I", len(png)) + png)
        base = idx_frames[0]
    else:
        payload, base, ub, rects = rle_key(idx_frames[0], detail_start, pal888,
                                           pal_head, key_run_budget(args), rc=use_rc(args))
        emit_rle_key(writer, payload, ub, rects, 8 if use_rc(args) else 6)
    if protected:
        encode_overlays(idx_frames[1:], base, raw_key_band, pal_rgb565, pal888, pal_head,
                        dist_lut, writer, args, detail_start)
        return pal565

    frames_since_key = 0
    residue_limit = max(200, int(tw * th * (args.residue_pct / 100.0)))

    for i in range(1, len(frames)):
        idx = idx_frames[i]
        dist = dist_lut[idx, base]
        mask = core.remove_isolated(core.remove_isolated(dist > args.diff_thresh))
        if not mask.any():
            writer._last_rects = 0
            writer.chunk(core.CHUNK_EMPTY)
            frames_since_key += 1
            continue

        emitted = False
        # Склейка сцены: дельта по старому кадру даст «призрак» на 1-2 кадра
        # даже при терпимом residue — сразу идём в ключевые кадры.
        force_key = (int(mask.sum()) / float(mask.size)) > 0.55
        for mult in (1.0, 1.7, 2.9, 5.0, 8.0, 13.0) if not force_key else ():
            mm = core.remove_isolated(
                core.remove_isolated(dist > (args.diff_thresh * mult))
            )
            if not mm.any():
                writer._last_rects = 0
                writer.chunk(core.CHUNK_EMPTY)
                frames_since_key += 1
                emitted = True
                break
            parts, rects = core.build_delta_parts(idx, mm, args)
            if rects > args.max_rects:
                continue
            # остаток после дельты: добавляем связные куски, если влезают
            resid = (dist > args.diff_thresh) & ~mm
            for minlen in (1, 2, 4, 7):
                if not resid.any():
                    break
                coherent = core.coherent_mask(resid, minlen)
                if not coherent.any():
                    continue
                p2, r2 = core.build_delta_parts(idx, mm | coherent, args)
                if r2 <= args.max_rects:
                    parts, rects, mm = p2, r2, mm | coherent
                    break
            simulated = base.copy()
            simulated[mm] = idx[mm]
            residue = int((dist_lut[idx, simulated] > args.diff_thresh).sum())
            if residue > residue_limit and frames_since_key >= 2:
                break  # дельта слишком дырявая — ниже BLOCK/PNG
            payload = core.delta_payload(parts)
            writer._last_rects = rects
            emit_delta(writer, payload, args, tw, th, len(pal888))
            base = simulated
            frames_since_key += 1
            emitted = True
            break
        if emitted:
            continue

        best_block = None
        for block_size in (2, 4, 8):
            blocks, gw, gh = core.blockify(idx, block_size, len(pal888), pal888, args.block)
            up = np.repeat(np.repeat(blocks, block_size, axis=0), block_size, axis=1)
            visible = np.zeros_like(idx)
            visible[: up.shape[0], : up.shape[1]] = up
            if float(dist_lut[idx, visible].mean()) > args.block_err:
                continue
            ops, rects = core.pack_block_ops(blocks, gw, gh)
            if rects <= args.max_rects:
                payload = pal_head + bytes([block_size, block_size]) + bytes(ops)
                best_block = (payload, rects, visible)
                break

        if best_block is not None:
            writer._last_rects = best_block[1]
            writer.chunk(6, best_block[0])
            base = best_block[2]
        else:
            payload, base, ub, rects = rle_key(idx, th, pal888, pal_head,
                                               key_run_budget(args), rc=use_rc(args))
            emit_rle_key(writer, payload, ub, rects, 8 if use_rc(args) else 6)
        frames_since_key = 0

    return pal565


def main() -> None:
    parser = argparse.ArgumentParser(description="ZVD-5 stream encoder (GOP palettes)")
    parser.add_argument("input")
    parser.add_argument("-o", "--out", required=True, help="output prefix; writes PREFIX.zvd")
    parser.add_argument("--fps", type=int, default=6)
    parser.add_argument("--w", type=int, default=240)
    parser.add_argument("--h", type=int, default=160)
    parser.add_argument("--colors", type=int, default=64, choices=[2, 4, 8, 16, 32, 48, 64])
    parser.add_argument("--gop", type=int, default=36, help="frames per GOP (palette refresh)")
    parser.add_argument("--dither", choices=["off", "fs", "bayer"], default="off")
    parser.add_argument("--kmeans", type=int, default=3)
    parser.add_argument("--max-rects", type=int, default=520)
    parser.add_argument("--regions", type=int, default=6)
    parser.add_argument("--band-gap", type=int, default=3)
    parser.add_argument("--diff-thresh", type=float, default=32.0)
    parser.add_argument("--residue-pct", type=float, default=4.5)
    parser.add_argument("--block-err", type=float, default=20.0, help="max mean palette distance for BLOCK keys")
    parser.add_argument("--block", choices=["avg", "mode"], default="avg")
    parser.add_argument("--exact-keys", action="store_true",
                        help="legacy: ключи как точные RGB PNG (картинки на часах, растут в памяти)")
    parser.add_argument("--key-runs", type=int, default=DEFAULT_KEY_RUNS,
                        help="сколько прямоугольников можно на верх ключевого кадра на часах "
                             "(меньше — грубее верх, дешевле ключ)")
    parser.add_argument("--legacy-ops", action="store_true",
                        help="старые чанки 1/6 (плоский RLE, 2-3 раза больше). По умолчанию — "
                             "компактные 7/8 (range-кодер), для них нужен плеер 1.2.4+")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--subtitle-band-pct", type=int, default=DEFAULT_SUBTITLE_BAND_PCT,
                        help="preserve fine detail in this bottom percentage of the output frame (0 disables)")
    parser.add_argument("--subs-lift", type=int, default=0)
    parser.add_argument("--subs-trim", type=int, default=0)
    parser.add_argument("--no-subs-crop", dest="keep_subs", action="store_false", default=True)
    parser.add_argument("--sharp", action="store_true")
    args = parser.parse_args()

    if args.fps < 1 or args.fps > 12:
        parser.error("--fps must be in the range 1..12 for watch playback")
    if not 0 <= args.subtitle_band_pct <= 100:
        parser.error("--subtitle-band-pct must be in the range 0..100")
    if args.max_rects < 16 or args.max_rects > 576:
        parser.error("--max-rects must be in the range 16..576")
    args.regions = max(1, min(8, args.regions))
    args.gop = max(6, args.gop)
    tw = (args.w // 4) * 4
    th = (args.h // 4) * 4
    if tw < 16 or th < 16:
        parser.error("target dimensions must be at least 16x16")

    output = str(Path(args.out).with_suffix(""))
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    zvd_path = output + ".zvd"

    print("[1/2] Streaming GOPs: %dx%d @%dfps, %d colors/GOP, GOP=%d, dither=%s"
          % (tw, th, args.fps, args.colors, args.gop, args.dither))
    source = fitted_frames(args.input, args, tw, th)
    writer = Writer5(Path(zvd_path))
    total = 0
    first_pal565 = None
    try:
        while True:
            gop = []
            for _ in range(args.gop):
                try:
                    gop.append(next(source))
                except StopIteration:
                    break
            if not gop:
                break
            pal565 = encode_gop(gop, writer, args, tw, th)
            if first_pal565 is None:
                first_pal565 = pal565
            total += len(gop)
            if total % (args.gop * 10) < args.gop:
                print("     encoded %d frames" % total)
        if total == 0:
            raise RuntimeError("No frames were encoded")
        writer.finish(tw, th, args.fps, total, first_pal565, overlay_deltas=bool(args.subtitle_band_pct))
    finally:
        if not writer.f.closed:
            writer.f.close()

    size = Path(zvd_path).stat().st_size
    print("[2/2] Complete: %d frames, %.2f MiB, ZVD-5" % (total, size / 1048576.0))
    print("     maxRects=%d, maxChunk=%d bytes" % (writer.stats["rects_max"], writer.stats["chunk_max"]))
    keys = writer.stats.get("keys", 0)
    if keys:
        print("     ключей: %d (ub: %s), макс. прямоугольников на ключ: %d"
              % (keys, dict(sorted(writer.stats.get("key_ub", {}).items())),
                 writer.stats.get("key_runs_max", 0)))


if __name__ == "__main__":
    main()
