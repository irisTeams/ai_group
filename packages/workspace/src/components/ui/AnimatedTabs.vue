<script setup lang="ts" generic="T extends string">
import { nextTick, onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import Icon from '@/components/ui/Icon.vue'

const props = withDefaults(defineProps<{
  modelValue: T
  options: { value: string; label: string; icon?: string }[]
  label: string
  panelId: string
  variant?: 'underline' | 'segment'
}>(), { variant: 'underline' })
const emit = defineEmits<{ 'update:modelValue': [value: T] }>()
const list = ref<HTMLElement>()
const indicator = ref({ width: '0px', transform: 'translateX(0px)' })
let observer: ResizeObserver | undefined
function measure() {
  const active = list.value?.querySelector<HTMLElement>('[aria-selected="true"]')
  if (active) indicator.value = { width: `${active.offsetWidth}px`, transform: `translateX(${active.offsetLeft}px)` }
}
function select(value: string) { emit('update:modelValue', value as T) }
async function key(event: KeyboardEvent, index: number) {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key) || !props.options.length) return
  event.preventDefault()
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? props.options.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + props.options.length) % props.options.length
  select(props.options[next]!.value)
  await nextTick()
  const target = list.value?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]
  target?.focus({ preventScroll: true })
  target?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' })
}
watch(() => [props.modelValue, props.options], () => { void nextTick(measure) }, { deep: true })
onMounted(() => {
  measure()
  observer = new ResizeObserver(measure)
  if (list.value) observer.observe(list.value)
  void document.fonts.ready.then(() => measure())
})
onActivated(() => { void nextTick(measure) })
onUnmounted(() => observer?.disconnect())
</script>

<template>
  <div class="tabs-scroll" :class="`tabs-${variant}`">
    <div ref="list" class="animated-tabs" role="tablist" :aria-label="label">
      <span class="tab-indicator" aria-hidden="true" :style="indicator" />
      <button v-for="(option, index) in options" :id="`${panelId}-tab-${option.value}`" :key="option.value" type="button" role="tab" :aria-selected="modelValue === option.value" :aria-controls="panelId" :tabindex="modelValue === option.value ? 0 : -1" @click="select(option.value)" @keydown="key($event, index)"><Icon v-if="option.icon" :name="option.icon" :size="15" /><span>{{ option.label }}</span></button>
    </div>
  </div>
</template>

<style scoped>
.tabs-scroll { max-width: 100%; overflow-x: auto; scrollbar-width: thin; margin: 20px 0 24px; border-bottom: 1px solid var(--border-color); }
.animated-tabs { position: relative; display: flex; width: max-content; min-width: 100%; gap: 22px; }
.animated-tabs button { position: relative; z-index: 1; display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; gap: 7px; min-height: 42px; border: 0; padding: 11px 2px; background: transparent; color: var(--text-tertiary); font-size: var(--font-size-ui); white-space: nowrap; transition: color 140ms; }
.animated-tabs button:hover, .animated-tabs button[aria-selected="true"] { color: var(--text-primary); }
.animated-tabs button:focus-visible { outline-offset: -3px; border-radius: 5px; }
.tab-indicator { position: absolute; left: 0; bottom: 0; height: 2px; border-radius: 2px; background: var(--text-primary); transition: transform 180ms cubic-bezier(.2,.8,.2,1), width 180ms cubic-bezier(.2,.8,.2,1); }
.tabs-segment { border: 0; border-radius: 9px; background: var(--gray-100); padding: 3px; width: max-content; }
.tabs-segment .animated-tabs { gap: 3px; }
.tabs-segment button { padding: 8px 14px; min-height: 34px; }
.tabs-segment .tab-indicator { top: 0; height: 100%; background: var(--bg-surface); border: 1px solid var(--gray-200); border-radius: 7px; box-shadow: var(--shadow-sm); }
@media (max-width: 480px) { .animated-tabs { gap: 16px; } .animated-tabs button { min-height: 44px; } .tabs-segment button { padding: 9px 11px; } }
@media (prefers-reduced-motion: reduce) { .tab-indicator, .animated-tabs button { transition: none; } }
</style>
