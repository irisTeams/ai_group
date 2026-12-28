import { computed, ref } from 'vue'

export type ThemePreference = 'light' | 'dark' | 'system'
export type TextSize = 'compact' | 'standard' | 'large'
const sizeKey = 'ai-group-text-size'
function parseSize(value?: string | null): TextSize {
  return value === 'compact' || value === 'large' ? value : 'standard'
}
const textSize = ref<TextSize>(parseSize(document.documentElement.dataset.textSize))
function applySize(value: TextSize) {
  textSize.value = value
  document.documentElement.dataset.textSize = value
}
function setTextSize(value: TextSize) {
  applySize(value)
  try { localStorage.setItem(sizeKey, value) } catch { /* Keep the current window readable. */ }
}
const preference = ref<ThemePreference>('light')
const system = window.matchMedia('(prefers-color-scheme: dark)')
const systemDark = ref(system.matches)
try {
  const saved = localStorage.getItem('ai-group-theme')
  if (saved === 'light' || saved === 'dark' || saved === 'system') preference.value = saved
} catch { /* Storage may be disabled; switching still works for this window. */ }
const resolved = computed(() => preference.value === 'system' ? systemDark.value ? 'dark' : 'light' : preference.value)
function apply() {
  document.documentElement.dataset.theme = resolved.value
  document.documentElement.style.backgroundColor = resolved.value === 'dark' ? '#191a1d' : '#ffffff'
  document.documentElement.style.colorScheme = resolved.value
  void window.aiGroupDesktop?.setTheme?.(preference.value)
}
function setTheme(value: ThemePreference) {
  preference.value = value
  try { localStorage.setItem('ai-group-theme', value) } catch { /* Keep the in-memory preference. */ }
  apply()
}
system.addEventListener('change', event => { systemDark.value = event.matches; apply() })
window.addEventListener('storage', event => {
  if (event.key === sizeKey || event.key === null) applySize(parseSize(event.newValue))
  if (event.key === 'ai-group-theme' && ['light', 'dark', 'system'].includes(event.newValue || '')) {
    preference.value = event.newValue as ThemePreference
    apply()
  }
})
apply()
export function useTheme() {
  return { preference, resolved, setTheme, textSize, setTextSize,
    toggleTheme: () => setTheme(resolved.value === 'dark' ? 'light' : 'dark') }
}
