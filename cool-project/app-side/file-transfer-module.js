// Телефон -> часы (Bluetooth)
export const fileTransferModule = {
  transferVideo(filePath, video) {
    let task
    try {
      task = this.sendFile(filePath, {
        type: 'zvd',
        name: video.id + '.zvd',
        videoId: video.id,
        title: video.title,
        sizeBytes: video.sizeBytes,
      })
    } catch (e) {
      this.downloadingVideoId = ''
      this.emitStatus({ id: video.id, phase: 'error', message: 'Не удалось начать передачу на часы' })
      return
    }
    if (!task) {
      this.downloadingVideoId = ''
      this.emitStatus({ id: video.id, phase: 'error', message: 'Передача на часы не запущена' })
      return
    }
    try {
      let lastPercent = -1
      task.on('progress', (e) => {
        const data = (e && e.data) || e || {}
        let loaded = Number(data.loadedSize || data.loaded || data.bytesWritten || 0)
        let total = Number(data.fileSize || data.total || data.totalSize || video.sizeBytes || 0)
        if (!loaded && typeof data.progress === 'number' && total > 0) {
          // на части прошивок прогресс приходит готовым числом 0..100
          const p = data.progress <= 1 ? data.progress * 100 : data.progress
          loaded = Math.floor((p / 100) * total)
        }
        const percent = total > 0 ? Math.floor((100 * loaded) / total) : -1
        if (percent === lastPercent) return
        if (percent >= 0) lastPercent = percent
        this.emitStatus({
          id: video.id,
          phase: 'transferring',
          loaded: loaded,
          total: total,
        })
      })
      task.on('change', (e) => {
        const data = (e && e.data) || {}
        if (data.readyState === 'transferred') {
          this.emitStatus({ id: video.id, phase: 'transferred' })
          this.downloadingVideoId = ''
        } else if (data.readyState === 'error') {
          this.emitStatus({ id: video.id, phase: 'error', message: 'Bluetooth-передача прервана' })
          this.downloadingVideoId = ''
        }
      })
    } catch (e) {
      // файл всё равно дойдёт; без прогресса — не критично
    }
  },
}
