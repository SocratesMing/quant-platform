<script setup lang="ts">
/**
 * 指数成分股面板：指数详情页使用（科创50 等中证口径指数）。
 *
 * 权重取自中证指数官方口径（`index_stock_cons_weight_csindex`），
 * 近 5 日 / 近 10 日涨跌幅由新浪轻量日线（11 根，不复权）在后端算好。
 */
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { compact, fmt, pct, tone } from '@/utils/format'
import type { AshareIndexConstituent, AshareIndexConstituents } from '@/types'

const props = withDefaults(
  defineProps<{
    data: AshareIndexConstituents | null
    loading?: boolean
  }>(),
  { loading: false },
)

const router = useRouter()
const members = computed(() => props.data?.members ?? [])

/** null 排在最后：升序 / 降序都不该让「无数据」抢到榜首。 */
function byNumber(pick: (row: AshareIndexConstituent) => number | null) {
  return (a: AshareIndexConstituent, b: AshareIndexConstituent) => {
    const left = pick(a)
    const right = pick(b)
    if (left === null && right === null) return 0
    if (left === null) return 1
    if (right === null) return -1
    return left - right
  }
}

const maxWeight = computed(() => {
  const values = members.value.map((item) => item.weight ?? 0)
  return values.length ? Math.max(...values) : 0
})

/** 权重条：相对榜首权重做归一，最小的成分股也留一点可见宽度。 */
function weightShare(row: AshareIndexConstituent) {
  const value = row.weight ?? 0
  if (value <= 0 || maxWeight.value <= 0) return 0
  return Math.max(2, (value / maxWeight.value) * 100)
}

function openStock(row: AshareIndexConstituent) {
  void router.push({
    path: `/detail/stock/${row.symbol}`,
    query: { market: 'a_share', name: row.name },
  })
}
</script>

<template>
  <el-card shadow="never" v-loading="loading">
    <template #header>
      <div class="card-head">
        <div class="title-group">
          <span class="section-title">成分股与权重</span>
          <span v-if="data?.name" class="muted">{{ data.name }} · {{ data.code }}</span>
        </div>
        <div class="head-actions">
          <el-tag v-if="data?.has_weight" size="small" type="success" effect="plain">
            权重合计 {{ fmt(data?.weight_sum) }}%
          </el-tag>
          <el-tag v-else size="small" type="warning" effect="plain">本次未取到官方权重</el-tag>
          <span v-if="data?.trade_date" class="muted">权重基准日 {{ data.trade_date }}</span>
        </div>
      </div>
    </template>

    <template v-if="members.length">
      <div class="summary">
        <span class="sum-item">成分股 <b>{{ data?.total }}</b> 只</span>
        <span class="sum-item up">上涨 <b>{{ data?.up_count }}</b></span>
        <span class="sum-item down">下跌 <b>{{ data?.down_count }}</b></span>
        <span class="sum-item muted">平盘 {{ data?.flat_count }}</span>
        <span class="sum-item muted">数据源 {{ data?.source }}</span>
      </div>

      <el-table
        :data="members"
        size="small"
        style="width: 100%"
        class="cons-table"
        @row-click="openStock"
      >
        <el-table-column prop="rank" label="#" width="48" align="center" fixed />
        <el-table-column prop="symbol" label="代码" width="84" fixed />
        <el-table-column prop="name" label="名称" min-width="108" fixed show-overflow-tooltip />
        <el-table-column
          label="权重"
          align="right"
          min-width="136"
          sortable
          :sort-method="byNumber((row) => row.weight)"
        >
          <template #default="{ row }">
            <div class="weight-cell">
              <span class="weight-value">{{ row.weight === null ? '--' : `${fmt(row.weight)}%` }}</span>
              <span v-if="row.weight !== null" class="weight-bar">
                <i :style="{ width: `${weightShare(row)}%` }"></i>
              </span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="最新价" align="right" min-width="88">
          <template #default="{ row }">{{ fmt(row.price) }}</template>
        </el-table-column>
        <el-table-column
          label="今日涨跌幅"
          align="right"
          min-width="104"
          sortable
          :sort-method="byNumber((row) => row.change_pct)"
        >
          <template #default="{ row }">
            <span class="pct-badge" :class="tone(row.change_pct)">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column
          label="近 5 日"
          align="right"
          min-width="94"
          sortable
          :sort-method="byNumber((row) => row.change_pct_5d)"
        >
          <template #default="{ row }">
            <span :class="tone(row.change_pct_5d)">{{ pct(row.change_pct_5d) }}</span>
          </template>
        </el-table-column>
        <el-table-column
          label="近 10 日"
          align="right"
          min-width="94"
          sortable
          :sort-method="byNumber((row) => row.change_pct_10d)"
        >
          <template #default="{ row }">
            <span :class="tone(row.change_pct_10d)">{{ pct(row.change_pct_10d) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="成交额" align="right" min-width="96">
          <template #default="{ row }">{{ compact(row.amount) }}</template>
        </el-table-column>
      </el-table>

      <div class="foot">
        点击任意一行可下钻到个股详情；区间涨跌幅为不复权口径（11 根日线），
        停牌或上市不足 11 个交易日的成分股显示「--」。
        <template v-if="data && data.total > data.change_cap">
          成分股共 {{ data.total }} 只，仅权重靠前的 {{ data.change_cap }} 只补算了区间涨跌幅。
        </template>
      </div>
    </template>

    <el-empty v-else-if="!loading" description="该指数本次未获取到成分股" :image-size="60" />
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

.title-group {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.muted {
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.summary {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-bottom: 10px;
  font-size: 12px;
  color: var(--qp-text-2);
}

.sum-item b {
  font-variant-numeric: tabular-nums;
}

.cons-table {
  font-variant-numeric: tabular-nums;
}

.cons-table :deep(.el-table__row) {
  cursor: pointer;
}

.weight-cell {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

.weight-value {
  min-width: 46px;
  text-align: right;
}

.weight-bar {
  flex: 1;
  max-width: 62px;
  height: 6px;
  border-radius: 3px;
  background: var(--qp-panel-3);
  overflow: hidden;
}

.weight-bar i {
  display: block;
  height: 100%;
  background: var(--qp-accent);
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
