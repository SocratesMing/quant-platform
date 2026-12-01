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
    orientation?: 'vertical' | 'horizontal'
    edge?: 'left' | 'right' | 'top' | 'bottom'
    label?: string
    storageKey?: string
    defaultValue?: number
    ariaControls?: string
  }>(),
  {
    step: 8,
    orientation: 'vertical',
    edge: 'right',
    label: '调整面板尺寸',
    storageKey: '',
    defaultValue: undefined,
    ariaControls: undefined,
  },
)

const emit = defineEmits<{ 'update:modelValue': [number] }>()

const dragging = ref(false)
let startCoord = 0
let startValue = 0
let pendingCoord = 0
let frame = 0
let pendingValue = props.modelValue
let storageWarningShown = false

function persistWidth(value: number): void {
  if (!props.storageKey) return
  if (!storePanelWidth(props.storageKey, value, props.min, props.max) && !storageWarningShown) {
    storageWarningShown = true
    ElMessage.warning('浏览器本地存储不可用，面板尺寸仅在本次会话保留')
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

function dragDirection(): number {
  if (props.orientation === 'horizontal') {
    return props.edge === 'bottom' ? -1 : 1
  }
  return props.edge === 'right' ? -1 : 1
}

function onPointerMove(event: PointerEvent): void {
  if (!dragging.value) return
  pendingCoord = props.orientation === 'horizontal' ? event.clientY : event.clientX
  if (frame) return
  frame = requestAnimationFrame(() => {
    frame = 0
    commit(startValue + (pendingCoord - startCoord) * dragDirection(), false)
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
  startCoord = props.orientation === 'horizontal' ? event.clientY : event.clientX
  startValue = props.modelValue
  pendingValue = props.modelValue
  document.body.classList.add('is-resizing-panels')
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', stopDragging, { once: true })
  window.addEventListener('pointercancel', stopDragging, { once: true })
}

function onKeydown(event: KeyboardEvent): void {
  const direction = dragDirection()
  let next: number | null = null
  if (props.orientation === 'horizontal') {
    if (event.key === 'ArrowUp') next = props.modelValue - props.step * direction
    if (event.key === 'ArrowDown') next = props.modelValue + props.step * direction
  } else {
    if (event.key === 'ArrowLeft') next = props.modelValue - props.step * direction
    if (event.key === 'ArrowRight') next = props.modelValue + props.step * direction
  }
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
    :class="[orientation, { dragging }]"
    role="separator"
    :aria-orientation="orientation"
    :aria-label="label"
    :aria-controls="ariaControls"
    :aria-valuemin="min"
    :aria-valuemax="max"
    :aria-valuenow="modelValue"
    title="拖动调整尺寸，双击恢复默认"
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
  place-items: center;
  padding: 0;
  border: 0;
  background: var(--qp-border);
  touch-action: none;
}

.panel-resizer.vertical {
  width: 5px;
  min-height: 32px;
  cursor: col-resize;
}

.panel-resizer.horizontal {
  width: 100%;
  height: 5px;
  min-width: 32px;
  cursor: row-resize;
}

.panel-resizer span {
  border-radius: 2px;
  background: transparent;
  transition: background-color var(--qp-duration-fast) var(--qp-ease-out);
}

.panel-resizer.vertical span {
  width: 2px;
  height: 34px;
}

.panel-resizer.horizontal span {
  width: 44px;
  height: 2px;
}

.panel-resizer:hover,
.panel-resizer.dragging {
  background: color-mix(in srgb, var(--qp-accent) 28%, var(--qp-border));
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
  .panel-resizer.vertical {
    display: none;
  }
}
</style>
