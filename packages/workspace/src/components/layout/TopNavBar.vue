<script setup lang="ts">
import { useDiscussion } from '@/composables/useDiscussion'
import StageIndicator from '@/components/discussion/StageIndicator.vue'
import Icon from '@/components/ui/Icon.vue'

const { togglePanel, leftPanelCollapsed, sidebarTab } = useDiscussion()
</script>

<template>
  <header class="top-nav">
    <div class="nav-left">
      <button class="panel-toggle" @click="togglePanel" :title="leftPanelCollapsed ? '展开模型面板' : '折叠模型面板'">
        <Icon v-if="leftPanelCollapsed" name="panel" :size="18" />
        <Icon v-else name="close" :size="18" />
      </button>
      <div class="brand">
        <div class="brand-logo">
          <svg width="24" height="24" viewBox="0 0 32 32" fill="none">
            <rect x="2" y="2" width="28" height="28" rx="8" fill="var(--color-accent)" />
            <path d="M10 16c0-3.314 2.686-6 6-6s6 2.686 6 6-2.686 6-6 6-6-2.686-6-6z" fill="none" stroke="white" stroke-width="1.8" />
            <path d="M12 16l2.5 2.5L20 13" stroke="var(--color-accent)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </div>
      </div>
    </div>
    <div class="nav-center">
      <StageIndicator v-if="sidebarTab === 'sessions'" />
    </div>
    <div class="nav-right">
      <button class="nav-btn" title="设置">
        <Icon name="settings" :size="18" />
      </button>
    </div>
  </header>
</template>

<style scoped>
.top-nav {
  height: 60px;
  background: var(--color-primary);
  border-bottom: 1px solid var(--alpha-ffffff14);
  box-shadow: 0 1px 3px var(--alpha-0000001f);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 var(--space-3xl);
  flex-shrink: 0;
  z-index: 100;
}

.nav-left {
  display: flex;
  align-items: center;
  gap: var(--space-md);
  min-width: 180px;
}

.panel-toggle {
  width: 32px;
  height: 32px;
  border: 1px solid var(--alpha-ffffff26);
  background: transparent;
  border-radius: var(--radius-lg);
  color: var(--alpha-ffffffb2);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s ease;
}

.panel-toggle:hover {
  background: var(--alpha-ffffff1a);
  border-color: var(--alpha-ffffff40);
  color: var(--gray-0);
}

.brand {
  display: flex;
  align-items: center;
  gap: var(--space-md);
}

.brand-logo {
  width: 28px;
  height: 28px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.brand-name {
  font-size: var(--font-size-section);
  font-weight: 700;
  color: var(--gray-0);
  letter-spacing: -0.3px;
}

.brand-badge {
  font-size: var(--font-size-caption);
  padding: 1px var(--space-sm);
  border-radius: var(--radius-sm);
  background: var(--alpha-ffffff1f);
  color: var(--alpha-ffffffb2);
  font-weight: 700;
  letter-spacing: 0.5px;
}

.nav-center {
  flex: 1;
  display: flex;
  justify-content: center;
}

.nav-right {
  display: flex;
  align-items: center;
  gap: var(--space-xs);
  min-width: 180px;
  justify-content: flex-end;
}

.nav-btn {
  width: 32px;
  height: 32px;
  border: none;
  background: transparent;
  border-radius: var(--radius-lg);
  color: var(--alpha-ffffff99);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s ease;
}

.nav-btn:hover {
  background: var(--alpha-ffffff1a);
  color: var(--gray-0);
}
</style>
