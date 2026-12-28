import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref, shallowReactive, shallowRef } from 'vue'
import { errorMessage } from '@/api/errors'

// KeepAlive retains drafts. Only the visible page should refresh on return.
export function useSettingsRefresh(refresh: (initial: boolean) => Promise<void>) {
  let active = false
  let started = false
  let timer: number | undefined
  function schedule() {
    window.clearTimeout(timer)
    if (!document.hidden) timer = window.setTimeout(() => { void refresh(false) }, 180)
  }
  function activate() {
    if (active) return
    active = true
    window.addEventListener('focus', schedule)
    document.addEventListener('visibilitychange', schedule)
    if (started) schedule()
    else { started = true; void refresh(true) }
  }
  function deactivate() {
    active = false
    window.clearTimeout(timer)
    window.removeEventListener('focus', schedule)
    document.removeEventListener('visibilitychange', schedule)
  }
  onMounted(activate)
  onActivated(activate)
  onDeactivated(deactivate)
  onUnmounted(deactivate)
}

// Memory and budgets are flat preference records. Each window owns only the
// fields it actually edited, even if another window saved a newer snapshot.
export function useSharedSettings<T extends object>(defaults: T, read: () => Promise<T>,
  write: (patch: Partial<T>) => Promise<T>, success: string) {
  const form: T = shallowReactive({ ...defaults })
  const initial = shallowRef<T>()
  const keys = Object.keys(defaults) as (keyof T)[]
  const changed = computed(() => keys.filter(key => initial.value && form[key] !== initial.value[key]))
  const dirty = computed(() => changed.value.length > 0)
  const loading = ref(true)
  const saving = ref(false)
  const error = ref('')
  const notice = ref('')
  let reading = false
  let version = 0

  function merge(latest: T) {
    const previous = initial.value
    let conflict = false
    for (const key of keys) {
      if (previous && latest[key] !== previous[key]) notice.value = ''
      if (!previous || form[key] === previous[key]) form[key] = latest[key]
      else if (latest[key] !== previous[key] && latest[key] !== form[key]) conflict = true
    }
    initial.value = latest
    if (conflict) error.value = '其他窗口也修改了同一项，请核对后再保存。'
    return !conflict
  }
  async function load() {
    if (reading || saving.value) return
    const id = ++version
    reading = true
    loading.value = !initial.value
    try {
      const latest = await read()
      if (id !== version) return
      if (!initial.value || !dirty.value) error.value = ''
      merge(latest)
    } catch (e) {
      if (id === version && !initial.value) error.value = errorMessage(e, '读取失败，请重试')
    } finally { reading = false; loading.value = false }
  }
  async function save() {
    if (loading.value || saving.value || !dirty.value) return
    version++
    saving.value = true
    error.value = notice.value = ''
    try {
      if (!merge(await read())) return
      if (dirty.value) {
        const patch: Partial<T> = {}
        for (const key of changed.value) patch[key] = form[key]
        initial.value = await write(patch)
        Object.assign(form, initial.value)
      }
      notice.value = success
    } catch (e) { error.value = errorMessage(e, '保存失败，请重试') }
    finally { saving.value = false }
  }
  useSettingsRefresh(load)
  return { form, initial, loading, saving, dirty, error, notice, load, save }
}
