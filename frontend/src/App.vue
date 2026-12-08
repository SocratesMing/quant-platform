<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import AppNavigation from '@/components/AppNavigation.vue'
import CommandPalette from '@/components/CommandPalette.vue'
import SignalBoxDrawer from '@/components/SignalBoxDrawer.vue'
import { navGroups } from '@/config/navigation'
import { PROBE_INTERVAL_MS, useAppStore } from '@/stores/app'
import { useSignalBoxStore } from '@/stores/signalBox'
import { useThemeStore, type ThemeMode } from '@/stores/theme'
import { startDataEvents } from '@/utils/dataEvents'
import { refreshRegisteredPage } from '@/utils/pageRefresh'
import { isSignalBoxShortcut } from '@/utils/signalBox'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const theme = useThemeStore()
const signalBox = useSignalBoxStore()

const ASIDE_COLLAPSED_KEY = 'qp.nav.collapsed'
const NAV_GROUPS_KEY = 'qp.nav.groups'
const asideCollapsed = ref(false)
const mobileNavOpen = ref(false)
const commandOpen = ref(false)
const refreshingPage = ref(false)
const lastRefreshAt = ref<number | null>(null)

const groupExpanded = ref<Record<string, boolean>>({
  workspace: true,
  research: true,
  intelligence: true,
})

try {
  asideCollapsed.value = localStorage.getItem(ASIDE_COLLAPSED_KEY) === '1'
  const savedGroups = localStorage.getItem(NAV_GROUPS_KEY)
  if (savedGroups) {
    const parsed = JSON.parse(savedGroups) as Record<string, unknown>
    for (const group of navGroups) {
      if (typeof parsed[group.id] === 'boolean') {
        groupExpanded.value[group.id] = parsed[group.id] as boolean
      }
    }
  }
} catch {
  asideCollapsed.value = false
}

watch(asideCollapsed, (collapsed) => {
  try {
    localStorage.setItem(ASIDE_COLLAPSED_KEY, collapsed ? '1' : '0')
  } catch {
    /* localStorage may be unavailable */
  }
})

watch(
  groupExpanded,
  (expanded) => {
    try {
      localStorage.setItem(NAV_GROUPS_KEY, JSON.stringify(expanded))
    } catch {
      /* localStorage may be unavailable */
    }
  },
  { deep: true },
)

const activeMenu = computed(() => {
  if (route.path.startsWith('/detail')) return '/markets'
  if (route.path.startsWith('/strategies')) return '/strategies'
  if (route.path.startsWith('/backtests')) return '/backtests'
  if (route.path.startsWith('/runtime')) return '/runtime'
  const found = navGroups.flatMap((group) => group.items).find((item) => item.path === route.path)
  return found?.path ?? (route.path === '/settings' ? '/settings' : '/')
})

const activeGroupId = computed(() => {
  if (route.path === '/settings') return ''
  return navGroups.find((group) => group.items.some((item) => item.path === activeMenu.value))?.id ?? ''
})

watch(
  activeGroupId,
  (groupId) => {
    if (groupId) groupExpanded.value[groupId] = true
  },
  { immediate: true },
)

const asideWidth = computed(() => (asideCollapsed.value ? '56px' : '204px'))
const retrySeconds = Math.round(PROBE_INTERVAL_MS / 1000)
const refreshTimeText = computed(() => {
  if (!lastRefreshAt.value) return ''
  return new Date(lastRefreshAt.value).toLocaleTimeString('zh-CN', { hour12: false })
})
const refreshTitle = computed(() =>
  lastRefreshAt.value ? `上次刷新 ${refreshTimeText.value}` : '刷新系统状态和当前页面数据',
)

function navigate(path: string) {
  mobileNavOpen.value = false
  if (route.path !== path) void router.push(path)
}

function toggleGroup(groupId: string) {
  groupExpanded.value[groupId] = !groupExpanded.value[groupId]
}

function toggleAside() {
  asideCollapsed.value = !asideCollapsed.value
}

async function refreshCurrentData(): Promise<void> {
  if (refreshingPage.value) return
  refreshingPage.value = true
  try {
    await app.refresh(true)
    const result = await refreshRegisteredPage()
    lastRefreshAt.value = result.completedAt
    if (app.error || result.failed) {
      const detail = [...result.errors, app.error].filter(Boolean).join('；')
      ElMessage.warning(detail || '部分数据刷新失败，已保留上次结果')
      return
    }
    ElMessage.success(result.total ? '当前页面已刷新' : '系统状态已刷新')
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '刷新失败')
  } finally {
    refreshingPage.value = false
  }
}

// 后端恢复后重挂载页面，避免继续展示降级数据。
const viewKey = ref(0)
let degradedSince = 0
watch(
  () => app.offline || !app.systemInfo,
  (degraded) => {
    if (degraded) {
      degradedSince = degradedSince || Date.now()
      return
    }
    if (degradedSince && Date.now() - degradedSince > 1500) viewKey.value += 1
    degradedSince = 0
  },
  { immediate: true },
)

theme.init()

function editableTarget(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  return Boolean(
    element?.closest('input, textarea, select, [contenteditable="true"], .monaco-editor'),
  )
}

function onGlobalKeydown(event: KeyboardEvent): void {
  if (isSignalBoxShortcut(event)) {
    event.preventDefault()
    signalBox.setOpen(true)
    return
  }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    commandOpen.value = !commandOpen.value
    return
  }
  if (
    event.key === '/'
    && !event.ctrlKey
    && !event.metaKey
    && !event.altKey
    && !editableTarget(event.target)
  ) {
    event.preventDefault()
    commandOpen.value = true
  }
}

onMounted(() => {
  window.addEventListener('keydown', onGlobalKeydown)
  startDataEvents()
  signalBox.start()
  void app.bootstrap()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeydown)
  signalBox.stop()
})
</script>

<template>
  <a class="skip-link" href="#main-content">跳到主要内容</a>
  <el-container class="shell">
    <aside class="aside" :style="{ width: asideWidth }" :class="{ collapsed: asideCollapsed }">
      <AppNavigation
        :groups="navGroups"
        :active-path="activeMenu"
        :collapsed="asideCollapsed"
        :expanded="groupExpanded"
        @navigate="navigate"
        @toggle-group="toggleGroup"
      />
    </aside>

    <el-container class="workspace">
      <el-header class="header">
        <div class="header-left">
          <el-button
            link
            class="mobile-menu"
            aria-label="打开导航"
            :aria-expanded="mobileNavOpen"
            @click="mobileNavOpen = true"
          >
            <el-icon><Menu /></el-icon>
          </el-button>
          <el-button
            link
            class="collapse-trigger"
            :aria-label="asideCollapsed ? '展开侧栏' : '收起侧栏'"
            :title="asideCollapsed ? '展开侧栏' : '收起侧栏'"
            @click="toggleAside"
          >
            <el-icon><component :is="asideCollapsed ? 'Expand' : 'Fold'" /></el-icon>
          </el-button>
          <h1>{{ String(route.meta.title ?? '总览') }}</h1>
          <span v-if="route.name === 'strategy-panel'" class="context-chip">
            策略面板
          </span>
        </div>

        <button type="button" class="global-search" @click="commandOpen = true">
          <el-icon><Search /></el-icon>
          <span>搜索标的或运行命令</span>
          <kbd>Ctrl&nbsp;K</kbd>
        </button>

        <div class="header-right">
          <el-badge
            :value="signalBox.unread"
            :hidden="!signalBox.unread"
            :max="99"
            class="signal-badge"
          >
            <el-button
              link
              class="signal-bell"
              aria-label="打开信号盒子"
              title="信号盒子（Ctrl+Shift+S）"
              @click="signalBox.setOpen(true)"
            >
              <el-icon><Bell /></el-icon>
            </el-button>
          </el-badge>
          <button
            v-if="app.offline"
            type="button"
            class="connection-state warning data-mode-tag"
            title="后端离线，点击前往设置页查看数据源配置"
            @click="navigate('/settings')"
          >
            <span class="status-dot warning" />
            <span>离线演示 · {{ retrySeconds }}s</span>
          </button>
          <button
            v-else
            type="button"
            class="connection-state data-mode-tag"
            title="点击配置行情数据源与路由策略"
            @click="navigate('/settings')"
          >
            <span class="status-dot success" />
            <span class="mode-badge mono">{{ app.dataMode.toUpperCase() }}</span>
            <span class="source-sep">·</span>
            <span class="source-name">{{ app.primaryDataSourceLabel }}</span>
          </button>
          <el-dropdown trigger="click" @command="(mode: string) => theme.setMode(mode as ThemeMode)">
            <el-button link class="theme-trigger" :aria-label="`主题：${theme.label}`">
              <el-icon><component :is="theme.isDark ? 'Moon' : 'Sunny'" /></el-icon>
              <span class="theme-label">{{ theme.label }}</span>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="light" :disabled="theme.mode === 'light'">
                  <el-icon><Sunny /></el-icon>浅色模式
                </el-dropdown-item>
                <el-dropdown-item command="dark" :disabled="theme.mode === 'dark'">
                  <el-icon><Moon /></el-icon>深色模式
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <span v-if="refreshTimeText" class="refresh-time" title="最近一次手动刷新">
            {{ refreshTimeText }}
          </span>
          <el-button link :loading="refreshingPage" :title="refreshTitle" @click="refreshCurrentData">
            <el-icon><Refresh /></el-icon>
            <span class="refresh-text">{{ refreshingPage ? '刷新中' : '刷新' }}</span>
          </el-button>
        </div>
      </el-header>

      <el-main
        id="main-content"
        class="main"
        :class="{ 'is-ide': route.name === 'strategy-panel' }"
        tabindex="-1"
      >
        <router-view v-slot="{ Component }">
          <transition name="page" mode="out-in">
            <component :is="Component" :key="viewKey" />
          </transition>
        </router-view>
      </el-main>
    </el-container>
  </el-container>

  <el-drawer
    v-model="mobileNavOpen"
    direction="ltr"
    size="260px"
    :with-header="false"
    class="mobile-nav-drawer"
  >
    <AppNavigation
      :groups="navGroups"
      :active-path="activeMenu"
      :collapsed="false"
      :expanded="groupExpanded"
      @navigate="navigate"
      @toggle-group="toggleGroup"
    />
  </el-drawer>

  <CommandPalette v-model="commandOpen" @refresh="refreshCurrentData" />
  <SignalBoxDrawer />
</template>

<style scoped>
.skip-link {
  position: fixed;
  top: 8px;
  left: 12px;
  z-index: 100;
  padding: 7px 12px;
  border: 1px solid var(--qp-accent);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-elevated);
  color: var(--qp-text);
  transform: translateY(-160%);
}

.skip-link:focus {
  transform: translateY(0);
}

.shell {
  height: 100dvh;
}

.aside {
  flex: 0 0 auto;
  overflow: hidden;
  border-right: 1px solid var(--qp-border);
  background: var(--qp-aside);
  transition: width var(--qp-duration-base) var(--qp-ease-out);
}

.workspace {
  min-width: 0;
}

.header {
  display: flex;
  height: 52px;
  flex: 0 0 52px;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 0 18px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-header);
  backdrop-filter: blur(12px);
}

.header-left,
.header-right {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.header-left h1 {
  margin: 0;
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: clamp(16px, 1.25vw, 18px);
  font-weight: 600;
  line-height: 1.25;
}

.context-chip {
  padding: 2px 6px;
  border: 1px solid var(--qp-accent-border);
  border-radius: var(--qp-radius-xs);
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
  font-size: var(--qp-font-caption);
}

.global-search {
  display: flex;
  width: min(360px, 32vw);
  min-width: 190px;
  height: 36px;
  align-items: center;
  gap: 8px;
  padding: 0 8px 0 10px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
  color: var(--qp-muted);
  font: inherit;
  font-size: 12px;
  text-align: left;
  cursor: text;
}

.global-search:hover {
  border-color: var(--qp-border-2);
  background: var(--qp-panel-2);
  color: var(--qp-text-2);
}

.global-search span {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.global-search kbd {
  display: inline-grid;
  height: 22px;
  place-items: center;
  padding: 0 6px;
  border: 1px solid var(--qp-border);
  border-radius: 3px;
  background: var(--qp-panel-3);
  color: var(--qp-muted);
  font-family: var(--qp-font-mono);
  font-size: 11px;
}

.signal-bell {
  color: var(--qp-muted);
}

.signal-bell:hover {
  color: var(--qp-text);
}

.refresh-time {
  color: var(--qp-muted-2);
  font-family: var(--qp-font-mono);
  font-size: 10px;
}

.signal-badge {
  display: inline-flex;
  align-items: center;
}

.signal-badge :deep(.el-badge__content) {
  border: none;
}

.connection-state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 9px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
  color: var(--qp-text-2);
  font: inherit;
  font-size: var(--qp-font-caption);
  white-space: nowrap;
  cursor: pointer;
  transition:
    border-color var(--qp-duration-fast) var(--qp-ease-out),
    background-color var(--qp-duration-fast) var(--qp-ease-out);
}

.connection-state:hover {
  border-color: var(--qp-accent-border);
  background: var(--qp-panel-2);
}

.mode-badge {
  color: var(--qp-accent-text);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.source-sep {
  color: var(--qp-muted-2);
}

.source-name {
  color: var(--qp-text-2);
  font-weight: 500;
}

.connection-state.warning {
  border-color: color-mix(in srgb, var(--qp-warning) 36%, var(--qp-border));
  color: var(--qp-warning);
}

.collapse-trigger,
.theme-trigger {
  color: var(--qp-muted);
}

.header-right .el-button {
  min-height: 32px;
  padding-inline: 8px;
}

.mobile-menu {
  display: none;
  color: var(--qp-text-2);
}

.collapse-trigger {
  display: inline-flex;
  width: 36px;
  height: 36px;
  align-items: center;
  justify-content: center;
  padding: 0;
}

.main {
  background: var(--qp-bg);
  padding: 16px 20px 24px;
  overflow: auto;
  scrollbar-gutter: stable;
}

.main.is-ide {
  padding: 0;
  overflow: hidden;
  scrollbar-gutter: auto;
}

.refresh-text {
  margin-left: 2px;
}

.page-enter-active,
.page-leave-active {
  transition:
    opacity var(--qp-duration-fast) var(--qp-ease-out),
    transform var(--qp-duration-fast) var(--qp-ease-out);
}

.page-enter-from,
.page-leave-to {
  opacity: 0;
  transform: translateY(3px);
}

:global(.mobile-nav-drawer) {
  background: var(--qp-aside);
}

:global(.mobile-nav-drawer .el-drawer__body) {
  padding: 0;
}

@media (max-width: 900px) {
  .aside {
    display: none;
  }

  .mobile-menu {
    display: inline-flex;
    width: 36px;
    height: 36px;
    align-items: center;
    justify-content: center;
    padding: 0;
  }

  .collapse-trigger {
    display: none;
  }

  .global-search {
    width: min(320px, 42vw);
  }

  .theme-label {
    display: none;
  }

  .refresh-time {
    display: none;
  }

  .theme-trigger {
    display: inline-flex;
    width: 36px;
    height: 36px;
    align-items: center;
    justify-content: center;
    padding: 0;
  }
}

@media (min-width: 901px) and (max-width: 1100px) {
  .aside {
    width: 60px !important;
  }

  .aside :deep(.brand) {
    justify-content: center;
    padding-inline: 8px;
  }

  .aside :deep(.brand-text),
  .aside :deep(.group-toggle),
  .aside :deep(.nav-item span),
  .aside :deep(.runtime) {
    display: none;
  }

  .aside :deep(.group-items) {
    display: flex !important;
  }

  .aside :deep(.nav-item) {
    justify-content: center;
    width: calc(100% - 12px);
    margin-inline: 6px;
    padding: 0;
  }

  .collapse-trigger {
    display: none;
  }
}

@media (max-width: 640px) {
  .header {
    padding-inline: 10px;
  }

  .header-right {
    gap: 2px;
  }

  .global-search {
    width: 40px;
    min-width: 40px;
    height: 40px;
    justify-content: center;
    padding: 0;
  }

  .mobile-menu,
  .theme-trigger,
  .header-right .el-button {
    width: 40px;
    height: 40px;
  }

  .global-search span,
  .global-search kbd {
    display: none;
  }

  .refresh-text {
    display: none;
  }

  .data-mode-tag {
    display: none;
  }

  .main {
    padding: 10px 10px 16px;
  }
}
</style>
