<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { marketApi } from '@/api'
import { dateTime } from '@/utils/format'
import type {
  FuturesCatalog,
  FuturesCatalogProduct,
  FuturesExchangeCatalog,
  SymbolInfo,
} from '@/types'

const props = withDefaults(
  defineProps<{
    refreshSignal?: number
  }>(),
  { refreshSignal: 0 },
)

const emit = defineEmits<{
  select: [SymbolInfo]
}>()

const catalog = ref<FuturesCatalog | null>(null)
const selectedExchange = ref('')
const keyword = ref('')
const loading = ref(false)
const loadError = ref('')
let requestId = 0

const exchanges = computed(() => catalog.value?.exchanges ?? [])

const activeExchange = computed<FuturesExchangeCatalog | null>(() => {
  return (
    exchanges.value.find((item) => item.exchange === selectedExchange.value) ??
    exchanges.value[0] ??
    null
  )
})

const visibleCategories = computed(() => {
  const categories = activeExchange.value?.categories ?? []
  const text = keyword.value.trim().toUpperCase()
  if (!text) return categories
  return categories
    .map((category) => ({
      ...category,
      products: category.products.filter((product) =>
        [
          category.category,
          product.product_code,
          product.product_name,
          ...product.contracts.map((contract) => `${contract.symbol} ${contract.name}`),
        ]
          .join(' ')
          .toUpperCase()
          .includes(text),
      ),
    }))
    .filter((category) => category.products.length > 0)
})

const visibleProductCount = computed(() =>
  visibleCategories.value.reduce((sum, category) => sum + category.products.length, 0),
)

async function load(): Promise<void> {
  const currentRequest = ++requestId
  loading.value = true
  loadError.value = ''
  try {
    const payload = await marketApi.futuresCatalog()
    if (currentRequest !== requestId) return
    catalog.value = payload
    if (!payload.exchanges.some((item) => item.exchange === selectedExchange.value)) {
      selectedExchange.value = payload.exchanges[0]?.exchange ?? ''
    }
  } catch (error) {
    if (currentRequest !== requestId) return
    loadError.value = (error as { message?: string }).message ?? '期货品种目录加载失败'
  } finally {
    if (currentRequest === requestId) loading.value = false
  }
}

function selectExchange(exchange: string): void {
  selectedExchange.value = exchange
  keyword.value = ''
}

function openProduct(product: FuturesCatalogProduct): void {
  const contract = product.contracts[0]
  if (contract) emit('select', contract)
}

watch(
  () => props.refreshSignal,
  () => void load(),
)

onMounted(load)
</script>

<template>
  <div class="futures-catalog" v-loading="loading" element-loading-text="正在整理交易所与品种…">
    <div v-if="catalog && exchanges.length" class="exchange-index" role="tablist" aria-label="期货交易所">
      <button
        v-for="group in exchanges"
        :key="group.exchange"
        type="button"
        class="exchange-tab"
        :class="{ active: group.exchange === activeExchange?.exchange }"
        :aria-pressed="group.exchange === activeExchange?.exchange"
        @click="selectExchange(group.exchange)"
      >
        <span class="exchange-name">{{ group.exchange_name }}</span>
        <span class="exchange-code">{{ group.exchange }}</span>
        <span class="exchange-count">{{ group.product_count }} 品种</span>
      </button>
    </div>

    <el-alert
      v-if="loadError && !catalog"
      type="error"
      :closable="false"
      show-icon
      :title="loadError"
    >
      <el-button size="small" @click="load">重试</el-button>
    </el-alert>

    <template v-if="activeExchange">
      <div class="catalog-toolbar">
        <div class="catalog-context">
          <strong>{{ activeExchange.exchange_name }}</strong>
          <span>{{ activeExchange.exchange }}</span>
          <span>{{ activeExchange.contract_count }} 个主连合约</span>
          <span v-if="keyword">筛选到 {{ visibleProductCount }} 个品种</span>
        </div>
        <div class="catalog-actions">
          <span v-if="catalog?.generated_at" class="catalog-time">
            更新 {{ dateTime(catalog.generated_at) }}
          </span>
          <el-input
            v-model="keyword"
            clearable
            placeholder="筛选品种或合约"
            style="width: 190px"
          />
        </div>
      </div>

      <div v-if="visibleCategories.length" class="category-list">
        <section
          v-for="category in visibleCategories"
          :key="category.category"
          class="category-row"
        >
          <header class="category-label">
            <span>{{ category.category }}</span>
            <small>{{ category.products.length }}</small>
          </header>
          <div class="product-grid">
            <button
              v-for="product in category.products"
              :key="product.product_code"
              type="button"
              class="product-cell"
              :aria-label="`${product.product_name} ${product.product_code}`"
              @click="openProduct(product)"
            >
              <span class="product-code">{{ product.product_code }}</span>
              <span class="product-name">{{ product.product_name }}</span>
              <span class="product-contract">
                {{ product.contracts[0]?.symbol ?? '--' }}
                <span v-if="product.contracts.length > 1">+{{ product.contracts.length - 1 }}</span>
              </span>
            </button>
          </div>
        </section>
      </div>

      <el-empty
        v-else-if="!loading"
        description="没有匹配的期货品种"
        :image-size="54"
      />
    </template>

    <el-empty
      v-else-if="!loading && !loadError"
      description="期货品种目录为空"
      :image-size="54"
    />
  </div>
</template>

<style scoped>
.futures-catalog {
  display: flex;
  min-height: 180px;
  flex-direction: column;
  gap: 14px;
}

.exchange-index {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  border-top: 1px solid var(--qp-border);
  border-bottom: 1px solid var(--qp-border);
}

.exchange-tab {
  position: relative;
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 2px 8px;
  padding: 11px 12px 10px;
  border: 0;
  border-right: 1px solid var(--qp-border);
  background: transparent;
  color: var(--qp-text-2);
  cursor: pointer;
  text-align: left;
  transition:
    background var(--qp-duration-fast) var(--qp-ease-out),
    color var(--qp-duration-fast) var(--qp-ease-out);
}

.exchange-tab:last-child {
  border-right: 0;
}

.exchange-tab::after {
  position: absolute;
  right: 12px;
  bottom: -1px;
  left: 12px;
  height: 2px;
  background: transparent;
  content: '';
}

.exchange-tab:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.exchange-tab:focus-visible {
  outline: 2px solid var(--qp-focus);
  outline-offset: -2px;
}

.exchange-tab.active {
  background: var(--qp-accent-bg);
  color: var(--qp-text);
}

.exchange-tab.active::after {
  background: var(--qp-accent-strong);
}

.exchange-name {
  overflow: hidden;
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.exchange-code,
.exchange-count {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-micro);
}

.exchange-code {
  font-family: var(--qp-font-mono);
}

.exchange-count {
  grid-column: 1 / -1;
}

.catalog-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.catalog-context,
.catalog-actions {
  display: flex;
  align-items: baseline;
  gap: 9px;
}

.catalog-context strong {
  color: var(--qp-text);
  font-size: 15px;
}

.catalog-context span,
.catalog-time {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
}

.catalog-context span:first-of-type {
  color: var(--qp-accent-text);
  font-family: var(--qp-font-mono);
}

.category-list {
  display: flex;
  flex-direction: column;
  gap: 1px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  background: var(--qp-border);
}

.category-row {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr);
  gap: 1px;
  background: var(--qp-border);
}

.category-label {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 13px 12px;
  background: var(--qp-panel-3);
  color: var(--qp-text-2);
  font-size: 13px;
  font-weight: 650;
}

.category-label small {
  color: var(--qp-muted-2);
  font-family: var(--qp-font-mono);
  font-size: var(--qp-font-micro);
  font-weight: 500;
}

.product-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(174px, 1fr));
  gap: 1px;
  background: var(--qp-border);
}

.product-cell {
  display: grid;
  grid-template-columns: 42px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  min-height: 48px;
  padding: 8px 10px;
  border: 0;
  background: var(--qp-panel);
  color: var(--qp-text-2);
  cursor: pointer;
  text-align: left;
  transition:
    background var(--qp-duration-fast) var(--qp-ease-out),
    color var(--qp-duration-fast) var(--qp-ease-out);
}

.product-cell:hover {
  background: var(--qp-accent-bg);
  color: var(--qp-text);
}

.product-cell:focus-visible {
  outline: 2px solid var(--qp-focus);
  outline-offset: -2px;
}

.product-code {
  color: var(--qp-accent-text);
  font-family: var(--qp-font-mono);
  font-size: var(--qp-font-micro);
  font-weight: 700;
}

.product-name {
  overflow: hidden;
  color: var(--qp-text);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.product-contract {
  color: var(--qp-muted-2);
  font-family: var(--qp-font-mono);
  font-size: 10px;
}

@media (max-width: 760px) {
  .exchange-index {
    display: flex;
    overflow-x: auto;
  }

  .exchange-tab {
    min-width: 132px;
    border-bottom: 1px solid var(--qp-border);
  }

  .catalog-toolbar {
    align-items: flex-start;
    flex-direction: column;
  }

  .catalog-actions {
    width: 100%;
    align-items: center;
    justify-content: space-between;
  }

  .category-row {
    grid-template-columns: 1fr;
  }

  .category-label {
    padding: 8px 10px;
  }
}
</style>
