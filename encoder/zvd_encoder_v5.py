#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ZVD-4 (Zepp Video Delta) — видеокодек для Zepp OS 3.0+ (Amazfit T-Rex 3)

    video.mp4 | anim.gif  ->  <out>.zvd (один бинарник) + <out>_kfNNN.png

История:
    v1  дельты одним bbox + блоки 2x2
    v2  мультирегионные дельты (до 8 bbox), адаптивный порог x1.7..x2.9
    v3  палитра 16/32/48/64 (дефолт 32), --subs-lift
    v4  ПАНОРАМЫ: детектор сдвига камеры + сшитый широкий PNG-фон,
        кадр панорамы = сдвиг окна IMG (~30 байт, без артефактов) +
        опциональные дельты-регионы поверх (движущиеся персонажи/титры)
    v5  - палитра: больше сэмплов (--samples 48) + k-means дообучение с
          привязкой к решётке RGB565 (--kmeans) — честнее цвета на тех же
          32 записях палитры
        - PNG-ключи и канвы: свой райтер — битглубина 1/2/4/8 бита по
          размеру палитры + перебор строчных PNG-фильтров (обычно -20-40%)
        - дедупликация ключей: одинаковые кадры не пишутся дважды
        - BLOCK: честный подсчёт ПРЯМОУГОЛЬНИКОВ ДЕКОДЕРА (ран через край
          сетки рисуется несколькими FILL_RECT — раньше maxRects занижался
          и пул на часах мог переполняться -> мусор в нижней части кадра)
        - --target-mb: адаптивный порог заметности под целевой размер
        - дедуп палитры после привязки к RGB565 (соседние цвета могут
          склеиться — декодер тогда читает мусорные записи)
        - предупреждения: fps>12 часы играют медленнее (период >= 80 мс);
          colors>16 требует пропатченного player.js (полное чтение заголовка)
    v5.2.10 - --no-smooth-keys (чистка ВКЛ по умолчанию): одиночное «зерно»
          на PNG-ключах (пиксель, отличный от всех 4 соседей на <=1 шаг
          палитры) перекрашивается в ближайшего соседа. Строки становятся
          корреляции-> PNG жмётся на 10-18% лучше. На аниме глазом почти
          неотличимо; декодер не затронут.
    v5.2.9 - --residue-pct: порог браковки грязной дельты вынесен в CLI
          (0.6%% дефолт; 1.2-2.0 = заметно меньше PNG-ключей и размер на
          зернистых сериалах, динамике чуть прощается недокраска)
    v5.2.8 - панорамы без «двоения»: сегменты режутся по --max-seg (24)
          кадрам (длинные копили дрейф снапа — фон «ехал» поверх старого),
          черновая канва в проходе 1 сразу вшивает новое содержимое
          (новые детали фона больше не проявляются с запаздыванием).
          Дефолт --subs-lift 36 -> 0: чёрная полоса снизу убрана, картинка
          на весь кадр и заметно чётче (сабы остаются в картинке).
    v5.2.7 - --pal-boost: резерв слотов палитры под яркие насыщенные цвета.
          Палитра одна на весь ролик; на тёмном сериале (Death Note!) весь
          бюджет съедают оттенки серого, и редкие сочные сцены (опенинг,
          закаты) выцветают в ч/б — «жёлтого нет». Теперь до 2-4 записей
          гарантированно достаются насыщенным кластерам, забираются у
          слотов с <2% использования. 0 = выключить.
    v5.2.6 - КРИТИЧЕСКИЙ ФИКС PNG-райтера: при битглубине 1/2/4 бита
          (палитры <=16 цветов) биты индексов писались со сдвигом —
          каждый второй пиксель превращался в 0. Внешне: вертикальные
          полоски, «почти ч/б» картинка именно на 16-цветных видео
          (32-цветные писались 8 битами и не страдали). 8-битные файлы
          не тронуты.
    v5.2.5 - БРАКОВКА ГРЯЗНОЙ ДЕЛЬТЫ: если после докраски остаток всё
          ещё заметен (>0.6% кадра — густой шум/движение), дельта
          отбрасывается и вставляется полный PNG-ключ (сотни байт
          переплаты за ТОЧНЫЙ кадр). Именно это окончательно убирает
          «след» и каши в шторме: вместо 300-байтовой дельты с 2500
          заметно недокрашенными пикселями — ключ за ~1.4 КБ.
    v5.2.4 - докраска по связности: остаток после лестницы докрашивается
          сначала целиком, при нехватке пула — только связные раны
          (кромки объектов, «след»), затем только длинные раны. Зерно-
          одиночки при этом не тратят пул. След гаснет за кадр.
    v5.2.3 - докраска лесенкой заметности: в шторме основная маска жмётся
          на x5-x8 (чтобы влезть в пул), а остаток докрашивается отдельным
          проходом — сначала всё заметное, при нехватке пула порог строже.
          «След» за объектами гаснет за 1 кадр даже в самом густом движении.
    v5.2.2 - ДОКРАСКА (убирает «прерывистый след» за движущимися объектами):
          после выбора маски энкодер симулирует экран после покраски и
          добавляет в дельту всё ещё заметное (кромки, съеденное
          iso-фильтром, слабая полоса лестницы порогов), пока влезает
          в max_rects. След теперь не живёт 2-3 кадра, а гаснет сразу.
    v5.2.1 - ГЛАВНЫЙ ФИКС: после дельты базой становится СИМУЛЯЦИЯ ЭКРАНА
          (старый кадр + закрашенная маска), а не идеальный кадр. Раньше
          субпороговая недокраска накапливалась незаметно для энкодера —
          на часах это выглядело как «хвост» за движущимися объектами и
          пропадающие гладкие зоны (стёкла, небо). Теперь дельта следующего
          кадра честно докрашивает то, что осталось, — следы не живут
          дольше одного кадра.
    v5.2 - фолбэки наоборот: переполнение дельты -> полный PNG-ключ (1
          drawImage быстрее пачки FILL_RECT и без артефактов), мозаика
          BLOCK — только в последнюю очередь; дилатация маски дельты на
          1 px (без «ореолов» и недокрашенных кромок); ремонтный порог
          после мягких ключей (размытие дожимается следующим кадром)
    v5.1 - АНТИ-«8-БИТ»: BLOCK-мозаика убрана из дефолтного конвейера.
          Там, где кадр раньше рассыпался в кубики 2x2 (взрыв/склейка/
          тряска), теперь «софт-ключ»: кадр уменьшается вдвое и кладётся
          обычным PNG-файлом — часы сами растягивают его на весь экран
          своим скейлером (drawImage и так масштабирует). Плавное размытие
          вместо пиксельной игры; обычно ещё и МЕНЬШЕ по размеру, а на
          часах это 1 drawImage вместо сотен FILL_RECT (~90-150 мс -> ~20-40 мс).
          Вернуть старое поведение: --no-soft.
        - дефолт --max-rects 384 -> 280: по бенчу качество то же (v5 полнее
          расходует бюджет), а пиковая покраска кадра на часах -27%
        - fps: рекомендация 6-8 (реальная задержка декодирования на часах
          90-150 мс/кадр; выше 8 fps плеер всё равно не успевает)

Формат .zvd (little-endian):
    HEADER 24 Б + палитра palCount x u16 (RGB565):
        0   magic "ZVD4"
        4   version u8 (=4)
        5   flags u8 (bit0 = палитра)
        6   fps u8
        7   reserved u8
        8   w u16, h u16
        12  frames u32
        16  maxRects u16, palCount u16
        20  maxChunk u32
        24  палитра
    CHUNK: type u8, size u24, payload
        0 PNG_KF: u16 индекс <out>_kfNNN.png (кадр целиком)
        1 DELTA : u8 nRegions + регионы [bbox x,y,w,h u16 + RLE-опкоды]
                  опкод [skip u8][count u8][color u8]; count=0 чистый пропуск;
                  skip>254 -> цепочка [254,0]; skip=255 — конец региона
        2 BLOCK : bw u8 bh u8 + RLE сетки [count u8][color u8]
        3 EMPTY : -
        4 PAN   : u16 pngIdx, u16 pngW, u16 pngH, s16 viewX, s16 viewY,
                  u8 nRegions + регионы (как в DELTA)
                  -> часы двигают IMG (широкий PNG) в позицию (-viewX,-viewY)
                  и рисуют регионы поверх
"""

import argparse
import hashlib
import os
import struct
import warnings
import zlib

import numpy as np
from PIL import Image, ImageFilter

MAGIC = b'ZVD4'
VERSION = 4
FIELD_SIZE = 24

CHUNK_PNG = 0
CHUNK_DELTA = 1
CHUNK_BLOCK = 2
CHUNK_EMPTY = 3
CHUNK_PAN = 4
# Self-contained variant used for phone -> watch delivery: the chunk payload
# stores <u32 PNG byte length> + the PNG itself instead of a sidecar index.
CHUNK_INLINE_PNG = 5

COMPAT_V4 = False  # --v4-compat: поведение v4 (PIL-PNG, без k-means/дедупа)


# ------------------------- чтение кадров -------------------------

def iter_gif(path, target_fps):
    gif = Image.open(path)
    total = gif.n_frames
    durations = []
    for i in range(total):
        gif.seek(i)
        try:
            durations.append(gif.info.get('duration', 100))
        except Exception:
            durations.append(100)
    avg = sum(durations) / max(1, len(durations)) / 1000.0
    orig_fps = 1.0 / avg if avg > 0 else 10.0
    skip = max(1, round(orig_fps / target_fps)) if orig_fps > target_fps else 1
    for i in range(total):
        if skip > 1 and i % skip != 0:
            continue
        gif.seek(i)
        yield gif.convert('RGB')


def iter_video(path, target_fps):
    """Кадры ровно target_fps в секунду по времени источника.

    Раньше брали каждый round(orig/target)-й кадр: при 25 fps это каждый
    4-й, то есть 6.25 fps, а заголовок ZVD писал 6 — ролик на часах шёл не
    в том темпе, и перемотка «на 30 с» попадала не на 30 с. Теперь выходной
    кадр k берёт исходный кадр floor(k * orig / target) — частота точная
    (при orig < target кадры повторяются).
    """
    import cv2

    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise RuntimeError('не могу открыть видео: ' + path)
    orig_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    # целочисленная арифметика (миллигерцы): без накопления ошибки float
    orig_m = int(round(orig_fps * 1000))
    tgt_m = int(target_fps) * 1000
    k = 0      # индекс выходного кадра
    count = 0  # индекс исходного кадра
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        img = None
        while (k * orig_m) // tgt_m <= count:
            if img is None:
                img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            yield img
            k += 1
        count += 1
    cap.release()


def fit_to_target(img, tw, th, keep_subs, subs_lift=0, subs_trim=0, sharp=False,
                  *, detail_start=None):
    """Вписываем кадр в (tw, th).

    keep_subs/subs_lift — чёрная полоса снизу (px ЭКРАНА): субтитры остаются
    видимы, картинка чуть выше и мельче; полоса = «зона субтитров».
    subs_trim — сколько px ЭТАЛОНА 240p мёртвого пространства НИЖЕ субтитров
    отрезать у источника: субтитры опускаются к нижнему краю картинки.
    ОСТОРОЖНО: если субтитры двухстрочные, большой trim подрежет вторую.
    sharp — вместо смягчающего SMOOTH лёгкая нерезкая маска: резче, но шум
    виднее (больше блоков 2x2 и размер).
    detail_start — первая строка, для которой используется Lanczos без
    дополнительного сглаживания, если она выше нижней чёрной полосы.
    """
    img = img.convert('RGB')
    if keep_subs and subs_trim > 0:
        w0, h0 = img.size
        cut = min(subs_trim * h0 // 240, max(0, h0 // 8))
        if cut > 0:
            img = img.crop((0, 0, w0, h0 - cut))
    band = min(subs_lift, th // 4) if keep_subs else 0
    inner_th = th - band
    w, h = img.size
    target_ratio = tw / float(inner_th)
    src_ratio = w / float(h)
    if src_ratio > target_ratio:
        new_w = int(h * target_ratio)
        left = (w - new_w) // 2
        img = img.crop((left, 0, left + new_w, h))
    else:
        new_h = int(w / target_ratio)
        # узкий источник: режем верх, низ (с субтитрами) сохраняем
        top = h - new_h if keep_subs else max(0, (h - new_h) // 2)
        img = img.crop((0, top, w, top + new_h))
    resized = img.resize((tw, inner_th), Image.BILINEAR)
    if sharp:
        resized = resized.filter(ImageFilter.UnsharpMask(radius=1, percent=60, threshold=3))
    else:
        resized = resized.filter(ImageFilter.SMOOTH)
    if detail_start is not None and detail_start < inner_th:
        details = img.resize((tw, inner_th), Image.Resampling.LANCZOS)
        if sharp:
            details = details.filter(ImageFilter.UnsharpMask(radius=1, percent=60, threshold=3))
        resized.paste(details.crop((0, detail_start, tw, inner_th)), (0, detail_start))
    img = resized
    if band > 0:
        canvas = Image.new('RGB', (tw, th), (0, 0, 0))
        canvas.paste(img, (0, 0))
        img = canvas
    return img


# ------------------------- палитра -------------------------

def snap_to_rgb565(rgbs):
    out565 = []
    out888 = []
    for (r, g, b) in rgbs:
        r5 = (r >> 3) & 31
        g6 = (g >> 2) & 63
        b5 = (b >> 3) & 31
        out565.append((r5 << 11) | (g6 << 5) | b5)
        out888.append(((r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2)))
    return out565, out888


def _kmeans_refine(px, centers, iters, snap=False):
    """k-means по выборке пикселей. snap=True — после каждой итерации
    центры привязываются к решётке RGB565 (палитра часов дискретна)."""
    colors = centers.shape[0]
    for _ in range(iters):
        assign = np.empty(px.shape[0], dtype=np.int32)
        for s0 in range(0, px.shape[0], 20000):
            chunk = px[s0 : s0 + 20000]
            d = ((chunk[:, None, :].astype(np.float32) - centers[None, :, :]) ** 2).sum(axis=2)
            assign[s0 : s0 + 20000] = np.argmin(d, axis=1)
        newc = centers.copy()
        for c in range(colors):
            m = assign == c
            if m.any():
                newc[c] = px[m].mean(axis=0)
        if snap:
            _, snap888 = snap_to_rgb565([tuple(int(round(float(v))) for v in ctr) for ctr in newc])
            newc = np.asarray(snap888, dtype=np.float32)
        if np.allclose(newc, centers):
            centers = newc
            break
        centers = newc
    return centers


def build_palette(frame_iter, tw, th, colors, max_samples=48, kmeans_iters=4,
                  boost=2, boost_mask_fn=None):
    """Глобальная палитра: медианный срез по мозаике сэмплов, затем
    k-means дообучение. Медианный срез часто «промахивается» мимо тёмных
    градиентов и кожи; k-means по пикселям сэмплов ту же ёмкость палитры
    расходует заметно точнее. Финальная привязка — к решётке RGB565."""
    samples = []
    frames = list(frame_iter)
    if not frames:
        raise RuntimeError('нет кадров')
    total = len(frames)
    step = max(1, total // max_samples)
    for i in range(0, total, step):
        if len(samples) >= max_samples:
            break
        samples.append(frames[i])
    cols = 6
    rows = (len(samples) + cols - 1) // cols
    mosaic = Image.new('RGB', (cols * tw, rows * th))
    for i, fr in enumerate(samples):
        mosaic.paste(fr, ((i % cols) * tw, (i // cols) * th))
    q = mosaic.quantize(colors=colors, method=Image.MEDIANCUT, dither=Image.Dither.NONE)
    pal = q.getpalette()[: colors * 3]
    # Совсем плоская картинка даёт меньше цветов, чем запрошено: палитра
    # добивается повтором (раньше k-means получал рваный список центров).
    rgbs = [tuple(pal[i * 3 : i * 3 + 3]) for i in range(colors) if i * 3 + 2 < len(pal)]
    if not rgbs:
        rgbs = [(0, 0, 0)]
    while len(rgbs) < colors:
        rgbs.append(rgbs[-1])

    px = None
    if kmeans_iters > 0 or boost > 0:
        pool = []
        for fr in samples:
            a = np.asarray(fr, dtype=np.uint8)
            small = a[::2, ::2].copy()
            # boost_mask_fn(height) -> row от которой пиксели важнее: им
            # ставим наибольший вес (площадь строки ×3), чтобы k-means
            # отдал им больше центров
            if boost_mask_fn is not None:
                start = boost_mask_fn(small.shape[0])
                if start < small.shape[0]:
                    tile = np.repeat(small[start:], 3, axis=0)
                    small = np.concatenate([small, tile], axis=0)
            pool.append(small.reshape(-1, 3))
        px = np.concatenate(pool, axis=0).astype(np.float32)
        if px.shape[0] > 60000:
            px = px[:: px.shape[0] // 60000 + 1]
    if kmeans_iters > 0:
        centers = np.asarray(rgbs, dtype=np.float32)
        centers = _kmeans_refine(px, centers, kmeans_iters, snap=False)
        # привязка к RGB565 + дообучение в привязанном пространстве
        _, snap888 = snap_to_rgb565([tuple(int(round(float(v))) for v in c) for c in centers])
        centers = np.asarray(snap888, dtype=np.float32)
        centers = _kmeans_refine(px, centers, 2, snap=True)
        rgbs = [tuple(int(v) for v in c) for c in centers]
    if boost > 0 and px is not None:
        rgbs = boost_palette_saturated(rgbs, px, boost)
    return rgbs, frames


def boost_palette_saturated(rgbs, px, k_boost):
    """Резервирует слоты палитры под ЯРКИЕ НАСЫЩЕННЫЕ цвета (жёлтый, красный,
    оранжевый). Палитра на весь ролик строится по средней частоте цветов: на
    длинном тёмном сериале весь бюджет уходит оттенкам серого, и редкие
    сочные сцены (опенинг, закаты, кровь) выцветают в ч/б. Здесь мы ищем
    кластеры насыщенных пикселей и отдаем им слоты, ПОЧТИ НЕ
    ИСПОЛЬЗУЕМЫЕ (<2% пикселей) — на тёмном контенте цена нулевая."""
    if k_boost <= 0 or px.shape[0] < 500:
        return rgbs
    sat = px.max(axis=1) - px.min(axis=1)
    val = px.max(axis=1)
    sel = px[(sat > 55) & (val > 60)]
    if sel.shape[0] < 300:
        return rgbs  # сочных цветов в ролике нет — палитру не трогаем
    if sel.shape[0] > 20000:
        sel = sel[:: sel.shape[0] // 20000 + 1]
    init = sel[np.linspace(0, sel.shape[0] - 1, k_boost).astype(int)].copy()
    centers = _kmeans_refine(sel.astype(np.float32), init.astype(np.float32), 6, snap=False)
    arr = np.asarray(rgbs, dtype=np.float32)
    sub = px if px.shape[0] < 80000 else px[:: px.shape[0] // 80000 + 1]
    d = ((sub[:, None, :] - arr[None, :, :]) ** 2).sum(axis=2)
    counts = np.bincount(d.argmin(axis=1), minlength=len(rgbs)).astype(np.float64)
    total = max(1.0, counts.sum())
    out = list(map(tuple, rgbs))
    used = set()
    for c in centers:
        csat = float(c.max() - c.min())
        dd = ((arr - c[None, :]) ** 2).sum(axis=1)
        j = int(dd.argmin())
        if dd[j] > 45.0 ** 2 and csat > 55.0:
            # ищем наименее востребованный слот
            k = int(counts.argmin())
            if counts[k] < 0.02 * total and k not in used:
                _, snap = snap_to_rgb565([tuple(int(round(float(v))) for v in c)])
                out[k] = snap[0]
                arr[k] = snap[0]
                counts[k] = counts.max()
                used.add(k)
    return out


def make_palette_img(rgbs888):
    img = Image.new('P', (1, 1))
    flat = []
    for rgb in rgbs888:
        flat.extend(rgb)
    img.putpalette(flat)
    return img


_BAYER8 = np.array([
    [0, 32, 8, 40, 2, 34, 10, 42],
    [48, 16, 56, 24, 50, 18, 58, 26],
    [12, 44, 4, 36, 14, 46, 6, 38],
    [60, 28, 52, 20, 62, 30, 54, 22],
    [3, 35, 11, 43, 1, 33, 9, 41],
    [51, 19, 59, 27, 49, 17, 57, 25],
    [15, 47, 7, 39, 13, 45, 5, 37],
    [63, 31, 55, 23, 61, 29, 53, 21],
], dtype=np.float64) / 64.0 - 0.5


def quantize_frame(frame, pal_img, tw, th, dither='off'):
    """Квантование в палитру. dither='fs' — Флойд-Стейнберг (ошибка
    расползается по кадру, градиенты/кожа заметно честнее на 32 цветах),
    'bayer' — упорядоченный (паттерн регулярный, RLE жмёт лучше).
    Декодеру всё равно: это только выбор индексов на энкоде."""
    if dither == 'bayer':
        a = np.asarray(frame, dtype=np.float64)
        h, w = a.shape[:2]
        t = np.tile(_BAYER8, (h // 8 + 1, w // 8 + 1))[:h, :w][:, :, None] * 10.0
        frame = Image.fromarray(np.clip(a + t, 0, 255).astype(np.uint8), 'RGB')
        q = frame.quantize(palette=pal_img, dither=Image.Dither.NONE)
    elif dither == 'fs':
        q = frame.quantize(palette=pal_img, dither=Image.Dither.FLOYDSTEINBERG)
    else:
        q = frame.quantize(palette=pal_img, dither=Image.Dither.NONE)
    return np.frombuffer(q.tobytes(), dtype=np.uint8).reshape(th, tw).copy()


def make_dist_lut(rgbs888):
    n = len(rgbs888)
    lut = np.zeros((n, n), dtype=np.float32)
    pal = np.array(rgbs888, dtype=np.float64)
    for a in range(n):
        for b in range(n):
            dr = pal[a][0] - pal[b][0]
            dg = pal[a][1] - pal[b][1]
            db = pal[a][2] - pal[b][2]
            lut[a][b] = (2.0 * dr * dr + 4.0 * dg * dg + 2.0 * db * db) ** 0.5
    return lut


# ------------------------- оптимальный PNG -------------------------

def _png_chunk(tag, data):
    return (struct.pack('>I', len(data)) + tag + data +
            struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff))


def _png_filter_scanlines(idx, depth):
    """Отфильтрованные сканлайны для всех 5 PNG-фильтров (одним вектором).
    idx — (h, w) uint8 индексы; depth — бит на пиксель (1/2/4/8).
    Предикторы используют ИСХОДНЫЕ байты (на декоде идёт обратная
    реконструкция), поэтому все варианты считаются параллельно."""
    h, w = idx.shape
    if depth == 8:
        packed2d = idx
    else:
        # MSB-first нибблы/биты ИНДЕКСОВ (PNG-порядок). unpackbits байт
        # здесь нельзя — он тащит старшие нули байта и рвёт порядок.
        flat = idx.reshape(-1).astype(np.uint8)
        shifts = np.arange(depth - 1, -1, -1, dtype=np.uint8)
        bits = ((flat[:, None] >> shifts[None, :]) & 1).astype(np.uint8).reshape(h, w * depth)
        pad = (-bits.shape[1]) % 8
        if pad:
            bits = np.pad(bits, ((0, 0), (0, pad)))
        packed2d = np.packbits(bits, axis=1)
    a = packed2d.astype(np.int16)
    left = np.zeros_like(a); left[:, 1:] = a[:, :-1]
    up = np.zeros_like(a); up[1:, :] = a[:-1, :]
    upleft = np.zeros_like(a); upleft[1:, 1:] = a[:-1, :-1]

    none = np.concatenate([np.full((h, 1), 0, np.int16), a], axis=1)
    sub = np.concatenate([np.full((h, 1), 1, np.int16), (a - left) % 256], axis=1)
    upf = np.concatenate([np.full((h, 1), 2, np.int16), (a - up) % 256], axis=1)
    avg = (left.astype(np.int32) + up) // 2
    avgf = np.concatenate([np.full((h, 1), 3, np.int16), (a - avg) % 256], axis=1)
    p = left.astype(np.int32) + up - upleft
    pa = np.abs(p - left); pb = np.abs(p - up); pc = np.abs(p - upleft)
    pred = np.where((pa <= pb) & (pa <= pc), left, np.where(pb <= pc, up, upleft))
    paeth = np.concatenate([np.full((h, 1), 4, np.int16), (a - pred) % 256], axis=1)
    return [none.astype(np.uint8).tobytes(), sub.astype(np.uint8).tobytes(),
            upf.astype(np.uint8).tobytes(), avgf.astype(np.uint8).tobytes(),
            paeth.astype(np.uint8).tobytes()]


def _png_rgb_scanlines(rgb, try_filters=True, *, adaptive=False):
    """Отфильтрованные сканлайны RGB8-картинки для всех 5 PNG-фильтров.
    Предикторы используют ИСХОДНЫЕ байты (на декоде идёт обратная
    реконструкция), bpp=3. Вариант без фильтров — только фильтр None."""
    h, w, _ch = rgb.shape
    a = rgb.astype(np.int16)
    left = np.zeros_like(a)
    left[:, 1:, :] = a[:, :-1, :]
    up = np.zeros_like(a)
    up[1:, :, :] = a[:-1, :, :]
    upleft = np.zeros_like(a)
    upleft[1:, 1:, :] = a[:-1, :-1, :]

    def pack(ftype, filtered):
        flat = filtered.reshape(h, w * 3)
        rows = np.concatenate(
            [np.full((h, 1), ftype, np.int16), flat], axis=1)
        return rows.astype(np.uint8).tobytes()

    scans = [pack(0, a)]
    if not try_filters:
        return scans
    scans.append(pack(1, (a - left) % 256))
    scans.append(pack(2, (a - up) % 256))
    avg = (left.astype(np.int32) + up) // 2
    scans.append(pack(3, (a - avg) % 256))
    pp = left.astype(np.int32) + up - upleft
    pa = np.abs(pp - left)
    pb = np.abs(pp - up)
    pc = np.abs(pp - upleft)
    pred = np.where((pa <= pb) & (pa <= pc), left,
                    np.where(pb <= pc, up, upleft))
    scans.append(pack(4, (a - pred) % 256))
    if adaptive:
        # PNG permits a different filter per row. Try that alternative in
        # addition to the uniform filters so it can only reduce the PNG size.
        row_bytes = w * 3 + 1
        rows = np.frombuffer(b''.join(scans), dtype=np.uint8).reshape(5, h, row_bytes)
        values = rows[:, :, 1:].astype(np.int16)
        scores = np.minimum(values, 256 - values).sum(axis=2)
        scans.append(rows[scores.argmin(axis=0), np.arange(h)].tobytes())
    return scans


def write_pal_png(idx_arr, pal888, path, try_filters=True):
    """Ключевой PNG для часов: RGB8 (тип 2, битглубина 8), НЕ палитровый.

    Раньше писался палитровый PNG минимальной битглубины (1/2/4/8 по размеру
    палитры; при 16 цветах — 4 бита). Декодеры картинок Zepp OS (IMG/CANVAS)
    по документации рассчитаны на 24/32-битные RGB PNG, и суб-8-битную
    палитру на часах просто не отрисовывали: ключевые кадры не появлялись,
    оставались только дельты поверх чёрного фона. RGB чуть крупнее, зато
    открывается везде."""
    h, w = idx_arr.shape
    if COMPAT_V4:
        im = Image.frombytes('P', (w, h), np.ascontiguousarray(idx_arr).tobytes())
        im.putpalette([v for rgb in pal888 for v in rgb])
        im.save(path, optimize=True, compress_level=9)
        return os.path.getsize(path)
    pal = np.asarray(pal888, dtype=np.uint8)
    idx = np.clip(np.asarray(idx_arr), 0, len(pal) - 1)
    rgb = pal[idx]  # (h, w, 3)
    scans = _png_rgb_scanlines(rgb, try_filters=try_filters)
    best = None
    for raw in scans:
        idat = zlib.compress(raw, 9)
        if best is None or len(idat) < best[0]:
            best = (len(idat), idat)
    idat = best[1]
    out = bytearray(b'\x89PNG\r\n\x1a\n')
    out += _png_chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
    out += _png_chunk(b'IDAT', idat)
    out += _png_chunk(b'IEND', b'')
    with open(path, 'wb') as f:
        f.write(bytes(out))
    return len(out)


SMOOTH_LUT = [None]  # кэш LUT дистанций палитры для чистки ключей


class PngCache(object):
    """Дедупликация ключей: одинаковые кадры (по содержанию И размеру)
    не пишутся второй раз — чанк ссылается на уже существующий PNG."""

    def __init__(self, prefix, try_filters=True, smooth=False):
        self.prefix = prefix
        self.try_filters = try_filters
        self.smooth = smooth
        self.count = 0
        self.by_hash = {}
        self.repeats = 0

    def put(self, idx_arr, pal888, stats):
        if self.smooth and not COMPAT_V4:
            pal_lut = SMOOTH_LUT[0]
            if pal_lut is None or pal_lut.shape[0] != len(pal888):
                pal_lut = np.zeros((len(pal888), len(pal888)), dtype=np.float32)
                pal = np.asarray(pal888, dtype=np.float64)
                for a in range(len(pal888)):
                    for b in range(len(pal888)):
                        dr = pal[a][0] - pal[b][0]
                        dg = pal[a][1] - pal[b][1]
                        db = pal[a][2] - pal[b][2]
                        pal_lut[a][b] = (2.0 * dr * dr + 4.0 * dg * dg + 2.0 * db * db) ** 0.5
                SMOOTH_LUT[0] = pal_lut
            idx_arr, _n = smooth_key_indices(idx_arr, pal_lut, passes=1)
        key = (idx_arr.shape[0], idx_arr.shape[1],
               hashlib.sha1(np.ascontiguousarray(idx_arr).tobytes()).digest())
        if key in self.by_hash and not COMPAT_V4:
            self.repeats += 1
            return self.by_hash[key], 0
        path = '%s_kf%03d.png' % (self.prefix, self.count)
        sz = write_pal_png(idx_arr, pal888, path, self.try_filters)
        idx = self.count
        self.count += 1
        self.by_hash[key] = idx
        stats['png_file_bytes'] += sz
        return idx, sz


# ------------------------- дельты -------------------------

def dilate1(mask):
    r = mask.copy()
    r[1:, :] |= mask[:-1, :]
    r[:-1, :] |= mask[1:, :]
    r[:, 1:] |= mask[:, :-1]
    r[:, :-1] |= mask[:, 1:]
    return r


def coherent_mask(mask, minlen):
    """Только раны длиной >= minlen (по строке). Зерно-одиночки отсекает,
    кромки объектов и «следы» (длинные раны) оставляет."""
    ys, xs = np.nonzero(mask)
    if ys.shape[0] == 0:
        return np.zeros_like(mask)
    w = mask.shape[1]
    pos = (ys * w + xs).astype(np.int64)
    pos.sort()
    out = np.zeros(mask.shape, dtype=bool)
    flat = out.reshape(-1)
    start = 0
    n = pos.shape[0]
    for i in range(1, n + 1):
        if i == n or pos[i] != pos[i - 1] + 1:
            if pos[i - 1] - pos[start] + 1 >= minlen:
                flat[pos[start]: pos[i - 1] + 1] = True
            start = i
    return out


def remove_isolated(mask):
    n = np.zeros(mask.shape, dtype=np.uint8)
    n[1:, :] += mask[:-1, :]
    n[:-1, :] += mask[1:, :]
    n[:, 1:] += mask[:, :-1]
    n[:, :-1] += mask[:, 1:]
    return mask & (n > 0)


def row_bands(mask, max_regions, split_gap):
    idx = np.flatnonzero(mask.any(axis=1))
    if idx.shape[0] == 0:
        return []
    bands = []
    start = prev = int(idx[0])
    for r in idx[1:]:
        r = int(r)
        if r - prev >= split_gap:
            bands.append((start, prev + 1))
            start = r
        prev = r
    bands.append((start, prev + 1))
    while len(bands) > max_regions:
        gaps = [bands[i + 1][0] - bands[i][1] for i in range(len(bands) - 1)]
        i = int(np.argmin(gaps))
        bands[i] = (bands[i][0], bands[i + 1][1])
        del bands[i + 1]
    return bands


def runs_from_mask(mask, region):
    ys, xs = np.nonzero(mask)
    if ys.shape[0] == 0:
        return []
    colors = region[ys, xs]
    n = ys.shape[0]
    runs = []
    i = 0
    while i < n:
        j = i
        while (
            j + 1 < n
            and ys[j + 1] == ys[j]
            and xs[j + 1] == xs[j] + 1
            and colors[j + 1] == colors[j]
        ):
            j += 1
        runs.append((int(ys[i]) * mask.shape[1] + int(xs[i]), int(j - i + 1), int(colors[i])))
        i = j + 1
    return runs


def pack_delta_ops(runs):
    payload = bytearray()
    rects = 0
    prev_end = 0
    for (pos, length, c) in runs:
        skip = pos - prev_end
        while skip > 254:
            payload += bytes([254, 0])
            skip -= 254
        first = True
        remaining = length
        while remaining > 0:
            take = min(255, remaining)
            payload += bytes([skip if first else 0, take, c])
            first = False
            rects += 1
            remaining -= take
        prev_end = pos + length
    payload += bytes([255, 0])  # терминатор региона
    return payload, rects


def build_delta_parts(idx, mask, args):
    parts = []
    total_rects = 0
    for (r0, r1) in row_bands(mask, args.regions, args.band_gap):
        sub = mask[r0:r1]
        cs = np.flatnonzero(sub.any(axis=0))
        x0, x1 = int(cs[0]), int(cs[-1]) + 1
        subm = sub[:, x0:x1]
        subc = idx[r0:r1, x0:x1]
        runs = runs_from_mask(subm, subc)
        ops, rects = pack_delta_ops(runs)
        parts.append((x0, r0, x1 - x0, r1 - r0, bytes(ops)))
        total_rects += rects
    return parts, total_rects


def delta_payload(parts):
    out = bytearray([len(parts)])
    for (x0, y0, w, h, ops) in parts:
        out += struct.pack('<HHHH', x0, y0, w, h)
        out += ops
    return bytes(out)


def smooth_key_indices(idx, pal_lut, passes=1):
    """Чистка ключевого кадра от одиночного «зерна»: пиксель, отличный от
    ВСЕХ 4 соседей, но с минимальной разницей до ближайшего из них (<= шаг
    заметности), перекрашивается в ближайшего соседа. Одиночные прыжки
    палитры ломают горизонтальную корреляцию строки и сильно пухнут PNG.
    Возврат: (новый idx, сколько перекрашено)."""
    out = idx.copy()
    total = 0
    for _ in range(passes):
        # соседи (up, down, left, right)
        up = out[:-2, 1:-1]
        dn = out[2:, 1:-1]
        lf = out[1:-1, :-2]
        rt = out[1:-1, 2:]
        ctr = out[1:-1, 1:-1]
        stack = np.stack([up, dn, lf, rt])            # 4 x H-2 x W-2
        same = (stack == ctr[None]).sum(axis=0)        # сколько соседей совпадает
        alone = same == 0
        if not alone.any():
            break
        dist = pal_lut[stack, ctr[None]]               # 4 x H x W дистанции
        best = dist.argmin(axis=0)                     # ближайший сосед
        bestd = dist[best, np.arange(dist.shape[1])[None, :].repeat(dist.shape[1], 0)[:, :]] if False else np.take_along_axis(dist, best[None], axis=0)[0]
        repl = np.take_along_axis(stack, best[None], axis=0)[0]
        m = alone & (bestd <= 30.0)
        sub = out[1:-1, 1:-1]
        sub[m] = repl[m]
        total += int(m.sum())
        if total == 0:
            break
    return out, total


def blockify(idx, b, colors, pal=None, mode='avg'):
    """Сетка блоков. mode='mode' — цвет по большинству (как было),
    'avg' — СРЕДНИЙ цвет клетки: каша мягче, без «выбитых» пикселей."""
    h, w = idx.shape
    gw, gh = w // b, h // b
    p = idx[: gh * b, : gw * b].reshape(gh, b, gw, b).transpose(0, 2, 1, 3)
    p = p.reshape(gh * gw, b * b)
    if mode == 'avg' and pal is not None:
        pal = np.asarray(pal, dtype=np.uint8)
        rgb = pal[p]  # (n, b*b, 3)
        mean = rgb.mean(axis=1)  # (n, 3)
        d = ((pal[None, :, :].astype(np.int32) - mean[:, None, :]) ** 2).sum(axis=2)
        best = np.argmin(d, axis=1).astype(np.uint8)
    else:
        best = np.zeros(gh * gw, dtype=np.uint8)
        cnt_best = np.full(gh * gw, -1, dtype=np.int32)
        for c in range(colors):
            cnt = (p == c).sum(axis=1)
            upd = cnt > cnt_best
            best[upd] = c
            cnt_best[upd] = cnt[upd]
    return best.reshape(gh, gw), gw, gh


def pack_block_ops(blocks, gw, gh):
    """RLE сетки блоков. ВАЖНО: оп, чей ран переходит через конец ряда
    сетки, декодер рисует НЕСКОЛЬКИМИ FILL_RECT (по одному на ряд) — пул
    виджетов на часах ограничен. Считаем прямоугольники декодера, а не
    количество опов, иначе maxRects в заголовке занижается."""
    flat = blocks.reshape(-1)
    payload = bytearray()
    rects = 0
    n = flat.shape[0]
    i = 0
    while i < n:
        j = i
        while j + 1 < n and flat[j + 1] == flat[j] and (j + 1) % gw != 0:
            j += 1
        pos = i
        remaining = j - i + 1
        c = int(flat[i])
        while remaining > 0:
            take = min(255, remaining)
            payload += bytes([take, c])
            end = pos + take - 1
            rects += int(end // gw) - int(pos // gw) + 1
            pos += take
            remaining -= take
        i = j + 1
    return payload, rects


# ------------------------- панорамы (v4) -------------------------

def estimate_shift(pa, pb, lut, r=14, noise=10.0):
    """Глобальный сдвиг ПОЛНОРАЗМЕРНЫХ индексных кадров: содержимое pb = pa,
    сдвинутое на (dx, dy). Возврат (cost, dx, dy, cost00); cost — доля «сильно
    несовпавших» пикселей, cost00 — то же при нулевом сдвиге (кадр изменился?)."""
    h2, w2 = pa.shape
    cost00 = float((lut[pa, pb] > noise).mean())
    best = (2.0, 0, 0)
    for step in (3, 1):  # грубый шаг 3, потом уточнение шагом 1 вокруг лучшего
        bx, by = best[1], best[2]
        rng = r if step == 3 else 3
        for dy in range(by - rng, by + rng + 1, step):
            for dx in range(bx - rng, bx + rng + 1, step):
                ax0 = max(0, dx); ax1 = w2 + min(0, dx)
                ay0 = max(0, dy); ay1 = h2 + min(0, dy)
                if ax1 - ax0 < w2 // 2 or ay1 - ay0 < h2 // 2:
                    continue
                a = pa[ay0:ay1, ax0:ax1]
                b = pb[ay0 - dy:ay1 - dy, ax0 - dx:ax1 - dx]
                d = float((lut[a, b] > noise).mean())
                if d < best[0]:
                    best = (d, dx, dy)
        if best[0] < 0.04:  # уже отлично
            break
    return (best[0], best[1], best[2], cost00)


def build_segments(shifts, args):
    """Сегменты панорам: [(frame_i, cum_x, cum_y), ...]."""
    segs = []
    n = len(shifts)
    def pan_ok(idx):
        # панорама: лучший сдвиг хорош, нулевой плохой (кадр изменился).
        # Исключение для хвоста камеры (ease-out): сдвиг совпадает с предыдущим
        # кадром (±2 px) — тогда кадр панорамный, даже если изменился слабо.
        c, dx, dy, c00 = shifts[idx]
        if (dx, dy) == (0, 0) or c > args.pan_cost:
            return False
        if c00 >= 0.30:
            return True
        pdx, pdy = shifts[idx - 1][1], shifts[idx - 1][2]
        return (pdx, pdy) != (0, 0) and abs(dx - pdx) <= 2 and abs(dy - pdy) <= 2

    i = 1
    while i < n:
        if not pan_ok(i):
            i += 1
            continue
        _, dx, dy, _ = shifts[i]
        seg = [(i - 1, 0, 0), (i, dx, dy)]
        cx, cy = dx, dy
        j = i + 1
        static_run = 0
        while j < n:
            # кадр больше не панорамный (стал статичным или разошёлся) — конец
            if not pan_ok(j):
                break
            _, dx2, dy2, _ = shifts[j]
            ncx, ncy = cx + dx2, cy + dy2
            if abs(ncx) > args.pan_range or abs(ncy) > (args.pan_range // 2 + 8):
                break
            seg.append((j, ncx, ncy))
            cx, cy = ncx, ncy
            if (dx2, dy2) == (0, 0):
                static_run += 1
                if static_run >= 2:
                    break
            else:
                static_run = 0
            if len(seg) >= args.max_seg:
                break  # длинные сегменты копят дрейф снапа -> двоение фона
            j += 1
        if len(seg) >= args.min_seg:
            segs.append(seg)
            i = seg[-1][0] + 1
        else:
            i += 1
    return segs


def save_pal_png(idx_arr, pal888, path):
    return write_pal_png(idx_arr, pal888, path, try_filters=True)


def encode_segment(writer, seg, idxs, args, pal888, dist_lut, csv, frame_base,
                   budget=None):
    """Сшивает сегмент панорамы в широкий PNG и пишет PAN-кадры.

    Проход 1: позиции кадров уточняются локальным поиском по канве (±3 px)
    на сглаженных изображениях — накопительный дрейф округлений и
    субпиксельный «фазовый» шум ресемплинга не портят остаток.
    Проход 2: итоговая канва = МЕДИАНА по всем кадрам сегмента; всё, что
    движется относительно фона (персонажи, титры), медиана выметает —
    «призраков» в фоне не остаётся.
    Проход 3: остаток кадра против готовой канвы считается по блюру
    (мелкие индексные перескоки от фаз фильтруются); при переполнении пула
    порог поднимается по лестнице — но 2x2-мозаика в панорамах запрещена.
    """
    h, w = idxs[0].shape

    def blur2(a):
        return (a[:-1, :-1].astype(np.int32) + a[1:, :-1] +
                a[:-1, 1:] + a[1:, 1:]) // 4

    pal = np.asarray(pal888, dtype=np.uint8)
    fr_rgb = [pal[idxs[fi]] for (fi, _, _) in seg]
    fr_b = [blur2(a) for a in fr_rgb]

    x0 = min(cx for (_, cx, _) in seg) - 4
    y0 = min(cy for (_, _, cy) in seg) - 4
    x1 = max(cx for (_, cx, _) in seg) + w + 4
    y1 = max(cy for (_, _, cy) in seg) + h + 4

    # --- проход 1: позиции (черновая канва first-writer только для снапа) ---
    canvas = np.zeros((y1 - y0, x1 - x0, 3), dtype=np.uint8)
    covered = np.zeros((y1 - y0, x1 - x0), dtype=bool)
    canvas_b = np.zeros((y1 - y0 - 1, x1 - x0 - 1, 3), dtype=np.int32)
    pos_list = []
    prev = None
    for k, (fi, cx, cy) in enumerate(seg):
        if prev is not None:
            px = prev[0] + (cx - seg[k - 1][1])
            py = prev[1] + (cy - seg[k - 1][2])
            best = None
            for ddy in range(-3, 4):
                for ddx in range(-3, 4):
                    ox = px + ddx - x0
                    oy = py + ddy - y0
                    if (ox < 0 or oy < 0 or
                            ox + w > canvas_b.shape[1] or oy + h > canvas_b.shape[0]):
                        continue
                    cb = covered[oy:oy + h - 1, ox:ox + w - 1]
                    if cb.sum() < (h * w) // 4:
                        continue
                    diff = np.abs(fr_b[k] - canvas_b[oy:oy + h - 1, ox:ox + w - 1]).max(axis=2)
                    mae = float(diff[cb].mean())
                    if best is None or mae < best[0]:
                        best = (mae, ox, oy)
            if best is not None:
                cx, cy = best[1] + x0, best[2] + y0
        sl = (slice(cy - y0, cy - y0 + h), slice(cx - x0, cx - x0 + w))
        fresh = ~covered[sl]
        canvas[sl][fresh] = fr_rgb[k][fresh]
        # новое содержимое в уже покрытой зоне вшиваем сразу (черновая канва
        # всё равно будет перезаписана медианой) — иначе новая деталь фона
        # «проявляется» с запазданием на несколько кадров
        canvas[sl][~fresh] = fr_rgb[k][~fresh]
        covered[sl] = True
        canvas_b = blur2(canvas)
        pos_list.append((cx, cy))
        prev = (cx, cy)

    # --- проход 2: финальная канва-медиана (выметает движущееся) ---
    cap = min(len(seg), 64)
    vals = np.zeros((y1 - y0, x1 - x0, cap, 3), dtype=np.float32)
    cnt2 = np.zeros((y1 - y0, x1 - x0), dtype=np.int32)
    for k, (fi, _, _) in enumerate(seg):
        cx, cy = pos_list[k]
        sl = (slice(cy - y0, cy - y0 + h), slice(cx - x0, cx - x0 + w))
        rr = np.arange(sl[0].start, sl[0].stop)[:, None]
        cc = np.arange(sl[1].start, sl[1].stop)[None, :]
        slot = cnt2[rr, cc] % cap
        vals[rr, cc, slot, :] = fr_rgb[k]
        cnt2[rr, cc] += 1
    vals[cnt2 == 0] = np.nan
    with np.errstate(all='ignore'), warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        canvas_m = np.nanmedian(vals, axis=2)
    canvas = np.nan_to_num(canvas_m, nan=0.0).astype(np.uint8)
    canvas_b = blur2(canvas)

    # «кольца»: медиана изобретает смешанный цвет там, где граница объекта
    # (контур × фон). Признак: пиксель канвы не равен ни одному сэмплу,
    # а разброс сэмплов велик (зерно/дизеринг даёт малый разброс — не трогаем).
    eq_any = ((vals == canvas[:, :, None, :]).any(axis=3) &
              np.isfinite(vals[:, :, :, 0])).any(axis=2)
    with np.errstate(all='ignore'), warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        vrange = (np.nanmax(vals, axis=2) - np.nanmin(vals, axis=2)).max(axis=2)
    # незакрытые точки канвы имеют vrange=NaN -> отсечются сами
    ring = ~eq_any & (np.nan_to_num(vrange) > 60)  # canvas-координаты

    d = np.abs(canvas[:, :, None, :].astype(np.int32) -
               pal[None, None, :, :].astype(np.int32)).sum(axis=3)
    canvas_idx = np.argmin(d, axis=2).astype(np.uint8)
    png_idx, canvas_sz = writer.png_put(canvas_idx, pal888)
    writer.stats['canvases'] += 1

    # --- проход 3: остатки против финальной канвы и чанки ---
    emitted = 0
    prev_idx = None
    for k, (fi, _, _) in enumerate(seg):
        cx, cy = pos_list[k]
        vx, vy = cx - x0, cy - y0
        diff = np.abs(fr_b[k] - canvas_b[vy:vy + h - 1, vx:vx + w - 1]).max(axis=2)
        parts, rects = None, args.max_rects + 1
        bring = ring[vy:vy + h, vx:vx + w]
        for pan_th in (34, 50, 70, 95, 125, 160, 200):
            mask = np.zeros((h, w), dtype=bool)
            mask[1:, 1:] = diff > pan_th
            mask |= bring
            mask = remove_isolated(remove_isolated(mask))
            parts, rects = build_delta_parts(idxs[fi], mask, args)
            if rects <= args.max_rects:
                break

        if rects <= args.max_rects:
            body = delta_payload(parts)
            payload = struct.pack('<HHHHH', png_idx, x1 - x0, y1 - y0, vx, vy) + body
            writer._last_rects = rects
            writer.chunk(CHUNK_PAN, payload)
            if csv:
                sz = 4 + len(payload)
                csv.write('%d,pan,%d,%d,%d,%s\n' % (
                    frame_base + emitted, sz, rects, canvas_sz if emitted == 0 else 0, png_idx))
            if budget is not None:
                budget.feed(4 + len(payload) + (canvas_sz if emitted == 0 else 0))
        else:
            # фолбэк без мозаики: дельта от предыдущего кадра с лестницей
            # порогов; не влезло — полный PNG-ключ (BLOCK в панорамах запрещён)
            done = False
            if prev_idx is not None:
                dist_f = dist_lut[idxs[fi], prev_idx]
                for mult in (1.0, 1.7, 2.9, 5.0, 8.0):
                    mm = dist_f > (args.diff_thresh * mult)
                    mm = remove_isolated(remove_isolated(mm))
                    if not mm.any():
                        writer.chunk(CHUNK_EMPTY)
                        if csv:
                            csv.write('%d,empty,4,0,0,\n' % (frame_base + emitted))
                        if budget is not None:
                            budget.feed(4)
                        done = True
                        break
                    p2, r2 = build_delta_parts(idxs[fi], mm, args)
                    if r2 <= args.max_rects:
                        b2 = delta_payload(p2)
                        writer._last_rects = r2
                        writer.chunk(CHUNK_DELTA, b2)
                        if csv:
                            csv.write('%d,delta,%d,%d,0,%s\n' % (
                                frame_base + emitted, 4 + len(b2), r2, mult))
                        if budget is not None:
                            budget.feed(4 + len(b2))
                        done = True
                        break
            if not done:
                pk, fsz = writer.png_put(idxs[fi], pal888)
                writer._last_rects = 0
                writer.chunk(CHUNK_PNG, struct.pack('<H', pk))
                if csv:
                    csv.write('%d,png,%d,0,%d,\n' % (frame_base + emitted, 4 + 2, fsz))
                if budget is not None:
                    budget.feed(fsz + 6)
        prev_idx = idxs[fi]
        emitted += 1
    return emitted


# ------------------------- writer -------------------------

class ZvdWriter(object):
    def __init__(self, path, prefix, pal_count, try_filters=True, smooth=False):
        self.path = path
        self.prefix = prefix
        self.png_cache = PngCache(prefix, try_filters, smooth=smooth)
        self.f = open(path, 'wb')
        # резервируем место под заголовок с палитрой (24 + palCount*2)
        self.f.write(b'\x00' * (FIELD_SIZE + pal_count * 2))
        self.stats = {'png': 0, 'delta': 0, 'block': 0, 'empty': 0, 'pan': 0,
                      'bytes': {'png': 0, 'delta': 0, 'block': 0, 'empty': 4, 'pan': 0},
                      'png_file_bytes': 0, 'canvases': 0,
                      'soft': 0, 'soft_bytes': 0,
                      'rects_max': 0, 'chunk_max': 0}
        self._last_rects = 0

    @property
    def png_count(self):
        return self.png_cache.count

    def png_put(self, idx_arr, pal888):
        """Записывает (или находит в кэше) ключевой PNG -> (индекс, размер файла)."""
        return self.png_cache.put(idx_arr, pal888, self.stats)

    def chunk(self, ctype, payload=b''):
        size = len(payload)
        if size > 0xFFFFFF:
            raise ValueError('ZVD chunk exceeds the 24-bit size limit')
        self.f.write(bytes([ctype, size & 255, (size >> 8) & 255, (size >> 16) & 255]))
        if size:
            self.f.write(payload)
        name = {0: 'png', 1: 'delta', 2: 'block', 3: 'empty', 4: 'pan', 5: 'png'}[ctype]
        self.stats[name] += 1
        self.stats['bytes'][name] += 4 + size
        if name in ('delta', 'block', 'pan'):
            self.stats['rects_max'] = max(self.stats['rects_max'], self._last_rects)
        if size > self.stats['chunk_max']:
            self.stats['chunk_max'] = size

    def finish(self, tw, th, fps, frames, pal565):
        self.f.seek(0)
        header = bytearray()
        header += MAGIC
        header += bytes([VERSION, 1, min(255, fps), 0])
        header += struct.pack('<HH', tw, th)
        header += struct.pack('<I', frames)
        header += struct.pack('<HH', self.stats['rects_max'], len(pal565))
        header += struct.pack('<I', self.stats['chunk_max'])
        for v in pal565:
            header += struct.pack('<H', v)
        assert len(header) == FIELD_SIZE + 2 * len(pal565)
        self.f.write(bytes(header))
        self.f.close()


# ------------- эталонный декодер (для --preview, как на часах) -------------

def decode_zvd_to_frames(prefix):
    data = open(prefix + '.zvd', 'rb').read()
    assert data[:4] == MAGIC and data[4] == VERSION
    w, h = struct.unpack_from('<HH', data, 8)
    frames, = struct.unpack_from('<I', data, 12)
    pal_count, = struct.unpack_from('<H', data, 18)
    pal = np.zeros((pal_count, 3), dtype=np.uint8)
    for i in range(pal_count):
        v = struct.unpack_from('<H', data, 24 + i * 2)[0]
        r5, g6, b5 = (v >> 11) & 31, (v >> 5) & 63, v & 31
        pal[i] = ((r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2))

    def apply_regions(base, p, off):
        q = off + 1  # p[off] — число регионов, дальше сразу bbox
        for _ in range(p[off]):
            x0, y0, bw, bh = struct.unpack_from('<HHHH', p, q)
            q += 8
            rpos = 0
            total = bw * bh
            while q + 1 < len(p):
                skip, cnt = p[q], p[q + 1]
                q += 2
                if skip == 255:
                    break
                rpos += skip
                if cnt == 0:
                    continue
                if rpos >= total:
                    break
                c = p[q]
                q += 1
                while cnt > 0:
                    col = rpos % bw
                    line = min(bw - col, cnt)
                    base[y0 + (rpos - col) // bw, x0 + col: x0 + col + line] = c
                    rpos += line
                    cnt -= line

    base = np.zeros((h, w), dtype=np.uint8)
    out = []
    pos = FIELD_SIZE + pal_count * 2
    while pos < len(data):
        t = data[pos]
        size = data[pos + 1] | (data[pos + 2] << 8) | (data[pos + 3] << 16)
        p = data[pos + 4: pos + 4 + size]
        pos += 4 + size
        if t == CHUNK_PNG:
            kidx = p[0] | (p[1] << 8)
            im = Image.open('%s_kf%03d.png' % (prefix, kidx))
            if im.size != (w, h):
                # софт-ключ: часы растягивают его своим скейлером; для
                # согласованности цепочки дельт берём nearest-апскейл
                im = im.resize((w, h), Image.NEAREST)
            base = np.array(im)
        elif t == CHUNK_DELTA:
            apply_regions(base, p, 0)
        elif t == CHUNK_PAN:
            png_idx, cw, chh, vx, vy = struct.unpack_from('<HHHHH', p, 0)
            img = np.array(Image.open('%s_kf%03d.png' % (prefix, png_idx)))
            assert img.shape[0] == chh and img.shape[1] == cw, 'canvas png dims'
            base[:, :] = img[vy:vy + h, vx:vx + w]
            if len(p) > 11:
                apply_regions(base, p, 10)
        elif t == CHUNK_BLOCK:
            cw, chh = p[0], p[1]
            cols = w // cw
            q, rpos = 2, 0
            total = (w // cw) * (h // chh)
            while rpos < total and q + 1 < len(p):
                cnt, c = p[q], p[q + 1]
                q += 2
                if cnt == 0:
                    continue
                while cnt > 0:
                    col = rpos % cols
                    line = min(cols - col, cnt)
                    y = (rpos - col) // cols
                    base[y * chh: (y + 1) * chh, col * cw: (col + line) * cw] = c
                    rpos += line
                    cnt -= line
        out.append(Image.fromarray(pal[base]).resize((w * 2, h * 2), Image.NEAREST))
    assert len(out) == frames
    return out


# ------------------------- контроллер бюджета -------------------------

class BudgetCtl(object):
    """Адаптивный порог «заметности» под целевой размер файла.

    По EMA байт на кадр подтягивает множитель порога: файл толстеет —
    порог растёт (меньше пикселей в дельтах), файл худеет — порог
    спускается обратно к базовому. PNG-ключи считаются в стоимость кадра
    целиком, поэтому дорогие сцены автоматически уплотняются."""

    def __init__(self, target_bytes, n_frames, base_thresh):
        self.budget = max(1.0, target_bytes / max(1, n_frames))
        self.base = base_thresh
        self.q = 1.0
        self.ema = None

    def thresh(self):
        return self.base * self.q

    def feed(self, frame_bytes):
        if self.ema is None:
            self.ema = float(frame_bytes)
        else:
            self.ema = 0.85 * self.ema + 0.15 * frame_bytes
        if self.ema > 1.20 * self.budget:
            self.q = min(6.0, self.q * 1.08)
        elif self.ema < 0.70 * self.budget:
            self.q = max(1.0, self.q / 1.08)


# ------------------------- main -------------------------

def main():
    ap = argparse.ArgumentParser(description='ZVD-4 encoder v5 (Zepp OS video codec)')
    ap.add_argument('input')
    ap.add_argument('-o', '--out', default='anime')
    ap.add_argument('--fps', type=int, default=6)
    ap.add_argument('--w', type=int, default=200)
    ap.add_argument('--h', type=int, default=150)
    ap.add_argument('--colors', type=int, default=32,
                    choices=[2, 4, 8, 16, 32, 48, 64],
                    help='размер палитры; 32+ заметно честнее для тёмных сцен (нужен пропатченный player.js)')
    ap.add_argument('--legacy-16', action='store_true',
                    help='ужать палитру до 16 цветов (для НЕпропатченного плеера, читающего только 56 байт заголовка)')
    ap.add_argument('--max-rects', type=int, default=280,
                    help='потолок прямоугольников на кадр; на часах каждый FILL_RECT это setProperty (~0.2-0.3 мс): 280 = запас по latency')
    ap.add_argument('--regions', type=int, default=6, help='макс. регионов (bbox) на дельта-кадр, 1-8')
    ap.add_argument('--band-gap', type=int, default=3)
    ap.add_argument('--diff-thresh', type=float, default=24.0,
                    help='порог заметности; реальное видео: 24-36')
    ap.add_argument('--big-change', type=float, default=0.50)
    ap.add_argument('--png-min-gap', type=int, default=12)
    ap.add_argument('--residue-pct', type=float, default=0.6,
                    help='браковать дельту (вставить полный PNG-ключ), если после докраски заметно недокрашено больше этого %% кадра; больше = реже ключи, меньше размер, чуть грязнее динамика')
    ap.add_argument('--png-every', type=int, default=900)
    ap.add_argument('--max-png', type=int, default=500)
    ap.add_argument('--no-pan', dest='pan', action='store_false', default=True,
                    help='отключить детектор панорам')
    ap.add_argument('--pan-range', type=int, default=160, help='макс. дрейф панорамы, пикселей')
    ap.add_argument('--pan-cost', type=float, default=0.22, help='доп. несовпадение при сдвиге (0-1)')
    ap.add_argument('--min-seg', type=int, default=4, help='мин. кадров в панорамном сегменте')
    ap.add_argument('--max-seg', type=int, default=24,
                    help='макс. кадров в сегменте: длинные копят дрейф снапа (двоение/смаз фона), после 24 кадра канва пересшивается заново')
    ap.add_argument('--subs-crop', dest='keep_subs', action='store_true', default=True)
    ap.add_argument('--no-subs-crop', dest='keep_subs', action='store_false')
    ap.add_argument('--subs-lift', type=int, default=0,
                    help='высота чёрной зоны под субтитрами, px ЭКРАНА (0 = картинка на весь кадр, сабы как в источнике; 36-46 = зона под сабы)')
    ap.add_argument('--subs-trim', type=int, default=0,
                    help='отрезать мёртвое пространство НИЖЕ субтитров, px эталона 240p (сабы опускаются ниже; не задевайте сами сабы!)')
    ap.add_argument('--block', choices=['mode', 'avg'], default='avg',
                    help='заполнение блока 2x2: avg = средний цвет (мягче), mode = большинство (резче, выбивает пиксели)')
    ap.add_argument('--dither', choices=['off', 'fs', 'bayer'], default='off',
                    help='дизеринг при квантовании: fs = Флойд-Стейнберг (честнее градиенты, +размер), bayer = регулярный паттерн (RLE жмёт лучше)')
    ap.add_argument('--sharp', action='store_true',
                    help='резче: без смягчения + лёгкая нерезкая маска (шумнее, больше блоков/размер)')
    ap.add_argument('--no-soft', dest='soft', action='store_false', default=True,
                    help='отключить софт-ключи (полуразмерные PNG вместо BLOCK-мозаики при резких изменениях); по умолчанию ВКЛ')
    ap.add_argument('--samples', type=int, default=48, help='кадров на построение палитры (было 24)')
    ap.add_argument('--kmeans', type=int, default=4, help='итерации k-means поверх медианного среза (0 = как раньше)')
    ap.add_argument('--pal-boost', type=int, default=2,
                    help='слотов палитры, резервируемых под яркие цвета (жёлтый/красный), 0 = выключить; спасает редкие сочные сцены на тёмных сериалах')
    ap.add_argument('--fast-png', action='store_true',
                    help='не перебирать PNG-фильтры (быстрее, ключи чуть больше)')
    ap.add_argument('--no-smooth-keys', dest='smooth_keys', action='store_false', default=True,
                    help='не чистить одиночное зерно на PNG-ключах (чистка сжимает ключи на 10-18%%, глазом почти неотличимо)')
    ap.add_argument('--target-mb', type=float, default=0.0,
                    help='целевой размер (МБ, zvd+png): порог заметности подтягивается на лету')
    ap.add_argument('--v4-compat', action='store_true',
                    help='вести себя как v4: PIL-PNG, 24 сэмпла, без k-means и дедупа (baseline/сравнение)')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--preview', action='store_true', help='написать <out>_preview.gif')
    ap.add_argument('--stats', action='store_true', help='написать <out>_stats.csv')
    args = ap.parse_args()

    global COMPAT_V4
    if args.v4_compat:
        COMPAT_V4 = True
        args.samples = 24
        args.kmeans = 0
        args.fast_png = True
        print('[i] --v4-compat: режим v4 (PIL-PNG, без k-means/дедупа)')

    args.regions = max(1, min(8, args.regions))
    tw = (args.w // 4) * 4
    th = (args.h // 4) * 4

    if args.fps > 12:
        print('[!] fps=%d: плеер тикает не чаще ~12.5 fps (период >= 80 мс).' % args.fps)
        print('    Кадры будут играться МЕДЛЕННЕЕ задуманного. Рекомендую --fps 10..12.')
    if args.colors > 16 and not args.v4_compat:
        print('[i] colors=%d: нужен пропатченный player.js (чтение полного заголовка).' % args.colors)
        print('    Старый плеер читает только 56 байт -> цвета с 17-го станут чёрными.')
        print('    Либо возьми --legacy-16.')
    if args.legacy_16 and args.colors > 16:
        args.colors = 16
        print('[i] --legacy-16: палитра ужата до 16 цветов.')

    is_gif = args.input.lower().endswith('.gif')
    raw_iter = iter_gif(args.input, args.fps) if is_gif else iter_video(args.input, args.fps)

    print('[1/4] строю глобальную палитру (%d цветов, %d сэмплов, k-means x%d)...'
          % (args.colors, args.samples, args.kmeans))
    rgbs, frames = build_palette(
        (fit_to_target(f, tw, th, args.keep_subs, args.subs_lift,
                            args.subs_trim, args.sharp) for f in raw_iter),
        tw, th, args.colors, args.samples, args.kmeans, args.pal_boost)
    if args.limit:
        frames = frames[: args.limit]
    pal565, pal888 = snap_to_rgb565(rgbs)
    # дедуп цветов после привязки к RGB565 (соседние могут совпасть —
    # дубликаты в палитре только тратят записи)
    uniq = []
    seen = set()
    for v888, v565 in zip(pal888, pal565):
        if v565 in seen:
            continue
        seen.add(v565)
        uniq.append(v888)
    if len(uniq) != len(pal888):
        print('     после привязки к RGB565 палитра ужата: %d -> %d' % (len(pal888), len(uniq)))
    pal888 = uniq
    pal565, _ = snap_to_rgb565(pal888)
    pal_img = make_palette_img(pal888)
    dist_lut = make_dist_lut(pal888)
    print('     палитра RGB565:', ', '.join('#%04x' % v for v in pal565))

    print('[2/4] квантую кадры...')
    idxs = [quantize_frame(f, pal_img, tw, th, args.dither) for f in frames]
    frames = None  # освобождаем PIL-копии

    segments = []
    if args.pan and len(idxs) > 5:
        print('[3/4] ищу панорамы (сдвиги камеры)...')
        shifts = [(2.0, 0, 0, 0.0)]  # кадр 0: данных о сдвиге нет (не панорама)
        for i in range(1, len(idxs)):
            shifts.append(estimate_shift(idxs[i - 1], idxs[i], dist_lut))
            if i % 300 == 0:
                print('     ...%d/%d' % (i, len(idxs)))
        segments = build_segments(shifts, args)
        print('     сегментов панорам: %d (кадров в них: %d)'
              % (len(segments), sum(len(s) for s in segments)))
    else:
        print('[3/4] детектор панорам выключен/не применим')

    budget = None
    if args.target_mb > 0:
        budget = BudgetCtl(args.target_mb * 1048576.0, len(idxs), args.diff_thresh)
        print('[3.5/4] бюджет %.2f МБ (~%d Б/кадр)' % (args.target_mb, budget.budget))

    zvd_path = args.out + '.zvd'
    writer = ZvdWriter(zvd_path, args.out, len(pal565), try_filters=not args.fast_png,
                       smooth=args.smooth_keys and not args.v4_compat)
    csv = None
    if args.stats:
        csv = open(args.out + '_stats.csv', 'w')
        csv.write('frame,type,bytes,rects,file_bytes,mult\n')

    seg_start = {}
    for seg in segments:
        seg_start[seg[0][0]] = seg

    base = None
    prev_emit = 'png'
    frames_since_png = 10 ** 9
    frames_done = 0
    i = 0
    n_total = len(idxs)

    print('[4/4] кодирую %d кадров...' % n_total)
    reported = 0
    while i < n_total:
        if i >= reported + 300:
            reported = i
            print('     ...%d/%d' % (i, n_total))
        if i in seg_start:
            seg = seg_start[i]
            used = encode_segment(writer, seg, idxs, args, pal888, dist_lut, csv,
                                  frames_done, budget)
            frames_done += used
            frames_since_png = 0
            base = idxs[seg[-1][0]]
            i = seg[-1][0] + 1  # следующий сегмент может начинаться на последнем кадре этого
            continue

        idx = idxs[i]
        dth = args.diff_thresh if budget is None else budget.thresh()
        if prev_emit in ('soft', 'block'):
            # после мягкого ключа кадр «размыт» — следующий дельта-кадр
            # красим агрессивнее (ремонт), иначе остатки размытия живут долго
            dth *= 0.7

        if base is None:
            emit = 'png'
        else:
            dist = dist_lut[idx, base]
            mask = dist > dth
            mask = remove_isolated(mask)
            mask = remove_isolated(mask)
            changed = int(mask.sum())
            ratio = changed / float(mask.size)
            can_png = writer.png_cache.count < args.max_png

            if changed == 0:
                emit = 'empty'
            elif ratio >= args.big_change or frames_since_png >= args.png_every:
                # Резкое изменение (склейка/взрыв/тряска). Полный PNG — если
                # позволяет гэп; иначе СОФТ-ключ: полуразмерный PNG, часы
                # растягивают его своим скейлером — плавно, без «8-битных
                # кубиков»; дешевле мозаики и по байтам, и по latency.
                if can_png and frames_since_png >= min(args.png_min_gap, 6):
                    emit = 'png'
                elif args.soft and can_png and frames_since_png >= 1:
                    emit = 'soft'
                elif can_png:
                    emit = 'png'
                else:
                    emit = 'block'
            else:
                # пробуем дельту, поднимая порог, если не влезает в пул
                # (ранги до x8: панорама лучше грубой дельты, чем 2x2-кубики)
                emit = 'delta'
                # маске меня оставляем ~75% пула: остаток — докраске кромок
                # (репейнт ниже), иначе в динамике снова появляется «след»
                core_budget = max(16, int(args.max_rects * 0.75))
                for mult in (1.0, 1.7, 2.9, 5.0, 8.0):
                    mm = dist > (dth * mult)
                    mm = remove_isolated(mm)
                    mm = remove_isolated(mm)
                    if not mm.any():
                        emit = 'empty'
                        break
                    parts, rects = build_delta_parts(idx, mm, args)
                    if rects <= core_budget:
                        # ДОКРАСКА по СВЯЗНОСТИ (гасит «след» за объектами):
                        # после лестницы (в шторме до x5-x8) и iso-фильтра
                        # остаётся заметное непокрашенным: кромки объектов,
                        # «след» на бывших позициях. Остаток докрашиваем:
                        # сначала ВСЁ, если влезает; иначе только связные
                        # раны (кромки/след), зерно-одиночки — потом; если
                        # и это не влезает — только длинные раны.
                        resid = (dist > dth) & ~mm
                        for minlen in (1, 2, 4, 7):
                            if not resid.any():
                                break
                            rc = coherent_mask(resid, minlen)
                            if not rc.any():
                                continue
                            p2, r2 = build_delta_parts(idx, mm | rc, args)
                            if r2 <= args.max_rects:
                                parts, rects, mm = p2, r2, mm | rc
                                break
                        # КОНТРОЛЬ КАЧЕСТВА ДЕЛЬТЫ: если и после докраски
                        # заметных пикселей много (шумная сцена, всё в
                        # движении), дельта бракуется — полный PNG-ключ
                        # стоит считанные сотни байт, а кадр даёт ТОЧНЫЙ.
                        sim_t = base.copy()
                        sim_t[mm] = idx[mm]
                        residue = int((dist_lut[idx, sim_t] > dth).sum())
                        if (residue > max(120, int(mask.size * (args.residue_pct / 100.0)))
                                and can_png and frames_since_png >= 2):
                            emit = 'png'  # вверх по коду: полный ключ
                            break
                        payload = delta_payload(parts)
                        writer._last_rects = rects
                        writer.chunk(CHUNK_DELTA, payload)
                        if csv:
                            csv.write('%d,delta,%d,%d,0,%s\n' % (frames_done, len(payload) + 4, rects, mult))
                        if budget is not None:
                            budget.feed(len(payload) + 4)
                        # ВАЖНО: часы красят mm поверх СТАРОГО экрана (base),
                        # а не получают idx целиком. Новая база обязана быть
                        # ровно тем, что реально видно, иначе субпороговая
                        # «недокраска» накапливается кадрами -> хвосты за
                        # движущимися объектами и «съеденные» градиенты.
                        sim = base.copy()
                        sim[mm] = idx[mm]
                        base = sim
                        frames_since_png += 1
                        frames_done += 1
                        i += 1
                        break
                else:
                    # Дельта не влезла даже на x8 (грязь/тряска/много движения).
                    # Полный PNG-ключ: после оптимизированного райтера это
                    # дёшево, а на часах 1 drawImage БЫСТРЕЕ, чем пачка
                    # FILL_RECT. Софт-ключ — только когда PNG исчерпаны.
                    emit = 'png' if can_png else ('soft' if args.soft else 'block')

        if emit == 'delta':
            continue

        if emit == 'png' and writer.png_cache.count < args.max_png:
            pk, fsz = writer.png_put(idx, pal888)
            writer._last_rects = 0
            writer.chunk(CHUNK_PNG, struct.pack('<H', pk))
            if csv:
                csv.write('%d,png,%d,0,%d,\n' % (frames_done, 4 + 2, fsz))
            if budget is not None:
                budget.feed(fsz + 6)
            frames_since_png = 0
            base = idx
        elif emit == 'soft':
            # полуразмерный ключ: сетка усреднённых 2x2 как PNG-файл.
            # Часы рисуют его растянутым на весь кадр (drawImage масштабирует
            # сам) — плавное размытие вместо BLOCK-кубиков, 1 виджет-операция
            # вместо сотен FILL_RECT. base = nearest-апскейл (ровно то, что
            # видно на часах), чтобы следующие дельты считались честно.
            half, gw, gh = blockify(idx, 2, args.colors, pal888, 'avg')
            pk, fsz = writer.png_put(half, pal888)
            writer._last_rects = 0
            writer.chunk(CHUNK_PNG, struct.pack('<H', pk))
            if csv:
                csv.write('%d,soft,%d,0,%d,\n' % (frames_done, 4 + 2, fsz))
            if budget is not None:
                budget.feed(fsz + 6)
            writer.stats['soft'] += 1
            writer.stats['soft_bytes'] += fsz
            up = np.repeat(np.repeat(half, 2, axis=0), 2, axis=1)
            nb = np.zeros((th, tw), dtype=np.uint8)
            nb[: up.shape[0], : up.shape[1]] = up
            base = nb
            frames_since_png += 1
        elif emit == 'empty':
            writer._last_rects = 0
            writer.chunk(CHUNK_EMPTY)
            if csv:
                csv.write('%d,empty,4,0,0,\n' % frames_done)
            if budget is not None:
                budget.feed(4)
            frames_since_png += 1
        else:  # block
            emitted = False
            for b in (2, 4, 8):
                blocks, gw, gh = blockify(idx, b, args.colors, pal888, args.block)
                ops, rects = pack_block_ops(blocks, gw, gh)
                if rects <= args.max_rects:
                    payload = bytes([b, b]) + bytes(ops)
                    writer._last_rects = rects
                    writer.chunk(CHUNK_BLOCK, payload)
                    if csv:
                        csv.write('%d,block,%d,%d,0,\n' % (frames_done, len(payload) + 4, rects))
                    if budget is not None:
                        budget.feed(len(payload) + 4)
                    up = np.repeat(np.repeat(blocks, b, axis=0), b, axis=1)
                    nb = np.zeros((th, tw), dtype=np.uint8)
                    nb[: up.shape[0], : up.shape[1]] = up
                    base = nb
                    frames_since_png += 1
                    emitted = True
                    break
            if not emitted:
                blocks, gw, gh = blockify(idx, 8, args.colors, pal888, args.block)
                ops, rects = pack_block_ops(blocks, gw, gh)
                payload = bytes([8, 8]) + bytes(ops)
                writer._last_rects = rects
                writer.chunk(CHUNK_BLOCK, payload)
                if csv:
                    csv.write('%d,block,%d,%d,0,\n' % (frames_done, len(payload) + 4, rects))
                if budget is not None:
                    budget.feed(len(payload) + 4)
                up = np.repeat(np.repeat(blocks, 8, axis=0), 8, axis=1)
                nb = np.zeros((th, tw), dtype=np.uint8)
                nb[: up.shape[0], : up.shape[1]] = up
                base = nb
                frames_since_png += 1
        if emit in ('png', 'soft', 'empty', 'block'):
            prev_emit = emit
        frames_done += 1
        i += 1

    writer.finish(tw, th, args.fps, frames_done, pal565)
    if csv:
        csv.close()

    st = writer.stats
    zvd_size = os.path.getsize(zvd_path)
    png_bytes = st['png_file_bytes']
    total = zvd_size + png_bytes
    dur = frames_done / float(args.fps)
    print('')
    print('=' * 50)
    print('Кадров:            %d  (%.1f мин @ %d fps)' % (frames_done, dur / 60.0, args.fps))
    print('Панорамных:        %d  (сегментов %d, сшитых фонов %d)  (%.1f КБ)'
          % (st['pan'], len(segments), st['canvases'], st['bytes']['pan'] / 1024.0))
    print('Дельта-кадров:     %d  (ср. %.0f байт)' % (st['delta'], st['bytes']['delta'] / max(1, st['delta'])))
    print('EMPTY:             %d' % st['empty'])
    print('Блочных:           %d (%.0f%%)  (%.1f КБ)' % (
        st['block'], 100.0 * st['block'] / max(1, frames_done), st['bytes']['block'] / 1024.0))
    print('PNG-ключей:        %d полных + %d софт  (файлы %.1f КБ)'
          % (st['png'] - st['soft'], st['soft'], png_bytes / 1024.0))
    if st['soft']:
        print('Софт-ключей:       %d (%.1f КБ) — плавные вставки вместо мозаики'
              % (st['soft'], st['soft_bytes'] / 1024.0))
    if writer.png_cache.repeats:
        print('Дедуп ключей:      %d повторов пропущено' % writer.png_cache.repeats)
    print('Макс. прям.:       %d (потолок пулов на часах: 576)' % st['rects_max'])
    print('Макс. чанк:        %d Б' % st['chunk_max'])
    print('ИТОГО:             %.2f МБ' % (total / 1048576.0))
    print('Битрейт:           %.1f КБ/с' % (total / 1024.0 / max(0.001, dur)))
    print('=' * 50)
    if st['rects_max'] > 576:
        print('[!] maxRects %d > 576 — пул на часах обрежет лишние прямоугольники.' % st['rects_max'])
        print('    Уменьши --max-rects (например, 500) и перекодируй.')
    if writer.png_cache.count >= args.max_png:
        print('[!] PNG упёрлись в лимит --max-png=%d.' % args.max_png)
        print('    Подними --max-png или увеличь --png-min-gap.')

    if args.preview:
        print('Пишу preview (эталонный декодер, как на часах)...')
        fr = decode_zvd_to_frames(args.out)
        # Палитра превью ДОЛЖНА строиться по всем кадрам, а не по первому:
        # если ролик начинается с чёрного кадра, PIL иначе сохраняет гиф
        # в ч/б палитру первого кадра (полосы + «серо-чёрно-белое»).
        pal_preview = Image.new('P', (1, 1))
        flat = []
        for rgb in pal888:
            flat.extend(rgb)
        pal_preview.putpalette(flat)
        fr_q = []
        for f in fr:
            q = f.convert('RGB').quantize(palette=pal_preview, dither=Image.Dither.NONE)
            fr_q.append(q)
        fr_q[0].save(args.out + '_preview.gif', save_all=True,
                     append_images=fr_q[1:], duration=int(1000 / args.fps),
                     loop=0, optimize=False)
        print('  -> %s_preview.gif (%d кадров)' % (args.out, len(fr)))


if __name__ == '__main__':
    main()
