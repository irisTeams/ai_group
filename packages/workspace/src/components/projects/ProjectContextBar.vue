<script setup lang="ts">
import { computed, onDeactivated, onMounted, ref, useId, watch, type CSSProperties } from 'vue'
import { projectApi } from '@/api/projects'
import { useProjects } from '@/composables/useProjects'
import { useSettingsRefresh } from '@/composables/useSharedSettings'
import { useUiState } from '@/composables/useUiState'
import { useDiscussion } from '@/composables/useDiscussion'
import { useDiscussionStream } from '@/composables/useDiscussionStream'
import type { SessionContext } from '@/types/projects'
import { taskEntries, useTaskIntent, type TaskIntent } from '@/composables/useTaskIntent'
import ChoiceSelect from '@/components/ui/ChoiceSelect.vue'
import Icon from '@/components/ui/Icon.vue'

const props = defineProps<{ empty: boolean; busy?: boolean; resetKey?: number }>()
const emit = defineEmits<{ 'project-change': [] }>()
const { projects, context, contextBusy, contextError, selectedProject, refreshProjects, updateContext,
  memorySettings, refreshMemorySettings, openMemoryBoard, applyContext } = useProjects()
const { openSettings } = useUiState()
const { taskIntent, taskBusy } = useTaskIntent()
const { activeSessionId, isCreatingSession, isPreparingMessage, chooseTask } = useDiscussion()
const { messages, isStreaming, isSwitchingSession, selectionVersion } = useDiscussionStream()
const expanded = ref(false)
const root = ref<HTMLDetailsElement>()
const trigger = ref<HTMLElement>()
const panel = ref<HTMLElement>()
const placement = ref<CSSProperties>({})
const panelId = useId()
const projectSelectId = useId()
const projectsFailed = ref(false)
const memoryFailed = ref(false)
const retrying = ref(false)
const blocked = computed(() => props.busy || contextBusy.value || taskBusy.value || isPreparingMessage.value ||
  isStreaming.value || isSwitchingSession.value || isCreatingSession.value)
const globallyOff = computed(() => memorySettings.value?.enabled === false)
const memoryOn = computed(() => context.value.use_memory && !globallyOff.value)
const canRecall = computed(() => !!context.value.project_id && memoryOn.value && memorySettings.value?.recall_history !== false)
const memoryHint = computed(() => globallyOff.value ? '请先在记忆偏好中开启长期记忆。'
  : !context.value.project_id ? '使用个人偏好和背景。'
  : selectedProject.value?.include_personal ? '使用项目和个人记忆，新记忆仅记入项目。' : '仅使用项目记忆。')
const memoryLabel = computed(() => {
  if (globallyOff.value) return '全局记忆已关闭'
  if (!context.value.use_memory) return '记忆已关闭'
  if (!memorySettings.value) return memoryFailed.value ? '记忆偏好读取失败' : '正在读取记忆偏好'
  if (!memorySettings.value.suggest_after_run) return '仅读取记忆'
  return context.value.project_id ? '项目记忆已开启' : '个人记忆已开启'
})
const historyHint = computed(() => {
  if (!context.value.project_id) return '关联项目后可用。'
  if (!memoryOn.value) return '开启长期记忆后可用。'
  if (memorySettings.value?.recall_history === false) return '在记忆偏好中开启项目历史检索。'
  return '从同一项目的其他会话中查找相关片段。'
})
const taskOptions = computed(() => [
  { value: '', label: '自由对话' },
  ...taskEntries.filter(entry => entry.value !== 'planning' || context.value.project_id),
])
const options = computed(() => [
  { value: '', label: '独立会话', hint: '不使用项目知识库和项目历史' },
  ...projects.value.filter(item => !item.archived || item.id === context.value.project_id)
    .map(item => ({ value: item.id, label: item.name, hint: item.profile.goal.slice(0, 60) })),
])

function positionPanel() {
  if (!expanded.value || !trigger.value) return
  const anchor = trigger.value.getBoundingClientRect()
  const viewport = window.visualViewport
  const top = viewport?.offsetTop || 0
  const left = viewport?.offsetLeft || 0
  const width = viewport?.width || window.innerWidth
  const height = viewport?.height || window.innerHeight
  const gutter = 12
  const gap = 6
  const above = anchor.top - top - gap - gutter
  const below = top + height - anchor.bottom - gap - gutter
  // Keep the same edge anchored while options or a validation message change.
  const upwards = below < 232 && above > below
  const panelWidth = Math.min(430, width - 2 * gutter)
  placement.value = {
    width: panelWidth + 'px',
    left: Math.max(left + gutter, Math.min(anchor.right - panelWidth, left + width - panelWidth - gutter)) + 'px',
    maxHeight: Math.max(0, Math.min(height - 2 * gutter, upwards ? above : below)) + 'px',
    top: upwards ? 'auto' : Math.max(top + gutter, anchor.bottom + gap) + 'px',
    bottom: upwards ? window.innerHeight - Math.min(anchor.top - gap, top + height - gutter) + 'px' : 'auto',
  }
}

function close(restoreFocus = false) {
  if (!expanded.value) return
  expanded.value = false
  if (restoreFocus) trigger.value?.focus({ preventScroll: true })
}
function outside(event: Event) {
  if (event.target instanceof Node && !root.value?.contains(event.target)) close()
}
function escape(event: KeyboardEvent) {
  // ChoiceSelect consumes Escape first when its own list is open.
  if (event.key !== 'Escape' || event.defaultPrevented || !expanded.value) return
  event.preventDefault()
  event.stopPropagation()
  close(true)
}
watch(expanded, (visible, _, cleanup) => {
  if (!visible || !panel.value || !trigger.value) return
  panel.value.showPopover?.()
  positionPanel()
  panel.value.focus({ preventScroll: true })
  const observer = new ResizeObserver(positionPanel)
  observer.observe(trigger.value)
  document.addEventListener('pointerdown', outside, true)
  document.addEventListener('focusin', outside)
  document.addEventListener('keydown', escape)
  window.addEventListener('resize', positionPanel)
  window.addEventListener('scroll', positionPanel, true)
  window.visualViewport?.addEventListener('resize', positionPanel)
  window.visualViewport?.addEventListener('scroll', positionPanel)
  cleanup(() => {
    observer.disconnect()
    document.removeEventListener('pointerdown', outside, true)
    document.removeEventListener('focusin', outside)
    document.removeEventListener('keydown', escape)
    window.removeEventListener('resize', positionPanel)
    window.removeEventListener('scroll', positionPanel, true)
    window.visualViewport?.removeEventListener('resize', positionPanel)
    window.visualViewport?.removeEventListener('scroll', positionPanel)
  })
}, { flush: 'post' })
watch([activeSessionId, () => props.resetKey, () => props.empty && taskIntent.value], () => close())
onDeactivated(() => close())

function currentSession() {
  const sessionId = activeSessionId.value
  const version = selectionVersion()
  return { sessionId, isCurrent: () => activeSessionId.value === sessionId && selectionVersion() === version }
}
async function update(values: Partial<SessionContext>) {
  if (blocked.value) return false
  const { sessionId, isCurrent } = currentSession()
  return updateContext(sessionId, values, isCurrent)
}
let checking = false
async function refreshContext() {
  const { sessionId, isCurrent } = currentSession()
  if (!sessionId || checking || blocked.value) return
  const previous = context.value
  checking = true
  try {
    const latest = await projectApi.context(sessionId)
    if (blocked.value || !isCurrent() || context.value !== previous) return
    if (latest.project_id === previous.project_id && latest.use_memory === previous.use_memory
      && latest.recall_history === previous.recall_history) return
    applyContext(latest)
    if (latest.project_id && !selectedProject.value) await refreshProjects()
  } catch { /* Keep the last known context on an offline refresh. */ }
  finally { checking = false }
}
async function selectProject(id: string) {
  if (messages.value.length || (id || null) === context.value.project_id) return
  const saved = await update({ project_id: id || null })
  if (saved) emit('project-change')
}
async function toggleMemory(key: 'use_memory' | 'recall_history', event: Event) {
  const input = event.target as HTMLInputElement
  const saved = await update({ [key]: input.checked })
  if (!saved) input.checked = key === 'use_memory' ? memoryOn.value : canRecall.value && context.value.recall_history
  if (expanded.value && document.activeElement === document.body) input.focus({ preventScroll: true })
}
async function loadProjects() {
  try { await refreshProjects(); projectsFailed.value = false }
  catch { projectsFailed.value = true }
}
async function loadMemory(force: boolean) {
  try { await refreshMemorySettings(force); memoryFailed.value = false }
  catch { memoryFailed.value = !memorySettings.value }
}
async function retry() {
  if (retrying.value) return
  retrying.value = true
  try { await Promise.all([projectsFailed.value && loadProjects(), memoryFailed.value && loadMemory(true)]) }
  finally { retrying.value = false }
}
onMounted(loadProjects)
useSettingsRefresh(async initial => {
  if (!initial) void refreshContext()
  await loadMemory(!initial)
})
</script>

<template>
  <details ref="root" class="project-context-bar" :class="{ empty }" :open="expanded">
    <summary ref="trigger" :aria-expanded="expanded" aria-haspopup="dialog"
      :aria-controls="expanded ? panelId : undefined" @click.prevent="expanded = !expanded">
      <Icon class="context-emblem" name="layers" :size="16" />
      <span class="context-name">{{ selectedProject?.name || (context.project_id ? '项目会话' : '独立会话') }}</span>
      <small>{{ memoryLabel }}</small>
      <span class="context-edit">会话设置</span>
      <Icon class="context-chevron" name="chevron-down" :size="14" />
    </summary>
    <div v-if="expanded" :id="panelId" ref="panel" class="context-options" popover="manual"
      :style="placement" role="dialog" aria-label="会话上下文" tabindex="-1" :aria-busy="contextBusy">
      <div v-if="!empty" class="context-field">
        <label :for="panelId + '-task'">任务目标</label>
        <ChoiceSelect :id="panelId + '-task'" :model-value="taskIntent || ''"
          :options="taskOptions" label="任务目标" :disabled="blocked"
          @update:model-value="chooseTask(($event || null) as TaskIntent | null)" />
      </div>
      <div class="context-field" :class="{ locked: messages.length }">
        <label :for="projectSelectId">所属项目<span v-if="taskIntent === 'planning' && !context.project_id" class="required-option">必选</span></label>
        <ChoiceSelect :id="projectSelectId" :model-value="context.project_id || ''" :options="options"
          :title="messages.length ? '已有消息，不能更换项目' : undefined" label="所属项目"
          :disabled="blocked || !!messages.length" @update:model-value="selectProject" />
        <div v-if="$slots['project-actions']" class="context-actions project-actions"><slot name="project-actions" /></div>
      </div>
      <div class="context-memory-options">
        <label class="context-check" :class="{ 'is-disabled': globallyOff }" :title="memoryHint">
          <input :checked="memoryOn" :disabled="blocked || globallyOff" type="checkbox"
            aria-label="使用记忆和决策" :aria-description="memoryHint" @change="toggleMemory('use_memory', $event)" />
          <span>使用记忆和决策</span>
        </label>
        <label class="context-check" :class="{ 'is-disabled': !canRecall }" :title="historyHint">
          <input :checked="canRecall && context.recall_history" :disabled="blocked || !canRecall" type="checkbox"
            aria-label="查找相关项目对话" :aria-description="historyHint" @change="toggleMemory('recall_history', $event)" />
          <span>查找相关项目对话</span>
        </label>
      </div>
      <div v-if="!empty || globallyOff || taskIntent === 'decision' || taskIntent === 'quick'" class="context-actions memory-actions">
        <button type="button" @click="openMemoryBoard(context.project_id || 'personal')">{{ context.project_id ? '管理项目记忆' : '管理个人记忆' }}</button>
        <button type="button" @click="openSettings('memory')">记忆偏好</button>
      </div>
      <slot name="project-details" />
      <p v-if="projectsFailed || memoryFailed" class="form-error" role="alert">
        {{ projectsFailed ? (memoryFailed ? '项目和记忆偏好读取失败' : '项目列表加载失败') : '记忆偏好读取失败' }}
        <button class="context-retry" type="button" :disabled="retrying" @click="retry">重试</button>
      </p>
      <p v-else-if="contextError" class="form-error" role="alert">{{ contextError }}</p>
      <p v-else-if="!empty" class="context-note">{{ selectedProject?.allow_web_search === false ? '项目禁止联网。' : '' }}从下一轮起生效。</p>
    </div>
  </details>
</template>

<style scoped>
.project-context-bar {
  width: min(calc(100% - 2 * var(--chat-inset, 32px)), var(--chat-max-width, 960px));
  flex: none;
  margin: 0 auto 10px;
  font-size: var(--font-size-ui);
}
.project-context-bar.empty { width: 100%; margin: 0 auto 12px; }
summary {
  display: flex;
  align-items: center;
  gap: 9px;
  min-height: 40px;
  padding: 8px 12px;
  border: 1px solid var(--border-color-light);
  border-radius: 10px;
  background: var(--gray-50);
  color: var(--text-secondary);
  list-style: none;
  cursor: pointer;
}
summary::marker { content: ''; }
summary::-webkit-details-marker { display: none; }
summary:hover, summary[aria-expanded=true] { border-color: var(--border-color-medium); }
.context-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.context-emblem, .context-chevron, .context-edit, summary small { flex-shrink: 0; color: var(--text-tertiary); }
summary small, .context-edit { font-size: var(--font-size-meta); white-space: nowrap; }
summary small { border-left: 1px solid var(--border-color-medium); padding-left: 10px; }
.context-edit { margin-left: auto; }
.context-chevron { transition: transform 140ms; }
summary[aria-expanded=true] .context-chevron { transform: rotate(180deg); }
.context-options {
  position: fixed;
  inset: auto;
  z-index: 85;
  margin: 0;
  padding: 16px;
  max-width: calc(100vw - 24px);
  overflow: auto;
  overscroll-behavior: contain;
  border: 1px solid var(--border-color);
  border-radius: 14px;
  background: var(--gray-50);
  color: var(--text-primary);
  box-shadow: 0 12px 36px var(--alpha-0000001a), 0 2px 6px var(--alpha-00000008);
  font-size: var(--font-size-ui);
}
.context-options:focus { outline: none; }
.context-field { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.context-field + .context-field { margin-top: 8px; }
.context-field > label { flex: none; color: var(--text-secondary); }
.required-option { margin-left: 5px; color: var(--text-tertiary); font-size: var(--font-size-caption); }
.context-field > .choice-select { flex: 1 1 130px; min-width: 0; }
.locked :deep(.choice-trigger:disabled) { border-color: transparent; background: none; opacity: 1; color: var(--text-tertiary); }
.locked :deep(.choice-trigger > svg) { display: none; }
.context-memory-options {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 20px;
  margin-top: 12px;
  padding-top: 9px;
  border-top: 1px solid var(--border-color);
}
.context-check { display: inline-flex; align-items: center; gap: 8px; color: var(--text-secondary); cursor: pointer; min-height: 32px; }
.context-check input { flex: none; width: 15px; height: 15px; accent-color: var(--gray-900); }
.context-check.is-disabled { cursor: default; color: var(--text-tertiary); }
.context-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 16px; }
.context-actions:empty { display: none; }
.memory-actions { margin-top: 4px; }
.memory-actions button { min-height: 30px; font-size: var(--font-size-meta); color: var(--text-secondary); background: none; border: 0; }
.memory-actions button:hover { text-decoration: underline; text-underline-offset: 3px; }
.context-note, .form-error { margin: 8px 0 0; padding: 0; font-size: var(--font-size-meta); line-height: 1.6; overflow-wrap: anywhere; }
.context-note { color: var(--text-tertiary); }
.form-error { color: var(--color-danger); }
.context-retry { background: transparent; border: 0; font: inherit; color: inherit; text-decoration: underline; }
@media(max-width:520px) {
  summary { min-height: 44px; padding-inline: 10px; gap: 7px; }
  summary small { padding-left: 8px; font-size: var(--font-size-caption); }
  .context-edit { display: none; }
  .context-chevron { margin-left: auto; }
  .context-options { padding: 12px 14px; }
  .project-actions { flex-basis: 100%; }
  .context-memory-options { display: grid; gap: 0; }
  .context-check, .memory-actions button { min-height: 40px; }
}
@media(prefers-reduced-motion:reduce) { .context-chevron { transition: none; } }
</style>
