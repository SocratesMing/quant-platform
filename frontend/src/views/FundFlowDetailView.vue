<script setup lang="ts">
/**
 * 资金流详情页：行情中心「资金详情」卡片点击后进入。
 *
 * 最新主力资金明细（超大 / 大 / 中 / 小单）+ 近期历史序列。
 * 东财大盘资金接口在当前网络不可达时，自动展示同花顺行业资金汇总并提示口径。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ashareApi } from '@/api'
import DetailHeader from '@/components/DetailHeader.vue'
import MetricCard from '@/components/MetricCard.vue'
import { blockIssues, fmt, money, pct, tone } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type { AshareFundFlowDetail } from '@/types'

const data = ref<AshareFundFlowDetail | null>(null)
const loading = ref(false)
const loadError = ref('')
let releasePageRefresh: (() => void) | null = null

const latest = computed(() => data.value?.latest ?? {})
const history = computed(() => [...(data.value?.history ?? [])].reverse())
const issues = computed(() => blockIssues(data.value?.errors))

async function load() {
  loading.value = true
  try {
    data.value = await ashareApi.fundFlow(60)
    loadError.value = ''
  } catch (error) {
    loadError.value = (error as { message?: string }).message ?? '资金流详情加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  releasePageRefresh = registerPageRefresh(load)
  void load()
})
onUnmounted(() => releasePageRefresh?.())
</script>

<template>
  <div class="detail-page page-stack" v-loading="loading">
    <DetailHeader
      title="主力资金流"
      :subtitle="`${latest.date || '--'} · 单位：元`"
      :tag="latest.source || 'A 股资金'"
      back="/markets"
    >
      <el-button :loading="loading" @click="load">
        <el-icon><Refresh /></el-icon>刷新
      </el-button>
    </DetailHeader>

    <el-alert
      v-if="latest.note"
      type="info"
      :closable="false"
      show-icon
      :title="String(latest.note)"
    />
    <el-alert v-if="loadError && !data" type="error" :closable="false" show-icon :title="loadError">
      <el-button size="small" @click="load">重试</el-button>
    </el-alert>
    <el-alert
      v-if="issues.length"
      type="warning"
      :closable="false"
      show-icon
      title="资金流本次未取到数据"
    >
      <ul class="issue-list">
        <li v-for="[key, message] in issues" :key="key">{{ key }}：{{ message }}</li>
      </ul>
    </el-alert>

    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">主力资金明细</span>
          <span class="muted">数据源 {{ latest.source || '--' }}</span>
        </div>
      </template>
      <div class="metric-grid">
        <MetricCard label="主力净流入" :value="money(latest.main_net)" :tone="tone(latest.main_net)" />
        <MetricCard label="主力净占比" :value="pct(latest.main_pct)" :tone="tone(latest.main_pct)" />
        <MetricCard label="超大单净流入" :value="money(latest.super_net)" :tone="tone(latest.super_net)" :hint="pct(latest.super_pct)" />
        <MetricCard label="大单净流入" :value="money(latest.big_net)" :tone="tone(latest.big_net)" :hint="pct(latest.big_pct)" />
        <MetricCard label="中单净流入" :value="money(latest.medium_net)" :tone="tone(latest.medium_net)" :hint="pct(latest.medium_pct)" />
        <MetricCard label="小单净流入" :value="money(latest.small_net)" :tone="tone(latest.small_net)" :hint="pct(latest.small_pct)" />
        <MetricCard label="上证收盘" :value="fmt(latest.sh_close)" :tone="tone(latest.sh_pct)" :hint="pct(latest.sh_pct)" />
        <MetricCard label="深证收盘" :value="fmt(latest.sz_close)" :tone="tone(latest.sz_pct)" :hint="pct(latest.sz_pct)" />
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="card-head">
          <span class="section-title">历史资金流</span>
          <span class="muted">共 {{ history.length }} 个交易日</span>
        </div>
      </template>
      <el-table :data="history" size="small" style="width: 100%">
        <el-table-column prop="date" label="日期" min-width="110" />
        <el-table-column label="上证收盘" align="right">
          <template #default="{ row }">{{ fmt(row.sh_close) }}</template>
        </el-table-column>
        <el-table-column label="上证涨跌幅" align="right">
          <template #default="{ row }">
            <span :class="row.sh_pct >= 0 ? 'up' : 'down'">{{ pct(row.sh_pct) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="主力净流入" min-width="130" align="right">
          <template #default="{ row }">
            <span :class="row.main_net >= 0 ? 'up' : 'down'">{{ money(row.main_net) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="超大单" min-width="120" align="right">
          <template #default="{ row }">
            <span :class="row.super_net >= 0 ? 'up' : 'down'">{{ money(row.super_net) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="大单" min-width="120" align="right">
          <template #default="{ row }">
            <span :class="row.big_net >= 0 ? 'up' : 'down'">{{ money(row.big_net) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="中单" min-width="120" align="right">
          <template #default="{ row }">{{ money(row.medium_net) }}</template>
        </el-table-column>
        <el-table-column label="小单" min-width="120" align="right">
          <template #default="{ row }">{{ money(row.small_net) }}</template>
        </el-table-column>
      </el-table>
      <el-empty
        v-if="!history.length"
        description="历史资金流本次未获取到（东财大盘资金接口在当前网络不可达）"
        :image-size="60"
      />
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

.muted {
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

.up {
  color: var(--qp-up);
}

.down {
  color: var(--qp-down);
}
</style>
