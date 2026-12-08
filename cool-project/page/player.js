/**
 * player.js — ZVD-видеоплеер для Zepp OS 3.0+ (T-Rex 3)
 *
 * Заменяет старый вариант на IMG_ANIM + тысячи PNG.
 * Видео = один бинарник assets/videos/*.zvd + редкие PNG-ключевые кадры.
 *
 * Как рисуем. С API 3.0 есть widget.CANVAS — основной путь:
 *   - ключевой кадр (inline PNG) -> IMG-виджет ПОВЕРХ канваса: runtime-файл
 *     из data://download/ виджет IMG показывает надёжно (пример ZML
 *     ble-file-transfer), а вот canvas.drawImage с data://-путём на ряде
 *     прошивок молча ничего не рисует — канвас пробуем заодно, но не
 *     полагаемся на него. Панорама -> canvas.drawImage() как раньше;
 *   - дельта-кадр -> пул FILL_RECT ПОВЕРХ канваса (канвас — персистентный
 *     растр, дельты «стирают» прошлый кадр только виджетами).
 * Тапы: слушатель CLICK_UP на самом канвасе/IMG (info.x -> трети экрана).
 * Раньше поверх видео лежали прозрачные FILL_RECT-зоны (alpha:1): если
 * прошивка игнорирует alpha при создании, они накрывают кадр чёрным —
 * именно так экран оставался чёрным при живых дельтах.
 *
 * Память: файл читается из assets посиковно (readSync + position),
 * в RAM лежат только заголовок, палитра и один буфер под чанк (~десятки КБ).
 *
 * [seek] ПЕРЕМОТКА (v2 плеера):
 *   - корона (цифровое колесо): назад/вперёд по ключевым кадрам;
 *   - тап по ЛЕВОЙ трети видео — назад, по ПРАВОЙ — вперёд,
 *     по ЦЕНТРУ — пауза/играть;
 *   - индекс ключевых кадров строится лениво при первой перемотке
 *     (однократный проход по 4-байтовым заголовкам чанков, ~1-2 с на
 *     20-минутный файл, потом мгновенно). Прыжок идёт строго на ключ
 *     (PNG/BLOCK/PAN): они полностью перерисовывают экран, дельта же
 *     в середине цепочки дала бы кашу.
 *   - палитра читается из полного заголовка (до 64 цветов; старый код
 *     читал только 56 байт = 16 цветов, остальное — чёрными).
 */

import { createWidget, widget, align, event, prop } from '@zos/ui'
import { setScrollMode, SCROLL_MODE_SWIPER, getSwiperIndex } from '@zos/page'
import { back } from '@zos/router'
import { setPageBrightTime } from '@zos/display'
import { openAssetsSync, openSync, readSync, closeSync, writeFileSync, rmSync, O_RDONLY } from '@zos/fs'
import { DEVICE_WIDTH, DEVICE_HEIGHT, CURRENT_FILE } from '../utils/constants'
import {
  setText,
  readJson,
  bindClickKeys,
  bindCrown,
  unbindAll,
  isUpperKey,
  isLowerKey,
  isBackKey,
} from '../utils'
import {
  parseHeader,
  decodeChunk,
  decodePanHeader,
  pngIndex,
  kfPath,
  CHUNK_PNG,
  CHUNK_INLINE_PNG,
  CHUNK_DELTA,
  CHUNK_BLOCK,
  CHUNK_BLOCK_PAL,
  parsePaletteHeader,
  CHUNK_EMPTY,
  CHUNK_PAN,
} from '../utils/zvd'

const W = DEVICE_WIDTH
const H = DEVICE_HEIGHT

// Видео выбирает галерея (current-video.json). Файл ZVD-4 несёт ключевые PNG
// внутри себя (чанк type 5), доп. ресурсы не нужны.
function readCurrentVideo() {
  const item = readJson(CURRENT_FILE, null)
  if (item && item.filePath) {
    return {
      name: String(item.title || 'Video'),
      paths: [String(item.filePath), String(item.altPath || '')].filter(Boolean),
      kf: '',
    }
  }
  return null
}

const USE_CANVAS = true // API 3.0+: фон (ключи+панорамы) через CANVAS
const POOL_CAP = 576 // потолок FILL_RECT на страницу (реально нужно обычно < 100)
const PREF_SCALE = 2 // целочисленный пиксель-даблинг
// Ускорение воспроизведения: видео 6 fps играется как ~8 fps (x1.33).
// Насос (pump) считает целевой кадр по реальному времени и при отставании
// процессора пропускает промежуточные кадры, а не замедляет движение.
const PLAY_RATE = 1.33
// Пауза после первого кадра при старте с начала: даём процессору
// переварить первый ключ/пул, прежде чем пойдёт поток кадров.
const START_DELAY_MS = 700

function openVideo(paths) {
  const candidates = []
  for (let p = 0; p < paths.length; p++) {
    const value = String(paths[p] || '')
    if (!value) continue
    if (value.indexOf('assets://') === 0) {
      try {
        const assetFd = openAssetsSync({ path: value.slice(9), flag: O_RDONLY })
        if (assetFd) return assetFd
      } catch (e) {}
      candidates.push(value)
    } else if (value.indexOf('data://') === 0) {
      // data://download/x.zvd -> и как есть, и относительно data-каталога
      candidates.push(value, value.slice(7))
    } else {
      candidates.push(value, 'data://' + value)
    }
  }
  for (let i = 0; i < candidates.length; i++) {
    try {
      const fd = openSync({ path: candidates[i], flag: O_RDONLY })
      if (fd) return fd
    } catch (e) {}
  }
  return 0
}

function fmtTime(frames, fps) {
  const sec = Math.floor(frames / Math.max(1, fps))
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return m + ':' + (s < 10 ? '0' : '') + s
}

Page({
  onInit() {
    this.sessions = []
    this.active = 0
    const current = readCurrentVideo()
    this.videos = current ? [current] : []
    this.total = this.videos.length
  },

  build() {
    setPageBrightTime({ brightTime: 180000 })
    if (this.total === 0) {
      createWidget(widget.FILL_RECT, { x: 0, y: 0, w: W, h: H, color: 0x000000 })
      createWidget(widget.TEXT, {
        x: 30, y: Math.floor(H * 0.35), w: W - 60, h: 80,
        text: 'Нет выбранного видео.\nОткройте галерею.', text_size: 22,
        color: 0xffffff, align_h: align.CENTER_H,
      })
      bindClickKeys((key) => {
        if (isBackKey(key) || isLowerKey(key)) {
          this.leave()
          return true
        }
        return false
      })
      return
    }

    if (this.total > 1) {
      setScrollMode({
        mode: SCROLL_MODE_SWIPER,
        options: {
          height: H,
          count: this.total,
          modeParams: {
            crown_enable: false,
            on_page: (pageIndex) => {
              this.pauseAll()
              this.active = pageIndex
            },
          },
        },
      })
    }

    for (let i = 0; i < this.total; i++) {
      this.sessions.push(this.buildPage(i, this.videos[i]))
    }

    bindClickKeys((key) => {
      if (isBackKey(key) || isLowerKey(key)) {
        this.leave()
        return true
      }
      if (isUpperKey(key)) {
        this.toggle(this.currentIndex())
        return true
      }
      return false
    })

    // [seek] корона: крутка = перемотка по ключевым кадрам
    bindCrown((degree) => {
      if (!degree) return
      this.seekKey(this.currentSession(), degree > 0 ? 1 : -1)
    })
  },

  buildPage(i, v) {
    const yBase = i * H
    const s = {
      v: v,
      yBase: yBase,
      fd: 0,
      meta: null,
      buf: null,
      u8: null,
      hdr: null,
      pos: 0,
      frame: 0,
      started: false,
      playing: false,
      ended: false,
      timer: 0,
      pool: [],
      params: [],
      lastRects: null,
      rects: null,
      usedSlots: 0,
      img: null,
      cv: null,
      useCanvas: false,
      statusTxt: null,
      counterTxt: null,
      ox: 0,
      oy: 0,
      s: 1,
      vw: 0,
      vh: 0,
      palette: null,
      decodeMs: 0,
      keys: null, // [seek] индекс ключей: f0,pos0,f1,pos1,...
      atKey: -1, // [seek] индекс кадра ключа, на котором стоим
      inlineSeq: 0, // счётчик уникальных inline-PNG (имя файла = кэш-ключ IMG/canvas)
      inlineFiles: [], // записанные inline-PNG, старые удаляем (держим последние 2)
      baseStale: true, // показанная картинка отстала от цепочки (пропустили ключ)
      anchorTime: 0, // момент времени кадра anchorFrame (часы воспроизведения)
      anchorFrame: 0,
      lastTapAt: 0, // антидребезг тапов между канвасом и IMG
    }

    createWidget(widget.FILL_RECT, {
      x: 0,
      y: yBase,
      w: W,
      h: H,
      color: 0x000000,
    })

    createWidget(widget.TEXT, {
      x: 0,
      y: yBase + 24,
      w: W,
      h: 28,
      text: v.name,
      text_size: 22,
      color: 0xffffff,
      align_h: align.CENTER_H,
    })

    if (this.total > 1) {
      createWidget(widget.TEXT, {
        x: 0,
        y: yBase + 52,
        w: W,
        h: 22,
        text: i + 1 + ' / ' + this.total,
        text_size: 16,
        color: 0x555555,
        align_h: align.CENTER_H,
      })
    }

    // открываем файл и читаем заголовок
    s.fd = openVideo(v.paths)
    if (s.fd) {
      // [fix] читаем с запасом на палитру 64 цветов (24 + 64*2 = 152 Б).
      // Старый код читал 56 Б — палитра длиннее 16 цветов не влезала.
      const hb = new ArrayBuffer(24 + 64 * 2)
      let got = 0
      try {
        got = readSync({ fd: s.fd, buffer: hb })
      } catch (e) {
        got = 0
      }
      s.meta = got >= 24 ? parseHeader(new Uint8Array(hb, 0, got)) : null
      if (s.meta) s.pos = s.meta.headerSize
    }

    if (!s.meta) {
      s.statusTxt = createWidget(widget.TEXT, {
        x: 0,
        y: yBase + Math.floor(H * 0.45),
        w: W,
        h: 60,
        text: 'ZVD не найден:\n' + v.paths[0],
        text_size: 18,
        color: 0xff4d4d,
        align_h: align.CENTER_H,
      })
      return s
    }

    const meta = s.meta
    s.palette = meta.palette

    // целочисленный масштаб (пиксель-даблинг)
    let sc = Math.min(
      Math.floor(W / meta.w) || 1,
      Math.floor(H / meta.h) || 1,
      PREF_SCALE
    )
    if (sc < 1) sc = 1
    s.s = sc
    s.vw = meta.w * sc
    s.vh = meta.h * sc
    s.ox = Math.floor((W - s.vw) / 2)
    const topLimit = this.total > 1 ? 80 : 60
    const bottomLimit = 46
    s.oy =
      topLimit +
      Math.floor(Math.max(0, H - topLimit - bottomLimit - s.vh) / 2)

    // рамка
    createWidget(widget.FILL_RECT, {
      x: s.ox - 2,
      y: yBase + s.oy - 2,
      w: s.vw + 4,
      h: s.vh + 4,
      radius: 6,
      color: 0x222222,
      enable: false,
    })

    // фон: CANVAS (ключи + панорамы) либо, в фолбэке, IMG-виджет
    if (USE_CANVAS) {
      try {
        s.cv = createWidget(widget.CANVAS, {
          x: s.ox,
          y: yBase + s.oy,
          w: s.vw,
          h: s.vh,
          enable: false,
        })
        s.useCanvas = true
      } catch (e) {
        s.cv = null
        s.useCanvas = false
      }
    }
    // IMG поверх канваса: основной слой inline-PNG ключей (спрятан за
    // экраном до первого ключа). enable:false — рисуется, но тапы не ловит.
    try {
      s.img = createWidget(widget.IMG, {
        x: -9999,
        y: yBase + s.oy,
        w: s.vw,
        h: s.vh,
        auto_scale: true,
        enable: false,
      })
    } catch (e) {
      s.img = null
    }

    s.counterTxt = createWidget(widget.TEXT, {
      x: 0,
      y: yBase + s.oy + s.vh + 14,
      w: W,
      h: 22,
      text: meta.frames + ' кадр · ' + meta.fps + ' fps',
      text_size: 16,
      color: 0x555555,
      align_h: align.CENTER_H,
    })

    s.statusTxt = createWidget(widget.TEXT, {
      x: 0,
      y: yBase + s.oy + s.vh + 38,
      w: W,
      h: 26,
      text: 'центр = играть · края = ⏮⏭ · корона = мотать',
      text_size: 16,
      color: 0x777777,
      align_h: align.CENTER_H,
    })

    // [seek] тап по видео: левая треть — назад, центр — пауза, правая — вперёд.
    // Слушатель на канвасе (документирован) и на IMG; прозрачных FILL_RECT
    // поверх видео больше нет — они могли накрывать кадр чёрным.
    const onVideoTap = (info) => {
      const now = Date.now()
      if (now - s.lastTapAt < 350) return // одно событие могли доставить двум виджетам
      s.lastTapAt = now
      const rawX = info && typeof info.x === 'number' ? info.x : s.vw / 2
      const rx = rawX > s.vw ? rawX - s.ox : rawX // info.x бывает и от края экрана
      if (rx < s.vw / 3) this.seekKey(s, -1)
      else if (rx > (s.vw * 2) / 3) this.seekKey(s, 1)
      else this.toggle(this.currentIndex())
    }
    ;[s.cv, s.img].forEach((target) => {
      if (target && target.addEventListener) {
        try {
          target.addEventListener(event.CLICK_UP, onVideoTap)
        } catch (e) {}
      }
    })

    return s
  },

  currentIndex() {
    if (this.total <= 1) return 0
    try {
      const cur = getSwiperIndex()
      if (typeof cur === 'number' && cur > 0) return cur - 1
    } catch (e) {}
    return this.active || 0
  },

  currentSession() {
    return this.sessions[this.currentIndex()] || null
  },

  toggle(i) {
    const s = this.sessions[i]
    if (!s || !s.meta) return

    if (s.playing) {
      this.pause(s)
      return
    }
    if (s.ended || !s.started) {
      this.start(s)
      return
    }
    // resume
    this.pauseOthers(i)
    s.playing = true
    this.anchor(s, 150)
    s.timer = setInterval(() => this.pump(s), this.framePeriod(s))
    setText(s.statusTxt, 'пауза')
  },

  start(s) {
    this.pauseOthers(this.sessions.indexOf(s))
    this.ensurePool(s)
    // [seek] при возобновлении после перемотки НЕ сбрасываем позицию
    const fresh = !s.started || s.ended
    if (fresh) {
      s.pos = s.meta.headerSize
      s.frame = 0
      s.baseStale = true
    }
    s.started = true
    s.ended = false
    s.playing = true
    s.atKey = -1
    s.decodeMs = 0
    this.stepFrame(s, true) // первый кадр сразу
    // стартовая пауза: процессор успевает переварить первый ключ и пул
    this.anchor(s, fresh ? START_DELAY_MS : 150)
    setText(s.statusTxt, fresh ? 'запуск…' : 'пауза')
    s.timer = setInterval(() => this.pump(s), this.framePeriod(s))
  },

  pause(s) {
    if (s.timer) {
      clearInterval(s.timer)
      s.timer = 0
    }
    s.playing = false
    if (!s.ended) setText(s.statusTxt, 'центр = играть')
  },

  pauseOthers(keepIdx) {
    for (let i = 0; i < this.sessions.length; i++) {
      if (i !== keepIdx) this.pause(this.sessions[i])
    }
  },

  pauseAll() {
    this.pauseOthers(-1)
  },

  // Смена палитры GOP: канвас/IMG уже нарисованы старыми цветами — это
  // нормально (ключевой кадр перекроет), а вот кэш пула обязан сброситься:
  // тот же индекс цвета после смены палитры означает другой цвет.
  applyPalette(s, palette) {
    if (!palette || !palette.length) return
    s.palette = palette
    this.hidePool(s)
    if (s.lastRects && s.lastRects.fill) s.lastRects.fill(-1)
  },

  // ---- пул прямоугольников (создаётся один раз при первом запуске) ----

  ensurePool(s) {
    if (s.pool.length) return
    const count = Math.min(s.meta.maxRects || POOL_CAP, POOL_CAP)
    const cap = Math.max(16, count)
    for (let i = 0; i < count; i++) {
      s.pool.push(
        createWidget(widget.FILL_RECT, {
          x: 0,
          y: 0,
          w: 0,
          h: 0,
          color: 0x000000,
          enable: false, // пул рисуется поверх зон касания — пусть не перехватывает тапы
        })
      )
      s.params.push({ x: 0, y: 0, w: 0, h: 0, color: 0 })
    }
    s.rects = new Array(cap * 5).fill(0)
    s.lastRects = new Array(cap * 5).fill(-1)
  },

  hidePool(s) {
    for (let i = 0; i < s.usedSlots; i++) {
      const l = i * 5
      if (s.lastRects[l + 2] !== 0 || s.lastRects[l + 3] !== 0) {
        s.lastRects[l + 2] = 0
        s.lastRects[l + 3] = 0
        const prm = s.params[i]
        prm.x = 0
        prm.y = 0
        prm.w = 0
        prm.h = 0
        s.pool[i].setProperty(prop.MORE, prm)
      }
    }
    s.usedSlots = 0
  },

  paint(s, n) {
    const rects = s.rects
    const last = s.lastRects
    const pool = s.pool
    let slot = 0
    for (let i = 0; i < n && slot < pool.length; i++, slot++) {
      const o = i * 5
      const x = s.ox + rects[o] * s.s
      const y = s.yBase + s.oy + rects[o + 1] * s.s
      const w = rects[o + 2] * s.s
      const h = rects[o + 3] * s.s
      const ci = rects[o + 4]
      const l = slot * 5
      if (
        last[l] === x &&
        last[l + 1] === y &&
        last[l + 2] === w &&
        last[l + 3] === h &&
        last[l + 4] === ci
      ) {
        continue
      }
      last[l] = x
      last[l + 1] = y
      last[l + 2] = w
      last[l + 3] = h
      last[l + 4] = ci
      const prm = s.params[slot]
      prm.x = x
      prm.y = y
      prm.w = w
      prm.h = h
      prm.color = ci >= 0 && ci < s.palette.length ? s.palette[ci] : 0x000000
      pool[slot].setProperty(prop.MORE, prm)
    }
    for (let i = slot; i < s.usedSlots; i++) {
      const l = i * 5
      if (last[l + 2] !== 0 || last[l + 3] !== 0) {
        last[l + 2] = 0
        last[l + 3] = 0
        const prm = s.params[i]
        prm.x = 0
        prm.y = 0
        prm.w = 0
        prm.h = 0
        pool[i].setProperty(prop.MORE, prm)
      }
    }
    s.usedSlots = slot
  },

  // ---- воспроизведение ----

  readAt(s, buf, len, position) {
    try {
      return readSync({ fd: s.fd, buffer: buf, options: { position: position, length: len } })
    } catch (e) {
      return -1
    }
  },

  // ---- [seek] индекс ключевых кадров и перемотка ----

  buildKeyIndex(s) {
    if (s.keys) return s.keys
    const keys = []
    const hb = new ArrayBuffer(4)
    const hu8 = new Uint8Array(hb)
    let pos = s.meta.headerSize
    let frame = 0
    let guard = 0
    while (guard++ < 400000) {
      const r = this.readAt(s, hb, 4, pos)
      if (r !== 4) break
      const type = hu8[0]
      const size = hu8[1] | (hu8[2] << 8) | (hu8[3] << 16)
      if (size > 0x00ffffff) break // защита от мусора
      // ключ = чанк, полностью перерисовывающий экран
      if (type === CHUNK_PNG || type === CHUNK_INLINE_PNG || type === CHUNK_BLOCK || type === CHUNK_BLOCK_PAL || type === CHUNK_PAN) {
        keys.push(frame, pos)
      }
      frame++
      pos += 4 + size
    }
    s.keys = keys
    return keys
  },

  keyIndexSearch(s, frame, dir) {
    // бинарный поиск по парам [frame, pos]: dir<0 — последний ключ
    // СТРОГО раньше frame, dir>0 — первый строго позже
    const keys = s.keys
    const n = keys.length / 2
    let lo = 0
    let hi = n - 1
    let ans = -1
    while (lo <= hi) {
      const mid = (lo + hi) >> 1
      const f = keys[mid * 2]
      if (dir < 0) {
        if (f < frame) {
          ans = mid
          lo = mid + 1
        } else {
          hi = mid - 1
        }
      } else {
        if (f > frame) {
          ans = mid
          hi = mid - 1
        } else {
          lo = mid + 1
        }
      }
    }
    return ans
  },

  seekKey(s, dir) {
    if (!s || !s.meta) return
    this.ensurePool(s)
    if (!s.keys) setText(s.statusTxt, 'строю индекс…')
    this.buildKeyIndex(s)
    if (s.keys.length < 2) {
      setText(s.statusTxt, 'ключей нет')
      return
    }
    // точка отсчёта: ключ, на котором стоим (если перематывали и стоим на
    // нём же в паузе), иначе текущий кадр
    const eff = s.atKey >= 0 ? s.atKey : s.frame
    const idx = this.keyIndexSearch(s, eff, dir)
    if (idx < 0) {
      setText(s.statusTxt, dir < 0 ? '⏮ начало' : '⏭ конец')
      return
    }
    const kf = s.keys[idx * 2]
    const kp = s.keys[idx * 2 + 1]
    const wasPlaying = s.playing
    if (wasPlaying) this.pause(s)
    s.ended = false
    s.started = true
    s.pos = kp
    s.frame = kf
    s.atKey = kf
    this.hidePool(s)
    s.baseStale = true
    this.stepFrame(s, true) // рисуем ключевой кадр сразу (там по построению ключ)
    this.anchor(s, wasPlaying ? 150 : 0)
    if (wasPlaying) {
      s.playing = true
      s.timer = setInterval(() => this.pump(s), this.framePeriod(s))
    }
    setText(s.statusTxt, (dir < 0 ? '⏮ ' : '⏭ ') + fmtTime(kf, s.meta.fps) +
      ' · кадр ' + kf + ' · центр = играть')
  },

  // Период кадра с учётом ускорения: 6 fps видео играется как ~8 fps.
  framePeriod(s) {
    return Math.max(40, Math.floor(1000 / (s.meta.fps * PLAY_RATE)))
  },

  // Якорь часов воспроизведения: кадр anchorFrame должен показаться в anchorTime.
  anchor(s, delayMs) {
    s.anchorTime = Date.now() + (delayMs || 0)
    s.anchorFrame = s.frame
  },

  // Таймерный насос: по реальному времени определяет, какой кадр должен
  // быть на экране сейчас, и догоняет его. Если процессор отстаёт,
  // промежуточные кадры пропускаются без отрисовки (движение не
  // замедляется), а дельты после пропущенного ключа не рисуются —
  // насос идёт дальше до следующего ключа (см. stepFrame/baseStale).
  pump(s) {
    if (!s.playing || !s.meta) return
    if (Date.now() < s.anchorTime) return // стартовая пауза ещё не кончилась
    const period = this.framePeriod(s)
    const target =
      s.anchorFrame + Math.floor(Math.max(0, Date.now() - s.anchorTime) / period)
    let guard = 0
    while (s.playing && s.frame < s.meta.frames && guard++ < 48) {
      if (this.stepFrame(s, s.frame >= target)) break
    }
    if (s.playing && s.frame >= s.meta.frames) {
      this.pause(s)
      s.ended = true
      setText(s.statusTxt, 'конец · центр = сначала')
    }
  },

  // Один чанк. wantRender=false — только продвинуть позицию (и палитру
  // для INLINE/BLOCK_PAL), картинку не трогать. Возвращает true, если
  // кадр показан (насос останавливается), false — если пропущен.
  stepFrame(s, wantRender) {
    const t0 = Date.now()

    if (!s.hdr) s.hdr = new ArrayBuffer(4)
    if (!s.buf) s.buf = new ArrayBuffer(Math.max(16, s.meta.maxChunk))
    if (!s.u8) s.u8 = new Uint8Array(s.buf)

    const hdrU8 = new Uint8Array(s.hdr)
    let r = this.readAt(s, s.hdr, 4, s.pos)
    if (r !== 4) { this.fail(s, 'чтение'); return true }
    const type = hdrU8[0]
    const size = hdrU8[1] | (hdrU8[2] << 8) | (hdrU8[3] << 16)
    if (size > s.u8.length) { this.fail(s, 'битый чанк'); return true }

    const isKey =
      type === CHUNK_PNG || type === CHUNK_INLINE_PNG || type === CHUNK_BLOCK ||
      type === CHUNK_BLOCK_PAL || type === CHUNK_PAN

    // Пропуск без отрисовки: payload нужен только ключевым чанкам с палитрой
    // (INLINE_PNG/BLOCK_PAL) — их обрабатываем ниже. Остальные просто
    // перешагиваем по позиции, даже не читая payload (догонка быстрая).
    if (!wantRender && type !== CHUNK_INLINE_PNG && type !== CHUNK_BLOCK_PAL) {
      s.pos += 4 + size
      if (isKey) s.baseStale = true
      s.atKey = isKey ? s.frame : -1
      s.frame++
      return false
    }

    if (size > 0) {
      r = this.readAt(s, s.buf, size, s.pos + 4)
      if (r !== size) { this.fail(s, 'чтение'); return true }
    }
    s.pos += 4 + size

    let rendered = false

    if (type === CHUNK_PNG) {
      if (wantRender) {
        const idx = size >= 2 ? pngIndex(s.u8) : 0
        if (s.useCanvas) {
          s.cv.drawImage({
            x: 0,
            y: 0,
            w: s.vw,
            h: s.vh,
            image: kfPath(s.v.kf, idx),
          })
        } else {
          s.img.setProperty(prop.MORE, {
            x: s.ox,
            y: s.yBase + s.oy,
            w: s.vw,
            h: s.vh,
            src: kfPath(s.v.kf, idx),
          })
        }
        this.hidePool(s)
        s.baseStale = false
        rendered = true
      } else {
        s.baseStale = true
      }
    } else if (type === CHUNK_INLINE_PNG) {
      let palOff = 0
      if (s.meta.version >= 5) {
        const ph = parsePaletteHeader(s.u8)
        if (!ph) { this.fail(s, 'палитра ключа'); return true }
        if (ph.count > 0) this.applyPalette(s, ph.palette)
        palOff = ph.bodyOff
      }
      if (wantRender) {
        if (size < palOff + 4) { this.fail(s, 'PNG-ключ'); return true }
        const pngSize =
          (s.u8[palOff] | (s.u8[palOff + 1] << 8) | (s.u8[palOff + 2] << 16) | (s.u8[palOff + 3] << 24)) >>> 0
        if (pngSize !== size - palOff - 4) { this.fail(s, 'PNG-ключ'); return true }
        const pngData = s.buf.slice(palOff + 4, size)
        // Уникальное имя на КАЖДЫЙ ключ. Раньше был пинг-понг a/b — но IMG
        // (и canvas.drawImage) кэшируют картинку по пути: вернувшись к тому
        // же имени через ключ, виджет показывал СТАРЫЙ кадр, а дельты поверх
        // него давали призрак первого кадра («Лайт остаётся»). Свежий путь
        // ломает кэш гарантированно. Пишем в download/ — туда TransferFile
        // кладёт файлы и оттуда IMG их показывает (ZML пример).
        s.inlineSeq++
        const inlineName = 'inline-k' + s.inlineSeq + '.png'
        let imagePath = ''
        let writtenPath = ''
        try {
          writeFileSync({ path: 'download/' + inlineName, data: pngData })
          imagePath = 'data://download/' + inlineName
          writtenPath = 'download/' + inlineName
        } catch (e) {
          try {
            writeFileSync({ path: inlineName, data: pngData })
            imagePath = 'data://' + inlineName
            writtenPath = inlineName
          } catch (e2) {
            this.fail(s, 'запись PNG')
            return true
          }
        }
        // старые ключи больше не показываются — удаляем, чтобы не забивать
        // память часов (держим текущий и предыдущий на всякий случай)
        s.inlineFiles.push(writtenPath)
        while (s.inlineFiles.length > 2) {
          const oldFile = s.inlineFiles.shift()
          try {
            rmSync({ path: oldFile })
          } catch (e3) {}
        }
        if (s.useCanvas && s.cv && s.cv.drawImage) {
          try {
            s.cv.drawImage({ x: 0, y: 0, w: s.vw, h: s.vh, image: imagePath })
          } catch (e) {}
        }
        if (s.img) {
          s.img.setProperty(prop.MORE, {
            x: s.ox,
            y: s.yBase + s.oy,
            w: s.vw,
            h: s.vh,
            src: imagePath,
          })
        } else if (!s.useCanvas) {
          this.fail(s, 'PNG-ключ')
          return true
        }
        this.hidePool(s)
        s.baseStale = false
        rendered = true
      } else {
        s.baseStale = true
      }
    } else if (type === CHUNK_PAN) {
      if (wantRender) {
        // панорама: широкий сшитый PNG со смещением; регионы поверх
        const ph = decodePanHeader(s.u8)
        if (s.useCanvas) {
          // канвас сам обрезает края — никаких виджетов за границей экрана
          s.cv.drawImage({
            x: -ph.viewX * s.s,
            y: -ph.viewY * s.s,
            w: ph.pngW * s.s,
            h: ph.pngH * s.s,
            image: kfPath(s.v.kf, ph.pngIdx),
          })
        } else {
          s.img.setProperty(prop.MORE, {
            x: s.ox - ph.viewX * s.s,
            y: s.yBase + s.oy - ph.viewY * s.s,
            w: ph.pngW * s.s,
            h: ph.pngH * s.s,
            src: kfPath(s.v.kf, ph.pngIdx),
          })
        }
        if (size > ph.bodyOff) {
          const n = decodeChunk(
            CHUNK_DELTA,
            s.u8.subarray(ph.bodyOff),
            size - ph.bodyOff,
            s.meta,
            s.rects
          )
          if (n > 0) this.paint(s, n)
          else this.hidePool(s)
        } else {
          this.hidePool(s)
        }
        s.baseStale = false
        rendered = true
      } else {
        s.baseStale = true
      }
    } else if (type === CHUNK_BLOCK_PAL) {
      const ph = parsePaletteHeader(s.u8)
      if (!ph) { this.fail(s, 'палитра блока'); return true }
      if (ph.count > 0) this.applyPalette(s, ph.palette)
      if (wantRender) {
        const n = decodeChunk(CHUNK_BLOCK, s.u8.subarray(ph.bodyOff), size - ph.bodyOff, s.meta, s.rects)
        this.paint(s, n)
        s.baseStale = false
        rendered = true
      } else {
        s.baseStale = true
      }
    } else if (type === CHUNK_BLOCK) {
      if (wantRender) {
        const n = decodeChunk(CHUNK_BLOCK, s.u8, size, s.meta, s.rects)
        this.paint(s, n)
        s.baseStale = false
        rendered = true
      } else {
        s.baseStale = true
      }
    } else if (type === CHUNK_DELTA) {
      // Дельту можно рисовать только поверх показанной базы: если ключ
      // был пропущен при догонке (baseStale), дельта даст призрак —
      // насос пропустит её и дойдёт до следующего ключа.
      if (wantRender && !s.baseStale) {
        const n = decodeChunk(CHUNK_DELTA, s.u8, size, s.meta, s.rects)
        this.paint(s, n)
        rendered = true
      }
    } // CHUNK_EMPTY — картинка прежняя

    if (type === CHUNK_EMPTY && wantRender && !s.baseStale) rendered = true

    // [seek] помечаем, на каком ключе стоим (для перемотки туда-сюда)
    s.atKey = isKey ? s.frame : -1

    s.frame++
    if (rendered) {
      const dt = Date.now() - t0
      s.decodeMs = s.decodeMs ? s.decodeMs * 0.8 + dt * 0.2 : dt

      if (s.frame % 45 === 0) {
        setText(
          s.counterTxt,
          fmtTime(s.frame, s.meta.fps) +
            ' / ' +
            fmtTime(s.meta.frames, s.meta.fps) +
            ' · ' +
            Math.round(s.decodeMs) +
            ' мс'
        )
      }
    }
    return rendered
  },

  fail(s, why) {
    this.pause(s)
    setText(s.statusTxt, 'ошибка: ' + why)
  },

  leave() {
    // Галерея лежит под плеером в стеке (push): назад = к списку, без
    // повторного PIN и без возврата на стартовый экран.
    this.pauseAll()
    unbindAll()
    back()
  },

  onDestroy() {
    this.pauseAll()
    for (let i = 0; i < this.sessions.length; i++) {
      const s = this.sessions[i]
      if (s.fd) {
        try {
          closeSync(s.fd)
        } catch (e) {}
        s.fd = 0
      }
    }
    unbindAll()
  },
})
