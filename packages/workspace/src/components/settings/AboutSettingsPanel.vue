<script setup lang="ts">
import { formatBytes } from '@/utils/attachmentFiles'
import { computed, onMounted, ref } from 'vue'
import { useDesktop } from '@/composables/useDesktop'
import type { DesktopAbout, DesktopStorageUsage, DirectoryUsage } from '@/types/desktop'
import Icon from '@/components/ui/Icon.vue'

const { isDesktop, bridge, desktopState } = useDesktop()
const about = ref<DesktopAbout>()
const usage = ref<DesktopStorageUsage>()
const browserBytes = ref<number | null>(null)
const loading = ref(false)
const error = ref('')
const folderError = ref('')
const opening = ref('')
const origin = window.location.origin
const version = computed(() => isDesktop ? about.value?.version || desktopState.version : __APP_VERSION__)
const platform = computed(() => {
  if (!about.value) return '读取中'
  const names: Record<string, string> = { win32: 'Windows', darwin: 'macOS', linux: 'Linux' }
  return `${names[about.value.platform] || about.value.platform} · ${about.value.arch}`
})

function sizeLabel(value?: DirectoryUsage | null) {
  if (loading.value) return '正在统计…'
  if (!value || value.bytes === null) return '暂不可用'
  return `${value.status === 'partial' ? '至少 ' : ''}${formatBytes(value.bytes)}`
}
const partial = computed(() => usage.value?.installation?.status === 'partial' || usage.value?.data.status === 'partial')

async function withTimeout<T>(promise: Promise<T>): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    return await Promise.race([promise, new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new Error('timeout')), 12000)
    })])
  } finally { clearTimeout(timer) }
}

async function refresh() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  usage.value = undefined
  browserBytes.value = null
  try {
    if (isDesktop) {
      if (!bridge?.getAbout || !bridge.getStorageUsage) {
        error.value = '当前桌面运行环境不支持读取这些信息，请更新桌面应用。'
        return
      }
      about.value = await withTimeout(bridge.getAbout())
      usage.value = await withTimeout(bridge.getStorageUsage())
      if (usage.value.data.status === 'unavailable' || usage.value.installation?.status === 'unavailable') {
        error.value = '部分目录暂时无法统计，可稍后刷新。'
      }
    } else if (navigator.storage?.estimate) {
      const estimate = await withTimeout(navigator.storage.estimate())
      if (typeof estimate.usage === 'number' && Number.isFinite(estimate.usage) && estimate.usage >= 0) browserBytes.value = estimate.usage
    }
  } catch {
    error.value = '暂时无法读取信息，请稍后刷新。'
  } finally { loading.value = false }
}

async function openFolder(folder: 'installation' | 'data') {
  if (opening.value) return
  folderError.value = ''
  opening.value = folder
  try {
    if (!bridge?.openAboutFolder || await bridge.openAboutFolder(folder)) folderError.value = '文件夹暂时无法打开，请稍后重试。'
  } catch { folderError.value = '文件夹暂时无法打开，请稍后重试。' }
  finally { opening.value = '' }
}

onMounted(() => { void refresh() })
</script>

<template>
  <section class="settings-surface about-settings" aria-label="应用信息">
    <header class="about-brand">
      <img src="/brand/ai-group.png" width="48" height="48" alt="" />
      <div><h2>AI Group</h2><p>当前版本 <span class="about-version">{{ version ? `v${version}` : '暂不可用' }}</span></p></div>
      <span class="about-edition">{{ isDesktop ? (about?.packaged === false ? '桌面开发版' : '桌面版') : '网页版' }}</span>
    </header>

    <dl class="about-details">
      <div v-if="isDesktop" class="about-row">
        <dt>运行环境</dt><dd>{{ about ? platform : loading ? '读取中…' : '暂不可用' }}</dd>
      </div>
      <div v-else class="about-row"><dt>访问地址</dt><dd class="about-path">{{ origin }}</dd></div>
      <div v-if="isDesktop" class="about-row">
        <dt>{{ about?.packaged === false ? '开发目录' : '安装位置' }}</dt>
        <dd class="about-location">
          <span class="about-path">{{ about?.installationPath || (loading ? '读取中…' : '暂不可用') }}</span>
          <button v-if="about && bridge?.openAboutFolder" class="about-folder" :disabled="!!opening" :aria-label="about.packaged ? '打开安装目录' : '打开开发目录'" @click="openFolder('installation')"><Icon name="folder" :size="16" />打开</button>
        </dd>
      </div>
      <div v-if="isDesktop" class="about-row">
        <dt>数据位置</dt>
        <dd class="about-location">
          <span class="about-path">{{ about?.dataPath || (loading ? '读取中…' : '暂不可用') }}</span>
          <button v-if="about && bridge?.openAboutFolder" class="about-folder" :disabled="!!opening" aria-label="打开应用数据目录" @click="openFolder('data')"><Icon name="folder" :size="16" />打开</button>
        </dd>
      </div>
    </dl>
    <p v-if="folderError" class="about-error" role="alert">{{ folderError }}</p>

    <section class="about-storage" aria-labelledby="about-storage-heading" :aria-busy="loading">
      <header class="about-section-head">
        <h3 id="about-storage-heading">占用空间</h3>
        <button class="about-refresh" :disabled="loading" aria-label="刷新占用空间" @click="refresh"><Icon name="refresh" :size="15" />{{ loading ? '统计中' : '刷新' }}</button>
      </header>
      <dl class="about-sizes" :class="{ 'web-storage': !isDesktop }" aria-live="polite">
        <div v-if="isDesktop"><dt>应用文件</dt><dd :class="{ 'size-unavailable': about?.packaged === false }">{{ about?.packaged === false ? '开发环境不统计' : sizeLabel(usage?.installation) }}</dd><dd class="size-caption">应用与内置运行组件</dd></div>
        <div v-if="isDesktop"><dt>本地数据</dt><dd>{{ sizeLabel(usage?.data) }}</dd><dd class="size-caption">会话、附件、配置与缓存</dd></div>
        <div v-else><dt>浏览器存储</dt><dd>{{ loading ? '正在统计…' : browserBytes === null ? '浏览器未提供' : `约 ${formatBytes(browserBytes)}` }}</dd><dd class="size-caption">仅统计当前站点，不含工作区数据</dd></div>
      </dl>
      <p v-if="error" class="about-error" role="alert">{{ error }}</p>
      <p v-else-if="partial && !loading" class="about-note" role="status">部分文件未能计入。</p>
    </section>

    <details v-if="about" class="about-runtime">
      <summary>运行组件</summary>
      <dl><div><dt>Electron</dt><dd>{{ about.electron }}</dd></div><div><dt>Chromium</dt><dd>{{ about.chromium }}</dd></div></dl>
    </details>
  </section>
</template>

<style scoped>
.about-brand { display: flex; align-items: center; gap: 14px; padding-bottom: 26px; }
.about-brand img { flex-shrink: 0; border-radius: 12px; }
.about-brand h2 { font-size: 1.3125rem; font-weight: 600; letter-spacing: -.5px; }
.about-brand p { margin-top: 6px; color: var(--text-tertiary); font-size: var(--font-size-ui); }
.about-version { margin-left: 5px; color: var(--text-secondary); font-variant-numeric: tabular-nums; }
.about-edition { margin-left: auto; padding: 5px 9px; border-radius: 6px; background: var(--bg-hover); color: var(--text-secondary); font-size: var(--font-size-meta); white-space: nowrap; }
.about-row { display: grid; grid-template-columns: 92px minmax(0, 1fr); align-items: baseline; gap: 12px; padding: 17px 0; border-top: 1px solid var(--border-color-light); font-size: var(--font-size-ui); line-height: 1.7; }
.about-row dt { color: var(--text-tertiary); }
.about-row dd { margin: 0; min-width: 0; }
.about-location { display: flex; align-items: baseline; gap: 12px; }
.about-path { overflow-wrap: anywhere; user-select: text; }
.about-location .about-path { flex: 1; min-width: 0; }
.about-folder, .about-refresh { display: inline-flex; align-items: center; justify-content: center; gap: 6px; padding: 6px 8px; min-height: 32px; border: 0; border-radius: 6px; background: transparent; color: var(--text-secondary); font-size: var(--font-size-ui); white-space: nowrap; }
.about-folder { flex-shrink: 0; margin: -6px -8px -6px 0; }
.about-folder:hover, .about-refresh:hover { background: var(--bg-hover); color: var(--text-primary); }
.about-folder:disabled, .about-refresh:disabled { opacity: .5; cursor: default; }
.about-storage { margin-top: 12px; padding-top: 22px; border-top: 1px solid var(--border-color-light); }
.about-section-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 14px; }
.about-section-head h3 { font-size: var(--font-size-body); font-weight: 550; }
.about-refresh { margin-right: -8px; }
.about-sizes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.about-sizes > div { min-width: 0; background: var(--bg-sidebar); padding: 18px; border-radius: 10px; }
.about-sizes dt { color: var(--text-secondary); font-size: var(--font-size-ui); }
.about-sizes dd { margin: 10px 0 8px; font-size: 1.4375rem; font-weight: 550; font-variant-numeric: tabular-nums; line-height: 1.3; overflow-wrap: anywhere; }
.about-sizes .size-unavailable { font-size: var(--font-size-section); line-height: 1.87; }
.about-sizes .size-caption, .about-note { color: var(--text-tertiary); font-size: var(--font-size-meta); font-weight: 400; line-height: 1.8; }
.about-sizes .size-caption { margin: 0; }
.about-note { margin-top: 13px; }
.web-storage { grid-template-columns: 1fr; }
.about-error { margin-top: 12px; color: var(--color-danger); font-size: var(--font-size-ui); line-height: 1.7; }
.about-runtime { margin-top: 22px; padding-top: 18px; border-top: 1px solid var(--border-color-light); color: var(--text-tertiary); font-size: var(--font-size-meta); }
.about-runtime summary { cursor: pointer; width: fit-content; padding: 3px 0; }
.about-runtime dl { display: flex; flex-wrap: wrap; gap: 20px; margin-top: 14px; }
.about-runtime dl > div { display: flex; gap: 8px; }.about-runtime dd { margin: 0; font-variant-numeric: tabular-nums; }
@media(max-width:480px) {
  .about-brand { gap: 10px; padding-bottom: 22px; }.about-brand h2 { font-size: 1.1875rem; }
  .about-brand img { width: 40px; height: 40px; border-radius: 10px; }
  .about-row { grid-template-columns: 1fr; gap: 5px; padding: 14px 0; }
  .about-sizes { gap: 8px; }.about-sizes > div { padding: 14px; }.about-sizes dd:not(.size-caption) { font-size: 1.1875rem; }
}
</style>
