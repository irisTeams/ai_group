import { computed, ref, type CSSProperties } from 'vue'
import { useTheme } from './useTheme'

export const readingLimits = {
  font: { label: '聊天字号', min: 12, max: 28 },
  inset: { label: '左右边距', min: 8, max: 360 },
} as const
export type ReadingOption = keyof typeof readingLimits

const key = 'ai-group-reading'
const font = ref<number | null>(null)
const inset = ref<number | null>(null)

function validate(option: ReadingOption, value: unknown) {
  const { min, max } = readingLimits[option]
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.round(Math.min(max, Math.max(min, value))) : null
}
function read(raw: string | null) {
  let saved: Record<string, unknown> | null = null
  try { if (raw) saved = JSON.parse(raw) } catch { /* Ignore a corrupted preference. */ }
  font.value = validate('font', saved?.font)
  inset.value = validate('inset', saved?.inset)
}
try { read(localStorage.getItem(key)) } catch { /* Local storage is optional. */ }
window.addEventListener('storage', event => {
  if (event.key === key || event.key === null) read(event.newValue)
})

function save() {
  try {
    if (font.value === null && inset.value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, JSON.stringify({ font: font.value, inset: inset.value }))
  } catch { /* The in-memory values still apply. */ }
}
function setReading(option: ReadingOption, value: number | null) {
  const target = option === 'font' ? font : inset
  target.value = validate(option, value)
  save()
}
function resetReading() {
  font.value = inset.value = null
  save()
}
const { textSize } = useTheme()
const reading = computed(() => ({
  font: font.value ?? ({ compact: 15, standard: 16, large: 18 })[textSize.value],
  inset: inset.value ?? 32,
}))
const readingStyle = computed<CSSProperties>(() => ({
  '--font-size-reading': font.value === null ? undefined : font.value + 'px',
  '--chat-user-inset': inset.value === null ? undefined : inset.value + 'px',
  '--chat-max-width': inset.value === null ? '1040px' : '100%',
}))
export function useReadingPreferences() {
  return { font, inset, reading, readingStyle, setReading, resetReading }
}
