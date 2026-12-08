<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AshareOverviewPanel from '@/components/AshareOverviewPanel.vue'
import BondYieldPanel from '@/components/BondYieldPanel.vue'
import CoreIndexPanel from '@/components/CoreIndexPanel.vue'
import FuturesCatalogPanel from '@/components/FuturesCatalogPanel.vue'
import MarketSentimentPanel from '@/components/MarketSentimentPanel.vue'
import MarketTabs from '@/components/MarketTabs.vue'
import PageSection from '@/components/PageSection.vue'
import SymbolSearch from '@/components/SymbolSearch.vue'
import { useMarketStore } from '@/stores/market'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type { MarketKey, SymbolInfo } from '@/types'

type MarketTabKey = MarketKey | 'bonds'

const route = useRoute()
const router = useRouter()
const store = useMarketStore()
/** 工具栏「刷新」按钮只递增这个信号，各面板就地刷新，不再整块重建。 */
const refreshSignal = ref(0)
let releasePageRefresh: (() => void) | null = null
const bondMode = computed(() => route.query.market === 'bonds')
const activeTab = computed<MarketTabKey>(() => (bondMode.value ? 'bonds' : store.activeMarket))
const marketTabs = computed(() => [
  ...store.markets,
  { key: 'bonds', name: '债券', currency: 'CNY/USD' },
])

const marketMeta = computed(() => {
  if (bondMode.value) return '中国 / 美国国债 · 1Y–30Y 关键期限收益率曲线'
  if (!store.activeMarketInfo) return ''
  return `${store.activeMarketInfo.trading_hours} · ${store.symbols.length.toLocaleString()} 个可搜索标的`
})

async function onMarketChange(tab: string) {
  if (tab === 'bonds') {
    await router.replace({
      path: '/markets',
      query: { market: 'bonds' },
    })
    return
  }
  const market = tab as MarketKey
  await store.selectMarket(market)
  if (!store.symbols.length) await store.loadSymbols()
  void router.replace({
    path: '/markets',
    query: { ...route.query, market },
  })
}

function openSymbol(item: SymbolInfo) {
  store.symbol = item.symbol
  void router.push({
    path: `/detail/stock/${item.symbol}`,
    query: { market: item.market || store.activeMarket, name: item.name },
  })
}

async function refreshPageData() {
  if (!bondMode.value) await store.loadSymbols()
  refreshSignal.value += 1
}

onMounted(async () => {
  await store.loadMarkets()
  const queryMarket = route.query.market as string | undefined
  if (
    queryMarket &&
    queryMarket !== 'bonds' &&
    store.markets.some((item) => item.key === queryMarket)
  ) {
    const market = queryMarket as MarketKey
    store.activeMarket = market
    const info = store.markets.find((item) => item.key === market)
    store.symbol = info?.default_symbols[0] ?? store.symbol
  }
  if (bondMode.value) return
  const querySymbol = route.query.symbol as string | undefined
  if (querySymbol) store.symbol = querySymbol
  await store.loadSymbols()
  releasePageRefresh = registerPageRefresh(refreshPageData)
})

onUnmounted(() => releasePageRefresh?.())
</script>

<template>
  <div class="market-center page-stack">
    <section class="market-toolbar">
      <div class="market-selector">
        <MarketTabs
          :markets="marketTabs"
          :model-value="activeTab"
          @update:model-value="onMarketChange"
        />
        <div class="market-meta">
          <span>{{ marketMeta }}</span>
          <span v-if="!bondMode && store.activeMarketInfo?.description">
            {{ store.activeMarketInfo.description }}
          </span>
        </div>
      </div>

      <div class="market-tools">
        <SymbolSearch
          v-if="!bondMode"
          :market="store.activeMarket"
          :symbols="store.symbols"
          :model-value="store.symbol"
          placeholder="搜索代码、名称或行业"
          width="100%"
          @update:model-value="(value: string) => (store.symbol = value)"
          @select="openSymbol"
        />
        <span v-else class="bond-tool-note">中美国债 · 1Y—30Y</span>
        <el-button :loading="store.loading" @click="refreshPageData">
          <el-icon><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </section>

    <PageSection
      v-if="bondMode"
      title="国债收益率曲线"
      description="中国与美国国债关键期限收益率、日变动与中美利差"
    >
      <BondYieldPanel :refresh-signal="refreshSignal" />
    </PageSection>

    <PageSection
      v-if="!bondMode && store.activeMarket === 'a_share'"
      title="核心指数"
      description="上证、深证、创业板与沪深300等核心指数"
    >
      <CoreIndexPanel :refresh-signal="refreshSignal" />
    </PageSection>

    <PageSection
      v-if="!bondMode && store.activeMarket === 'futures'"
      title="期货品种导航"
      description="按交易所、分类和品种查看国内期货主连合约"
    >
      <FuturesCatalogPanel
        :refresh-signal="refreshSignal"
        @select="openSymbol"
      />
    </PageSection>

    <PageSection
      v-if="!bondMode"
      :title="`${store.activeMarketInfo?.name ?? '市场'}情绪与资金`"
      description="涨跌广度、成交活跃度与领涨领跌榜"
    >
      <MarketSentimentPanel
        :market="store.activeMarket"
        :ranking-limit="10"
        :refresh-signal="refreshSignal"
      />
    </PageSection>

    <PageSection
      v-if="!bondMode && store.activeMarket === 'a_share'"
      title="A 股结构"
      description="板块、涨停与资金流的当前结构"
    >
      <AshareOverviewPanel :refresh-signal="refreshSignal" />
    </PageSection>
  </div>
</template>

<style scoped>
.market-toolbar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(310px, 430px);
  gap: 1px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-border);
}

.market-selector,
.market-tools {
  min-width: 0;
  background: var(--qp-panel);
}

.market-selector :deep(.market-tabs) {
  border: 0;
  border-bottom: 1px solid var(--qp-border);
  border-radius: 0;
}

.market-meta {
  display: flex;
  min-height: 30px;
  align-items: center;
  gap: 12px;
  padding: 5px 10px;
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.market-meta span:last-child {
  overflow: hidden;
  color: var(--qp-muted-2);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.market-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px;
}

.market-tools :deep(.symbol-search) {
  min-width: 0;
  flex: 1;
}

.bond-tool-note {
  min-width: 0;
  flex: 1;
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
  text-align: right;
}

@media (max-width: 900px) {
  .market-toolbar {
    grid-template-columns: 1fr;
  }

  .market-tools {
    border-top: 1px solid var(--qp-border);
  }
}

@media (max-width: 560px) {
  .market-tools {
    align-items: stretch;
    flex-direction: column;
  }

  .market-meta {
    align-items: flex-start;
    flex-direction: column;
    gap: 2px;
  }
}
</style>
