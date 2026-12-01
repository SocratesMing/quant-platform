<script setup lang="ts">
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsOption } from 'echarts'
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useThemeStore } from '@/stores/theme'

echarts.use([
  LineChart,
  BarChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  MarkLineComponent,
  CanvasRenderer,
])

const props = withDefaults(
  defineProps<{
    option: EChartsOption
    height?: string
    loading?: boolean
  }>(),
  { height: '360px', loading: false },
)

const theme = useThemeStore()
const el = ref<HTMLDivElement | null>(null)
const chart = shallowRef<echarts.ECharts | null>(null)
let observer: ResizeObserver | null = null

function render() {
  if (!chart.value) return
  chart.value.setOption(props.option, true)
}

function mount() {
  if (!el.value) return
  // 不注册内置主题，配色全部来自 option（chartTheme 会跟随明暗主题）
  chart.value = echarts.init(el.value, undefined, { renderer: 'canvas' })
  render()
}

function remount() {
  chart.value?.dispose()
  chart.value = null
  mount()
}

onMounted(() => {
  mount()
  if (el.value) {
    observer = new ResizeObserver(() => chart.value?.resize())
    observer.observe(el.value)
  }
})

watch(() => props.option, render, { deep: true })
watch(() => theme.isDark, remount)
watch(
  () => props.loading,
  (value) => {
    if (!chart.value) return
    if (value) {
      chart.value.showLoading('default', {
        text: '加载中…',
        color: theme.isDark ? '#8fb1ff' : '#2962ff',
        maskColor: theme.isDark ? 'rgba(30,34,45,0.68)' : 'rgba(255,255,255,0.72)',
      })
    } else {
      chart.value.hideLoading()
    }
  },
)

onBeforeUnmount(() => {
  observer?.disconnect()
  chart.value?.dispose()
})

defineExpose({ chart })
</script>

<template>
  <div ref="el" class="echart-host" :style="{ height, width: '100%' }" />
</template>

<style scoped>
.echart-host {
  min-height: 160px;
}
</style>
