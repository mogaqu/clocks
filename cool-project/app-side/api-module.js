import { settingsLib } from '@zeppos/zml/base-side'
import { SERVER_URL, WATCH_API_KEY, GALLERY_PIN } from './config'

// Настройки с телефона (страница «Настройки» в Zepp) — основной путь.
// Значения из config.js — только dev-фолбэк для локальной сборки.
function stored(key) {
  try {
    const value = settingsLib.getItem(key)
    return value == null ? '' : String(value).trim()
  } catch (e) {
    return ''
  }
}

// Тело ответа телефона может прийти строкой, объектом или бинарником —
// разбираем все три, иначе список молча оказывался пустым («—» в галерее).
function parseBody(body) {
  if (!body) return {}
  if (typeof body === 'string') {
    try {
      return JSON.parse(body)
    } catch (e) {
      return {}
    }
  }
  if (typeof body === 'object' && !Array.isArray(body) && !(body instanceof ArrayBuffer) && !ArrayBuffer.isView(body)) {
    return body
  }
  try {
    const bytes = body instanceof ArrayBuffer ? new Uint8Array(body) : body
    let text = ''
    if (typeof Buffer !== 'undefined' && Buffer.from) {
      text = Buffer.from(bytes).toString('utf8')
    } else if (typeof TextDecoder !== 'undefined') {
      text = new TextDecoder('utf-8').decode(bytes)
    }
    return text ? JSON.parse(text) : {}
  } catch (e) {
    return {}
  }
}

export const apiModule = {
  // { base, headers } или null, если API не настроен
  getApiConfig() {
    const base = (stored('serverUrl') || SERVER_URL).trim().replace(/\/+$/, '')
    const token = (stored('watchApiKey') || WATCH_API_KEY).trim()
    if (!base || !/^https:\/\//i.test(base) || !token) return null
    return { base: base, headers: { Authorization: 'Bearer ' + token } }
  },

  checkPin(pin) {
    const expected = stored('galleryPin') || GALLERY_PIN
    return !!expected && String(pin || '') === expected
  },

  async listVideos() {
    const cfg = this.getApiConfig()
    if (!cfg) throw new Error('API не настроен')
    const response = await this.fetch({
      method: 'get',
      url: cfg.base + '/api/videos',
      headers: cfg.headers,
    })
    if (!response || response.status < 200 || response.status >= 300) {
      throw new Error('API недоступен (' + (response ? response.status : 'нет ответа') + ')')
    }
    const body = parseBody(response.body)
    const raw = Array.isArray(body) ? body : Array.isArray(body.videos) ? body.videos : []
    // Нормализуем к виду, который ждёт галерея: id/title/sizeBytes всегда есть.
    return raw
      .map((v) => ({
        id: String((v && (v.id || v.videoId)) || ''),
        title: String((v && (v.title || v.name)) || 'Video'),
        sizeBytes: Number(v && (v.sizeBytes || v.size)) || 0,
      }))
      .filter((v) => v.id)
  },
}
