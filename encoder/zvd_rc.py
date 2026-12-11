"""ZVD-5 "RC": компактные чанки на адаптивном арифметическом кодере.

Зачем. До 1.2.3 ключ был PNG (~1.4 КБ), а после перехода на RLE-ключи
(тип 6: пары [счётчик][цвет] по 2 байта на ран) тот же кадр стал весить
3-6 КБ, и файл вырос примерно вдвое. Дельты (тип 1) тоже хранятся
«растянуто»: 3 байта на ран, из них две трети — одиночные пиксели.

Что тут. Те же самые прямоугольники (картинка на часах не меняется ни на
пиксель), но записанные плотнее:

  тип 7  DELTA_RC — замена типа 1.
  тип 8  KEY_RC   — замена типа 6 (сегментированный полный ключ).

Оба тела — поток адаптивного бинарного range-кодера (как в LZMA: 11-битные
вероятности, сдвиг 5). Модель сбрасывается в начале КАЖДОГО чанка, поэтому
перемотка на любой ключ по-прежнему самодостаточна; ничего не переносится
между кадрами. Декодер на часах — простой цикл без аллокаций на кадр
(см. cool-project/utils/zvd.js: decodeDeltaRc / forEachKeyRc).

Ключ (тип 8) кодируется «как факс G4»: каждая строка сравнивается с
предыдущей, граница рана чаще всего лежит в той же колонке (±2), а цвет
рана почти всегда совпадает с цветом над ним. На плоских сценах это втрое
меньше прежнего RLE.

Дельта (тип 7): те же (skip, cnt, color), но skip/cnt — адаптивный
Exp-Golomb, цвет — бинарное дерево, bbox регионов — по 8 бит вместо 16.

Формат тела:

  DELTA_RC payload = rc-поток:
      4 бита colorBits, 4 бита nRegions,
      на регион: x, y, (w-1), (h-1) по nb(W-1)/nb(H-1) бит
        (nb(v) = max(1, v.bit_length())), затем ops:
        [more=1][skip][cnt-1][color] ... [more=0]
  KEY_RC payload = [u16 palCount][палитра] [ub u8][u16 split] rc-поток:
      4 бита colorBits; сетка верха (W/ub x split/ub), сетка полосы
      (W x H-split), каждая — строки сверху вниз.

Хвост rc-потока, которого не хватает, декодер дополняет нулями (энкодер
отрезает нулевые байты в конце).
"""
from __future__ import annotations

import struct

import numpy as np

PROB_BITS = 11
PROB_ONE = 1 << PROB_BITS
PROB_INIT = PROB_ONE // 2
MOVE_BITS = 5
TOP = 1 << 24

CHUNK_DELTA_RC = 7
CHUNK_KEY_RC = 8


# ------------------------------- range coder -------------------------------

class RcEncoder:
    def __init__(self) -> None:
        self.low = 0
        self.range = 0xFFFFFFFF
        self.cache = 0
        self.cache_size = 1
        self.out = bytearray()

    def _shift_low(self) -> None:
        if self.low < 0xFF000000 or self.low >= 0x100000000:
            carry = self.low >> 32
            temp = self.cache
            while True:
                self.out.append((temp + carry) & 0xFF)
                temp = 0xFF
                self.cache_size -= 1
                if self.cache_size == 0:
                    break
            self.cache = (self.low >> 24) & 0xFF
        self.cache_size += 1
        self.low = (self.low & 0x00FFFFFF) << 8

    def bit(self, probs: list, i: int, bit: int) -> None:
        p = probs[i]
        bound = (self.range >> PROB_BITS) * p
        if bit:
            self.low += bound
            self.range -= bound
            probs[i] = p - (p >> MOVE_BITS)
        else:
            self.range = bound
            probs[i] = p + ((PROB_ONE - p) >> MOVE_BITS)
        while self.range < TOP:
            self.range = (self.range << 8) & 0xFFFFFFFF
            self._shift_low()

    def direct(self, value: int, nbits: int) -> None:
        for k in range(nbits - 1, -1, -1):
            self.range >>= 1
            if (value >> k) & 1:
                self.low += self.range
            while self.range < TOP:
                self.range = (self.range << 8) & 0xFFFFFFFF
                self._shift_low()

    def finish(self) -> bytes:
        # любое число из [low, low+range) годится; берём с максимумом нулей
        # в младших битах — хвост из нулей отрезаем (декодер дополняет нулями)
        hi = self.low + self.range
        for k in range(32, -1, -1):
            mask = (1 << k) - 1
            v = (self.low + mask) & ~mask
            if v < hi:
                self.low = v
                break
        for _ in range(5):
            self._shift_low()
        data = bytes(self.out[1:])  # первый байт LZMA-потока всегда 0
        return data.rstrip(b"\x00")


class RcDecoder:
    """Эталонный декодер (то же самое делает JS на часах)."""

    def __init__(self, data: bytes, pos: int = 0, end: int | None = None) -> None:
        self.data = data
        self.pos = pos
        self.end = len(data) if end is None else end
        self.range = 0xFFFFFFFF
        self.code = 0
        for _ in range(4):
            self.code = (self.code << 8) | self._next()

    def _next(self) -> int:
        b = self.data[self.pos] if self.pos < self.end else 0
        self.pos += 1
        return b

    def bit(self, probs: list, i: int) -> int:
        p = probs[i]
        bound = (self.range >> PROB_BITS) * p
        if self.code < bound:
            self.range = bound
            probs[i] = p + ((PROB_ONE - p) >> MOVE_BITS)
            b = 0
        else:
            self.range -= bound
            self.code -= bound
            probs[i] = p - (p >> MOVE_BITS)
            b = 1
        if self.range < TOP:
            self.range = (self.range << 8) & 0xFFFFFFFF
            self.code = ((self.code << 8) | self._next()) & 0xFFFFFFFF
        return b

    def direct(self, nbits: int) -> int:
        v = 0
        for _ in range(nbits):
            self.range >>= 1
            if self.code >= self.range:
                self.code -= self.range
                v = (v << 1) | 1
            else:
                v <<= 1
            if self.range < TOP:
                self.range = (self.range << 8) & 0xFFFFFFFF
                self.code = ((self.code << 8) | self._next()) & 0xFFFFFFFF
        return v


# ------------------------------ модели символов ------------------------------

EG_SIZE = 72  # слотов вероятностей на один Exp-Golomb


def _eg_encode(rc: RcEncoder, probs: list, base: int, value: int) -> None:
    """Адаптивный Exp-Golomb числа value >= 0."""
    v1 = value + 1
    n = v1.bit_length()
    for i in range(n - 1):
        rc.bit(probs, base + min(i, 15), 1)
    rc.bit(probs, base + min(n - 1, 15), 0)
    m = n - 1  # сколько бит мантиссы
    if m >= 1:
        b1 = (v1 >> (m - 1)) & 1
        rc.bit(probs, base + 16 + n, b1)
        if m >= 2:
            b2 = (v1 >> (m - 2)) & 1
            rc.bit(probs, base + 36 + n * 2 + b1, b2)
            if m >= 3:
                rc.direct(v1 & ((1 << (m - 2)) - 1), m - 2)


def _eg_decode(rc: RcDecoder, probs: list, base: int) -> int:
    n = 1
    while rc.bit(probs, base + min(n - 1, 15)):
        n += 1
        if n > 24:
            raise ValueError("битый Exp-Golomb")
    m = n - 1
    v1 = 1
    if m >= 1:
        b1 = rc.bit(probs, base + 16 + n)
        v1 = (v1 << 1) | b1
        if m >= 2:
            b2 = rc.bit(probs, base + 36 + n * 2 + b1)
            v1 = (v1 << 1) | b2
            if m >= 3:
                v1 = (v1 << (m - 2)) | rc.direct(m - 2)
    return v1 - 1


def _tree_encode(rc: RcEncoder, probs: list, base: int, nbits: int, value: int) -> None:
    node = 1
    for k in range(nbits - 1, -1, -1):
        b = (value >> k) & 1
        rc.bit(probs, base + node, b)
        node = (node << 1) | b


def _tree_decode(rc: RcDecoder, probs: list, base: int, nbits: int) -> int:
    node = 1
    for _ in range(nbits):
        node = (node << 1) | rc.bit(probs, base + node)
    return node - (1 << nbits)


def color_bits(palette_count: int) -> int:
    return max(1, (max(1, palette_count) - 1).bit_length())


def _nb(v: int) -> int:
    return max(1, int(v).bit_length())


# ---------------------------------- дельта ----------------------------------

_D_MORE = 0
_D_SKIP = 1                      # 3 класса
_D_CNT = _D_SKIP + 3 * EG_SIZE   # 2 класса
_D_COL = _D_CNT + 2 * EG_SIZE    # дерево до 8 бит
_D_TOTAL = _D_COL + 256


def parse_delta_ops(payload: bytes) -> list:
    """Разбор тела дельты типа 1 -> [(x, y, w, h, [(skip, cnt, color)])].

    skip>254 в старом формате — цепочка [254,0]; здесь она складывается
    в один skip.
    """
    regions = []
    n = payload[0]
    p = 1
    for _ in range(n):
        x, y, w, h = struct.unpack_from("<HHHH", payload, p)
        p += 8
        ops = []
        carry = 0
        while True:
            skip, cnt = payload[p], payload[p + 1]
            p += 2
            if skip == 255:
                break
            if cnt == 0:
                carry += skip
                continue
            color = payload[p]
            p += 1
            ops.append((skip + carry, cnt, color))
            carry = 0
        regions.append((x, y, w, h, ops))
    return regions


def encode_delta_rc(regions: list, width: int, height: int, palette_count: int) -> bytes:
    """regions: [(x, y, w, h, [(skip, cnt, color), ...]), ...]."""
    if len(regions) > 15:
        raise ValueError("слишком много регионов")
    cb = color_bits(palette_count)
    xb, yb = _nb(width - 1), _nb(height - 1)
    rc = RcEncoder()
    probs = [PROB_INIT] * _D_TOTAL
    rc.direct(cb, 4)
    rc.direct(len(regions), 4)
    for (x, y, w, h, ops) in regions:
        if not (0 <= x < width and 0 <= y < height and 1 <= w <= width and 1 <= h <= height):
            raise ValueError("bbox региона вне кадра")
        rc.direct(x, xb)
        rc.direct(y, yb)
        rc.direct(w - 1, xb)
        rc.direct(h - 1, yb)
        prev_skip_class, prev_cnt_class = 2, 0
        for (skip, cnt, color) in ops:
            if color >= (1 << cb):
                raise ValueError("цвет не помещается в colorBits")
            rc.bit(probs, _D_MORE, 1)
            _eg_encode(rc, probs, _D_SKIP + prev_skip_class * EG_SIZE, skip)
            _eg_encode(rc, probs, _D_CNT + prev_cnt_class * EG_SIZE, cnt - 1)
            _tree_encode(rc, probs, _D_COL, cb, color)
            prev_skip_class = 0 if skip == 0 else (1 if skip < 8 else 2)
            prev_cnt_class = 0 if cnt == 1 else 1
        rc.bit(probs, _D_MORE, 0)
    return rc.finish()


def delta_to_rc(legacy_payload: bytes, width: int, height: int, palette_count: int) -> bytes:
    """Тело дельты типа 1 -> тело типа 7 (те же прямоугольники)."""
    return encode_delta_rc(parse_delta_ops(legacy_payload), width, height, palette_count)


def decode_delta_rc(payload: bytes, width: int, height: int) -> list:
    """Эталон: [(x, y, w, h, color)] — ровно те прямоугольники, что рисуют часы."""
    rc = RcDecoder(payload)
    probs = [PROB_INIT] * _D_TOTAL
    cb = rc.direct(4)
    n_regions = rc.direct(4)
    xb, yb = _nb(width - 1), _nb(height - 1)
    rects = []
    for _ in range(n_regions):
        bx = rc.direct(xb)
        by = rc.direct(yb)
        bw = rc.direct(xb) + 1
        bh = rc.direct(yb) + 1
        total = bw * bh
        pos = 0
        prev_skip_class, prev_cnt_class = 2, 0
        while rc.bit(probs, _D_MORE):
            skip = _eg_decode(rc, probs, _D_SKIP + prev_skip_class * EG_SIZE)
            cnt = _eg_decode(rc, probs, _D_CNT + prev_cnt_class * EG_SIZE) + 1
            color = _tree_decode(rc, probs, _D_COL, cb)
            prev_skip_class = 0 if skip == 0 else (1 if skip < 8 else 2)
            prev_cnt_class = 0 if cnt == 1 else 1
            pos += skip
            if pos >= total:
                break
            count, px = cnt, pos
            while count > 0:
                col = px % bw
                line = min(bw - col, count)
                rects.append((bx + col, by + (px - col) // bw, line, 1, color))
                px += line
                count -= line
            pos += cnt
    return rects


# ----------------------------------- ключ -----------------------------------

_K_MODE = 0                          # 5 классов x 4 решения
_K_H = _K_MODE + 5 * 4               # Exp-Golomb длины горизонтального рана
_K_HIT = _K_H + EG_SIZE              # 4 режима x 2 кандидата
_K_COL = _K_HIT + 8                  # дерево цвета
_K_TOTAL = _K_COL + 256

_MODE_START, _MODE_V0, _MODE_V1, _MODE_V2, _MODE_H = 0, 1, 2, 3, 4


def _row_changes(ref, width: int) -> list:
    """Позиции x (1..W-1), где ref[x] != ref[x-1], плюс W в конце."""
    if ref is None:
        return [width]
    out = [x for x in range(1, width) if ref[x] != ref[x - 1]]
    out.append(width)
    return out


def _predict(ref, a0: int, b1: int, width: int, prevc: int, c2: int):
    """Два кандидата цвета: над началом рана и «два рана назад»."""
    if ref is None:
        p1 = -1
    else:
        p1 = ref[a0]
        if p1 == prevc:
            p1 = ref[b1] if b1 < width else -1
        if p1 == prevc:
            p1 = -1
    p2 = c2 if (c2 >= 0 and c2 != p1) else -1
    return p1, p2


def encode_grid(rc: RcEncoder, probs: list, grid: np.ndarray, cb: int) -> None:
    height, width = grid.shape
    ref = None
    for y in range(height):
        row = grid[y].tolist()
        chg = _row_changes(ref, width)
        ci = 0
        a0 = 0
        prevc, c2, pm = -1, -1, _MODE_START
        while a0 < width:
            c = row[a0]
            e = a0 + 1
            while e < width and row[e] == c:
                e += 1
            while chg[ci] <= a0:
                ci += 1
            b1 = chg[ci]
            d = e - b1
            mb = _K_MODE + pm * 4
            if ref is not None and -2 <= d <= 2:
                rc.bit(probs, mb, 0)
                if d == 0:
                    rc.bit(probs, mb + 1, 0)
                    mode = _MODE_V0
                else:
                    rc.bit(probs, mb + 1, 1)
                    rc.bit(probs, mb + 2, 1 if d > 0 else 0)
                    if abs(d) == 1:
                        rc.bit(probs, mb + 3, 0)
                        mode = _MODE_V1
                    else:
                        rc.bit(probs, mb + 3, 1)
                        mode = _MODE_V2
            else:
                rc.bit(probs, mb, 1)
                _eg_encode(rc, probs, _K_H, e - a0 - 1)
                mode = _MODE_H
            p1, p2 = _predict(ref, a0, b1, width, prevc, c2)
            hb = _K_HIT + (mode - 1) * 2
            done = False
            if p1 >= 0:
                if c == p1:
                    rc.bit(probs, hb, 0)
                    done = True
                else:
                    rc.bit(probs, hb, 1)
            if not done and p2 >= 0:
                if c == p2:
                    rc.bit(probs, hb + 1, 0)
                    done = True
                else:
                    rc.bit(probs, hb + 1, 1)
            if not done:
                _tree_encode(rc, probs, _K_COL, cb, c)
            c2, prevc, pm = prevc, c, mode
            a0 = e
        ref = row


def decode_grid(rc: RcDecoder, probs: list, width: int, height: int, cb: int, emit) -> np.ndarray:
    """Декодирует сетку; emit(x, y, run_len, color) вызывается по рану, в порядке строк."""
    grid = np.zeros((height, width), dtype=np.uint8)
    ref = None
    for y in range(height):
        row = [0] * width
        chg = _row_changes(ref, width)
        ci = 0
        a0 = 0
        prevc, c2, pm = -1, -1, _MODE_START
        while a0 < width:
            while chg[ci] <= a0:
                ci += 1
            b1 = chg[ci]
            mb = _K_MODE + pm * 4
            if rc.bit(probs, mb) == 0:
                if rc.bit(probs, mb + 1) == 0:
                    e, mode = b1, _MODE_V0
                else:
                    plus = rc.bit(probs, mb + 2)
                    two = rc.bit(probs, mb + 3)
                    k = 2 if two else 1
                    e = b1 + (k if plus else -k)
                    mode = _MODE_V2 if two else _MODE_V1
            else:
                e = a0 + _eg_decode(rc, probs, _K_H) + 1
                mode = _MODE_H
            if e <= a0 or e > width:
                raise ValueError("битый ключ: граница рана вне строки")
            p1, p2 = _predict(ref, a0, b1, width, prevc, c2)
            hb = _K_HIT + (mode - 1) * 2
            c = -1
            if p1 >= 0 and rc.bit(probs, hb) == 0:
                c = p1
            elif p2 >= 0 and rc.bit(probs, hb + 1) == 0:
                c = p2
            if c < 0:
                c = _tree_decode(rc, probs, _K_COL, cb)
            for x in range(a0, e):
                row[x] = c
            emit(a0, y, e - a0, c)
            c2, prevc, pm = prevc, c, mode
            a0 = e
        grid[y] = row
        ref = row
    return grid


def encode_key_rc(upper: np.ndarray, band: np.ndarray, palette_count: int) -> bytes:
    """Поток rc ключа: верх (сетка ub) и полоса (по пикселю)."""
    cb = color_bits(palette_count)
    rc = RcEncoder()
    probs = [PROB_INIT] * _K_TOTAL
    rc.direct(cb, 4)
    for grid in (upper, band):
        if grid.shape[0]:
            encode_grid(rc, probs, grid, cb)
    return rc.finish()


def key_body(ub: int, split: int, upper: np.ndarray, band: np.ndarray, palette_count: int) -> bytes:
    """Тело ключа типа 8 (после заголовка палитры)."""
    return bytes([ub]) + struct.pack("<H", split) + encode_key_rc(upper, band, palette_count)


def decode_key_rc(body: bytes, width: int, height: int):
    """Эталон: body = [ub][u16 split] + rc. Возвращает (кадр HxW, число ранов)."""
    if len(body) < 3:
        raise ValueError("ключ обрывается")
    ub = body[0]
    split = body[1] | (body[2] << 8)
    if ub < 1 or width % ub or split % ub or split > height:
        raise ValueError("битая сетка ключа")
    rc = RcDecoder(body, 3)
    probs = [PROB_INIT] * _K_TOTAL
    cb = rc.direct(4)
    out = np.zeros((height, width), dtype=np.uint8)
    runs = [0]

    def count(*_a):
        runs[0] += 1

    if split:
        up = decode_grid(rc, probs, width // ub, split // ub, cb, count)
        out[:split] = np.repeat(np.repeat(up, ub, axis=0), ub, axis=1)
    if height - split:
        out[split:] = decode_grid(rc, probs, width, height - split, cb, count)
    return out, runs[0]
