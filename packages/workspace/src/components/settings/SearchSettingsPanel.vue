<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, ApiError } from '@/api'
import { useSettingsRefresh } from '@/composables/useSharedSettings'
import type { SearchSettingsInput } from '@/types'
import Icon from '@/components/ui/Icon.vue'

type Settings = Awaited<ReturnType<typeof api.getSearchSettings>>
const saved = ref<Settings>()
let version = 0
let reading = false
const enabled = ref(false)
const key = ref('')
const clear = ref(false)
const busy = ref<'load' | 'save' | 'test' | null>('load')
const error = ref('')
const notice = ref('')
const hasKey = computed(() => !!key.value.trim() || (!!saved.value?.has_api_key && !clear.value))
const dirty = computed(() => !!saved.value && (enabled.value !== saved.value.deepseek_enabled || !!key.value.trim() || clear.value))
const placeholder = computed(() => clear.value ? '保存后移除密钥' : saved.value?.has_api_key ? '已保存，输入以替换' : '输入 API 密钥')

function payload(): SearchSettingsInput {
  const settings: SearchSettingsInput = { deepseek_enabled: enabled.value }
  if (key.value.trim()) settings.api_key = key.value.trim()
  else if (clear.value) settings.clear_api_key = true
  return settings
}
function restore(value: Settings) {
  saved.value = value
  enabled.value = value.deepseek_enabled
  clear.value = false
  key.value = ''
}
function toggleClear() {
  if (!saved.value) return
  if (clear.value) restore(saved.value)
  else { clear.value = true; enabled.value = false; key.value = '' }
}
watch([key, enabled, clear], () => { error.value = notice.value = '' }, { flush: 'sync' })
async function load() {
  if (reading || dirty.value || (busy.value && busy.value !== 'load')) return
  reading = true
  const id = ++version
  if (!saved.value) { busy.value = 'load'; error.value = '' }
  try {
    const latest = await api.getSearchSettings()
    if (id !== version || dirty.value) return
    if (latest.etag !== saved.value?.etag || latest.has_api_key !== saved.value?.has_api_key) {
      notice.value = error.value = ''
    }
    restore(latest)
  } catch { if (!saved.value) error.value = '搜索设置加载失败' }
  finally {
    reading = false
    if (busy.value === 'load') busy.value = null
  }
}
async function failed(cause: unknown, fallback: string) {
  if (!(cause instanceof ApiError) || cause.status !== 412) {
    error.value = cause instanceof Error ? cause.message : fallback
    return
  }
  // Never replay a test, a key deletion or an enable action against another
  // window's new configuration. A typed replacement stays private in this form.
  try {
    const draft = key.value
    restore(await api.getSearchSettings())
    key.value = draft
    error.value = '其他窗口已修改搜索设置，请核对后重试。'
  } catch { error.value = '搜索设置已更改，暂时无法读取，请稍后重试。' }
}
async function save() {
  if (busy.value || !dirty.value || (enabled.value && !hasKey.value)) return
  version++
  busy.value = 'save'
  notice.value = error.value = ''
  try {
    restore(await api.saveSearchSettings(payload(), saved.value?.etag))
    notice.value = '设置已保存'
  } catch (e) { await failed(e, '保存失败，请重试') }
  finally { busy.value = null }
}
async function test() {
  if (busy.value || !hasKey.value) return
  version++
  busy.value = 'test'
  notice.value = error.value = ''
  try {
    const result = await api.testSearchSettings(payload(), 'DeepSeek', saved.value?.etag)
    notice.value = result.status === 'ok' ? '连接成功' : '连接成功，暂无结果'
  } catch (e) { await failed(e, '测试失败，请重试') }
  finally { busy.value = null }
}
useSettingsRefresh(load)
</script>

<template>
  <section class="research-settings settings-surface">
    <form v-if="saved || busy === 'load'" @submit.prevent="save" :inert="busy === 'load'" :aria-busy="!!busy">
      <fieldset :disabled="!!busy">
        <header class="settings-surface-head">
          <h2><img src="/logos/deepseek.svg" width="20" height="20" alt="" />DeepSeek 备用搜索</h2>
          <button type="button" class="toggle-switch" :class="{ on: enabled, pending: !saved }" role="switch"
            aria-label="DeepSeek 备用搜索" title="常规搜索不可用时使用 DeepSeek" :disabled="clear"
            :aria-checked="enabled" @click="enabled = !enabled"><span class="toggle-knob" /></button>
        </header>
        <label class="form-label" for="deepseek-key">API 密钥</label>
        <div class="key-line">
          <input id="deepseek-key" v-model="key" class="form-input" type="password" autocomplete="new-password"
            aria-label="DeepSeek API 密钥" :placeholder="saved ? placeholder : ''" :disabled="clear" :required="enabled && !hasKey"
            spellcheck="false" autocapitalize="none" />
          <button v-if="saved?.has_api_key" type="button" class="icon-button" :title="clear ? '撤销移除' : '移除已保存的密钥'"
            :aria-label="clear ? '撤销移除' : '移除已保存的密钥'" @click="toggleClear"><Icon :name="clear ? 'refresh' : 'trash'" :size="17" /></button>
        </div>
      </fieldset>
      <div class="feedback">
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        <span v-else role="status">{{ notice }}</span>
      </div>
      <footer>
        <button class="cancel-btn" type="button" :disabled="!!busy || !hasKey" title="向 DeepSeek 发送一次测试搜索，可能计费" @click="test">
          {{ busy === 'test' ? '测试中…' : '测试搜索' }}
        </button>
        <button class="submit-btn" :disabled="!!busy || !dirty || (enabled && !hasKey)">{{ busy === 'save' ? '保存中…' : '保存设置' }}</button>
      </footer>
    </form>
    <div v-else class="feedback" role="alert">{{ error }} <button class="cancel-btn" @click="load">重新加载</button></div>
  </section>
</template>

<style scoped>
.toggle-switch.pending { visibility: hidden; }
fieldset { border: 0; padding: 0; min-width: 0; }
header, footer, h2, .key-line { display: flex; align-items: center; gap: 10px; }
header { justify-content: space-between; }
.key-line { position: relative; margin-top: 8px; }
.key-line input { min-width: 0; padding-right: 42px; }
.key-line button { position: absolute; right: 6px; }
.feedback { min-height: 2.5rem; padding: 8px 0; color: var(--text-tertiary); font-size: var(--font-size-ui); line-height: 1.6; overflow-wrap: anywhere; }
.feedback .form-error { padding: 0; }
footer { justify-content: flex-end; }
footer button { min-width: calc(4em + 32px); }
fieldset:disabled button:not([disabled]) { opacity: 1; }
@media(max-width:480px) { footer button { flex: 1; } }
</style>
