import { BaseSideService } from '@zeppos/zml/base-side'

import { apiModule } from './api-module'
import { fileDownloadModule } from './file-download-module'
import { fileTransferModule } from './file-transfer-module'
import { statusModule } from './status-module'

AppSideService(
  BaseSideService({
    ...apiModule,
    ...fileDownloadModule,
    ...fileTransferModule,
    ...statusModule,

    onInit() {
      this.downloadingVideoId = ''
    },

    async onRequest(req, res) {
      // методы: vault.auth | vault.list | vault.download
      const [, action] = String((req && req.method) || '').split('.')
      const params = (req && req.params) || {}
      try {
        switch (action) {
          case 'auth': {
            res(null, { ok: this.checkPin(params.pin) })
            break
          }
          case 'list': {
            const videos = await this.listVideos()
            res(null, { ok: true, videos: videos })
            break
          }
          case 'download': {
            const id = String(params.id || '')
            if (!/^[a-f0-9]{32}$/.test(id)) {
              res(null, { ok: false, error: 'Некорректный ID видео' })
              break
            }
            if (this.downloadingVideoId) {
              res(null, { ok: false, error: 'Дождитесь окончания текущей загрузки' })
              break
            }
            const cfg = this.getApiConfig()
            if (!cfg) {
              res(null, { ok: false, error: 'API не настроен' })
              break
            }
            const video = {
              id: id,
              title: String(params.title || 'Video').slice(0, 100),
              sizeBytes: Number(params.sizeBytes) || 0,
            }
            this.downloadingVideoId = id
            if (!this.downloadVideo(video, cfg)) {
              this.downloadingVideoId = ''
              res(null, { ok: false, error: 'Скачивание не запустилось' })
              break
            }
            res(null, { ok: true, phase: 'downloading-to-phone' })
            break
          }
          default: {
            res(null, { ok: false, error: 'Неизвестная команда' })
          }
        }
      } catch (e) {
        const message = e && e.message ? String(e.message) : 'Ошибка связи с сервером'
        res(null, { ok: false, error: message.slice(0, 120) })
      }
    },

    onDestroy() {
      this.downloadingVideoId = ''
    },
  }),
)
