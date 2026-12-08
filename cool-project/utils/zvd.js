/**
 * zvd.js — декодер формата ZVD-1 (Zepp Video Delta) для Zepp OS 3.0+
 *
 * Чистая логика, без импортов из @zos — тот же файл тестируется в Node.
 *
 * Память: никаких аллокаций на кадр. Прямоугольники пишутся в общий
 * preallocated-массив out (5 чисел на прямоугольник: x, y, w, h, colorIndex).
 */

export const CHUNK_PNG = 0 // ключевой кадр = PNG-файл (payload: u16 индекс)
export const CHUNK_DELTA = 1 // дельта: bbox + RLE-полосы
export const CHUNK_BLOCK = 2 // блочный ключевой кадр (fallback)
export const CHUNK_EMPTY = 3 // ничего не изменилось
export const CHUNK_PAN = 4 // панорама: широкий PNG + сдвиг окна + регионы
export const CHUNK_INLINE_PNG = 5
export const CHUNK_BLOCK_PAL = 6 // BLOCK с заголовком палитры GOP (ZVD5) // PNG-ключ хранится прямо в чанке .zvd

export const HEADER_SIZE = 56 // минимум (16 цветов); реальный заголовок = 24 + palCount*2
export const MAGIC0 = 0x5a // 'Z'
export const MAGIC1 = 0x56 // 'V'
export const MAGIC2 = 0x44 // 'D'
export const MAGIC3 = 0x34 // '4'

/**
 * Парсинг заголовка из первых 56 байт файла.
 * @param {Uint8Array} u8
 * @returns {object|null} { w, h, frames, fps, maxRects, maxChunk, palette:[0xRRGGBB] }
 */
export function parseHeader(u8) {
  if (!u8 || u8.length < 24) return null
  if (u8[0] !== MAGIC0 || u8[1] !== MAGIC1 || u8[2] !== MAGIC2) {
    return null
  }
  // ZVD4: magic '...4', version 4. ZVD5: magic '...5', version 5,
  // заголовок фиксированный 152 байта (палитра первого GOP + хвост).
  let version = 0
  if (u8[3] === MAGIC3 && u8[4] === 4) version = 4
  else if (u8[3] === 0x35 && u8[4] === 5) version = 5
  else return null

  const fps = u8[6]
  const w = u8[8] | (u8[9] << 8)
  const h = u8[10] | (u8[11] << 8)
  const frames =
    (u8[12] | (u8[13] << 8) | (u8[14] << 16) | (u8[15] << 24)) >>> 0
  const maxRects = u8[16] | (u8[17] << 8)
  const palCount = u8[18] | (u8[19] << 8)
  const maxChunk =
    (u8[20] | (u8[21] << 8) | (u8[22] << 16) | (u8[23] << 24)) >>> 0
  const headerSize = version === 5 ? 24 + 64 * 2 : 24 + palCount * 2

  // ФИКС: раньше требовалось только 56 байт и палитра читалась из них же —
  // при palCount > 16 (заголовок длиннее 56 Б) записи с 17-й выходили за
  // пределы буфера и превращались в чёрный цвет. Теперь требуем полный
  // заголовок (плеер читает буфер с запасом на 64 цвета).
  if (u8.length < headerSize) return null

  const palette = []
  for (let i = 0; i < palCount; i++) {
    const o = 24 + i * 2
    const v = u8[o] | (u8[o + 1] << 8)
    // RGB565 -> RGB888 (0xRRGGBB для FILL_RECT)
    const r5 = (v >> 11) & 31
    const g6 = (v >> 5) & 63
    const b5 = v & 31
    const r = (r5 << 3) | (r5 >> 2)
    const g = (g6 << 2) | (g6 >> 4)
    const b = (b5 << 3) | (b5 >> 2)
    palette.push((r << 16) | (g << 8) | b)
  }

  return {
    version: version,
    w: w,
    h: h,
    frames: frames,
    fps: fps,
    maxRects: maxRects,
    maxChunk: maxChunk,
    palette: palette,
    headerSize: headerSize,
  }
}

/**
 * Декодирование DELTA/BLOCK чанка в прямоугольники (в координатах видео).
 * PNG/EMPTY чанки прямоугольников не дают.
 *
 * @param {number} type CHUNK_*
 * @param {Uint8Array} u8 payload чанка
 * @param {number} len длина payload
 * @param {object} meta результат parseHeader (нужен w/h для BLOCK)
 * @param {Array|Int32Array} out preallocated массив, >= maxRects*5
 * @returns {number} число прямоугольников
 */
export function decodeChunk(type, u8, len, meta, out) {
  if (type === CHUNK_DELTA) {
    // v2: u8 nRegions, затем регионы: bbox(x,y,w,h по u16) + RLE-опкоды
    if (len < 1) return 0
    let p = 0
    const nRegions = u8[p++]
    let n = 0

    for (let r = 0; r < nRegions; r++) {
      if (p + 8 > len) break
      const bx = u8[p] | (u8[p + 1] << 8)
      const by = u8[p + 2] | (u8[p + 3] << 8)
      const bw = u8[p + 4] | (u8[p + 5] << 8)
      const bh = u8[p + 6] | (u8[p + 7] << 8)
      p += 8

      let pos = 0
      const total = bw * bh
      // цикл ведётся терминатором (skip==255), не заполнением bbox:
      // последний оп региона может закончиться ровно на границе total
      while (p + 1 < len) {
        const skip = u8[p++]
        const cnt = u8[p++]
        if (skip === 255) break // терминатор региона
        pos += skip
        if (cnt === 0) continue // чистый пропуск
        if (pos >= total) break // защита от мусора
        const c = u8[p++]
        let count = cnt
        let px = pos
        while (count > 0) {
          const col = px % bw
          let line = bw - col // не пересекаем границу строки bbox
          if (line > count) line = count
          const o = n * 5
          out[o] = bx + col
          out[o + 1] = by + (px - col) / bw
          out[o + 2] = line
          out[o + 3] = 1
          out[o + 4] = c
          n++
          px += line
          count -= line
        }
        pos += cnt
      }
    }
    return n
  }

  if (type === CHUNK_BLOCK) {
    if (len < 2) return 0
    let p = 0
    const cw = u8[p++]
    const ch = u8[p++]
    if (cw < 1 || ch < 1) return 0
    const cols = Math.floor(meta.w / cw)
    const rows = Math.floor(meta.h / ch)
    if (cols < 1 || rows < 1) return 0

    let n = 0
    let pos = 0
    const total = cols * rows
    while (pos < total && p + 1 < len) {
      const cnt = u8[p++]
      const c = u8[p++]
      if (cnt === 0) continue
      let count = cnt
      let px = pos
      while (count > 0) {
        const col = px % cols
        let line = cols - col
        if (line > count) line = count
        const o = n * 5
        out[o] = col * cw
        out[o + 1] = (px - col) / cols * ch
        out[o + 2] = line * cw
        out[o + 3] = ch
        out[o + 4] = c
        n++
        px += line
        count -= line
      }
      pos += cnt
    }
    return n
  }

  return 0
}

function paletteFrom565(u8, offset, count) {
  const palette = []
  for (let i = 0; i < count; i++) {
    const o = offset + i * 2
    const v = u8[o] | (u8[o + 1] << 8)
    const r5 = (v >> 11) & 31
    const g6 = (v >> 5) & 63
    const b5 = v & 31
    const r = (r5 << 3) | (r5 >> 2)
    const g = (g6 << 2) | (g6 >> 4)
    const b = (b5 << 3) | (b5 >> 2)
    palette.push((r << 16) | (g << 8) | b)
  }
  return palette
}

/**
 * Заголовок палитры GOP в начале payload чанков ZVD5 (тип 5/6):
 * [u16 count][count * u16 RGB565]. count=0 — палитра не меняется.
 * @returns {{count:number, palette:number[], bodyOff:number}|null}
 */
export function parsePaletteHeader(u8) {
  if (!u8 || u8.length < 2) return null
  const count = u8[0] | (u8[1] << 8)
  const bodyOff = 2 + count * 2
  if (count > 256 || u8.length < bodyOff) return null
  return {
    count: count,
    palette: count > 0 ? paletteFrom565(u8, 2, count) : [],
    bodyOff: bodyOff,
  }
}

/** Индекс PNG-ключевого кадра из payload PNG-чанка. */
export function pngIndex(u8) {
  return u8[0] | (u8[1] << 8)
}

/**
 * Заголовок PAN-чанка: широкий PNG и видимая область (окно) в его координатах.
 * @returns {{pngIdx:number, pngW:number, pngH:number, viewX:number, viewY:number, bodyOff:number}}
 */
export function decodePanHeader(u8) {
  const pngIdx = u8[0] | (u8[1] << 8)
  const pngW = u8[2] | (u8[3] << 8)
  const pngH = u8[4] | (u8[5] << 8)
  let vx = u8[6] | (u8[7] << 8)
  if (vx >= 0x8000) vx -= 0x10000
  let vy = u8[8] | (u8[9] << 8)
  if (vy >= 0x8000) vy -= 0x10000
  const nR = u8[10]
  void nR
  return { pngIdx: pngIdx, pngW: pngW, pngH: pngH, viewX: vx, viewY: vy, bodyOff: 10 }  // байт 10 = nRegions, входит в дельта-блок
}

/** 'anime_0' + 7 -> 'anime_0_kf007.png' */
export function kfPath(prefix, index) {
  let s = '' + index
  if (s.length < 2) s = '00' + s
  else if (s.length < 3) s = '0' + s
  return prefix + '_kf' + s + '.png'
}
