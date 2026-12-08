<script setup lang="ts">
/**
 * 板块详情页：行情中心「板块详情」里的行业 / 概念板块点击后进入。
 *
 * 板块概况 + 成分股（按涨跌幅排序），成分股可直接下钻到个股详情页。
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ashareApi } from '@/api'
import DetailHeader from '@/components/DetailHeader.vue'
import MetricCard from '@/components/MetricCard.vue'
import { blockIssues, compact, dateTime, fmt, money, pct, tone } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type { AshareSectorDetail } from '@/types'

const route = useRoute()
const router = useRouter()
const code = computed(() => String(route.query.code ?? ''))
const name = computed(() => String(route.query.name ?? ''))
const data = ref<AshareSectorDetail | null>(null)
const loading = ref(false)
const loadError = ref('')
const keyword = ref('')
let requestId = 0
let releasePageRefresh: (() => void) | null = null

const members = computed(() => data.value?.members ?? [])
const filtered = computed(() => {
  const text = keyword.value.trim().toUpperCase()
  if (!text) return members.value
  return members.value.filter(
    (item) => item.symbol.toUpperCase().includes(text) || item.name.toUpperCase().includes(text),
  )
})
const issues = computed(() => blockIssues(data.value?.errors))
/** 成分股为空时把后端说明（哪个来源失败了、为什么）显式打出来，别只留一句「未获取到」。 */
const memberHint = computed(() => {
  const errors = data.value?.errors ?? {}
  if (errors.members) return errors.members
  if (errors.board) return '板块未定位到，无法获取成分股（原因见上方提示）'
  if (errors.offline) return '后端不可达，已切换本地演示数据；成分股需连上后端后才能取到'
  return '板块成分股本次未获取到，可点右上角刷新重试'
})

async function load() {
  const currentRequest = ++requestId
  loading.value = true
  try {
    const payload = await ashareApi.sectorDetail({
      code: code.value,
      name: name.value,
      limit: 300,
    })
    if (currentRequest === requestId) {
      data.value = payload
      loadError.value = ''
    }
  } catch (error) {
    if (currentRequest === requestId) {
      loadError.value = (error as { message?: string }).message ?? '板块详情加载失败'
    }
  } finally {
    if (currentRequest === requestId) loading.value = false
  }
}

function openStock(symbol: string, stockName: string) {
  if (!symbol) return
  void router.push({ path: `/detail/stock/${symbol}`, query: { market: 'a_share', name: stockName } })
}

watch([code, name], () => void load())
onMounted(() => {
  releasePageRefresh = registerPageRefresh(load)
  void load()
})
onUnmounted(() => {
  releasePageRefresh?.()
  requestId += 1
})
</script>

<template>
  <div class="detail-page page-stack" v-loading="loading">
    <DetailHeader
      :title="data?.name || name || code"
      :subtitle="data?.code || code"
      :tag="data?.indicator ? `${data.indicator}板块` : '板块详情'"
      back="/markets"
    >
      <span class="as-of">数据时间 {{ dateTime(data?.as_of) || '--' }}</span>
      <el-button :loading="loading" @click="load">
        <el-icon><Refresh /></el-icon>刷新
      </el-button>
    </DetailHeader>

    <el-alert
      v-if="issues.length"
      type="warning"
      :closable="false"
      show-icon
      title="以下数据本次未获取到，其余区块仍正常展示"
    >
      <ul class="issue-list">
        <li v-for="[key, message] in issues" :key="key">{{ key }}：{{ message }}</li>
      </ul>
    </el-alert>

    <el-alert v-if="loadError && !data" type="error" :closable="false" show-icon :title="loadError">
      <el-button size="small" @click="load">重试</el-button>
    </el-alert>

    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">板块概况</span>
          <span class="muted">数据源 {{ data?.source ?? '--' }}</span>
        </div>
      </template>
      <div class="metric-grid">
        <MetricCard label="板块涨跌幅" :value="pct(data?.change_pct)" :tone="tone(data?.change_pct)" />
        <MetricCard label="成分股家数" :value="data?.total_count ?? 0" unit="家" />
        <MetricCard label="上涨 / 下跌" :value="`${data?.up_count ?? 0} / ${data?.down_count ?? 0}`" />
        <MetricCard label="成交额" :value="money(data?.amount)" />
        <MetricCard
          label="领涨股"
          :value="data?.leader || '--'"
          tone="up"
          :hint="data?.leader_pct ? pct(data.leader_pct) : '板块内涨幅第一'"
        />
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">成分股</span>
          <el-input
            v-model="keyword"
            placeholder="输入代码或名称筛选"
            clearable
            style="width: 220px"
            size="small"
          />
        </div>
      </template>
      <el-table
        :data="filtered"
        size="small"
        style="width: 100%"
        @row-click="(row: any) => openStock(row.symbol, row.name)"
      >
        <el-table-column type="index" label="#" width="52" align="center" />
        <el-table-column prop="symbol" label="代码" min-width="88" />
        <el-table-column prop="name" label="名称" min-width="116" show-overflow-tooltip />
        <el-table-column label="最新价" min-width="92" align="right">
          <template #default="{ row }">{{ fmt(row.price) }}</template>
        </el-table-column>
        <el-table-column label="涨跌额" min-width="92" align="right">
          <template #default="{ row }">
            <span :class="row.change >= 0 ? 'up' : 'down'">{{ fmt(row.change) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="涨跌幅" min-width="98" align="right">
          <template #default="{ row }">
            <span class="pct-badge" :class="row.change_pct >= 0 ? 'up' : 'down'">{{ pct(row.change_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="成交额" min-width="108" align="right">
          <template #default="{ row }">{{ money(row.amount) }}</template>
        </el-table-column>
        <el-table-column label="换手率" min-width="92" align="right">
          <template #default="{ row }">{{ fmt(row.turnover_rate) }}%</template>
        </el-table-column>
        <el-table-column label="总市值" min-width="108" align="right">
          <template #default="{ row }">{{ compact(row.market_cap) }}</template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!filtered.length" :description="memberHint" :image-size="60" />
    </el-card>
  </div>
</template>

<style scoped>
.detail-page {
  display: flex;
  flex-direction: column;
  gap: var(--qp-gap-section);
}

.section-title {
  font-size: 14px;
  font-weight: 600;
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.muted,
.as-of {
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
}

.issue-list {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.7;
}

:deep(.el-table__row) {
  cursor: pointer;
}

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}
</style>
