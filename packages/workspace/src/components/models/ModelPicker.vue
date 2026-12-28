<script setup lang="ts">
import { computed, onDeactivated, ref, watch, type CSSProperties } from 'vue'
import { useDiscussion } from '@/composables/useDiscussion'
import { useModels } from '@/composables/useModels'
import { getLogoThumbnailForModel } from '@/utils/modelIcons'
import { getModelSource } from '@/utils/modelSource'
import Icon from '@/components/ui/Icon.vue'
const props = defineProps<{ disabled?: boolean }>()
const { modelLoadError } = useModels()
const { chatModels: enabledModels, discussionModels, selectedChiefId, selectedDiscussionIds, selectedSingleModelId, selectSingleModel,
  chatMode, isStreaming, setSidebarTab, discussionJudge, providers } = useDiscussion()
const open = ref(false)
const search = ref('')
const root = ref<HTMLElement>()
const trigger = ref<HTMLButtonElement>()
const searchInput = ref<HTMLInputElement>()
const menu = ref<HTMLElement>()
const menuStyle = ref<CSSProperties>({})
const providerMap = computed(() => new Map(providers.value.map(provider => [provider.id, provider])))
const choices = computed(() => enabledModels.value.map(model => {
  const provider = providerMap.value.get(model.provider_id)
  const source = getModelSource(model, provider)
  return { ...model, source, logo: getLogoThumbnailForModel(model, provider),
    searchText: [model.name, model.model_name, provider?.name, source.name, source.host].join(' ').toLowerCase(),
    detail: [model.name, model.model_name !== model.name && model.model_name, source.description,
      model.accepts_image && '支持图片', model.context_window && model.context_window.toLocaleString() + ' Token'].filter(Boolean).join(' · ') }
}))
const filtered = computed(() => {
  const query = search.value.toLowerCase().trim()
  return query ? choices.value.filter(model => model.searchText.includes(query)) : choices.value
})
const selectedModel = computed(() => choices.value.find(m => m.id === selectedSingleModelId.value))
const selectedIds = computed(() => new Set(discussionModels.value.map(model => model.id)))
function selected(id: string) {
  return chatMode.value === 'single' ? selectedSingleModelId.value === id : selectedIds.value.has(id)
}
function choose(id: string) {
  if (props.disabled || isStreaming.value) return
  if (chatMode.value === 'single') { selectSingleModel(id); close(); return }
  const ids = discussionModels.value.map(m => m.id)
  if (selectedChiefId.value === id && ids.includes(id)) selectedChiefId.value = null
  selectedDiscussionIds.value = ids.includes(id) ? ids.filter(value => value !== id) : [...ids, id]
}
function positionMenu() {
  if (!open.value || !trigger.value) return
  const rect = trigger.value.getBoundingClientRect()
  const viewport = window.visualViewport
  const top = viewport?.offsetTop || 0
  const left = viewport?.offsetLeft || 0
  const height = viewport?.height || window.innerHeight
  const width = viewport?.width || window.innerWidth
  const menuWidth = width < 768 ? width - 40 : Math.min(340, width - 24)
  const above = rect.top - top - 20
  const below = top + height - rect.bottom - 20
  // Anchor the nearest edge so filtering the model list cannot move the trigger.
  const upwards = above >= below
  menuStyle.value = {
    width: menuWidth + 'px',
    left: (width < 768 ? left + 20 : Math.max(left + 12, Math.min(rect.left, left + width - menuWidth - 12))) + 'px',
    maxHeight: Math.max(0, upwards ? above : below) + 'px',
    bottom: upwards ? (window.innerHeight - Math.min(rect.top - 8, top + height - 12)) + 'px' : 'auto',
    top: upwards ? 'auto' : Math.max(top + 12, rect.bottom + 8) + 'px',
  }
}
function toggle() {
  if (props.disabled || isStreaming.value) return
  if (!open.value) search.value = ''
  open.value = !open.value
}
function close() { open.value = false; trigger.value?.focus({ preventScroll: true }) }
function escape(event: KeyboardEvent) {
  if (!open.value || event.isComposing) return
  event.preventDefault()
  event.stopPropagation()
  close()
}
function leave(event: FocusEvent) {
  if (event.relatedTarget instanceof Node && !root.value?.contains(event.relatedTarget)) open.value = false
}
function outside(event: PointerEvent) { if (!root.value?.contains(event.target as Node)) open.value = false }
watch(open, (visible, _, onCleanup) => {
  if (!visible) return
  menu.value?.showPopover?.()
  positionMenu()
  searchInput.value?.focus({ preventScroll: true })
  document.addEventListener('pointerdown', outside)
  window.addEventListener('resize', positionMenu)
  window.addEventListener('scroll', positionMenu, true)
  window.visualViewport?.addEventListener('resize', positionMenu)
  window.visualViewport?.addEventListener('scroll', positionMenu)
  onCleanup(() => {
    document.removeEventListener('pointerdown', outside)
    window.removeEventListener('resize', positionMenu)
    window.removeEventListener('scroll', positionMenu, true)
    window.visualViewport?.removeEventListener('resize', positionMenu)
    window.visualViewport?.removeEventListener('scroll', positionMenu)
  })
}, { flush: 'post' })
onDeactivated(() => { open.value = false })
watch(() => props.disabled || isStreaming.value, value => { if (value) open.value = false })
</script>
<template>
  <div ref="root" class="model-picker" @keydown.esc="escape" @focusout="leave">
    <button ref="trigger" type="button" class="picker-trigger" :disabled="isStreaming || disabled" :aria-expanded="open" aria-haspopup="dialog" aria-label="选择模型" @click="toggle">
      <img v-if="chatMode === 'single' && selectedModel?.logo" :src="selectedModel.logo" alt="" />
      <Icon v-else :name="chatMode === 'single' ? 'model' : 'users'" :size="15" />
      <span v-if="chatMode === 'single'">{{ selectedModel?.name || '选择模型' }}</span>
      <span v-else><span class="picker-count" :style="{ width: String(choices.length).length + 'ch' }">{{ discussionModels.length }}</span> 个模型</span>
      <Icon name="chevron-down" :size="12" />
    </button>
    <div v-if="open" ref="menu" popover="manual" class="picker-menu" :style="menuStyle" role="dialog" aria-label="模型选择">
      <header><strong>{{ chatMode === 'single' ? '聊天模型' : '参与讨论的模型' }}</strong><button class="icon-button" aria-label="关闭模型选择" @click="close"><Icon name="x" :size="15" /></button></header>
      <label class="picker-search"><Icon name="search" :size="15" /><input ref="searchInput" v-model="search" placeholder="搜索模型或供应商…" aria-label="搜索可用模型" /></label>
      <div class="picker-options" :style="{ '--rows': Math.max(1, Math.min(4, choices.length)) }">
        <div v-for="model in filtered" :key="model.id" class="picker-row">
          <button class="picker-option" :title="model.detail" :aria-description="model.detail" :aria-pressed="selected(model.id)" @click="choose(model.id)">
            <span class="picker-avatar"><img v-if="model.logo" :src="model.logo" alt="" /><Icon v-else name="model" :size="18" /></span>
            <span class="picker-identity">
              <strong>{{ model.name }}</strong>
              <small>{{ model.source.name }}<span v-if="model.accepts_image"> · 支持图片</span></small>
            </span>
            <span class="picker-check" :class="{ checked: selected(model.id) }"><Icon v-if="selected(model.id)" name="check" :size="12" /></span>
          </button>
          <button v-if="chatMode === 'discussion'" class="judge-choice" :disabled="!selected(model.id)"
            :aria-label="`由${model.name}汇总`" :title="discussionJudge?.id === model.id ? '本轮汇总模型' : '设为本轮汇总模型'"
            :aria-pressed="discussionJudge?.id === model.id" @click="selectedChiefId = model.id">
            <Icon name="star" :size="16" :weight="discussionJudge?.id === model.id ? 'fill' : 'regular'" />
          </button>
        </div>
        <p v-if="!filtered.length" class="picker-empty">{{ enabledModels.length ? '没有匹配的模型' : modelLoadError || '暂无可用模型' }}</p>
      </div>
      <footer>
        <button @click="open = false; setSidebarTab('models')"><Icon name="settings" :size="14" />管理模型</button>
        <span v-if="chatMode === 'discussion' && discussionJudge" class="picker-note" :title="discussionJudge.name">
          {{ discussionModels.length === 1 ? '直接回答' : '由 ' + discussionJudge.name + ' 汇总' }}
        </span>
        <button v-if="chatMode === 'discussion'" @click="close">完成</button>
      </footer>
    </div>
  </div>
</template>
<style scoped>
.model-picker { position: relative; min-width: 0; }
.picker-trigger { display: flex; align-items: center; gap: 7px; max-width: min(250px, 100%); padding: 7px 8px; border: 0; border-radius: 7px; background: transparent; color: var(--gray-600); font-size: var(--font-size-ui); }
.picker-trigger:hover, .picker-trigger[aria-expanded=true] { background: var(--gray-100); color: var(--gray-950); }
.picker-trigger > span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.picker-count { display: inline-block; text-align: right; font-variant-numeric: tabular-nums; }
.picker-trigger img { width: 16px; height: 16px; object-fit: contain; }
.picker-menu { position: fixed; inset: auto; z-index: 40; margin: 0; overflow-y: auto; overscroll-behavior: contain; width: 340px; background: var(--gray-0); color: inherit; border: 1px solid var(--gray-200); border-radius: 14px; box-shadow: 0 10px 40px var(--alpha-00000012), 0 2px 5px var(--alpha-00000006); padding: 8px; }
header { display: flex; align-items: center; justify-content: space-between; padding: 2px 5px 6px 10px; }
header strong { font-size: var(--font-size-ui); font-weight: 550; }
.picker-search { display: flex; align-items: center; gap: 8px; padding: 9px 10px; border: 1px solid var(--gray-200); border-radius: 8px; color: var(--gray-500); }
.picker-search input { outline: none; border: 0; min-width: 0; width: 100%; font-size: var(--font-size-ui); }
.picker-options { height: min(calc(var(--rows) * 4.1rem + 12px), 35vh); overflow-y: auto; padding: 6px 0; overscroll-behavior: contain; }
.picker-row { display: flex; align-items: center; height: 4.1rem; gap: 2px; }
.judge-choice:disabled { visibility: hidden; }
.judge-choice { display: grid; place-items: center; flex-shrink: 0; width: 32px; height: 36px; border: 0; border-radius: 7px; background: none; color: var(--gray-400); }
.judge-choice[aria-pressed=true] { color: var(--tint-e8ad19); }
.judge-choice:hover { background: var(--gray-100); }
.picker-option { width: 100%; min-width: 0; display: flex; align-items: center; gap: 10px; text-align: left; padding: 10px 8px; background: none; border: 0; border-radius: 7px; }
.picker-option:hover { background: var(--gray-50); }
.picker-avatar { width: 30px; height: 30px; display: grid; place-items: center; border: 1px solid var(--gray-100); border-radius: 8px; flex-shrink: 0; }
.picker-avatar img { width: 20px; height: 20px; object-fit: contain; }
.picker-identity { flex: 1; min-width: 0; }
.picker-identity strong { display: block; font-size: var(--font-size-ui); font-weight: 500; white-space: nowrap; text-overflow: ellipsis; overflow: hidden; }
.picker-identity small { display: block; font-size: var(--font-size-caption); color: var(--gray-500); margin-top: 3px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.picker-check { display: grid; place-items: center; width: 16px; height: 16px; flex-shrink: 0; border: 1px solid var(--gray-200); border-radius: 4px; }
.picker-check.checked { color: var(--gray-0); background: var(--gray-950); border-color: var(--gray-950); }
.picker-note { font-size: var(--font-size-caption); color: var(--text-tertiary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
footer { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 4px 4px; border-top: 1px solid var(--border-color-light); }
footer button { display: inline-flex; flex-shrink: 0; gap: 6px; align-items: center; padding: 7px; border: 0; background: var(--gray-50); border-radius: 6px; color: var(--gray-700); font-size: var(--font-size-meta); }
.picker-empty { padding: 24px 8px; font-size: var(--font-size-ui); color: var(--gray-600); text-align: center; }
@media(max-width:767px) { .picker-trigger { max-width: min(170px, 100%); font-size: var(--font-size-meta); gap: 5px; } }
</style>
