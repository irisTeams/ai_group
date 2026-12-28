import { computed, ref } from 'vue'
import { projectApi } from '@/api/projects'
import type { MemorySettings, Project, SessionContext } from '@/types/projects'
import type { Message } from '@/types'
import { useUiState } from './useUiState'

const projects = ref<Project[]>([])
const context = ref<SessionContext>({ project_id: null, use_memory: true, recall_history: true })
const contextBusy = ref(false)
const contextError = ref('')
const viewScope = ref('personal')
const projectTabTarget = ref<'memory' | 'profile' | null>(null)
const memoryBoardTarget = computed(() => projectTabTarget.value === 'memory' ? viewScope.value : null)
const memorySettings = ref<MemorySettings>()
const planningBlockReason = computed(() => {
  if (memorySettings.value?.enabled === false) return '项目规划需要在记忆偏好中开启长期记忆'
  if (!context.value.project_id) return '项目规划需要关联项目'
  if (!context.value.use_memory) return '项目规划需要开启本会话的记忆'
  return memorySettings.value ? '' : '请先确认记忆偏好'
})
let memoryRequest: Promise<MemorySettings> | undefined
let memoryRevision = 0
const recordDraft = ref<{ kind: 'memory' | 'decision'; message: Message } | null>(null)
const selectedProject = computed(() => projects.value.find(item => item.id === context.value.project_id))
let refreshVersion = 0

function openProject(scope: string, tab: 'profile' | 'memory' = 'profile') {
  viewScope.value = scope
  projectTabTarget.value = tab
  useUiState().openSettings('projects')
}
function openMemoryBoard(scope = 'personal') {
  openProject(scope, 'memory')
}
function applyMemorySettings(settings: MemorySettings) {
  memoryRevision++
  memorySettings.value = { ...settings }
}
async function refreshMemorySettings(force = false) {
  if (!force && memorySettings.value) return memorySettings.value
  if (memoryRequest) return memoryRequest
  const revision = memoryRevision
  memoryRequest = projectApi.settings().then(settings => {
    // A slow read must not undo a switch saved while it was in flight.
    if (revision === memoryRevision) applyMemorySettings(settings)
    return memorySettings.value || settings
  }).finally(() => { memoryRequest = undefined })
  return memoryRequest
}

async function refreshProjects() {
  const version = ++refreshVersion
  const result = await projectApi.list()
  if (version === refreshVersion) projects.value = result.items
}
function applyContext(value?: SessionContext) {
  context.value = value || { project_id: null, use_memory: true, recall_history: true }
  contextError.value = ''
}
async function updateContext(sessionId: string | null, values: Partial<SessionContext>, isCurrent: () => boolean) {
  if (contextBusy.value) return false
  contextBusy.value = true; contextError.value = ''
  try {
    const saved = sessionId ? await projectApi.setContext(sessionId, values) : { ...context.value, ...values }
    if (!isCurrent()) return false
    applyContext(saved)
    return true
  } catch (error) {
    if (isCurrent()) contextError.value = error instanceof Error ? error.message : '上下文设置未保存'
    return false
  } finally { contextBusy.value = false }
}
export function useProjects() {
  return { projects, context, contextBusy, contextError, viewScope, recordDraft, selectedProject, refreshProjects, applyContext, updateContext,
    memorySettings, refreshMemorySettings, applyMemorySettings, openProject, projectTabTarget, openMemoryBoard, memoryBoardTarget, planningBlockReason }
}
