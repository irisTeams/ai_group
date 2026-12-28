// A lost HTTP response must not turn a retry into another billable run.
const attempts = new Map<string, { fingerprint: string; id: string }>()
const key = (sessionId: string) => `ai_group_run_request:${sessionId}`

export async function requestIdFor(sessionId: string, payload: unknown) {
  const bytes = new TextEncoder().encode(JSON.stringify(payload))
  const hash = await crypto.subtle.digest('SHA-256', bytes)
  const fingerprint = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, '0')).join('')
  let previous = attempts.get(sessionId)
  if (!previous) {
    try { previous = JSON.parse(sessionStorage.getItem(key(sessionId)) || 'null') } catch { /* Storage may be disabled. */ }
  }
  if (previous?.fingerprint === fingerprint && /^[a-f0-9-]{36}$/i.test(previous.id)) return previous.id
  const attempt = { fingerprint, id: crypto.randomUUID() }
  attempts.set(sessionId, attempt)
  // Store only a digest and UUID, never the question or credentials.
  try { sessionStorage.setItem(key(sessionId), JSON.stringify(attempt)) } catch { /* In-memory retry still works. */ }
  return attempt.id
}

export function acknowledgeRequest(sessionId: string) {
  attempts.delete(sessionId)
  try { sessionStorage.removeItem(key(sessionId)) } catch { /* Optional persistence. */ }
}
