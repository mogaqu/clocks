import hmUI from '@zos/ui'
import { replace, back } from '@zos/router'
import { setPageBrightTime } from '@zos/display'
import { BasePage } from '@zeppos/zml/base-page'
import * as Styles from 'zosLoader:./password.[pf].layout.js'
import { createPressedBtn } from '../components/pressed-btn'
import { WATCH_PIN } from '../utils/constants'
import {
  setText,
  setColor,
  parsePageParams,
  withTimeout,
  bindClickKeys,
  unbindAll,
  isUpperKey,
  isLowerKey,
  isBackKey,
} from '../utils'

Page(
  BasePage({
    onInit(params) {
      // mode=offline: PIN сверяется на часах, телефон не нужен (вход «Смотреть»).
      // mode=online: как раньше, проверка через app-side телефона (вход «Загрузить»).
      this.mode = parsePageParams(params).mode === 'online' ? 'online' : 'offline'
      this.pin = ''
      this.busy = false
      this.dots = []
      this.counter = null
      this.message = null
    },

    build() {
      setPageBrightTime({ brightTime: 60000 })
      hmUI.createWidget(hmUI.widget.FILL_RECT, Styles.BACKGROUND)
      hmUI.createWidget(hmUI.widget.TEXT, {
        ...Styles.TITLE,
        text: this.mode === 'online' ? 'PIN для загрузки' : 'Введите PIN',
      })

      this.dots = []
      for (let i = 0; i < 4; i++) {
        this.dots.push(hmUI.createWidget(hmUI.widget.FILL_RECT, Styles.dotStyle(i)))
      }
      this.counter = hmUI.createWidget(hmUI.widget.TEXT, { ...Styles.COUNTER, text: 'PIN 0/4' })
      this.message = hmUI.createWidget(hmUI.widget.TEXT, { ...Styles.MESSAGE, text: '' })

      Styles.KEYS.forEach((label, index) => {
        createPressedBtn(Styles.keyStyle(index), () => this.pressKey(label), hmUI)
      })

      bindClickKeys((key) => {
        if (isBackKey(key)) {
          this.leave()
          return true
        }
        if (isLowerKey(key)) {
          this.pressKey('⌫')
          return true
        }
        if (isUpperKey(key)) {
          this.submit()
          return true
        }
        return false
      })
    },

    pressKey(value) {
      if (this.busy) return
      if (value === '⌫') {
        this.pin = this.pin.slice(0, -1)
      } else if (value === 'OK') {
        this.submit()
        return
      } else if (/^\d$/.test(value) && this.pin.length < 4) {
        this.pin += value
      }
      this.paintDots()
      setText(this.counter, 'PIN ' + this.pin.length + '/4')
      setText(this.message, '')
      if (this.pin.length === 4) this.submit()
    },

    paintDots() {
      for (let i = 0; i < 4; i++) {
        setColor(this.dots[i], i < this.pin.length ? Styles.DOT_ON : Styles.DOT_OFF)
      }
    },

    resetPin(message) {
      this.pin = ''
      this.paintDots()
      setText(this.counter, 'PIN 0/4')
      setText(this.message, message)
    },

    submit() {
      if (this.busy) return
      if (this.pin.length !== 4) {
        setText(this.message, 'Введите четыре цифры')
        return
      }
      if (this.mode === 'offline') {
        // Офлайн-вход: никакой связи с телефоном, сверяем PIN локально.
        if (this.pin === WATCH_PIN) {
          unbindAll()
          replace({ url: 'page/gallery', params: { mode: 'offline' } })
        } else {
          this.resetPin('Неверный PIN')
        }
        return
      }
      this.busy = true
      setText(this.message, 'Проверяю PIN…')
      withTimeout(this.request({ method: 'vault.auth', params: { pin: this.pin } }), 15000)
        .then((result) => {
          if (result && result.ok) {
            unbindAll()
            replace({ url: 'page/gallery', params: { mode: 'online' } })
            return
          }
          this.resetPin('Неверный PIN')
        })
        .catch(() => {
          this.resetPin('Нет связи с телефоном. Для просмотра без загрузки вернитесь и выберите «Смотреть».')
        })
        .finally(() => {
          this.busy = false
        })
    },

    leave() {
      unbindAll()
      back()
    },

    onDestroy() {
      unbindAll()
    },
  }),
)
