// Статус загрузки/передачи -> часы (страница ловит его в onCall)
export const statusModule = {
  emitStatus(params) {
    try {
      this.call({ method: 'vault.downloadStatus', params: params })
    } catch (e) {}
  },
}
