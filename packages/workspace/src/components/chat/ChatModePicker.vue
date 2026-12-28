<script setup lang="ts">
import { computed, nextTick, onDeactivated, onMounted, onUnmounted, ref, useId, watch } from 'vue'
import type { CSSProperties } from 'vue'
import type { ChatMode } from '@/types'
import Icon from '@/components/ui/Icon.vue'

const mode = defineModel<ChatMode>({ required: true })
const props = defineProps<{ disabled?: boolean }>()
const options: { value: ChatMode; label: string; icon: string }[] = [
  { value: 'discussion', label: '多模型讨论', icon: 'discussion' },
  { value: 'single', label: '单模型聊天', icon: 'chat' },
]
const current = computed(() => options.find(option => option.value === mode.value) || options[0]!)
const open = ref(false)
const focusedIndex = ref(0)
const root = ref<HTMLElement>()
const trigger = ref<HTMLButtonElement>()
const menu = ref<HTMLElement>()
const menuId = useId()
const menuStyle = ref<CSSProperties>({})

function positionMenu() {
  if (!open.value || !trigger.value || !menu.value) return
  const rect = trigger.value.getBoundingClientRect()
  const viewport = window.visualViewport
  const viewTop = viewport?.offsetTop || 0
  const viewLeft = viewport?.offsetLeft || 0
  const viewHeight = viewport?.height || window.innerHeight
  const viewWidth = viewport?.width || window.innerWidth
  const width = Math.min(288, viewWidth - 24)
  const above = Math.max(0, rect.top - viewTop - 8)
  const below = Math.max(0, viewTop + viewHeight - rect.bottom - 8)
  const height = menu.value.scrollHeight
  const placeAbove = above >= height || above > below
  const maxHeight = Math.max(0, (placeAbove ? above : below) - 12)
  const top = placeAbove ? rect.top - 8 - Math.min(height, maxHeight) : rect.bottom + 8
  menuStyle.value = {
    width: `${width}px`, maxHeight: `${maxHeight}px`, top: `${Math.max(viewTop + 12, top)}px`,
    left: `${Math.max(viewLeft + 12, Math.min(rect.left, viewLeft + viewWidth - width - 12))}px`,
  }
}

function focusOption(index: number) {
  focusedIndex.value = (index + options.length) % options.length
  menu.value?.querySelectorAll<HTMLButtonElement>('[role="option"]')[focusedIndex.value]?.focus({ preventScroll: true })
}

async function show(index = options.findIndex(option => option.value === mode.value)) {
  if (props.disabled) return
  open.value = true
  await nextTick()
  if (!open.value) return
  positionMenu()
  focusOption(index)
}

function close(restoreFocus = false) {
  open.value = false
  if (restoreFocus) trigger.value?.focus({ preventScroll: true })
}

function choose(value: ChatMode) {
  if (props.disabled) return
  mode.value = value
  close(true)
}

function outside(event: Event) {
  if (open.value && !root.value?.contains(event.target as Node) && !menu.value?.contains(event.target as Node)) close()
}

function onMenuKeydown(event: KeyboardEvent) {
  if (event.key === 'Tab') {
    // Return to the trigger so normal Tab order continues inside the composer.
    close(true)
    return
  }
  const actions: Record<string, () => void> = {
    ArrowDown: () => focusOption(focusedIndex.value + 1),
    ArrowUp: () => focusOption(focusedIndex.value - 1),
    Home: () => focusOption(0),
    End: () => focusOption(options.length - 1),
    Escape: () => close(true),
  }
  const action = actions[event.key]
  if (action) { event.preventDefault(); action() }
}

watch(() => props.disabled, disabled => { if (disabled) close() })
onDeactivated(() => close())
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
  window.addEventListener('resize', positionMenu)
  window.addEventListener('scroll', positionMenu, true)
  window.visualViewport?.addEventListener('resize', positionMenu)
  window.visualViewport?.addEventListener('scroll', positionMenu)
})
onUnmounted(() => {
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', outside)
  window.removeEventListener('resize', positionMenu)
  window.removeEventListener('scroll', positionMenu, true)
  window.visualViewport?.removeEventListener('resize', positionMenu)
  window.visualViewport?.removeEventListener('scroll', positionMenu)
})
</script>

<template>
  <div ref="root" class="chat-mode-picker">
    <button ref="trigger" type="button" class="mode-trigger" :disabled="disabled"
      :aria-label="`对话模式：${current.label}`" aria-haspopup="listbox" :aria-expanded="open" :aria-controls="open ? menuId : undefined"
      @click="open ? close() : show()" @keydown.down.prevent="show()" @keydown.up.prevent="show(options.length - 1)" @keydown.esc.stop.prevent="close(true)">
      <Icon :name="current.icon" :size="15" /><span>{{ current.label }}</span><Icon class="mode-chevron" name="chevron-down" :size="12" />
    </button>
    <Teleport to="body">
      <div v-if="open" :id="menuId" ref="menu" class="mode-menu" :style="menuStyle" role="listbox" aria-label="对话模式" @keydown.stop="onMenuKeydown">
        <div class="mode-menu-heading" aria-hidden="true">聊天方式</div>
        <button v-for="(option, index) in options" :key="option.value" type="button" role="option"
          class="mode-option" :aria-selected="mode === option.value" :tabindex="focusedIndex === index ? 0 : -1"
          @focus="focusedIndex = index" @click="choose(option.value)">
          <span class="mode-option-icon"><Icon :name="option.icon" :size="19" /></span>
          <span class="mode-option-copy"><strong>{{ option.label }}</strong></span>
          <Icon v-if="mode === option.value" class="mode-check" name="check" :size="16" />
        </button>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.chat-mode-picker { flex-shrink: 0; }
.mode-trigger { display: flex; align-items: center; gap: 7px; padding: 7px 8px; min-height: 32px; border: 0; border-radius: 7px; background: transparent; color: var(--gray-700); font-size: var(--font-size-ui); white-space: nowrap; }
.mode-trigger:hover:not(:disabled), .mode-trigger[aria-expanded=true] { background: var(--gray-100); color: var(--gray-950); }
.mode-chevron { transition: transform .15s; }
.mode-trigger[aria-expanded=true] .mode-chevron { transform: rotate(180deg); }
.mode-menu { position: fixed; z-index: 80; width: 288px; max-width: calc(100vw - 24px); overflow-y: auto; overscroll-behavior: contain; padding: 6px; border: 1px solid var(--gray-200); border-radius: 12px; background: var(--gray-0); box-shadow: 0 8px 28px var(--alpha-00000012), 0 2px 6px var(--alpha-00000006); }
.mode-menu-heading { padding: 7px 9px 8px; color: var(--gray-500); font-size: var(--font-size-meta); }
.mode-option { display: flex; align-items: center; gap: 10px; width: 100%; padding: 10px 8px; border: 0; border-radius: 7px; background: transparent; text-align: left; color: var(--gray-700); }
.mode-option:hover, .mode-option:focus-visible { background: var(--gray-50); }
.mode-option[aria-selected=true] { background: var(--gray-100); color: var(--gray-950); }
.mode-option:focus-visible { outline-offset: -2px; }
.mode-option + .mode-option { margin-top: 3px; }
.mode-option-icon { display: grid; place-items: center; width: 32px; height: 32px; flex-shrink: 0; border: 1px solid var(--gray-100); border-radius: 8px; background: var(--gray-0); }
.mode-option-copy { flex: 1; min-width: 0; }
.mode-option-copy strong { display: block; font-size: var(--font-size-ui); font-weight: 550; }
.mode-option-copy small { display: block; margin-top: 4px; font-size: var(--font-size-caption); line-height: 1.5; color: var(--gray-500); }
.mode-check { flex-shrink: 0; }
@media(max-width:767px) { .mode-trigger { font-size: var(--font-size-meta); gap: 5px; } }
</style>
