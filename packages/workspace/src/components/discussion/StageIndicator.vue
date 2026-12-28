<script setup lang="ts">
import { computed } from 'vue'
import { useDiscussion } from '@/composables/useDiscussion'
import Icon from '@/components/ui/Icon.vue'

const { phaseIndex } = useDiscussion()

const stages = [
  { key: 'proposal', label: '提案', icon: 'proposal' },
  { key: 'debate', label: '辩论', icon: 'debate' },
  { key: 'aggregation', label: '聚合', icon: 'aggregation' },
] as const

const currentStageIndex = computed(() => {
  const idx = phaseIndex.value - 1
  return Math.max(0, Math.min(idx, 2))
})
</script>

<template>
  <div class="stage-indicator">
    <div
      v-for="(stage, i) in stages"
      :key="stage.key"
      class="stage-item"
      :class="{
        'active': i <= currentStageIndex,
        'current': i === currentStageIndex
      }"
    >
      <div class="stage-connector" v-if="i > 0" :class="{ 'active': i <= currentStageIndex }" />
      <div class="stage-marker">
        <div class="stage-dot" :class="{ 'active-dot': i <= currentStageIndex, 'current-dot': i === currentStageIndex }">
          <Icon class="stage-icon" :name="stage.icon" :size="14" :stroke-width="2.2" />
        </div>
        <span class="stage-label" :class="{ 'active-label': i <= currentStageIndex }">{{ stage.label }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.stage-indicator {
  display: flex;
  align-items: center;
  gap: 0;
}

.stage-item {
  display: flex;
  align-items: center;
  gap: 0;
}

.stage-connector {
  width: 40px;
  height: 2px;
  background: var(--alpha-ffffff26);
  transition: background 0.4s ease;
}

.stage-connector.active {
  background: var(--color-accent);
}

.stage-marker {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
}

.stage-dot {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--alpha-ffffff0f);
  border: 2px solid var(--alpha-ffffff33);
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.35s cubic-bezier(0.34, 1.56, 0.64, 1);
}

.active-dot {
  border-color: var(--color-accent);
  background: var(--alpha-f59e0b1f);
}

.current-dot {
  background: var(--color-accent);
  border-color: var(--color-accent);
  box-shadow: 0 0 0 4px var(--alpha-f59e0b2e);
}

.stage-label {
  font-size: var(--font-size-ui);
  font-weight: 500;
  color: var(--alpha-ffffff73);
  transition: color 0.3s ease;
  white-space: nowrap;
  margin-right: var(--space-xs);
}

.active-label {
  color: var(--gray-0);
  font-weight: 600;
}

.stage-item:last-child .stage-label {
  margin-right: 0;
}
</style>
