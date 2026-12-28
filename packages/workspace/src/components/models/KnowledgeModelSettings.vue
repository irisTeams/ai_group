<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '@/api'
import type { EmbeddingConfig, RerankConfig } from '@/types'
import { useConfirmDialog } from '@/composables/useConfirmDialog'
import { useToast } from '@/composables/useToast'
import SettingsFormDialog from '@/components/ui/SettingsFormDialog.vue'
import Icon from '@/components/ui/Icon.vue'

type Kind = 'embedding' | 'rerank'
type Config = EmbeddingConfig | RerankConfig
const { confirmAction } = useConfirmDialog()
const { showToast } = useToast()
const items = ref<Record<Kind, Config[]>>({ embedding: [], rerank: [] })
const loading = ref<Record<Kind, boolean>>({ embedding: false, rerank: false })
const errors = ref<Record<Kind, string>>({ embedding: '', rerank: '' })
const pending = ref<Partial<Record<Kind, string>>>({})
const versions = { embedding: 0, rerank: 0 }
const saving = ref(false)
const formError = ref('')
const editing = ref<{ kind: Kind; id?: string; endpoint?: string; hasKey?: boolean }>()
const form = ref({ name: '', model_name: '', api_base: '', api_key: '', dimension: 4096 })
const groups = [
  { kind: 'embedding', label: '语义搜索', type: '向量模型', icon: 'database', description: '按含义查找资料。更换模型后，请重新处理已有文档。' },
  { kind: 'rerank', label: '结果排序', type: '重排模型', icon: 'rank', description: '把更相关的段落排在前面。' },
] as const
const formTitle = computed(() => `${editing.value?.id ? '编辑' : '添加'}${editing.value?.kind === 'embedding' ? '向量模型' : '重排模型'}`)
const endpointChanged = computed(() => !!editing.value?.id && form.value.api_base.trim().replace(/\/+$/, '') !== editing.value.endpoint)
const effective = computed(() => {
  const current = (list: Config[]) => list.find(item => item.enabled && item.is_default)?.id || list.find(item => item.enabled)?.id
  return { embedding: current(items.value.embedding), rerank: current(items.value.rerank) }
})

async function load(kind: Kind) {
  const version = ++versions[kind]
  loading.value[kind] = true
  errors.value[kind] = ''
  try {
    const result = await (kind === 'embedding' ? api.listEmbeddingConfigs() : api.listRerankConfigs())
    if (version === versions[kind]) items.value[kind] = result
  } catch (cause) {
    if (version === versions[kind]) errors.value[kind] = cause instanceof Error ? cause.message : '加载失败，请重试'
  } finally {
    if (version === versions[kind]) loading.value[kind] = false
  }
}
async function refresh() {
  await Promise.all(groups.map(group => load(group.kind)))
}
function start(kind: Kind, config?: Config) {
  editing.value = { kind, id: config?.id, endpoint: config?.api_base.trim().replace(/\/+$/, ''), hasKey: config?.has_api_key }
  form.value = { name: config?.name || '', model_name: config?.model_name || '', api_base: config?.api_base || '',
    api_key: '', dimension: config && 'dimension' in config ? config.dimension : 4096 }
  formError.value = ''
}
function close() {
  editing.value = undefined
  form.value.api_key = ''
  formError.value = ''
}
async function save() {
  if (!editing.value || saving.value) return
  saving.value = true
  formError.value = ''
  const { kind, id } = editing.value
  const body = { name: form.value.name.trim(), model_name: form.value.model_name.trim(), api_base: form.value.api_base.trim(),
    api_key: form.value.api_key.trim(), provider: 'openai', icon: kind === 'embedding' ? 'database' : 'rank', color: '#777777' }
  try {
    if (kind === 'embedding') {
      const data = { ...body, dimension: form.value.dimension }
      if (id) await api.updateEmbeddingConfig(id, data)
      else await api.createEmbeddingConfig(data)
    } else if (id) await api.updateRerankConfig(id, body)
    else await api.createRerankConfig(body)
    showToast('模型已保存', 'success')
    close()
    await load(kind)
  } catch (cause) { formError.value = cause instanceof Error ? cause.message : '保存失败，请重试' }
  finally { saving.value = false }
}
async function change(kind: Kind, action: 'toggle' | 'default', config: Config) {
  if (pending.value[kind]) return
  if (config.has_api_key === false && (!config.enabled || action === 'default')) {
    start(kind, config)
    formError.value = '请先填写 API 密钥。'
    return
  }
  const id = config.id
  pending.value[kind] = id
  errors.value[kind] = ''
  try {
    if (kind === 'embedding') await (action === 'toggle' ? api.toggleEmbeddingConfig(id) : api.setDefaultEmbeddingConfig(id))
    else await (action === 'toggle' ? api.toggleRerankConfig(id) : api.setDefaultRerankConfig(id))
    await load(kind)
  } catch (cause) {
    showToast(cause instanceof Error ? cause.message : '操作失败，请重试', 'error')
  } finally { delete pending.value[kind] }
}
async function remove(kind: Kind, config: Config) {
  await confirmAction({ title: '删除知识库模型？', description: `删除「${config.name}」的连接，原始文档会保留。`, confirmLabel: '删除配置',
    action: async () => {
      if (kind === 'embedding') await api.deleteEmbeddingConfig(config.id)
      else await api.deleteRerankConfig(config.id)
      items.value[kind] = items.value[kind].filter(item => item.id !== config.id)
      await load(kind)
    },
  })
}
onMounted(refresh)
defineExpose({ refresh })
</script>

<template>
  <div class="knowledge-model-settings">
    <section v-for="group in groups" :key="group.kind" class="knowledge-model-group" :aria-label="group.label"
      :aria-busy="loading[group.kind] || !!pending[group.kind]">
      <header>
        <div class="group-title">
          <Icon :name="group.icon" :size="20" />
          <div><h2 :title="group.type">{{ group.label }}</h2><p>{{ group.description }}</p></div>
        </div>
        <button type="button" class="add-btn" aria-haspopup="dialog" :aria-label="'添加' + group.type" @click="start(group.kind)">
          <Icon name="plus" :size="14" />添加模型
        </button>
      </header>
      <p v-if="errors[group.kind]" class="connection-error" role="alert">
        {{ errors[group.kind] }} <button type="button" @click="load(group.kind)">重试</button>
      </p>
      <ul v-if="items[group.kind].length" class="knowledge-model-list">
        <li v-for="config in items[group.kind]" :key="config.id" :class="{ disabled: !config.enabled }"
          :aria-busy="pending[group.kind] === config.id">
          <div class="connection-info">
            <div>
              <strong>{{ config.name }}</strong>
              <span v-if="effective[group.kind] === config.id" class="active-badge">当前使用</span>
              <span v-else-if="!config.enabled" class="inactive-badge">{{ config.has_api_key === false ? '缺少密钥' : '已停用' }}</span>
            </div>
            <p :title="config.api_base">{{ config.model_name }}<template v-if="'dimension' in config"> · {{ config.dimension }} 维</template></p>
          </div>
          <div class="connection-actions">
            <button v-if="effective[group.kind] !== config.id" type="button" :disabled="!!pending[group.kind]"
              :aria-label="'将 ' + config.name + ' 设为默认'" @click="change(group.kind, 'default', config)">设为默认</button>
            <button type="button" title="编辑" aria-haspopup="dialog" :disabled="pending[group.kind] === config.id"
              :aria-label="'编辑 ' + config.name" @click="start(group.kind, config)"><Icon name="edit" :size="16" /></button>
            <button type="button" role="switch" :aria-label="'启用 ' + config.name" :aria-checked="config.enabled" class="connection-switch"
              :disabled="!!pending[group.kind]" @click="change(group.kind, 'toggle', config)"><span /></button>
            <button type="button" title="删除" :disabled="pending[group.kind] === config.id" :aria-label="'删除 ' + config.name"
              @click="remove(group.kind, config)"><Icon name="trash" :size="16" /></button>
          </div>
        </li>
      </ul>
      <p v-else-if="!errors[group.kind]" class="empty-connection" role="status">
        {{ loading[group.kind] ? '正在加载…' : group.kind === 'embedding' ? '当前按关键词搜索' : '当前使用默认顺序' }}
      </p>
    </section>
    <SettingsFormDialog v-if="editing" :title="formTitle" :busy="saving" @close="close">
      <form class="knowledge-model-form" :aria-label="formTitle" @submit.prevent="save">
        <fieldset :disabled="saving">
          <label>显示名称<input v-model="form.name" class="form-input" maxlength="100" placeholder="方便辨认的名称" required /></label>
          <label>模型 ID<input v-model="form.model_name" class="form-input" maxlength="200"
            :placeholder="editing.kind === 'embedding' ? 'qwen3-embedding-8b' : 'qwen3-reranker-8b'" required /></label>
          <label class="full-width" :title="editing.kind === 'embedding' ? '地址需支持 /embeddings' : '地址需支持 /rerank'">API 地址
            <input v-model="form.api_base" class="form-input" type="url" maxlength="512" placeholder="https://api.example.com/v1" required />
          </label>
          <label :class="{ 'full-width': editing.kind === 'rerank' }">API 密钥
            <input v-model="form.api_key" class="form-input" type="password" autocomplete="new-password" maxlength="512"
              :placeholder="editing.hasKey && !endpointChanged ? '留空保留原密钥' : '粘贴密钥'" :required="!editing.hasKey || endpointChanged" />
          </label>
          <label v-if="editing.kind === 'embedding'" title="请填写服务商标注的输出维度">向量维度
            <input v-model.number="form.dimension" class="form-input" type="number" min="1" max="8192" required />
          </label>
        </fieldset>
        <p v-if="endpointChanged && !form.api_key" class="form-hint">地址已更换，请重新填写密钥。</p>
        <p v-if="formError" class="form-error" role="alert">{{ formError }}</p>
        <div class="form-actions">
          <button type="button" class="cancel-btn" :disabled="saving" @click="close">取消</button>
          <button type="submit" class="submit-btn" :disabled="saving">{{ saving ? '保存中…' : '保存配置' }}</button>
        </div>
      </form>
    </SettingsFormDialog>
  </div>
</template>

<style scoped>
.knowledge-model-settings { display: grid; grid-template-columns: minmax(0, 1fr); gap: 18px; }
.knowledge-model-group { border: 1px solid var(--gray-200); border-radius: 12px; background: var(--gray-0); overflow: hidden; }
.knowledge-model-group > header { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 18px 20px; }
.group-title { display: flex; align-items: center; gap: 12px; }
.group-title > svg { flex-shrink: 0; }
h2 { font-size: var(--font-size-reading); font-weight: 600; }
.group-title p { color: var(--text-tertiary); font-size: var(--font-size-ui); margin-top: 6px; line-height: 1.6; }
.add-btn { white-space: nowrap; flex-shrink: 0; }
.knowledge-model-form .form-hint { margin-top: 12px; }
fieldset { border: 0; padding: 0; min-width: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
fieldset label { display: grid; gap: 8px; font-size: var(--font-size-ui); min-width: 0; }
.form-input { width: 100%; min-width: 0; background: var(--gray-0); }
.full-width { grid-column: 1 / -1; }
.knowledge-model-list { list-style: none; padding: 0 24px; margin: 0; }
.knowledge-model-list li { display: flex; align-items: center; gap: 16px; padding: 14px 0; border-top: 1px solid var(--gray-100); }
.connection-info { flex: 1; min-width: 0; }
.connection-info > div { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.connection-info strong { font-size: var(--font-size-body); overflow-wrap: anywhere; }
.connection-info p { color: var(--gray-600); font-size: var(--font-size-ui); margin-top: 6px; overflow-wrap: anywhere; }
.active-badge, .inactive-badge { font-size: var(--font-size-caption); border-radius: 4px; background: var(--gray-100); padding: 3px 6px; }
.inactive-badge { color: var(--text-tertiary); }
.disabled .connection-info { opacity: .55; }
.connection-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; position: relative; }
.knowledge-model-list li[aria-busy=true] .connection-actions::before {
  content: ''; position: absolute; right: calc(100% + 2px); width: 12px; height: 12px;
  border: 2px solid var(--gray-200); border-top-color: var(--color-accent); border-radius: 50%;
  box-sizing: border-box; animation: spin .8s linear infinite, show-progress .1s .18s backwards;
}
@keyframes show-progress { from { opacity: 0; } }
.connection-actions button { border: 0; background: transparent; color: var(--gray-600); display: inline-flex; align-items: center; justify-content: center; min-height: 32px; min-width: 28px; border-radius: 5px; font-size: var(--font-size-meta); }
.connection-actions button:hover { background: var(--gray-100); color: var(--gray-950); }
.connection-actions .connection-switch { min-height: 18px; width: 30px; padding: 3px; border-radius: 12px; background: var(--gray-300); justify-content: flex-start; }
.connection-switch span { height: 12px; width: 12px; border-radius: 50%; background: var(--gray-0); }
.connection-actions .connection-switch[aria-checked=true] { background: var(--gray-800); justify-content: flex-end; }
.empty-connection { padding: 0 24px 24px; color: var(--text-tertiary); font-size: var(--font-size-ui); line-height: 1.7; }
.connection-error { color: var(--tint-a74933); font-size: var(--font-size-ui); line-height: 1.8; padding: 0 18px 16px; overflow-wrap: anywhere; }
.connection-error button { margin-left: 8px; background: none; border: 0; text-decoration: underline; }
button:disabled { opacity: 1; cursor: progress; }
button:focus-visible { outline: 2px solid var(--gray-600); outline-offset: 3px; }
@media (max-width: 640px) {
  .knowledge-model-group > header { flex-wrap: wrap; padding: 18px 16px; }
  fieldset { grid-template-columns: 1fr; }
  .knowledge-model-list { padding: 0 16px; }
  .knowledge-model-list li { flex-wrap: wrap; gap: 10px; }
  .connection-info { flex-basis: 100%; }
  .connection-actions { margin-left: auto; flex-wrap: wrap; max-width: 100%; }
  .connection-actions button:not(.connection-switch) { min-height: 40px; min-width: 36px; }
  .empty-connection { padding: 0 16px 18px; }
}
</style>
