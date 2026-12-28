<script setup lang="ts">
import { computed, type Component } from 'vue'
import { PhChats, PhChatCircle, PhArrowUp, PhStop, PhUser, PhCpu, PhFileText,
  PhChatCircleDots, PhCheckCircle, PhSlidersHorizontal, PhBooks, PhSidebarSimple,
  PhPlus, PhPencilSimple, PhTrash, PhStar, PhDatabase, PhSortAscending, PhX,
  PhCheck, PhCaretDown, PhCaretRight, PhArrowLeft, PhArrowUpRight, PhMagnifyingGlass,
  PhArrowsClockwise, PhInfo, PhCopy, PhArrowsOut, PhStack, PhUsers,
  PhGitBranch, PhCode, PhColumns, PhWarningCircle, PhCircleNotch, PhDownloadSimple, PhUploadSimple, PhGlobe, PhFolderOpen, PhSun, PhMoon, PhMonitor, PhPaperclip, PhImage } from '@phosphor-icons/vue'
const props = withDefaults(defineProps<{ name: string; size?: number; strokeWidth?: number; weight?: 'regular' | 'bold' | 'fill' }>(), { size: 18, strokeWidth: 1.8 })
const icons: Record<string, Component> = {
  discussion: PhChats, chat: PhChatCircle, send: PhArrowUp, 'arrow-up': PhArrowUp, stop: PhStop,
  user: PhUser, bot: PhCpu, model: PhCpu, proposal: PhFileText, debate: PhChatCircleDots,
  aggregation: PhCheckCircle, settings: PhSlidersHorizontal, book: PhBooks, panel: PhSidebarSimple,
  plus: PhPlus, edit: PhPencilSimple, trash: PhTrash, star: PhStar, database: PhDatabase,
  rank: PhSortAscending, x: PhX, close: PhX, check: PhCheck, 'chevron-down': PhCaretDown,
  'chevron-right': PhCaretRight, 'arrow-left': PhArrowLeft, 'arrow-up-right': PhArrowUpRight,
  search: PhMagnifyingGlass, refresh: PhArrowsClockwise, info: PhInfo, copy: PhCopy,
  expand: PhArrowsOut, layers: PhStack, users: PhUsers, branches: PhGitBranch,
  code: PhCode, compare: PhColumns, warning: PhWarningCircle, loading: PhCircleNotch, download: PhDownloadSimple,
  sun: PhSun, moon: PhMoon, monitor: PhMonitor, paperclip: PhPaperclip, image: PhImage,
  upload: PhUploadSimple, globe: PhGlobe, folder: PhFolderOpen,
}
const glyph = computed(() => icons[props.name] || PhCpu)
</script>
<template><component :is="glyph" :size="size" :weight="weight || (strokeWidth > 2 ? 'bold' : 'regular')" class="ui-icon" aria-hidden="true" /></template>
<style scoped>.ui-icon { flex-shrink: 0; vertical-align: middle; }</style>
