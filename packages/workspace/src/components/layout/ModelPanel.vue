<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { useConfirmDialog } from '@/composables/useConfirmDialog'
import { useDiscussion } from '@/composables/useDiscussion'
import { useSessions } from '@/composables/useSessions'
import Icon from '@/components/ui/Icon.vue'
import SessionTitleEditor from '@/components/chat/SessionTitleEditor.vue'

const { leftPanelCollapsed, togglePanel, sessions, activeSessionId, switchSession, newSession,
  sidebarTab, setSidebarTab, deleteSession, shouldDisableNewSession, isCreatingSession, switchingTo } = useDiscussion()
const { confirmAction } = useConfirmDialog()
const { sessionListFailed, refreshSessionList } = useSessions()
const retrying = ref(false)
async function retrySessions() {
  if (retrying.value) return
  retrying.value = true
  try { await refreshSessionList() } finally { retrying.value = false }
}
const query = ref('')
const editingId = ref<string | null>(null)
const sidebar = ref<HTMLElement>()
const historyScrollbarVisible = ref(false)
let historyHovered = false
let scrollbarTimer: number | undefined
function hideHistoryScrollbar() {
  window.clearTimeout(scrollbarTimer)
  historyScrollbarVisible.value = false
  historyHovered = false
}
function scheduleScrollbarHide() {
  window.clearTimeout(scrollbarTimer)
  if (historyScrollbarVisible.value && !historyHovered) scrollbarTimer = window.setTimeout(hideHistoryScrollbar, 1000)
}
function onHistoryScroll(event: Event) {
  historyScrollbarVisible.value = true
  scheduleScrollbarHide()
  const list = event.currentTarget as HTMLElement
  if (list.scrollHeight - list.scrollTop - list.clientHeight < 220 && windowSize.value < filteredSessions.value.length) {
    windowSize.value += pageSize
  }
}
function onHistoryEnter(event: PointerEvent) {
  if (event.pointerType === 'touch') return
  historyHovered = true
  historyScrollbarVisible.value = true
  window.clearTimeout(scrollbarTimer)
}
function onHistoryLeave() {
  historyHovered = false
  scheduleScrollbarHide()
}
watch([sidebarTab, leftPanelCollapsed], hideHistoryScrollbar)
onUnmounted(hideHistoryScrollbar)
const pageSize = 60
const windowSize = ref(pageSize)
const sessionList = ref<HTMLElement>()
const indexed = computed(() => sessions.value.map(session => ({
  session, time: Date.parse(session.updated_at), text: (session.title + ' ' + session.preview).toLowerCase(),
})).sort((a, b) => b.time - a.time))
const filteredSessions = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  return keyword ? indexed.value.filter(item => item.text.includes(keyword)) : indexed.value
})
watch(query, () => {
  windowSize.value = pageSize
  if (sessionList.value) sessionList.value.scrollTop = 0
})
const groups = computed(() => {
  const today = new Date(); today.setHours(0, 0, 0, 0)
  const yesterday = new Date(today); yesterday.setDate(yesterday.getDate() - 1)
  const week = new Date(today); week.setDate(week.getDate() - 7)
  const labels = ['今天', '昨天', '过去 7 天', '更早']
  const buckets = labels.map(label => ({ label, sessions: [] as typeof sessions.value }))
  for (const { session, time } of filteredSessions.value.slice(0, windowSize.value)) {
    const index = time >= +today ? 0 : time >= +yesterday ? 1 : time >= +week ? 2 : 3
    buckets[index]!.sessions.push(session)
  }
  return buckets.filter(group => group.sessions.length)
})
function closeOnMobile() { if (window.matchMedia('(max-width: 767px)').matches) leftPanelCollapsed.value = true }
function settings() { setSidebarTab('settings'); closeOnMobile() }
function openSession(id: string) { editingId.value = null; closeOnMobile(); void switchSession(id) }
function createSession() { editingId.value = null; closeOnMobile(); void newSession() }
function rename(id: string) { editingId.value = id }
async function finishRename(id: string, restoreFocus = true) {
  if (editingId.value !== id) return
  editingId.value = null
  if (!restoreFocus) return
  await nextTick()
  sidebar.value?.querySelector<HTMLButtonElement>(`[data-session-id="${CSS.escape(id)}"] .session-actions button`)?.focus()
}
async function removeSession(id: string) {
  const session = sessions.value.find(item => item.id === id)
  await confirmAction({ title: '删除会话？', description: `「${session?.title || '此会话'}」及其消息将永久删除。`, confirmLabel: '删除会话', action: () => deleteSession(id) })
}
</script>
<template>
  <button v-if="sidebarTab === 'sessions' && !leftPanelCollapsed" class="sidebar-scrim" aria-label="关闭导航" @click="togglePanel" />
  <aside v-show="sidebarTab === 'sessions'" id="session-sidebar" ref="sidebar" class="sidebar" :class="{ collapsed: leftPanelCollapsed }" aria-label="工作空间导航" :aria-hidden="leftPanelCollapsed || sidebarTab !== 'sessions'" :inert="leftPanelCollapsed || sidebarTab !== 'sessions'">
    <div class="sidebar-brand"><img class="brand-mark" src="/brand/ai-group.png" alt="" width="30" height="30" /><span>AI Group</span><button class="icon-button collapse-button" aria-label="收起侧栏" aria-expanded="true" aria-controls="session-sidebar" @click="togglePanel"><Icon name="panel" :size="18" /></button></div>
    <div class="sidebar-primary"><button class="new-session-button" :disabled="shouldDisableNewSession" :aria-busy="isCreatingSession" @click="createSession"><Icon name="plus" :size="18" /><span>新建会话</span><kbd>N</kbd></button></div>
    <label class="history-search"><Icon name="search" :size="16" /><input v-model="query" placeholder="搜索聊天记录" aria-label="搜索会话" /><button v-if="query" aria-label="清除搜索" @click="query = ''"><Icon name="x" :size="14" /></button></label>
    <div class="history-heading">
      <template v-if="sessionListFailed">
        <span role="status">聊天记录加载失败</span>
        <button type="button" aria-label="重新加载聊天记录" :disabled="retrying" @click="retrySessions">重试</button>
      </template>
      <template v-else><span>{{ query ? '搜索结果' : '聊天记录' }}</span><span>{{ filteredSessions.length }}</span></template>
    </div>
    <div ref="sessionList" class="session-list" :class="{ 'scrollbar-visible': historyScrollbarVisible }" aria-label="聊天记录" @scroll.passive="onHistoryScroll" @pointerenter="onHistoryEnter" @pointerleave="onHistoryLeave">
      <section v-for="group in groups" :key="group.label" class="session-group" :aria-label="group.label">
        <h2 class="session-group-label">{{ group.label }}</h2>
        <div v-for="session in group.sessions" :key="session.id" :data-session-id="session.id" class="session-item" :class="{ active: session.id === activeSessionId && sidebarTab === 'sessions', editing: editingId === session.id }">
          <SessionTitleEditor v-if="editingId === session.id" :session-id="session.id" :title="session.title" compact @close="finishRename" />
          <template v-else>
            <button class="session-open" :aria-busy="session.id === switchingTo" :aria-current="session.id === activeSessionId && sidebarTab === 'sessions' ? 'page' : undefined" @click="openSession(session.id)"><span class="session-title">{{ session.title }}</span></button>
            <div class="session-actions"><button class="icon-button" :aria-label="`重命名 ${session.title}`" @click="rename(session.id)"><Icon name="edit" :size="14" /></button><button class="icon-button" :aria-label="`删除 ${session.title}`" @click="removeSession(session.id)"><Icon name="trash" :size="14" /></button></div>
          </template>
        </div>
      </section>
      <button v-if="windowSize < filteredSessions.length" class="load-sessions" @click="windowSize += pageSize">
        加载更多会话 · 还有 {{ filteredSessions.length - windowSize }} 条
      </button>
      <p v-if="query && !filteredSessions.length && !sessionListFailed" class="sidebar-empty">没有匹配的会话</p>
    </div>
    <footer class="sidebar-footer"><button class="sidebar-settings" :class="{ active: sidebarTab === 'settings' }" :aria-current="sidebarTab === 'settings' ? 'page' : undefined" @click="settings"><Icon name="settings" :size="19" /><span>设置</span><Icon name="chevron-right" :size="13" /></button></footer>
  </aside>
</template>
<style scoped>
.history-heading button { padding: 0; border: 0; background: transparent; color: var(--text-secondary); font: inherit; text-decoration: underline; }
.load-sessions { width: 100%; border: 0; padding: 10px 4px; color: var(--text-tertiary); background: transparent; font-size: var(--font-size-ui); }
.load-sessions:hover { color: var(--text-primary); }
.sidebar { width: 260px; flex-shrink: 0; display: flex; flex-direction: column; background: var(--bg-sidebar); border-right: 1px solid var(--border-color); overflow: hidden; }
.new-session-button:disabled { opacity: 1; cursor: progress; }
.session-open[aria-busy=true] { cursor: progress; }
.sidebar.collapsed { width: 0; border: 0; }.sidebar > * { min-width: 259px; }
.sidebar-brand { display: flex; align-items: center; gap: 10px; padding: 23px 20px 24px; font-size: var(--font-size-section); font-weight: 650; letter-spacing: -.5px; }.brand-mark { display: block; width: 30px; height: 30px; border-radius: 7px; }.collapse-button { margin-left: auto; }
.sidebar-primary { padding: 0 16px 16px; }.new-session-button { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 42px; padding: 10px 13px; border: 1px solid var(--border-color); border-radius: 9px; background: var(--bg-surface); text-align: left; font-size: var(--font-size-ui); }.new-session-button:hover { border-color: var(--border-color-strong); }.new-session-button kbd { margin-left: auto; font-family: var(--font-family-mono); font-size: var(--font-size-caption); color: var(--text-tertiary); }
.history-search { display: flex; align-items: center; gap: 9px; margin: 0 16px; padding: 0 11px; min-width: 0; min-height: 40px; border: 1px solid var(--chat-field-border); border-radius: 9px; background: var(--bg-input); color: var(--text-secondary); box-shadow: var(--shadow-sm); cursor: text; transition: border-color .18s, box-shadow .18s; }
.history-search:hover { border-color: var(--chat-field-hover-border); }
.history-search:focus-within { border-color: var(--chat-field-focus-border); box-shadow: 0 0 0 3px var(--chat-field-focus-ring); }
.history-search input { appearance: none; min-width: 0; width: 100%; padding: 10px 0; border: 0; background: transparent; outline: none; color: var(--text-primary); font-size: var(--font-size-ui); line-height: 18px; }
.history-search input::placeholder { color: var(--text-tertiary); opacity: 1; }
.history-search button { display: grid; place-items: center; flex-shrink: 0; width: 24px; height: 24px; border-radius: 5px; background: none; border: 0; color: var(--text-tertiary); }
.history-search button:hover { color: var(--text-primary); background: var(--bg-hover); }
.history-heading { display: flex; justify-content: space-between; padding: 21px 26px 8px; color: var(--text-tertiary); font-size: var(--font-size-caption); }.history-heading > :last-child { font-variant-numeric: tabular-nums; }
.session-list { flex: 1; min-height: 0; overflow-y: auto; padding: 0 12px 16px; scrollbar-width: thin; scrollbar-color: transparent transparent; transition: scrollbar-color .14s; }
.session-list.scrollbar-visible { scrollbar-color: var(--scrollbar-thumb) transparent; }
.session-list::-webkit-scrollbar-track, .session-list::-webkit-scrollbar-thumb { background: transparent; }
.session-list.scrollbar-visible::-webkit-scrollbar-thumb { background: var(--scrollbar-thumb); }
.session-list.scrollbar-visible::-webkit-scrollbar-thumb:hover { background: var(--scrollbar-thumb-hover); }
.session-group + .session-group { margin-top: 16px; }.session-group-label { padding: 12px 12px 6px; color: var(--text-tertiary); font-size: var(--font-size-caption); font-weight: 450; }
.session-item { position: relative; display: flex; align-items: center; min-height: 40px; margin: 2px 0; border-radius: 8px; }.session-item:hover, .session-item.active { background: var(--bg-hover); }.session-open { display: flex; align-items: center; min-width: 0; width: 100%; min-height: 40px; padding: 10px 12px; background: transparent; border: 0; border-radius: inherit; text-align: left; }.session-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--font-size-ui); color: var(--text-secondary); }.active .session-title { color: var(--text-primary); font-weight: 500; }
.session-actions { display: flex; flex-shrink: 0; max-width: 0; overflow: hidden; opacity: 0; padding-right: 0; }.session-item:hover .session-actions, .session-item:focus-within .session-actions { max-width: 66px; overflow: visible; opacity: 1; padding-right: 5px; }.session-actions .icon-button { width: 27px; height: 28px; }.session-item.editing { padding: 0 3px; background: transparent; }
.sidebar-empty { padding: 22px 14px; color: var(--text-tertiary); font-size: var(--font-size-meta); line-height: 1.7; }
.sidebar-footer { padding: 12px 16px; border-top: 1px solid var(--border-color); }.sidebar-settings { display: flex; align-items: center; gap: 11px; width: 100%; padding: 11px 12px; border: 0; border-radius: 8px; background: transparent; color: var(--text-secondary); text-align: left; font-size: var(--font-size-ui); }.sidebar-settings > :last-child { margin-left: auto; color: var(--text-tertiary); }.sidebar-settings:hover, .sidebar-settings.active { background: var(--bg-hover); color: var(--text-primary); }
.sidebar-scrim { display: none; }
@media(hover:none) { .session-actions { max-width: 78px; overflow: visible; opacity: 1; padding-right: 5px; } }
@media(max-width:767px) { .sidebar { position: fixed; z-index: 60; inset: 0 auto 0 0; width: 280px; }.sidebar > * { min-width: 279px; }.history-search { min-width: 0; }.sidebar-scrim { display: block; position: fixed; inset: 0; background: var(--alpha-00000040); z-index: 59; border: 0; }.session-actions { max-width: 78px; overflow: visible; opacity: 1; padding-right: 5px; } }
</style>
