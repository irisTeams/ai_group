<script setup lang="ts">
import { useConfirmDialog } from '@/composables/useConfirmDialog'
import { computed, nextTick, ref } from 'vue'
import { useDiscussion } from '@/composables/useDiscussion'
import { useKnowledge } from '@/composables/useKnowledge'
import { useUiState } from '@/composables/useUiState'
import { api } from '@/api'
import Icon from '@/components/ui/Icon.vue'
import SettingsFormDialog from '@/components/ui/SettingsFormDialog.vue'
import DocumentManager from '@/components/knowledge/DocumentManager.vue'
const { knowledgeItems, toggleKnowledgeItem, refreshKnowledgeBases, setSidebarTab, showToast } = useDiscussion()
const { knowledgeLoadFailed } = useKnowledge()
const search = ref('')
const selectedId = ref('')
const selected = computed(() => knowledgeItems.value.find(item => item.id === selectedId.value))
const { modelConfigTab } = useUiState()
const adding = ref(false)
const saving = ref(false)
const error = ref('')
const busy = ref(new Set<string>())
const refreshing = ref(false)
const list = ref<HTMLElement>()
let lastButton: HTMLButtonElement | undefined
let scrollTop = 0
const form = ref({ name: '', description: '' })
const filtered = computed(() => knowledgeItems.value.filter(k => `${k.name} ${k.description}`.toLowerCase().includes(search.value.trim().toLowerCase())))
const documents = computed(() => knowledgeItems.value.reduce((count, item) => count + item.doc_count, 0))
async function refresh() {
  if (refreshing.value) return
  refreshing.value = true
  try { await refreshKnowledgeBases() } finally { refreshing.value = false }
}
function showDocuments(id: string, event: Event) {
  scrollTop = list.value?.scrollTop || 0
  lastButton = event.currentTarget as HTMLButtonElement
  selectedId.value = id
}
async function showList() {
  selectedId.value = ''
  await nextTick()
  if (list.value) list.value.scrollTop = scrollTop
  lastButton?.focus({ preventScroll: true })
}
function cancel() { adding.value = false; form.value = { name: '', description: '' }; error.value = '' }
async function create() {
  if (!form.value.name.trim() || saving.value) return
  saving.value = true
  error.value = ''
  try {
    const created = await api.createKnowledgeBase({ name: form.value.name.trim(), description: form.value.description.trim() })
    await refreshKnowledgeBases()
    cancel()
    if (knowledgeItems.value.some(item => item.id === created.id)) {
      selectedId.value = created.id
      showToast('知识库已创建', 'success')
    } else {
      showToast('知识库已创建，请刷新列表查看。', 'info')
    }
  } catch (e) { error.value = e instanceof Error ? e.message : '创建失败，请重试' }
  finally { saving.value = false }
}
async function remove(id: string, name: string) {
  await confirmAction({
    title: '删除知识库？',
    description: `「${name}」及其文档将永久删除。`,
    confirmLabel: '删除知识库',
    action: async () => {
      busy.value.add(id)
      try {
        await api.deleteKnowledgeBase(id)
        knowledgeItems.value = knowledgeItems.value.filter(item => item.id !== id)
        await refreshKnowledgeBases()
        showToast('知识库已删除', 'success')
      } finally { busy.value.delete(id) }
    },
  })
}
async function toggle(id: string) {
  if (busy.value.has(id)) return
  busy.value.add(id)
  try { await toggleKnowledgeItem(id) } finally { busy.value.delete(id) }
}
const { confirmAction } = useConfirmDialog()
</script>
<template>
  <main class="page">
    <div class="page-head">
      <div class="head-row">
        <h1 class="page-title">知识库</h1>
        <button class="add-btn" aria-haspopup="dialog" @click="adding = true"><Icon name="plus" :size="16" />添加知识库</button>
      </div>
    </div>
    <DocumentManager v-if="selected" :key="selected.id" :kb="selected" @back="showList" @changed="refreshKnowledgeBases" />
    <div v-show="!selected" ref="list" class="page-body">
      <div class="knowledge-toolbar">
        <span v-if="knowledgeLoadFailed" role="alert">知识库加载失败</span>
        <span v-else>{{ knowledgeItems.length }} 个知识库 · {{ documents }} 份文档</span>
        <label class="settings-search">
          <Icon name="search" :size="15" /><input v-model="search" type="search" aria-label="搜索知识库" placeholder="搜索知识库" />
        </label>
        <button class="icon-button" title="刷新知识库" aria-label="刷新知识库" :disabled="refreshing" @click="refresh">
          <Icon :name="refreshing ? 'loading' : 'refresh'" :size="16" />
        </button>
      </div>
      <div v-if="filtered.length" class="knowledge-list">
        <article v-for="item in filtered" :key="item.id" class="knowledge-row">
          <div class="knowledge-identity">
            <span class="knowledge-icon"><Icon name="book" :size="20" /></span>
            <div>
              <h2>
                <button class="knowledge-open" :title="'管理文档 · ' + item.name" @click="showDocuments(item.id, $event)">
                  {{ item.name }}<Icon name="chevron-right" :size="14" />
                </button>
              </h2>
              <p v-if="item.description" :title="item.description">{{ item.description }}</p>
            </div>
          </div>
          <div class="knowledge-count" :title="item.chunk_count + ' 个片段 · ' + new Date(item.created_at).toLocaleDateString('zh-CN') + ' 创建'">
            {{ item.doc_count }} 份文档
          </div>
          <div class="knowledge-actions">
            <span class="knowledge-state">{{ item.enabled ? '已启用' : '已停用' }}</span>
            <button class="toggle-switch" :class="{ on: item.enabled }" role="switch" :aria-checked="item.enabled"
              :aria-label="item.name + ' 启用状态'" :disabled="busy.has(item.id)" @click="toggle(item.id)"><span class="toggle-knob" /></button>
            <button class="row-btn danger" title="删除知识库" :aria-label="'删除知识库 ' + item.name"
              :disabled="busy.has(item.id)" @click="remove(item.id, item.name)"><Icon name="trash" :size="16" /></button>
          </div>
        </article>
      </div>
      <div v-else class="knowledge-empty">
        <div class="empty-book"><Icon :name="search ? 'search' : 'book'" :size="28" /></div>
        <button v-if="knowledgeLoadFailed" class="cancel-btn" :disabled="refreshing" @click="refresh">重新加载知识库</button>
        <template v-else-if="search">
          <h2>没有匹配的知识库</h2>
          <button class="cancel-btn" @click="search = ''">清除搜索</button>
        </template>
        <button v-else class="cancel-btn" aria-haspopup="dialog" @click="adding = true"><Icon name="plus" :size="15" />创建第一个知识库</button>
      </div>
      <div class="knowledge-footnote">
        <button @click="modelConfigTab = 'knowledge'; setSidebarTab('models')">设置搜索和排序模型<Icon name="arrow-up-right" :size="13" /></button>
      </div>
    </div>
    <SettingsFormDialog v-if="adding" title="创建知识库" width="480px" :busy="saving" @close="cancel">
      <form @submit.prevent="create">
        <fieldset class="form-grid" :disabled="saving">
          <div class="form-group full-width">
            <label class="form-label" for="knowledge-name">名称</label>
            <input id="knowledge-name" v-model="form.name" class="form-input" placeholder="例如 产品资料" required maxlength="200" />
          </div>
          <div class="form-group full-width">
            <label class="form-label" for="knowledge-description">描述</label>
            <textarea id="knowledge-description" v-model="form.description" class="form-textarea" placeholder="选填" rows="3" />
          </div>
        </fieldset>
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        <div class="form-actions">
          <button class="cancel-btn" type="button" :disabled="saving" @click="cancel">取消</button>
          <button class="submit-btn" type="submit" :disabled="saving || !form.name.trim()">{{ saving ? '创建中…' : '创建知识库' }}</button>
        </div>
      </form>
    </SettingsFormDialog>
  </main>
</template>
<style scoped>
.form-grid { min-width: 0; border: 0; padding: 0; gap: 16px; }
.knowledge-open { display: inline-flex; gap: 8px; align-items: center; border: 0; background: none; color: inherit; font: inherit; text-align: left; padding: 0; max-width: 100%; overflow-wrap: anywhere; }.knowledge-open:hover { text-decoration: underline; text-underline-offset: 3px; }
.knowledge-toolbar { display: flex; justify-content: space-between; align-items: center; margin: 0 0 18px; color: var(--text-tertiary); font-size: var(--font-size-ui); gap: 10px; }
.knowledge-toolbar .settings-search { margin: 0 0 0 auto; width: 250px; }
.knowledge-toolbar .icon-button { flex: none; width: 34px; height: 34px; }
.knowledge-list { border-top: 1px solid var(--border-color); }
.knowledge-row { display: grid; grid-template-columns: minmax(0, 1fr) 100px 150px; gap: 16px; }
.knowledge-row { padding: 16px 0; border-bottom: 1px solid var(--border-color); align-items: center; }
.knowledge-identity { display: flex; align-items: center; gap: 14px; min-width: 0; }
.knowledge-icon { display: grid; place-items: center; width: 40px; height: 43px; background: var(--gray-50); border: 1px solid var(--gray-200); border-radius: 7px; color: var(--gray-700); flex-shrink: 0; }
.knowledge-identity h2 { font-size: var(--font-size-body); font-weight: 550; overflow-wrap: anywhere; }
.knowledge-identity p { font-size: var(--font-size-ui); color: var(--text-tertiary); margin-top: 5px; line-height: 1.7; overflow-wrap: anywhere; }
.knowledge-identity > div { min-width: 0; }
.knowledge-identity p { white-space: nowrap; text-overflow: ellipsis; overflow: hidden; }
.knowledge-count { font-size: var(--font-size-ui); color: var(--text-secondary); }
.knowledge-actions { display: flex; align-items: center; gap: 14px; }
.knowledge-state { font-size: var(--font-size-meta); color: var(--text-tertiary); }
.knowledge-empty { display: flex; align-items: center; flex-direction: column; justify-content: center; min-height: 380px; border: 1px solid var(--gray-200); border-radius: 9px; text-align: center; padding: 35px; }
.empty-book { width: 60px; height: 64px; display: grid; place-items: center; border: 1px solid var(--gray-200); border-radius: 12px; color: var(--gray-700); background: var(--gray-50); margin-bottom: 25px; }
.knowledge-empty h2 { font-size: 1.1875rem; font-weight: 500; letter-spacing: -.5px; }
.knowledge-empty button { display: flex; align-items: center; gap: 7px; margin-top: 18px; }
.knowledge-footnote { display: flex; gap: 9px; color: var(--text-tertiary); font-size: var(--font-size-meta); margin-top: 22px; }
.knowledge-footnote button { display: inline-flex; align-items: center; gap: 3px; background: transparent; border: 0; color: var(--color-accent); margin-left: 6px; font-size: var(--font-size-meta); }
@media(max-width: 1000px) { .knowledge-row { grid-template-columns: minmax(0, 1fr) 100px 140px; gap: 10px; } .knowledge-actions { gap: 8px; } }
@media(max-width: 767px) { .knowledge-toolbar { flex-wrap: wrap; }
  .knowledge-toolbar > span { width: 100%; }
  .knowledge-toolbar .settings-search { min-width: 0; flex: 1; max-width: none; }
  .knowledge-row { grid-template-columns: minmax(0, 1fr) auto; } .knowledge-identity { grid-column: 1 / -1; margin-bottom: 10px; } .knowledge-actions { justify-content: flex-end; } .knowledge-count { padding-left: min(54px, 8vw); font-size: var(--font-size-meta); } .knowledge-empty { min-height: 330px; padding: 28px 20px; } .knowledge-empty h2 { font-size: var(--font-size-section); } .knowledge-footnote { line-height: 1.8; } }
</style>
