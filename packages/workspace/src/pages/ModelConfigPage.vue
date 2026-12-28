<script setup lang="ts">
import { useConfirmDialog } from '@/composables/useConfirmDialog'
import { ref, computed, defineAsyncComponent, onActivated, watch } from 'vue'
import { useModels } from '@/composables/useModels'
import SettingsFormDialog from '@/components/ui/SettingsFormDialog.vue'
import { useUiState } from '@/composables/useUiState'
import type { CreateModelConfigBody } from '@/api'
import { errorMessage } from '@/api/errors'
import { getModelSource } from '@/utils/modelSource'
import Icon from '@/components/ui/Icon.vue'
import ChoiceSelect from '@/components/ui/ChoiceSelect.vue'
import AnimatedTabs from '@/components/ui/AnimatedTabs.vue'
import ModelConfigRow from '@/components/models/ModelConfigRow.vue'
import KnowledgeModelSettings from '@/components/models/KnowledgeModelSettings.vue'

const ModelSetupDialog = defineAsyncComponent(() => import('@/components/models/ModelSetupDialog.vue'))

const {
  models, chiefJudge, providers, modelsLoading, modelLoadError,
  refreshModels, refreshProviders, ensureModels, ensureProviders,
  setChiefJudge: discussionSetChiefJudge,
  toggleModel: discussionToggleModel,
  updateModel: discussionUpdateModel,
  deleteModel: discussionDeleteModel,
} = useModels()
const { modelConfigTab: currentTab } = useUiState()
const refreshing = ref(false)
const knowledgeSettings = ref<InstanceType<typeof KnowledgeModelSettings>>()

async function loadVisibleConfig(force = false) {
  if (currentTab.value === 'llm') {
    await Promise.all([force ? refreshModels() : ensureModels(), force ? refreshProviders() : ensureProviders()])
  } else if (force) {
    await knowledgeSettings.value?.refresh()
  }
}
async function refreshVisibleConfig() {
  if (refreshing.value) return
  refreshing.value = true
  try { await loadVisibleConfig(true) } finally { refreshing.value = false }
}
onActivated(() => { void loadVisibleConfig() })
watch(currentTab, () => { void loadVisibleConfig() })

const modelSearch = ref('')

// Editing, starring or disabling a model should not move the card under the pointer.
const sortedModels = computed(() => [...models.value].sort((a, b) =>
  (a.sort_order || 0) - (b.sort_order || 0) || a.id.localeCompare(b.id)))
// Keep mounted rows while filtering: clearing a query should not recreate SVGs
// and controls for every model.
const matchingModelIds = computed(() => {
  const query = modelSearch.value.trim().toLowerCase()
  return new Set(models.value.filter(model => {
    const provider = providerMap.value.get(model.provider_id)
    const source = getModelSource(model, provider)
    return `${model.name} ${model.model_name} ${provider?.name || ''} ${source.name} ${source.host}`.toLowerCase().includes(query)
  }).map(model => model.id))
})

const providerMap = computed(() => {
  const map = new Map<string, typeof providers.value[number]>()
  for (const p of providers.value) map.set(p.id, p)
  return map
})

const enabledCount = computed(() => models.value.filter(m => m.enabled).length)

const updateModelSubmitting = ref(false)
const busyModelIds = ref<Set<string>>(new Set())

function setModelBusy(modelId: string, busy: boolean) {
  const next = new Set(busyModelIds.value)
  if (busy) next.add(modelId)
  else next.delete(modelId)
  busyModelIds.value = next
}

function isModelBusy(modelId: string) {
  return busyModelIds.value.has(modelId)
}

async function setChiefJudge(modelId: string) {
  if (isModelBusy(modelId)) return
  const model = models.value.find(m => m.id === modelId)
  if (!model?.enabled || model.is_chief_judge) return
  setModelBusy(modelId, true)
  try {
    await discussionSetChiefJudge(modelId)
  } finally {
    setModelBusy(modelId, false)
  }
}

const addModelMode = ref(false)
const editingModelId = ref<string | null>(null)
const editError = ref('')

const editModel = ref({
  id: '',
  name: '',
  provider_id: '',
  model_name: '',
  api_base: '',
  api_key: '',
  description: '',
  context_window: undefined as number | undefined,
  accepts_image: false,
})

function getProviderById(id: string) {
  return providerMap.value.get(id)
}

function isOllamaProvider(providerId: string) {
  return getProviderById(providerId)?.name.toLowerCase().includes('ollama') ?? false
}

const editingModel = computed(() => models.value.find(m => m.id === editingModelId.value))
const editProviderChanged = computed(() =>
  Boolean(editingModel.value && editModel.value.provider_id && editModel.value.provider_id !== editingModel.value.provider_id)
)
function effectiveAddress(model: { api_base: string; provider_id: string }) {
  return (model.api_base?.trim() || getProviderById(model.provider_id)?.api_base?.trim() || '').replace(/\/+$/, '')
}
const editAddress = computed(() => effectiveAddress(editModel.value))
const connectionChanged = computed(() => editProviderChanged.value ||
  (!!editingModel.value && editAddress.value !== effectiveAddress(editingModel.value)))
const needsKey = computed(() => !isOllamaProvider(editModel.value.provider_id) &&
  (connectionChanged.value || !editingModel.value?.has_api_key))
watch(editAddress, () => { editModel.value.api_key = '' }, { flush: 'sync' })
function selectEditProvider(providerId: string) {
  if (editModel.value.provider_id === providerId) return
  editModel.value.provider_id = providerId
  editModel.value.api_key = ''
  editModel.value.api_base = editProviderChanged.value ? '' : editingModel.value?.api_base || ''
  editModel.value.accepts_image = false
}

const canUpdateModel = computed(() =>
  Boolean(
    !updateModelSubmitting.value &&
    editingModelId.value &&
    editModel.value.name.trim() &&
    editModel.value.provider_id &&
    editModel.value.model_name.trim() &&
    (!needsKey.value || editModel.value.api_key.trim())
  )
)

function startEditModel(modelId: string) {
  const model = models.value.find(m => m.id === modelId)
  if (!model) return
  editingModelId.value = modelId
  addModelMode.value = false
  editModel.value = {
    id: model.id,
    name: model.name,
    provider_id: model.provider_id,
    model_name: model.model_name,
    api_base: model.api_base || '',
    api_key: '',
    description: model.description || '',
    context_window: model.context_window || undefined,
    accepts_image: model.accepts_image === true,
  }
  editError.value = ''
}

function resetEditModel() {
  editingModelId.value = null
  editModel.value = {
    id: '', name: '', provider_id: '', model_name: '',
    api_base: '', api_key: '', description: '', context_window: undefined as number | undefined, accepts_image: false,
  }
  editError.value = ''
}

async function handleUpdateModel() {
  if (!canUpdateModel.value || !editingModelId.value) return

  const modelId = editingModelId.value
  const updateData: Partial<CreateModelConfigBody> = {
    name: editModel.value.name.trim(),
    provider_id: editModel.value.provider_id,
    model_name: editModel.value.model_name.trim(),
    api_base: editModel.value.api_base.trim(),
    description: editModel.value.description,
    context_window: editModel.value.context_window || null,
    accepts_image: editModel.value.accepts_image,
  }
  if (editModel.value.api_key.trim() || connectionChanged.value) {
    updateData.api_key = editModel.value.api_key.trim()
  }

  editError.value = ''
  updateModelSubmitting.value = true
  try {
    await discussionUpdateModel(modelId, updateData)
    if (editingModelId.value === modelId) resetEditModel()
  } catch (e) {
    editError.value = errorMessage(e, '保存失败，请重试')
  } finally {
    updateModelSubmitting.value = false
  }
}

async function handleToggleModel(modelId: string) {
  if (isModelBusy(modelId)) return
  setModelBusy(modelId, true)
  try {
    await discussionToggleModel(modelId)
  } finally {
    setModelBusy(modelId, false)
  }
}

async function handleDeleteModel(modelId: string) {
  if (isModelBusy(modelId)) return
  const model = models.value.find(m => m.id === modelId)
  if (!model) return
  await confirmAction({
    title: '删除模型？',
    description: `「${model.name}」的连接配置将被移除，已有会话记录会保留。`,
    confirmLabel: '删除模型',
    action: async () => {
      setModelBusy(modelId, true)
      try {
        await discussionDeleteModel(modelId)
        if (editingModelId.value === modelId) resetEditModel()
      } finally { setModelBusy(modelId, false) }
    },
  })
}

const { confirmAction } = useConfirmDialog()
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div class="head-row">
        <h1 class="page-title">模型配置</h1>
        <button class="cancel-btn refresh-config" :disabled="refreshing" aria-label="刷新配置" @click="refreshVisibleConfig">
          <Icon :name="refreshing ? 'loading' : 'refresh'" :size="14" />刷新
        </button>
      </div>
      <AnimatedTabs v-model="currentTab" label="模型类别" panel-id="model-config-panel"
        :options="[{ value: 'llm', label: '对话模型', icon: 'chat' }, { value: 'knowledge', label: '知识库模型', icon: 'database' }]" />
    </div>

    <div id="model-config-panel" class="page-body" role="tabpanel" :aria-labelledby="`model-config-panel-tab-${currentTab}`">
      <template v-if="currentTab === 'llm'">
        <div class="model-tools">
          <label class="settings-search">
            <Icon name="search" :size="15" />
            <input v-model="modelSearch" type="search" aria-label="搜索模型" placeholder="搜索模型或服务商" />
          </label>
          <span v-if="modelLoadError" class="card-desc" role="alert">{{ modelLoadError }}</span>
          <span v-else-if="models.length" class="card-desc">已启用 {{ enabledCount }} / {{ models.length }}</span>
          <button class="add-btn" aria-haspopup="dialog" @click="addModelMode = true">
            <Icon name="plus" :size="15" />添加模型
          </button>
        </div>
        <p v-if="models.length" id="chief-model-guide" class="summary-role"
          title="默认汇总模型未参与时，从本轮模型中自动选择。">
          <Icon name="star" :size="14" /><span>{{ chiefJudge ? '汇总模型 · ' + chiefJudge.name : '点击星标指定汇总模型' }}</span>
        </p>

        <ModelSetupDialog v-if="addModelMode" @close="addModelMode = false" @saved="addModelMode = false" />
        <SettingsFormDialog v-if="editingModelId" title="编辑模型" :busy="updateModelSubmitting" @close="resetEditModel">
          <form class="model-editor" aria-label="编辑模型" @submit.prevent="handleUpdateModel">
            <fieldset class="form-grid" :disabled="updateModelSubmitting">
              <div class="form-group">
                <label class="form-label" for="editModel-name">显示名称</label>
                <input id="editModel-name" v-model="editModel.name" class="form-input" maxlength="100" required />
              </div>
              <div class="form-group">
                <label class="form-label" for="editModel-provider_id">服务商</label>
                <ChoiceSelect id="editModel-provider_id" :model-value="editModel.provider_id" label="服务商"
                  :options="[{ value: '', label: '选择服务商' }, ...providers.map(p => ({ value: p.id, label: p.name }))]"
                  @update:model-value="selectEditProvider" />
              </div>
              <div class="form-group">
                <label class="form-label" for="editModel-model_name">模型 ID</label>
                <input id="editModel-model_name" v-model="editModel.model_name" class="form-input" maxlength="200"
                  required @input="editModel.accepts_image = false" />
              </div>
              <div class="form-group">
                <label class="form-label" for="editModel-context_window">上下文长度（Token）</label>
                <input id="editModel-context_window" v-model.number="editModel.context_window" class="form-input" type="number"
                  min="1024" max="10000000" placeholder="自动" title="按服务商提供的最大 Token 数填写，长对话会自动压缩。" />
              </div>
              <div class="form-group full-width">
                <label class="form-label" for="editModel-api_base">API 地址</label>
                <input id="editModel-api_base" v-model="editModel.api_base" class="form-input" type="url" maxlength="512"
                  :placeholder="getProviderById(editModel.provider_id)?.api_base || '留空使用服务商默认地址'" @input="editModel.accepts_image = false" />
              </div>
              <div class="form-group full-width">
                <label class="form-label" for="editModel-api_key">API 密钥</label>
                <input id="editModel-api_key" v-model="editModel.api_key" class="form-input" type="password"
                  autocomplete="new-password" maxlength="512" :required="needsKey"
                  :placeholder="needsKey ? (connectionChanged ? '连接已变更，请重新填写密钥' : '填写密钥') : connectionChanged ? '可选' : '留空保留原密钥'" />
              </div>
              <div class="form-group full-width">
                <label class="form-label" for="editModel-description">备注</label>
                <input id="editModel-description" v-model="editModel.description" class="form-input" placeholder="选填" />
              </div>
              <label class="form-label image-option full-width" title="切换服务商、模型或地址后，请重新确认图片支持情况。">
                <input v-model="editModel.accepts_image" type="checkbox" />支持图片输入
              </label>
            </fieldset>
            <p v-if="editError" class="form-error" role="alert">{{ editError }}</p>
            <div class="form-actions">
              <button class="cancel-btn" type="button" :disabled="updateModelSubmitting" @click="resetEditModel">取消</button>
              <button class="submit-btn" type="submit" :disabled="!canUpdateModel">
                {{ updateModelSubmitting ? '保存中…' : '保存修改' }}
              </button>
            </div>
          </form>
        </SettingsFormDialog>

        <div class="model-list">
          <ModelConfigRow v-for="model in sortedModels" v-show="matchingModelIds.has(model.id)" :key="model.id"
            :model="model" :provider="providerMap.get(model.provider_id)" :busy="busyModelIds.has(model.id)"
            @edit="startEditModel" @chief="setChiefJudge" @toggle="handleToggleModel" @delete="handleDeleteModel" />
        </div>
        <div v-if="!models.length && !modelLoadError" class="empty-hint" role="status">{{ modelsLoading ? '正在加载模型…' : '还没有对话模型' }}</div>
        <div v-else-if="models.length && !matchingModelIds.size" class="empty-hint" role="status">
          没有匹配的模型
          <button class="clear-filter" @click="modelSearch = ''">清除搜索</button>
        </div>
      </template>
      <KnowledgeModelSettings v-else ref="knowledgeSettings" />
    </div>
  </div>
</template>

<style scoped>
.model-tools { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.model-tools .settings-search { flex: 1 1 140px; min-width: 0; margin: 0; }
.model-tools .add-btn { margin-left: auto; }
.summary-role { display: flex; align-items: center; gap: 7px; min-width: 0; margin: 14px 0 18px; font-size: var(--font-size-meta); color: var(--text-tertiary); overflow-wrap: anywhere; }
.summary-role svg { flex-shrink: 0; }
.summary-role span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.model-editor fieldset { border: 0; min-width: 0; gap: 16px; padding: 0; }
.image-option { display: flex; align-items: center; gap: 8px; }
.image-option input { accent-color: var(--color-primary); }
.clear-filter { background: none; border: 0; text-decoration: underline; text-underline-offset: 3px; color: var(--text-primary); }
@media(max-width: 600px) {
  .model-tools .card-desc { display: none; }
  .model-tools .settings-search { flex-basis: 100px; }
}
</style>
