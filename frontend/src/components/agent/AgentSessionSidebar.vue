<script setup lang="ts">
import { computed, ref } from 'vue'
import { filterAgentSessions, plainTextPreview } from '@/utils/agentView'
import type { AgentSessionSummary } from '@/types'

const props = withDefaults(
  defineProps<{
    sessions: AgentSessionSummary[]
    activeId: number | null
    loading?: boolean
  }>(),
  { loading: false },
)

const emit = defineEmits<{
  open: [session: AgentSessionSummary]
  remove: [session: AgentSessionSummary]
  clear: []
  newSession: []
  close: []
}>()

const query = ref('')
const filtered = computed(() => filterAgentSessions(props.sessions, query.value))
const marketLabels: Record<string, string> = {
  a_share: 'A 股',
  futures: '期货',
  metals: '贵金属',
  forex: '外汇',
  us_stock: '美股',
  hk_stock: '港股',
}

function formatTime(value: string): string {
  if (!value) return ''
  const text = value.includes('T') ? value : value.replace(' ', 'T')
  const iso = /[zZ]|[+-]\d{2}:?\d{2}$/.test(text) ? text : `${text}Z`
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  const sameDay = date.toDateString() === now.toDateString()
  if (sameDay) {
    return date.toLocaleTimeString('zh-CN', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
  }
  return `${date.getMonth() + 1}/${date.getDate()}`
}

function select(session: AgentSessionSummary) {
  emit('open', session)
  emit('close')
}
</script>

<template>
  <aside class="agent-sidebar" aria-label="问答历史会话">
    <div class="sidebar-head">
      <div>
        <strong>研究会话</strong>
        <span>{{ sessions.length }} 个</span>
      </div>
      <button class="close-mobile" type="button" aria-label="关闭历史会话" @click="emit('close')">
        <el-icon><Close /></el-icon>
      </button>
    </div>

    <el-button class="new-session" type="primary" plain @click="emit('newSession')">
      <el-icon><Plus /></el-icon>
      新建会话
    </el-button>

    <el-input v-model="query" clearable placeholder="搜索标题、标的或内容">
      <template #prefix>
        <el-icon><Search /></el-icon>
      </template>
    </el-input>

    <div v-loading="loading" class="session-list">
      <el-empty
        v-if="!filtered.length"
        :description="query ? '没有匹配的会话' : '还没有历史会话'"
        :image-size="54"
      />
      <div
        v-for="session in filtered"
        :key="session.id"
        class="session-item"
        :class="{ active: session.id === activeId }"
        role="button"
        tabindex="0"
        :aria-current="session.id === activeId ? 'true' : undefined"
        @click="select(session)"
        @keydown.enter="select(session)"
        @keydown.space.prevent="select(session)"
      >
        <div class="session-main">
          <div class="session-title">{{ session.title || '新的会话' }}</div>
          <p class="session-preview">{{ plainTextPreview(session.preview) || '尚未生成研究结论' }}</p>
          <div class="session-meta">
            <span v-if="session.market" class="market-chip">
              {{ marketLabels[session.market] || session.market }}
            </span>
            <span v-if="session.symbol" class="symbol">{{ session.symbol }}</span>
            <span>{{ session.turn_count }} 轮</span>
            <time>{{ formatTime(session.updated_at) }}</time>
          </div>
        </div>
        <button
          type="button"
          class="delete-session"
          title="删除会话"
          aria-label="删除会话"
          @click.stop="emit('remove', session)"
        >
          <el-icon><Delete /></el-icon>
        </button>
      </div>
    </div>

    <button
      v-if="sessions.length"
      class="clear-history"
      type="button"
      @click="emit('clear')"
    >
      清空全部历史
    </button>
  </aside>
</template>

<style scoped>
.agent-sidebar {
  display: flex;
  width: 252px;
  flex: 0 0 252px;
  min-height: 0;
  flex-direction: column;
  gap: 10px;
  padding: 14px 12px;
  border-right: 1px solid var(--qp-border);
  background:
    linear-gradient(180deg, color-mix(in srgb, var(--qp-panel-2) 74%, transparent), transparent 140px),
    var(--qp-panel);
}

.sidebar-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.sidebar-head > div {
  display: flex;
  align-items: baseline;
  gap: 7px;
}

.sidebar-head strong {
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: 14px;
  font-weight: 600;
}

.sidebar-head span {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.close-mobile {
  display: none;
  width: 28px;
  height: 28px;
  place-items: center;
  border: 0;
  border-radius: var(--qp-radius-sm);
  background: transparent;
  color: var(--qp-muted);
  cursor: pointer;
}

.close-mobile:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.new-session {
  width: 100%;
}

.session-list {
  display: flex;
  min-height: 120px;
  flex: 1;
  flex-direction: column;
  gap: 4px;
  overflow-y: auto;
}

.session-item {
  position: relative;
  display: flex;
  min-width: 0;
  gap: 4px;
  padding: 10px 8px 9px;
  border: 1px solid transparent;
  border-radius: calc(var(--qp-radius-sm) + 1px);
  cursor: pointer;
  transition:
    background-color var(--qp-duration-fast) var(--qp-ease-out),
    border-color var(--qp-duration-fast) var(--qp-ease-out);
}

.session-item:hover,
.session-item:focus-visible {
  border-color: var(--qp-border);
  background: var(--qp-panel-2);
  outline: none;
}

.session-item.active {
  border-color: var(--qp-accent-border);
  background: var(--qp-accent-bg);
  box-shadow: inset 2px 0 0 var(--qp-accent);
}

.session-main {
  min-width: 0;
  flex: 1;
}

.session-title {
  overflow: hidden;
  color: var(--qp-text);
  font-size: 12px;
  font-weight: 500;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.session-preview {
  display: -webkit-box;
  margin: 3px 0 0;
  overflow: hidden;
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
  line-height: 1.45;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.session-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 7px;
  color: var(--qp-muted-2);
  font-family: var(--qp-font-mono);
  font-size: 10px;
}

.session-meta time {
  margin-left: auto;
}

.market-chip {
  padding: 1px 5px;
  border: 1px solid var(--qp-border);
  border-radius: 3px;
  background: var(--qp-panel);
  font-family: var(--qp-font-body);
}

.symbol {
  color: var(--qp-text-2);
}

.delete-session {
  display: grid;
  width: 24px;
  height: 24px;
  flex: 0 0 auto;
  place-items: center;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--qp-muted-2);
  cursor: pointer;
  opacity: 0;
}

.session-item:hover .delete-session,
.session-item:focus-within .delete-session {
  opacity: 1;
}

.delete-session:hover {
  background: var(--qp-panel-3);
  color: var(--el-color-danger);
}

.clear-history {
  min-height: 30px;
  border: 0;
  background: transparent;
  color: var(--qp-muted-2);
  font: inherit;
  font-size: var(--qp-font-caption);
  cursor: pointer;
}

.clear-history:hover {
  color: var(--el-color-danger);
}

@media (max-width: 980px) {
  .agent-sidebar {
    position: fixed;
    z-index: 30;
    top: 64px;
    bottom: 12px;
    left: 12px;
    width: min(320px, calc(100vw - 48px));
    border: 1px solid var(--qp-border);
    border-radius: var(--qp-radius);
    box-shadow: var(--qp-shadow);
    transform: translateX(calc(-100% - 28px));
    transition: transform var(--qp-duration-medium) var(--qp-ease-out);
  }

  .agent-sidebar.open {
    transform: translateX(0);
  }

  .close-mobile {
    display: grid;
  }
}
</style>
