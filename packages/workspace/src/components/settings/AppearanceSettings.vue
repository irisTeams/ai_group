<script setup lang="ts">
import { useTheme, type ThemePreference, type TextSize } from '@/composables/useTheme'
import { readingLimits, useReadingPreferences, type ReadingOption } from '@/composables/useReadingPreferences'
import Icon from '@/components/ui/Icon.vue'
const { preference, setTheme, textSize, setTextSize } = useTheme()
const { font, inset, reading, setReading, resetReading } = useReadingPreferences()
function change(option: ReadingOption, event: Event) {
  const input = event.target as HTMLInputElement
  setReading(option, input.value === '' ? null : input.valueAsNumber)
  input.value = option === 'inset' && inset.value === null ? '' : String(reading.value[option])
}
const sizes: { value: TextSize; label: string }[] = [
  { value: 'compact', label: '紧凑' }, { value: 'standard', label: '标准' }, { value: 'large', label: '大号' },
]
const choices: { value: ThemePreference; label: string; icon: string }[] = [
  { value: 'light', label: '浅色', icon: 'sun' }, { value: 'dark', label: '深色', icon: 'moon' }, { value: 'system', label: '跟随系统', icon: 'monitor' },
]
</script>
<template>
  <section class="settings-surface appearance-settings">
    <header class="settings-surface-head"><h2>页面主题</h2></header>
    <div class="theme-options" role="radiogroup" aria-label="页面主题">
      <label v-for="choice in choices" :key="choice.value" :class="['theme-option', choice.value, { selected: preference === choice.value }]">
        <input type="radio" name="theme" :value="choice.value" :checked="preference === choice.value" @change="setTheme(choice.value)" />
        <span class="theme-sample" aria-hidden="true"><i /><span><b /><b /><em /></span></span>
        <span class="theme-name"><Icon :name="choice.icon" :size="16" />{{ choice.label }}<Icon v-if="preference === choice.value" name="check" :size="14" /></span>
      </label>
    </div>
    <div class="text-settings">
      <h2>界面字号</h2>
      <div class="size-options" role="radiogroup" aria-label="界面字号">
        <label v-for="option in sizes" :key="option.value" :class="{ selected: textSize === option.value }">
          <input type="radio" name="text-size" :value="option.value" :checked="textSize === option.value" @change="setTextSize(option.value)" />
          <span>{{ option.label }}</span>
        </label>
      </div>
    </div>
    <section class="reading-options" aria-label="聊天内容">
      <div class="reading-heading">
        <h2>聊天内容</h2>
        <button type="button" :disabled="font === null && inset === null" @click="resetReading">恢复默认</button>
      </div>
      <div v-for="(item, option) in readingLimits" :key="option" class="reading-row">
        <label :for="'reading-' + option">{{ item.label }}</label>
        <input :id="'reading-' + option" type="range" :min="item.min" :max="item.max" :value="reading[option]"
          :aria-valuetext="option === 'inset' && inset === null ? '自动' : reading[option] + ' 像素'" @input="change(option, $event)" />
        <div class="number-entry">
          <input type="number" inputmode="numeric" :min="item.min" :max="item.max" :aria-label="item.label + '（像素）'"
            :value="option === 'inset' && inset === null ? '' : reading[option]" placeholder="自动"
            @change="change(option, $event)" @keydown.enter.prevent="($event.target as HTMLInputElement).blur()" />
          <span v-if="option !== 'inset' || inset !== null">px</span>
        </div>
      </div>
      <div class="size-preview" aria-label="字号预览" :style="{ paddingInline: Math.min(28, reading.inset / 12 + 2) + '%' }">
        <p :style="{ fontSize: font === null ? undefined : font + 'px' }">先明确目标，再比较方案。</p>
      </div>
    </section>
  </section>
</template>
<style scoped>
.appearance-settings { margin-bottom: 24px; }
.theme-options { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.theme-option { position: relative; padding: 8px; border: 1px solid var(--border-color); border-radius: 12px; cursor: pointer; }
.theme-option.selected { border-color: var(--text-primary); background: var(--bg-surface-hover); }
.theme-option:has(input:focus-visible), .size-options label:has(input:focus-visible) { outline: 2px solid var(--text-tertiary); outline-offset: 3px; }
.theme-option input { position: absolute; opacity: 0; width: 1px; height: 1px; }
.theme-sample { display: flex; height: 76px; border: 1px solid var(--preview-border); border-radius: 7px; overflow: hidden; background: var(--preview-page); }
.theme-sample > i { width: 25%; background: var(--preview-sidebar); border-right: 1px solid var(--preview-border); }
.theme-sample > span { flex: 1; padding: 14px; }
.theme-sample b { display: block; height: 4px; width: 75%; margin-bottom: 7px; background: var(--preview-line); border-radius: 3px; }.theme-sample b + b { width: 50%; opacity: .5; }
.theme-sample em { display: block; height: 18px; margin-top: 9px; border: 1px solid var(--preview-border); border-radius: 5px; }
.light { --preview-page: #fff; --preview-sidebar: #f4f4f4; --preview-border: #ddd; --preview-line: #999; }
.dark { --preview-page: #1c1d20; --preview-sidebar: #141518; --preview-border: #3a3b40; --preview-line: #999; }
.system { --preview-page: linear-gradient(110deg,#fff 50%,#1c1d20 50%); --preview-sidebar: #e5e5e5; --preview-border: #888; --preview-line: #999; }
.theme-name { display: flex; align-items: center; gap: 7px; padding: 11px 4px 4px; font-size: var(--font-size-ui); }.theme-name > :last-child:not(:first-child) { margin-left: auto; }
@media(max-width:480px) { .theme-options { gap: 7px; }.theme-sample { height: 58px; }.theme-sample > span { padding: 9px; }.theme-name { font-size: var(--font-size-meta); gap: 4px; white-space: nowrap; }.theme-name > .ui-icon:last-child:not(:first-child) { display: none; } }
.text-settings { display: grid; grid-template-columns: 1fr auto; align-items: center; gap: 16px; margin-top: 28px; padding-top: 24px; border-top: 1px solid var(--border-color-light); }
.text-settings h2, .reading-heading h2 { font-size: var(--font-size-body); font-weight: 550; }
.size-options { display: inline-grid; grid-template-columns: repeat(3, minmax(60px, 1fr)); padding: 3px; gap: 3px; background: var(--gray-100); border-radius: 10px; }
.size-options label { display: grid; place-items: center; position: relative; padding: 7px 12px; border-radius: 7px; cursor: pointer; color: var(--text-secondary); font-size: var(--font-size-ui); }
.size-options label.selected { color: var(--text-primary); font-weight: 550; background: var(--bg-surface); box-shadow: var(--shadow-sm); }
.size-options input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; cursor: pointer; }
.reading-options { display: grid; gap: 16px; margin-top: 24px; padding-top: 22px; border-top: 1px solid var(--border-color-light); }
.reading-heading { display: flex; justify-content: space-between; align-items: center; }
.reading-heading button { color: var(--text-secondary); font-size: var(--font-size-meta); border: 0; background: none; padding: 4px; }
.reading-heading button:hover:not(:disabled) { text-decoration: underline; }
.reading-row { display: grid; grid-template-columns: 6em minmax(0, 1fr) 80px; gap: 20px; align-items: center; color: var(--text-secondary); font-size: var(--font-size-ui); }
.reading-row input[type=range] { width: 100%; min-width: 0; height: 28px; accent-color: var(--text-primary); cursor: pointer; }
.number-entry { display: flex; align-items: center; border: 1px solid var(--border-color-input); border-radius: 8px; color: var(--text-tertiary); padding-right: 10px; font-size: var(--font-size-meta); }
.number-entry:not(:has(span)) { padding-right: 0; }
.number-entry:focus-within { border-color: var(--text-secondary); }
.number-entry input { width: 100%; min-width: 0; padding: 7px 0; font-size: var(--font-size-ui); text-align: center; color: var(--text-primary); background: none; font-variant-numeric: tabular-nums; border: 0; outline: none; }
.size-preview { display: flex; align-items: safe center; height: 112px; overflow: auto; overscroll-behavior: contain; padding-block: 8px; background: var(--gray-50); border-radius: 10px; line-height: 1.7; }
.size-preview p { font-size: var(--font-size-reading); }
@media(max-width:540px) {
  .reading-row { grid-template-columns: 4.1em minmax(0, 1fr) 72px; gap: 10px; }
  .text-settings { grid-template-columns: 1fr; gap: 12px; }
  .size-options label { min-height: 38px; }
}
@media(max-width:390px) {
  .theme-option { padding: 6px; }
  .theme-name { justify-content: center; padding-inline: 0; }
  .theme-name > .ui-icon { display: none; }
}
</style>
