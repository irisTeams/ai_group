import { ref, computed } from 'vue'
import type { AIModel, ModelProvider } from '@/types'
import { api, type CreateModelConfigBody } from '@/api'
import { errorMessage } from '@/api/errors'
import { useToast } from './useToast'

const models = ref<AIModel[]>([])
const providers = ref<ModelProvider[]>([])
const modelsLoading = ref(false)
const providersLoading = ref(false)
const modelsFailed = ref(false)
const providersFailed = ref(false)
const modelLoadError = computed(() => modelsFailed.value ? '模型列表加载失败' : providersFailed.value ? '服务商列表加载失败' : '')
const CACHE_TTL_MS = 30_000
let modelsLoadedAt = 0
let providersLoadedAt = 0
let modelsRequest: Promise<void> | null = null
let providersRequest: Promise<void> | null = null

const enabledModels = computed(() => models.value.filter(m => m.enabled))
const chiefJudge = computed(() => models.value.find(m => m.is_chief_judge))

const { showToast } = useToast()

function refreshModels(): Promise<void> {
  if (modelsRequest) return modelsRequest
  modelsLoading.value = true
  modelsRequest = api.listModelConfigs().then(items => {
    models.value = items
    modelsFailed.value = false
    modelsLoadedAt = Date.now()
  }).catch(() => {
    modelsFailed.value = true
  }).finally(() => { modelsLoading.value = false; modelsRequest = null })
  return modelsRequest
}

function refreshProviders(): Promise<void> {
  if (providersRequest) return providersRequest
  providersLoading.value = true
  providersRequest = api.listProviders().then(items => {
    providers.value = items
    providersFailed.value = false
    providersLoadedAt = Date.now()
  }).catch(() => {
    providersFailed.value = true
  }).finally(() => { providersLoading.value = false; providersRequest = null })
  return providersRequest
}

function retryModelLoad() {
  return Promise.all([modelsFailed.value && refreshModels(), providersFailed.value && refreshProviders()])
}

function ensureModels() {
  return !modelsFailed.value && Date.now() - modelsLoadedAt < CACHE_TTL_MS ? Promise.resolve() : refreshModels()
}

function ensureProviders() {
  return !providersFailed.value && Date.now() - providersLoadedAt < CACHE_TTL_MS ? Promise.resolve() : refreshProviders()
}

async function toggleModel(modelId: string) {
  const model = models.value.find(m => m.id === modelId)
  if (!model) return
  try {
    const result = await api.toggleModel(modelId)
    model.enabled = result.enabled
    if (!result.enabled && model.is_chief_judge) {
      model.is_chief_judge = false
    }
  } catch (e) {
    showToast(errorMessage(e, '切换模型状态失败'), 'error')
  }
}

async function selectAllModels() {
  const disabled = models.value.filter(m => !m.enabled)
  for (const m of disabled) await toggleModel(m.id)
}

async function deselectAllModels() {
  const enabled = models.value.filter(m => m.enabled)
  for (const m of enabled) await toggleModel(m.id)
}

async function setChiefJudge(modelId: string) {
  const model = models.value.find(m => m.id === modelId)
  if (!model?.enabled || model.is_chief_judge) return

  const oldChiefId = models.value.find(m => m.is_chief_judge)?.id

  models.value.forEach(m => { m.is_chief_judge = (m.id === modelId) })

  try {
    await api.setChiefJudge(modelId)
  } catch (e) {
    models.value.forEach(m => { m.is_chief_judge = (m.id === oldChiefId) })
    showToast(errorMessage(e, '设置汇总模型失败'), 'error')
  }
}

async function updateModel(modelId: string, data: Partial<CreateModelConfigBody>) {
  await api.updateModelConfig(modelId, data)
  await refreshModels()
  return models.value.find(m => m.id === modelId)
}

async function deleteModel(modelId: string) {
  await api.deleteModelConfig(modelId)
  models.value = models.value.filter(m => m.id !== modelId)
}

export function useModels() {
  return {
    models,
    providers,
    enabledModels,
    chiefJudge,
    modelsLoading,
    providersLoading,
    modelLoadError,
    retryModelLoad,
    ensureModels,
    ensureProviders,
    refreshModels,
    refreshProviders,
    toggleModel,
    selectAllModels,
    deselectAllModels,
    setChiefJudge,
    updateModel,
    deleteModel,
  }
}
