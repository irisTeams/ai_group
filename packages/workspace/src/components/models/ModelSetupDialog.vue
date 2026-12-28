<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, type ModelCatalogItem } from '@/api'
import { useModels } from '@/composables/useModels'
import { useToast } from '@/composables/useToast'
import { getLogoThumbnailForProvider } from '@/utils/modelIcons'
import { providerPresets, type ProviderPreset } from '@/utils/providerPresets'
import Icon from '@/components/ui/Icon.vue'

const emit = defineEmits<{ close: []; saved: [] }>()
const { refreshProviders, refreshModels } = useModels()
const { showToast } = useToast()
const dialog = ref<HTMLDialogElement>()
const providerSearch = ref('')
const selected = ref<ProviderPreset>(providerPresets[0]!)
const providerName = ref(selected.value.name)
const apiBase = ref(selected.value.apiBase)
const apiKey = ref('')
const modelId = ref('')
const displayName = ref('')
const contextWindow = ref<number | undefined>()
const contextHelp = '按服务商提供的最大 Token 数填写，长对话会自动压缩。'
const acceptsImage = ref(false)
const catalogImageSupport = ref<boolean | null>(null)
const catalog = ref<ModelCatalogItem[]>([])
const selectedModels = ref<ModelCatalogItem[]>([])
const selectedIds = computed(() => new Set(selectedModels.value.map(model => model.id)))
const batchEditing = ref(false)
watch(() => selectedModels.value.length, count => { if (count < 2) batchEditing.value = false })
const catalogSearch = ref('')
const catalogLoaded = ref(false)
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const catalogError = ref('')
const mobileConfig = ref(false)
let catalogController: AbortController | undefined
const custom: ProviderPreset = { id: 'custom', name: '自定义', group: '自定义', apiBase: '' }
const groups = computed(() => ['官方接口', '聚合服务', '本地服务'].map(name => ({
  name, items: providerPresets.filter(provider => provider.group === name &&
    `${provider.name} ${provider.id} ${provider.apiBase}`.toLowerCase().includes(providerSearch.value.toLowerCase().trim())),
})).filter(group => group.items.length))
const isCustom = computed(() => selected.value.id === 'custom')
const isLocal = computed(() => providerName.value.toLowerCase().includes('ollama'))
const logo = computed(() => getLogoThumbnailForProvider(selected.value.name, selected.value.apiBase))
const baseValid = computed(() => {
  try {
    const url = new URL(apiBase.value.trim())
    return ['http:', 'https:'].includes(url.protocol) && !!url.hostname && !url.username && !url.password && !url.search && !url.hash
  } catch { return false }
})
const imageHint = computed(() => catalogImageSupport.value === true ? '服务商标注此模型支持图片。'
  : catalogImageSupport.value === false ? '请先确认此模型支持图片。' : '服务商未提供能力信息，请确认后开启。')
const connectionReady = computed(() => baseValid.value && (isLocal.value || !!apiKey.value.trim()))
const canSave = computed(() => connectionReady.value && providerName.value.trim() && modelId.value.trim() && !saving.value)
const filteredCatalog = computed(() => catalog.value.filter(model =>
  `${model.id} ${model.name}`.toLowerCase().includes(catalogSearch.value.toLowerCase().trim())))
const visibleCatalog = computed(() => filteredCatalog.value.slice(0, 60))

function clearSelection() {
  selectedModels.value = []
  modelId.value = ''
  displayName.value = ''
  contextWindow.value = undefined
}
function stopCatalogRequest() {
  catalogController?.abort()
  catalogController = undefined
  loading.value = false
  catalogError.value = ''
  error.value = ''
}
function resetCatalog() {
  stopCatalogRequest()
  if (selectedModels.value.length) clearSelection()
  catalog.value = []
  catalogLoaded.value = false
  catalogSearch.value = ''
}
watch(apiBase, resetCatalog, { flush: 'sync' })
watch(apiKey, () => {
  // Typing or correcting a key should not undo explicit selections for this endpoint.
  stopCatalogRequest()
  catalog.value = selectedModels.value.map(model => ({ ...model }))
  catalogLoaded.value = catalog.value.length > 0
  catalogSearch.value = ''
}, { flush: 'sync' })
watch([apiBase, modelId], () => { acceptsImage.value = false; catalogImageSupport.value = null }, { flush: 'sync' })
function chooseProvider(provider: ProviderPreset) {
  if (saving.value) return
  if (selected.value.id !== provider.id) {
    resetCatalog()
    selected.value = provider
    providerName.value = isCustom.value ? '' : provider.name
    apiBase.value = provider.apiBase
    apiKey.value = ''
    modelId.value = ''
    displayName.value = ''
    contextWindow.value = undefined
  }
  mobileConfig.value = true
  void nextTick(() => {
    const fields = dialog.value?.querySelector<HTMLElement>('.setup-fields')
    if (fields) fields.scrollTop = 0
    fields?.querySelector<HTMLElement>(isCustom.value ? '#setup-provider-name' : '#setup-api-key')?.focus({ preventScroll: true })
  })
}
async function loadCatalog() {
  if (!baseValid.value || loading.value) return
  catalogError.value = ''
  const controller = new AbortController()
  catalogController = controller
  loading.value = true
  try {
    const result = await api.discoverModels({ api_base: apiBase.value.trim(), api_key: apiKey.value.trim() }, controller.signal)
    if (controller.signal.aborted) return
    catalog.value = result.items
    catalogLoaded.value = true
  } catch (cause) {
    if (!controller.signal.aborted) catalogError.value = cause instanceof Error ? cause.message : '读取失败，可直接填写模型 ID'
  } finally {
    if (catalogController === controller) { loading.value = false; catalogController = undefined }
  }
}
function chooseModel(model: ModelCatalogItem) {
  // Keep manual edits when a single selection becomes a batch.
  const first = selectedModels.value[0]
  if (selectedModels.value.length === 1 && first) {
    first.name = displayName.value.trim() || first.id
    first.context_window = contextWindow.value || null
    first.accepts_image = acceptsImage.value
  }
  if (selectedIds.value.has(model.id)) selectedModels.value = selectedModels.value.filter(item => item.id !== model.id)
  else if (selectedModels.value.length < 50) selectedModels.value.push({ ...model })
  const current = selectedModels.value.at(-1)
  if (!current) { clearSelection(); return }
  model = current
  modelId.value = model.id
  displayName.value = model.name.slice(0, 100)
  contextWindow.value = model.context_window || undefined
  catalogImageSupport.value = model.accepts_image ?? null
  acceptsImage.value = model.accepts_image === true
}
function revealInvalidField(event: Event) {
  const target = event.target as HTMLElement
  const details = target.closest('details')
  if (details) {
    batchEditing.value = true
    details.open = true
  }
}
function close() {
  if (saving.value) return
  dialog.value?.close()
  emit('close')
}
function trapFocus(event: KeyboardEvent) {
  const controls = Array.from(dialog.value?.querySelectorAll<HTMLElement>(
    'button:not(:disabled), input:not(:disabled), a[href], summary',
  ) || []).filter(element => !element.matches(':disabled') && element.getClientRects().length > 0)
  const first = controls[0]
  const last = controls.at(-1)
  if (!first) { event.preventDefault(); return }
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last?.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}
async function save() {
  if (!canSave.value) return
  saving.value = true
  error.value = ''
  try {
    const result = await api.createModelConnections({
      provider_name: providerName.value.trim(),
      api_base: apiBase.value.trim(), api_key: apiKey.value.trim(),
      models: selectedModels.value.length > 1 ? selectedModels.value.map(model => ({
        model_name: model.id, name: model.name.slice(0, 100), context_window: model.context_window || undefined,
        accepts_image: model.accepts_image === true,
      })) : [{ model_name: modelId.value.trim(), name: displayName.value.trim() || modelId.value.trim().slice(0, 100),
        context_window: contextWindow.value || undefined, accepts_image: acceptsImage.value }],
    })
    await Promise.all([refreshProviders(), refreshModels()])
    showToast(`已添加 ${result.ids.length} 个模型${result.skipped_ids.length ? `，${result.skipped_ids.length} 个已有配置已跳过` : ''}`, 'success')
    dialog.value?.close()
    apiKey.value = ''
    emit('saved')
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '添加失败，请重试'
  } finally { saving.value = false }
}
onMounted(() => dialog.value?.showModal())
onBeforeUnmount(() => { catalogController?.abort(); dialog.value?.close() })
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="model-setup" aria-labelledby="setup-title" @cancel.prevent="close" @keydown.stop @keydown.tab="trapFocus">
      <header class="setup-header">
        <h2 id="setup-title">连接模型</h2>
        <button class="setup-close" type="button" aria-label="关闭模型配置" :disabled="saving" @click="close"><Icon name="x" :size="19" /></button>
      </header>
      <div class="setup-layout" :class="{ 'show-config': mobileConfig }">
        <aside class="provider-sidebar" aria-label="服务商预设">
          <label class="provider-search"><Icon name="search" :size="15" /><input v-model="providerSearch" aria-label="搜索服务商" placeholder="搜索服务商" :disabled="saving" /></label>
          <div class="provider-list">
            <section v-for="group in groups" :key="group.name" class="provider-group">
              <h3>{{ group.name }}<span class="provider-group-count">{{ group.items.length }}</span></h3>
              <button v-for="provider in group.items" :key="provider.id" type="button" class="provider-choice" :class="{ selected: selected.id === provider.id }" :aria-pressed="selected.id === provider.id" :disabled="saving" :title="provider.apiBase" @click="chooseProvider(provider)">
                <span class="provider-mark"><img v-if="getLogoThumbnailForProvider(provider.name, provider.apiBase)" :src="getLogoThumbnailForProvider(provider.name, provider.apiBase)!" width="22" height="22" alt="" loading="lazy" /><Icon v-else name="model" :size="20" /></span>
                <span class="provider-choice-name">{{ provider.name }}</span><Icon v-if="selected.id === provider.id" name="check" :size="14" />
              </button>
            </section>
            <p v-if="!groups.length" class="no-providers">没有匹配的服务商，可选择「自定义」。</p>
          </div>
          <button type="button" class="custom-provider" :class="{ selected: isCustom }" :aria-pressed="isCustom" :disabled="saving" @click="chooseProvider(custom)"><Icon name="plus" :size="16" />自定义<Icon name="chevron-right" :size="13" /></button>
        </aside>
        <form class="setup-form" @submit.prevent="save" @invalid.capture="revealInvalidField">
          <div class="setup-fields">
            <button class="provider-back" type="button" :disabled="saving" @click="mobileConfig = false"><Icon name="arrow-left" :size="15" />更换服务商</button>
            <div class="connection-heading">
              <span class="connection-mark"><img v-if="logo" :src="logo" width="27" height="27" alt="" /><Icon v-else :name="isCustom ? 'plus' : 'branches'" :size="25" /></span>
              <h3>{{ selected.name }}</h3>
            </div>
            <fieldset :disabled="saving">
              <legend class="sr-only">连接设置</legend>
              <label v-if="isCustom" class="setup-field" for="setup-provider-name">服务商名称
                <input id="setup-provider-name" v-model="providerName" maxlength="100" placeholder="例如 我的模型服务" required />
              </label>
              <label class="setup-field" for="setup-api-key">API 密钥
                <input id="setup-api-key" v-model="apiKey" type="password" maxlength="512" autocomplete="new-password"
                  :placeholder="isLocal ? '本地服务可留空' : '粘贴密钥'" :required="!isLocal" />
              </label>
              <label class="setup-field" for="setup-api-base" title="请填写基础地址，无需添加 /chat/completions。">API 地址
                <input id="setup-api-base" v-model="apiBase" aria-label="API 基础地址" type="url" maxlength="512"
                  placeholder="https://api.example.com/v1" required />
              </label>
              <p v-if="apiBase.trim() && !baseValid" class="form-error">请填写完整的 HTTP 或 HTTPS 地址，不含参数。</p>
            </fieldset>
            <fieldset :disabled="saving">
              <legend class="sr-only">选择模型</legend>
              <div class="catalog-toolbar">
                <span>对话模型</span>
                <button type="button" class="fetch-models" :disabled="!baseValid || loading" @click="loadCatalog">
                  <Icon :name="loading ? 'loading' : 'refresh'" :class="{ spinning: loading }" :size="14" />
                  {{ loading ? '读取中…' : catalogLoaded ? '刷新列表' : '获取模型列表' }}
                </button>
              </div>
              <p v-if="catalogError" role="status" class="catalog-error">{{ catalogError }}</p>
              <div v-if="catalogLoaded" class="catalog-panel" :class="{ 'with-batch': selectedModels.length > 1 }">
                <label class="catalog-search"><Icon name="search" :size="14" />
                  <input v-model="catalogSearch" type="search" aria-label="搜索可用模型" placeholder="搜索名称或 ID" @input="batchEditing = false" />
                  <span>{{ filteredCatalog.length }}</span>
                </label>
                <div class="selection-toolbar">
                  <span aria-live="polite">已选 {{ selectedModels.length }} / 50</span>
                  <button type="button" :disabled="!selectedModels.length" @click="clearSelection">清空选择</button>
                </div>
                <div v-if="!batchEditing" class="catalog-results" aria-label="可选模型">
                  <label v-for="model in visibleCatalog" :key="model.id" class="catalog-item" :class="{ selected: selectedIds.has(model.id) }">
                    <input type="checkbox" :checked="selectedIds.has(model.id)" :disabled="!selectedIds.has(model.id) && selectedModels.length >= 50"
                      :aria-label="`选择 ${model.name}`" @change="chooseModel(model)" />
                    <span><strong>{{ model.name }}</strong><small v-if="model.id !== model.name">{{ model.id }}</small></span>
                    <small v-if="model.accepts_image">图片</small>
                  </label>
                  <p v-if="!visibleCatalog.length" class="catalog-empty">{{ catalog.length ? '没有匹配的模型' : '未获取到模型，可直接填写模型 ID。' }}</p>
                  <p v-else-if="filteredCatalog.length > 60" class="catalog-empty">搜索可查找更多模型。</p>
                </div>
                <details v-if="selectedModels.length > 1" class="selected-capabilities" :open="batchEditing">
                  <summary :aria-expanded="batchEditing" @click.prevent="batchEditing = !batchEditing">
                    {{ batchEditing ? '返回模型列表' : '设置上下文和图片输入' }}<Icon name="chevron-down" :size="14" />
                  </summary>
                  <div class="batch-options">
                    <div class="batch-row batch-head"><span>已选模型</span><span>上下文长度</span><span>图片</span></div>
                    <div v-for="model in selectedModels" :key="model.id" class="batch-row">
                      <label :class="{ 'catalog-item': batchEditing }" :title="model.id">
                        <input type="checkbox" checked :aria-label="'选择 ' + model.name" @change="chooseModel(model)" />
                        <span><strong>{{ model.name }}</strong></span>
                      </label>
                      <input v-model.number="model.context_window" type="number" min="1024" max="10000000"
                        :title="contextHelp" :aria-label="model.name + ' 上下文长度'" placeholder="自动" />
                      <input v-model="model.accepts_image" type="checkbox" :aria-label="model.name + ' 支持图片输入'" />
                    </div>
                  </div>
                </details>
              </div>
              <template v-if="selectedModels.length < 2">
                <label class="setup-field" for="setup-model-id">模型 ID
                  <input id="setup-model-id" v-model="modelId" maxlength="200" placeholder="直接填写，或从上方列表选择" required
                    @input="contextWindow = undefined; selectedModels = []" />
                </label>
                <div class="model-attributes">
                  <label class="setup-field" for="setup-model-name">显示名称
                    <input id="setup-model-name" v-model="displayName" maxlength="100" :placeholder="modelId || '默认使用模型 ID'" />
                  </label>
                  <label class="setup-field" for="setup-context-window" :title="contextHelp">上下文长度（Token）
                    <input id="setup-context-window" v-model.number="contextWindow" type="number" min="1024" max="10000000"
                      :title="contextHelp" placeholder="自动" />
                  </label>
                </div>
                <label class="image-capability" :title="imageHint">
                  <input v-model="acceptsImage" aria-describedby="image-help" type="checkbox" />支持图片输入
                </label>
                <p id="image-help" class="image-capability-note sr-only">{{ imageHint }}</p>
              </template>
            </fieldset>
          </div>
          <p v-if="error" class="setup-error" role="alert">{{ error }}</p>
          <footer class="setup-footer">
            <button class="cancel-btn" type="button" :disabled="saving" @click="close">取消</button>
            <button class="submit-btn" type="submit" :disabled="!canSave">
              {{ saving ? '添加中…' : selectedModels.length ? `添加 ${selectedModels.length} 个模型` : '添加模型' }}
            </button>
          </footer>
        </form>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.selection-toolbar { display: flex; justify-content: space-between; padding: 8px 12px; color: var(--gray-500); font-size: var(--font-size-meta); border-bottom: 1px solid var(--gray-100); }
.selection-toolbar button { border: 0; background: transparent; color: var(--gray-700); }
.catalog-item input { accent-color: var(--color-primary); flex-shrink: 0; }
.catalog-item > span { flex: 1; }
.catalog-item > small { font-size: var(--font-size-caption); color: var(--gray-500); }
.selected-capabilities { font-size: var(--font-size-ui); }
.selected-capabilities summary {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  position: absolute; inset: auto 0 0; height: 40px; padding-inline: 12px;
  cursor: pointer; list-style: none; color: var(--text-secondary); border-top: 1px solid var(--border-color-light);
}
.selected-capabilities summary::marker { content: ''; }
.selected-capabilities summary::-webkit-details-marker { display: none; }
.selected-capabilities[open] summary svg { transform: rotate(180deg); }
.batch-options { height: var(--list-height); overflow: auto; padding: 0 8px; }
.batch-options .catalog-item { min-width: 0; padding-inline: 2px; }
.batch-row {
  display: grid; grid-template-columns: minmax(0, 1fr) 110px 34px; align-items: center;
  gap: 10px; padding: 6px 0; font-size: var(--font-size-meta);
}
.batch-row > span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.batch-row input[type=number] {
  width: 100%; min-width: 0; border: 1px solid var(--border-color-input);
  border-radius: 7px; padding: 7px; font-size: inherit; background: var(--bg-surface);
}
.batch-row input[type=checkbox] { justify-self: center; accent-color: var(--color-primary); }
.batch-head { position: sticky; top: 0; color: var(--text-tertiary); background: var(--bg-surface); }
.model-attributes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.image-capability { display: flex; align-items: center; gap: 8px; font-size: var(--font-size-ui); margin-top: 14px; }
.image-capability input { accent-color: var(--color-primary); }
.model-setup { padding: 0; width: 860px; max-width: calc(100vw - 40px); height: 700px; max-height: calc(100dvh - 64px); margin: auto; border: 1px solid var(--gray-200); border-radius: 16px; background: var(--gray-0); color: var(--gray-950); box-shadow: 0 24px 90px var(--alpha-00000026); overflow: hidden; }
.model-setup::backdrop { background: var(--alpha-1616164d); }
.setup-header { height: 64px; padding: 14px 24px; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid var(--gray-100); }
.setup-header h2 { font-size: 1.125rem; font-weight: 580; letter-spacing: -.4px; }
.setup-close { border: 0; background: transparent; display: grid; place-items: center; width: 32px; height: 32px; border-radius: 6px; color: var(--gray-600); }
.setup-close:hover { background: var(--gray-100); }
.setup-layout { display: grid; grid-template-columns: 224px minmax(0, 1fr); height: calc(100% - 64px); }
.provider-sidebar { display: flex; flex-direction: column; min-height: 0; padding: 16px 12px 12px; background: var(--gray-0); border-right: 1px solid var(--gray-100); }
.provider-search, .catalog-search { display: flex; gap: 7px; align-items: center; color: var(--gray-500); padding: 9px 10px; border: 1px solid var(--gray-200); border-radius: 7px; background: var(--gray-0); }
.provider-search input, .catalog-search input { width: 100%; min-width: 0; padding: 0; border: 0; outline: 0; background: transparent; font-size: var(--font-size-ui); }
.provider-search:focus-within, .catalog-search:focus-within { border-color: var(--gray-400); }
.provider-list { flex: 1; min-height: 0; overflow: auto; padding: 6px 0 12px; margin-top: 8px; scrollbar-width: thin; }
.provider-group + .provider-group { margin-top: 15px; }
.provider-group h3 { margin: 6px 10px; font-weight: 400; font-size: var(--font-size-caption); color: var(--gray-500); }
.provider-group-count { float: right; font-variant-numeric: tabular-nums; color: var(--gray-400); }
.provider-choice { display: flex; align-items: center; gap: 10px; width: 100%; text-align: left; padding: 8px 10px; border: 1px solid transparent; border-radius: 7px; background: transparent; font-size: var(--font-size-ui); color: var(--gray-700); }
.provider-choice:hover { background: var(--gray-100); }
.provider-choice.selected { background: var(--gray-0); color: var(--gray-950); border-color: var(--gray-200); box-shadow: 0 1px 2px var(--alpha-00000004); }
.provider-mark { display: grid; place-items: center; width: 24px; height: 24px; flex-shrink: 0; }
.provider-mark img, .connection-mark img { object-fit: contain; }
.provider-choice-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.custom-provider { display: flex; align-items: center; gap: 9px; padding: 12px 10px; border: 1px solid var(--gray-200); background: var(--gray-0); border-radius: 7px; font-size: var(--font-size-ui); }
.custom-provider > :last-child { margin-left: auto; color: var(--gray-500); }
.custom-provider.selected { border-color: var(--gray-500); background: var(--gray-100); }
.no-providers { font-size: var(--font-size-ui); padding: 12px; line-height: 1.8; color: var(--gray-500); }
.setup-form { min-height: 0; min-width: 0; display: flex; flex-direction: column; }
.setup-fields { overflow: auto; overscroll-behavior: contain; overflow-anchor: none; flex: 1; min-height: 0; padding: 20px 24px 10px; scrollbar-width: thin; }
.connection-heading { display: flex; gap: 12px; align-items: center; margin-bottom: 10px; }
.connection-mark { display: grid; place-items: center; width: 38px; height: 38px; border: 1px solid var(--gray-100); border-radius: 11px; flex-shrink: 0; }
.connection-heading h3 { font-size: var(--font-size-section); font-weight: 550; }
fieldset { padding: 0; margin: 0 0 18px; border: 0; min-width: 0; }
.setup-field { display: block; font-size: var(--font-size-ui); color: var(--gray-700); margin-top: 13px; }
.setup-field input { display: block; width: 100%; padding: 10px 11px; border: 1px solid var(--gray-200); background: var(--gray-0); border-radius: 7px; font-size: var(--font-size-ui); margin-top: 8px; outline: none; }
.setup-field input:focus { border-color: var(--gray-500); box-shadow: 0 0 0 2px var(--alpha-00000005); }
.setup-field input::placeholder { color: var(--gray-400); }
.catalog-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; font-weight: 550; font-size: var(--font-size-ui); }
.fetch-models { display: flex; align-items: center; gap: 5px; background: var(--gray-0); padding: 7px 9px; border: 1px solid var(--gray-200); border-radius: 6px; font-size: var(--font-size-meta); white-space: nowrap; }
.fetch-models:hover:enabled { background: var(--gray-50); }
.catalog-panel { --list-height: 164px; position: relative; border: 1px solid var(--gray-200); border-radius: 8px; overflow: hidden; margin-top: 12px; }
.catalog-panel.with-batch { padding-bottom: 40px; }
.catalog-search { border: 0; border-bottom: 1px solid var(--gray-100); border-radius: 0; }
.catalog-search span { font-size: var(--font-size-caption); }
.catalog-results { height: var(--list-height); overflow: auto; padding: 4px; scrollbar-width: thin; }
.catalog-item { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; padding: 9px 8px; border: 0; background: transparent; border-radius: 5px; text-align: left; }
.catalog-item:hover, .catalog-item.selected { background: var(--gray-100); }
.catalog-item > span { min-width: 0; }
.catalog-item strong, .catalog-item small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--font-size-meta); font-weight: 400; }
.catalog-item small { font-size: var(--font-size-caption); color: var(--gray-500); margin-top: 4px; }
.catalog-empty { padding: 12px; color: var(--gray-500); font-size: var(--font-size-meta); line-height: 1.6; }
.catalog-error, .setup-error { color: var(--tint-a74933); background: var(--tint-fff7f4); border-radius: 6px; padding: 9px 10px; font-size: var(--font-size-meta); line-height: 1.7; margin-top: 10px; }
.setup-footer { display: flex; align-items: center; justify-content: flex-end; gap: 8px; padding: 14px 24px; border-top: 1px solid var(--gray-100); flex-shrink: 0; }
.setup-error { flex: none; max-height: 20vh; overflow: auto; margin: 0 16px 9px; overflow-wrap: anywhere; }
.provider-back { display: none; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
button:disabled { cursor: default; opacity: .45; }
button:focus-visible, a:focus-visible, summary:focus-visible { outline: 2px solid var(--gray-600); outline-offset: 2px; }
.spinning { animation: setup-spin 1s linear infinite; }
@keyframes setup-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .spinning { animation: none; } }
@media (max-width: 640px) {
  .model-setup { max-width: calc(100vw - 24px); max-height: calc(100dvh - 32px); height: 730px; border-radius: 12px; }
  .setup-header { height: 58px; padding: 12px 16px; }
  .setup-layout { display: flex; height: calc(100% - 58px); }
  .provider-sidebar { flex: 1; border: 0; padding: 12px 16px; }
  .setup-form { display: none; width: 100%; }
  .show-config .provider-sidebar { display: none; }
  .show-config .setup-form { display: flex; }
  .setup-fields { padding: 16px 18px; }
  .provider-back { display: flex; gap: 6px; align-items: center; border: 0; background: transparent; padding: 0; color: var(--gray-500); font-size: var(--font-size-meta); margin-bottom: 22px; }
  .connection-heading { margin-bottom: 6px; }
  .connection-heading h3 { font-size: var(--font-size-reading); }
  .connection-mark { width: 38px; height: 38px; border-radius: 9px; }
  .setup-field input { font-size: max(1rem, var(--font-size-reading)); }
  .setup-footer { padding: 14px 18px; }
  .setup-footer .cancel-btn { margin-left: auto; }
  .model-attributes { grid-template-columns: minmax(0, 1fr); gap: 0; }
  .catalog-toolbar { flex-wrap: wrap; }
}
</style>
