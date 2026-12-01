<script setup lang="ts">
interface MarketTabItem {
  key: string
  name: string
  currency: string
}

defineProps<{ markets: MarketTabItem[]; modelValue: string }>()
const emit = defineEmits<{ 'update:modelValue': [string] }>()
</script>

<template>
  <div class="market-tabs" role="tablist" aria-label="市场切换">
    <button
      v-for="market in markets"
      :key="market.key"
      type="button"
      class="tab"
      :class="{ active: market.key === modelValue }"
      role="tab"
      :aria-selected="market.key === modelValue"
      @click="emit('update:modelValue', market.key)"
    >
      <span class="name">{{ market.name }}</span>
      <span class="currency">{{ market.currency }}</span>
    </button>
  </div>
</template>

<style scoped>
.market-tabs {
  display: flex;
  width: 100%;
  min-width: 0;
  overflow-x: auto;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.tab {
  display: flex;
  min-width: 92px;
  height: 34px;
  flex: 1 0 auto;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 10px;
  border: 0;
  border-left: 1px solid var(--qp-border);
  background: transparent;
  color: var(--qp-text-2);
  font: inherit;
  cursor: pointer;
  transition:
    background-color var(--qp-duration-fast) var(--qp-ease-out),
    color var(--qp-duration-fast) var(--qp-ease-out);
}

.tab:first-child {
  border-left: 0;
}

.tab:hover {
  background: var(--qp-panel-2);
}

.tab.active {
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
  font-weight: 600;
  box-shadow: inset 0 -2px 0 var(--qp-accent);
}

.name {
  font-size: 13px;
}

.currency {
  font-family: var(--qp-font-mono);
  font-size: var(--qp-font-caption);
  color: var(--qp-muted);
}
</style>
