<script setup lang="ts">
import { projectApi } from '@/api/projects'
import { useProjects } from '@/composables/useProjects'
import { useSharedSettings } from '@/composables/useSharedSettings'
import Icon from '@/components/ui/Icon.vue'
import type { MemorySettings } from '@/types/projects'

const { memorySettings, refreshMemorySettings, applyMemorySettings, openMemoryBoard } = useProjects()
const { form, initial, loading, saving, dirty, error, notice, load, save } = useSharedSettings<MemorySettings>(
  { enabled: true, recall_history: true, suggest_after_run: true, ...memorySettings.value },
  () => refreshMemorySettings(true),
  async patch => {
    const saved = await projectApi.saveSettings(patch)
    applyMemorySettings(saved)
    return saved
  },
  '记忆设置已保存',
)
const options: { key: keyof MemorySettings; title: string; detail: string }[] = [
  { key: 'enabled', title: '使用长期记忆', detail: '关闭后停止提取和使用记忆，保留已有记录。' },
  { key: 'suggest_after_run', title: '自动记录偏好', detail: '称呼、职业等可在本机提取。其他偏好可能调用一次当前模型或汇总模型。' },
  { key: 'recall_history', title: '查找相关项目对话', detail: '仅检索同一项目内开启记忆时的会话原文。' },
]
</script>

<template>
  <section class="memory-settings settings-surface">
    <header class="settings-surface-head">
      <div>
        <h2>长期记忆</h2>
      </div>
      <button type="button" class="cancel-btn" @click="openMemoryBoard()">
        管理个人记忆<Icon name="arrow-up-right" :size="14" />
      </button>
    </header>
    <form v-if="loading || initial" :aria-busy="loading || saving" :inert="loading" @submit.prevent="save">
      <label v-for="option in options" :key="option.key" class="memory-setting">
        <strong :title="option.detail">{{ option.title }}</strong>
        <button type="button" class="toggle-switch" :class="{ on: form[option.key], pending: loading && !memorySettings }" role="switch"
          :aria-label="option.title" :aria-description="option.detail" :aria-checked="form[option.key]"
          :disabled="loading || saving || (option.key !== 'enabled' && !form.enabled)"
          @click="form[option.key] = !form[option.key]">
          <span class="toggle-knob" />
        </button>
      </label>
      <aside class="privacy-note">
        <Icon name="info" :size="16" />
        <p>相关记忆会发送给参与模型，自动记录可能额外调用一次模型。</p>
      </aside>
      <div class="form-actions">
        <span class="form-hint" role="status">{{ dirty ? '' : notice }}</span>
        <button class="submit-btn" :disabled="loading || saving || !dirty">{{ saving ? '正在保存…' : '保存记忆设置' }}</button>
      </div>
    </form>
    <p v-if="error" class="form-error" role="alert">
      {{ error }} <button v-if="!initial" type="button" class="cancel-btn" @click="load">重新读取</button>
    </p>
  </section>
</template>

<style scoped>
.memory-settings { margin-top: 24px; }
.settings-surface-head { display: flex; align-items: center; justify-content: space-between; gap: 14px; }
.settings-surface-head .cancel-btn { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
.memory-setting { display: flex; align-items: center; gap: 28px; justify-content: space-between; padding: 20px 0; border-bottom: 1px solid var(--border-color-light); }
.toggle-switch.pending { visibility: hidden; }
.memory-setting:first-child { padding-top: 0; }
.memory-setting:last-of-type { border-bottom: 0; }
.memory-setting strong { display: block; font-size: var(--font-size-body); font-weight: 550; }
.privacy-note { font-size: var(--font-size-ui); line-height: 1.8; color: var(--text-tertiary); }

.privacy-note { display: flex; align-items: flex-start; gap: 9px; padding: 12px 14px; border-radius: 9px; background: var(--bg-surface-hover); }
.privacy-note .ui-icon { margin-top: 2px; }
.form-actions { margin-top: 22px; justify-content: space-between; }
@media(max-width: 767px) {
  .settings-surface-head { gap: 8px; flex-wrap: wrap; }
  .memory-setting { gap: 20px; }

}
</style>
