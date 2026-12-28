<script setup lang="ts">
import { computed, onActivated, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { api, ApiError } from '@/api'
import { projectApi } from '@/api/projects'
import type { Project, ProjectInput, ProjectProfile, HistoryHit } from '@/types/projects'
import { useProjects } from '@/composables/useProjects'
import { useDiscussion } from '@/composables/useDiscussion'
import { useModels } from '@/composables/useModels'
import { useKnowledge } from '@/composables/useKnowledge'
import ChoiceSelect from '@/components/ui/ChoiceSelect.vue'
import AnimatedTabs from '@/components/ui/AnimatedTabs.vue'
import SettingsFormDialog from '@/components/ui/SettingsFormDialog.vue'
import MemoryBoard from '@/components/projects/MemoryBoard.vue'
import DecisionBoard from '@/components/projects/DecisionBoard.vue'
import RecordVersions from '@/components/projects/RecordVersions.vue'
import Icon from '@/components/ui/Icon.vue'

const { projects, viewScope, recordDraft, refreshProjects, projectTabTarget } = useProjects()
const { modelLoadError, retryModelLoad, modelsLoading, providersLoading } = useModels()
const { knowledgeLoadFailed, knowledgeLoading } = useKnowledge()
const { models, knowledgeItems, refreshKnowledgeBases, refreshModels, enabledModels, refreshSessionList, switchSession,
  setSidebarTab, activeSessionId, showToast } = useDiscussion()
const current = computed(() => projects.value.find(item => item.id === viewScope.value))
const options = computed(() => [
  { value: 'personal', label: '个人记忆', hint: '跨会话的偏好和背景' },
  ...projects.value.map(item => ({ value: item.id, label: item.name + (item.archived ? '（已归档）' : ''),
    hint: item.profile.goal.slice(0, 60) })),
])
const tabs = [
  { value: 'profile', label: '项目档案' }, { value: 'memory', label: '记忆' },
  { value: 'decisions', label: '决策与计划' }, { value: 'history', label: '历史对话' },
]
const tab = ref(viewScope.value === 'personal' ? 'memory' : 'profile')
const loading = ref(false)
const saving = ref(false)
const starting = ref(false)
const editing = ref(false)
const editingId = ref<string>()
const editorTab = ref('profile')
const versions = ref<Project>()
const error = ref('')
const formError = ref('')
const historyError = ref('')
const historyQuery = ref('')
const history = ref<HistoryHit[]>([])
const historySearched = ref(false)
const searching = ref(false)
const fields: { key: keyof ProjectProfile; label: string; limit: number; placeholder: string }[] = [
  { key: 'goal', label: '目标', limit: 1800, placeholder: '希望达成什么结果' },
  { key: 'background', label: '背景', limit: 1800, placeholder: '现状和可用资源' },
  { key: 'constraints', label: '限制条件', limit: 2500, placeholder: '预算、时间等' },
  { key: 'options', label: '备选方案', limit: 1000, placeholder: '正在比较的选择' },
  { key: 'unknowns', label: '待确认', limit: 1000, placeholder: '还需要核实什么' },
  { key: 'deadline', label: '期限', limit: 100, placeholder: '希望何时完成' },
]
const filledFields = computed(() => fields.filter(field => current.value?.profile[field.key]?.trim()))
const blank = (): ProjectInput => ({
  name: '', profile: { goal: '', background: '', constraints: '', options: '', unknowns: '', deadline: '' },
  include_personal: true, allow_web_search: true, allowed_model_ids: [], knowledge_base_ids: [], archived: false,
})
const form = reactive<ProjectInput>(blank())
let navigation = 0

function editProject(project?: Project) {
  editingId.value = project?.id
  editorTab.value = 'profile'
  formError.value = ''
  Object.assign(form, blank(), { expected_version: undefined })
  if (project) Object.assign(form, {
    name: project.name, profile: { ...project.profile }, include_personal: project.include_personal,
    allow_web_search: project.allow_web_search, allowed_model_ids: [...project.allowed_model_ids],
    knowledge_base_ids: [...project.knowledge_base_ids], archived: project.archived, expected_version: project.version,
  })
  editing.value = true
}
async function save() {
  if (saving.value || !form.name.trim()) return
  const previousScope = viewScope.value
  saving.value = true
  formError.value = ''
  try {
    const saved = await projectApi.save({ ...form, name: form.name.trim() }, editingId.value)
    const index = projects.value.findIndex(item => item.id === saved.id)
    if (index < 0) projects.value.unshift(saved)
    else projects.value[index] = saved
    // A failed list refresh must not turn a completed create into another POST.
    void refreshProjects().catch(() => { error.value = '项目已保存，列表刷新失败。' })
    if (viewScope.value !== previousScope) return
    editing.value = false
    viewScope.value = saved.id
    tab.value = 'profile'
    showToast('项目已保存', 'success')
  } catch (e) {
    if (viewScope.value === previousScope) formError.value = e instanceof Error ? e.message : '保存失败，请重试'
  } finally { saving.value = false }
}
async function load() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try { await Promise.all([refreshProjects(), refreshModels(), refreshKnowledgeBases()]) }
  catch (e) { error.value = e instanceof Error ? e.message : '项目读取失败' }
  finally { loading.value = false }
}
async function startSession() {
  const project = current.value
  if (starting.value || !project || project.archived) return
  starting.value = true
  const version = ++navigation
  try {
    const ids = enabledModels.value.filter(model => !project.allowed_model_ids.length || project.allowed_model_ids.includes(model.id))
    const session = await api.createSession({ title: '新讨论', model_ids: ids.map(model => model.id), project_id: project.id })
    void refreshSessionList()
    if (version !== navigation) return
    await switchSession(session.id, false)
    if (version === navigation && activeSessionId.value === session.id) setSidebarTab('sessions')
  } catch (e) {
    if (version === navigation) showToast(e instanceof Error ? e.message : '创建会话失败', 'error')
  } finally { starting.value = false }
}
let historyVersion = 0
function clearHistory() {
  historyVersion++
  searching.value = false
  historyError.value = ''
  history.value = []
  historySearched.value = false
}
watch(() => historyQuery.value.trim(), clearHistory, { flush: 'sync' })
async function searchHistory() {
  const query = historyQuery.value.trim()
  if (searching.value || !current.value || !query) return
  const version = ++historyVersion
  const projectId = current.value.id
  const isCurrent = () => version === historyVersion && current.value?.id === projectId && historyQuery.value.trim() === query
  searching.value = true
  historyError.value = ''
  try {
    const result = await projectApi.history(projectId, query)
    if (!isCurrent()) return
    history.value = result.items
    historySearched.value = true
  } catch (e) {
    if (!isCurrent()) return
    if (e instanceof ApiError && [401, 403, 404].includes(e.status)) clearHistory()
    historyError.value = e instanceof Error ? e.message : '历史查询失败'
  } finally { if (version === historyVersion) searching.value = false }
}
async function openHistory(id: string) {
  const version = ++navigation
  await switchSession(id)
  if (navigation === version && activeSessionId.value === id) setSidebarTab('sessions')
}
watch(viewScope, () => {
  navigation++
  editing.value = false
  tab.value = viewScope.value === 'personal' ? 'memory' : 'profile'
  historyQuery.value = ''
  clearHistory()
  versions.value = undefined
  error.value = ''
}, { flush: 'sync' })
watch(recordDraft, draft => { if (draft) tab.value = draft.kind === 'memory' ? 'memory' : 'decisions' }, { immediate: true })
watch(projectTabTarget, target => {
  if (!target) return
  editing.value = false
  tab.value = target
  projectTabTarget.value = null
}, { immediate: true })
onMounted(load)
onActivated(() => { void load() })
onDeactivated(() => { navigation++ })
</script>

<template>
  <section class="page workspace-page projects-page">
    <div class="page-head">
      <div class="head-row">
        <h1 class="page-title">项目与记忆</h1>
        <button class="cancel-btn new-project" aria-haspopup="dialog" @click="editProject()"><Icon name="plus" :size="14" />新建项目</button>
      </div>
    </div>
    <div class="page-body project-body">
      <div class="project-switcher">
        <ChoiceSelect v-model="viewScope" :options="options" label="选择项目" />
        <button v-if="current" class="submit-btn" :disabled="starting || current.archived" @click="startSession">
          {{ current.archived ? '项目已归档' : starting ? '创建中…' : '开始会话' }}
        </button>
      </div>
      <p v-if="error" class="form-error" role="alert">{{ error }} <button class="retry" @click="load">重试</button></p>
      <AnimatedTabs v-if="current" v-model="tab" variant="segment" label="项目内容" panel-id="project-content" :options="tabs" />
      <div id="project-content" class="project-content" :role="current ? 'tabpanel' : undefined"
        :aria-labelledby="current ? 'project-content-tab-' + tab : undefined">
        <p v-if="!current && viewScope !== 'personal'" class="empty-hint" role="status">
          {{ loading ? '正在读取项目…' : '请选择其他项目或个人记忆' }}
        </p>
        <div v-else-if="tab === 'profile' && current" class="profile-view">
          <div class="profile-actions">
            <span>更新于 {{ new Date(current.updated_at).toLocaleDateString('zh-CN') }}</span>
            <button class="cancel-btn" aria-haspopup="dialog" @click="versions = current">版本记录</button>
            <button class="cancel-btn" aria-haspopup="dialog" @click="editProject(current)">编辑档案</button>
          </div>
          <dl v-if="filledFields.length">
            <div v-for="field in filledFields" :key="field.key" class="profile-field">
              <dt>{{ field.label }}</dt><dd>{{ current.profile[field.key] }}</dd>
            </div>
          </dl>
          <p v-else class="empty-hint">编辑档案，补充项目目标和限制条件。</p>
          <p class="form-hint profile-summary">
            {{ current.include_personal ? '使用个人记忆' : '仅项目记忆' }} · {{ current.allow_web_search ? '允许联网' : '禁止联网' }}
            · {{ current.allowed_model_ids.length ? current.allowed_model_ids.length + ' 个指定模型' : '全部启用模型' }}
            · {{ current.knowledge_base_ids.length }} 个知识库
          </p>
        </div>
        <MemoryBoard v-else-if="tab === 'memory'" :key="viewScope" :scope="viewScope" />
        <DecisionBoard v-else-if="tab === 'decisions' && current" :key="current.id" :project-id="current.id" />
        <section v-else-if="tab === 'history' && current" class="project-history">
          <form class="history-query" @submit.prevent="searchHistory">
            <input v-model="historyQuery" class="form-input" type="search" maxlength="500" aria-label="历史检索词" placeholder="搜索这个项目的对话" required />
            <button class="submit-btn" :disabled="searching || !historyQuery.trim()">{{ searching ? '搜索中…' : '搜索' }}</button>
          </form>
          <p v-if="historyError" class="form-error" role="alert">{{ historyError }}</p>
          <div :aria-busy="searching">
            <article v-for="hit in history" :key="hit.message_id" class="history-hit">
              <header>
                {{ hit.role === 'user' ? '我的问题' : '模型回复' }} · 第 {{ hit.round }} 轮 · {{ new Date(hit.created_at).toLocaleDateString('zh-CN') }}
                <button @click="openHistory(hit.session_id)">打开会话 <Icon name="arrow-up-right" :size="13" /></button>
              </header>
              <p>{{ hit.truncated ? '…' : '' }}{{ hit.content }}{{ hit.truncated ? '…' : '' }}</p>
            </article>
          </div>
          <p v-if="historySearched && !history.length && !historyError" class="empty-hint">没有找到相关对话</p>
        </section>
      </div>
    </div>
    <SettingsFormDialog v-if="editing" :title="editingId ? '编辑项目档案' : '新建项目'" width="680px" :busy="saving" @close="editing = false">
      <form class="project-editor" @submit.prevent="save">
        <fieldset :disabled="saving">
          <label class="form-group">
            <span class="form-label">项目名称</span>
            <input v-model="form.name" class="form-input" required maxlength="100" placeholder="例如 职业转型计划" />
          </label>
          <AnimatedTabs v-model="editorTab" label="项目设置" panel-id="project-fields"
            :options="[{ value: 'profile', label: '项目资料' }, { value: 'access', label: '模型与资料范围' }]" />
          <div id="project-fields" role="tabpanel" :aria-labelledby="'project-fields-tab-' + editorTab">
            <div v-show="editorTab === 'profile'" class="editor-content">
              <div class="form-grid">
                <label v-for="field in fields" :key="field.key" class="form-group">
                  <span class="form-label">{{ field.label }}</span>
                  <textarea v-model="form.profile[field.key]" class="form-textarea" rows="2" :maxlength="field.limit" :placeholder="field.placeholder" />
                </label>
              </div>
              <div class="project-controls">
                <label title="使用已确认的个人偏好"><input v-model="form.include_personal" type="checkbox" />使用个人记忆</label>
                <label title="具体对话中可单独关闭联网"><input v-model="form.allow_web_search" type="checkbox" />允许联网</label>
                <label v-if="editingId" title="归档后保留记录，停止新讨论"><input v-model="form.archived" type="checkbox" />归档项目</label>
              </div>
              <p v-if="form.archived" class="form-hint">归档后保留记录，不能开始新讨论。</p>
            </div>
            <div v-show="editorTab === 'access'" class="editor-content project-permissions">
              <p class="form-hint">选定模型会收到本次讨论使用的项目资料。</p>
              <fieldset>
                <legend>可用模型 <small>不选则使用全部已启用模型</small></legend>
                <label v-for="model in models" :key="model.id">
                  <input v-model="form.allowed_model_ids" type="checkbox" :value="model.id" />{{ model.name }}{{ model.enabled ? '' : '（已停用）' }}
                </label>
                <p v-if="modelLoadError" class="form-hint" role="alert">{{ modelLoadError }}
                  <button type="button" class="retry" :disabled="modelsLoading || providersLoading" @click="retryModelLoad">重试</button>
                </p>
                <p v-else-if="!models.length" class="form-hint">暂无对话模型</p>
              </fieldset>
              <fieldset>
                <legend>知识库 <small>只使用勾选的资料</small></legend>
                <label v-for="kb in knowledgeItems" :key="kb.id">
                  <input v-model="form.knowledge_base_ids" type="checkbox" :value="kb.id" />{{ kb.name }}{{ kb.enabled ? '' : '（已停用）' }}
                </label>
                <p v-if="knowledgeLoadFailed" class="form-hint" role="alert">知识库加载失败
                  <button type="button" class="retry" :disabled="knowledgeLoading" @click="refreshKnowledgeBases">重试</button>
                </p>
                <p v-else-if="!knowledgeItems.length" class="form-hint">暂无知识库</p>
              </fieldset>
            </div>
          </div>
        </fieldset>
        <p v-if="formError" class="form-error" role="alert">{{ formError }}</p>
        <div class="form-actions">
          <button type="button" class="cancel-btn" :disabled="saving" @click="editing = false">取消</button>
          <button class="submit-btn" :disabled="saving || !form.name.trim()">{{ saving ? '保存中…' : '保存项目' }}</button>
        </div>
      </form>
    </SettingsFormDialog>
    <RecordVersions v-if="versions" kind="project" :id="versions.id" :version="versions.version" @close="versions = undefined" @restored="load" />
  </section>
</template>

<style scoped>
.new-project, .project-switcher, .project-controls, .profile-actions, .history-query, .history-hit header {
  display: flex; align-items: center; gap: 10px;
}
.new-project { flex: none; gap: 6px; }
.project-switcher { justify-content: space-between; }
.project-switcher .choice-select { width: min(100%, 320px); min-width: 0; }
.project-content { padding: 22px; margin-top: 18px; border: 1px solid var(--border-color); border-radius: 14px; background: var(--bg-surface); }
.profile-actions { flex-wrap: wrap; margin-bottom: 16px; }
.profile-actions span { margin-right: auto; font-size: var(--font-size-meta); color: var(--text-tertiary); }
.profile-field { display: grid; grid-template-columns: 100px minmax(0, 1fr); gap: 18px; padding: 16px 0; border-top: 1px solid var(--border-color-light); font-size: var(--font-size-body); line-height: 1.7; }
dt { color: var(--text-tertiary); font-size: var(--font-size-ui); }
dd { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.profile-summary { margin-top: 14px; }
.project-editor fieldset { min-width: 0; border: 0; padding: 0; }
.project-editor :deep(.tabs-scroll) { margin: 10px 0; }
.editor-content { height: clamp(160px, calc(100dvh - 365px), 390px); padding: 5px 3px; overflow: auto; overscroll-behavior: contain; }
.editor-content .form-grid { gap: 14px 16px; min-width: 0; }
.editor-content textarea { resize: vertical; min-height: 52px; }
.project-controls { flex-wrap: wrap; margin-top: 16px; gap: 8px 20px; }
.project-controls label, .project-permissions label { display: flex; align-items: center; gap: 8px; font-size: var(--font-size-ui); min-height: 30px; overflow-wrap: anywhere; }
.project-controls input, .project-permissions input { width: 15px; height: 15px; flex-shrink: 0; accent-color: var(--gray-900); }
.project-permissions fieldset { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 12px; margin-top: 18px; }
.project-permissions legend { width: 100%; margin-bottom: 8px; color: var(--text-secondary); font-size: var(--font-size-ui); font-weight: 550; }
.project-permissions small { margin-left: 6px; font-weight: 400; font-size: var(--font-size-meta); color: var(--text-tertiary); }
.history-query input { min-width: 0; }
.history-hit { border-bottom: 1px solid var(--border-color); padding: 18px 0; }
.history-hit header { flex-wrap: wrap; color: var(--text-tertiary); font-size: var(--font-size-meta); }
.history-hit header button, .retry { border: 0; background: none; color: var(--text-secondary); }
.history-hit p { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.8; font-size: var(--font-size-ui); margin-top: 12px; max-height: 300px; overflow: auto; }
@media(max-width:767px) {
  .head-row { flex-wrap: wrap; gap: 12px; }
  .project-content { padding: 16px; border-radius: 12px; }
  .profile-actions span { width: 100%; margin-bottom: 6px; }
  .profile-field { grid-template-columns: minmax(0, 1fr); gap: 4px; padding: 12px 0; }
  .project-permissions fieldset { grid-template-columns: 1fr; }
  .project-body :deep(.tabs-segment button) { padding-inline: 7px; }
}
@media (max-width: 365px) {
  .project-body :deep(.tabs-segment button) { padding-inline: 5px; font-size: var(--font-size-meta); }
}
</style>
