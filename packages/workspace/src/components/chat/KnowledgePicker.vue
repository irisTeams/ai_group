<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useKnowledgeScope } from '@/composables/useKnowledgeScope'
import { useKnowledge } from '@/composables/useKnowledge'
import { useProjects } from '@/composables/useProjects'
import { useUiState } from '@/composables/useUiState'
import Icon from '@/components/ui/Icon.vue'

const props = defineProps<{ disabled: boolean }>()
const { available, selected, projectId, override } = useKnowledgeScope()
const { knowledgeLoadFailed, knowledgeLoading, refreshKnowledgeBases } = useKnowledge()
const { openProject } = useProjects()
const { setSidebarTab } = useUiState()
const dialog = ref<HTMLDialogElement>()
const draft = ref<string[]>([])
const query = ref('')
const filtered = computed(() => available.value.filter(item =>
  item.name.toLowerCase().includes(query.value.trim().toLowerCase())))
const description = computed(() => selected.value.map(item => item.name).join('、') || '选择参考知识库')

function open() {
  draft.value = selected.value.map(item => item.id)
  query.value = ''
  dialog.value?.showModal()
}
function apply() {
  if (props.disabled) return
  override.value = available.value.filter(item => draft.value.includes(item.id)).map(item => item.id)
  dialog.value?.close()
}
async function retry() {
  await refreshKnowledgeBases()
  if (!knowledgeLoadFailed.value) draft.value = selected.value.map(item => item.id)
}
function manage() {
  dialog.value?.close()
  if (projectId.value) openProject(projectId.value)
  else setSidebarTab('knowledge')
}
watch([() => props.disabled, projectId], () => dialog.value?.close())
</script>

<template>
  <button class="knowledge-trigger" type="button" aria-label="选择参考知识库" aria-haspopup="dialog"
    :disabled="disabled" :class="{ active: selected.length }" :title="description" @click="open">
    <Icon name="book" :size="15" /><span>资料</span><strong v-if="selected.length">{{ selected.length }}</strong>
  </button>
  <Teleport to="body">
    <dialog ref="dialog" class="knowledge-dialog" aria-label="参考知识库" @keydown.stop
      @click.self="dialog?.close()">
      <form @submit.prevent="apply">
        <header>
          <h2>参考知识库</h2>
          <button type="button" class="icon-button" aria-label="取消选择" @click="dialog?.close()"><Icon name="x" :size="16" /></button>
        </header>
        <p v-if="available.length" class="hint">相关原文会发给参与模型，后续提问沿用此选择。</p>
        <input v-if="available.length > 6" v-model="query" class="form-input" type="search" placeholder="搜索知识库" aria-label="搜索知识库" />
        <div v-if="filtered.length" class="collections">
          <label v-for="item in filtered" :key="item.id">
            <input v-model="draft" type="checkbox" :value="item.id" :disabled="draft.length >= 30 && !draft.includes(item.id)" />
            <span>{{ item.name }}</span><small>{{ item.doc_count }} 份文档</small>
          </label>
        </div>
        <p v-else-if="knowledgeLoadFailed && !available.length" class="empty" role="alert">知识库加载失败</p>
        <p v-else class="empty">{{ available.length ? '没有匹配的知识库' : projectId ? '项目未关联可用的知识库' : '暂无可用知识库' }}</p>
        <footer>
          <button class="link" type="button" @click="manage">{{ projectId ? '管理项目' : '管理知识库' }}<Icon name="arrow-up-right" :size="12" /></button>
          <button v-if="available.length" class="link" type="button" :disabled="!draft.length" @click="draft = []">清空</button>
          <button v-if="knowledgeLoadFailed && !available.length" class="submit-btn" type="button" :disabled="knowledgeLoading" @click="retry">重新加载知识库</button>
          <button v-else class="submit-btn" :disabled="disabled" type="submit">{{ draft.length ? '使用 ' + draft.length + ' 个知识库' : '不使用知识库' }}</button>
        </footer>
      </form>
    </dialog>
  </Teleport>
</template>

<style scoped>
.knowledge-trigger { display: inline-flex; flex-shrink: 0; align-items: center; gap: 5px; min-height: 32px; padding: 6px 8px; border: 0; border-radius: 7px; background: none; color: var(--text-secondary); font-size: var(--font-size-meta); }
.knowledge-trigger.active, .knowledge-trigger:hover:not(:disabled) { background: var(--gray-100); color: var(--text-primary); }
.knowledge-trigger strong { font-size: var(--font-size-meta); font-weight: 550; }
.knowledge-dialog { width: min(430px, calc(100vw - 32px)); max-height: calc(100dvh - 40px); margin: auto; padding: 0; border: 1px solid var(--border-color); border-radius: 16px; color: var(--text-primary); background: var(--bg-surface); box-shadow: 0 20px 60px var(--alpha-00000024); }
.knowledge-dialog::backdrop { background: var(--alpha-18181845); }
form { display: flex; flex-direction: column; gap: 14px; min-width: 0; max-height: calc(100dvh - 42px); padding: 20px; }
form > :not(.collections, .empty) { flex-shrink: 0; }
header, footer, label, .link { display: flex; align-items: center; gap: 10px; }
header { justify-content: space-between; }
h2 { font-size: var(--font-size-section); font-weight: 560; }
p, small { color: var(--text-tertiary); font-size: var(--font-size-ui); line-height: 1.75; }
.collections, .empty { overflow-y: auto; min-height: 52px; max-height: min(40dvh, 320px); overscroll-behavior: contain; }
form:has(input[type=search]) :is(.collections, .empty) { height: min(40dvh, 320px); }
label { padding: 12px 8px; font-size: var(--font-size-body); border-radius: 8px; cursor: pointer; }
label:hover, .empty { background: var(--gray-50); }
.empty { padding: 14px; border-radius: 8px; }
label span { overflow-wrap: anywhere; }
small { margin-left: auto; white-space: nowrap; font-size: var(--font-size-meta); }
footer { flex-wrap: wrap; padding-top: 12px; border-top: 1px solid var(--border-color-light); }
.link { gap: 4px; border: 0; background: none; color: var(--text-secondary); font-size: var(--font-size-ui); padding: 6px 0; }
.link:hover:not(:disabled) { color: var(--text-primary); }
.link:first-child { margin-right: auto; }
.submit-btn { min-width: 11em; }
input[type=checkbox] { accent-color: var(--gray-900); width: 15px; height: 15px; flex-shrink: 0; }
@media (max-width: 420px) {
  form { gap: 10px; padding: 16px; }
  footer { gap: 6px; padding-top: 6px; }
  .submit-btn { width: 100%; }
}
@media (max-height: 470px) {
  .knowledge-dialog { max-height: calc(100dvh - 12px); }
  form { max-height: calc(100dvh - 14px); gap: 6px; padding: 10px 14px; }
  .hint { max-height: 3.5em; overflow: auto; font-size: var(--font-size-meta); }
  footer { padding-top: 6px; }
}
</style>
