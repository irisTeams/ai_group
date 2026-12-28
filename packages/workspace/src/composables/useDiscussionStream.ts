import { useAttachments } from './useAttachments'
import { ref, computed } from 'vue'
import type { Message, PhaseType, ResearchSnapshot } from '@/types'
import { api, apiUrl, ApiError } from '@/api'
import { errorMessage, serviceMessage } from '@/api/errors'
import { useSessions } from './useSessions'
import { useToast } from './useToast'
import { useChatMode } from './useChatMode'
import { useResearch } from './useResearch'
import { useProjects } from './useProjects'
import { acknowledgeRequest, requestIdFor } from '@/utils/runRequests'
import { parseStreamEvent, type StreamEvent } from '@/utils/streamEvents'
import { useKnowledgeScope } from './useKnowledgeScope'
import { useTaskIntent } from './useTaskIntent'

const messages = ref<Message[]>([])
const messagesById = computed(() => {
  const index = new Map<string, Message>()
  for (const message of messages.value) index.set(message.id, message)
  return index
})
export const ROUND_PAGE_SIZE = 20
const olderRounds = ref(0)
let historyRequest: symbol | undefined
const phase = ref<PhaseType>('idle')
const isStreaming = ref(false)
const switchingTo = ref<string | null>(null)
const isSwitchingSession = computed(() => switchingTo.value !== null)
const sessionLoadError = ref(false)
const inputText = ref('')
const streamStatus = ref<'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed'>('idle')
const phaseIndex = computed(() => ['idle', 'proposal', 'debate', 'aggregation', 'done'].indexOf(phase.value))
const { activeSessionId, refreshSessionList, normalizeMessage } = useSessions()
const { showToast } = useToast()
const { chatMode, selectedSingleModelId, selectedDiscussionIds, selectedChiefId, setChatMode, selectSingleModel } = useChatMode()
const research = useResearch()
const tasks = useTaskIntent()
const knowledge = useKnowledgeScope()
const stoppingRuns = ref(new Set<string>())
const isStopping = computed(() => isStreaming.value && research.runs.value.some(run =>
  stoppingRuns.value.has(run.id) || run.status === 'cancelling'))
function rememberPreferences(id: string) {
  tasks.remember(id, { taskIntent: tasks.taskIntent.value, webSearch: research.webSearch.value,
    knowledge: knowledge.selection(), mode: chatMode.value, chiefId: selectedChiefId.value, singleModelId: selectedSingleModelId.value,
    discussionIds: selectedDiscussionIds.value ? [...selectedDiscussionIds.value] : null })
}
const drafts = new Map<string, string>()
const cursors = new Map<string, string>()
const pending = new Set<string>()
let eventSource: EventSource | null = null
let stopMonitoring: (() => void) | undefined
let reconnectTimer: ReturnType<typeof setTimeout> | null = null
let reconnectAttempts = 0
// A request to navigate invalidates earlier navigation and context actions.
// The visible conversation keeps its own stream until the new snapshot commits.
let navigationVersion = 0
let selectionVersion = 0
const textStates = new Map<string, { runId: string; content: string; sequence: number }>()
type TextBatch = { message: Message; content: string; replace: boolean; sessionId: string; version: number }
const pendingText = new Map<string, TextBatch>()
let textScope = ''
let textFrame = 0
let textTimer: ReturnType<typeof setTimeout> | undefined

function flushText() {
  cancelAnimationFrame(textFrame); clearTimeout(textTimer)
  textFrame = 0; textTimer = undefined
  for (const pending of pendingText.values()) {
    if (pending.sessionId !== activeSessionId.value || pending.version !== selectionVersion) continue
    // Text-only batches retain the reactive row so history grouping stays cached.
    pending.message.content = pending.content
    if (pending.replace) upsertMessage(pending.message)
  }
  pendingText.clear()
}
function resetText() {
  cancelAnimationFrame(textFrame); clearTimeout(textTimer)
  textFrame = 0; textTimer = undefined
  pendingText.clear(); textStates.clear(); textScope = ''
}
function queueText(batch: TextBatch) {
  pendingText.set(batch.message.id, batch)
  if (!textFrame) {
    textFrame = requestAnimationFrame(flushText)
    // rAF pauses in hidden tabs; keep the buffer bounded and resumable there too.
    textTimer = setTimeout(flushText, 50)
  }
}

function disconnect() {
  stopMonitoring?.()
  stopMonitoring = undefined
  eventSource?.close()
  eventSource = null
}
function closeStream() {
  flushText()
  if (reconnectTimer) clearTimeout(reconnectTimer)
  reconnectTimer = null
  disconnect()
  isStreaming.value = false
  streamStatus.value = 'closed'
  reconnectAttempts = 0
}
function upsertMessage(message: Message) {
  const index = messages.value.findIndex(item => item.id === message.id)
  if (index < 0) messages.value.push(message)
  else messages.value[index] = { ...messages.value[index], ...message }
}
async function readSnapshot(sessionId: string, isCurrent: () => boolean) {
  const session = await api.getSession(sessionId, { limit: ROUND_PAGE_SIZE })
  if (!isCurrent()) return null
  if (session?.id !== sessionId || (!Array.isArray(session.messages) && session.message_count !== 0)
    || session.messages?.some(message => message?.session_id !== sessionId)) throw new ApiError('会话记录不完整，请重新加载', 200)
  // A missing receipt may hide an explicit no-documents choice. Older servers
  // need a separate read, but a failed read must never widen a user's scope.
  const snapshot = session.timeline?.research ?? await research.fetchResearch(sessionId)
  if (!Array.isArray(snapshot?.runs) || !Array.isArray(snapshot.searches) || !Array.isArray(snapshot.sources)) {
    throw new ApiError('讨论记录不完整，请重新加载', 200)
  }
  return { session, snapshot }
}
async function syncSnapshot(sessionId: string, version: number) {
  const contextAtStart = useProjects().context.value
  const isCurrent = () => activeSessionId.value === sessionId && version === selectionVersion
  const result = await readSnapshot(sessionId, isCurrent)
  if (!result || !isCurrent()) return null
  return applySnapshot(result.session, result.snapshot, contextAtStart)
}
// Another window can submit a turn while this one is in the background.
// Keep drafts, selections and earlier pages. A local send or navigation wins.
let resumeVersion = 0
export async function resumeConversation(sessionId: string, missingFromList = false) {
  const version = selectionVersion
  const request = ++resumeVersion
  const original = messages.value
  const current = () => activeSessionId.value === sessionId && version === selectionVersion
    && request === resumeVersion && !pending.has(sessionId) && !isStreaming.value && !isSwitchingSession.value
    && (missingFromList || !sessionLoadError.value) && messages.value === original
  if (!current()) return
  if (missingFromList) {
    try {
      await api.getSession(sessionId, { limit: 1 })
    } catch (error) {
      if (!current() || useSessions().activeSession.value) return
      if (error instanceof ApiError && error.status === 404) {
        // A deletion in another client invalidates the server-side attachments,
        // but it must not destroy text the user is still composing here.
        const draft = inputText.value
        forgetSession(sessionId)
        inputText.value = draft
        showToast(draft ? '会话已删除，草稿已保留' : '会话已删除', 'info')
      } else {
        showToast('暂时无法同步会话', 'error')
      }
    }
    return
  }
  const context = useProjects().context.value
  try {
    const result = await readSnapshot(sessionId, current)
    if (!result || !current()) return
    const session = applySnapshot(result.session, result.snapshot, context)
    if (session.is_discussing) connectStream(sessionId)
  } catch {
    if (current()) showToast('会话同步失败，请重新打开会话', 'error')
  }
}
function applySnapshot(session: Awaited<ReturnType<typeof api.getSession>>, snapshot: ResearchSnapshot,
  contextAtStart = useProjects().context.value) {
  const projects = useProjects()
  flushText()
  const incoming = (session.messages || []).map(item => {
    const message = normalizeMessage(item), text = textStates.get(message.id)
    // A reconnect HTTP snapshot may still have an empty, streaming DB row.
    // Retain the text associated with our cursor instead of losing its delta base.
    if (text && message.metadata?.status === 'streaming' && message.metadata.run_id === text.runId) {
      return { ...message, content: text.content }
    }
    textStates.delete(message.id)
    return message
  })
  const first = incoming[0]?.round
  const remaining = session.timeline?.remaining || 0
  const overlaps = first && remaining > 0 && messages.value.some(message => message.round === first)
  const earlier = overlaps ? messages.value.filter(message => message.round < first) : []
  const previousCount = new Set(earlier.map(item => item.round)).size
  olderRounds.value = Math.max(0, remaining - previousCount)
  messages.value = [...earlier, ...incoming]
  // A successful user change after this GET started wins over its stale copy.
  if (projects.context.value === contextAtStart) projects.applyContext(session.context)
  phase.value = session.phase || 'idle'
  if (earlier.length) research.mergePage(snapshot, first)
  else research.applyResearch(snapshot)
  for (const run of snapshot.runs) {
    if (!['queued', 'running', 'cancelling'].includes(run.status)) stoppingRuns.value.delete(run.id)
  }
  return session
}
async function loadEarlier(): Promise<number | undefined> {
  const id = activeSessionId.value
  const before = messages.value[0]?.round
  if (!id || !before || !olderRounds.value || historyRequest) return
  const request = Symbol()
  historyRequest = request
  try {
    const page = await api.getSession(id, { limit: ROUND_PAGE_SIZE, before })
    if (historyRequest !== request || activeSessionId.value !== id || messages.value[0]?.round !== before) return
    const earlier = (page.messages || []).filter(message => message.round < before).map(normalizeMessage)
    if (!page.timeline) throw new Error('服务未返回分页信息')
    olderRounds.value = page.timeline.remaining
    if (!earlier.length) return
    research.mergePage(page.timeline.research)
    messages.value = [...earlier, ...messages.value]
    return earlier[0]!.round
  } catch {
    if (historyRequest === request) showToast('较早的对话加载失败，请重试', 'error')
  } finally {
    if (historyRequest === request) historyRequest = undefined
  }
}
function resyncStream(sessionId: string, version: number) {
  cursors.delete(sessionId)
  closeStream(); resetText()
  isStreaming.value = true
  streamStatus.value = 'reconnecting'
  void syncSnapshot(sessionId, version).then(session => {
    if (!session) return
    if (session.is_discussing) connectStream(sessionId)
    else closeStream()
  }).catch(() => {
    // A transient snapshot failure must not strand an accepted run. Replay from
    // the beginning; regular stream errors still use the capped backoff.
    if (activeSessionId.value === sessionId && version === selectionVersion) connectStream(sessionId)
  })
}
function handleStreamEvent(data: StreamEvent, sessionId: string, version: number, runId?: string) {
  if (activeSessionId.value !== sessionId || version !== selectionVersion) return
  try {
    if (data.type === 'heartbeat') return
    if (data.type === 'resync') {
      resyncStream(sessionId, version)
      return
    }
    if (!('run_id' in data)) return
    if (data.sequence !== undefined) {
      const previous = cursors.get(sessionId)
      if (previous?.startsWith(`${runId}:`) && Number(previous.slice(previous.lastIndexOf(':') + 1)) >= data.sequence) return
      if (data.type === 'delta') {
        const base = textStates.get(data.msg_id)
        if (!base || base.runId !== data.run_id || base.sequence !== data.base_sequence) {
          resyncStream(sessionId, version)
          return
        }
      }
      cursors.set(sessionId, data.event_id!)
    }
    if (research.handleResearchEvent(data)) return
    if (data.type === 'phase') { phase.value = data.phase; return }
    if ('msg_id' in data) {
      const pending = pendingText.get(data.msg_id)
      const existing = pending?.message || messagesById.value.get(data.msg_id)
      const priorText = pending?.content ?? existing?.content
      const streamed = data.type === 'chunk' || data.type === 'delta'
      const failure = data.error && serviceMessage(data.error, '模型未能完成回答，请稍后重试')
      const content = data.type === 'start' ? priorText || ''
        : data.type === 'delta' ? textStates.get(data.msg_id)!.content + data.delta!
        : data.type === 'error' && (!data.content || data.content === data.error) ? priorText || failure || ''
        : data.content ?? ''
      if (streamed) textStates.set(data.msg_id, { runId: data.run_id, sequence: data.sequence!, content })
      else {
        pendingText.delete(data.msg_id)
        if (data.type !== 'start') textStates.delete(data.msg_id)
      }
      // start may be missed during reconnection; complete/error carry a full identity.
      if (streamed && !existing) return
      if (streamed && existing?.type === 'ai' && existing.metadata?.run_id === data.run_id && !existing.metadata.error
        && !data.metadata && !data.model_id && !data.phase && data.round == null && !data.reply_to) {
        // A metadata-bearing update earlier in this frame still needs to commit.
        if (pending) pending.content = content
        else queueText({ message: existing, content, replace: false, sessionId, version })
        return
      }
      const message: Message = {
        ...existing, id: data.msg_id, session_id: sessionId, type: 'ai',
        model_id: data.model_id || existing?.model_id, content,
        phase: data.phase || existing?.phase || 'chat', round: data.round ?? existing?.round ?? 1,
        reply_to: data.reply_to || existing?.reply_to,
        created_at: existing?.created_at || new Date().toISOString(),
        metadata: { ...(data.metadata || existing?.metadata), run_id: data.run_id || existing?.metadata?.run_id },
      }
      if (streamed) {
        const update = message.metadata?.error ? normalizeMessage(message) : message
        queueText({ message: update, content: update.content, replace: true, sessionId, version })
      } else upsertMessage(normalizeMessage(message))
      return
    }
    if (data.type === 'done' || data.type === 'error' || data.type === 'cancel') {
      stoppingRuns.value.delete(data.run_id)
      closeStream()
      phase.value = data.status
      if (data.error) showToast(serviceMessage(data.error, '本轮未完成，请查看各模型的状态'), 'error')
      void syncSnapshot(sessionId, version).catch(() => {
        if (activeSessionId.value === sessionId && version === selectionVersion) {
          showToast('本轮已结束，暂时无法同步完整记录，请稍后刷新', 'info')
        }
      })
      void refreshSessionList()
    }
  } catch {
    if (activeSessionId.value === sessionId && version === selectionVersion) resyncStream(sessionId, version)
  }
}
// The server sends a heartbeat every 20 seconds during long model requests.
// Pause the deadline while background tabs have their timers throttled.
const SILENT_STREAM_MS = 80_000
function monitorStream(onSilent: () => void) {
  let timer: number | undefined
  let lastEvent = Date.now()
  function check() {
    if (document.hidden) return
    const remaining = SILENT_STREAM_MS - (Date.now() - lastEvent)
    if (remaining > 0) timer = window.setTimeout(check, remaining)
    else onSilent()
  }
  function activity() { lastEvent = Date.now() }
  function reset() {
    window.clearTimeout(timer)
    activity()
    check()
  }
  document.addEventListener('visibilitychange', reset)
  stopMonitoring = () => {
    window.clearTimeout(timer)
    document.removeEventListener('visibilitychange', reset)
  }
  check()
  return activity
}
function scheduleReconnect(sessionId: string, version: number, path: string) {
  const current = () => activeSessionId.value === sessionId && version === selectionVersion
  if (!current()) return
  disconnect()
  isStreaming.value = true
  streamStatus.value = 'reconnecting'
  reconnectAttempts++
  if (reconnectAttempts === 6) showToast('连接仍未恢复，将继续自动重试。', 'info')
  // The server can still be generating and billing this round. Keep stop
  // available and the composer locked until a terminal snapshot arrives.
  if (reconnectTimer) clearTimeout(reconnectTimer)
  reconnectTimer = setTimeout(async () => {
    reconnectTimer = null
    if (!current()) return
    try {
      const session = await syncSnapshot(sessionId, version)
      if (!session || !current()) return
      if (!session.is_discussing) { closeStream(); void refreshSessionList(); return }
    } catch (error) {
      if (!current()) return
      if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
        closeStream()
        sessionLoadError.value = true
        void refreshSessionList()
        return
      }
    }
    if (current()) connectStream(sessionId, true, path)
  }, 1000 * 2 ** Math.min(reconnectAttempts - 1, 4))
}
function connectStream(sessionId: string, reconnect = false, streamPath?: string) {
  if (!sessionId || activeSessionId.value !== sessionId) return
  if (!reconnect) closeStream()
  else disconnect()
  const version = selectionVersion
  const runId = [...research.runs.value].sort((a, b) => b.round - a.round)[0]?.id
  const scope = `${sessionId}:${runId}`
  if (textScope !== scope) { resetText(); cursors.delete(sessionId); textScope = scope }
  const cursor = cursors.get(sessionId)
  const path = streamPath || '/api/discussion/stream/' + sessionId
  let source: EventSource
  try {
    source = new EventSource(apiUrl(path) + '?protocol=2' + (cursor ? '&after=' + encodeURIComponent(cursor) : ''))
  } catch {
    scheduleReconnect(sessionId, version, path)
    return
  }
  eventSource = source
  isStreaming.value = true
  streamStatus.value = reconnect ? 'reconnecting' : 'connecting'
  const ownsStream = () => eventSource === source && activeSessionId.value === sessionId && selectionVersion === version
  const retry = () => { if (ownsStream()) scheduleReconnect(sessionId, version, path) }
  const activity = monitorStream(retry)
  source.onopen = () => {
    if (!ownsStream()) return
    activity()
    streamStatus.value = 'open'
  }
  source.onmessage = event => {
    if (!ownsStream()) return
    const data = parseStreamEvent(event.data, sessionId, runId, event.lastEventId)
    if (!data) return
    activity()
    reconnectAttempts = 0
    handleStreamEvent(data, sessionId, version, runId)
  }
  source.onerror = retry
}
function checkReceipt(result: Awaited<ReturnType<typeof api.editAndResend>>, sessionId: string) {
  if (result?.session_id !== sessionId || !result.run_id || !result.user_msg?.id || result.user_msg.type !== 'user'
    || result.user_msg.session_id !== sessionId || result.user_msg.round !== result.round || !Number.isSafeInteger(result.round)) {
    throw new ApiError('未能确认发送结果，请先查看会话记录', 202)
  }
}
function sendFailure(error: unknown, fallback: string) {
  if (error instanceof ApiError) {
    if (error.status === 0) return '连接中断，未能确认发送结果，请先查看会话记录'
    if (error.status === 408 || error.status === 504) return '请求超时，未能确认发送结果，请先查看会话记录'
    if (error.status >= 200 && error.status < 300) return '未能读取发送结果，请先查看会话记录'
  }
  return errorMessage(error, fallback)
}
async function followAcceptedRun(sessionId: string, version: number) {
  if (activeSessionId.value !== sessionId) return
  if (version !== selectionVersion) {
    const session = await syncSnapshot(sessionId, selectionVersion)
    if (!session) return
    if (!session.is_discussing) { closeStream(); return }
  }
  cursors.delete(sessionId)
  connectStream(sessionId)
}
async function send(mode: 'single' | 'discussion', modelId?: string, modelIds?: string[], chiefId?: string) {
  const draft = inputText.value
  const text = draft.trim()
  const sessionId = activeSessionId.value
  if (!text || isStreaming.value || sessionLoadError.value || !sessionId || pending.has(sessionId)) return
  if (mode === 'single' && !modelId) { showToast('请先选择一个模型', 'error'); return }
  pending.add(sessionId)
  // A previous round's terminal snapshot may still be in flight when a new
  // message is sent. Invalidate it just as we do when changing sessions.
  const version = ++selectionVersion
  const attachmentIds = [...useAttachments().ids.value]
  const searchEnabled = research.webSearch.value
  const knowledgeBaseIds = knowledge.selection().ids
  const taskIntent = tasks.taskIntent.value || undefined
  inputText.value = ''
  drafts.set(sessionId, '')
  let accepted = false
  try {
    const requestId = await requestIdFor(sessionId, { mode, text, modelId, modelIds, searchEnabled, taskIntent, knowledgeBaseIds, chiefId, ...(attachmentIds.length ? { attachmentIds } : {}) })
    const result = mode === 'single'
      ? await api.sendSingleChat(sessionId, modelId!, text, searchEnabled, requestId, taskIntent, attachmentIds, knowledgeBaseIds)
      : await api.startDiscussion(sessionId, text, searchEnabled, requestId, modelIds, taskIntent, attachmentIds, knowledgeBaseIds, chiefId)
    checkReceipt(result, sessionId)
    accepted = true
    useAttachments().accepted(sessionId, attachmentIds)
    acknowledgeRequest(sessionId)
    if (activeSessionId.value === sessionId) {
      if (version === selectionVersion) {
        upsertMessage(normalizeMessage(result.user_msg))
        research.recordRun(result.run_id, result.round, mode, searchEnabled)
        const run = research.runs.value.find(item => item.id === result.run_id)
        if (run) {
          run.options.model_ids = mode === 'single' ? [modelId!] : modelIds
          run.options.task_intent = taskIntent
          run.options.knowledge_base_ids = knowledgeBaseIds
        }
        phase.value = mode === 'single' ? 'chat' : 'proposal'
      }
      await followAcceptedRun(sessionId, version)
    }
    void refreshSessionList()
  } catch (error) {
    // Once accepted, a failed refresh belongs to the stream, not to a retry
    // of the billable request. Keep any newer draft exactly as the user typed it.
    if (accepted) {
      if (activeSessionId.value === sessionId) resyncStream(sessionId, selectionVersion)
      return
    }
    showToast(sendFailure(error, '发送失败，请重试'), 'error')
    if (activeSessionId.value === sessionId && !inputText.value) inputText.value = draft
    else if (!drafts.get(sessionId)) drafts.set(sessionId, draft)
  } finally { pending.delete(sessionId) }
}
async function sendMessage(modelIds: string[], chiefId: string) {
  await send('discussion', undefined, modelIds, chiefId)
}
async function sendSingleChatMessage(modelId: string) { await send('single', modelId) }
async function editAndResend(message: Message, content: string) {
  const sessionId = activeSessionId.value
  if (!sessionId || sessionId !== message.session_id || pending.has(sessionId) || isStreaming.value || !content.trim()) return false
  if ([...messages.value].reverse().find(item => item.type === 'user')?.id !== message.id) return false
  pending.add(sessionId)
  const version = ++selectionVersion
  const previousRun = research.runs.value.find(run => run.round === message.round)
  let accepted = false
  try {
    const requestId = await requestIdFor(sessionId, { edit: message.id, content: content.trim() })
    const result = await api.editAndResend(sessionId, message.id, content.trim(), requestId)
    checkReceipt(result, sessionId)
    accepted = true
    acknowledgeRequest(sessionId)
    if (activeSessionId.value === sessionId) {
      if (version === selectionVersion) {
        closeStream(); resetText(); cursors.delete(sessionId)
        messages.value = messages.value.filter(item => item.round !== message.round)
        upsertMessage(normalizeMessage(result.user_msg))
        const removedIds = new Set(research.runs.value.filter(run => run.round === message.round).map(run => run.id))
        research.runs.value = research.runs.value.filter(run => !removedIds.has(run.id))
        research.searches.value = research.searches.value.filter(item => !removedIds.has(item.run_id))
        research.sources.value = research.sources.value.filter(item => !removedIds.has(item.run_id))
        const mode = result.user_msg.phase === 'chat' ? 'single' : 'discussion'
        research.recordRun(result.run_id, result.round, mode, previousRun?.options.web_search ?? false)
        const run = research.runs.value.find(item => item.id === result.run_id)
        if (run && previousRun) run.options = { ...previousRun.options }
        phase.value = mode === 'single' ? 'chat' : 'proposal'
      }
      await followAcceptedRun(sessionId, version)
    }
    void refreshSessionList()
    return true
  } catch (error) {
    if (accepted) {
      if (activeSessionId.value === sessionId) resyncStream(sessionId, selectionVersion)
      return true
    }
    showToast(sendFailure(error, '重新发送失败，请重试'), 'error')
    return false
  } finally { pending.delete(sessionId) }
}
async function cancelDiscussion() {
  const sessionId = activeSessionId.value
  if (!sessionId || !isStreaming.value || isStopping.value) return
  const run = [...research.runs.value].sort((a, b) => b.round - a.round)[0]
  if (!run) { showToast('正在读取运行状态，请稍后停止', 'info'); return }
  stoppingRuns.value.add(run.id)
  const version = selectionVersion
  try { await api.cancelDiscussion(sessionId, run.id) }
  catch (error) {
    stoppingRuns.value.delete(run.id)
    if (activeSessionId.value !== sessionId || selectionVersion !== version || !isStreaming.value) return
    if (error instanceof ApiError && error.status === 409) {
      resyncStream(sessionId, version)
      showToast('本轮状态已更新，正在同步', 'info')
      return
    }
    showToast(errorMessage(error, '未能停止生成，请重试'), 'error')
  }
}
function resetSession() {
  closeStream()
  resetText()
  sessionLoadError.value = false
  phase.value = 'idle'
  messages.value = []
  olderRounds.value = 0
  historyRequest = undefined
  research.resetResearch()
  research.webSearch.value = false
  tasks.taskIntent.value = 'decision'
  setChatMode('discussion')
  selectedDiscussionIds.value = null
  selectedChiefId.value = null
  selectSingleModel(null)
  useProjects().applyContext()
  knowledge.restore()
}
function forgetSession(sessionId: string) {
  drafts.delete(sessionId)
  tasks.forget(sessionId)
  cursors.delete(sessionId)
  acknowledgeRequest(sessionId)
  useAttachments().discard(sessionId)
  if (switchingTo.value === sessionId) {
    ++navigationVersion
    switchingTo.value = null
  }
  if (activeSessionId.value !== sessionId) return
  ++selectionVersion
  activeSessionId.value = null
  inputText.value = ''
  resetSession()
}
async function switchSession(sessionId: string) {
  if (switchingTo.value === sessionId) return false
  if (activeSessionId.value === sessionId && !sessionLoadError.value) {
    if (switchingTo.value) {
      ++navigationVersion
      switchingTo.value = null
    }
    return false
  }
  const version = ++navigationVersion
  switchingTo.value = sessionId
  const result = await readSnapshot(sessionId, () => navigationVersion === version).catch(() => null)
  if (version !== navigationVersion) return false

  // Publish the title, context, draft and transcript in the same Vue update.
  if (activeSessionId.value) {
    drafts.set(activeSessionId.value, inputText.value)
    if (!sessionLoadError.value) rememberPreferences(activeSessionId.value)
  }
  ++selectionVersion
  resetSession()
  cursors.delete(sessionId)
  activeSessionId.value = sessionId
  inputText.value = drafts.get(sessionId) || ''
  tasks.taskIntent.value = null
  try {
    if (!result) {
      sessionLoadError.value = true
      return false
    }
    const session = applySnapshot(result.session, result.snapshot)
    const remembered = tasks.recall(sessionId)
    const latestRun = [...research.runs.value].sort((a, b) => b.round - a.round)[0]
    const empty = !messages.value.length && !latestRun
    tasks.taskIntent.value = remembered ? remembered.taskIntent : latestRun?.options.task_intent ?? (empty ? 'decision' : null)
    selectedChiefId.value = session.chief_judge_id || null
    knowledge.restore(remembered?.knowledge ?? {
      projectId: latestRun?.context_snapshot?.project?.id ?? null,
      ids: latestRun?.options.knowledge_base_ids,
    })
    research.webSearch.value = remembered?.webSearch ?? latestRun?.options.web_search ?? false
    selectedDiscussionIds.value = session.model_ids?.length ? session.model_ids : null
    const latestAnswer = [...messages.value].reverse().find(message =>
      message.type === 'ai' && (!latestRun || message.round === latestRun.round))
    if (latestRun ? latestRun.mode === 'single' : latestAnswer?.phase === 'chat') {
      setChatMode('single')
      selectSingleModel(latestRun?.options.model_ids?.[0] || latestRun?.options.configuration?.models?.[0]?.id
        || latestAnswer?.model_id || null)
    } else setChatMode('discussion')
    if (remembered) {
      setChatMode(remembered.mode); selectSingleModel(remembered.singleModelId)
      selectedDiscussionIds.value = remembered.discussionIds
      selectedChiefId.value = remembered.chiefId
    }
    if (session.is_discussing) connectStream(sessionId)
    return true
  } catch {
    sessionLoadError.value = true
    return false
  } finally {
    switchingTo.value = null
  }
}
export function useDiscussionStream() {
  return { messages, olderRounds, loadEarlier, phase, isStreaming, isStopping, isSwitchingSession, inputText, phaseIndex, streamStatus, sendMessage,
    rememberPreferences, forgetSession, sessionLoadError, editAndResend, switchingTo,
    selectionVersion: () => `${navigationVersion}:${selectionVersion}`,
    rememberDraft: (sessionId: string, value: string) => { if (!drafts.get(sessionId)) drafts.set(sessionId, value) },
    sendSingleChatMessage, cancelDiscussion, switchSession, connectStream, closeStream }
}
