<script setup lang="ts">
import type { Message } from '@/types'
import MessageActions from '@/components/chat/MessageActions.vue'
import { computed, nextTick, ref, watch } from 'vue'
import { useDiscussion } from '@/composables/useDiscussion'
import { useAttachments } from '@/composables/useAttachments'
import { useKnowledgeScope } from '@/composables/useKnowledgeScope'
import { useProjects } from '@/composables/useProjects'
import { useResearch } from '@/composables/useResearch'
import { taskEntries, useTaskIntent } from '@/composables/useTaskIntent'
import { apiUrl } from '@/api'
import Icon from '@/components/ui/Icon.vue'
import AttachmentPreview from '@/components/chat/AttachmentPreview.vue'
import type { ChatAttachment } from '@/types/attachments'
const preview = ref<ChatAttachment>()
const props = defineProps<{ message: Message; editable?: boolean }>()
const { editAndResend, isStreaming, isPreparingMessage, isSwitchingSession, chatMode, selectedSingleModelId,
  discussionModels, discussionJudge, models, knowledgeItems } = useDiscussion()
const { runByRound, webSearch } = useResearch()
const { selected: selectedBases } = useKnowledgeScope()
const { context, contextBusy, selectedProject, memorySettings } = useProjects()
const { taskIntent, taskBusy } = useTaskIntent()
const { items: draftFiles } = useAttachments()
const editing = ref(false)
const draft = ref('')
const textarea = ref<HTMLTextAreaElement>()
const editor = ref<HTMLFormElement>()
const editButton = ref<HTMLButtonElement>()
const busy = computed(() => isStreaming.value || isPreparingMessage.value || isSwitchingSession.value || contextBusy.value || taskBusy.value)
const confirmed = ref(false)
function sameIds(left: string[], right: string[]) {
  return left.length === right.length && left.every(id => right.includes(id))
}

// Resend reuses the original run options, including an omitted knowledge
// selection, which is resolved against the project at acceptance time.
const scope = computed(() => {
  if (!editing.value) return
  const run = runByRound.value.get(props.message.round)
  if (!run) return
  const { options, context_snapshot: snapshot } = run
  const config = options.configuration
  const ids = options.model_ids ?? config?.models?.map(model => model.id) ?? []
  if (!ids.length) return
  const chief = options.chief_judge_id || config?.chief_id
  const participants = ids.map(id => {
    const name = models.value.find(model => model.id === id)?.name
      || config?.models?.find(model => model.id === id)?.name || '原模型（当前不可用）'
    return run.mode === 'discussion' && id === chief ? name + '（汇总）' : name
  })
  const currentIds = chatMode.value === 'single' ? [selectedSingleModelId.value || ''] : discussionModels.value.map(model => model.id)
  const inherited = !!context.value.project_id && options.knowledge_base_ids == null
  if (inherited && !selectedProject.value) return
  const bases = options.knowledge_base_ids ?? selectedProject.value?.knowledge_base_ids ?? []
  const names = bases.map(id => knowledgeItems.value.find(item => item.id === id)?.name || '未找到的知识库')
  const memory = context.value.use_memory && memorySettings.value?.enabled
  const differences: string[] = []
  if (!sameIds(ids, currentIds) || (run.mode === 'discussion') !== (currentIds.length > 1)) differences.push('参与模型')
  else if (run.mode === 'discussion' && chief && chief !== discussionJudge.value?.id) differences.push('汇总模型')
  if (!!options.web_search !== webSearch.value) differences.push('联网搜索')
  if (!sameIds(bases, selectedBases.value.map(item => item.id))) differences.push('知识库')
  if ((options.task_intent ?? null) !== taskIntent.value) differences.push('任务目标')
  const changedProject = inherited && snapshot.knowledge_base_ids && !sameIds(bases, snapshot.knowledge_base_ids)
  const warnings: string[] = []
  if (differences.length) warnings.push(differences.join('、') + '与当前输入框选择不同。')
  if (changedProject) warnings.push('项目关联的知识库已变更。')
  if (memory && snapshot.memory_enabled === false) warnings.push('上次发送时未使用记忆，当前已开启。')
  if (draftFiles.value.length) warnings.push('输入框待发的附件不会加入此次重发。')
  return {
    participants: participants.join('、'),
    task: taskEntries.find(entry => entry.value === options.task_intent)?.label || '自由对话',
    search: options.web_search ? '联网搜索开启' : '联网搜索关闭',
    knowledge: inherited ? '使用项目当前关联的知识库（' + (names.join('、') || '暂无关联') + '）'
      : names.length ? '知识库 · ' + names.join('、') : '不使用知识库',
    files: props.message.metadata?.attachments?.map(file => file.name).join('、'),
    memory: memory === undefined ? '按当前记忆设置执行' : memory ? '当前记忆已开启' : '当前记忆已关闭',
    warning: warnings.join(''),
  }
})
watch([scope, draft], () => { confirmed.value = false }, { flush: 'sync' })
const canResend = computed(() => !busy.value && !!draft.value.trim() && !!scope.value && (!scope.value.warning || confirmed.value))
function resize() {
  if (!textarea.value) return
  textarea.value.style.height = 'auto'
  textarea.value.style.height = Math.min(360, Math.max(96, textarea.value.scrollHeight)) + 'px'
}
async function beginEdit() {
  if (busy.value) return
  draft.value = props.message.content
  editing.value = true
  await nextTick()
  resize()
  textarea.value?.focus({ preventScroll: true })
  editor.value?.scrollIntoView({ block: 'center', behavior: 'instant' })
}
async function cancelEdit() {
  if (isPreparingMessage.value) return
  editing.value = false
  await nextTick()
  editButton.value?.focus()
}
async function resend() {
  if (!canResend.value) return
  if (await editAndResend(props.message, draft.value)) editing.value = false
}
function keydown(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); void cancelEdit() }
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); void resend() }
}
watch(() => props.editable, value => { if (!value) editing.value = false })
</script>
<template>
  <div class="user-message message-shell">
    <div v-if="message.metadata?.attachments?.length" class="sent-attachments">
      <button v-for="file in message.metadata.attachments" :key="file.id" class="sent-attachment" :aria-label="`预览 ${file.name}`" @click="preview = file">
        <img v-if="file.kind === 'image'" :src="apiUrl(`/api/attachments/${file.id}/content`)" :alt="file.name" />
        <Icon v-else name="proposal" :size="20" /><span>{{ file.name }}</span>
      </button>
    </div>
    <AttachmentPreview v-if="preview" :attachment="preview" @close="preview = undefined" />
    <form v-if="editing" ref="editor" class="message-editor" aria-label="编辑最后一条消息" @submit.prevent="resend" @keydown="keydown">
      <textarea ref="textarea" v-model="draft" aria-label="编辑消息内容" maxlength="100000" :disabled="isPreparingMessage" @input="resize" />
      <div v-if="scope" class="resend-scope" role="group" aria-label="重新发送范围">
        <p><strong>沿用本轮选择</strong> · {{ scope.task }} · {{ scope.participants }} · {{ scope.search }}</p>
        <p>{{ scope.knowledge }} · {{ scope.files ? '保留附件 ' + scope.files : '无附件' }} · {{ scope.memory }}</p>
        <label v-if="scope.warning" class="resend-warning">
          <input v-model="confirmed" type="checkbox" :disabled="busy" />
          <span><span role="status">{{ scope.warning }}</span>我确认按以上范围重新发送。</span>
        </label>
      </div>
      <p v-else class="resend-scope" role="alert">无法确认本轮的发送范围，请重新打开会话或将问题复制到下方输入框。</p>
      <div class="editor-footer"><span>重新发送将替换本轮回答，可能再次计费</span><div class="editor-actions">
        <button type="button" class="editor-cancel" :disabled="isPreparingMessage" @click="cancelEdit">取消</button>
        <button type="submit" class="editor-send" :disabled="!canResend">{{ isPreparingMessage ? '正在发送…' : '重新发送' }}</button>
      </div></div>
    </form>
    <div v-else class="user-bubble">{{ message.content }}</div>
    <MessageActions v-if="!editing" :content="message.content" :created-at="message.created_at" align="right">
      <button v-if="editable" ref="editButton" class="icon-button" aria-label="编辑消息" :title="busy ? '请先停止或等待回答完成' : '编辑消息'" :disabled="busy" @click="beginEdit"><Icon name="edit" :size="14" /></button>
    </MessageActions>
  </div>
</template>
<style scoped>
.user-message { display: flex; flex-direction: column; align-items: flex-end; padding: 5px 0 16px; }
.user-bubble { max-width: 86%; background: var(--gray-950); color: var(--gray-0); border-radius: 18px 18px 5px 18px; padding: 12px 17px; font-size: var(--font-size-reading); line-height: 1.8; white-space: pre-wrap; overflow-wrap: anywhere; }
.message-editor { width: min(100%, 800px); padding: 14px; border: 1px solid var(--border-color-strong); border-radius: 16px; background: var(--bg-input); box-shadow: var(--shadow-sm); }
.message-editor:focus-within { border-color: var(--text-tertiary); }
.message-editor textarea { appearance: none; display: block; width: 100%; min-height: 96px; max-height: 360px; padding: 0 3px; border: 0; outline: none; resize: none; background: transparent; color: var(--text-primary); font: inherit; font-size: var(--font-size-reading); line-height: 1.8; }
.resend-scope { margin-top: 10px; padding: 10px 12px; border-radius: 9px; background: var(--bg-surface-hover); font-size: var(--font-size-ui); line-height: 1.7; color: var(--text-secondary); overflow-wrap: anywhere; }
.resend-scope strong { color: var(--text-primary); font-weight: 550; }
.resend-warning { display: flex; gap: 8px; align-items: flex-start; margin-top: 6px; padding-top: 8px; border-top: 1px solid var(--border-color); cursor: pointer; color: var(--text-primary); }
.resend-warning input { flex: none; margin-top: 3px; width: 15px; height: 15px; accent-color: var(--gray-900); }
.editor-footer { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; margin-top: 12px; }
.editor-footer > span { color: var(--text-tertiary); font-size: var(--font-size-meta); }
.editor-actions { display: flex; gap: 8px; margin-left: auto; }
.editor-actions button { padding: 7px 14px; border: 1px solid var(--border-color); border-radius: 8px; font-size: var(--font-size-ui); }
.editor-cancel { background: var(--bg-surface); color: var(--text-secondary); }
.editor-actions .editor-send { background: var(--gray-950); color: var(--gray-0); border-color: transparent; }
.editor-actions button:disabled { opacity: .5; cursor: not-allowed; }
.editor-actions button:focus-visible { outline: 2px solid var(--text-tertiary); outline-offset: 3px; }
@media(max-width:767px) { .user-bubble { max-width: 95%; } }
.sent-attachments { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; max-width: 95%; margin-bottom: 9px; }.sent-attachment { display: flex; align-items: center; gap: 10px; padding: 9px; background: var(--bg-surface); border: 1px solid var(--border-color); border-radius: 12px; max-width: 240px; text-align: left; }.sent-attachment img { width: 66px; height: 66px; border-radius: 7px; object-fit: cover; }.sent-attachment span { font-size: var(--font-size-meta); overflow-wrap: anywhere; }
</style>
