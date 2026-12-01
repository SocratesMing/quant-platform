<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { dataApi } from '@/api'
import MetricCard from '@/components/MetricCard.vue'
import SymbolSearch from '@/components/SymbolSearch.vue'
import { dateTime } from '@/utils/format'
import type { IngestResponse, MarketKey, Period, ProviderOverview, StoreOverview } from '@/types'

const loading = ref(false)
const store = ref<StoreOverview | null>(null)
const providers = ref<ProviderOverview | null>(null)
const dialogVisible = ref(false)
const running = ref(false)
const ingestResult = ref<IngestResponse | null>(null)

const form = reactive({
  allMarkets: true,
  market: 'a_share' as MarketKey,
  symbols: '',
  period: '1d' as Period,
  adjust: 'auto' as 'auto' | 'none' | 'qfq' | 'hfq',
  start: '',
  bars: 2000,
})

const markets: Array<{ label: string; value: MarketKey }> = [
  { label: 'A 股', value: 'a_share' },
  { label: '期货', value: 'futures' },
  { label: '贵金属', value: 'metals' },
  { label: '外汇', value: 'forex' },
  { label: '美股', value: 'us_stock' },
  { label: '港股', value: 'hk_stock' },
]

const periods: Array<{ label: string; value: Period }> = [
  { label: '1分', value: '1m' },
  { label: '5分', value: '5m' },
  { label: '15分', value: '15m' },
  { label: '30分', value: '30m' },
  { label: '60分', value: '60m' },
  { label: '日线', value: '1d' },
]

const sizeText = computed(() => {
  const bytes = store.value?.stats.size_bytes ?? 0
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`
  return `${(bytes / 1024).toFixed(1)} KB`
})

const symbolCount = computed(
  () => new Set((store.value?.series ?? []).map((item) => `${item.market}/${item.symbol}`)).size,
)

async function load() {
  loading.value = true
  try {
    const [storeData, providerData] = await Promise.all([dataApi.store(), dataApi.providers()])
    store.value = storeData
    providers.value = providerData
    if (!form.start) form.start = providerData.history_start_date ?? ''
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '加载数据源状态失败')
  } finally {
    loading.value = false
  }
}

async function runIngest() {
  running.value = true
  ingestResult.value = null
  try {
    const symbols = form.symbols
      .split(/[,\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
    const result = await dataApi.ingest({
      all_markets: form.allMarkets,
      market: form.allMarkets ? null : form.market,
      symbols: form.allMarkets ? [] : symbols,
      period: form.period,
      bars: form.bars,
      start: form.start || null,
      adjust: form.adjust === 'auto' ? null : form.adjust,
    })
    ingestResult.value = result
    await load()
    if (result.failed === 0) {
      ElMessage.success(
        `全部入库成功（${result.succeeded} 条序列，实际更新 ${result.changed_datasets} 条）`,
      )
    } else {
      ElMessage.warning(
        `入库完成：成功 ${result.succeeded}，失败 ${result.failed}，实际更新 ${result.changed_datasets} 条`,
      )
    }
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '下载失败')
  } finally {
    running.value = false
  }
}

async function clearStore() {
  try {
    await ElMessageBox.confirm('确认清空本地行情库？已下载的历史数据会被删除（不影响上游数据）。', '清空确认', {
      type: 'warning',
    })
    const result = await dataApi.clear()
    ElMessage.success(`已删除 ${result.removed} 条序列`)
    await load()
  } catch (error) {
    if (error !== 'cancel') ElMessage.error((error as { message?: string }).message ?? '清空失败')
  }
}

function openDialog() {
  ingestResult.value = null
  form.start = providers.value?.history_start_date ?? ''
  dialogVisible.value = true
}

onMounted(load)
</script>

<template>
  <el-card shadow="never" class="store-panel" v-loading="loading">
    <template #header>
      <div class="card-head">
        <span>
          数据源与本地行情库
          <el-tag v-if="providers" size="small" effect="plain">数据模式：{{ providers.data_mode }}</el-tag>
          <el-tag v-if="providers?.primary_label" size="small" effect="plain" type="primary">
            主源：{{ providers.primary_label }}
          </el-tag>
        </span>
        <div class="head-actions">
          <el-button size="small" :loading="loading" @click="load">刷新</el-button>
          <el-button size="small" type="danger" plain @click="clearStore">清空本地库</el-button>
          <el-button size="small" type="primary" @click="openDialog">下载历史数据</el-button>
        </div>
      </div>
    </template>

    <div class="metric-grid">
      <MetricCard label="本地序列" :value="store?.stats.series ?? 0" unit="条" tone="accent" />
      <MetricCard label="K 线总量" :value="(store?.stats.rows ?? 0).toLocaleString()" unit="根" />
      <MetricCard label="覆盖品种" :value="symbolCount" unit="个" />
      <MetricCard label="占用空间" :value="sizeText" />
      <MetricCard
        label="写穿缓存"
        :value="store?.write_through ? '已开启' : '已关闭'"
        hint="远程取数成功后自动落本地库，让历史回测可复现"
      />
    </div>

    <div v-if="store?.series?.length" class="series">
      <el-table :data="store.series.slice(0, 12)" size="small" style="width: 100%">
        <el-table-column prop="market" label="市场" min-width="82" align="center" />
        <el-table-column prop="symbol" label="品种" min-width="92" />
        <el-table-column prop="period" label="周期" width="60" align="center" />
        <el-table-column prop="adjust" label="复权" width="64" align="center" />
        <el-table-column prop="rows" label="根数" min-width="76" align="right" />
        <el-table-column label="起始" min-width="126">
          <template #default="{ row }">{{ dateTime(row.start) || '--' }}</template>
        </el-table-column>
        <el-table-column label="结束" min-width="126">
          <template #default="{ row }">{{ dateTime(row.end) || '--' }}</template>
        </el-table-column>
        <el-table-column prop="source" label="来源" min-width="110" show-overflow-tooltip />
        <el-table-column label="入库时间" min-width="132">
          <template #default="{ row }">{{ dateTime(row.updated_at) || '--' }}</template>
        </el-table-column>
      </el-table>
      <div class="more" v-if="store.series.length > 12">仅展示前 12 条，共 {{ store.series.length }} 条</div>
    </div>
    <el-empty v-else description="本地库还是空的，点「下载历史数据」初始化" :image-size="60" />

    <el-dialog
      v-model="dialogVisible"
      title="下载历史数据到本地库"
      width="min(680px, calc(100vw - 24px))"
    >
      <el-form label-width="96px">
        <el-form-item label="范围">
          <el-switch v-model="form.allMarkets" active-text="全部市场默认品种" inactive-text="指定市场" />
        </el-form-item>
        <el-form-item v-if="!form.allMarkets" label="市场">
          <el-select v-model="form.market" style="width: 200px">
            <el-option v-for="item in markets" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="!form.allMarkets" label="品种代码">
          <SymbolSearch
            :market="form.market"
            :model-value="form.symbols"
            placeholder="留空使用该市场默认品种；可搜索并多选"
            width="100%"
            multiple
            @update:model-value="(value: string) => (form.symbols = value)"
          />
        </el-form-item>
        <el-form-item label="历史起点">
          <div class="date-field">
            <el-date-picker
              v-model="form.start"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="留空 = 上市以来 / 最早可得数据"
              clearable
              style="width: 220px"
            />
            <span class="field-note">默认跟随设置页；留空时从股票上市后的第一根 K 线开始。</span>
          </div>
        </el-form-item>
        <el-form-item label="复权 / 周期 / 上限">
          <div class="inline">
            <el-select v-model="form.adjust" style="width: 116px">
              <el-option label="自动" value="auto" />
              <el-option label="不复权" value="none" />
              <el-option label="前复权" value="qfq" />
              <el-option label="后复权" value="hfq" />
            </el-select>
            <el-select v-model="form.period" style="width: 140px">
              <el-option v-for="item in periods" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <el-input-number v-model="form.bars" :min="60" :max="20000" :step="200" style="flex: 1" />
          </div>
        </el-form-item>
      </el-form>

      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="留空起点时，日线从上市日或数据源最早可得日期开始；已有本地序列的增量同步仍从本地水位继续。下载会按数据源优先级依次尝试。"
      />

      <div v-if="ingestResult" class="ingest-result">
        <el-alert
          :type="ingestResult.failed ? 'warning' : 'success'"
          :closable="false"
          show-icon
          :title="`成功 ${ingestResult.succeeded} / ${ingestResult.requested}，失败 ${ingestResult.failed}`"
        />
        <el-table :data="ingestResult.results" size="small" max-height="240" style="margin-top: 10px">
          <el-table-column prop="market" label="市场" width="90" align="center" />
          <el-table-column prop="symbol" label="品种" width="100" />
          <el-table-column prop="period" label="周期" width="70" align="center" />
          <el-table-column prop="adjust" label="复权" width="76" align="center" />
          <el-table-column label="结果" width="80" align="center">
            <template #default="{ row }">
              <el-tag :type="row.ok ? 'success' : 'danger'" size="small" effect="dark">{{ row.ok ? 'OK' : '失败' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="rows" label="根数" width="80" align="right" />
          <el-table-column label="说明" show-overflow-tooltip>
            <template #default="{ row }">{{ row.ok ? `${row.start} → ${row.end}` : row.error }}</template>
          </el-table-column>
        </el-table>
      </div>

      <template #footer>
        <el-button @click="dialogVisible = false">关闭</el-button>
        <el-button type="primary" :loading="running" @click="runIngest">
          {{ running ? '下载中…' : '开始下载' }}
        </el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<style scoped>
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}

.head-actions {
  display: flex;
  gap: 8px;
}

.series {
  margin-top: 16px;
}

.more {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  padding-top: 6px;
}

.inline {
  display: flex;
  gap: 8px;
  width: 100%;
}

.date-field {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.field-note {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.ingest-result {
  margin-top: 12px;
}
</style>
