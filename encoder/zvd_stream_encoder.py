#!/usr/bin/env python3
"""Low-memory, self-contained ZVD-4 encoder for long videos.

Unlike the legacy v5 CLI, this tool does not keep all decoded frames or all
quantized frames in RAM. It makes one pass for a small palette sample, then a
second pass that encodes one frame at a time. Key PNGs are embedded as type-5
chunks, so the resulting .zvd has no sidecar files.
"""
from __future__ import annotations

import argparse
import os
import random
import struct
from pathlib import Path

# Reduce OpenCV/BLAS worker pools before importing the encoder dependencies.
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

import numpy as np

try:
    import zvd_encoder_v5 as core
except ModuleNotFoundError:  # imported as encoder.zvd_stream_encoder in tests
    from . import zvd_encoder_v5 as core

try:
    import cv2
    cv2.setNumThreads(1)
except Exception:
    pass


class InlineZvdWriter(core.ZvdWriter):
    """Replace sidecar-index PNG chunks with inline PNG payloads."""

    def chunk(self, ctype: int, payload: bytes = b"") -> None:
        if ctype == core.CHUNK_PNG:
            if len(payload) != 2:
                raise ValueError("Malformed legacy PNG-index chunk")
            index = struct.unpack("<H", payload)[0]
            png_path = Path("%s_kf%03d.png" % (self.prefix, index))
            png_bytes = png_path.read_bytes()
            payload = struct.pack("<I", len(png_bytes)) + png_bytes
            ctype = core.CHUNK_INLINE_PNG
        elif ctype == core.CHUNK_PAN:
            raise ValueError("Panorama chunks are disabled in self-contained mode")
        super().chunk(ctype, payload)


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
        )


def reservoir_sample(path: str, args, tw: int, th: int):
    rng = random.Random(20261208)
    sample_limit = max(1, args.samples)
    samples = []
    seen = 0
    for frame in fitted_frames(path, args, tw, th):
        seen += 1
        if len(samples) < sample_limit:
            samples.append(frame.copy())
        else:
            slot = rng.randrange(seen)
            if slot < sample_limit:
                samples[slot] = frame.copy()
    if not samples:
        raise RuntimeError("No decodable video frames")
    return samples, seen


def add_png_key(writer, idx, pal888, stats_csv, budget, frame_no):
    png_index, png_size = writer.png_put(idx, pal888)
    writer._last_rects = 0
    writer.chunk(core.CHUNK_PNG, struct.pack("<H", png_index))
    if stats_csv:
        stats_csv.write("%d,png,%d,0,%d,\n" % (frame_no, 4 + 2, png_size))
    if budget is not None:
        budget.feed(png_size + 6)
    return png_size


def encode_frame(idx, writer, pal888, dist_lut, args, budget, state, stats_csv):
    """Encode one indexed frame while retaining only the current/base frames."""
    base = state["base"]
    prev_emit = state["prev_emit"]
    frames_since_png = state["frames_since_png"]
    frame_no = state["frames_done"]
    dth = args.diff_thresh if budget is None else budget.thresh()
    if prev_emit in ("soft", "block"):
        dth *= 0.7

    can_png = writer.png_cache.count < args.max_png
    if base is None:
        emit = "png"
    else:
        dist = dist_lut[idx, base]
        mask = dist > dth
        mask = core.remove_isolated(core.remove_isolated(mask))
        changed = int(mask.sum())
        ratio = changed / float(mask.size)

        if changed == 0:
            emit = "empty"
        elif ratio >= args.big_change or frames_since_png >= args.png_every:
            if can_png and frames_since_png >= min(args.png_min_gap, 6):
                emit = "png"
            elif args.soft and can_png and frames_since_png >= 1:
                emit = "soft"
            elif can_png:
                emit = "png"
            else:
                emit = "block"
        else:
            emit = "delta"
            core_budget = max(16, int(args.max_rects * 0.75))
            for mult in (1.0, 1.7, 2.9, 5.0, 8.0):
                mm = dist > (dth * mult)
                mm = core.remove_isolated(core.remove_isolated(mm))
                if not mm.any():
                    emit = "empty"
                    break
                parts, rects = core.build_delta_parts(idx, mm, args)
                if rects <= core_budget:
                    resid = (dist > dth) & ~mm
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
                    residue = int((dist_lut[idx, simulated] > dth).sum())
                    if (
                        residue > max(120, int(mask.size * (args.residue_pct / 100.0)))
                        and can_png
                        and frames_since_png >= 2
                    ):
                        emit = "png"
                        break

                    payload = core.delta_payload(parts)
                    writer._last_rects = rects
                    writer.chunk(core.CHUNK_DELTA, payload)
                    if stats_csv:
                        stats_csv.write("%d,delta,%d,%d,0,%s\n" % (frame_no, len(payload) + 4, rects, mult))
                    if budget is not None:
                        budget.feed(len(payload) + 4)
                    visible = base.copy()
                    visible[mm] = idx[mm]
                    state["base"] = visible
                    state["frames_since_png"] = frames_since_png + 1
                    state["frames_done"] += 1
                    return
            else:
                emit = "png" if can_png else ("soft" if args.soft else "block")

    if emit == "png" and can_png:
        add_png_key(writer, idx, pal888, stats_csv, budget, frame_no)
        state["frames_since_png"] = 0
        state["base"] = idx
    elif emit == "soft":
        half, _gw, _gh = core.blockify(idx, 2, args.colors, pal888, "avg")
        soft_png_size = add_png_key(writer, half, pal888, stats_csv, budget, frame_no)
        writer.stats["soft"] += 1
        writer.stats["soft_bytes"] += soft_png_size
        up = np.repeat(np.repeat(half, 2, axis=0), 2, axis=1)
        visible = np.zeros_like(idx)
        visible[: up.shape[0], : up.shape[1]] = up
        state["base"] = visible
        state["frames_since_png"] = frames_since_png + 1
    elif emit == "empty":
        writer._last_rects = 0
        writer.chunk(core.CHUNK_EMPTY)
        if stats_csv:
            stats_csv.write("%d,empty,4,0,0,\n" % frame_no)
        if budget is not None:
            budget.feed(4)
        state["frames_since_png"] = frames_since_png + 1
    else:
        emitted = False
        for block_size in (2, 4, 8):
            blocks, gw, gh = core.blockify(idx, block_size, args.colors, pal888, args.block)
            ops, rects = core.pack_block_ops(blocks, gw, gh)
            if rects <= args.max_rects:
                payload = bytes([block_size, block_size]) + bytes(ops)
                writer._last_rects = rects
                writer.chunk(core.CHUNK_BLOCK, payload)
                if stats_csv:
                    stats_csv.write("%d,block,%d,%d,0,\n" % (frame_no, len(payload) + 4, rects))
                if budget is not None:
                    budget.feed(len(payload) + 4)
                up = np.repeat(np.repeat(blocks, block_size, axis=0), block_size, axis=1)
                visible = np.zeros_like(idx)
                visible[: up.shape[0], : up.shape[1]] = up
                state["base"] = visible
                emitted = True
                break
        if not emitted:
            blocks, gw, gh = core.blockify(idx, 8, args.colors, pal888, args.block)
            ops, rects = core.pack_block_ops(blocks, gw, gh)
            payload = bytes([8, 8]) + bytes(ops)
            writer._last_rects = rects
            writer.chunk(core.CHUNK_BLOCK, payload)
            if stats_csv:
                stats_csv.write("%d,block,%d,%d,0,\n" % (frame_no, len(payload) + 4, rects))
            if budget is not None:
                budget.feed(len(payload) + 4)
            up = np.repeat(np.repeat(blocks, 8, axis=0), 8, axis=1)
            visible = np.zeros_like(idx)
            visible[: up.shape[0], : up.shape[1]] = up
            state["base"] = visible
        state["frames_since_png"] = frames_since_png + 1

    state["prev_emit"] = emit
    state["frames_done"] += 1


def main():
    parser = argparse.ArgumentParser(description="Low-RAM self-contained ZVD-4 encoder")
    parser.add_argument("input")
    parser.add_argument("-o", "--out", required=True, help="output prefix; writes PREFIX.zvd")
    parser.add_argument("--fps", type=int, default=6)
    parser.add_argument("--w", type=int, default=200)
    parser.add_argument("--h", type=int, default=150)
    parser.add_argument("--colors", type=int, default=32, choices=[2, 4, 8, 16, 32, 48, 64])
    parser.add_argument("--samples", type=int, default=32)
    parser.add_argument("--kmeans", type=int, default=3)
    parser.add_argument("--pal-boost", type=int, default=2)
    parser.add_argument("--max-rects", type=int, default=240)
    parser.add_argument("--regions", type=int, default=6)
    parser.add_argument("--band-gap", type=int, default=3)
    parser.add_argument("--diff-thresh", type=float, default=32.0)
    parser.add_argument("--big-change", type=float, default=0.5)
    parser.add_argument("--png-min-gap", type=int, default=12)
    parser.add_argument("--png-every", type=int, default=900)
    parser.add_argument("--max-png", type=int, default=5000)
    parser.add_argument("--residue-pct", type=float, default=1.5)
    parser.add_argument("--block", choices=["avg", "mode"], default="avg")
    parser.add_argument("--dither", choices=["off", "fs", "bayer"], default="off")
    parser.add_argument("--target-mb", type=float, default=0.0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--subs-lift", type=int, default=0)
    parser.add_argument("--subs-trim", type=int, default=0)
    parser.add_argument("--no-subs-crop", dest="keep_subs", action="store_false", default=True)
    parser.add_argument("--sharp", action="store_true")
    parser.add_argument("--no-soft", dest="soft", action="store_false", default=True)
    parser.add_argument("--fast-png", action="store_true")
    parser.add_argument("--no-smooth-keys", dest="smooth_keys", action="store_false", default=True)
    parser.add_argument("--stats", action="store_true")
    args = parser.parse_args()

    if args.fps < 1 or args.fps > 12:
        parser.error("--fps must be in the range 1..12 for watch playback")
    if args.max_rects < 16 or args.max_rects > 576:
        parser.error("--max-rects must be in the range 16..576")
    args.regions = max(1, min(8, args.regions))
    tw = (args.w // 4) * 4
    th = (args.h // 4) * 4
    if tw < 16 or th < 16:
        parser.error("target dimensions must be at least 16x16")

    print("[1/3] Sampling frames for a bounded-memory global palette...")
    samples, estimated_frames = reservoir_sample(args.input, args, tw, th)
    print("     sampled %d frames; source has about %d target-FPS frames" % (len(samples), estimated_frames))
    rgbs, _small_sample = core.build_palette(
        samples,
        tw,
        th,
        args.colors,
        max_samples=len(samples),
        kmeans_iters=args.kmeans,
        boost=args.pal_boost,
    )
    samples.clear()

    pal565, pal888 = core.snap_to_rgb565(rgbs)
    unique = []
    seen = set()
    for rgb, value in zip(pal888, pal565):
        if value not in seen:
            seen.add(value)
            unique.append(rgb)
    pal888 = unique
    pal565, _ = core.snap_to_rgb565(pal888)
    palette_image = core.make_palette_img(pal888)
    dist_lut = core.make_dist_lut(pal888)

    output = str(Path(args.out).with_suffix(""))
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    zvd_path = output + ".zvd"
    writer = InlineZvdWriter(
        zvd_path,
        output,
        len(pal565),
        try_filters=not args.fast_png,
        smooth=args.smooth_keys,
    )
    stats_csv = open(output + "_stats.csv", "w", encoding="utf-8") if args.stats else None
    if stats_csv:
        stats_csv.write("frame,type,bytes,rects,file_bytes,mult\n")

    budget = core.BudgetCtl(args.target_mb * 1048576.0, estimated_frames, args.diff_thresh) if args.target_mb > 0 else None
    state = {"base": None, "prev_emit": "png", "frames_since_png": 10**9, "frames_done": 0}
    print("[2/3] Streaming frames through the encoder...")
    try:
        for i, frame in enumerate(fitted_frames(args.input, args, tw, th)):
            quantized = core.quantize_frame(frame, palette_image, tw, th, args.dither)
            encode_frame(quantized, writer, pal888, dist_lut, args, budget, state, stats_csv)
            if state["frames_done"] % 300 == 0:
                print("     encoded %d frames" % state["frames_done"])
        if state["frames_done"] == 0:
            raise RuntimeError("No frames were encoded")
        writer.finish(tw, th, args.fps, state["frames_done"], pal565)
    finally:
        if stats_csv:
            stats_csv.close()
        writer.f.close()
        for key_png in Path(output).parent.glob(Path(output).name + "_kf*.png"):
            try:
                key_png.unlink()
            except OSError:
                pass

    size = Path(zvd_path).stat().st_size
    print("[3/3] Complete: %d frames, %.2f MiB, self-contained ZVD-4" % (state["frames_done"], size / 1048576.0))
    print("     maxRects=%d, maxChunk=%d bytes" % (writer.stats["rects_max"], writer.stats["chunk_max"]))
    print("     temporary PNG keyframes were removed; only %s remains" % zvd_path)


if __name__ == "__main__":
    main()
