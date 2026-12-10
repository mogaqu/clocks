#!/usr/bin/env python3
"""ZVD-5 stream encoder: локальные палитры по GOP + умные ключевые кадры.

Чем отличается от ZVD-4 (zvd_stream_encoder.py):
- одна глобальная палитра на весь ролик заменена палитрами по GOP
  (6 секунд): тёмная сцена и светлая больше не делят 32 цвета пополам;
- первый кадр GOP — полноразмерный RGB PNG-ключ, остальные кадры GOP
  описываются дельтами в локальной палитре;
- внутри GOP вместо дорогого PNG на каждый второй кадр (как было при
  residue-trigger) сначала пробуется BLOCK-ключ в палитре GOP — он
  дешевле PNG, рисуется мгновенно прямоугольниками и не требует
  записи файла на часах; PNG остаётся последним средством;
- палитра едет в заголовке каждого ключевого чанка (INLINE_PNG/BLOCK),
  поэтому перемотка на любой ключ самодостаточна по цвету;
- нижняя полоса по умолчанию сохраняет чёткие субтитры: без сглаживания
  при подгонке, дизеринга, пропущенных изменений и снижения разрешения.

Формат ZVD5: фиксированный заголовок 152 байта (24 + 64*2, палитра
первого GOP + нулевой хвост), чанки как в ZVD4 плюс тип 6 = BLOCK
с заголовком палитры. INLINE_PNG (тип 5): [u16 palCount][палитра]
[u32 pngLen][PNG RGB8]. Плеер 1.1.0 читает и старые ZVD4 файлы.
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
except ModuleNotFoundError:  # imported as encoder.zvd5_stream_encoder in tests
    from . import zvd_encoder_v5 as core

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
        if ctype in (1, 2, 6):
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
    # Keep neutral ink/antialias colors available even in colorful scenes.
    neutrals = [(0, 0, 0), (96, 96, 96), (192, 192, 192), (255, 255, 255)] if protected and colors >= 8 else []
    rgbs, _ = core.build_palette(
        iter(frames), width, height, colors - len(neutrals),
        max_samples=48, kmeans_iters=kmeans_iters, boost=2,
        boost_mask_fn=(lambda sample_h: max(0, min(sample_h - 1, detail_start // 2))) if protected else None,
    )
    rgbs = list(rgbs) + neutrals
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
            writer.chunk(core.CHUNK_DELTA, overlay)
            last_overlay = overlay
            continue

        # Store the least expensive full-size PNG. The second candidate
        # averages only the upper rows, leaving the subtitle rows intact.
        png = png_bytes_from_idx(idx, palette)
        key = idx
        if detail_start:
            blocks, _, _ = core.blockify(idx, 2, len(palette), palette, args.block)
            soft_key = np.repeat(np.repeat(blocks, 2, axis=0), 2, axis=1)
            soft_key[detail_start:] = idx[detail_start:]
            soft_png = png_bytes_from_idx(soft_key, palette)
            if len(soft_png) < len(png):
                png, key = soft_png, soft_key
        writer.chunk(core.CHUNK_INLINE_PNG, pal_head + struct.pack("<I", len(png)) + png)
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
        first_rgb = np.asarray(frames[0])
        png = png_bytes(first_rgb)
        if protected:
            # The PNG background can contain colors outside the GOP palette.
            # Track the actual RGB565 pixels until a frame repaints them.
            raw_key_band = first_rgb[detail_start:] & rgb565_mask
    else:
        png = png_bytes_from_idx(idx_frames[0], pal888)
    writer._last_rects = 0
    writer.chunk(5, pal_head + struct.pack("<I", len(png)) + png)
    base = idx_frames[0]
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
            writer.chunk(core.CHUNK_DELTA, payload)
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
            png = png_bytes_from_idx(idx, pal888)
            base = idx
            blocks, _, _ = core.blockify(idx, 2, len(pal888), pal888, args.block)
            soft_png = png_bytes_from_idx(blocks, pal888)
            if len(soft_png) < len(png):
                png = soft_png
                base = np.repeat(np.repeat(blocks, 2, axis=0), 2, axis=1)
            writer._last_rects = 0
            writer.chunk(5, pal_head + struct.pack("<I", len(png)) + png)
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
    parser.add_argument("--exact-keys", action="store_true", help="GOP key = exact RGB frame (larger)")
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


if __name__ == "__main__":
    main()
