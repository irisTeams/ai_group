<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import Icon from '@/components/ui/Icon.vue'
import type { AttachmentDraft, ChatAttachment } from '@/types/attachments'
import { fileExtension, formatBytes } from '@/utils/attachmentFiles'

const props = defineProps<{ items: AttachmentDraft[]; disabled: boolean }>()
const emit = defineEmits<{
  preview: [attachment: ChatAttachment]
  retry: [item: AttachmentDraft]
  remove: [key: string]
}>()
const tray = ref<HTMLElement>()
const rail = ref<HTMLElement>()
const columns = ref(3)
const paged = computed(() => props.items.length > columns.value)
const before = ref(false)
const after = ref(false)
let observer: ResizeObserver | undefined

function updateEdges() {
  const node = rail.value
  if (!node) return
  before.value = node.scrollLeft > 1
  after.value = node.scrollWidth - node.clientWidth - node.scrollLeft > 1
}
function step(direction: number) {
  const node = rail.value
  if (!node) return
  const item = node.firstElementChild as HTMLElement
  const gap = parseFloat(getComputedStyle(node).columnGap)
  node.scrollBy({ left: direction * columns.value * (item.getBoundingClientRect().width + gap) })
}
function wheel(event: WheelEvent) {
  const node = rail.value
  if (!node || event.ctrlKey || event.shiftKey || event.deltaX || !event.deltaY) return
  if (event.deltaY > 0 ? !after.value : !before.value) return
  event.preventDefault()
  const item = node.firstElementChild as HTMLElement
  node.scrollBy({ left: Math.sign(event.deltaY) * item.offsetWidth, behavior: 'smooth' })
}
function revealNewest() {
  const node = rail.value
  if (!node) return
  node.scrollLeft = node.scrollWidth
  updateEdges()
}
function measure() {
  const width = tray.value!.clientWidth
  columns.value = width >= 670 ? 3 : width >= 460 ? 2 : 1
  void nextTick(updateEdges)
}
watch(() => props.items.length, (next, old) => {
  if (next > old) revealNewest()
  else updateEdges()
}, { flush: 'post' })
onMounted(() => {
  measure()
  observer = new ResizeObserver(measure)
  observer.observe(tray.value!)
  void nextTick(revealNewest)
})
onUnmounted(() => observer?.disconnect())
</script>

<template>
  <div ref="tray" class="attachment-tray" :class="{ paged }" :style="{ '--columns': columns }">
    <div ref="rail" class="composer-attachments" role="list" aria-label="待发送附件" @scroll="updateEdges" @wheel="wheel">
      <article v-for="item in items" :key="item.key" class="attachment-chip" role="listitem"
        :class="{ failed: item.status === 'error' }">
        <button type="button" class="attachment-open" :disabled="item.status !== 'ready'"
          :title="item.error || item.file.name" :aria-label="'预览 ' + item.file.name"
          @click="item.attachment && emit('preview', item.attachment)">
          <img v-if="item.preview" :src="item.preview" alt="" />
          <span v-else class="attachment-file-mark" :data-ext="fileExtension(item.file.name)" aria-hidden="true">
            <Icon name="proposal" :size="20" />
          </span>
          <span class="attachment-copy">
            <strong dir="auto">{{ item.file.name }}</strong>
            <small v-if="item.status === 'uploading'" role="status">{{ item.progress < 100 ? '上传中 ' + item.progress + '%' : '解析中…' }}</small>
            <small v-else-if="item.status === 'error'" class="attachment-error" role="alert">{{ item.error }}</small>
            <small v-else>{{ fileExtension(item.file.name).slice(1).toUpperCase() }} · {{ formatBytes(item.file.size) }}</small>
          </span>
        </button>
        <button v-if="item.status === 'error'" type="button" class="icon-button" :disabled="disabled"
          :aria-label="'重试 ' + item.file.name" :title="item.error" @click="emit('retry', item)">
          <Icon name="refresh" :size="15" />
        </button>
        <button type="button" class="attachment-remove icon-button" :disabled="disabled" :aria-label="'移除 ' + item.file.name"
          title="移除附件" @click="emit('remove', item.key)"><Icon name="x" :size="14" /></button>
      </article>
    </div>
    <button v-if="paged" :disabled="!before" class="rail-control left" type="button" aria-label="查看前面的附件" @click="step(-1)">
      <Icon name="chevron-right" :size="14" />
    </button>
    <button v-if="paged" :disabled="!after" class="rail-control right" type="button" aria-label="查看后面的附件" @click="step(1)">
      <Icon name="chevron-right" :size="14" />
    </button>
  </div>
</template>

<style scoped>
.attachment-tray { position: relative; margin: 10px 10px 0; }
.composer-attachments {
  display: flex; gap: 8px; padding: 3px; overflow-x: auto; scrollbar-width: none;
  overscroll-behavior-inline: contain; scroll-snap-type: x mandatory; scroll-padding-inline: 3px;
}
.composer-attachments::-webkit-scrollbar { display: none; }
.attachment-chip {
  display: flex; align-items: center; gap: 2px; padding: 6px;
  flex: 0 0 min(244px, calc((100% + 8px) / var(--columns) - 8px));
  scroll-snap-align: start;
  min-width: 0; border: 1px solid var(--border-color); border-radius: 11px; background: var(--bg-surface);
}
.paged .composer-attachments { margin-inline: 26px; }
.paged .attachment-chip { flex-basis: calc((100% + 8px) / var(--columns) - 8px); }
.attachment-chip.failed { border-color: var(--color-danger-border); }
.attachment-open {
  flex: 1; display: flex; align-items: center; min-width: 0; gap: 10px; padding: 0;
  background: none; border: none; border-radius: 6px; text-align: left;
}
.attachment-open:disabled { opacity: 1; }
.attachment-open img, .attachment-file-mark { width: 38px; height: 38px; border-radius: 7px; object-fit: cover; flex: none; }
.attachment-file-mark {
  display: grid; place-items: center; background: var(--bg-surface-hover); color: var(--text-secondary);
}
.attachment-file-mark[data-ext=".pdf"] { background: #c44b4216; color: light-dark(#ae403b, #fa968d); }
.attachment-file-mark:is([data-ext=".xlsx"], [data-ext=".csv"]) { background: #17815917; color: light-dark(#167053, #60d6ad); }
.attachment-file-mark:is([data-ext=".docx"], [data-ext=".md"]) { background: #487cea17; color: light-dark(#2d5da9, #9ebef6); }
.attachment-copy { min-width: 0; }
.attachment-copy strong, .attachment-copy small { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; line-height: 1.4; }
.attachment-copy strong { font-size: var(--font-size-ui); font-weight: 500; color: var(--text-primary); }
.attachment-copy small { font-size: var(--font-size-meta); margin-top: 1px; color: var(--text-secondary); }
.attachment-copy .attachment-error { color: var(--color-danger); }
.attachment-chip .icon-button { flex: none; width: 26px; height: 30px; }
.rail-control {
  position: absolute; top: 50%; transform: translateY(-50%); display: grid; place-items: center;
  width: 28px; height: 36px; border-radius: 9px; background: transparent; color: var(--text-primary);
  border: 0; padding: 0;
}
.rail-control:not(:disabled):hover { background: var(--bg-surface-hover); }
.rail-control:disabled { opacity: .32; }
.rail-control.left { left: -3px; }
.rail-control.left :deep(svg) { transform: rotate(180deg); }
.rail-control.right { right: -3px; }
@container composer (max-width: 450px) {
  .attachment-tray { margin: 7px 8px 0; }
  .attachment-chip { flex-basis: 100%; }
  .attachment-chip .icon-button { width: 30px; height: 34px; }
}
</style>
