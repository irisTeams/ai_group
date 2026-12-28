<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import ModelPanel from '@/components/layout/ModelPanel.vue'
import ChatPage from '@/pages/ChatPage.vue'
import SettingsPage from '@/pages/SettingsPage.vue'
import SessionTitleEditor from '@/components/chat/SessionTitleEditor.vue'
import ToastContainer from '@/components/ui/ToastContainer.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import Icon from '@/components/ui/Icon.vue'
import DesktopWindowControls from '@/components/layout/DesktopWindowControls.vue'
import { useDesktop } from '@/composables/useDesktop'
import { useConfirmDialog } from '@/composables/useConfirmDialog'
import { useDiscussion } from '@/composables/useDiscussion'
import { useSessions } from '@/composables/useSessions'
import { resumeConversation } from '@/composables/useDiscussionStream'
import { request } from '@/api'
import { errorMessage } from '@/api/errors'
import '@fontsource-variable/geist'
import '@fontsource-variable/noto-sans-sc'
import '@/styles/workspace.css'
import '@/styles/settings.css'
import '@/styles/workspace-pages.css'
import '@/styles/desktop.css'
import '@/styles/theme.css'
import { useTheme } from '@/composables/useTheme'
const { resolved, toggleTheme } = useTheme()

const { sidebarTab, refreshSessionList, refreshModels, refreshProviders, refreshKnowledgeBases,
  sessions, activeSessionId, activeSessionTitle, switchSession, dataReady, togglePanel,
  leftPanelCollapsed, newSession, isStreaming, phaseLabel, setSidebarTab, showToast,
  isCreatingSession, isSwitchingSession, isPreparingMessage } = useDiscussion()
const viewTitle = computed(() => sidebarTab.value === 'settings' ? '设置' : (activeSessionTitle.value || '新会话'))
const editingSessionId = ref<string | null>(null)
const titleButton = ref<HTMLButtonElement>()
const panelButton = ref<HTMLButtonElement>()
const loadingSession = ref(false)
watch(leftPanelCollapsed, async collapsed => {
  // Read focus before Vue hides the sidebar, then focus the newly rendered control.
  const active = document.activeElement
  const restore = collapsed
    ? active?.closest('#session-sidebar') || window.matchMedia('(max-width: 767px)').matches
    : active === panelButton.value
  if (sidebarTab.value !== 'sessions' || !restore) return
  await nextTick()
  if (leftPanelCollapsed.value !== collapsed || sidebarTab.value !== 'sessions') return
  const target = collapsed ? panelButton.value : document.querySelector<HTMLButtonElement>('#session-sidebar .collapse-button')
  target?.focus({ preventScroll: true })
})
watch(() => dataReady.value && sidebarTab.value === 'sessions' && (isCreatingSession.value || isSwitchingSession.value),
  (busy, _, onCleanup) => {
    if (!busy) { loadingSession.value = false; return }
    const timer = window.setTimeout(() => { loadingSession.value = true }, 180)
    onCleanup(() => window.clearTimeout(timer))
  })
watch([activeSessionId, sidebarTab], () => { editingSessionId.value = null })
watch(sidebarTab, tab => {
  if (tab === 'sessions') (titleButton.value || panelButton.value)?.focus({ preventScroll: true })
}, { flush: 'post' })
async function finishRename(id: string, restoreFocus = true) {
  if (editingSessionId.value !== id) return
  editingSessionId.value = null
  if (!restoreFocus) return
  await nextTick()
  titleButton.value?.focus()
}
const { startTitleSync, stopTitleSync } = useSessions()
const { isDesktop, bridge, connectDesktop } = useDesktop()
const { confirmAction } = useConfirmDialog()
let disconnectDesktop = () => {}
let checkingExit = false
async function closeDesktop() {
  if (!bridge || checkingExit) return
  checkingExit = true
  try {
    // A different conversation or the connected browser can still be running.
    const activity = isStreaming.value || isPreparingMessage.value ? { active: true }
      : await request<{ active: boolean }>('/api/sessions/activity', { cache: 'no-store' }, 1000).catch(() => null)
    const running = isStreaming.value || isPreparingMessage.value || activity?.active === true
    if (!running && activity?.active === false) {
      await bridge.close()
      return
    }
    await confirmAction({
      icon: 'warning',
      title: running ? '结束讨论并退出？' : '退出应用？',
      description: running ? '退出会中断正在生成的讨论，已保存的内容会保留。'
        : '暂时无法确认其他会话的状态，退出可能中断生成。',
      confirmLabel: '退出应用', action: () => bridge.close(),
    })
  } catch {
    showToast('未能退出，请重试', 'error')
  } finally { checkingExit = false }
}
function handleShortcut(event: KeyboardEvent) {
  if (!dataReady.value || document.getElementById('app')?.inert || event.defaultPrevented || event.isComposing || document.querySelector('dialog[open]')) return
  if (isDesktop && (event.ctrlKey || event.metaKey) && !event.altKey) {
    if (event.key.toLowerCase() === 'n') { event.preventDefault(); if (!event.repeat) void newSession(); return }
    if (event.key.toLowerCase() === 'b') { event.preventDefault(); if (sidebarTab.value === 'sessions') togglePanel(); return }
    if (event.key === ',') { event.preventDefault(); setSidebarTab('settings'); return }
  }
  if (event.key === 'Escape' && window.matchMedia('(max-width: 767px)').matches) leftPanelCollapsed.value = true
  if (event.target instanceof Element && event.target.closest('input,textarea,select,[contenteditable]')) return
  if (event.key.toLowerCase() === 'n' && !event.ctrlKey && !event.metaKey && !event.altKey) {
    event.preventDefault()
    if (!event.repeat) void newSession()
  }
}
onMounted(async () => {
  try {
    disconnectDesktop = connectDesktop(() => { void closeDesktop() })
    window.addEventListener('keydown', handleShortcut)
    startTitleSync(resumeConversation)
    await Promise.all([refreshSessionList(), refreshModels(), refreshProviders(), refreshKnowledgeBases()])
    if (sidebarTab.value === 'sessions' && sessions.value.length && !activeSessionId.value) {
      const latest = sessions.value.reduce((a, b) => Date.parse(a.updated_at) >= Date.parse(b.updated_at) ? a : b)
      await switchSession(latest.id, false)
    }
  } catch (error) {
    showToast(errorMessage(error, '部分工作空间数据加载失败，请刷新后重试'), 'error')
  } finally {
    dataReady.value = true
  }
})
onUnmounted(() => {
  disconnectDesktop()
  window.removeEventListener('keydown', handleShortcut)
  stopTitleSync()
})
</script>
<template>
  <div class="app-shell">
    <ModelPanel />
    <div class="workspace">
      <header class="workspace-header">
        <button v-if="sidebarTab === 'sessions' && leftPanelCollapsed" ref="panelButton" class="icon-button" aria-label="展开侧栏" aria-expanded="false" aria-controls="session-sidebar" @click="togglePanel"><Icon name="panel" :size="18" /></button>
        <SessionTitleEditor v-if="editingSessionId" :key="editingSessionId" :session-id="editingSessionId" :title="activeSessionTitle" @close="finishRename" />
        <button v-else-if="sidebarTab === 'sessions' && activeSessionId" ref="titleButton" class="header-session-title" :disabled="isSwitchingSession" aria-label="修改会话标题" @click="editingSessionId = activeSessionId"><span class="breadcrumb-current">{{ viewTitle }}</span><Icon name="edit" :size="13" /></button>
        <span v-else class="breadcrumb-current" :class="{ 'settings-crumb': sidebarTab === 'settings' }">{{ viewTitle }}</span>
        <div class="workspace-context">
          <span v-if="loadingSession" class="activity-status session-loading" role="status"><span class="loading-ring" />正在打开会话</span>
          <span v-else-if="isStreaming" class="activity-status"><span class="loading-ring" />{{ phaseLabel }}</span>
        </div>
        <button class="icon-button theme-toggle" :aria-label="resolved === 'dark' ? '切换浅色模式' : '切换深色模式'" :title="resolved === 'dark' ? '切换浅色模式' : '切换深色模式'" @click="toggleTheme"><Icon :name="resolved === 'dark' ? 'sun' : 'moon'" :size="18" /></button>
        <DesktopWindowControls v-if="isDesktop" @close="closeDesktop" />
      </header>
      <KeepAlive v-if="dataReady">
        <ChatPage v-if="sidebarTab === 'sessions'" />
        <SettingsPage v-else />
      </KeepAlive>
    </div>
    <ToastContainer />
    <ConfirmDialog />
  </div>
</template>
<style scoped>
@media(min-width: 768px) { .settings-crumb { display: none; } }
@media(max-width: 767px) { .workspace-header .theme-toggle { margin-left: auto; } }
.header-session-title:disabled { opacity: 1; cursor: progress; }
.header-session-title { display: inline-flex; align-items: center; gap: 10px; min-width: 0; max-width: min(440px, 55vw); padding: 7px 9px; margin-left: -9px; border: 0; border-radius: 7px; background: transparent; color: var(--text-tertiary); text-align: left; }
.header-session-title:hover, .header-session-title:focus-visible { background: var(--bg-hover); color: var(--text-primary); }
.header-session-title .breadcrumb-current { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.header-session-title > svg { flex-shrink: 0; }
.workspace-header:has(.session-title-editor) { min-height: 60px; height: auto; padding-block: 8px; }
@media(max-width:767px) {
  .theme-toggle { margin-left: auto; flex-shrink: 0; }
  .workspace-context:has(.session-loading) { display: block; }
  .session-loading { gap: 0; overflow: hidden; width: 14px; }
  .session-loading .loading-ring { flex-shrink: 0; }
}
</style>
