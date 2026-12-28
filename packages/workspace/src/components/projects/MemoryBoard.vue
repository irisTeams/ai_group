<script setup lang="ts">
import { computed, onActivated, onDeactivated, reactive, ref, shallowRef, watch } from 'vue'
import { projectApi } from '@/api/projects'
import { ApiError } from '@/api'
import SettingsFormDialog from '@/components/ui/SettingsFormDialog.vue'
import { useConfirmDialog } from '@/composables/useConfirmDialog'
import { useDiscussion } from '@/composables/useDiscussion'
import { useProjects } from '@/composables/useProjects'
import { useResearch } from '@/composables/useResearch'
import { useSettingsRefresh } from '@/composables/useSharedSettings'
import { useUiState } from '@/composables/useUiState'
import type { MemoryInput, MemoryRecord } from '@/types/projects'
import ChoiceSelect from '@/components/ui/ChoiceSelect.vue'
import AnimatedTabs from '@/components/ui/AnimatedTabs.vue'
import RecordVersions from '@/components/projects/RecordVersions.vue'
import Icon from '@/components/ui/Icon.vue'

const props = defineProps<{ scope: string }>()
const { activeSessionId, chatMode, models, selectedSingleModelId, discussionJudge, isStreaming,
  switchSession, setSidebarTab, showToast } = useDiscussion()
const { context, recordDraft, memorySettings, memoryBoardTarget, refreshMemorySettings } = useProjects()
const { openSettings } = useUiState()
const { runs } = useResearch()
const { confirmAction } = useConfirmDialog()
const items = shallowRef<MemoryRecord[]>([])
const used = ref(0)
const limit = ref(12000)
const filter = ref('confirmed')
const search = ref('')
const pageSize = 40
const displayed = ref(pageSize)
const editing = ref(false)
const editingId = ref<string>()
const versions = ref<MemoryRecord>()
const loading = ref(false)
const memoryFailed = ref(false)
const busy = ref(false)
const error = ref('')
const formError = ref('')
const expiration = ref('')
const form = reactive<MemoryInput>({ scope_key: props.scope, topic: '', kind: 'fact', content: '',
  status: 'confirmed', source_message_ids: [], expires_at: null })
const kinds = [
  { value: 'fact', label: '事实' }, { value: 'constraint', label: '限制条件' },
  { value: 'preference', label: '偏好' }, { value: 'progress', label: '进展' }, { value: 'note', label: '备忘' },
]
const statuses = [{ value: 'confirmed', label: '已记录' }, { value: 'candidate', label: '待确认' },
  { value: 'history', label: '已归档 / 驳回' }]
const activeCount = computed(() => items.value.filter(item => item.status === 'confirmed' && !item.expired).length)
const visible = computed(() => {
  const query = search.value.trim().toLowerCase()
  return items.value.filter(item => {
    const inTab = filter.value === 'history' ? ['rejected', 'archived'].includes(item.status) : item.status === filter.value
    return inTab && (!query || (item.topic + ' ' + item.content).toLowerCase().includes(query))
  })
})
const model = computed(() => chatMode.value === 'discussion' ? discussionJudge.value :
  models.value.find(item => item.enabled && item.id === selectedSingleModelId.value))
const extractionHint = computed(() => {
  if (!memorySettings.value) return memoryFailed.value ? '记忆偏好读取失败' : '正在读取记忆偏好…'
  if (!memorySettings.value.enabled) return '长期记忆已关闭'
  if (!activeSessionId.value || (context.value.project_id || 'personal') !== props.scope) {
    return props.scope === 'personal' ? '打开独立会话后可提取' : '打开本项目会话后可提取'
  }
  if (!context.value.use_memory) return '当前会话已关闭长期记忆。'
  if (isStreaming.value) return '本轮回答结束后可以补充。'
  if (!model.value) return '请先选择可用的聊天模型。'
  return ''
})
let version = 0
let active = true
async function load() {
  const request = ++version
  loading.value = true
  error.value = ''
  try {
    const result = await projectApi.memories(props.scope)
    if (request !== version) return
    const order = new Map(items.value.map((item, index) => [item.id, index]))
    items.value = result.items.sort((a, b) => (order.get(a.id) ?? -1) - (order.get(b.id) ?? -1))
    used.value = result.core_char_used ?? result.items.reduce((total, item) =>
      total + (item.status === 'confirmed' && !item.expired ? item.topic.length + item.content.length : 0), 0)
    limit.value = result.core_char_limit
  } catch (reason) {
    if (request !== version) return
    if (reason instanceof ApiError && [401, 403, 404].includes(reason.status)) {
      items.value = []
      used.value = 0
      editing.value = false
      versions.value = undefined
    }
    error.value = reason instanceof Error ? reason.message : '记忆加载失败'
  } finally {
    if (request === version) loading.value = false
  }
}
function edit(item?: MemoryRecord) {
  editing.value = true
  editingId.value = item?.id
  formError.value = ''
  Object.assign(form, { scope_key: props.scope, topic: item?.topic || '', kind: item?.kind || 'fact',
    content: item?.content || '', status: !item || item.status === 'confirmed' ? 'confirmed' : 'candidate',
    source_message_ids: item?.sources.map(source => source.message_id) || [], expires_at: item?.expires_at || null,
    expected_version: item?.version })
  const date = item?.expires_at ? new Date(item.expires_at) : null
  expiration.value = date ? new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16) : ''
}
function applyRecord(item: MemoryRecord) {
  if (item.scope_key !== props.scope) return
  const index = items.value.findIndex(record => record.id === item.id)
  if (index < 0) items.value = [item, ...items.value]
  else items.value = items.value.map(record => record.id === item.id ? item : record)
}
async function action(task: () => Promise<string>, nextFilter?: string) {
  if (busy.value) return
  const scope = props.scope
  busy.value = true
  formError.value = ''
  try {
    const message = await task()
    if (scope !== props.scope) return
    showToast(message, 'success')
    if (nextFilter) {
      editing.value = false
      filter.value = nextFilter
      search.value = ''
    }
    void load()
  } catch (reason) {
    if (scope !== props.scope) return
    const message = reason instanceof Error ? reason.message : '操作未完成'
    if (editing.value) formError.value = message
    else showToast(message, 'error')
  } finally {
    busy.value = false
  }
}
async function save() {
  form.expires_at = expiration.value ? new Date(expiration.value).toISOString() : null
  await action(async () => {
    const item = await projectApi.saveMemory(form, editingId.value)
    applyRecord(item)
    if (item.status === 'candidate') return '已保存，确认后生效'
    return item.expired ? '已保存，这条记忆已过期' : '记忆已保存'
  }, form.status)
}
async function confirm(item: MemoryRecord) {
  await action(async () => {
    const saved = await projectApi.confirm(item)
    if (item.conflict) items.value = items.value.filter(record => record.id !== item.conflict?.id)
    applyRecord(saved)
    return '记忆已确认'
  }, 'confirmed')
}
async function reject(item: MemoryRecord) {
  await action(async () => {
    applyRecord(await projectApi.reject(item))
    return '已驳回'
  })
}
async function archive(item: MemoryRecord) {
  await action(async () => {
    applyRecord(await projectApi.archive(item))
    return '记忆已归档'
  })
}
async function forget(item: MemoryRecord) {
  await confirmAction({
    title: '遗忘这条记忆？',
    description: '将永久删除「' + item.topic + '」及其版本，保留原始对话和历史快照。',
    confirmLabel: '遗忘记忆',
    action: async () => {
      await projectApi.forget(item)
      if (item.scope_key !== props.scope) return
      items.value = items.value.filter(record => record.id !== item.id)
      showToast('记忆已遗忘', 'success')
      void load()
    },
  })
}
async function extract() {
  const sessionId = activeSessionId.value
  const modelId = model.value?.id
  if (extractionHint.value || !sessionId || !modelId) return
  await action(async () => {
    const result = await projectApi.extract(sessionId, modelId)
    return result.items.length ? '已记录 ' + result.items.length + ' 条记忆。' : '没有需要新增或更新的记忆。'
  }, 'confirmed')
}
async function openSource(id: string) {
  await switchSession(id)
  if (activeSessionId.value === id) setSidebarTab('sessions')
}
async function restored() {
  filter.value = 'candidate'
  search.value = ''
  showToast('已恢复，确认后生效', 'success')
  await load()
}
watch([filter, search], () => { displayed.value = pageSize })
watch(memoryBoardTarget, target => {
  if (target !== props.scope || editing.value) return
  filter.value = 'confirmed'
  search.value = ''
}, { flush: 'sync' })
watch(() => props.scope, () => {
  // Never display records or an open revision dialog from the previous space.
  editing.value = false
  versions.value = undefined
  filter.value = 'confirmed'
  formError.value = ''
  search.value = ''
  displayed.value = pageSize
  items.value = []
  used.value = 0
  void load()
}, { immediate: true })
async function loadPreferences(initial = false) {
  try { await refreshMemorySettings(!initial); memoryFailed.value = false }
  catch { memoryFailed.value = !memorySettings.value }
}
useSettingsRefresh(loadPreferences)
watch(recordDraft, draft => {
  if (draft?.kind !== 'memory') return
  edit()
  form.status = 'candidate'
  form.content = draft.message.content
  form.source_message_ids = [draft.message.id]
  recordDraft.value = null
}, { immediate: true })
onActivated(() => {
  active = true
  if (!loading.value && !busy.value) void load()
})
onDeactivated(() => { active = false })
watch(() => runs.value.at(-1)?.stats.memory_saved, saved => {
  if (active && Number(saved) > 0 && !editing.value && !busy.value &&
      (context.value.project_id || 'personal') === props.scope) void load()
})
</script>

<template>
  <section class="memory-board">
    <div class="section-bar">
      <div class="memory-intro">
        <h2 :title="scope === 'personal' ? '供独立会话和已允许的项目参考' : '仅用于当前项目'">{{ scope === 'personal' ? '个人记忆' : '项目记忆' }}</h2>
      </div>
      <button class="add-btn" aria-haspopup="dialog" :disabled="busy && !editing" @click="edit()"><Icon name="plus" :size="14" />添加记忆</button>
    </div>
    <div class="memory-meter">
      <span>{{ activeCount }} 条有效记忆</span>
      <progress :value="used" :max="limit" aria-label="记忆容量" :title="used.toLocaleString() + ' / ' + limit.toLocaleString() + ' 字符'" />
      <span class="meter-value">{{ used.toLocaleString() }} / {{ limit.toLocaleString() }} 字符</span>
      <button type="button" @click="openSettings('memory')">
        {{ memorySettings?.enabled === false ? '记忆已关闭' : memorySettings?.suggest_after_run === false ? '自动记录已关闭' : '记忆偏好' }}
        <Icon name="arrow-up-right" :size="13" />
      </button>
    </div>
    <p v-if="used >= limit * .9" class="capacity-note">容量即将用完，可归档旧记忆以释放空间。</p>
    <div class="memory-toolbar">
      <AnimatedTabs v-model="filter" label="记忆状态" panel-id="memory-records" variant="segment" :options="statuses" />
      <label class="memory-search">
        <Icon name="search" :size="15" />
        <input v-model="search" type="search" aria-label="搜索记忆" placeholder="搜索主题或内容" />
      </label>
    </div>
    <div id="memory-records" role="tabpanel" :aria-labelledby="'memory-records-tab-' + filter">
      <SettingsFormDialog v-if="editing" :title="editingId ? '编辑记忆' : '添加记忆'" :busy="busy" @close="editing = false">
        <form @submit.prevent="save">
          <fieldset :disabled="busy">
            <div class="form-grid">
              <label class="form-group">
                <span class="form-label">主题</span>
                <input v-model="form.topic" class="form-input" maxlength="100" required
                  :placeholder="scope === 'personal' ? '例如称呼、回答偏好' : '例如学习预算'" />
              </label>
              <div class="form-group">
                <span class="form-label">类型</span>
                <ChoiceSelect v-model="form.kind" :options="kinds" label="记忆类型" />
              </div>
              <label class="form-group full-width">
                <span class="form-label">内容</span>
                <textarea v-model="form.content" aria-label="记忆内容" class="form-textarea" rows="4" maxlength="1500" required />
                <small class="form-hint" :class="{ danger: form.content.length > 1500 }">{{ form.content.length }}/1500</small>
              </label>
              <label class="form-group">
                <span class="form-label">有效期（可选）</span>
                <input v-model="expiration" class="form-input" type="datetime-local" />
              </label>
              <div class="form-group">
                <span class="form-label">保存为</span>
                <ChoiceSelect v-model="form.status" :options="[{ value: 'confirmed', label: '立即记录' }, { value: 'candidate', label: '待确认' }]" label="记录状态" />
              </div>
            </div>
          </fieldset>
          <p v-if="formError" class="form-error" role="alert">{{ formError }}</p>
          <div class="form-actions">
            <button type="button" class="cancel-btn" :disabled="busy" @click="editing = false">取消</button>
            <button class="submit-btn" :disabled="busy || !form.topic.trim() || !form.content.trim() || form.content.length > 1500">
              {{ busy ? '保存中…' : '保存记忆' }}
            </button>
          </div>
        </form>
      </SettingsFormDialog>
      <p v-if="error" class="form-error" role="alert">
        {{ error }} <button v-if="!editing" class="cancel-btn" @click="load">重试</button>
      </p>
      <p v-if="loading && !items.length" class="empty-hint" role="status">正在读取记忆…</p>
      <div v-else class="memory-list" :aria-busy="loading">
        <article v-for="item in visible.slice(0, displayed)" :key="item.id" class="memory-item">
          <header>
            <h3>{{ item.topic }}</h3>
            <span>
              {{ kinds.find(kind => kind.value === item.kind)?.label }} · {{ item.origin === 'automatic' ? '自动记录' : '手动记录' }}
              {{ item.expired ? ' · 已过期' : item.expires_at ? ' · 有效至 ' + new Date(item.expires_at).toLocaleDateString('zh-CN') : '' }}
              {{ item.status === 'archived' ? ' · 已归档' : item.status === 'rejected' ? ' · 已驳回' : '' }}
            </span>
          </header>
          <p class="memory-content">{{ item.content }}</p>
          <div v-if="item.conflict" class="memory-conflict">
            <strong>已有同主题记忆 · v{{ item.conflict.version }}</strong>
            <p>{{ item.conflict.content }}</p>
            <small>确认后会归档旧记忆，改用上方内容。</small>
          </div>
          <footer>
            <div class="record-sources">
              <button v-for="source in item.sources" :key="source.message_id" @click="openSource(source.session_id)">
                查看来源 · 第 {{ source.round }} 轮 <Icon name="arrow-up-right" :size="12" />
              </button>
            </div>
            <div class="record-actions">
              <button v-if="item.status === 'candidate'" :disabled="busy || item.expired" @click="confirm(item)">
                {{ item.conflict ? '确认替换' : '确认' }}
              </button>
              <button v-if="item.status === 'candidate'" :disabled="busy && !editing" @click="reject(item)">驳回</button>
              <button aria-haspopup="dialog" :disabled="busy && !editing" @click="edit(item)">编辑</button>
              <button aria-haspopup="dialog" :disabled="busy && !editing" :title="'当前版本 v' + item.version" @click="versions = item">版本</button>
              <button v-if="item.status === 'confirmed'" :disabled="busy && !editing" @click="archive(item)">归档</button>
              <button :disabled="busy && !editing" @click="forget(item)">遗忘</button>
            </div>
          </footer>
        </article>
        <button v-if="visible.length > displayed" class="cancel-btn load-more" type="button" @click="displayed += pageSize">
          显示更多 · 剩余 {{ visible.length - displayed }} 条
        </button>
        <p v-if="!visible.length && !error" class="empty-hint">
          {{ search.trim() ? '没有匹配的记忆' : filter === 'confirmed' ? '暂无记忆' : '暂无记录' }}
        </p>
      </div>
      <div class="extract-row">
        <div>
          <strong>从当前会话补充记忆</strong>
          <p>{{ extractionHint || '检查最近 12 条提问，可能额外调用一次「' + model?.name + '」。' }}</p>
        </div>
        <button v-if="memoryFailed && !memorySettings" class="cancel-btn" type="button" @click="loadPreferences()">重新读取偏好</button>
        <button v-else-if="memorySettings?.enabled === false" class="cancel-btn" type="button" @click="openSettings('memory')">记忆偏好</button>
        <button v-else-if="extractionHint && memorySettings && !isStreaming" class="cancel-btn" type="button" @click="setSidebarTab('sessions')">返回会话</button>
        <button v-else class="cancel-btn" :disabled="busy || editing || !!extractionHint" @click="extract">提取并记录</button>
      </div>
    </div>
    <RecordVersions v-if="versions" kind="memory" :id="versions.id" :version="versions.version"
      @close="versions = undefined" @restored="restored" />
  </section>
</template>

<style scoped>
h2 { font-size: var(--font-size-section); font-weight: 550; }
fieldset { border: 0; padding: 0; min-width: 0; }
.memory-meter, .memory-toolbar, header, footer, .extract-row, .record-sources, .record-actions {
  display: flex; gap: 12px; align-items: center; flex-wrap: wrap;
}
.memory-meter, .capacity-note, .memory-search { color: var(--text-tertiary); font-size: var(--font-size-meta); }
.memory-meter { gap: 10px; }
.memory-meter progress { width: 84px; height: 5px; accent-color: var(--gray-700); }
.memory-meter button, .record-actions button, .record-sources button {
  border: 0; background: none; font-size: var(--font-size-ui); color: var(--text-secondary); padding: 4px 0;
}
.memory-meter button { margin-left: auto; font-size: var(--font-size-meta); }
.memory-meter button:hover, .record-actions button:hover, .record-sources button:hover { text-decoration: underline; }
.capacity-note { margin-top: 12px; line-height: 1.8; }
.memory-toolbar, header, footer, .extract-row { justify-content: space-between; }
.memory-toolbar { margin: 20px 0 12px; }
.memory-toolbar :deep(.tabs-scroll) { margin: 0; }
.memory-search { display: flex; align-items: center; gap: 8px; padding: 0 12px; min-height: 38px;
  border: 1px solid var(--border-color-input); border-radius: 8px; }
.memory-search input { min-width: 0; width: 150px; border: 0; background: none; outline: none; font-size: var(--font-size-ui); }
.memory-search:focus-within { border-color: var(--gray-500); }
.load-more { margin-top: 18px; }
.memory-item { padding: 20px 0; border-bottom: 1px solid var(--border-color-light); }
h3 { font-size: var(--font-size-body); font-weight: 550; overflow-wrap: anywhere; }
header span, .record-sources, .record-sources button { color: var(--text-tertiary); font-size: var(--font-size-meta); }
.memory-content, .memory-conflict p { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.85; font-size: var(--font-size-body); margin: 12px 0; }
.memory-conflict { border: 1px solid var(--tint-e3d9c8); border-radius: 7px; padding: 14px; margin-bottom: 16px; background: var(--gray-50); }
.memory-conflict strong { font-size: var(--font-size-ui); font-weight: 550; }
.memory-conflict small { font-size: var(--font-size-meta); color: var(--text-secondary); }
.extract-row { border-top: 1px solid var(--border-color); padding-top: 22px; margin-top: 24px; }
.extract-row > div { flex: 1 1 220px; }
.extract-row strong { font-size: var(--font-size-ui); font-weight: 550; }
.extract-row p { color: var(--text-tertiary); font-size: var(--font-size-meta); margin-top: 7px; line-height: 1.7; overflow-wrap: anywhere; }
.form-grid { gap: 14px 16px; }
.form-input { min-width: 0; }
.record-actions button:disabled { opacity: 1; cursor: default; }
.record-actions button:disabled:hover { text-decoration: none; }
.record-actions button:last-child:hover { color: var(--color-danger); }
.record-actions button:last-child { color: var(--text-tertiary); }
.record-sources:empty { display: none; }
.record-actions { margin-left: auto; }
.memory-board > .section-bar { align-items: center; gap: 10px; margin-bottom: 16px; }
.memory-intro { flex: 1 1 90px; }
@media(max-width: 640px) {
  .memory-search { width: 100%; min-width: 0; min-height: 42px; }
  .memory-toolbar :deep(.tabs-segment) { max-width: 100%; }
  .memory-toolbar :deep(.tabs-segment button) { padding-inline: 6px; }
  .memory-search input { flex: 1; }
  .record-actions button, .record-sources button { min-height: 36px; }
  .memory-meter button { margin-left: 0; }
}
@media(max-width: 390px) {
  .memory-meter progress { width: 42px; }
  .meter-value { display: none; }
  .memory-toolbar { margin-top: 12px; }
  .memory-meter { gap: 8px; }
  .memory-meter button { margin-left: auto; }
  .memory-board > .section-bar { margin-bottom: 8px; }
}
</style>
