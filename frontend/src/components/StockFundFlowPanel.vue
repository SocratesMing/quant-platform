<script setup lang="ts">
/**
 * 资金流入流出面板：个股详情页使用。
 *
 * 数据来自新浪成交分布（`MoneyFlow.ssl_qsfx_lscjfb`）：每根日线自带
 * 超大单 / 大单 / 中单 / 小单四档的成交额与净额，换算口径见后端
 * `stock_detail._money_flow_row`（流入 =（成交额 + 净额）/ 2）。
 */
import { computed } from 'vue'
import { compact, fmt, money, pct, tone } from '@/utils/format'
import type { AshareMoneyFlowDay, AshareMoneyFlowLevel, AshareStockFundFlow } from '@/types'

const props = withDefaults(
  defineProps<{
    fundFlow: AshareStockFundFlow | null
    loading?: boolean
  }>(),
  { loading: false },
)

const today = computed<AshareMoneyFlowDay | null>(() => props.fundFlow?.today ?? null)
const windows = computed(() => props.fundFlow?.windows ?? [])
const history = computed(() => props.fundFlow?.history ?? [])

/** 多空占比：把「流入 / 流出」画成一根对比条。 */
function share(inflow: number, outflow: number) {
  const total = inflow + outflow
  if (!total) return { inflow: 0, outflow: 0 }
  return {
    inflow: Number(((inflow / total) * 100).toFixed(2)),
    outflow: Number(((outflow / total) * 100).toFixed(2)),
  }
}

const mainShare = computed(() => {
  const item = today.value
  if (!item) return { inflow: 0, outflow: 0 }
  return share(item.main_inflow, item.main_outflow)
})
</script>

<template>
  <el-card shadow="never" v-loading="loading">
    <template #header>
      <div class="card-head">
        <span class="section-title">资金流入流出</span>
        <span class="muted">
          新浪成交分布<template v-if="today"> · {{ today.date }}</template>
        </span>
      </div>
    </template>

    <template v-if="today">
      <div class="headline">
        <div class="headline-item">
          <div class="hl-label">今日净流入</div>
          <div class="hl-value" :class="tone(today.net_amount)">{{ money(today.net_amount) }}</div>
          <div class="hl-hint">净占比 {{ pct(today.net_ratio) }}</div>
        </div>
        <div class="headline-item">
          <div class="hl-label">主力净流入</div>
          <div class="hl-value" :class="tone(today.main_net)">{{ money(today.main_net) }}</div>
          <div class="hl-hint">{{ fundFlow?.main_note || '主力 = 超大单 + 大单' }}</div>
        </div>
        <div class="headline-item">
          <div class="hl-label">收盘 / 涨跌幅</div>
          <div class="hl-value" :class="tone(today.change_pct)">
            {{ fmt(today.close) }}
          </div>
          <div class="hl-hint" :class="tone(today.change_pct)">{{ pct(today.change_pct) }}</div>
        </div>
        <div class="headline-item">
          <div class="hl-label">主力流入 / 流出</div>
          <div class="hl-value small">
            <span class="up">{{ compact(today.main_inflow) }}</span>
            <span class="sep">/</span>
            <span class="down">{{ compact(today.main_outflow) }}</span>
          </div>
          <div class="hl-hint">
            <div class="bar">
              <span class="bar-in" :style="{ width: `${mainShare.inflow}%` }"></span>
              <span class="bar-out" :style="{ width: `${mainShare.outflow}%` }"></span>
            </div>
          </div>
        </div>
      </div>

      <div class="sub-title">今日各档资金</div>
      <el-table :data="today.levels" size="small" style="width: 100%" class="flow-table">
        <el-table-column label="单量" width="88" align="center">
          <template #default="{ row }">
            <el-tooltip :content="row.note" placement="top">
              <span>{{ row.label }}</span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="流入" align="right" min-width="96">
          <template #default="{ row }">
            <span class="up">{{ money(row.inflow) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="流出" align="right" min-width="96">
          <template #default="{ row }">
            <span class="down">{{ money(row.outflow) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="净额" align="right" min-width="100">
          <template #default="{ row }">
            <span :class="tone(row.net)">{{ money(row.net) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="多空对比" min-width="120">
          <template #default="{ row }">
            <div class="bar">
              <span class="bar-in" :style="{ width: `${share(row.inflow, row.outflow).inflow}%` }"></span>
              <span class="bar-out" :style="{ width: `${share(row.inflow, row.outflow).outflow}%` }"></span>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="sub-title">区间累计</div>
      <el-table :data="windows" size="small" style="width: 100%" class="flow-table">
        <el-table-column prop="label" label="区间" width="88" />
        <el-table-column label="区间收益" align="right" width="100">
          <template #default="{ row }">
            <span :class="tone(row.change_pct)">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="累计净流入" align="right" min-width="112">
          <template #default="{ row }">
            <span :class="tone(row.net_amount)">{{ money(row.net_amount) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="累计主力净额" align="right" min-width="118">
          <template #default="{ row }">
            <span :class="tone(row.main_net)">{{ money(row.main_net) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="统计区间" min-width="168">
          <template #default="{ row }">
            <span class="muted">{{ row.start }} ~ {{ row.end }}</span>
          </template>
        </el-table-column>
      </el-table>

      <div class="sub-title">逐日资金净额</div>
      <el-table :data="history" size="small" style="width: 100%" class="flow-table">
        <el-table-column prop="date" label="日期" min-width="104" fixed />
        <el-table-column label="收盘" align="right" min-width="88">
          <template #default="{ row }">{{ fmt(row.close) }}</template>
        </el-table-column>
        <el-table-column label="涨跌幅" align="right" min-width="92">
          <template #default="{ row }">
            <span class="pct-badge" :class="tone(row.change_pct)">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="净流入" align="right" min-width="108">
          <template #default="{ row }">
            <span :class="tone(row.net_amount)">{{ money(row.net_amount) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="净占比" align="right" min-width="88">
          <template #default="{ row }">
            <span :class="tone(row.net_ratio)">{{ pct(row.net_ratio) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="主力净额" align="right" min-width="108">
          <template #default="{ row }">
            <span :class="tone(row.main_net)">{{ money(row.main_net) }}</span>
          </template>
        </el-table-column>
      </el-table>

      <div class="foot">
        流入 / 流出由该档成交额与净额换算（流入 =（成交额 + 净额）/ 2）；数据源
        {{ fundFlow?.source || '新浪' }}，共 {{ fundFlow?.days || history.length }} 个交易日。
      </div>
    </template>

    <el-empty v-else-if="!loading" description="资金流入流出本次未获取到" :image-size="60" />
  </el-card>
</template>

<style scoped>
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.muted {
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.headline {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(184px, 1fr));
  gap: 12px;
  margin-bottom: 6px;
}

.headline-item {
  padding: 12px 14px;
  border-radius: var(--qp-radius);
  border: 1px solid var(--qp-border);
  background: var(--qp-panel);
  min-width: 0;
}

.hl-label {
  font-size: 12px;
  color: var(--qp-muted);
  margin-bottom: 6px;
}

.hl-value {
  font-size: 20px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.hl-value.small {
  font-size: 15px;
}

.sep {
  margin: 0 4px;
  color: var(--qp-muted-2);
}

.hl-hint {
  margin-top: 6px;
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
  font-variant-numeric: tabular-nums;
}

.sub-title {
  margin: 16px 0 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--qp-muted);
}

.flow-table {
  font-variant-numeric: tabular-nums;
}

.bar {
  display: flex;
  height: 8px;
  border-radius: 4px;
  overflow: hidden;
  background: var(--qp-panel-3);
}

.bar-in {
  background: var(--qp-up);
}

.bar-out {
  background: var(--qp-down);
}

.foot {
  margin-top: 10px;
  font-size: var(--qp-font-caption);
  line-height: 1.7;
  color: var(--qp-muted-2);
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}
</style>
