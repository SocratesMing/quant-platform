<script setup lang="ts">
withDefaults(
  defineProps<{
    label: string
    value: string | number
    unit?: string
    hint?: string
    tone?: 'default' | 'up' | 'down' | 'accent'
    primary?: boolean
  }>(),
  { unit: '', hint: '', tone: 'default', primary: false },
)
</script>

<template>
  <div class="metric-card" :class="[tone, { primary }]">
    <div class="label">
      {{ label }}
      <el-tooltip v-if="hint" :content="hint" placement="top">
        <span
          class="hint"
          tabindex="0"
          :title="hint"
          :aria-label="`指标说明：${hint}`"
        >?</span>
      </el-tooltip>
    </div>
    <div class="value">
      {{ value }}<span v-if="unit" class="unit">{{ unit }}</span>
    </div>
  </div>
</template>

<style scoped>
.metric-card {
  min-width: 0;
  padding: 10px 12px;
  border-radius: var(--qp-radius-sm);
  border: 1px solid var(--qp-border);
  background: var(--qp-panel);
}

.metric-card.primary {
  background: var(--qp-accent-bg);
  border-color: var(--qp-accent-border);
}

.label {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 5px;
  overflow: hidden;
  color: var(--qp-muted);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.hint {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  border: 1px solid var(--qp-border-2);
  font-size: 11px;
  color: var(--qp-muted-2);
  cursor: help;
}

.value {
  color: var(--qp-text);
  font-family: var(--qp-font-data);
  font-size: 21px;
  font-weight: 600;
  line-height: 1.2;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums lining-nums slashed-zero;
}

.metric-card.primary .value {
  font-size: 28px;
  font-weight: 700;
  color: var(--qp-accent-text);
}

.unit {
  font-size: 12px;
  color: var(--qp-muted-2);
  margin-left: 3px;
  font-weight: 400;
}

.metric-card.up .value {
  color: var(--qp-up);
}

.metric-card.down .value {
  color: var(--qp-down);
}

.metric-card.accent .value {
  color: var(--qp-accent-text);
}

</style>
