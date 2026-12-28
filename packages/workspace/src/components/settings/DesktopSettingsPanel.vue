<script setup lang="ts">
import { ref } from 'vue'
import { useDesktop } from '@/composables/useDesktop'
import Icon from '@/components/ui/Icon.vue'
const { bridge, desktopState } = useDesktop()
const error = ref('')
const openingBrowser = ref(false)
const browserFailed = ref(false)
async function openFolder() {
  error.value = ''
  try { if (await bridge?.openDataFolder()) error.value = '文件夹暂时无法打开，请稍后重试。' }
  catch { error.value = '文件夹暂时无法打开，请稍后重试。' }
}
async function openInBrowser() {
  if (!bridge?.openInBrowser || openingBrowser.value) return
  openingBrowser.value = true
  browserFailed.value = false
  try { browserFailed.value = !await bridge.openInBrowser() }
  catch { browserFailed.value = true }
  finally { openingBrowser.value = false }
}
</script>

<template>
  <section class="desktop-settings settings-surface">
    <header class="settings-surface-head"><h2>桌面应用 <span>v{{ desktopState.version }}</span></h2></header>
    <div class="desktop-storage"><div><strong>本地工作空间</strong></div><button class="cancel-btn" @click="openFolder"><Icon name="folder" :size="15" />打开数据文件夹</button></div>
    <p v-if="error" role="alert" class="form-error">{{ error }}</p>
    <div v-if="bridge?.openInBrowser" class="desktop-storage browser-access">
      <div class="browser-note">
        <strong>网页版</strong>
        <span v-if="browserFailed" id="browser-note" role="alert">未能打开浏览器，请重试</span>
        <span v-else id="browser-note">关闭桌面应用后会断开连接</span>
      </div>
      <button type="button" class="cancel-btn" :disabled="openingBrowser" :aria-busy="openingBrowser"
        aria-describedby="browser-note" @click="openInBrowser">
        <Icon name="globe" :size="15" />在浏览器打开
      </button>
    </div>
    <dl class="desktop-shortcuts"><div><dt>新建会话</dt><dd><kbd>Ctrl</kbd> <kbd>N</kbd></dd></div><div><dt>切换侧栏</dt><dd><kbd>Ctrl</kbd> <kbd>B</kbd></dd></div><div><dt>打开设置</dt><dd><kbd>Ctrl</kbd> <kbd>,</kbd></dd></div></dl>
  </section>
</template>

<style scoped>
.desktop-settings { margin-top: 24px; }
.settings-surface-head h2 span { margin-left: 8px; color: var(--text-tertiary); font-size: var(--font-size-meta); font-weight: 400; }
.desktop-storage { display: flex; align-items: center; gap: 24px; justify-content: space-between; }
.desktop-storage strong { font-size: var(--font-size-body); font-weight: 550; }
.desktop-storage button { display: inline-flex; align-items: center; gap: 8px; flex-shrink: 0; }
.browser-access { margin-top: 18px; }
.browser-note { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 12px; }
.browser-note span { color: var(--text-tertiary); font-size: var(--font-size-ui); }
.browser-note [role="alert"] { color: var(--color-danger); }
.desktop-shortcuts { display: flex; flex-wrap: wrap; gap: 22px; border-top: 1px solid var(--border-color); margin-top: 24px; padding-top: 20px; }
.desktop-shortcuts div { display: flex; align-items: center; gap: 10px; color: var(--text-tertiary); font-size: var(--font-size-meta); }
kbd { display: inline-block; min-width: 20px; text-align: center; padding: 2px 5px; border: 1px solid var(--border-color); border-radius: 4px; font: inherit; }
</style>
