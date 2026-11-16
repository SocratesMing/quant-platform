<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { storePanelWidth } from '@/utils/workspaceStorage'

const props = withDefaults(
  defineProps<{
    modelValue: number
    min: number
    max: number
    step?: number
    edge?: 'left' | 'right'
    label?: string
    storageKey?: string
    defaultValue?: number
    ariaControls?: string
  }>(),
  {
    step: 8,
    edge: 'right',
    label: '调整面板宽度',
    storageKey: '',
    defaultValue: undefined,
    ariaControls: undefined,
  },
)

const emit = defineEmits<{ 'update:modelValue': [number] }>()

const dragging = ref(false)
let startX = 0
let startValue = 0
let pendingX = 0
let frame = 0
let pendingValue = props.modelValue
let storageWarningShown = false

function persistWidth(value: number): void {
  if (!props.storageKey) return
  if (!storePanelWidth(props.storageKey, value, props.min, props.max) && !storageWarningShown) {
    storageWarningShown = true
    ElMessage.warning('浏览器本地存储不可用，面板宽度仅在本次会话保留')
  }
}

function clamp(value: number): number {
  const stepped = Math.round(value / props.step) * props.step
  return Math.min(props.max, Math.max(props.min, stepped))
}

function commit(value: number, persist = true): void {
  const next = clamp(value)
  pendingValue = next
  emit('update:modelValue', next)
  if (persist) persistWidth(next)
}

function onPointerMove(event: PointerEvent): void {
  if (!dragging.value) return
  pendingX = event.clientX
  if (frame) return
  frame = requestAnimationFrame(() => {
    frame = 0
    const direction = props.edge === 'right' ? -1 : 1
    commit(startValue + (pendingX - startX) * direction, false)
  })
}

function stopDragging(): void {
  if (!dragging.value) return
  dragging.value = false
  document.body.classList.remove('is-resizing-panels')
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', stopDragging)
  window.removeEventListener('pointercancel', stopDragging)
  if (frame) {
    cancelAnimationFrame(frame)
    frame = 0
  }
  persistWidth(pendingValue)
}

function startDragging(event: PointerEvent): void {
  if (event.button !== 0) return
  event.preventDefault()
  dragging.value = true
  startX = event.clientX
  startValue = props.modelValue
  pendingValue = props.modelValue
  document.body.classList.add('is-resizing-panels')
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', stopDragging, { once: true })
  window.addEventListener('pointercancel', stopDragging, { once: true })
}

function onKeydown(event: KeyboardEvent): void {
  const direction = props.edge === 'right' ? -1 : 1
  let next: number | null = null
  if (event.key === 'ArrowLeft') next = props.modelValue - props.step * direction
  if (event.key === 'ArrowRight') next = props.modelValue + props.step * direction
  if (event.key === 'Home') next = props.min
  if (event.key === 'End') next = props.max
  if (next === null) return
  event.preventDefault()
  commit(next)
}

function reset(): void {
  commit(props.defaultValue ?? Math.round((props.min + props.max) / 2))
}

onBeforeUnmount(stopDragging)
</script>

<template>
  <button
    type="button"
    class="panel-resizer"
    :class="{ dragging }"
    role="separator"
    aria-orientation="vertical"
    :aria-label="label"
    :aria-controls="ariaControls"
    :aria-valuemin="min"
    :aria-valuemax="max"
    :aria-valuenow="modelValue"
    title="拖动调整宽度，双击恢复默认"
    @pointerdown="startDragging"
    @keydown="onKeydown"
    @dblclick="reset"
  >
    <span />
  </button>
</template>

<style scoped>
.panel-resizer {
  position: relative;
  z-index: 2;
  display: grid;
  width: 7px;
  min-height: 32px;
  place-items: center;
  padding: 0;
  border: 0;
  background: var(--qp-border);
  cursor: col-resize;
  touch-action: none;
}

.panel-resizer span {
  width: 1px;
  height: 34px;
  border-radius: 2px;
  background: transparent;
  transition: background-color var(--qp-duration-fast) var(--qp-ease-out);
}

.panel-resizer:hover span,
.panel-resizer:focus-visible span,
.panel-resizer.dragging span {
  background: var(--qp-accent);
}

.panel-resizer:focus-visible {
  outline: 2px solid var(--qp-focus);
  outline-offset: -2px;
}

@media (max-width: 1180px) {
  .panel-resizer {
    display: none;
  }
}
</style>
