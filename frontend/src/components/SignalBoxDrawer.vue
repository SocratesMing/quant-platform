<script setup lang="ts">
/** 本地信号盒子：与企业微信同文的站内消息抽屉。 */
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import DataFreshness from '@/components/DataFreshness.vue'
import { useSignalBoxStore } from '@/stores/signalBox'
import { dateTime } from '@/utils/format'
import type { LocalSignalMessage } from '@/types'

const store = useSignalBoxStore()
const filter = ref<'all' | 'simulation' | 'strategy' | 'test'>('all')
const enabling = ref(false)

const KIND_LABEL: Record<string, string> = {
  simulation: '仿真',
  strategy: '策略',
  test: '测试',
}

const visible = computed(() =>
  filter.value === 'all'
    ? store.items
    : store.items.filter((item) => item.kind === filter.value),
)

function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind
}

function openItem(item: LocalSignalMessage): void {
  if (!item.read_at) void store.markRead(item.id)
}

async function toggleDesktop(): Promise<void> {
  if (store.desktop) {
    store.desktop = false
    return
  }
  enabling.value = true
  try {
    const ok = await store.enableDesktop()
    if (!ok) {
      ElMessage.warning('浏览器未授予通知权限，桌面通知已关闭')
    }
  } finally {
    enabling.value = false
  }
}

async function markAll(): Promise<void> {
  await store.markAllRead()
  ElMessage.success('已全部标记为已读')
}
</script>

<template>
  <el-drawer
    :model-value="store.open"
    size="560px"
    :with-header="false"
    class="signal-box-drawer"
    @update:model-value="store.setOpen($event)"
  >
    <div class="box">
      <header class="box-head">
        <div class="box-title">
          <span>本地信号盒子</span>
          <el-tag v-if="store.unread" size="small" type="danger" effect="plain">
            {{ store.unread }} 条未读
          </el-tag>
        </div>
        <div class="box-actions">
          <el-button size="small" :loading="store.loading" @click="store.refresh()">刷新</el-button>
          <el-button size="small" :disabled="!store.unread" @click="markAll">全部已读</el-button>
          <el-button size="small" :loading="enabling" @click="toggleDesktop">
            {{ store.desktop ? '桌面通知：开' : '桌面通知：关' }}
          </el-button>
        </div>
      </header>

      <div class="box-filter">
        <el-radio-group v-model="filter" size="small">
          <el-radio-button value="all">全部</el-radio-button>
          <el-radio-button value="simulation">仿真</el-radio-button>
          <el-radio-button value="strategy">策略</el-radio-button>
          <el-radio-button value="test">测试</el-radio-button>
        </el-radio-group>
        <div class="box-refresh-state">
          <DataFreshness
            :updated-at="store.lastUpdatedAt"
            :loading="store.loading"
            :stale="Boolean(store.error)"
          />
          <span class="muted">每 5 秒自动刷新</span>
        </div>
      </div>
      <el-alert
        v-if="store.error"
        type="warning"
        :closable="false"
        show-icon
        :title="store.error"
      >
        <el-button size="small" @click="store.refresh()">重试</el-button>
      </el-alert>

      <el-empty
        v-if="!visible.length"
        description="还没有消息。开启后，仿真和策略信号会在这里留档。"
        :image-size="70"
      />
      <ul v-else class="box-list">
        <li
          v-for="item in visible"
          :key="item.id"
          class="box-item"
          :class="{ unread: !item.read_at }"
          @click="openItem(item)"
        >
          <div class="item-head">
            <span v-if="!item.read_at" class="dot" />
            <span class="item-title">{{ item.title }}</span>
            <el-tag size="small" effect="plain" :type="item.kind === 'test' ? 'info' : 'success'">
              {{ kindLabel(item.kind) }}
            </el-tag>
            <span class="item-time">{{ dateTime(item.created_at, false) }}</span>
          </div>
          <pre class="item-body">{{ item.body }}</pre>
          <div class="item-source">{{ item.source || '—' }}</div>
        </li>
      </ul>

      <div v-if="store.hasMore" class="box-more">
        <el-button size="small" text @click="store.loadMore()">加载更早的消息</el-button>
      </div>

      <footer class="box-foot">
        桌面通知需要浏览器授权；Windows 若未弹出，请在「系统设置 → 通知」中允许浏览器通知。
      </footer>
    </div>
  </el-drawer>
</template>

<style scoped>
.box {
  display: flex;
  height: 100%;
  flex-direction: column;
  gap: 10px;
}

.box-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.box-title {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: 16px;
  font-weight: 600;
}

.box-actions {
  display: flex;
  gap: 6px;
}

.box-filter {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.box-refresh-state {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.box-list {
  margin: 0;
  padding: 0;
  overflow: auto;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.box-item {
  padding: 10px 12px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
  cursor: pointer;
}

.box-item.unread {
  border-color: var(--qp-accent-border);
  background: var(--qp-panel-2);
}

.item-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--qp-danger, #f56c6c);
}

.item-title {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  color: var(--qp-text);
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.item-time {
  color: var(--qp-muted);
  font-size: 11px;
  white-space: nowrap;
}

.item-body {
  margin: 8px 0 0;
  max-height: 260px;
  overflow: auto;
  color: var(--qp-text-2);
  font-family: var(--qp-font-mono);
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}

.item-source {
  margin-top: 6px;
  color: var(--qp-muted-2);
  font-size: 11px;
}

.box-more {
  text-align: center;
}

.box-foot {
  margin-top: auto;
  padding-top: 8px;
  border-top: 1px dashed var(--qp-border);
  color: var(--qp-muted);
  font-size: 11px;
  line-height: 1.5;
}
</style>
