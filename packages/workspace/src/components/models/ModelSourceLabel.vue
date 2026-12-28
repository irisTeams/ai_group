<script setup lang="ts">
import { computed } from 'vue'
import type { AIModel, ModelProvider } from '@/types'
import { getModelSource } from '@/utils/modelSource'
import Icon from '@/components/ui/Icon.vue'

const props = defineProps<{ model: AIModel; provider?: ModelProvider; compact?: boolean }>()
const source = computed(() => getModelSource(props.model, props.provider))
</script>

<template>
  <span class="model-source" :class="{ compact }" :title="source.description">
    <span class="source-provider">
      <span class="source-prefix">来源</span>
      <img v-if="source.logo" :src="source.logo" alt="" width="12" height="12" loading="lazy" decoding="async" />
      <Icon v-else name="layers" :size="12" />
      <span class="source-name">{{ source.name }}</span>
    </span>
    <span v-if="!compact && source.host && source.host !== source.name" class="source-host">{{ source.host }}</span>
  </span>
</template>

<style scoped>
.model-source { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 5px 8px; min-width: 0; max-width: 100%; vertical-align: middle; font-size: var(--font-size-meta); line-height: 1.5; }
.source-provider { display: inline-flex; align-items: center; gap: 5px; min-width: 0; max-width: 100%; padding: 2px 6px; border: 1px solid var(--gray-100); border-radius: 5px; background: var(--gray-50); color: var(--text-secondary); }
.source-prefix { color: var(--text-tertiary); flex-shrink: 0; }
.source-provider img { width: 12px; height: 12px; flex-shrink: 0; object-fit: contain; }
.source-name { min-width: 0; overflow-wrap: anywhere; font-weight: 500; }
.source-host { color: var(--text-tertiary); overflow-wrap: anywhere; }
.compact { font-size: var(--font-size-caption); }
.compact .source-provider { padding: 1px 5px; }
</style>
