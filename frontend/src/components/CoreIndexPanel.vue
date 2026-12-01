<script setup lang="ts">
/** 行情中心首屏：核心指数快览，点击单卡进入独立指数行情页。 */
import { computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { dateTime } from '@/utils/format'
import { useAshareOverview } from '@/utils/useAshareOverview'

/** `refreshSignal` 由行情中心工具栏的「刷新」按钮递增，避免整块重建。 */
const props = withDefaults(defineProps<{ refreshSignal?: number }>(), { refreshSignal: 0 })

const router = useRouter()
const { data, loading, error, firstLoading, ensure, manualRefresh, acquire, release } =
  useAshareOverview()

const indices = computed(() => data.value?.indices ?? [])

function fmt(value: number | undefined | null, digits = 2): string {
  if (value === undefined || value === null) return '--'
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function pct(value: number | undefined | null): string {
  if (value === undefined || value === null) return '--'
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`
}

function money(value: number | undefined | null): string {
  if (value === undefined || value === null) return '--'
  if (Math.abs(value) >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`
  if (Math.abs(value) >= 1e4) return `${(value / 1e4).toFixed(2)} 万`
  return value.toFixed(0)
}

function tone(value: number | undefined | null): 'up' | 'down' | 'default' {
  const num = value ?? 0
  if (num > 0) return 'up'
  if (num < 0) return 'down'
  return 'default'
}

function openIndex(code: string) {
  if (!code) return
  void router.push({ path: `/detail/index/${code}` })
}

onMounted(async () => {
  acquire()
  // 命中 60 秒内的缓存就直接渲染，不再每次进入都重新取一遍慢接口。
  await ensure()
})

watch(
  () => props.refreshSignal,
  () => void manualRefresh(),
)

onUnmounted(release)
</script>

<template>
  <div
    class="core-index-panel"
    v-loading="firstLoading"
    element-loading-text="正在获取核心指数…"
  >
    <div class="index-toolbar">
      <div class="index-title">
        <el-tag size="small" effect="plain" type="info">
          数据时间 {{ dateTime(data?.as_of) || '--' }}
        </el-tag>
        <el-tag v-if="loading && data" size="small" effect="plain" type="info">
          <el-icon class="spin"><Loading /></el-icon>后台刷新中
        </el-tag>
      </div>
      <div class="index-actions">
        <span class="muted">点击指数进入独立行情页</span>
        <el-button :loading="loading" @click="manualRefresh">
          <el-icon><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <el-skeleton v-if="firstLoading" :rows="2" animated />

    <el-alert
      v-else-if="error && !data"
      type="error"
      :closable="false"
      show-icon
      :title="error"
    >
      <el-button size="small" @click="manualRefresh">重试</el-button>
    </el-alert>

    <template v-else>
      <div v-if="indices.length" class="indices">
        <div
          v-for="item in indices"
          :key="item.code"
          class="index-card clickable"
          :class="tone(item.change_pct)"
          role="button"
          tabindex="0"
          @click="openIndex(item.code)"
          @keydown.enter="openIndex(item.code)"
          @keydown.space.prevent="openIndex(item.code)"
        >
          <div class="index-name">
            <span class="index-title-group">
              <strong>{{ item.name }}</strong>
              <span class="index-code mono">{{ item.code }}</span>
            </span>
            <el-icon class="arrow"><ArrowRight /></el-icon>
          </div>
          <div class="index-price data-value" :class="tone(item.change_pct)">{{ fmt(item.price) }}</div>
          <div class="index-change-row">
            <span class="pct-badge" :class="tone(item.change_pct)">{{ pct(item.change_pct) }}</span>
            <span class="index-delta data-value" :class="tone(item.change_pct)">
              {{ item.change >= 0 ? '+' : '' }}{{ fmt(item.change) }}
            </span>
          </div>
          <div class="index-meta data-value">成交额 {{ money(item.amount) }}</div>
        </div>
      </div>
      <el-empty v-else description="指数数据暂不可用" :image-size="60" />
    </template>
  </div>
</template>

<style scoped>
.core-index-panel {
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel);
}

.index-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-bottom: 1px solid var(--qp-border);
}

.index-title,
.index-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.muted {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.indices {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 1px;
  background: var(--qp-border);
}

.index-card {
  position: relative;
  padding: 13px 15px 12px;
  background: var(--qp-panel);
  border-top: 2px solid transparent;
  transition:
    background-color var(--qp-duration-fast) var(--qp-ease-out),
    border-color var(--qp-duration-fast) var(--qp-ease-out);
}

.index-card.up {
  border-top-color: var(--qp-up);
  background: linear-gradient(180deg, color-mix(in srgb, var(--qp-up) 6%, var(--qp-panel)) 0%, var(--qp-panel) 55%);
}

.index-card.down {
  border-top-color: var(--qp-down);
  background: linear-gradient(180deg, color-mix(in srgb, var(--qp-down) 6%, var(--qp-panel)) 0%, var(--qp-panel) 55%);
}

.index-card.clickable {
  cursor: pointer;
}

.index-card.clickable:hover {
  background: var(--qp-panel-2);
}

.index-name {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  color: var(--qp-text-2);
  font-size: 12.5px;
}

.index-title-group {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}

.index-title-group strong {
  font-weight: 600;
  color: var(--qp-text);
}

.index-code {
  font-size: 11px;
  color: var(--qp-muted);
}

.index-price {
  margin: 6px 0 6px;
  font-size: 24px;
  font-weight: 700;
  line-height: 1.1;
  letter-spacing: -0.025em;
}

.index-change-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.index-delta {
  font-size: 12px;
  font-weight: 500;
}

.index-meta {
  margin-top: 8px;
  padding-top: 6px;
  border-top: 1px dashed var(--qp-border);
  color: var(--qp-muted);
  font-size: 11.5px;
}

.arrow {
  font-size: 11px;
  color: var(--qp-muted-2);
}

.spin {
  margin-right: 4px;
  animation: index-spin 1s linear infinite;
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}

@keyframes index-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 700px) {
  .index-toolbar,
  .index-actions {
    align-items: flex-start;
    flex-direction: column;
  }

  .index-actions {
    width: 100%;
    gap: 6px;
  }

  .indices {
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  }
}
</style>
