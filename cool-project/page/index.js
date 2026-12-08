import hmUI from '@zos/ui'
import { push } from '@zos/router'
import { setPageBrightTime } from '@zos/display'
import * as Styles from 'zosLoader:./index.[pf].layout.js'
import { createPressedBtn } from '../components/pressed-btn'
import { bindClickKeys, unbindAll, isUpperKey } from '../utils'

Page({
  build() {
    setPageBrightTime({ brightTime: 60000 })
    hmUI.createWidget(hmUI.widget.FILL_RECT, Styles.BACKGROUND)
    hmUI.createWidget(hmUI.widget.TEXT, { ...Styles.TITLE, text: 'WristVault' })
    hmUI.createWidget(hmUI.widget.TEXT, {
      ...Styles.SUBTITLE,
      text: 'Личная видеогалерея\nAmazfit T-Rex 3',
    })
    // Два входа: «Смотреть» работает офлайн (PIN проверяется на часах),
    // «Загрузить» требует телефон + интернет (PIN и каталог — через сервер).
    createPressedBtn({ ...Styles.WATCH_BTN, text: 'СМОТРЕТЬ' }, () => this.openVault('offline'), hmUI)
    createPressedBtn({ ...Styles.DOWNLOAD_BTN, text: 'ЗАГРУЗИТЬ' }, () => this.openVault('online'), hmUI)
    hmUI.createWidget(hmUI.widget.TEXT, {
      ...Styles.HINT,
      text: 'Смотреть — без телефона · Загрузить — с телефона',
    })

    bindClickKeys((key) => {
      if (isUpperKey(key)) {
        this.openVault('offline')
        return true
      }
      return false
    })
  },

  openVault(mode) {
    unbindAll()
    push({ url: 'page/password', params: { mode: mode } })
  },

  onDestroy() {
    unbindAll()
  },
})
