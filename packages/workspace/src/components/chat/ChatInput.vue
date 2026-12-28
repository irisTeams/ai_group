<script setup lang="ts">
import { computed, onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { useAttachments } from '@/composables/useAttachments'
import type { ChatAttachment } from '@/types/attachments'
import { hasFiles, transferFiles } from '@/utils/attachmentFiles'
import AttachmentTray from '@/components/chat/AttachmentTray.vue'
import AttachmentPreview from '@/components/chat/AttachmentPreview.vue'
import { useDiscussion } from '@/composables/useDiscussion'
import { useModels } from '@/composables/useModels'
import { getLogoThumbnailForModel } from '@/utils/modelIcons'
import ModelPicker from '@/components/models/ModelPicker.vue'
import KnowledgePicker from '@/components/chat/KnowledgePicker.vue'
import ChatModePicker from '@/components/chat/ChatModePicker.vue'
import Icon from '@/components/ui/Icon.vue'
import { useResearch } from '@/composables/useResearch'
import { useProjects } from '@/composables/useProjects'
import { taskEntries, useTaskIntent } from '@/composables/useTaskIntent'
const { webSearch } = useResearch()
const { modelLoadError, modelsLoading, providersLoading, retryModelLoad } = useModels()
const { taskIntent, taskBusy } = useTaskIntent()
const { planningBlockReason, contextBusy, selectedProject } = useProjects()
const task = computed(() => taskEntries.find(entry => entry.value === taskIntent.value))
const planningIncomplete = computed(() => taskIntent.value === 'planning' && !!planningBlockReason.value)
defineProps<{ welcome?: boolean }>()
const { inputText, sendMessage, cancelDiscussion, isStreaming, isStopping, chatModels: enabledModels, discussionModels, chatMode,
  selectedSingleModelId, selectedChiefId, selectSingleModel, setSidebarTab, showToast, discussionJudge, providers,
  dataReady, isCreatingSession, isSwitchingSession, isPreparingMessage } = useDiscussion()
const { items: attachments, add: addAttachments, remove: removeAttachment, retry: retryAttachment, ready: attachmentsReady,
  capabilities, capabilityError, loadCapabilities } = useAttachments()
onMounted(() => {
  void loadCapabilities()
  window.addEventListener('dragover', preventFileNavigation)
  window.addEventListener('drop', preventFileNavigation)
  window.addEventListener('dragend', resetDrag)
  window.addEventListener('blur', resetDrag)
})
onUnmounted(() => {
  window.removeEventListener('dragover', preventFileNavigation)
  window.removeEventListener('drop', preventFileNavigation)
  window.removeEventListener('dragend', resetDrag)
  window.removeEventListener('blur', resetDrag)
})
const fileInput = ref<HTMLInputElement>()
const preview = ref<ChatAttachment>()
const dragDepth = ref(0)
const selectedModels = computed(() => chatMode.value === 'single'
  ? enabledModels.value.filter(model => model.id === selectedSingleModelId.value) : discussionModels.value)
const incompatibleModels = computed(() => selectedModels.value.filter(model => !model.accepts_image))
const imageSelectionAllowed = computed(() => selectedModels.value.length > 0 && !incompatibleModels.value.length)
const acceptedExtensions = computed(() => capabilities.value?.groups
  .filter(group => group.id !== 'image' || imageSelectionAllowed.value).flatMap(group => group.extensions).join(','))
const imageCompatibilityError = computed(() => attachments.value.some(item => item.file.type.startsWith('image/') || item.attachment?.kind === 'image') && incompatibleModels.value.length
  ? `${incompatibleModels.value.map(model => model.name).join('、')} 未开启图片输入。请更换模型或移除图片。` : '')
function attachFiles(files: File[]) {
  if (!files.length || configuring.value) return
  void addAttachments(files)
  textarea.value?.focus({ preventScroll: true })
}
function receiveFiles(event: ClipboardEvent | DragEvent, data: DataTransfer | null) {
  if (!data || (!data.files.length && !hasFiles(data))) return
  event.preventDefault()
  const { files, folders } = transferFiles(data)
  if (folders) showToast('请打开文件夹后选择文件', 'info')
  else if (!files.length) showToast('文件无法读取，请重新选择', 'error')
  attachFiles(files)
}
function dragEnter(event: DragEvent) {
  if (!hasFiles(event.dataTransfer)) return
  event.preventDefault()
  if (!configuring.value) dragDepth.value++
}
function dragOver(event: DragEvent) {
  if (!event.dataTransfer || !hasFiles(event.dataTransfer)) return
  event.preventDefault()
  event.dataTransfer.dropEffect = configuring.value ? 'none' : 'copy'
}
function dragLeave() {
  if (dragDepth.value) dragDepth.value--
}
function resetDrag() { dragDepth.value = 0 }
function drop(event: DragEvent) {
  resetDrag()
  receiveFiles(event, event.dataTransfer)
}
function preventFileNavigation(event: DragEvent) {
  if (event.type === 'drop') resetDrag()
  if (hasFiles(event.dataTransfer)) event.preventDefault()
}
function picked(event: Event) {
  const input = event.target as HTMLInputElement
  attachFiles(Array.from(input.files || []))
  input.value = ''
}
const textarea = ref<HTMLTextAreaElement | null>(null)
const sending = computed(() => isPreparingMessage.value)
const preparingSession = computed(() => !dataReady.value || isCreatingSession.value || isSwitchingSession.value)
const configuring = computed(() => preparingSession.value || taskBusy.value || contextBusy.value || sending.value)
const chiefLogo = computed(() => {
  const model = discussionJudge.value
  const provider = providers.value.find(provider => provider.id === model?.provider_id)
  return getLogoThumbnailForModel(model, provider)
})
const chiefDescription = computed(() => discussionJudge.value
  ? `由 ${discussionJudge.value.name} 汇总${discussionJudge.value.id === selectedChiefId.value || discussionJudge.value.is_chief_judge ? '' : '（自动选择）'}`
  : '选择参与讨论的模型')
const solo = computed(() => chatMode.value === 'discussion' && discussionModels.value.length === 1)
const offlineProject = computed(() => selectedProject.value?.allow_web_search === false)
watch(offlineProject, blocked => { if (blocked) webSearch.value = false }, { immediate: true })
watch([enabledModels, chatMode, selectedSingleModelId], ([available, mode, id]) => {
  if (mode === 'single' && !id && available[0]) selectSingleModel(available[0].id)
}, { immediate: true })
const canSend = computed(() => (!!inputText.value.trim() || attachments.value.length > 0) && attachmentsReady.value && !imageCompatibilityError.value && !preparingSession.value && !sending.value && !isStreaming.value && !taskBusy.value && !contextBusy.value && !planningIncomplete.value &&
  selectedModels.value.length > 0)
async function handleSend() {
  if (!canSend.value) return
  try { await sendMessage() } catch { showToast('发送失败，请重试', 'error') }
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault()
    void handleSend()
  }
}
// Older browsers need a height measurement. Native sizing keeps typing and
// opening a thread free of synchronous textarea layout reads.
if (!CSS.supports('field-sizing', 'content')) {
  function resizeDraft() {
    const input = textarea.value
    if (!input?.isConnected) return
    input.style.height = 'auto'
    input.style.height = Math.min(input.scrollHeight, 208) + 'px'
  }
  let sizeObserver: ResizeObserver | undefined
  let resizeFrame = 0
  watch(inputText, resizeDraft, { flush: 'post' })
  onActivated(resizeDraft)
  onMounted(() => {
    if (!textarea.value) return
    resizeDraft()
    let width = 0
    sizeObserver = new ResizeObserver(entries => {
      const next = entries[0]?.contentRect.width || 0
      if (width === next) return
      width = next
      cancelAnimationFrame(resizeFrame)
      resizeFrame = requestAnimationFrame(resizeDraft)
    })
    sizeObserver.observe(textarea.value)
  })
  onUnmounted(() => { sizeObserver?.disconnect(); cancelAnimationFrame(resizeFrame) })
}
</script>
<template>
  <div class="composer-area" :class="{ 'welcome-composer': welcome }">
    <div class="composer" :class="{ dragging: dragDepth > 0 }" @dragenter="dragEnter" @dragover="dragOver"
      @dragleave="dragLeave" @drop="drop" @paste="receiveFiles($event, $event.clipboardData)">
      <input ref="fileInput" type="file" multiple :accept="acceptedExtensions" class="attachment-file-input" tabindex="-1" aria-label="选择附件文件" @change="picked" />
      <div v-if="dragDepth > 0" class="composer-drop-overlay">
        <Icon name="upload" :size="24" /><strong>松开添加附件</strong>
      </div>
      <AttachmentTray v-if="attachments.length" :items="attachments" :disabled="configuring"
        @preview="preview = $event" @retry="retryAttachment" @remove="removeAttachment" />
      <textarea id="message-input" ref="textarea" v-model="inputText" aria-label="消息" :disabled="preparingSession" :placeholder="welcome ? task?.placeholder || '输入你的问题…' : '继续提问…'" rows="2" @keydown="keydown" />
      <div class="composer-toolbar">
        <button class="icon-button attach-button" aria-label="添加附件" title="添加图片或文档，也可拖入或 Ctrl+V 粘贴" :disabled="configuring || !capabilities || attachments.length >= capabilities.max_files" @click="fileInput?.click()"><Icon name="paperclip" :size="18" /></button>
        <ChatModePicker v-model="chatMode" :disabled="isStreaming || configuring" />
        <span class="toolbar-divider" aria-hidden="true" />
        <ModelPicker :disabled="configuring || isStreaming" />
        <KnowledgePicker :disabled="configuring || isStreaming" />
        <button type="button" class="web-search-toggle" :class="{ active: webSearch }" role="switch" aria-label="联网搜索" :aria-checked="webSearch" :disabled="isStreaming || configuring || offlineProject" :title="offlineProject ? '项目禁止联网搜索' : '联网后，各模型独立检索'" @click="webSearch = !webSearch"><Icon name="globe" :size="15" /><span>联网</span><span class="search-switch-track" aria-hidden="true"><i /></span></button>
        <div v-if="chatMode === 'discussion' && !solo" class="chief-model" :title="chiefDescription" :aria-label="chiefDescription">
          <Icon name="star" :size="13" weight="fill" class="chief-star" /><span class="chief-caption">汇总</span>
          <img v-if="chiefLogo" :src="chiefLogo" class="chief-model-logo" alt="" width="16" height="16" />
          <Icon v-else-if="discussionJudge" name="model" :size="15" />
          <span class="chief-name">{{ discussionJudge?.name || '未选择' }}</span>
        </div>
        <button class="send-button" :disabled="isStopping || (!isStreaming && !canSend)" :aria-label="isStopping ? '正在停止' : isStreaming ? '停止生成' : '发送消息'" :title="isStopping ? '正在取消本轮任务与请求' : isStreaming ? '停止生成' : '发送消息'" @click="isStreaming ? cancelDiscussion() : handleSend()">
          <span v-if="isStopping || sending" class="loading-ring" />
          <span v-else-if="isStreaming" class="stop-glyph" />
          <Icon v-else name="arrow-up" :size="19" />
        </button>
      </div>
    </div>
    <p v-if="imageCompatibilityError" class="attachment-limit-error" role="alert">{{ imageCompatibilityError }}</p>
    <p v-if="capabilityError" class="attachment-limit-error" role="alert">{{ capabilityError }} <button class="attachment-reload" @click="loadCapabilities">重新加载</button></p>
    <AttachmentPreview v-if="preview" :attachment="preview" @close="preview = undefined" />
    <div class="composer-caption">
      <span v-if="modelLoadError" class="composer-alert" role="alert">{{ modelLoadError }}
        <button type="button" :disabled="modelsLoading || providersLoading" @click="retryModelLoad">重新加载模型</button>
      </span>
      <span v-else-if="!enabledModels.length" class="composer-alert">{{ selectedProject?.allowed_model_ids.length ? '项目暂无可用模型' : '尚未连接对话模型' }} <button @click="setSidebarTab('models')">前往配置</button></span>
      <span v-else-if="!selectedModels.length" class="composer-alert" role="status">{{ chatMode === 'single' ? '上次使用的模型当前不可用，请重新选择' : '请选择参与讨论的模型' }}</span>
      <span v-else-if="planningIncomplete" class="composer-alert" role="status">{{ planningBlockReason }}</span>
      <span v-else-if="!welcome">{{ task?.label }}</span>
      <span v-else class="keyboard-hint">Enter 发送<span class="keyboard-detail"> · Shift + Enter 换行</span></span>
      <span v-if="solo && !modelLoadError">仅选中 1 个模型，直接回答</span>
    </div>
  </div>
</template>
<style scoped>
.composer-area { container: composer / inline-size; width: 100%; max-width: 808px; padding: 0; margin: 0 auto; flex-shrink: 0; }
.welcome-composer { max-width: var(--welcome-content-width, 800px); }
.composer-area:not(.welcome-composer) { width: calc(100% - 2 * var(--chat-inset)); margin-bottom: max(14px, env(safe-area-inset-bottom)); }
.composer { position: relative; background: var(--chat-composer-bg); border: 1.5px solid var(--chat-field-border); border-radius: 18px; box-shadow: var(--chat-composer-shadow); transition: border-color .18s, box-shadow .18s; }
.composer:hover { border-color: var(--chat-field-hover-border); }
.composer:focus-within { border-color: var(--chat-field-focus-border); box-shadow: 0 0 0 3px var(--chat-field-focus-ring), var(--chat-composer-shadow); }
.composer textarea { width: 100%; display: block; border: 0; background: transparent; resize: none; outline: none; min-height: 86px; max-height: 208px; padding: 18px 18px 10px; font-size: var(--font-size-reading); line-height: 1.8; color: var(--text-primary); border-radius: 18px; }
@supports (field-sizing: content) {
  .composer textarea { field-sizing: content; min-height: max(86px, calc(2lh + 28px)); }
}
.composer textarea::placeholder { color: var(--text-tertiary); opacity: 1; }
.composer-toolbar { display: flex; align-items: center; gap: 5px; min-height: 51px; padding: 0 10px 10px; }
.toolbar-divider { height: 13px; width: 1px; flex-shrink: 0; background: var(--gray-200); margin: 0 2px; }
.web-search-toggle { display: inline-flex; gap: 5px; align-items: center; flex-shrink: 0; padding: 7px 8px; border: 1px solid transparent; border-radius: 7px; background: transparent; color: var(--text-tertiary); font-size: var(--font-size-meta); }
.web-search-toggle.active { color: var(--text-primary); background: var(--gray-100); border-color: var(--gray-200); }
.chief-model { display: inline-flex; align-items: center; gap: 6px; min-width: 0; max-width: 260px; margin-left: 4px; padding: 5px 8px; border: 1px solid var(--gray-100); border-radius: 7px; background: var(--gray-50); color: var(--gray-600); font-size: var(--font-size-meta); }
.chief-caption { flex-shrink: 0; color: var(--gray-500); }
.chief-star { color: var(--tint-e8ad19); }
.chief-model-logo { flex-shrink: 0; object-fit: contain; }
.chief-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--gray-800); }
.send-button { display: grid; place-items: center; margin-left: auto; width: 36px; height: 36px; flex-shrink: 0; border: 0; border-radius: 12px; background: var(--gray-950); color: var(--gray-0); transition: background .18s, transform .18s; }
.send-button:hover { background: var(--gray-900); }
.send-button:active { transform: scale(.94); }
.send-button:disabled { background: var(--gray-100); color: var(--gray-500); opacity: 1; }
.stop-glyph { width: 11px; height: 11px; border-radius: 2px; background: currentColor; }
.composer-caption { display: flex; min-height: 1.6em; justify-content: space-between; gap: 8px; margin-top: 12px; padding: 0 4px; color: var(--gray-500); font-size: var(--font-size-caption); line-height: 1.6; }
.composer-alert { color: var(--text-secondary); }
.composer-alert button { padding: 0; border: 0; background: none; font: inherit; text-decoration: underline; }
@container composer (max-width: 680px) { .composer textarea { font-size: var(--font-size-reading); } .composer-toolbar { flex-wrap: wrap; gap: 2px; row-gap: 5px; padding: 0 8px 8px; } .composer-toolbar > .model-picker { flex: 1; } .chief-model { display: none; } .keyboard-detail { display: none; } .toolbar-divider { margin: 0; } }

.composer.dragging { border-color: var(--text-primary); }
.attachment-file-input { display: none; }
.composer-drop-overlay {
  position: absolute; inset: -1px; z-index: 4; border: 1.5px dashed var(--text-secondary);
  border-radius: 18px; background: color-mix(in srgb, var(--bg-surface) 93%, transparent);
  display: flex; align-items: center; justify-content: center; gap: 10px; pointer-events: none;
}
.composer-drop-overlay strong { font-size: var(--font-size-ui); font-weight: 500; }
.web-search-toggle { gap: 6px; }.web-search-toggle.active { background: transparent; border-color: transparent; }.search-switch-track { width: 26px; height: 16px; border-radius: 10px; background: var(--border-color-strong); padding: 2px; transition: background 160ms; }.search-switch-track i { display: block; width: 12px; height: 12px; border-radius: 50%; background: var(--switch-knob, var(--gray-0)); box-shadow: 0 1px 3px var(--alpha-00000022); transition: transform 160ms; }.active .search-switch-track { background: var(--color-primary); }.active .search-switch-track i { transform: translateX(10px); background: var(--text-on-primary); }
@container composer (max-width: 680px) { .composer-toolbar > .model-picker { flex: 1; min-width: 0; }.web-search-toggle { order: 2; }.send-button { order: 3; } }
@container composer (max-width: 530px) {
  .composer textarea { max-height: min(208px, 24dvh); }
  .composer-toolbar { display: grid; grid-template-columns: 32px minmax(0, 1fr) auto auto; grid-template-areas: 'mode mode docs search' 'attach model model send'; gap: 4px; }
  .chat-mode-picker { grid-area: mode; }.knowledge-trigger { grid-area: docs; justify-self: end; }.model-picker { grid-area: model; }
  .attach-button { grid-area: attach; }.web-search-toggle { grid-area: search; justify-self: end; }.send-button { grid-area: send; justify-self: end; }
  .toolbar-divider { display: none; }
}
@container composer (max-width: 365px) {
  .web-search-toggle, .knowledge-trigger { padding-inline: 5px; }
  .composer-caption > .keyboard-hint { display: none; }
  .composer-caption { justify-content: center; }
  .web-search-toggle > .ui-icon { display: none; }
  .composer-toolbar :deep(.mode-trigger) { padding-inline: 4px; gap: 4px; }
  .composer-toolbar :deep(.mode-trigger > .ui-icon:first-child) { display: none; }
}
.attachment-limit-error { color: var(--color-danger); font-size: var(--font-size-meta); margin: 10px 4px 0; }
.attachment-reload { background: transparent; border: 0; text-decoration: underline; margin-left: 8px; }
</style>
