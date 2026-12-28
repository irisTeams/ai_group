<script setup lang="ts">
import { computed, onActivated, onDeactivated, ref, shallowReactive, watch, type Component } from 'vue'
import { useUiState, settingsSections, type SettingsSection } from '@/composables/useUiState'
import { useDesktop } from '@/composables/useDesktop'
import { useToast } from '@/composables/useToast'
import Icon from '@/components/ui/Icon.vue'
import ChoiceSelect from '@/components/ui/ChoiceSelect.vue'
import PageLoading from '@/components/ui/PageLoading.vue'
import SettingsPanelPage from '@/components/settings/SettingsPanelPage.vue'
import AppearanceSettings from '@/components/settings/AppearanceSettings.vue'

const { settingsSection, openSettings, setSidebarTab, sidebarTab } = useUiState()
const { showToast } = useToast()
const returnButton = ref<HTMLButtonElement>()
const { isDesktop } = useDesktop()
const sections = computed(() => settingsSections.filter(item => item.key !== 'desktop' || isDesktop))
const options = computed(() => sections.value.map(item => ({ value: item.key, label: item.label, icon: item.icon })))
const loaders = {
  models: () => import('@/pages/ModelConfigPage.vue'),
  projects: () => import('@/pages/ProjectsPage.vue'),
  knowledge: () => import('@/pages/KnowledgePage.vue'),
  search: () => import('@/components/settings/SearchSettingsPanel.vue'),
  budget: () => import('@/components/settings/BudgetSettingsPanel.vue'),
  memory: () => import('@/components/settings/MemorySettingsPanel.vue'),
  desktop: () => import('@/components/settings/DesktopSettingsPanel.vue'),
  about: () => import('@/components/settings/AboutSettingsPanel.vue'),
}
const loaded = shallowReactive(new Map<SettingsSection, Component>([['appearance', AppearanceSettings]]))
const activeView = computed(() => loaded.get(settingsSection.value))
const standalone = computed(() => ['models', 'projects', 'knowledge'].includes(settingsSection.value))
const pending = ref<SettingsSection>()

// Leave the current page and its controls in place until the next chunk is ready.
// Only the last choice may change the category or return from a different view.
async function select(value: string) {
  const key = value as SettingsSection
  pending.value = key
  try {
    if (key !== 'appearance' && !loaded.has(key)) loaded.set(key, (await loaders[key]()).default)
    if (pending.value === key && sidebarTab.value === 'settings' && key !== settingsSection.value) openSettings(key)
  } catch {
    if (pending.value === key) showToast('此设置页面加载失败，请重试', 'error')
  } finally {
    if (pending.value === key) pending.value = undefined
  }
}
watch(settingsSection, section => {
  if (section === 'desktop' && !isDesktop) { openSettings('appearance'); return }
  void select(section)
}, { immediate: true })
function focusReturn() { returnButton.value?.focus({ preventScroll: true }) }
onActivated(() => {
  if (document.getElementById('app')?.inert) window.addEventListener('ai-group-ready', focusReturn, { once: true })
  else focusReturn()
})
onDeactivated(() => {
  pending.value = undefined
  window.removeEventListener('ai-group-ready', focusReturn)
})
</script>
<template>
  <section class="settings-workspace" aria-label="工作空间设置">
    <div class="settings-navigation">
      <nav class="settings-nav" aria-label="设置分类">
        <div class="settings-nav-heading"><h1>设置</h1></div>
        <button v-for="section in sections" :key="section.key" class="settings-category" :class="{ active: settingsSection === section.key }" :aria-current="settingsSection === section.key ? 'page' : undefined" :aria-busy="pending === section.key" @click="select(section.key)"><Icon :name="section.icon" :size="17" /><span>{{ section.label }}</span></button>
      </nav>
      <div class="settings-mobile-nav">
        <ChoiceSelect :model-value="settingsSection" :options="options" label="设置分类" @update:model-value="select" />
      </div>
      <button ref="returnButton" class="settings-return" @click="setSidebarTab('sessions')"><Icon name="arrow-left" :size="18" /><span>返回会话</span></button>
    </div>
    <div class="settings-content" :aria-busy="!!pending">
      <KeepAlive>
        <component v-if="activeView && standalone" :is="activeView" :key="settingsSection" />
        <SettingsPanelPage v-else-if="activeView" :key="settingsSection" :section="settingsSection" :panel="activeView" />
      </KeepAlive>
      <PageLoading v-if="!activeView && pending" />
      <button v-else-if="!activeView" class="settings-retry" @click="select(settingsSection)">重新加载设置</button>
    </div>
  </section>
</template>
<style scoped>
.settings-workspace { flex: 1; min-height: 0; display: grid; grid-template-columns: 184px minmax(0, 1fr); padding: 0 20px 0 0; }
.settings-navigation { display: flex; flex-direction: column; gap: 24px; min-height: 0; padding: 32px 14px 24px 20px; overflow-y: auto; }
.settings-nav { display: flex; flex-direction: column; gap: 4px; flex-shrink: 0; }
.settings-nav-heading { margin: 0 10px 22px; }.settings-nav-heading h1 { font-size: 1.25rem; font-weight: 600; letter-spacing: -.4px; }
.settings-category { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 40px; padding: 9px 11px; border: 0; border-radius: 8px; background: transparent; color: var(--text-tertiary); text-align: left; font-size: var(--font-size-ui); }
.settings-category:hover { background: var(--bg-hover); color: var(--text-primary); }.settings-category.active { background: var(--bg-hover); color: var(--text-primary); font-weight: 550; }
.settings-category[aria-busy=true] { cursor: progress; }
.settings-retry { margin: auto; padding: 8px 14px; border: 1px solid var(--border-color); border-radius: 8px; background: var(--bg-surface); }
.settings-return { display: inline-flex; align-items: center; justify-content: center; gap: 8px; flex-shrink: 0; min-height: 40px; margin-top: auto; padding: 8px 14px; border: 1px solid var(--color-primary); border-radius: 9px; background: var(--color-primary); color: var(--text-on-primary); font-size: var(--font-size-body); font-weight: 600; white-space: nowrap; box-shadow: var(--shadow-sm); transition: background .15s; }
.settings-return:hover { background: var(--color-primary-hover); }
.settings-content { display: flex; min-width: 0; min-height: 0; overflow: hidden; border-left: 1px solid var(--border-color-light); }
.settings-content :deep(.page) { flex: 1; min-width: 0; }
.settings-mobile-nav { display: none; }
@media(max-width:1100px) {
  .settings-workspace { display: flex; flex-direction: column; padding: 0; }.settings-nav { display: none; }
  .settings-navigation { flex-direction: row; justify-content: space-between; align-items: center; flex-shrink: 0; gap: 12px; padding: 10px 24px 16px; border-bottom: 1px solid var(--border-color-light); }
  .settings-mobile-nav { display: flex; flex: 1; min-width: 0; }
  .settings-return { align-self: flex-start; margin-top: 0; }
  .settings-mobile-nav :deep(.choice-select) { flex: 1; max-width: 280px; }.settings-content { flex: 1; border-left: 0; }
}
@media(max-width:767px) { .settings-navigation { padding: 8px 16px 14px; } }
</style>
