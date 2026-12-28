import { ref } from 'vue'

export type SidebarTab = 'sessions' | 'knowledge' | 'models' | 'settings' | 'projects'
export type SettingsSection = 'appearance' | 'models' | 'search' | 'budget' | 'projects' | 'knowledge' | 'memory' | 'desktop' | 'about'

export const settingsSections: { key: SettingsSection; label: string; icon: string }[] = [
  { key: 'appearance', label: '外观', icon: 'sun' },
  { key: 'models', label: '模型配置', icon: 'model' },
  { key: 'search', label: '联网搜索', icon: 'globe' },
  { key: 'budget', label: '讨论预算', icon: 'rank' },
  { key: 'projects', label: '项目与记忆', icon: 'layers' },
  { key: 'knowledge', label: '知识库', icon: 'book' },
  { key: 'memory', label: '记忆偏好', icon: 'database' },
  { key: 'desktop', label: '桌面应用', icon: 'monitor' },
  { key: 'about', label: '关于', icon: 'info' },
]

const STORAGE_KEY = 'ai_group_sidebar_tab'

function getSavedTab(): SidebarTab {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved === 'sessions' || saved === 'knowledge' || saved === 'models' || saved === 'settings' || saved === 'projects') {
      return saved
    }
  } catch {}
  return 'sessions'
}

const leftPanelCollapsed = ref(window.matchMedia('(max-width: 767px)').matches)
const savedTab = getSavedTab()
const sidebarTab = ref<'sessions' | 'settings'>(savedTab === 'sessions' ? 'sessions' : 'settings')
function getSavedSection(): SettingsSection {
  if (savedTab === 'models' || savedTab === 'projects' || savedTab === 'knowledge') return savedTab
  try {
    const saved = localStorage.getItem('ai_group_settings_section')
    if (settingsSections.some(section => section.key === saved)) return saved as SettingsSection
  } catch {}
  return 'appearance'
}
const settingsSection = ref<SettingsSection>(getSavedSection())
const modelConfigTab = ref<'llm' | 'knowledge'>('llm')

function togglePanel() {
  leftPanelCollapsed.value = !leftPanelCollapsed.value
}

function setSidebarTab(tab: SidebarTab) {
  if (tab !== 'sessions' && tab !== 'settings') { openSettings(tab); return }
  sidebarTab.value = tab
  try {
    localStorage.setItem(STORAGE_KEY, tab)
  } catch {}
}

function openSettings(section: SettingsSection = settingsSection.value) {
  settingsSection.value = section
  try { localStorage.setItem('ai_group_settings_section', section) } catch {}
  setSidebarTab('settings')
}

export function useUiState() {
  return {
    leftPanelCollapsed,
    sidebarTab,
    modelConfigTab,
    settingsSection,
    openSettings,
    togglePanel,
    setSidebarTab,
  }
}
