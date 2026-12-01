<script setup lang="ts">
import type { NavGroup } from '@/config/navigation'

defineProps<{
  groups: NavGroup[]
  activePath: string
  collapsed: boolean
  expanded: Record<string, boolean>
}>()

const emit = defineEmits<{
  navigate: [path: string]
  toggleGroup: [groupId: string]
}>()
</script>

<template>
  <div class="nav-shell" :class="{ collapsed }">
    <button
      type="button"
      class="brand"
      :title="collapsed ? 'Quant Research' : undefined"
      @click="emit('navigate', '/')"
    >
      <span class="logo" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none">
          <path d="M5 17V11M5 11V7" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.55" />
          <rect x="3.4" y="10.5" width="3.2" height="4.8" rx="0.8" fill="#08b38c" />
          <path d="M12 18V6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.55" />
          <rect x="10.4" y="8.2" width="3.2" height="6.8" rx="0.8" fill="#f23645" />
          <path d="M19 16V4.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.55" />
          <rect x="17.4" y="6.2" width="3.2" height="5.8" rx="0.8" fill="currentColor" />
        </svg>
      </span>
      <span v-if="!collapsed" class="brand-text">
        <strong>Quant Terminal</strong>
        <span>多市场量化行情工作台</span>
      </span>
    </button>

    <nav class="nav-scroll" aria-label="一级导航">
      <section v-for="group in groups" :key="group.id" class="nav-group">
        <button
          v-if="!collapsed"
          type="button"
          class="group-toggle"
          :aria-expanded="expanded[group.id]"
          @click="emit('toggleGroup', group.id)"
        >
          <span>{{ group.label }}</span>
          <el-icon class="chevron" :class="{ open: expanded[group.id] }">
            <ArrowRight />
          </el-icon>
        </button>

        <div v-show="collapsed || expanded[group.id]" class="group-items">
          <button
            v-for="item in group.items"
            :key="item.path"
            type="button"
            class="nav-item"
            :class="{ active: activePath === item.path }"
            :aria-current="activePath === item.path ? 'page' : undefined"
            :title="collapsed ? item.label : undefined"
            @click="emit('navigate', item.path)"
          >
            <el-icon><component :is="item.icon" /></el-icon>
            <span v-if="!collapsed">{{ item.label }}</span>
          </button>
        </div>
      </section>
    </nav>

    <footer class="nav-footer">
      <button
        type="button"
        class="nav-item"
        :class="{ active: activePath === '/settings' }"
        :aria-current="activePath === '/settings' ? 'page' : undefined"
        :title="collapsed ? '设置' : undefined"
        @click="emit('navigate', '/settings')"
      >
        <el-icon><Setting /></el-icon>
        <span v-if="!collapsed">设置</span>
      </button>
    </footer>
  </div>
</template>

<style scoped>
.nav-shell {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-height: 56px;
  padding: 8px 12px;
  border: 0;
  background: transparent;
  color: var(--qp-brand);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.collapsed .brand {
  justify-content: center;
  padding-inline: 8px;
}

.logo {
  display: grid;
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid var(--qp-logo-border);
  border-radius: var(--qp-radius);
  background: var(--qp-logo-bg);
  color: var(--qp-logo-color);
  font-family: var(--qp-font-heading);
  font-size: 17px;
  font-weight: 600;
}

.brand-text {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 1px;
}

.brand-text strong {
  overflow: hidden;
  font-family: var(--qp-font-heading);
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.brand-text > span {
  overflow: hidden;
  color: var(--qp-brand-muted);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.nav-scroll {
  flex: 1;
  min-height: 0;
  padding: 4px 0 6px;
  overscroll-behavior: contain;
  overflow-y: auto;
}

.nav-group + .nav-group {
  margin-top: 2px;
}

.group-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: calc(100% - 14px);
  min-height: 28px;
  margin: 1px 7px;
  padding: 3px 8px;
  border: 0;
  border-radius: var(--qp-radius-sm);
  background: transparent;
  color: var(--qp-nav-muted);
  font-family: var(--qp-font-heading);
  font-size: 11.5px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}

.group-toggle:hover {
  background: var(--qp-panel-2);
  color: var(--qp-nav-text);
}

.chevron {
  font-size: 12px;
  transition: transform var(--qp-duration-fast) var(--qp-ease-out);
}

.chevron.open {
  transform: rotate(90deg);
}

.group-items {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: calc(100% - 14px);
  height: 34px;
  margin: 0 7px;
  padding: 0 8px;
  border: 0;
  border-radius: var(--qp-radius-sm);
  background: transparent;
  color: var(--qp-nav-text);
  font: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.collapsed .nav-item {
  justify-content: center;
  width: calc(100% - 12px);
  margin-inline: 6px;
  padding: 0;
}

.nav-item .el-icon {
  width: 17px;
  flex: 0 0 auto;
  font-size: 16px;
}

.nav-item:hover,
.nav-item:focus-visible {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.nav-item.active {
  background: var(--qp-nav-active-bg);
  color: var(--qp-nav-active);
  font-weight: 500;
  box-shadow: inset 2px 0 0 var(--qp-accent);
}

.nav-footer {
  padding: 6px 0 8px;
  border-top: 1px solid var(--qp-border);
}
</style>
