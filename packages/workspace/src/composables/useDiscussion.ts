import { ref, computed } from 'vue'
import { useAttachments } from './useAttachments'
import type { PhaseType, Message } from '@/types'

import { useModels } from './useModels'
import { useSessions } from './useSessions'
import { useKnowledge } from './useKnowledge'
import { useUiState, type SidebarTab } from './useUiState'
import { useDiscussionStream } from './useDiscussionStream'
import { useChatMode } from './useChatMode'
import { useToast } from './useToast'
import { api } from '@/api'
import { useProjects } from './useProjects'
import { useTaskIntent, type TaskIntent } from './useTaskIntent'
import { useResearch } from './useResearch'

export type { SidebarTab }

const dataReady = ref(false)
const isPreparingMessage = ref(false)

export function useDiscussion() {
  const {
    models, providers, enabledModels, chiefJudge,
    refreshModels, refreshProviders, toggleModel,
    selectAllModels, deselectAllModels, setChiefJudge,
    updateModel, deleteModel,
  } = useModels()

  const {
    sessions, activeSessionId, activeSession, activeSessionTitle,
    isCreatingSession, refreshSessionList, loadSessionMessages,
    newSession: createSessionWithModels, deleteSession: removeSession, updateSessionTitle,
  } = useSessions()

  const {
    knowledgeItems, refreshKnowledgeBases, toggleKnowledgeItem,
  } = useKnowledge()

  const {
    leftPanelCollapsed, sidebarTab, togglePanel, setSidebarTab,
  } = useUiState()

  const {
    messages, phase, isStreaming, isStopping, isSwitchingSession, inputText, phaseIndex, streamStatus,
    sendMessage: streamSendMessage,
    sendSingleChatMessage: streamSendSingleChat,
    cancelDiscussion: streamCancelDiscussion,
    switchSession: streamSwitchSession,
    forgetSession, sessionLoadError, selectionVersion, rememberDraft, rememberPreferences, switchingTo,
    editAndResend: streamEditAndResend,
  } = useDiscussionStream()

  const {
    chatMode, selectedSingleModelId, selectedDiscussionIds, selectedChiefId,
    setChatMode, toggleChatMode, selectSingleModel,
  } = useChatMode()

  const { showToast } = useToast()
  const { selectedProject, planningBlockReason } = useProjects()
  const chatModels = computed(() => {
    const allowed = selectedProject.value?.allowed_model_ids
    const locals = new Set(providers.value.filter(p => p.name.toLowerCase().includes('ollama')).map(p => p.id))
    return enabledModels.value.filter(model => (model.has_api_key || locals.has(model.provider_id))
      && (!allowed?.length || allowed.includes(model.id)))
  })
  const discussionModels = computed(() => chatModels.value.filter(m =>
    selectedDiscussionIds.value === null || selectedDiscussionIds.value.includes(m.id)))
  // Match the backend's runnable-model filter and aggregation-model fallback.
  const discussionJudge = computed(() => discussionModels.value.find(model => model.id === selectedChiefId.value)
    || discussionModels.value.find(model => model.is_chief_judge) || discussionModels.value[0])
  const preferredSingleModel = computed(() =>
    chatModels.value.find(model => model.id === chiefJudge.value?.id) || chatModels.value[0])

  // Apply defaults only on an explicit choice. Restoring a session or changing a
  // model manually must not reset the user's mode or search preference.
  function chooseTask(intent: TaskIntent | null) {
    useTaskIntent().taskIntent.value = intent
    if (!intent) return
    setChatMode(intent === 'quick' ? 'single' : 'discussion')
    if (intent === 'quick') selectSingleModel(preferredSingleModel.value?.id ?? null)
    useResearch().webSearch.value = intent === 'research' && selectedProject.value?.allow_web_search !== false
  }

  const phaseLabel = computed(() => {
    if (streamStatus.value === 'reconnecting') return '正在恢复连接'
    const labels: Record<PhaseType, string> = {
      idle: '等待输入',
      proposal: '独立分析',
      debate: '交叉审阅',
      aggregation: '汇总建议',
      done: '讨论完成',
      chat: '单模型聊天',
      partial: '部分完成',
      failed: '本轮未完成',
      cancelled: '已停止',
      interrupted: '运行已中断',
    }
    return labels[phase.value]
  })

  const totalPhases = 3

  const isProposalThinking = computed(() =>
    isStreaming.value && phase.value === 'proposal' && getPhaseMessages('proposal').length === 0
  )

  const isDebateThinking = computed(() =>
    isStreaming.value && phase.value === 'debate' && getPhaseMessages('debate').length === 0
  )

  const shouldDisableNewSession = computed(() => !dataReady.value || isCreatingSession.value || isSwitchingSession.value || isPreparingMessage.value)

  function setPhase(p: PhaseType) {
    phase.value = p
  }

  function getUserMessages() {
    return messages.value.filter(m => m.type === 'user')
  }

  function getPhaseMessages(p: PhaseType) {
    return messages.value.filter(m => m.phase === p)
  }

  async function prepareAndSend(mode: 'single' | 'discussion') {
    if (useTaskIntent().taskBusy.value || sessionLoadError.value) return
    if (useProjects().contextBusy.value) { showToast('正在保存上下文设置，请稍候', 'info'); return }
    if (useTaskIntent().taskIntent.value === 'planning' && planningBlockReason.value) {
      showToast(planningBlockReason.value, 'info'); return
    }
    if (!dataReady.value || isCreatingSession.value || isSwitchingSession.value || isPreparingMessage.value || isStreaming.value) return
    const text = inputText.value.trim()
    if (!text && !useAttachments().items.value.length) return
    if (!useAttachments().ready.value) { showToast('请等待附件上传成功，或移除失败的附件', 'info'); return }
    if (!text) inputText.value = '请分析这些附件。'
    const modelIds = discussionModels.value.map(model => model.id)
    const judgeId = discussionJudge.value?.id
    // With one participant there is nobody to review. Do not bill a self-review or synthesis.
    const soleParticipant = mode === 'discussion' && modelIds.length === 1
    const modelId = soleParticipant ? modelIds[0] : selectedSingleModelId.value
    if (soleParticipant) mode = 'single'
    if (mode === 'single' && !chatModels.value.some(model => model.id === modelId)) { showToast('请先选择一个模型', 'error'); return }
    if (mode === 'discussion' && !modelIds.length) { showToast('请选择参与讨论的模型', 'error'); return }
    if (mode === 'discussion' && modelIds.length > 30) { showToast('请将参与讨论的模型减少到 30 个以内', 'error'); return }
    const navigation = selectionVersion()
    isPreparingMessage.value = true
    try {
      let sessionId = activeSessionId.value
      if (!sessionId) {
        const draft = inputText.value.trim()
        sessionId = await createSessionWithModels(mode === 'single' ? [modelId!] : modelIds)
        if (!sessionId) return
        useAttachments().transfer('new', sessionId)
        rememberDraft(sessionId, draft)
        if (selectionVersion() !== navigation) return
        rememberPreferences(sessionId)
        await streamSwitchSession(sessionId)
      }
      if (activeSessionId.value !== sessionId || isSwitchingSession.value || sessionLoadError.value) return
      if (mode === 'single') await streamSendSingleChat(modelId!)
      else if (judgeId) await streamSendMessage(modelIds, judgeId)
    } finally {
      isPreparingMessage.value = false
    }
  }

  async function sendMessage() { await prepareAndSend(chatMode.value) }
  async function sendSingleChat() { await prepareAndSend('single') }

  async function editAndResend(message: Message, content: string) {
    if (!dataReady.value || isPreparingMessage.value || isSwitchingSession.value || isStreaming.value ||
        useTaskIntent().taskBusy.value || useProjects().contextBusy.value) return false
    isPreparingMessage.value = true
    try { return await streamEditAndResend(message, content) }
    finally { isPreparingMessage.value = false }
  }

  async function newSession() {
    if (shouldDisableNewSession.value) return null
    const fromSettings = sidebarTab.value === 'settings'
    const emptySession = sessions.value.find(s => s.message_count === 0 && (s.project_id || null) === useProjects().context.value.project_id)
    const navigation = selectionVersion()
    const id = emptySession?.id ?? await createSessionWithModels(chatModels.value.map(m => m.id))
    if (id && navigation === selectionVersion()) {
      await streamSwitchSession(id)
      if (fromSettings && activeSessionId.value === id && !isSwitchingSession.value) setSidebarTab('sessions')
    }
    return id
  }

  async function cancelDiscussion() {
    await streamCancelDiscussion()
  }

  async function switchSession(sessionId: string, refresh = true) {
    const changed = await streamSwitchSession(sessionId)
    if (changed && refresh) void refreshSessionList()
  }

  async function deleteSession(sessionId: string) {
    const wasActive = sessionId === activeSessionId.value
    if (wasActive && isStreaming.value) await streamCancelDiscussion()
    await removeSession(sessionId)
    forgetSession(sessionId)
  }

  return {
    // 状态
    phase,
    messages,
    models,
    providers,
    inputText,
    leftPanelCollapsed,
    isStreaming,
    isStopping,
    streamStatus,
    isCreatingSession,
    isSwitchingSession,
    switchingTo,
    sessionLoadError,
    isPreparingMessage,

    // 计算属性
    phaseLabel,
    phaseIndex,
    totalPhases,
    enabledModels, chatModels, selectedChiefId,
    discussionModels,
    discussionJudge,
    selectedDiscussionIds,
    chiefJudge,
    sessions,
    activeSessionId,
    activeSession,
    activeSessionTitle,
    shouldDisableNewSession,
    knowledgeItems,
    sidebarTab,
    isProposalThinking,
    isDebateThinking,

    showToast,

    // 模型
    toggleModel,
    selectAllModels,
    deselectAllModels,
    setChiefJudge,
    updateModel,
    deleteModel,

    // UI
    togglePanel,
    setPhase,
    getUserMessages,
    getPhaseMessages,
    setSidebarTab,

    // 会话/讨论
    switchSession,
    newSession,
    deleteSession,
    updateSessionTitle,
    sendMessage,
    sendSingleChat,
    editAndResend,
    cancelDiscussion,

    // 聊天模式
    chooseTask,
    preferredSingleModel,
    chatMode,
    selectedSingleModelId,
    setChatMode,
    toggleChatMode,
    selectSingleModel,

    // 知识库
    toggleKnowledgeItem,

    // 刷新
    refreshModels,
    refreshProviders,
    refreshKnowledgeBases,
    refreshSessionList,
    loadSessionMessages,

    // 初始化状态
    dataReady,
  }
}
