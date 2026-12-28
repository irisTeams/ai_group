<script setup lang="ts">
import type { AIModel } from '@/types'
import { getLogoForModel } from '@/utils/modelIcons'
import Icon from '@/components/ui/Icon.vue'
import { useModels } from '@/composables/useModels'
const { providers } = useModels()

defineProps<{
  models: AIModel[]
}>()
</script>

<template>
  <div class="skeleton-proposal-grid">
    <div
      v-for="model in models"
      :key="model.id"
      class="skeleton-card"
      :style="{ '--model-color': model.color }"
    >
      <div class="skeleton-card-header">
        <div class="skeleton-avatar" :style="{ background: model.color + '20' }">
          <img v-if="getLogoForModel(model, providers.find(provider => provider.id === model.provider_id))"
            :src="getLogoForModel(model, providers.find(provider => provider.id === model.provider_id)) || ''"
            class="model-logo-img" />
          <Icon v-else name="model" :size="16" />
        </div>
        <div class="skeleton-name-block">
          <div class="skeleton-name" :style="{ color: model.color }">{{ model.name }}</div>
          <div class="skeleton-desc">{{ model.description }}</div>
        </div>
      </div>
      <div class="skeleton-divider" />
      <div class="skeleton-body">
        <div class="thinking-content">
          <span class="thinking-dot" />
          <span class="thinking-dot" />
          <span class="thinking-dot" />
          <span class="thinking-text">思考中...</span>
        </div>
        <div class="skeleton-lines">
          <div class="skeleton-line" style="width: 85%" />
          <div class="skeleton-line" style="width: 70%" />
          <div class="skeleton-line" style="width: 90%" />
          <div class="skeleton-line" style="width: 60%" />
          <div class="skeleton-line" style="width: 75%" />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.skeleton-proposal-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
  gap: 10px;
  padding: 8px 0;
}

.skeleton-card {
  background: var(--gray-0);
  border: 1px solid var(--tint-e8ecf0);
  border-radius: 12px;
  overflow: hidden;
  animation: pulseGlow 1.8s ease-in-out infinite;
}

@keyframes pulseGlow {
  0%, 100% { border-color: var(--tint-e8ecf0); box-shadow: 0 1px 3px var(--alpha-00000005); }
  50% { border-color: var(--model-color, var(--tint-e8ecf0)); box-shadow: 0 1px 8px var(--alpha-0000000a); }
}

.skeleton-card-header {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 14px 14px 10px;
}

.skeleton-avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: var(--font-size-reading);
  flex-shrink: 0;
}

.model-logo-img {
  width: 22px;
  height: 22px;
  object-fit: contain;
}

.skeleton-name-block {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.skeleton-name {
  font-size: var(--font-size-body);
  font-weight: 600;
  line-height: 1.3;
}

.skeleton-desc {
  font-size: var(--font-size-caption);
  color: var(--tint-9ca3af);
  line-height: 1.2;
}

.skeleton-divider {
  height: 1px;
  background: var(--gray-100);
  margin: 0 14px;
}

.skeleton-body {
  padding: 14px 14px 18px;
}

.thinking-content {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 14px;
}

.thinking-text {
  font-size: var(--font-size-ui);
  color: var(--model-color, var(--tint-6b7a8f));
  font-weight: 500;
  margin-left: 6px;
}

.thinking-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--model-color, var(--tint-6b7a8f));
  animation: dotBounce 1.4s ease-in-out infinite;
}

.thinking-dot:nth-child(2) {
  animation-delay: 0.2s;
}

.thinking-dot:nth-child(3) {
  animation-delay: 0.4s;
}

@keyframes dotBounce {
  0%, 80%, 100% { transform: scale(0.6); opacity: 0.4; }
  40% { transform: scale(1); opacity: 1; }
}

.skeleton-lines {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.skeleton-line {
  height: 10px;
  border-radius: 5px;
  background: linear-gradient(90deg, var(--gray-100) 25%, var(--tint-e8ecf0) 50%, var(--gray-100) 75%);
  background-size: 200% 100%;
  animation: shimmer 1.6s ease-in-out infinite;
}

@keyframes shimmer {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}
</style>
