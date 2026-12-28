<script setup lang="ts">
import { computed, type Component } from 'vue'
import { settingsSections, type SettingsSection } from '@/composables/useUiState'

const props = defineProps<{ section: SettingsSection; panel: Component }>()
const sectionInfo = computed(() => settingsSections.find(item => item.key === props.section)!)
</script>
<template>
  <section class="page workspace-page settings-detail">
    <header class="page-head"><h1 class="page-title">{{ sectionInfo.label }}</h1></header>
    <div class="page-body"><component :is="panel" /></div>
  </section>
</template>
<style scoped>
.settings-detail { --page-content-width: 820px; }
.page-body :deep(> section) { margin: 0; }
@media(min-width:1101px) { .settings-detail > .page-head { padding-top: 32px; } }
</style>
