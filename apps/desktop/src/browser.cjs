const { localServiceJson } = require('./runtime.cjs')

// Keep the private token and one-time browser ticket out of renderer IPC.
function createBrowserLauncher({ getService, token, openExternal, request = fetch }) {
  let pending
  async function launch() {
    try {
      const service = getService()
      const origin = service?.origin
      const result = await localServiceJson(origin, '/_browser/launch', token, 6000, request, 'POST')
      const ticket = result?.ticket
      if (typeof ticket !== 'string' || !/^[0-9a-f]{64}$/.test(ticket)) return false
      const current = getService()
      if (current?.origin !== origin || current.generation !== service.generation) return false
      await openExternal(origin + '/_browser/open/' + ticket)
      return true
    } catch {
      // Launch errors may contain the ticket URL.
      return false
    }
  }
  return () => {
    if (!pending) pending = launch().finally(() => { pending = undefined })
    return pending
  }
}

module.exports = { createBrowserLauncher }
