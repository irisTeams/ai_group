<script setup lang="ts" generic="T extends string">
import { computed, nextTick, onDeactivated, onUnmounted, ref, useId, watch } from 'vue'
import Icon from '@/components/ui/Icon.vue'
const props = defineProps<{ modelValue: T; options: { value: string; label: string; hint?: string }[]; label: string; id?: string; disabled?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: T] }>()
const listId = useId()
const root = ref<HTMLElement>()
const trigger = ref<HTMLButtonElement>()
const menu = ref<HTMLElement>()
const open = ref(false)
const active = ref(0)
const position = ref<Record<string, string>>({})
const selected = computed(() => props.options.find(item => item.value === props.modelValue))
let typed = ''
let typedAt = 0
let observer: ResizeObserver | undefined
function place() {
  const rect = trigger.value?.getBoundingClientRect()
  if (!rect || !menu.value) return
  const margin = 10
  const gap = 6
  const below = window.innerHeight - rect.bottom - margin - gap
  const above = rect.top - margin - gap
  const upwards = below < Math.min(menu.value.scrollHeight, 220) && above > below
  const width = Math.min(Math.max(rect.width, 200), window.innerWidth - margin * 2)
  position.value = {
    width: `${width}px`,
    left: `${Math.max(margin, Math.min(rect.left, window.innerWidth - width - margin))}px`,
    top: upwards ? 'auto' : `${rect.bottom + gap}px`,
    bottom: upwards ? `${window.innerHeight - rect.top + gap}px` : 'auto',
    maxHeight: `${Math.max(48, Math.min(280, upwards ? above : below))}px`,
  }
}
function close() {
  menu.value?.hidePopover?.()
  open.value = false
  typed = ''
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', focusOutside)
  window.removeEventListener('resize', place)
  window.removeEventListener('scroll', place, true)
  observer?.disconnect()
}
async function reveal() {
  if (props.disabled || !props.options.length) return
  open.value = true
  active.value = Math.max(0, props.options.findIndex(item => item.value === props.modelValue))
  await nextTick()
  if (!open.value) return
  menu.value?.showPopover?.()
  place()
  await nextTick()
  if (!open.value) return
  scrollActive()
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', focusOutside)
  window.addEventListener('resize', place)
  window.addEventListener('scroll', place, true)
  observer = new ResizeObserver(place)
  if (trigger.value) observer.observe(trigger.value)
}
function toggle() { if (open.value) close(); else void reveal() }
function choose(index: number) {
  if (props.disabled) return
  const option = props.options[index]
  if (option) emit('update:modelValue', option.value as T)
  close()
  trigger.value?.focus({ preventScroll: true })
}
function scrollActive() {
  const option = menu.value?.querySelectorAll<HTMLElement>('[role="option"]')[active.value]
  if (!menu.value || !option) return
  if (option.offsetTop < menu.value.scrollTop) menu.value.scrollTop = option.offsetTop
  else if (option.offsetTop + option.offsetHeight > menu.value.scrollTop + menu.value.clientHeight) menu.value.scrollTop = option.offsetTop + option.offsetHeight - menu.value.clientHeight
}
async function key(event: KeyboardEvent) {
  if (props.disabled || !props.options.length) return
  if (['ArrowDown', 'ArrowUp', 'Home', 'End', 'Enter', ' '].includes(event.key)) event.preventDefault()
  if (event.key === 'Escape') { if (open.value) { event.stopPropagation(); event.preventDefault(); close() }; return }
  if (event.key === 'Tab') { close(); return }
  if (!open.value && ['ArrowDown', 'ArrowUp', 'Home', 'End', 'Enter', ' '].includes(event.key)) {
    await reveal()
    if (event.key === 'Home') active.value = 0
    if (event.key === 'End') active.value = props.options.length - 1
  } else if (open.value) {
    if (event.key === 'ArrowDown') active.value = (active.value + 1) % props.options.length
    if (event.key === 'ArrowUp') active.value = (active.value - 1 + props.options.length) % props.options.length
    if (event.key === 'Home') active.value = 0
    if (event.key === 'End') active.value = props.options.length - 1
    if (event.key === 'Enter' || event.key === ' ') choose(active.value)
  }
  if (event.key.length === 1 && event.key !== ' ' && !event.ctrlKey && !event.metaKey && !event.altKey && !event.isComposing) {
    event.preventDefault()
    if (!open.value) await reveal()
    typed = Date.now() - typedAt > 600 ? event.key : typed + event.key
    typedAt = Date.now()
    const match = props.options.findIndex(option => option.label.toLocaleLowerCase().startsWith(typed.toLocaleLowerCase()))
    if (match >= 0) active.value = match
  }
  await nextTick()
  scrollActive()
}
function outside(event: PointerEvent) { if (event.target instanceof Node && !root.value?.contains(event.target)) close() }
function focusOutside(event: FocusEvent) { if (event.target instanceof Node && !root.value?.contains(event.target)) close() }
watch(() => [props.disabled, props.options.length], () => {
  if (props.disabled || !props.options.length) close()
  active.value = Math.min(active.value, Math.max(0, props.options.length - 1))
})
onDeactivated(close)
onUnmounted(close)
</script>
<template>
  <div ref="root" class="choice-select">
    <button :id="id" ref="trigger" type="button" class="choice-trigger" role="combobox" :aria-label="label" aria-haspopup="listbox" :aria-expanded="open" :aria-controls="open ? listId : undefined" :aria-activedescendant="open ? `${listId}-${active}` : undefined" :disabled="disabled || !options.length" @click="toggle" @keydown="key"><span>{{ selected?.label || label }}</span><Icon name="chevron-down" :size="14" /></button>
    <div v-if="open" :id="listId" ref="menu" popover="manual" class="choice-options" :style="position" role="listbox" :aria-label="label" @keydown="key"><button v-for="(item, index) in options" :id="`${listId}-${index}`" :key="item.value" type="button" role="option" tabindex="-1" :aria-selected="item.value === modelValue" :class="{ focused: active === index }" @pointermove="active = index" @pointerdown.prevent @click="choose(index)"><span>{{ item.label }}<small v-if="item.hint">{{ item.hint }}</small></span><Icon v-if="item.value === modelValue" name="check" :size="14" /></button></div>
  </div>
</template>
<style scoped>
.choice-select { position: relative; min-width: 0; }
.choice-trigger { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; min-height: 38px; border: 1px solid var(--border-color-input); border-radius: 8px; padding: 10px 12px; background: var(--bg-surface); color: var(--text-secondary); text-align: left; font-size: var(--font-size-ui); transition: border-color 140ms, box-shadow 140ms; }
.choice-trigger span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.choice-trigger > svg { flex-shrink: 0; color: var(--text-tertiary); transition: transform 160ms; }
.choice-trigger[aria-expanded="true"] { border-color: var(--border-color-strong); box-shadow: 0 0 0 3px var(--alpha-00000005); }
.choice-trigger[aria-expanded="true"] > svg { transform: rotate(180deg); }
.choice-trigger:disabled { opacity: .65; cursor: default; }
.choice-options { position: fixed; inset: auto; margin: 0; z-index: 100; overflow-y: auto; overscroll-behavior: contain; background: var(--bg-surface); color: var(--text-primary); padding: 5px; border: 1px solid var(--border-color); border-radius: 10px; box-shadow: 0 8px 28px var(--alpha-00000012), 0 1px 3px var(--alpha-00000008); }
.choice-options button { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; min-height: 38px; text-align: left; border: 0; border-radius: 6px; background: transparent; padding: 9px 10px; font-size: var(--font-size-ui); }
.choice-options button > span { min-width: 0; overflow-wrap: anywhere; }
.choice-options button > svg { flex-shrink: 0; }
.choice-options button.focused { background: var(--gray-100); }
.choice-options small { display: block; margin-top: 4px; color: var(--text-tertiary); font-size: var(--font-size-meta); line-height: 1.6; }
@media (max-width: 480px) { .choice-trigger, .choice-options button { min-height: 44px; } }
@media (prefers-reduced-motion: reduce) { .choice-trigger, .choice-trigger > svg { transition: none; } }
</style>
