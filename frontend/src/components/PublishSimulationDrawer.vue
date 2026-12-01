<script setup lang="ts">
/** 回测报告 → 仿真发布表单：重新确认名义本金、策略参数和执行参数。 */
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { backtestApi, runtimeApi, strategyApi } from '@/api'
import ParamForm from '@/components/ParamForm.vue'
import type {
  BacktestResult,
  ParamSpec,
  SimulationAccount,
  SimulationExecutionConfig,
} from '@/types'

const props = defineProps<{
  modelValue: boolean
  run: BacktestResult | null
  account?: SimulationAccount | null
}>()

const emit = defineEmits<{
  'update:modelValue': [boolean]
  published: [SimulationAccount]
}>()

const loading = ref(false)
const publishing = ref(false)
const specs = ref<ParamSpec[]>([])
const params = ref<Record<string, unknown>>({})
const error = ref('')
const title = computed(() => (props.account ? '重新发布仿真参数' : '发布到仿真'))

const form = reactive({
  accountName: '',
  notionalCapital: 1_000_000,
  autoStart: true,
})

const execution = reactive<SimulationExecutionConfig>({
  symbols: [],
  auction_source: 'fuyao',
  external_scheduler: false,
  poll_interval_seconds: 1800,
  snapshot_interval_seconds: 1800,
  history_bars: 800,
  position_pct: 0.95,
  allow_short: false,
  signal_push_enabled: true,
  signal_push_morning: '',
  signal_push_close: '',
  signal_push_night: '',
  signal_push_close_always: false,
  signal_push_night_always: false,
  commission_rate: 0.0003,
  min_commission: 5,
  slippage_bps: 1,
  stamp_duty: 0.0005,
  contract_multiplier: null,
  margin_rate: null,
  lot_size: null,
  tick_size: null,
  commission_per_lot: 0,
  close_today_commission_rate: 0,
})

const symbolsText = ref('')

/** 表单以分钟展示，提交时仍按后端契约写秒。 */
const refreshMinutes = computed({
  get: () => Math.max(1, Math.round(execution.poll_interval_seconds / 60)),
  set: (value: number) => {
    execution.poll_interval_seconds = Math.max(1, Math.round(Number(value) || 1)) * 60
  },
})

function close() {
  emit('update:modelValue', false)
}

async function initialize() {
  const current = props.account
  const run = props.run
  const strategyId = current?.strategy_id ?? run?.strategy_id
  if (!strategyId) return
  loading.value = true
  error.value = ''
  try {
    const strategy = await strategyApi.detail(strategyId)
    specs.value = strategy.param_specs
    if (current) {
      params.value = { ...current.params }
      form.accountName = current.name
      form.notionalCapital = current.notional_capital
      form.autoStart = current.auto_start
      Object.assign(execution, {
        ...execution,
        ...current.execution,
      })
      symbolsText.value = (current.execution.symbols ?? []).join(',')
    } else if (run) {
      params.value = { ...strategy.params, ...run.params }
      form.accountName = `${strategy.name} · 仿真`
      form.notionalCapital =
        run.metrics.initial_capital ||
        Number(strategy.params.initial_capital ?? 1_000_000)
      symbolsText.value = (run.symbols ?? []).join(',')
      execution.symbols = [...(run.symbols ?? [])]
      const legacy = run.params as Record<string, number | boolean | null>
      execution.position_pct = Number(legacy.position_pct ?? 0.95)
      execution.allow_short = Boolean(legacy.allow_short)
      execution.commission_rate = Number(legacy.commission_rate ?? 0.0003)
      execution.min_commission = Number(legacy.min_commission ?? 5)
      execution.slippage_bps = Number(legacy.slippage_bps ?? 1)
      execution.stamp_duty = Number(legacy.stamp_duty ?? 0.0005)
    }
  } catch (err) {
    error.value = (err as { message?: string }).message ?? '策略参数读取失败'
  } finally {
    loading.value = false
  }
}

async function publish() {
  const current = props.account
  const run = props.run
  if (!current && !run?.run_id) {
    error.value = '回测记录尚未持久化'
    return
  }
  if (!form.notionalCapital || form.notionalCapital <= 0) {
    error.value = '名义本金必须大于 0'
    return
  }
  publishing.value = true
  error.value = ''
  try {
    const symbols = symbolsText.value
      .split(/[,，\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
    const payload = {
      account_name: form.accountName.trim(),
      notional_capital: form.notionalCapital,
      params: params.value,
      execution: { ...execution, symbols },
      auto_start: form.autoStart,
    }
    const response = current
      ? await runtimeApi.reconfigure(current.id, payload)
      : await backtestApi.publishSimulation(run!.run_id!, payload)
    if (response.warning) ElMessage.warning(response.warning)
    else ElMessage.success('已发布到仿真运行中心')
    emit('published', response.account)
    close()
  } catch (err) {
    error.value = (err as { message?: string }).message ?? '发布失败'
  } finally {
    publishing.value = false
  }
}

watch(
  () => [props.modelValue, props.run?.run_id, props.account?.id],
  ([visible]) => {
    if (visible) void initialize()
  },
  { immediate: true },
)
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    :title="title"
    size="min(680px, 100vw)"
    :destroy-on-close="true"
    @close="close"
  >
    <div v-loading="loading" class="publish-drawer">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        :title="account
          ? '重新发布会沿用当前代码快照，但创建全新的名义本金和参数账本；原账户转为历史版本。'
          : '发布会冻结本次回测对应策略代码，并创建一份独立的仿真账本。重新发布不会覆盖旧订单和头寸。'"
      />
      <el-alert
        v-if="(props.run?.market ?? props.account?.market) === 'a_share'"
        type="success"
        :closable="false"
        show-icon
        title="A 股仿真统一使用 Fuyao 官方集合竞价快照；历史行情仍可来自 Fuyao、akshare 或本地行情库。"
      />
      <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" />

      <section class="publish-section">
        <div class="section-head">
          <div>
            <strong>账户设置</strong>
            <span>名义本金决定仿真下单规模；每轮强制拉取最新行情并重跑策略，成交后权益随头寸损益变化。</span>
          </div>
          <el-tag size="small" type="success" effect="plain">SIMULATION</el-tag>
        </div>
        <el-form label-position="top">
          <div class="form-grid">
            <el-form-item label="仿真账户名称">
              <el-input v-model="form.accountName" maxlength="160" show-word-limit />
            </el-form-item>
            <el-form-item label="名义本金">
              <el-input-number v-model="form.notionalCapital" :min="1000" :step="100000" style="width: 100%" />
            </el-form-item>
            <el-form-item label="行情拉取间隔（分钟）">
              <el-input-number v-model="refreshMinutes" :min="1" :max="1440" :step="5" style="width: 100%" />
            </el-form-item>
            <el-form-item label="历史窗口（K 线）">
              <el-input-number v-model="execution.history_bars" :min="50" :max="5000" :step="50" style="width: 100%" />
            </el-form-item>
            <el-form-item label="损益快照间隔（秒）">
              <el-input-number v-model="execution.snapshot_interval_seconds" :min="30" :max="86400" :step="30" style="width: 100%" />
            </el-form-item>
            <el-form-item label="服务重启后自动启动">
              <el-switch v-model="form.autoStart" />
            </el-form-item>
          </div>
        </el-form>
      </section>

      <section class="publish-section">
        <div class="section-head">
          <div>
            <strong>策略运行参数</strong>
            <span>默认沿用回测参数，可在发布前覆盖；参数与代码快照一并冻结。</span>
          </div>
          <el-tag size="small" effect="plain">v{{ account?.strategy_version_no ?? run?.strategy_version_no ?? '--' }}</el-tag>
        </div>
        <ParamForm v-model="params" :specs="specs" />
      </section>

      <section class="publish-section">
        <div class="section-head">
          <div>
            <strong>执行与风控</strong>
            <span>A 股 / 期货使用国内手数、T+1、保证金和费用规则；其它市场使用现金账户简化规则。</span>
          </div>
        </div>
        <el-form label-position="top">
          <div class="form-grid">
            <el-form-item label="仓位比例">
              <el-slider v-model="execution.position_pct" :min="0.05" :max="1" :step="0.05" show-input />
            </el-form-item>
            <el-form-item label="允许做空">
              <el-switch v-model="execution.allow_short" />
            </el-form-item>
            <el-form-item label="开启信号发送">
              <el-switch v-model="execution.signal_push_enabled" />
            </el-form-item>
            <el-form-item label="收盘目标不变也推送">
              <el-switch
                v-model="execution.signal_push_close_always"
                :disabled="!execution.signal_push_enabled"
              />
            </el-form-item>
            <el-form-item label="夜盘目标不变也推送">
              <el-switch
                v-model="execution.signal_push_night_always"
                :disabled="!execution.signal_push_enabled"
              />
            </el-form-item>
            <el-form-item label="手续费率">
              <el-input-number v-model="execution.commission_rate" :min="0" :max="0.05" :step="0.0001" :precision="4" style="width: 100%" />
            </el-form-item>
            <el-form-item label="最小佣金">
              <el-input-number v-model="execution.min_commission" :min="0" :step="1" style="width: 100%" />
            </el-form-item>
            <el-form-item label="滑点（bp）">
              <el-input-number v-model="execution.slippage_bps" :min="0" :max="200" :step="0.5" style="width: 100%" />
            </el-form-item>
            <el-form-item label="候选池（组合策略，逗号分隔）">
              <el-input v-model="symbolsText" placeholder="600519,000001" />
            </el-form-item>
          </div>
        </el-form>
      </section>
    </div>

    <template #footer>
      <div class="drawer-footer">
        <el-button @click="close">取消</el-button>
        <el-button type="primary" :loading="publishing" :disabled="loading" @click="publish">
          <el-icon><Promotion /></el-icon>确认发布
        </el-button>
      </div>
    </template>
  </el-drawer>
</template>

<style scoped>
.publish-drawer {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.publish-section {
  padding: 14px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel-2);
}

.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.section-head > div {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.section-head strong {
  color: var(--qp-text);
  font-size: 13px;
}

.section-head span {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  line-height: 1.55;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 14px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

@media (max-width: 700px) {
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
