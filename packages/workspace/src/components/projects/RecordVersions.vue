<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { projectApi } from '@/api/projects'
import type { RecordRevision } from '@/types/projects'
import SettingsFormDialog from '@/components/ui/SettingsFormDialog.vue'

const props = defineProps<{ kind: 'memory' | 'project' | 'decision'; id: string; version: number }>()
const emit = defineEmits<{ close: []; restored: [] }>()
const items = ref<RecordRevision[]>([])
const selected = ref(0)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const current = computed(() => items.value[selected.value])
const fields = computed(() => {
  const record = current.value?.snapshot || {}
  const labels: Record<string, string> = {
    name: '名称', topic: '主题', content: '内容', goal: '目标', background: '背景', constraints: '限制条件',
    options: '备选方案', unknowns: '待确认', deadline: '期限', title: '决策名称', choice: '最终选择', rationale: '理由',
    alternatives: '其他方案', objections: '反对意见与风险', review_condition: '复盘条件', review_date: '复盘日期',
  }
  const values = { ...record, ...(record.profile as Record<string, unknown> || {}) }
  const result = Object.entries(labels).filter(([key]) => values[key]).map(([key, label]) => ({ label, value: String(values[key]) }))
  if (props.kind === 'project') {
    const models = Array.isArray(record.allowed_model_ids) ? record.allowed_model_ids.length : 0
    const bases = Array.isArray(record.knowledge_base_ids) ? record.knowledge_base_ids.length : 0
    result.push({ label: '项目设置', value: [
      record.archived ? '已归档' : '使用中', record.include_personal ? '使用个人记忆' : '仅项目记忆',
      record.allow_web_search ? '允许联网' : '禁止联网', models ? models + ' 个指定模型' : '全部启用模型', bases + ' 个知识库',
    ].join(' · ') })
  }
  if (Array.isArray(record.milestones) && record.milestones.length) {
    result.push({ label: '里程碑', value: record.milestones.map(item => [item.title, item.progress, item.due_date].filter(Boolean).join(' · ')).join('\n') })
  }
  return result
})
let revision = 0
async function load() {
  const request = ++revision
  loading.value = true
  error.value = ''
  items.value = []
  selected.value = 0
  try {
    const result = await projectApi.versions(props.kind, props.id)
    if (revision === request) items.value = result.items
  } catch (e) {
    if (revision === request) error.value = e instanceof Error ? e.message : '版本加载失败'
  } finally {
    if (revision === request) loading.value = false
  }
}
async function restore() {
  if (busy.value || !current.value || current.value.version === props.version) return
  const request = revision
  busy.value = true
  error.value = ''
  try {
    await projectApi.restore(props.kind, props.id, props.version, current.value.version)
    if (request !== revision) return
    emit('restored')
    emit('close')
  } catch (e) {
    if (request === revision) error.value = e instanceof Error ? e.message : '恢复失败，请重试'
  } finally { busy.value = false }
}
watch(() => [props.kind, props.id], load, { immediate: true })
</script>

<template>
  <SettingsFormDialog title="版本记录" width="760px" :busy="busy" @close="emit('close')">
    <div class="version-layout" :aria-busy="loading">
      <nav v-if="items.length" aria-label="选择版本">
        <button v-for="(item, index) in items" :key="item.version" :aria-pressed="selected === index"
          :disabled="busy" @click="selected = index; error = ''">
          <strong>第 {{ item.version }} 版{{ item.version === version ? ' · 当前' : '' }}</strong>
          <time :datetime="item.created_at">{{ new Date(item.created_at).toLocaleString('zh-CN') }}</time>
          <small>{{ item.reason }}</small>
        </button>
      </nav>
      <div v-if="current" :key="current.version" class="version-content" tabindex="0">
        <dl>
          <template v-for="field in fields" :key="field.label">
            <dt>{{ field.label }}</dt><dd>{{ field.value }}</dd>
          </template>
        </dl>
      </div>
      <p v-else-if="!error" class="version-state" role="status">{{ loading ? '正在读取版本…' : '暂无历史版本' }}</p>
      <p v-else class="version-state form-error" role="alert">{{ error }} <button class="cancel-btn" @click="load">重试</button></p>
    </div>
    <p v-if="error && current" class="form-error" role="alert">{{ error }}</p>
    <div class="version-actions">
      <p class="form-hint">{{ kind === 'memory' ? '恢复后需重新确认，确认前不会使用。' : '恢复会生成新版本，保留原有记录。' }}</p>
      <button class="cancel-btn" :disabled="busy" @click="emit('close')">关闭</button>
      <button class="submit-btn" :disabled="busy || !current || current.version === version" @click="restore">
        {{ busy ? '正在恢复…' : '恢复此版本' }}
      </button>
    </div>
  </SettingsFormDialog>
</template>

<style scoped>
.version-layout { display: grid; grid-template-columns: 176px minmax(0, 1fr); gap: 20px; height: clamp(180px, calc(100dvh - 285px), 420px); }
.version-content, nav { overflow: auto; overscroll-behavior: contain; }
.version-content { padding: 0 6px; }
.version-state { grid-column: 1 / -1; align-self: center; justify-self: center; font-size: var(--font-size-ui); }
nav button { display: grid; text-align: left; width: 100%; gap: 5px; padding: 10px; border: 1px solid transparent; border-radius: 8px; background: transparent; }
nav button:hover { background: var(--gray-50); }
nav button[aria-pressed=true] { border-color: var(--border-color); background: var(--gray-100); }
nav strong { font-size: var(--font-size-ui); font-weight: 550; }
nav time, nav small, dt { font-size: var(--font-size-meta); color: var(--text-tertiary); }
dt { margin-bottom: 5px; }
dd { white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--font-size-body); line-height: 1.7; margin: 0 0 18px; }
.version-actions { display: flex; gap: 8px; align-items: center; justify-content: flex-end; flex-wrap: wrap; margin-top: 14px; }
.version-actions p { margin-right: auto; flex: 1 1 165px; }
@media (max-width: 600px) {
  .version-layout { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto 1fr; gap: 12px; }
  nav { display: flex; gap: 6px; }
  nav button { flex: 0 0 auto; max-width: 90%; }
  .version-actions p { flex-basis: 100%; }
}
</style>
