<script setup lang="ts">
/**
 * 财务信息面板：个股详情页使用。
 *
 * 数据来自同花顺按报告期的财务摘要（`stock_financial_abstract_ths`），
 * 后端已把「1.47亿」「46.84%」这类文本解析成数值，缺失项为 null（显示 --）。
 */
import { computed } from 'vue'
import MetricCard from '@/components/MetricCard.vue'
import { fmt, money, pct, tone } from '@/utils/format'
import type { AshareFinancial, AshareFinancialPeriod } from '@/types'

const props = withDefaults(
  defineProps<{
    financial: AshareFinancial | null
    loading?: boolean
  }>(),
  { loading: false },
)

const latest = computed<AshareFinancialPeriod | null>(() => props.financial?.latest ?? null)
const periods = computed(() => props.financial?.periods ?? [])

/** 表头是「最近一期 vs 去年同期」，这里把同比的涨跌色统一成行情口径。 */
function yoyTone(value: number | null | undefined) {
  return tone(value ?? 0)
}
</script>

<template>
  <el-card shadow="never" v-loading="loading">
    <template #header>
      <div class="card-head">
        <span class="section-title">财务信息</span>
        <span class="muted">
          同花顺 · 按报告期<template v-if="financial?.total_periods">
            （共 {{ financial.total_periods }} 期，展示最近 {{ periods.length }} 期）</template
          >
        </span>
      </div>
    </template>

    <template v-if="latest">
      <div class="latest-head">
        <span class="latest-period">{{ latest.period }}</span>
        <el-tag v-if="latest.report" size="small" effect="plain">{{ latest.report }}</el-tag>
        <span class="muted">最新报告期</span>
      </div>

      <div class="metric-grid">
        <MetricCard
          label="营业总收入"
          :value="money(latest.revenue)"
          :hint="`同比 ${pct(latest.revenue_yoy)}`"
        />
        <MetricCard
          label="净利润"
          :value="money(latest.net_profit)"
          :tone="yoyTone(latest.net_profit_yoy)"
          :hint="`同比 ${pct(latest.net_profit_yoy)}`"
        />
        <MetricCard label="净资产收益率" :value="fmt(latest.roe)" unit="%" hint="ROE" />
        <MetricCard label="销售毛利率" :value="fmt(latest.gross_margin)" unit="%" />
        <MetricCard label="销售净利率" :value="fmt(latest.net_margin)" unit="%" />
        <MetricCard label="资产负债率" :value="fmt(latest.debt_ratio)" unit="%" />
        <MetricCard label="基本每股收益" :value="fmt(latest.eps, 4)" unit="元" />
        <MetricCard label="每股净资产" :value="fmt(latest.bvps, 4)" unit="元" />
        <MetricCard label="每股经营现金流" :value="fmt(latest.ocf_per_share, 4)" unit="元" />
      </div>

      <el-table :data="periods" size="small" style="width: 100%" class="fin-table">
        <el-table-column prop="period" label="报告期" min-width="100" fixed />
        <el-table-column label="类型" min-width="68">
          <template #default="{ row }">
            <span class="muted">{{ row.report || '--' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="营业总收入" align="right" min-width="100">
          <template #default="{ row }">{{ money(row.revenue) }}</template>
        </el-table-column>
        <el-table-column label="营收同比" align="right" min-width="88">
          <template #default="{ row }">
            <span :class="yoyTone(row.revenue_yoy)">{{ pct(row.revenue_yoy) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="净利润" align="right" min-width="100">
          <template #default="{ row }">{{ money(row.net_profit) }}</template>
        </el-table-column>
        <el-table-column label="净利同比" align="right" min-width="88">
          <template #default="{ row }">
            <span :class="yoyTone(row.net_profit_yoy)">{{ pct(row.net_profit_yoy) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="ROE" align="right" min-width="76">
          <template #default="{ row }">{{ fmt(row.roe) }}</template>
        </el-table-column>
        <el-table-column label="毛利率" align="right" min-width="78">
          <template #default="{ row }">{{ fmt(row.gross_margin) }}</template>
        </el-table-column>
        <el-table-column label="负债率" align="right" min-width="78">
          <template #default="{ row }">{{ fmt(row.debt_ratio) }}</template>
        </el-table-column>
        <el-table-column label="每股收益" align="right" min-width="86">
          <template #default="{ row }">{{ fmt(row.eps, 4) }}</template>
        </el-table-column>
        <el-table-column label="每股净资产" align="right" min-width="94">
          <template #default="{ row }">{{ fmt(row.bvps, 4) }}</template>
        </el-table-column>
        <el-table-column label="每股现金流" align="right" min-width="94">
          <template #default="{ row }">{{ fmt(row.ocf_per_share, 4) }}</template>
        </el-table-column>
      </el-table>
      <div class="foot">
        金额为报告期累计值（单位：元），比率类为同花顺原始口径；「--」表示该期无数据。
      </div>
    </template>

    <el-empty v-else-if="!loading" description="财务信息本次未获取到" :image-size="60" />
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

.latest-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.latest-period {
  font-size: 14px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(158px, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.fin-table {
  font-variant-numeric: tabular-nums;
}

.foot {
  margin-top: 8px;
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}
</style>
