import { ref, computed, watch } from 'vue'
import type { Session, Message } from '@/types'
import type { ApiMessage } from '@/api'
import { api } from '@/api'
import { serviceMessage } from '@/api/errors'
import { useToast } from './useToast'
import { readableDiscussion } from '@/utils/discussionText'
import { useProjects } from './useProjects'

const sessions = ref<Session[]>([])
const sessionListFailed = ref(false)
const activeSessionId = ref<string | null>(null)
const isCreatingSession = ref(false)
let listVersion = 0
let titleSyncEnabled = false
let titleSyncVersion = 0
let titleRequestInFlight = false
let titleTimer: ReturnType<typeof setTimeout> | undefined
let titleRetryDelay = 2000
type ConversationChange = (sessionId: string, missingFromList: boolean) => void
let onConversationChange: ConversationChange | undefined
let returning = false
let wasAway = false
const pendingTitle = (session: Pick<Session, 'title_status'>) =>
  session.title_status === 'pending' || session.title_status === 'running'

function scheduleTitleSync() {
  clearTimeout(titleTimer)
  if (!titleSyncEnabled || titleRequestInFlight || document.hidden || !sessions.value.some(pendingTitle)) return
  titleTimer = setTimeout(() => { void syncTitles() }, titleRetryDelay)
}

async function syncTitles() {
  if (!titleSyncEnabled || titleRequestInFlight || document.hidden) return
  titleRequestInFlight = true
  const version = titleSyncVersion
  const ids = sessions.value.filter(pendingTitle).map(session => session.id)
  try {
    for (let start = 0; start < ids.length; start += 100) {
      const updates = await api.sessionTitleUpdates(ids.slice(start, start + 100))
      if (version !== titleSyncVersion || !titleSyncEnabled) return
      for (const update of updates) {
        const session = sessions.value.find(item => item.id === update.id)
        // A manual rename or newer refresh wins over an older title poll.
        if (session && pendingTitle(session)) Object.assign(session, update)
      }
    }
    titleRetryDelay = 2000
  } catch {
    // Background metadata sync should not interrupt a chat with error toasts.
    titleRetryDelay = Math.min(titleRetryDelay * 2, 15000)
  } finally {
    titleRequestInFlight = false
    scheduleTitleSync()
  }
}

function markAway() { wasAway = true }
async function resumeTitleSync() {
  if (document.hidden) {
    markAway()
    clearTimeout(titleTimer)
    return
  }
  if (!wasAway || returning || !titleSyncEnabled) return
  wasAway = false
  returning = true
  const id = activeSessionId.value
  const previous = activeSession.value
  try {
    if (!await refreshSessionList() || !id || activeSessionId.value !== id) return
    const current = activeSession.value
    // List responses may be incomplete. Let the selected conversation verify
    // a deletion against its own endpoint before discarding any messages.
    if (!current || !previous || current.is_discussing !== previous.is_discussing
        || current.message_count !== previous.message_count || current.preview !== previous.preview
        || current.updated_at !== previous.updated_at) {
      onConversationChange?.(id, !current)
    }
  } finally { returning = false }
}

function startTitleSync(onChange?: ConversationChange) {
  if (titleSyncEnabled) return
  titleSyncEnabled = true
  wasAway = document.hidden
  onConversationChange = onChange
  document.addEventListener('visibilitychange', resumeTitleSync)
  window.addEventListener('blur', markAway)
  window.addEventListener('focus', resumeTitleSync)
  scheduleTitleSync()
}

function stopTitleSync() {
  titleSyncEnabled = false
  titleSyncVersion++
  onConversationChange = undefined
  clearTimeout(titleTimer)
  document.removeEventListener('visibilitychange', resumeTitleSync)
  window.removeEventListener('blur', markAway)
  window.removeEventListener('focus', resumeTitleSync)
}

watch(() => sessions.value.map(session => session.id + ':' + session.title_status).join(','), scheduleTitleSync)
if (import.meta.hot) import.meta.hot.dispose(stopTitleSync)

const activeSession = computed(() =>
  sessions.value.find(s => s.id === activeSessionId.value) || null
)
const activeSessionTitle = computed(() => activeSession.value?.title || '')

const { showToast } = useToast()

function normalizeMessage(m: ApiMessage | Message): Message {
  const rawError = m.type === 'ai' ? m.metadata?.error : undefined
  const error = rawError && serviceMessage(rawError, '模型未能完成回答，请稍后重试')
  return {
    id: m.id,
    session_id: m.session_id,
    type: m.type,
    model_id: m.model_id || undefined,
    content: error && m.content === rawError ? error
      : m.type === 'ai' && m.metadata?.discussion && m.content ? readableDiscussion(m.content) : m.content || '',
    phase: m.phase || 'idle',
    round: m.round ?? 1,
    reply_to: m.reply_to || undefined,
    created_at: m.created_at,
    metadata: error ? { ...m.metadata, error } : m.metadata,
  } as Message
}

async function refreshSessionList() {
  const version = ++listVersion
  try {
    const items = await api.listSessions()
    if (version !== listVersion) return false
    sessions.value = items
    sessionListFailed.value = false
    return true
  } catch {
    if (version === listVersion) sessionListFailed.value = true
    return false
  }
}

async function loadSessionMessages(sessionId: string): Promise<Message[]> {
  try {
    const session = await api.getSession(sessionId)
    const msgs = (session.messages || []).map(normalizeMessage)
    return msgs.sort(
      (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
    )
  } catch (e) {
    console.error('Failed to load session messages:', e)
    showToast('加载会话消息失败', 'error')
    return []
  }
}

async function newSession(modelIds: string[]) {
  if (isCreatingSession.value) return null
  if (activeSessionId.value) {
    const current = sessions.value.find(s => s.id === activeSessionId.value)
    if (current && current.message_count === 0 && current.project_id === useProjects().context.value.project_id) return null
  }

  isCreatingSession.value = true
  try {
    const session = await api.createSession({
      title: '新讨论',
      model_ids: modelIds,
      ...useProjects().context.value,
    })
    await refreshSessionList()
    return session.id
  } catch (e) {
    console.error('Failed to create session:', e)
    showToast('创建会话失败', 'error')
    return null
  } finally {
    isCreatingSession.value = false
  }
}

async function deleteSession(sessionId: string) {
  await api.deleteSession(sessionId)
  sessions.value = sessions.value.filter(session => session.id !== sessionId)
  void refreshSessionList()
}

async function updateSessionTitle(sessionId: string, title: string) {
  const updated = await api.updateSession(sessionId, { title })
  listVersion++
  const session = sessions.value.find(item => item.id === sessionId)
  if (session) Object.assign(session, { title: updated.title, title_status: 'manual' })
  await refreshSessionList()
}

export function useSessions() {
  return {
    sessions,
    sessionListFailed,
    activeSessionId,
    activeSession,
    activeSessionTitle,
    isCreatingSession,
    refreshSessionList,
    startTitleSync,
    stopTitleSync,
    loadSessionMessages,
    newSession,
    deleteSession,
    updateSessionTitle,
    normalizeMessage,
  }
}
