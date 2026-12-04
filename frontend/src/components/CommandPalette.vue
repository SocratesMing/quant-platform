<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { marketApi } from '@/api'
import { useSignalBoxStore } from '@/stores/signalBox'
import { useThemeStore } from '@/stores/theme'
import { MARKET_ORDER, marketPresentation } from '@/utils/markets'
import type { MarketKey, SymbolInfo } from '@/types'

interface CommandItem {
  id: string
  kind: 'command'
  label: string
  detail: string
  icon: string
  keywords: string
  run: () => void
}

interface SymbolItem {
  id: string
  kind: 'symbol'
  label: string
  detail: string
  icon: string
  symbol: SymbolInfo
}

type PaletteItem = CommandItem | SymbolItem

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{
  'update:modelValue': [boolean]
  refresh: []
}>()

const router = useRouter()
const theme = useThemeStore()
const signalBox = useSignalBoxStore()
const query = ref('')
const selectedIndex = ref(0)
const symbols = ref<SymbolInfo[]>([])
const loading = ref(false)
const searchError = ref('')
const inputRef = ref<HTMLInputElement | null>(null)
let searchToken = 0
let searchTimer: number | null = null

const close = () => emit('update:modelValue', false)

const commands = computed<CommandItem[]>(() => {
  const navigate = (path: string) => {
    close()
    void router.push(path)
  }
  return [
    {
      id: 'nav-dashboard',
      kind: 'command',
      label: '打开总览',
      detail: '工作台 / 市场脉搏',
      icon: 'DataBoard',
      keywords: '总览 dashboard 首页',
      run: () => navigate('/'),
    },
    {
      id: 'nav-markets',
      kind: 'command',
      label: '打开行情中心',
      detail: '多市场 / 搜索 / 情绪',
      icon: 'TrendCharts',
      keywords: '行情 markets 市场',
      run: () => navigate('/markets'),
    },
    {
      id: 'nav-watchlist',
      kind: 'command',
      label: '打开自选',
      detail: '关注列表 / 行情',
      icon: 'Star',
      keywords: '自选 watchlist 收藏',
      run: () => navigate('/watchlist'),
    },
    {
      id: 'nav-strategies',
      kind: 'command',
      label: '打开策略管理',
      detail: '策略 / 版本 / 运行状态',
      icon: 'Files',
      keywords: '策略 strategies',
      run: () => navigate('/strategies'),
    },
    {
      id: 'nav-factors',
      kind: 'command',
      label: '打开因子研究',
      detail: '表达式 / 预览 / 回测',
      icon: 'DataAnalysis',
      keywords: '因子 factors 研究',
      run: () => navigate('/factors'),
    },
    {
      id: 'nav-backtests',
      kind: 'command',
      label: '打开回测中心',
      detail: '任务队列 / 历史记录',
      icon: 'Histogram',
      keywords: '回测 backtest',
      run: () => navigate('/backtests'),
    },
    {
      id: 'nav-runtime',
      kind: 'command',
      label: '打开策略运行中心',
      detail: '仿真账户 / 订单 / 头寸 / 损益',
      icon: 'Monitor',
      keywords: '运行 runtime 仿真 paper 实盘 订单 头寸 持仓',
      run: () => navigate('/runtime'),
    },
    {
      id: 'nav-agent',
      kind: 'command',
      label: '打开 AI 问答',
      detail: '策略生成 / 自动回测',
      icon: 'MagicStick',
      keywords: 'ai agent 问答 智能',
      run: () => navigate('/qa'),
    },
    {
      id: 'nav-settings',
      kind: 'command',
      label: '打开设置',
      detail: '数据源 / 模型 / 安全',
      icon: 'Setting',
      keywords: '设置 settings 配置',
      run: () => navigate('/settings'),
    },
    {
      id: 'open-signal-box',
      kind: 'command',
      label: '打开信号盒子',
      detail: '本地消息 / 未读通知',
      icon: 'Bell',
      keywords: '信号盒子 signal box 通知 消息 未读',
      run: () => {
        close()
        signalBox.setOpen(true)
      },
    },
    {
      id: 'theme-toggle',
      kind: 'command',
      label: theme.isDark ? '切换到浅色主题' : '切换到深色主题',
      detail: '保存到当前浏览器',
      icon: theme.isDark ? 'Sunny' : 'Moon',
      keywords: '主题 theme 明暗 深色 浅色',
      run: () => {
        theme.toggle()
        close()
      },
    },
    {
      id: 'refresh',
      kind: 'command',
      label: '刷新当前数据',
      detail: '使用页面已有的刷新链路',
      icon: 'Refresh',
      keywords: '刷新 refresh 更新',
      run: () => {
        emit('refresh')
        close()
      },
    },
  ]
})

const commandMatches = computed(() => {
  const term = query.value.trim().toLowerCase()
  if (!term) return commands.value
  return commands.value.filter((item) =>
    `${item.label} ${item.detail} ${item.keywords}`.toLowerCase().includes(term),
  )
})

const visibleCommands = computed(() =>
  commandMatches.value.slice(0, query.value.trim() ? 4 : commands.value.length),
)

const symbolItems = computed<SymbolItem[]>(() =>
  symbols.value.map((item) => ({
    id: `symbol-${item.market}-${item.symbol}`,
    kind: 'symbol',
    label: item.name || item.symbol,
    detail: `${item.symbol} · ${marketPresentation(item.market).label}${item.industry ? ` · ${item.industry}` : ''}`,
    icon: 'TrendCharts',
    symbol: item,
  })),
)

const items = computed<PaletteItem[]>(() => [
  ...visibleCommands.value,
  ...symbolItems.value,
])

function scheduleSearch(value: string): void {
  query.value = value
  selectedIndex.value = 0
  searchError.value = ''
  if (searchTimer !== null) window.clearTimeout(searchTimer)
  const term = value.trim()
  if (!term) {
    searchToken += 1
    symbols.value = []
    loading.value = false
    return
  }
  searchTimer = window.setTimeout(() => void searchSymbols(term), 180)
}

async function searchSymbols(term: string): Promise<void> {
  const token = ++searchToken
  loading.value = true
  try {
    const found = await marketApi.searchSymbols(term, undefined, 12)
    if (token !== searchToken) return
    symbols.value = found.filter((item) => MARKET_ORDER.includes(item.market as MarketKey))
  } catch (error) {
    if (token !== searchToken) return
    symbols.value = []
    searchError.value = (error as { message?: string }).message ?? '标的搜索暂时不可用'
  } finally {
    if (token === searchToken) loading.value = false
  }
}

function execute(item: PaletteItem | undefined): void {
  if (!item) return
  if (item.kind === 'command') {
    item.run()
    return
  }
  close()
  void router.push({
    path: `/detail/stock/${item.symbol.symbol}`,
    query: { market: item.symbol.market, name: item.symbol.name },
  })
}

function onKeydown(event: KeyboardEvent): void {
  if (event.isComposing) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (!items.value.length) return
    selectedIndex.value = (selectedIndex.value + 1) % items.value.length
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (!items.value.length) return
    selectedIndex.value = (selectedIndex.value - 1 + items.value.length) % items.value.length
  } else if (event.key === 'Enter') {
    event.preventDefault()
    execute(items.value[selectedIndex.value])
  }
}

watch(
  () => props.modelValue,
  async (open) => {
    if (!open) return
    query.value = ''
    symbols.value = []
    selectedIndex.value = 0
    searchError.value = ''
    loading.value = false
    await nextTick()
    inputRef.value?.focus()
  },
)

watch(selectedIndex, (index) => {
  document.getElementById(`command-item-${index}`)?.scrollIntoView({ block: 'nearest' })
})
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    class="command-dialog"
    width="min(720px, calc(100vw - 24px))"
    align-center
    append-to-body
    :show-close="false"
    :with-header="false"
    aria-label="全局搜索与命令"
    @update:model-value="emit('update:modelValue', $event)"
    @closed="inputRef?.blur()"
  >
    <div class="command-panel">
      <div class="command-search">
        <el-icon><Search /></el-icon>
        <input
          ref="inputRef"
          :value="query"
          type="text"
          role="combobox"
          aria-label="搜索标的或运行命令"
          aria-controls="command-results"
          :aria-expanded="true"
          :aria-activedescendant="items.length ? `command-item-${selectedIndex}` : undefined"
          autocomplete="off"
          spellcheck="false"
          placeholder="搜索代码、名称、行业，或输入命令"
          @input="scheduleSearch(($event.target as HTMLInputElement).value)"
          @keydown="onKeydown"
        />
        <el-icon v-if="loading" class="is-loading"><Loading /></el-icon>
        <kbd>Esc</kbd>
      </div>

      <div id="command-results" class="command-results" role="listbox" aria-label="搜索结果">
        <section v-if="visibleCommands.length" class="command-group">
          <div class="command-group__label">应用命令</div>
          <button
            v-for="item in visibleCommands"
            :id="`command-item-${items.findIndex((entry) => entry.id === item.id)}`"
            :key="item.id"
            type="button"
            role="option"
            class="command-row"
            :class="{ active: items[selectedIndex]?.id === item.id }"
            :aria-selected="items[selectedIndex]?.id === item.id"
            @mouseenter="selectedIndex = items.findIndex((entry) => entry.id === item.id)"
            @click="execute(item)"
          >
            <span class="command-icon"><el-icon><component :is="item.icon" /></el-icon></span>
            <span class="command-copy">
              <strong>{{ item.label }}</strong>
              <small>{{ item.detail }}</small>
            </span>
            <el-icon><ArrowRight /></el-icon>
          </button>
        </section>

        <section v-if="symbolItems.length" class="command-group">
          <div class="command-group__label">标的</div>
          <button
            v-for="item in symbolItems"
            :id="`command-item-${items.findIndex((entry) => entry.id === item.id)}`"
            :key="item.id"
            type="button"
            role="option"
            class="command-row"
            :class="{ active: items[selectedIndex]?.id === item.id }"
            :aria-selected="items[selectedIndex]?.id === item.id"
            @mouseenter="selectedIndex = items.findIndex((entry) => entry.id === item.id)"
            @click="execute(item)"
          >
            <span class="command-icon symbol"><el-icon><TrendCharts /></el-icon></span>
            <span class="command-copy">
              <strong>{{ item.label }}</strong>
              <small class="mono">{{ item.detail }}</small>
            </span>
            <el-icon><ArrowRight /></el-icon>
          </button>
        </section>

        <div v-if="searchError" class="command-empty">
          {{ searchError }}
        </div>
        <div v-else-if="query.trim() && !loading && !items.length" class="command-empty">
          没有找到匹配的标的或命令
        </div>
        <div v-else-if="!query.trim()" class="command-empty">
          输入代码、名称或行业，快速切换标的；也可以直接运行上面的页面命令
        </div>
      </div>

      <footer class="command-footer">
        <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
        <span><kbd>Enter</kbd> 打开</span>
        <span><kbd>Esc</kbd> 关闭</span>
      </footer>
    </div>
  </el-dialog>
</template>

<style scoped>
.command-panel {
  overflow: hidden;
  border: 1px solid var(--qp-border-strong);
  border-radius: var(--qp-radius-lg);
  background: var(--qp-panel);
  color: var(--qp-text);
}

.command-search {
  display: flex;
  height: 54px;
  align-items: center;
  gap: 10px;
  padding: 0 14px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-2);
}

.command-search:focus-within {
  box-shadow: inset 0 0 0 1px var(--qp-focus);
}

.command-search > .el-icon:first-child {
  color: var(--qp-accent-text);
  font-size: 18px;
}

.command-search input {
  min-width: 0;
  flex: 1;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--qp-text);
  font: inherit;
  font-size: 15px;
}

.command-search input::placeholder {
  color: var(--qp-muted);
}

kbd {
  display: inline-grid;
  min-width: 22px;
  height: 22px;
  place-items: center;
  padding: 0 5px;
  border: 1px solid var(--qp-border-strong);
  border-radius: 4px;
  background: var(--qp-panel);
  color: var(--qp-muted);
  font-family: var(--qp-font-mono);
  font-size: 11px;
  box-shadow: inset 0 -1px 0 var(--qp-border-strong);
}

.command-results {
  max-height: min(58vh, 520px);
  overflow: auto;
  padding: 8px;
  scrollbar-gutter: stable;
}

.command-group + .command-group {
  margin-top: 8px;
}

.command-group__label {
  padding: 7px 8px 5px;
  color: var(--qp-muted);
  font-size: 11px;
  font-weight: 600;
}

.command-row {
  display: flex;
  width: 100%;
  min-height: 46px;
  align-items: center;
  gap: 10px;
  padding: 7px 9px;
  border: 0;
  border-radius: var(--qp-radius-sm);
  background: transparent;
  color: var(--qp-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.command-row.active,
.command-row:hover {
  background: var(--qp-accent-bg);
}

.command-icon {
  display: grid;
  width: 28px;
  height: 28px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-2);
  color: var(--qp-text-2);
}

.command-icon.symbol {
  color: var(--qp-accent-text);
}

.command-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.command-copy strong,
.command-copy small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.command-copy strong {
  font-size: 13px;
  font-weight: 600;
}

.command-copy small {
  color: var(--qp-muted);
  font-size: 11px;
}

.command-row > .el-icon:last-child {
  color: var(--qp-muted);
  font-size: 13px;
}

.command-empty {
  padding: 22px 12px;
  color: var(--qp-muted);
  font-size: 12px;
  text-align: center;
}

.command-footer {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 8px 12px;
  border-top: 1px solid var(--qp-border);
  background: var(--qp-panel-2);
  color: var(--qp-muted);
  font-size: 11px;
}

.command-footer span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

@media (max-width: 640px) {
  .command-search {
    height: 50px;
    padding-inline: 10px;
  }

  .command-results {
    max-height: calc(100dvh - 190px);
  }

  .command-footer {
    display: none;
  }
}
</style>
