<script setup lang="ts">
import { useDiscussion } from '@/composables/useDiscussion'
import { getLogoForModel } from '@/utils/modelIcons'
import Icon from '@/components/ui/Icon.vue'

const { chiefJudge, enabledModels, providers } = useDiscussion()
</script>

<template>
  <div class="debate-message">
    <div class="debate-bubble">
      <div class="bubble-inner">
        <div class="debate-header">
          <div class="skeleton-avatar" :style="{ background: (chiefJudge?.color || '#E0E4E8') + '15' }">
            <img v-if="getLogoForModel(chiefJudge, providers.find(provider => provider.id === chiefJudge?.provider_id))" :src="getLogoForModel(chiefJudge, providers.find(provider => provider.id === chiefJudge?.provider_id)) || ''" :alt="chiefJudge?.name || '模型'" class="skeleton-logo" />
            <Icon v-else name="model" :size="13" />
          </div>
          <span class="skeleton-name" :style="{ color: chiefJudge?.color || '#1E2A3A' }">
            {{ chiefJudge?.name || '模型' }} 准备辩论
          </span>
          <span class="debate-time">--:--</span>
        </div>

        <div class="debate-thinking">
          <div class="thinking-bar">
            <span class="tb-dot" />
            <span class="tb-dot" />
            <span class="tb-dot" />
          </div>
          <div class="thinking-label">{{ enabledModels.length }} 个模型正在交叉阅读并评论彼此方案...</div>
        </div>

        <div class="skeleton-lines">
          <div class="skeleton-line" style="width: 92%" />
          <div class="skeleton-line" style="width: 76%" />
          <div class="skeleton-line" style="width: 88%" />
          <div class="skeleton-line short" style="width: 45%" />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.debate-message {
  display: flex;
  padding: 3px 0;
  animation: fadeSlideIn 0.3s ease;
}

@keyframes fadeSlideIn {
  from { opacity: 0; transform: translateX(-10px); }
  to { opacity: 1; transform: translateX(0); }
}

.debate-bubble {
  max-width: 78%;
}

.bubble-inner {
  background: var(--gray-0);
  border: 1px solid var(--tint-e8ecf0);
  border-radius: 12px;
  padding: 10px 14px;
  box-shadow: 0 1px 2px var(--alpha-00000005);
}

.debate-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.skeleton-avatar {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: var(--font-size-ui);
  flex-shrink: 0;
}

.skeleton-logo {
  width: 15px;
  height: 15px;
  object-fit: contain;
}

.skeleton-name {
  flex: 1;
  font-size: var(--font-size-ui);
  font-weight: 600;
}

.debate-time {
  font-size: var(--font-size-caption);
  color: var(--tint-b0b8c4);
  flex-shrink: 0;
}

.debate-thinking {
  margin: 8px 0 12px;
  padding: 10px 12px;
  background: var(--gray-50);
  border: 1px solid var(--tint-e8ecf0);
  border-radius: 8px;
}

.thinking-bar {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-bottom: 6px;
}

.tb-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--tint-d0d5dd);
  animation: tbPulse 1.2s ease-in-out infinite;
}

.tb-dot:nth-child(2) {
  animation-delay: 0.2s;
}

.tb-dot:nth-child(3) {
  animation-delay: 0.4s;
}

@keyframes tbPulse {
  0%, 100% { background: var(--tint-d0d5dd); transform: scale(0.8); }
  50% { background: var(--tint-1e3a5f); transform: scale(1.2); }
}

.thinking-label {
  font-size: var(--font-size-ui);
  color: var(--tint-6b7a8f);
  font-weight: 500;
}

.skeleton-lines {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-left: 2px;
}

.skeleton-line {
  height: 10px;
  border-radius: 5px;
  background: linear-gradient(90deg, var(--gray-100) 25%, var(--tint-e8ecf0) 50%, var(--gray-100) 75%);
  background-size: 200% 100%;
  animation: shimmer 1.6s ease-in-out infinite;
}

.skeleton-line.short {
  margin-bottom: 2px;
}

@keyframes shimmer {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}
</style>
