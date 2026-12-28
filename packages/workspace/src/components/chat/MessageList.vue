<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { ROUND_PAGE_SIZE as PAGE_SIZE, useDiscussionStream } from '@/composables/useDiscussionStream'
import { useDiscussion } from '@/composables/useDiscussion'
import { useResearch } from '@/composables/useResearch'
import type { Message } from '@/types'
import ConversationRound from '@/components/discussion/ConversationRound.vue'
import Icon from '@/components/ui/Icon.vue'

const { messages, activeSessionId, isStreaming, phase } = useDiscussion()
const { olderRounds, loadEarlier } = useDiscussionStream()
const { runs } = useResearch()
const scrollRef = ref<HTMLDivElement | null>(null)
const pinned = ref(true)
const readingRound = ref<number>()
// Give a newly sent follow-up enough space for its first lines. A delayed
// model header, evidence row or progress indicator must not push it back up.
const latestQuestion = ref<string>()
const contentRef = ref<HTMLDivElement>()
const firstRound = ref<number | null>(null)
const revealing = ref(false)
let resizeObserver: ResizeObserver | undefined
let scrollFrame = 0
let viewVersion = 0
let followedTop: number | undefined
let anchorFrame = 0
const readingAnchor = shallowRef<{ node: HTMLElement; offset: number; scrollTop: number }>()
type Round = { round: number; items: Message[] }
const rounds = computed<Round[]>((previous) => {
  const groups = new Map<number, Message[]>()
  const saved = new Map(previous?.map(group => [group.round, group]))
  for (const message of messages.value) {
    const round = message.round || 1
    if (!groups.has(round)) groups.set(round, [])
    groups.get(round)!.push(message)
  }
  return [...groups.entries()].sort((a, b) => a[0] - b[0]).map(([round, items]) => {
    const prior = saved.get(round)
    return prior && prior.items.length === items.length && items.every((item, index) => item === prior.items[index])
      ? prior : { round, items }
  })
})
// Show the latest exchange first. Markdown and citations in older rounds can
// take much longer to mount than the visible answer on a slow device.
const pendingHistory = ref(0)
let historyFrame = 0
function resetHistory() {
  cancelAnimationFrame(historyFrame)
  pendingHistory.value = 0
}
function mountHistory() {
  if (!pendingHistory.value) return
  if (!pinned.value) {
    // A reader already moved away from the bottom. Finish above their anchor
    // in one update instead of moving it on consecutive frames.
    const viewport = scrollRef.value
    const node = contentRef.value?.querySelector<HTMLElement>('.conversation-round')
    if (!readingAnchor.value && viewport && node) holdAnchor(node, readingOffset(viewport, node))
    pendingHistory.value = 0
    void nextTick(alignAnchor)
    return
  }
  pendingHistory.value = Math.max(0, pendingHistory.value - 2)
  if (pendingHistory.value) historyFrame = requestAnimationFrame(mountHistory)
}
// A fixed first round prevents new replies from removing history being read.
watch(rounds, value => {
  if (firstRound.value !== null || !value.length) return
  const count = Math.min(value.length, PAGE_SIZE)
  firstRound.value = value[value.length - count]!.round
  if (count > 5) {
    pendingHistory.value = count - 3
    historyFrame = requestAnimationFrame(() => { historyFrame = requestAnimationFrame(mountHistory) })
  }
}, { immediate: true })
const firstIndex = computed(() => Math.max(0, rounds.value.findIndex(group => group.round === firstRound.value)))
const remaining = computed(() => firstIndex.value + olderRounds.value)
const visibleRounds = computed(() => rounds.value.slice(firstIndex.value + pendingHistory.value))
const lastUserId = computed(() => {
  for (let i = messages.value.length - 1; i >= 0; i--) if (messages.value[i]?.type === 'user') return messages.value[i]!.id
  return undefined
})

function handleScroll() {
  if (revealing.value) return
  const element = scrollRef.value
  if (!element?.isConnected) return
  if (readingAnchor.value) {
    if (Math.abs(element.scrollTop - readingAnchor.value.scrollTop) < 1) return
    releaseAnchor()
  }
  // A programmatic scroll event can arrive after another model has already
  // increased the page height. That extra content is not a reader scrolling up.
  if (pinned.value && followedTop !== undefined && Math.abs(element.scrollTop - followedTop) < 1) return
  pinned.value = element.scrollHeight - element.scrollTop - element.clientHeight < 48
  followedTop = pinned.value ? element.scrollTop : undefined
}
function readingOffset(viewport: HTMLElement, anchor: HTMLElement) {
  return anchor.getBoundingClientRect().top - viewport.getBoundingClientRect().top
}
function followLatest() {
  const viewport = scrollRef.value
  if (viewport?.isConnected && pinned.value && !revealing.value) {
    viewport.scrollTo({ top: viewport.scrollHeight, behavior: 'auto' })
    followedTop = viewport.scrollTop
  }
}
function scrollBottom() {
  if (scrollFrame) return
  scrollFrame = requestAnimationFrame(() => {
    scrollFrame = 0
    followLatest()
  })
}
function jumpToLatest() {
  releaseAnchor()
  pinned.value = true
  // Align a newly mounted question before the first animation frame can see
  // the previous scroll position. Streaming updates still use scrollBottom.
  void nextTick(followLatest)
}
function releaseAnchor() {
  cancelAnimationFrame(anchorFrame)
  readingAnchor.value = undefined
}
function alignAnchor() {
  const viewport = scrollRef.value
  const anchor = readingAnchor.value
  if (!viewport?.isConnected || !anchor) return
  if (!viewport.contains(anchor.node)) { releaseAnchor(); return }
  const delta = readingOffset(viewport, anchor.node) - anchor.offset
  if (Math.abs(delta) >= .5) viewport.scrollTop += delta
  anchor.scrollTop = viewport.scrollTop
}
function holdAnchor(node: HTMLElement, offset: number) {
  const viewport = scrollRef.value
  if (!viewport) return
  releaseAnchor()
  followedTop = undefined
  pinned.value = false
  readingAnchor.value = { node, offset, scrollTop: viewport.scrollTop }
  anchorFrame = requestAnimationFrame(alignAnchor)
}
function keepReadingPosition(event: MouseEvent) {
  const viewport = scrollRef.value
  if (!viewport || !(event.target instanceof Element)) return
  const control = event.target.closest<HTMLElement>(
    'summary, button[aria-expanded], .process-bar button, .proposal-tabs button, .branch-navigation button')
  if (!control) return
  // The lower collapse button disappears. Its matching upper control remains
  // available for a keyboard user in the same place after closing the answer.
  const target = control.matches('.collapse-proposal')
    ? control.closest('.proposal-surface')?.querySelector<HTMLElement>('.expand-proposal') : control
  if (target) holdAnchor(target, readingOffset(viewport, control))
}
function alignAfterClick() {
  // A large collapse can clamp scrollTop and dispatch a scroll before the
  // next frame. Apply the new position in Vue's update first.
  if (readingAnchor.value) void nextTick(alignAnchor)
}
watch(lastUserId, (id, previous) => {
  if (id && previous && id !== previous) {
    latestQuestion.value = id
    readingRound.value = undefined
    jumpToLatest()
  }
})
// Only inspect layout on a phase transition or its persisted snapshot. A reader
// in a much older round should not keep the latest discussion expanded.
function preserveVisibleRound(number: number) {
  const viewport = scrollRef.value
  const round = contentRef.value?.querySelector<HTMLElement>(`[data-round="${number}"]`)
  if (!viewport || !round || pinned.value || revealing.value) return false
  const box = viewport.getBoundingClientRect()
  const bounds = round.getBoundingClientRect()
  if (bounds.top >= box.bottom || bounds.bottom <= box.top) return false
  // The process controls and the final usage or evidence summary may still
  // change height above the first visible review, even with the order fixed.
  const candidates = round.querySelectorAll<HTMLElement>(
    ':scope > :not(.research-panel, .debates), :scope > .research-panel > *, :scope > .debates > *')
  const anchor = Array.from(candidates).find(item => item.getBoundingClientRect().bottom > box.top + 32)
  if (anchor) {
    const top = readingOffset(viewport, anchor)
    const version = viewVersion
    void nextTick().then(() => {
      if (version !== viewVersion || pinned.value || revealing.value || !anchor.isConnected) return
      viewport.scrollTop += readingOffset(viewport, anchor) - top
    })
  }
  return true
}
watch([() => runs.value.at(-1), () => runs.value.at(-1)?.status, phase], ([run, status, stage], [prior, previous, previousStage]) => {
  if (!run || run.id !== prior?.id) return
  const completed = status === 'done' && (previous === 'running' || previous === 'queued')
  const leavingDebate = previousStage === 'debate' && stage !== 'debate'
  if (completed || leavingDebate) {
    readingRound.value = preserveVisibleRound(run.round) ? run.round : undefined
  } else if (readingRound.value === run.round && run !== prior) {
    preserveVisibleRound(run.round)
  }
  if (!completed || !pinned.value) return
  const version = viewVersion
  void nextTick().then(() => {
    if (version !== viewVersion || !pinned.value || revealing.value) return
    const viewport = scrollRef.value
    const answer = contentRef.value?.querySelector<HTMLElement>(
      '.conversation-round:last-of-type .final-answer, .conversation-round:last-of-type .text-answer')
    if (!viewport || !answer || answer.offsetHeight < viewport.clientHeight * .75) return
    // Start a new long recommendation at its heading, unless the reader
    // already scrolled away to inspect another model or an earlier turn.
    pinned.value = false
    viewport.scrollTop += readingOffset(viewport, answer) - 16
    handleScroll()
  })
})
async function revealEarlier() {
  const element = scrollRef.value
  const anchor = contentRef.value?.querySelector<HTMLElement>('.conversation-round')
  if (!element || !anchor || revealing.value || !remaining.value) return
  const version = viewVersion
  releaseAnchor()
  pinned.value = false
  revealing.value = true
  const next = firstIndex.value ? rounds.value[Math.max(0, firstIndex.value - PAGE_SIZE)]?.round : await loadEarlier()
  if (version !== viewVersion) return
  if (!next) { revealing.value = false; return }
  // Capture at commit time in case the reader moved while the page was fetched.
  if (anchor.isConnected) holdAnchor(anchor, readingOffset(element, anchor))
  firstRound.value = next
  await nextTick()
  if (version !== viewVersion) return
  alignAnchor()
  revealing.value = false
}
watch(activeSessionId, () => {
  viewVersion++
  resetHistory()
  releaseAnchor()
  followedTop = undefined
  readingRound.value = undefined
  latestQuestion.value = undefined
  firstRound.value = null
  revealing.value = false
  pinned.value = true
  scrollBottom()
}, { flush: 'sync' })
watch(() => messages.value, () => { if (pinned.value) scrollBottom() }, { deep: false })
onMounted(() => {
  resizeObserver = new ResizeObserver(() => {
    // Delayed details, fonts and lazy history can resize after the first paint.
    if (readingAnchor.value) alignAnchor()
    // ResizeObserver fires before paint. Another animation frame can expose
    // the stale scroll position for a single frame as the response grows.
    else if (pinned.value) followLatest()
  })
  if (contentRef.value) resizeObserver.observe(contentRef.value)
  if (scrollRef.value) resizeObserver.observe(scrollRef.value)
  scrollBottom()
})
onUnmounted(() => { viewVersion++; resetHistory(); releaseAnchor(); resizeObserver?.disconnect(); cancelAnimationFrame(scrollFrame) })
</script>

<template>
  <div class="message-list">
    <div ref="scrollRef" class="messages-scroll" :style="{ overflowAnchor: pinned || readingAnchor ? 'none' : 'auto' }"
      @scroll.passive="handleScroll" @wheel.passive="releaseAnchor" @touchmove.passive="releaseAnchor"
      @pointerdown.capture="releaseAnchor" @keydown.capture="releaseAnchor">
      <div ref="contentRef" class="conversation-content" @click.capture="keepReadingPosition" @click="alignAfterClick">
        <div v-if="remaining && !pendingHistory" class="earlier-rounds">
          <button :disabled="revealing" @click="revealEarlier"><Icon name="chevron-down" :size="14" />查看更早的对话<span>还有 {{ remaining }} 轮</span></button>
        </div>
        <ConversationRound v-for="(group, index) in visibleRounds" :key="group.round" :round="group.round"
          :class="{ 'history-round': index + 1 < visibleRounds.length && group.items.length > 1,
            'new-round': index + 1 === visibleRounds.length && !!latestQuestion && latestQuestion === lastUserId }"
          :display-round="remaining + pendingHistory + index + 1" :editable-message-id="lastUserId" :messages="group.items"
          :preserve-order="group.round === readingRound" :show-rule="index > 0 || remaining + pendingHistory > 0"
          :active="isStreaming && index + 1 === visibleRounds.length" />
      </div>
    </div>
    <button v-if="!pinned" type="button" class="jump-bottom" aria-label="回到最新消息" title="回到最新消息" @click="jumpToLatest">
      <Icon name="chevron-down" :size="18" />
    </button>
  </div>
</template>

<style scoped>
.message-list { flex: 1; min-height: 0; position: relative; }
.messages-scroll { container-type: size; height: 100%; overflow-y: auto; padding: 30px var(--chat-inset) 12px; overscroll-behavior: contain; }
.conversation-content { width: 100%; max-width: var(--chat-max-width); margin: auto; }
/* Keep older answers searchable. Offscreen rounds use their last measured height
   and the browser anchors the reader while new sections become visible. */
@media screen {
  .new-round { min-block-size: 100cqh; }
  .history-round { content-visibility: auto; contain-intrinsic-block-size: auto 620px; }
}
.earlier-rounds { display: flex; justify-content: center; padding: 0 0 20px; }
.earlier-rounds button { display: flex; align-items: center; gap: 8px; padding: 8px 12px; border: 1px solid var(--border-color); border-radius: 8px; background: var(--bg-primary, var(--gray-0)); color: var(--text-secondary); font-size: var(--font-size-ui); }
.earlier-rounds button:hover { background: var(--bg-hover, var(--gray-50)); }
.earlier-rounds .ui-icon { transform: rotate(180deg); }
.earlier-rounds span { color: var(--text-muted); font-size: var(--font-size-meta); }
.jump-bottom { position: absolute; bottom: 10px; right: 12px; display: grid; place-items: center; width: 36px; height: 36px; border: 1px solid var(--border-color); background: var(--gray-0); border-radius: 50%; box-shadow: var(--shadow-md); color: var(--text-secondary); }
.jump-bottom:hover { background: var(--bg-surface-hover); color: var(--text-primary); }
@media(max-width:767px) {
  .message-list { display: flex; flex-direction: column; }
  .messages-scroll { flex: 1; min-height: 0; padding: 22px var(--chat-inset) 10px; }
  .jump-bottom { right: 8px; bottom: 6px; }
}
</style>
