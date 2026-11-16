<script setup lang="ts">
/**
 * 回测参数表单（回测中心「新建回测」抽屉与回测报告页「重新回测」共用）。
 *
 * 只负责收集参数并提交 `POST /backtests/jobs`，轮询成功后抛出 `done`，
 * 跳转 / 刷新列表交给调用方决定。
 */
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { strategyApi } from '@/api'
import { useBacktestStore } from '@/stores/backtest'
import { useStrategyStore } from '@/stores/strategy'
import type { BacktestRequest, BacktestResult, MarketKey, ParamSpec, Period, StrategyTemplate } from '@/types'
import ParamForm from '@/components/ParamForm.vue'
import SymbolSearch from '@/components/SymbolSearch.vue'

const props = withDefaults(
  defineProps<{
    strategyId?: number | null
    /** 预填参数（例如从回测报告页「重新回测」带过来的市场 / 标的 / 周期） */
    preset?: Partial<BacktestRequest> | null
  }>(),
  { strategyId: null, preset: null },
)
const emit = defineEmits<{ done: [result: BacktestResult] }>()

const store = useBacktestStore()
const strategyStore = useStrategyStore()

const specs = ref<ParamSpec[]>([])
const params = ref<Record<string, unknown>>({})
const dateRange = ref<[string, string] | null>(null)
const priority = ref(0)
/** 未选策略时用的内置模板（后端 /strategies/templates 的第一套，通常为双均线） */
const defaultTemplate = ref<StrategyTemplate | null>(null)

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
  { label: '周线', value: '1w' },
]

async function loadStrategy(id: number) {
  const detail = await strategyStore.loadDetail(id)
  store.setForm({
    strategy_id: id,
    market: detail.market,
    symbol: detail.symbol,
    period: detail.period,
  })
  specs.value = detail.param_specs
  params.value = { ...detail.params }
}

async function run() {
  try {
    const payload: Record<string, unknown> = {
      params: params.value,
      start: dateRange.value?.[0] ?? null,
      end: dateRange.value?.[1] ?? null,
    }
    if (!store.form.strategy_id) {
      // 表单里写了「不选则使用默认双均线策略」，这里把内置模板代码带上
      if (!defaultTemplate.value) {
        ElMessage.warning('策略模板尚未加载完成，请稍后重试或先选择一个策略')
        return
      }
      payload.code = defaultTemplate.value.code
    }
    const result = await store.run(payload, priority.value)
    ElMessage.success(`回测完成，耗时 ${result?.duration_ms?.toFixed(0) ?? 0} ms`)
    emit('done', result as BacktestResult)
  } catch (error) {
    const message = (error as { message?: string }).message ?? '回测失败'
    if (message.includes('取消')) ElMessage.warning(message)
    else ElMessage.error(message)
  }
}

async function cancel() {
  try {
    await store.cancelJob()
    ElMessage.info('已请求取消回测任务')
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '取消任务失败')
  }
}

/** 用户手动切换策略（下拉 change 事件，避免 watch 把预填参数又覆盖回去）。 */
async function pickStrategy(id: number | null | undefined) {
  store.setForm({ strategy_id: id ?? null })
  if (!id) {
    specs.value = []
    params.value = {}
    return
  }
  await loadStrategy(id)
}

function onMarketChange(value: MarketKey) {
  if (value === 'futures') {
    store.setForm({ commission_rate: 0.0001, min_commission: 0, allow_short: true })
  } else if (value === 'a_share') {
    store.setForm({ commission_rate: 0.0003, min_commission: 5, allow_short: false })
  }
}

onMounted(async () => {
  await strategyStore.loadList()
  try {
    const templates = await strategyApi.templates()
    defaultTemplate.value =
      templates.find((item) => item.name.includes('双均线')) ?? templates[0] ?? null
  } catch {
    defaultTemplate.value = null
  }
  const preset = props.preset ?? null
  const presetStrategyId = typeof preset?.strategy_id === 'number' ? preset.strategy_id : null
  const strategyId = props.strategyId ?? presetStrategyId
  if (strategyId) await loadStrategy(strategyId)
  if (preset) {
    // 预填（回测报告「重新回测」）优先级最高：先载入策略，再覆盖成这一轮实际的标的与费用
    store.setForm(preset)
    if (preset.params) params.value = { ...params.value, ...preset.params }
  }
})
</script>

<template>
  <div class="backtest-form">
    <el-form label-width="96px" label-position="left" size="default">
      <el-form-item label="策略">
        <el-select
          v-model="store.form.strategy_id"
          placeholder="不选则使用默认双均线策略"
          clearable
          style="width: 100%"
          @change="pickStrategy"
        >
          <el-option v-for="item in strategyStore.items" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="市场 / 标的">
        <div class="inline">
          <el-select v-model="store.form.market" style="width: 120px" @change="onMarketChange">
            <el-option v-for="item in markets" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <SymbolSearch
            :market="store.form.market ?? null"
            :model-value="store.form.symbol ?? ''"
            placeholder="搜索代码 / 名称"
            width="auto"
            @update:model-value="(value: string) => (store.form.symbol = value)"
          />
        </div>
      </el-form-item>
      <el-form-item label="周期 / 根数">
        <div class="inline">
          <el-select v-model="store.form.period" style="width: 120px">
            <el-option v-for="item in periods" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-input-number v-model="store.form.bars" :min="50" :max="5000" :step="50" style="flex: 1" />
        </div>
      </el-form-item>
      <el-form-item label="时间区间">
        <el-date-picker
          v-model="dateRange"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          style="width: 100%"
        />
      </el-form-item>
      <el-form-item label="初始资金">
        <el-input-number v-model="store.form.initial_capital" :min="10000" :step="100000" style="width: 100%" />
      </el-form-item>
      <el-form-item label="手续费率">
        <el-input-number
          v-model="store.form.commission_rate"
          :min="0"
          :max="0.05"
          :step="0.0001"
          :precision="4"
          style="width: 100%"
        />
      </el-form-item>
      <el-form-item label="最小佣金">
        <el-input-number v-model="store.form.min_commission" :min="0" :step="1" style="width: 100%" />
      </el-form-item>
      <el-form-item label="滑点(bp)">
        <el-input-number v-model="store.form.slippage_bps" :min="0" :max="200" :step="0.5" style="width: 100%" />
      </el-form-item>
      <el-form-item label="印花税">
        <el-input-number
          v-model="store.form.stamp_duty"
          :min="0"
          :max="0.05"
          :step="0.0001"
          :precision="4"
          style="width: 100%"
        />
      </el-form-item>
      <el-form-item label="仓位比例">
        <el-slider v-model="store.form.position_pct" :min="0.05" :max="1" :step="0.05" show-input />
      </el-form-item>
      <el-form-item label="允许做空">
        <el-switch v-model="store.form.allow_short" />
      </el-form-item>
      <el-form-item label="回测引擎">
        <el-radio-group v-model="store.form.engine">
          <el-radio-button value="portfolio">组合轮动</el-radio-button>
          <el-radio-button value="domestic">国内规则</el-radio-button>
          <el-radio-button value="fast">快速向量化</el-radio-button>
          <el-radio-button value="nautilus">Nautilus</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="任务优先级">
        <el-radio-group v-model="priority">
          <el-radio-button :value="0">普通</el-radio-button>
          <el-radio-button :value="50">较高</el-radio-button>
          <el-radio-button :value="100">最高</el-radio-button>
        </el-radio-group>
      </el-form-item>
    </el-form>

    <el-divider content-position="left">策略参数</el-divider>
    <ParamForm v-model="params" :specs="specs" />

    <el-button type="primary" class="run-btn" :loading="store.running" @click="run">
      <el-icon><CaretRight /></el-icon>开始回测
    </el-button>
    <el-alert
      v-if="store.running && store.job"
      type="info"
      :closable="false"
      show-icon
      class="queue-hint"
      :title="store.job.status === 'queued' ? `任务 ${store.job.job_id.slice(0, 8)} 正在排队` : `任务 ${store.job.job_id.slice(0, 8)} 正在执行`"
    >
      <el-button size="small" type="danger" plain :loading="false" @click="cancel">
        取消任务
      </el-button>
    </el-alert>
    <el-alert
      v-if="store.form.engine === 'domestic'"
      type="success"
      :closable="false"
      show-icon
      title="按 A 股/期货规则撮合：手数、T+1、涨跌停、印花税、合约乘数与保证金"
      class="engine-hint"
    />
    <el-alert
      v-if="store.form.engine === 'portfolio'"
      type="success"
      :closable="false"
      show-icon
      title="组合轮动会使用策略参数中的候选池，执行目标权重、止盈止损与空仓"
      class="engine-hint"
    />
    <el-alert
      v-if="store.form.engine === 'nautilus'"
      type="info"
      :closable="false"
      show-icon
      title="Nautilus 未安装时后端会回退到国内规则引擎，并在日志中标注"
      class="engine-hint"
    />
  </div>
</template>

<style scoped>
.inline {
  display: flex;
  gap: 8px;
  width: 100%;
}

/* 标的选择框占满市场下拉之外的剩余宽度 */
.inline :deep(.symbol-search) {
  flex: 1;
  min-width: 0;
}

.run-btn {
  width: 100%;
  margin-top: 14px;
}

.engine-hint {
  margin-top: 10px;
}

.queue-hint {
  margin-top: 10px;
}
</style>
