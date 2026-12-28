<script setup lang="ts">
import { computed, onActivated, ref, watch } from 'vue'
import { useReadingPreferences } from '@/composables/useReadingPreferences'
import { useDiscussion } from '@/composables/useDiscussion'
import MessageList from '@/components/chat/MessageList.vue'
import ChatInput from '@/components/chat/ChatInput.vue'
import AgentOrb from '@/components/ui/AgentOrb.vue'
import ProjectContextBar from '@/components/projects/ProjectContextBar.vue'
import TaskLauncher from '@/components/chat/TaskLauncher.vue'
const { messages, isSwitchingSession, sessionLoadError, switchSession, activeSessionId, sidebarTab } = useDiscussion()
const { readingStyle } = useReadingPreferences()
const empty = computed(() => !messages.value.length)
const workspace = ref<HTMLElement>()
let restoreScroll: (() => void) | undefined

// KeepAlive moves the view out of the document. Chromium drops scrollTop when
// that happens, so capture a visible paragraph before Vue detaches the page.
watch(sidebarTab, tab => {
  if (tab !== 'settings' || !workspace.value) return
  const transcript = workspace.value.querySelector<HTMLElement>('.messages-scroll')
  const viewport = transcript || workspace.value
  const position = viewport.scrollTop
  const following = transcript && viewport.scrollHeight - viewport.clientHeight - position < 48
  const box = viewport.getBoundingClientRect()
  // Avoid measuring hidden history rounds, which would force their lazy layout.
  const anchor = !following && transcript && document.elementFromPoint(box.left + box.width / 2, box.top + 32)
    ?.closest<HTMLElement>('p, li, pre, tr, h2, h3, summary, .process-bar, .conversation-round')
  const offset = anchor ? anchor.getBoundingClientRect().top - box.top : 0
  restoreScroll = () => {
    if (!viewport.isConnected) return
    viewport.scrollTop = following ? viewport.scrollHeight : position
    if (anchor && viewport.contains(anchor)) {
      viewport.scrollTop += anchor.getBoundingClientRect().top - viewport.getBoundingClientRect().top - offset
    }
  }
}, { flush: 'sync' })
watch(activeSessionId, () => { restoreScroll = undefined })
onActivated(() => {
  restoreScroll?.()
  restoreScroll = undefined
})
</script>
<template>
  <main ref="workspace" class="chat-area" :style="readingStyle" :class="{ 'is-empty': empty }" :aria-busy="isSwitchingSession" :inert="isSwitchingSession" aria-label="对话工作区">
    <div v-if="sessionLoadError && activeSessionId" class="workspace-loading" role="alert">
      加载会话失败，草稿已保留。<button @click="switchSession(activeSessionId)">重新加载会话</button>
    </div>
    <template v-else :key="activeSessionId">
      <div v-if="empty" class="welcome">
        <AgentOrb />
        <h1>今天想解决什么问题？</h1>
          <TaskLauncher />
      </div>
      <ProjectContextBar v-if="!empty" :empty="false" />
      <MessageList v-if="!empty" />
      <ChatInput :welcome="empty" />
    </template>
  </main>
</template>
<style scoped>
.chat-area {
  --chat-default-inset: 32px;
  /* Preserve a usable line and room for the toolbar on narrow windows. */
  --chat-inset: min(var(--chat-user-inset, var(--chat-default-inset)), max(8px, (100% - 280px) / 2));
  flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; position: relative; }
.is-empty { --welcome-content-width: 800px; justify-content: safe center; overflow-y: auto; padding: 28px 32px 9vh; }
.welcome { width: 100%; max-width: var(--welcome-content-width); margin: 0 auto; }
.welcome .agent-orb { margin: 0 0 18px -4px; }
.welcome h1 { margin-bottom: 24px; font-size: 1.75rem; font-weight: 550; letter-spacing: -1px; line-height: 1.5; }
.workspace-loading { margin: auto; display: flex; flex-wrap: wrap; justify-content: center; align-items: center; gap: 10px; font-size: var(--font-size-reading); color: var(--text-tertiary); }
.workspace-loading button { padding: 6px 10px; border: 1px solid var(--border-color); border-radius: 8px; background: var(--bg-surface); color: var(--text-primary); }
@media(max-width:767px) { .chat-area { --chat-default-inset: 20px; } .is-empty { padding: 28px 20px 24px; justify-content: safe center; } .welcome h1 { font-size: 1.5625rem; } }
@media(max-height:620px) { .is-empty { justify-content: flex-start; padding-top: 24px; padding-bottom: 24px; } }
@media(max-width:767px) { .welcome .agent-orb { width: 56px; height: 56px; } }
</style>
