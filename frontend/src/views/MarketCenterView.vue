<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AshareOverviewPanel from '@/components/AshareOverviewPanel.vue'
import MarketSentimentPanel from '@/components/MarketSentimentPanel.vue'
import MarketTabs from '@/components/MarketTabs.vue'
import PageSection from '@/components/PageSection.vue'
import SymbolSearch from '@/components/SymbolSearch.vue'
import { useMarketStore } from '@/stores/market'
import type { MarketKey, SymbolInfo } from '@/types'

const route = useRoute()
const router = useRouter()
const store = useMarketStore()
const refreshKey = ref(0)

const marketMeta = computed(() => {
  if (!store.activeMarketInfo) return ''
  return `${store.activeMarketInfo.trading_hours} · ${store.symbols.length.toLocaleString()} 个可搜索标的`
})

async function onMarketChange(market: MarketKey) {
  await store.selectMarket(market)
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

onMounted(async () => {
  await store.loadMarkets()
  const queryMarket = route.query.market as MarketKey | undefined
  if (queryMarket && store.markets.some((item) => item.key === queryMarket)) {
    store.activeMarket = queryMarket
    const info = store.markets.find((item) => item.key === queryMarket)
    store.symbol = info?.default_symbols[0] ?? store.symbol
  }
  const querySymbol = route.query.symbol as string | undefined
  if (querySymbol) store.symbol = querySymbol
  await store.loadSymbols()
})
</script>

<template>
  <div class="market-center page-stack">
    <section class="market-toolbar">
      <div class="market-selector">
        <MarketTabs
          :markets="store.markets"
          :model-value="store.activeMarket"
          @update:model-value="onMarketChange"
        />
        <div class="market-meta">
          <span>{{ marketMeta }}</span>
          <span v-if="store.activeMarketInfo?.description">{{ store.activeMarketInfo.description }}</span>
        </div>
      </div>

      <div class="market-tools">
        <SymbolSearch
          :market="store.activeMarket"
          :symbols="store.symbols"
          :model-value="store.symbol"
          placeholder="搜索代码、名称或行业"
          width="100%"
          @update:model-value="(value: string) => (store.symbol = value)"
          @select="openSymbol"
        />
        <el-button :loading="store.loading" @click="refreshKey += 1">
          <el-icon><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </section>

    <PageSection
      :title="`${store.activeMarketInfo?.name ?? '市场'}情绪与资金`"
      description="涨跌广度、成交活跃度与领涨领跌榜"
    >
      <MarketSentimentPanel
        :key="`sentiment-${store.activeMarket}-${refreshKey}`"
        :market="store.activeMarket"
        :ranking-limit="10"
      />
    </PageSection>

    <PageSection
      v-if="store.activeMarket === 'a_share'"
      title="A 股结构"
      description="指数、板块、涨停与资金流的当前结构"
    >
      <AshareOverviewPanel :key="`ashare-${refreshKey}`" />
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
