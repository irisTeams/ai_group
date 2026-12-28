<script setup lang="ts">
import { nextTick, onActivated, reactive, ref, watch } from 'vue'
import type { DecisionInput, DecisionRecord } from '@/types/projects'
import { projectApi } from '@/api/projects'
import { ApiError } from '@/api'
import { useProjects } from '@/composables/useProjects'
import { useDiscussion } from '@/composables/useDiscussion'
import SettingsFormDialog from '@/components/ui/SettingsFormDialog.vue'
import Icon from '@/components/ui/Icon.vue'
import ChoiceSelect from '@/components/ui/ChoiceSelect.vue'
import RecordVersions from '@/components/projects/RecordVersions.vue'
const props = defineProps<{ projectId: string }>()
const { recordDraft } = useProjects()
const { switchSession, setSidebarTab, activeSessionId, showToast } = useDiscussion()
const items = ref<DecisionRecord[]>([])
const editing = ref(false)
const editingId = ref<string>()
const versions = ref<DecisionRecord>()
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const formError = ref('')
const details = ref<DecisionRecord>()
const editor = ref<HTMLFormElement>()
const empty = (): DecisionInput => ({ title: '', choice: '', rationale: '', alternatives: '', objections: '', review_condition: '', review_date: '', milestones: [], status: 'active', source_message_ids: [] })
const form = reactive<DecisionInput>(empty())
const milestoneStates = [{ value: 'todo', label: '未开始' }, { value: 'doing', label: '进行中' }, { value: 'done', label: '已完成' }, { value: 'dropped', label: '已取消' }]
const states = [{ value: 'active', label: '正在执行' }, { value: 'revisit', label: '待复盘' }, { value: 'completed', label: '已完成' }, { value: 'archived', label: '已归档' }]
let requestVersion = 0
async function load() {
  const version = ++requestVersion
  loading.value = true
  error.value = ''
  try {
    const result = await projectApi.decisions(props.projectId)
    if (version !== requestVersion) return
    const order = new Map(items.value.map((item, index) => [item.id, index]))
    items.value = result.items.sort((a, b) => (order.get(a.id) ?? -1) - (order.get(b.id) ?? -1))
  } catch (e) {
    if (version !== requestVersion) return
    if (e instanceof ApiError && [401, 403, 404].includes(e.status)) items.value = []
    error.value = e instanceof Error ? e.message : '决策加载失败'
  } finally { if (version === requestVersion) loading.value = false }
}
function edit(item?: DecisionRecord) {
  formError.value = ''
  editing.value = true
  editingId.value = item?.id
  Object.assign(form, empty(), { expected_version: undefined })
  if (item) Object.assign(form, {
    title: item.title, choice: item.choice, rationale: item.rationale, alternatives: item.alternatives,
    objections: item.objections, review_condition: item.review_condition, review_date: item.review_date, status: item.status,
    source_message_ids: item.sources.map(source => source.message_id), expected_version: item.version,
    milestones: item.milestones.map(milestone => ({ ...milestone })),
  })
}
async function addMilestone() {
  form.milestones.push({ id: crypto.randomUUID(), title: '', due_date: '', status: 'todo', progress: '' })
  await nextTick()
  const field = editor.value?.querySelector<HTMLInputElement>('.milestone-editor:last-child input')
  field?.focus({ preventScroll: true })
  field?.scrollIntoView({ block: 'nearest' })
}
async function save() {
  if (busy.value) return
  const projectId = props.projectId
  busy.value = true
  formError.value = ''
  try {
    const saved = await projectApi.saveDecision(projectId, form, editingId.value)
    if (props.projectId !== projectId) return
    const index = items.value.findIndex(item => item.id === saved.id)
    if (index < 0) items.value.unshift(saved)
    else items.value[index] = saved
    editing.value = false
    showToast('决策已保存', 'success')
    void load()
  } catch (e) {
    if (props.projectId === projectId) formError.value = e instanceof Error ? e.message : '保存失败'
  } finally { if (props.projectId === projectId) busy.value = false }
}
async function openSource(id: string) {
  await switchSession(id)
  if (activeSessionId.value === id) setSidebarTab('sessions')
}
watch(() => props.projectId, () => {
  items.value = []
  editing.value = false
  versions.value = undefined
  busy.value = false
  details.value = undefined
  void load()
}, { immediate: true })
watch(recordDraft, draft => {
  if (draft?.kind !== 'decision') return
  edit()
  form.choice = draft.message.content
  form.source_message_ids = [draft.message.id]
  recordDraft.value = null
}, { immediate: true })
onActivated(() => { if (!loading.value && !busy.value) void load() })
</script>
<template>
  <section class="decisions-board">
    <div class="section-bar">
      <h2>决策与计划</h2>
      <button class="add-btn" aria-haspopup="dialog" @click="edit()"><Icon name="plus" :size="14" />记录决策</button>
    </div>
    <SettingsFormDialog v-if="editing" :title="editingId ? '编辑决策' : '记录决策'" width="680px" :busy="busy" @close="editing = false">
      <form ref="editor" @submit.prevent="save">
        <fieldset :disabled="busy">
          <div class="form-grid">
            <label class="form-group">
              <span class="form-label">决策名称</span>
              <input v-model="form.title" class="form-input" required maxlength="160" />
            </label>
            <div class="form-group">
              <span class="form-label">状态</span>
              <ChoiceSelect v-model="form.status" :options="states" label="决策状态" />
            </div>
            <label class="form-group full-width">
              <span class="form-label">最终选择</span>
              <textarea v-model="form.choice" aria-label="最终选择" class="form-textarea" rows="3" required maxlength="2000"
                placeholder="记录你决定采用的方案" />
              <small v-if="form.choice.length > 2000" class="form-error">超出 {{ form.choice.length - 2000 }} 字，请精简后保存。</small>
            </label>
            <label class="form-group full-width">
              <span class="form-label">选择理由</span>
              <textarea v-model="form.rationale" class="form-textarea" rows="2" maxlength="2000" />
            </label>
            <label class="form-group">
              <span class="form-label">其他方案</span>
              <textarea v-model="form.alternatives" class="form-textarea" rows="2" maxlength="1500" />
            </label>
            <label class="form-group">
              <span class="form-label">反对意见与风险</span>
              <textarea v-model="form.objections" class="form-textarea" rows="2" maxlength="1500" />
            </label>
            <label class="form-group">
              <span class="form-label">复盘条件</span>
              <textarea v-model="form.review_condition" class="form-textarea" rows="2" maxlength="1000" placeholder="哪些变化需要重新讨论" />
            </label>
            <label class="form-group">
              <span class="form-label">复盘日期</span>
              <input v-model="form.review_date" type="date" class="form-input" />
            </label>
          </div>
          <div class="milestones-heading">
            <h3>里程碑</h3>
            <button type="button" class="cancel-btn" :disabled="form.milestones.length >= 30" @click="addMilestone">添加里程碑</button>
          </div>
          <div v-for="(item, index) in form.milestones" :key="item.id" class="milestone-editor">
            <input v-model="item.title" class="form-input" :aria-label="`里程碑 ${index + 1} 名称`" required maxlength="160" placeholder="下一步要完成什么" />
            <div class="milestone-row">
              <input v-model="item.due_date" class="form-input" type="date" :aria-label="`里程碑 ${index + 1} 截止日期`" />
              <ChoiceSelect v-model="item.status" :options="milestoneStates" :label="`里程碑 ${index + 1} 状态`" />
              <button type="button" class="cancel-btn" @click="form.milestones.splice(index, 1)">移除</button>
            </div>
            <input v-model="item.progress" class="form-input" :aria-label="`里程碑 ${index + 1} 进展`" maxlength="500" placeholder="进展或结果" />
          </div>
        </fieldset>
        <p v-if="formError" class="form-error" role="alert">{{ formError }}</p>
        <div class="form-actions">
          <button type="button" class="cancel-btn" :disabled="busy" @click="editing = false">取消</button>
          <button class="submit-btn" :disabled="busy || !form.title.trim() || !form.choice.trim() || form.choice.length > 2000">
            {{ busy ? '保存中…' : '保存决策' }}
          </button>
        </div>
      </form>
    </SettingsFormDialog>
    <p v-if="loading && !items.length" class="empty-hint" role="status">正在读取决策…</p>
    <div v-else :aria-busy="loading">
      <article v-for="item in items" :key="item.id" class="decision-item">
        <header><h3>{{ item.title }}</h3><span>{{ states.find(state => state.value === item.status)?.label }}</span></header>
        <p class="decision-choice">{{ item.choice }}</p>
        <p v-if="item.rationale" class="decision-rationale">{{ item.rationale }}</p>
        <ul v-if="item.milestones.length" class="milestones">
          <li v-for="milestone in item.milestones" :key="milestone.id">
            <span class="milestone-state" :class="milestone.status">{{ milestoneStates.find(state => state.value === milestone.status)?.label }}</span>
            <div><strong>{{ milestone.title }}</strong><p v-if="milestone.progress">{{ milestone.progress }}</p></div>
            <time v-if="milestone.due_date">{{ milestone.due_date }}</time>
          </li>
        </ul>
        <p v-if="item.review_condition || item.review_date" class="review-note">复盘 · {{ [item.review_condition, item.review_date].filter(Boolean).join(' · ') }}</p>
        <footer>
          <button v-for="source in item.sources" :key="source.message_id" @click="openSource(source.session_id)">
            来源 · 第 {{ source.round }} 轮 <Icon name="arrow-up-right" :size="12" />
          </button>
          <button v-if="item.alternatives || item.objections" aria-haspopup="dialog" @click="details = item">其他方案与风险</button>
          <span />
          <button aria-haspopup="dialog" @click="edit(item)">编辑决策</button>
          <button aria-haspopup="dialog" @click="versions = item">版本记录</button>
        </footer>
      </article>
      <p v-if="!items.length && !error" class="empty-hint">还没有决策</p>
    </div>
    <p v-if="error" class="form-error" role="alert">{{ error }} <button class="cancel-btn" @click="load">重试</button></p>
    <SettingsFormDialog v-if="details" title="其他方案与风险" @close="details = undefined">
      <div class="detail-copy">
        <h3>{{ details.title }}</h3>
        <template v-if="details.alternatives"><h4>其他方案</h4><p>{{ details.alternatives }}</p></template>
        <template v-if="details.objections"><h4>反对意见与风险</h4><p>{{ details.objections }}</p></template>
      </div>
    </SettingsFormDialog>
    <RecordVersions v-if="versions" kind="decision" :id="versions.id" :version="versions.version" @close="versions = undefined" @restored="load" />
  </section>
</template>
<style scoped>
h2 { font-size: var(--font-size-section); font-weight: 550; margin-bottom: 7px; }
h3 { font-size: var(--font-size-body); font-weight: 550; }
fieldset { border: 0; padding: 0; min-width: 0; }
.decision-item { padding: 18px 0; border-top: 1px solid var(--border-color); }
header, footer { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
header span { margin-left: auto; font-size: var(--font-size-caption); color: var(--text-tertiary); }
footer span { flex: 1; }
footer { margin-top: 18px; }
footer button { border: 0; padding: 3px 0; background: none; font-size: var(--font-size-meta); color: var(--text-secondary); }
.decision-choice { margin: 15px 0; font-size: var(--font-size-reading); line-height: 1.8; white-space: pre-wrap; overflow-wrap: anywhere; }
.decision-rationale { font-size: var(--font-size-ui); line-height: 1.8; color: var(--text-secondary); white-space: pre-wrap; }
.milestones { list-style: none; padding: 0; margin: 20px 0; }
.milestones li { display: flex; align-items: flex-start; gap: 12px; padding: 12px 0; border-top: 1px solid var(--border-color-light); }
.milestones strong { font-size: var(--font-size-ui); font-weight: 500; }
.milestones p { margin-top: 6px; font-size: var(--font-size-meta); color: var(--text-tertiary); }
.milestones time { margin-left: auto; font-size: var(--font-size-caption); color: var(--text-tertiary); white-space: nowrap; }
.milestone-state { border: 1px solid var(--gray-200); border-radius: 4px; padding: 2px 5px; font-size: var(--font-size-caption); color: var(--text-tertiary); white-space: nowrap; }
.milestone-state.done { color: var(--tint-37664d); border-color: var(--tint-c2d6c9); background: var(--gray-100); }
.review-note { margin-top: 16px; color: var(--text-secondary); font-size: var(--font-size-ui); line-height: 1.7; }
.milestones-heading { display: flex; justify-content: space-between; align-items: center; margin-top: 26px; }
.milestone-editor { display: grid; gap: 10px; border-top: 1px solid var(--border-color); padding-top: 18px; margin-top: 18px; }
.milestone-row { display: grid; grid-template-columns: minmax(0,1fr) minmax(0,1fr) auto; gap: 10px; }
.form-grid { gap: 14px 16px; }
.form-grid input, .milestone-row input { min-width: 0; }
.section-bar { align-items: center; gap: 10px; margin-bottom: 12px; }
.section-bar h2 { margin: 0; }
.decision-item, .detail-copy { overflow-wrap: anywhere; }
.detail-copy h4 { margin-top: 16px; font-size: var(--font-size-ui); font-weight: 500; color: var(--text-tertiary); }
.detail-copy p { margin-top: 6px; white-space: pre-wrap; font-size: var(--font-size-body); line-height: 1.8; }
footer button:hover { text-decoration: underline; text-underline-offset: 3px; }
@media(max-width:600px) { .milestone-row { grid-template-columns: 1fr; }
.milestones li { flex-wrap: wrap; } }
</style>
