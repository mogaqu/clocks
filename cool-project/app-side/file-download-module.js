// Сервер -> телефон
export const fileDownloadModule = {
  downloadVideo(video, cfg) {
    const task = this.download(cfg.base + '/api/videos/' + encodeURIComponent(video.id) + '/file', {
      headers: cfg.headers,
      timeout: 12 * 60 * 60 * 1000,
      filePath: video.id + '.zvd',
    })
    if (!task) return false

    let lastPercent = -1
    task.onProgress = (progress) => {
      const data = progress || {}
      // Формы события у downloader разные в зависимости от прошивки — пробуем все.
      const loaded = Number(
        data.totalBytesWritten || data.loadedSize || data.loaded || data.bytesWritten || 0,
      )
      const total = Number(
        data.totalBytesExpectedToWrite || data.fileSize || data.total || video.sizeBytes || 0,
      )
      const percent = total > 0 ? Math.floor((100 * loaded) / total) : -1
      if (percent === lastPercent) return // не флудим BLE-событиями на каждый чанк
      if (percent >= 0) lastPercent = percent
      this.emitStatus({
        id: video.id,
        phase: 'downloading-to-phone',
        loaded: loaded,
        total: total,
      })
    }
    task.onSuccess = (result) => {
      const filePath = result && result.filePath
      if (!filePath) {
        this.downloadingVideoId = ''
        this.emitStatus({ id: video.id, phase: 'error', message: 'Файл не найден на телефоне' })
        return
      }
      this.emitStatus({ id: video.id, phase: 'phone-download-complete' })
      this.transferVideo(filePath, video)
    }
    task.onFail = () => {
      this.downloadingVideoId = ''
      this.emitStatus({ id: video.id, phase: 'error', message: 'Сервер не передал файл на телефон' })
    }
    task.onComplete = () => {}
    return true
  },
}
