<script setup lang="ts">
import { computed } from 'vue'
import type { ParamSpec } from '@/types'

const props = defineProps<{ specs: ParamSpec[]; modelValue: Record<string, unknown> }>()
const emit = defineEmits<{ 'update:modelValue': [Record<string, unknown>] }>()

const specs = computed(() => props.specs ?? [])

function update(name: string, value: unknown) {
  emit('update:modelValue', { ...props.modelValue, [name]: value })
}

function valueOf(spec: ParamSpec): unknown {
  const current = props.modelValue?.[spec.name]
  return current === undefined || current === null ? spec.default : current
}
</script>

<template>
  <div class="param-form">
    <el-empty v-if="!specs.length" description="当前策略未声明 AKQuant 参数，参数表单为空" :image-size="60" />
    <div v-for="spec in specs" :key="spec.name" class="param-row">
      <div class="label">
        <span>{{ spec.label || spec.name }}</span>
        <el-tooltip v-if="spec.description" :content="spec.description" placement="top">
          <span class="hint">?</span>
        </el-tooltip>
      </div>
      <div class="control">
        <el-switch
          v-if="spec.type === 'bool'"
          :model-value="Boolean(valueOf(spec))"
          @update:model-value="(value: string | number | boolean) => update(spec.name, Boolean(value))"
        />
        <el-select
          v-else-if="spec.type === 'enum'"
          :model-value="valueOf(spec)"
          @change="(value: unknown) => update(spec.name, value)"
        >
          <el-option v-for="choice in spec.choices" :key="String(choice)" :label="String(choice)" :value="choice" />
        </el-select>
        <el-input
          v-else-if="spec.type === 'str'"
          :model-value="String(valueOf(spec) ?? '')"
          @update:model-value="(value: string) => update(spec.name, value)"
        />
        <el-input-number
          v-else
          :model-value="Number(valueOf(spec) ?? 0)"
          :min="spec.min ?? undefined"
          :max="spec.max ?? undefined"
          :step="spec.step ?? (spec.type === 'int' ? 1 : 0.1)"
          :precision="spec.type === 'int' ? 0 : undefined"
          controls-position="right"
          style="width: 100%"
          @update:model-value="(value: number | undefined) => update(spec.name, value)"
        />
      </div>
      <div class="name">{{ spec.name }}</div>
    </div>
  </div>
</template>

<style scoped>
.param-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.param-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 138px;
  grid-template-areas: 'label control' 'name control';
  gap: 4px 14px;
  align-items: center;
}

.label {
  grid-area: label;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--qp-text-2);
  min-width: 0;
}

.name {
  grid-area: name;
  font-family: var(--qp-font-mono);
  font-size: var(--qp-font-caption);
  color: var(--qp-muted-2);
}

.control {
  grid-area: control;
}

.hint {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 13px;
  height: 13px;
  border-radius: 50%;
  border: 1px solid var(--qp-border-2);
  font-size: 11px;
  color: var(--qp-muted-2);
}
</style>
