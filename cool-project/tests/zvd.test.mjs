import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

const source = await readFile(new URL('../utils/zvd.js', import.meta.url), 'utf8')
const api = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'))

const { parseHeader, decodeChunk, CHUNK_DELTA, CHUNK_INLINE_PNG } = api

const bytes = new Uint8Array(24 + 4)
bytes.set([0x5a, 0x56, 0x44, 0x34, 4, 1, 6, 0], 0)
bytes[8] = 4
bytes[9] = 0
bytes[10] = 3
bytes[11] = 0
bytes[12] = 10
bytes[16] = 4
bytes[18] = 2
bytes[24] = 0x00
bytes[25] = 0xf8 // red, RGB565
bytes[26] = 0xe0
bytes[27] = 0x07 // green, RGB565
const meta = parseHeader(bytes)
assert.equal(meta.w, 4)
assert.equal(meta.h, 3)
assert.equal(meta.frames, 10)
assert.equal(meta.headerSize, 28)
assert.equal(meta.palette.length, 2)
assert.equal(meta.palette[0], 0xff0000)
assert.equal(meta.palette[1], 0x00ff00)
assert.equal(CHUNK_INLINE_PNG, 5)

// One 2x1 region paints two adjacent red pixels.
const payload = new Uint8Array([1, 0, 0, 0, 0, 2, 0, 1, 0, 0, 2, 0, 255, 0])
const rects = new Int32Array(20)
const count = decodeChunk(CHUNK_DELTA, payload, payload.length, meta, rects)
assert.equal(count, 1)
assert.deepEqual(Array.from(rects.slice(0, 5)), [0, 0, 2, 1, 0])

console.log('OK: ZVD-4 header, palette, inline chunk id and delta decoding')

// --- ZVD5: fixed 152-byte header + per-GOP palette headers ---
const bytes5 = new Uint8Array(152 + 8)
bytes5.set([0x5a, 0x56, 0x44, 0x35, 5, 1, 6, 0], 0) // 'ZVD5', version 5
bytes5[8] = 4
bytes5[10] = 3
bytes5[12] = 10
bytes5[16] = 4
bytes5[18] = 2 // first GOP palette: red, green (RGB565 LE)
bytes5[24] = 0x00
bytes5[25] = 0xf8
bytes5[26] = 0xe0
bytes5[27] = 0x07
const meta5 = parseHeader(bytes5)
assert.equal(meta5.version, 5)
assert.equal(meta5.headerSize, 152)
assert.equal(meta5.palette.length, 2)
assert.equal(meta5.palette[0], 0xff0000)

const { parsePaletteHeader, CHUNK_BLOCK_PAL } = api
assert.equal(CHUNK_BLOCK_PAL, 6)
const palChunk = new Uint8Array([2, 0, 0x00, 0xf8, 0xe0, 0x07, 9, 9])
const ph = parsePaletteHeader(palChunk)
assert.equal(ph.count, 2)
assert.equal(ph.bodyOff, 6)
assert.deepEqual(ph.palette, [0xff0000, 0x00ff00])
assert.equal(parsePaletteHeader(new Uint8Array([0, 0, 1])).count, 0)

console.log('OK: ZVD-5 header + GOP palette header decoding')
