<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { useSyncStore } from '@/stores/sync'
import MetricCard from '@/components/MetricCard.vue'
import { dateTime } from '@/utils/format'

const store = useSyncStore()

const labels: Record<string, string> = {
  a_share: 'A股',
  futures: '期货',
  us_stock: '美股',
  hk_stock: '港股',
  metals: '贵金属',
  forex: '外汇',
}

const symbolTotal = computed(() => store.symbols?.total ?? 0)
const jobStageLabels: Record<string, string> = {
  queued: '排队中',
  symbols: '刷新标的字典',
  history: '同步历史行情',
  finished: '已完成',
  skipped: '已跳过',
  cancelled: '已取消',
  failed: '失败',
  interrupted: '已中断',
}
const jobStageText = computed(() => jobStageLabels[store.activeJob?.stage ?? ''] ?? store.activeJob?.stage ?? '')
const jobProgressStatus = computed<'success' | 'warning' | 'exception' | undefined>(() => {
  if (store.activeJob?.status === 'success') return 'success'
  if (store.activeJob?.status === 'partial') return 'warning'
  if (store.activeJob?.status === 'failed' || store.activeJob?.status === 'cancelled') return 'exception'
  return undefined
})
const failedSymbolMarkets = computed(() =>
  Object.entries(store.symbols?.market_status ?? {})
    .filter(([, state]) => state.state === 'failed')
    .map(([market, state]) => `${labels[market] ?? market}：${state.error}`),
)
const symbolSources = computed(() =>
  Object.entries(store.symbols?.market_status ?? {})
    .filter(([, state]) => state.state === 'success' && state.source)
    .map(([market, state]) => ({
      market,
      label: labels[market] ?? market,
      source: sourceLabel(state.source ?? ''),
    })),
)
const marketText = computed(() => {
  const markets = store.symbols?.markets ?? {}
  const parts = Object.entries(markets)
    .filter(([, count]) => count > 0)
    .map(([key, count]) => `${labels[key] ?? key} ${count}`)
  return parts.join(' · ') || '--'
})

function sourceLabel(source: string): string {
  const labels: Record<string, string> = {
    'tencent:a-share': '腾讯证券',
    'official:sse+szse': '沪深交易所',
    'nasdaqtrader:symbol-directory': 'Nasdaq Trader',
    'hkex:list-of-securities': '港交所',
    'sina:futures-main-direct': '新浪期货',
    'akshare:stock_info_a_code_name': 'AkShare',
    catalog: '内置目录',
  }
  return labels[source] ?? source
}

function sizeText(): string {
  const bytes = store.symbols?.size_bytes ?? 0
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`
  return `${(bytes / 1024).toFixed(1)} KB`
}

async function runSync() {
  try {
    const result = await store.run(true)
    if (result.status === 'success') ElMessage.success('同步完成')
    else if (result.status === 'partial') ElMessage.warning(`同步完成，但有 ${result.failed} 项失败`)
    else if (result.status === 'skipped') ElMessage.warning('本次同步已跳过（离线模式或已有任务）')
    else if (result.status === 'cancelled') ElMessage.warning('同步任务已取消')
    else ElMessage.error(result.error || '同步失败')
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '同步失败')
  }
}

async function refreshSymbols() {
  try {
    await store.refreshSymbols()
    if (failedSymbolMarkets.value.length) {
      ElMessage.warning(`标的字典部分刷新：${failedSymbolMarkets.value.join('；')}`)
    } else {
      ElMessage.success(`标的字典已刷新：${store.symbols?.total ?? 0} 条`)
    }
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '刷新失败')
  }
}

onMounted(async () => {
  await store.load()
  if (store.status?.running && store.status.active_job_id) {
    void store.follow(store.status.active_job_id)
  }
})
</script>

<template>
  <el-card shadow="never" class="sync-panel">
    <template #header>
      <div class="card-head">
        <span>
          数据同步与标的字典
          <el-tag v-if="store.status" size="small" effect="plain" type="info">
            {{ store.status.data_mode }} · 每 {{ store.status.interval_minutes }} 分钟
          </el-tag>
          <el-tag v-if="store.symbols?.stale" size="small" type="warning" effect="dark">标的缓存待更新</el-tag>
        </span>
        <div class="head-actions">
          <el-button size="small" :loading="store.refreshingSymbols" @click="refreshSymbols">
            刷新标的字典
          </el-button>
          <el-button size="small" type="primary" :loading="store.running" @click="runSync">
            {{ store.running ? '同步中…' : '立即同步' }}
          </el-button>
        </div>
      </div>
    </template>

    <div class="metric-grid">
      <MetricCard label="标的字典" :value="symbolTotal.toLocaleString()" unit="条" tone="accent" :hint="marketText" />
      <MetricCard label="缓存文件" :value="sizeText()" />
      <MetricCard label="最近刷新" :value="dateTime(store.symbols?.updated_at) || '尚未刷新'" />
      <MetricCard label="最近同步" :value="dateTime(store.status?.last_finished) || '尚未同步'" />
      <MetricCard label="下次同步" :value="dateTime(store.status?.next_run_at) || '--'" />
      <MetricCard label="启动同步" :value="store.status?.on_startup ? '已开启' : '已关闭'" />
    </div>

    <div v-if="symbolSources.length" class="source-row">
      <span class="source-row__label">字典来源</span>
      <el-tag v-for="item in symbolSources" :key="item.market" size="small" effect="plain">
        {{ item.label }} · {{ item.source }}
      </el-tag>
    </div>

    <div v-if="store.activeJob" class="job-progress">
      <div class="job-head">
        <span>
          任务 <span class="mono">{{ store.activeJob.job_id.slice(0, 8) }}</span>
          · {{ jobStageText }}
        </span>
        <span class="muted">
          {{ store.activeJob.completed }} / {{ store.activeJob.total }}
          <template v-if="store.activeJob.failed"> · 失败 {{ store.activeJob.failed }}</template>
        </span>
      </div>
      <el-progress
        :percentage="Math.round(store.activeJob.progress * 100)"
        :status="jobProgressStatus"
        :stroke-width="8"
      />
      <div v-if="store.activeJob.error" class="job-error">{{ store.activeJob.error }}</div>
    </div>

    <el-alert
      v-if="store.status?.last_error"
      type="warning"
      :closable="false"
      show-icon
      class="sync-error"
      :title="`上次同步异常：${store.status.last_error}`"
    />
    <el-alert
      v-if="failedSymbolMarkets.length"
      type="warning"
      :closable="false"
      show-icon
      class="sync-error"
      :title="`标的字典部分市场刷新失败：${failedSymbolMarkets.join('；')}`"
    />
  </el-card>
</template>

<style scoped>
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 13px;
}

.head-actions {
  display: flex;
  gap: 8px;
}

.metric-grid {
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
}

.source-row {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  margin-top: 12px;
}

.source-row__label {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
}

.job-progress {
  margin-top: 12px;
  padding: 10px 12px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel);
}

.job-head {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 7px;
  font-size: 12px;
}

.mono {
  font-family: var(--qp-font-mono);
}

.job-error {
  margin-top: 7px;
  color: var(--el-color-danger);
  font-size: var(--qp-font-caption);
  word-break: break-word;
}

.sync-error {
  margin-top: 10px;
}
</style>
