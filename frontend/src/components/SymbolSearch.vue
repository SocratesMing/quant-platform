<script setup lang="ts">
/**
 * 标的选择 / 搜索框（全站通用）。
 *
 * - 输入任意片段（代码前缀、名称、行业）都会去后端本地标的字典里检索，
 *   例如输入「600」会列出全部 600 开头的股票；
 * - 用 `el-select-v2` 的虚拟滚动承载最多 1000 条候选，下拉不会因为条目多而卡顿；
 * - 支持跨市场检索（不传 market）与多选（multiple，modelValue 用逗号分隔）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { marketApi } from '@/api'
import type { MarketKey, SymbolInfo } from '@/types'

interface OptionItem {
  /** el-select-v2 用 label 渲染选中态，必须给值 */
  label: string
  value: string
  symbol: string
  name: string
  market: MarketKey
  exchange: string
  industry: string
}

const props = withDefaults(
  defineProps<{
    modelValue: string
    /** 限定市场；为 null 时跨市场检索 */
    market?: MarketKey | null
    /** 首屏候选（通常来自 store 已加载的品种列表） */
    symbols?: SymbolInfo[]
    placeholder?: string
    /** 单次检索最多返回多少条候选 */
    limit?: number
    multiple?: boolean
    clearable?: boolean
    disabled?: boolean
    /** 输入框宽度，直接作为内联样式 */
    width?: string
    size?: 'small' | 'default' | 'large'
  }>(),
  {
    market: null,
    symbols: () => [],
    placeholder: '搜索代码 / 名称 / 行业',
    limit: 1000,
    multiple: false,
    clearable: true,
    disabled: false,
    width: '280px',
    size: 'default',
  },
)

const emit = defineEmits<{
  'update:modelValue': [string]
  select: [SymbolInfo]
}>()

/** 空关键词时最多展示多少个候选，避免首屏就拉 1000 条 */
const IDLE_LIMIT = 60

const rawOptions = ref<SymbolInfo[]>([])
const options = ref<OptionItem[]>([])
const loading = ref(false)
const truncated = ref(false)
let searchToken = 0

const selected = computed<string[]>(() =>
  props.multiple
    ? props.modelValue
        .split(/[,，\s]+/)
        .map((item) => item.trim())
        .filter(Boolean)
    : props.modelValue
      ? [props.modelValue]
      : [],
)

const model = computed(() => (props.multiple ? selected.value : (props.modelValue ?? '')))

/** width 传 'auto' 时不写死宽度，交给父级布局（例如 flex: 1）决定 */
const rootStyle = computed(() =>
  props.width && props.width !== 'auto' ? { width: props.width } : undefined,
)

function toOptions(items: SymbolInfo[]): OptionItem[] {
  const seen = new Set<string>()
  const result: OptionItem[] = []
  for (const item of items) {
    if (!item?.symbol || seen.has(item.symbol)) continue
    seen.add(item.symbol)
    result.push({
      label: `${item.symbol} ${item.name}`.trim(),
      value: item.symbol,
      symbol: item.symbol,
      name: item.name,
      market: item.market,
      exchange: item.exchange,
      industry: item.industry,
    })
  }
  return result
}

/**
 * 空闲列表里补上当前选中值，保证输入框能显示「代码 + 名称」。
 * 带关键词的检索结果不掺当前值 —— 输入 600 时列表里就只应该有 600 开头的股票。
 */
function withSelected(items: OptionItem[]): OptionItem[] {
  const missing = selected.value.filter((code) => !items.some((item) => item.value === code))
  if (!missing.length) return items
  const head = missing.map((code) => {
    const hit = rawOptions.value.find((item) => item.symbol === code)
    return {
      label: `${code} ${hit?.name ?? ''}`.trim(),
      value: code,
      symbol: code,
      name: hit?.name ?? '',
      market: hit?.market ?? props.market ?? 'a_share',
      exchange: hit?.exchange ?? '',
      industry: hit?.industry ?? '',
    }
  })
  return [...head, ...items]
}

async function runSearch(keyword: string) {
  const text = keyword.trim()
  const limit = text ? props.limit : Math.min(props.limit, IDLE_LIMIT)
  const token = ++searchToken
  loading.value = true
  try {
    const found = await marketApi.searchSymbols(text, props.market ?? undefined, limit)
    if (token !== searchToken) return
    rawOptions.value = found
    // 后端按「前缀命中 > 名称命中 > 行业命中」排序，条数打满说明还可能被截断
    truncated.value = Boolean(text) && found.length >= limit
    options.value = text ? toOptions(found) : withSelected(toOptions(found))
  } catch {
    if (token === searchToken) truncated.value = false
  } finally {
    if (token === searchToken) loading.value = false
  }
}

function onChange(value: unknown) {
  const list = Array.isArray(value) ? value.map((item) => String(item)) : null
  const text = list ? list.join(',') : String(value ?? '')
  emit('update:modelValue', text)
  const last = list ? list[list.length - 1] : (value as string | undefined)
  const hit = rawOptions.value.find((item) => item.symbol === last)
  if (hit) emit('select', hit)
}

onMounted(() => {
  if (props.symbols.length) {
    rawOptions.value = props.symbols
    options.value = withSelected(toOptions(props.symbols))
    return
  }
  void runSearch('')
})

// 父级异步加载出来的候选（例如 store.loadSymbols()）用来填充首屏列表
watch(
  () => props.symbols,
  (list) => {
    if (!list.length || options.value.length) return
    rawOptions.value = list
    options.value = withSelected(toOptions(list))
  },
)

// 切换市场后重新取默认候选
watch(
  () => props.market,
  () => void runSearch(''),
)
</script>

<template>
  <el-select-v2
    :model-value="model"
    :options="options"
    :style="rootStyle"
    :size="size"
    :filterable="true"
    :remote="true"
    :remote-method="runSearch"
    :debounce="220"
    :reserve-keyword="!multiple"
    :multiple="multiple"
    :clearable="clearable"
    :disabled="disabled"
    :loading="loading"
    :height="280"
    :item-height="40"
    :placeholder="placeholder"
    class="symbol-search"
    @change="onChange"
  >
    <template #default="{ item }">
      <div class="option">
        <span class="code">{{ item.symbol }}</span>
        <span class="name">{{ item.name }}</span>
        <span class="meta">{{ item.industry || item.exchange }}</span>
      </div>
    </template>
    <template #footer>
      <div class="hint">
        <span v-if="loading">正在检索本地标的字典…</span>
        <span v-else-if="truncated">匹配过多，只显示前 {{ limit }} 条，继续输入可缩小范围</span>
        <span v-else>共 {{ options.length }} 条候选 · 支持代码前缀 / 名称 / 行业</span>
      </div>
    </template>
  </el-select-v2>
</template>

<style scoped>
.symbol-search {
  min-width: 150px;
}

.option {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  overflow: hidden;
}

.code {
  font-family: var(--qp-font-mono);
  color: var(--qp-accent-text);
  min-width: 74px;
}

.name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.meta {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  max-width: 96px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hint {
  padding: 6px 12px;
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
  border-top: 1px solid var(--el-border-color-lighter);
}
</style>
