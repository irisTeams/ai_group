import { reactive } from 'vue'
import type { DesktopState } from '@/types/desktop'

const bridge = window.aiGroupDesktop
const isDesktop = !!bridge
const desktopState = reactive<DesktopState>({ version: '', maximized: false, focused: true, status: 'starting', error: '' })
if (isDesktop) document.documentElement.classList.add('desktop')

export function useDesktop() {
  function connectDesktop(onClose: () => void) {
    if (!bridge) return () => {}
    const apply = (value: DesktopState) => {
      Object.assign(desktopState, value)
      document.documentElement.classList.toggle('window-maximized', value.maximized)
      document.documentElement.classList.toggle('window-inactive', !value.focused)
    }
    void bridge.getState().then(apply)
    const offState = bridge.onState(apply)
    const offClose = bridge.onCloseRequested(onClose)
    return () => { offState(); offClose() }
  }
  return { isDesktop, desktopState, bridge, connectDesktop }
}
