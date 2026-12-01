<script setup lang="ts">
import { computed, ref } from 'vue'
import type { OutlineSymbol } from '@/utils/monaco'

const props = withDefaults(
  defineProps<{
    symbols: OutlineSymbol[]
    activeLine?: number
    fileName?: string
  }>(),
  {
    activeLine: 1,
    fileName: 'strategy.py',
  },
)

const emit = defineEmits<{ jump: [line: number, column: number] }>()
const query = ref('')

const filtered = computed(() => {
  const kw = query.value.trim().toLowerCase()
  if (!kw) return props.symbols
  return props.symbols.filter(
    (s) => s.name.toLowerCase().includes(kw) || (s.parent && s.parent.toLowerCase().includes(kw)),
  )
})

const activeSymbolLine = computed(() => {
  let matched = -1
  for (const sym of props.symbols) {
    if (sym.line <= props.activeLine) matched = sym.line
    else break
  }
  return matched
})

function kindGlyph(kind: OutlineSymbol['kind']): string {
  switch (kind) {
    case 'class':
      return 'C'
    case 'method':
      return 'M'
    case 'function':
      return 'f'
    case 'param':
      return 'P'
    default:
      return 'K'
  }
}

function kindLabel(kind: OutlineSymbol['kind']): string {
  switch (kind) {
    case 'class':
      return '类'
    case 'method':
      return '方法'
    case 'function':
      return '函数'
    case 'param':
      return '参数'
    default:
      return '常量'
  }
}
</script>

<template>
  <div class="outline-panel">
    <div class="head">
      <span class="title">代码大纲</span>
      <span class="file-chip mono">{{ fileName }}</span>
    </div>

    <div class="search">
      <el-input
        v-model="query"
        size="small"
        clearable
        placeholder="筛选类 / 函数 / 参数"
        aria-label="筛选代码符号"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
    </div>

    <div class="list" role="list" aria-label="符号大纲列表">
      <div v-if="!filtered.length" class="empty">
        {{ symbols.length ? '没有匹配的符号' : '当前文件无可解析的 Python 符号' }}
      </div>
      <button
        v-for="sym in filtered"
        :key="`${sym.line}-${sym.name}`"
        type="button"
        class="item"
        :class="{
          nested: Boolean(sym.parent),
          active: sym.line === activeSymbolLine,
        }"
        :title="`${kindLabel(sym.kind)} ${sym.parent ? `${sym.parent}.` : ''}${sym.name} (L${sym.line})`"
        @click="emit('jump', sym.line, sym.column)"
      >
        <span class="glyph" :class="`kind-${sym.kind}`">{{ kindGlyph(sym.kind) }}</span>
        <span class="name mono">{{ sym.name }}</span>
        <span v-if="sym.detail" class="detail mono">{{ sym.detail }}</span>
        <span class="line mono">:{{ sym.line }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.outline-panel {
  display: flex;
  height: 100%;
  min-width: 0;
  flex-direction: column;
  background: var(--qp-panel-3);
}

.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px 6px;
}

.title {
  color: var(--qp-muted);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.file-chip {
  color: var(--qp-muted-2);
  font-size: 11px;
}

.search {
  padding: 0 8px 6px;
}

.search :deep(.el-input__wrapper) {
  height: 26px;
  padding: 0 8px;
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-2);
  box-shadow: inset 0 0 0 1px var(--qp-border);
}

.search :deep(.el-input__inner) {
  font-size: 12px;
}

.list {
  flex: 1;
  overflow: auto;
  padding: 2px 0 10px;
}

.empty {
  padding: 18px 12px;
  color: var(--qp-muted-2);
  font-size: 12px;
  text-align: center;
}

.item {
  display: flex;
  width: 100%;
  height: 26px;
  align-items: center;
  gap: 6px;
  padding: 0 10px;
  border: 0;
  background: transparent;
  color: var(--qp-text-2);
  font: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.item.nested {
  padding-left: 24px;
}

.item:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.item.active {
  background: var(--qp-accent-bg);
  box-shadow: inset 2px 0 0 var(--qp-accent);
  color: var(--qp-text);
}

.glyph {
  display: inline-flex;
  width: 16px;
  height: 16px;
  flex: 0 0 16px;
  align-items: center;
  justify-content: center;
  border-radius: 3px;
  font-family: var(--qp-font-mono);
  font-size: 10px;
  font-weight: 700;
}

.kind-class {
  background: color-mix(in srgb, var(--qp-warning) 18%, transparent);
  color: var(--qp-warning);
}

.kind-method,
.kind-function {
  background: color-mix(in srgb, var(--qp-accent) 18%, transparent);
  color: var(--qp-accent-text);
}

.kind-param {
  background: color-mix(in srgb, var(--qp-success) 18%, transparent);
  color: var(--qp-success);
}

.kind-constant {
  background: var(--qp-panel-2);
  color: var(--qp-muted);
}

.name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detail {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  color: var(--qp-muted-2);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.line {
  flex: 0 0 auto;
  margin-left: auto;
  color: var(--qp-muted-2);
  font-size: 11px;
}
</style>
