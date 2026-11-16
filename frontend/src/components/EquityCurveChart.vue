<script setup lang="ts">
import { computed } from 'vue'
import type { EChartsOption } from 'echarts'
import EChart from '@/components/EChart.vue'
import { useThemeStore } from '@/stores/theme'
import { chartPalette } from '@/utils/chartTheme'
import { dateTimeShort } from '@/utils/format'
import type { EquityPoint } from '@/types'

const props = withDefaults(
  defineProps<{
    equity: EquityPoint[]
    height?: string
    showBenchmark?: boolean
    showDrawdown?: boolean
  }>(),
  { height: '380px', showBenchmark: true, showDrawdown: true },
)

const theme = useThemeStore()

const option = computed<EChartsOption>(() => {
  const palette = chartPalette(theme.isDark)
  const times = props.equity.map((point) => dateTimeShort(point.time))
  const equity = props.equity.map((point) => Number(point.equity.toFixed(2)))
  const base = equity[0] ?? 1
  const benchmark = props.equity.map((point) => Number((point.benchmark * base).toFixed(2)))
  const drawdown = props.equity.map((point) => Number((point.drawdown * 100).toFixed(3)))

  return {
    animation: false,
    backgroundColor: 'transparent',
    legend: {
      top: 2,
      textStyle: { color: palette.muted, fontSize: 11 },
      data: props.showBenchmark ? ['策略净值', '基准净值', '回撤%'] : ['策略净值', '回撤%'],
    },
    tooltip: {
      trigger: 'axis',
      axisPointer: {
        type: 'cross',
        lineStyle: { color: palette.muted },
        crossStyle: { color: palette.muted },
      },
      backgroundColor: palette.tooltipBg,
      borderColor: palette.tooltipBorder,
      textStyle: { color: palette.text, fontSize: 12 },
    },
    grid: props.showDrawdown
      ? [
          { left: 66, right: 20, top: 32, height: '52%' },
          { left: 66, right: 20, top: '72%', height: '18%' },
        ]
      : [{ left: 66, right: 20, top: 32, bottom: 54 }],
    xAxis: [
      {
        type: 'category',
        data: times,
        boundaryGap: false,
        axisLine: { lineStyle: { color: palette.axis } },
        axisLabel: { color: palette.muted, fontSize: 11 },
      },
      ...(props.showDrawdown
        ? [
            {
              type: 'category' as const,
              gridIndex: 1,
              data: times,
              boundaryGap: false,
              axisLine: { lineStyle: { color: palette.axis } },
              axisLabel: { show: false },
            },
          ]
        : []),
    ],
    yAxis: [
      {
        type: 'value',
        scale: true,
        axisLabel: {
          color: palette.muted,
          fontSize: 11,
          formatter: (value: number) => value.toLocaleString(),
        },
        splitLine: { lineStyle: { color: palette.grid } },
      },
      ...(props.showDrawdown
        ? [
            {
              type: 'value' as const,
              gridIndex: 1,
              axisLabel: { color: palette.drawdown, fontSize: 10, formatter: '{value}%' },
              splitLine: { show: false },
            },
          ]
        : []),
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: props.showDrawdown ? [0, 1] : [0] },
      {
        type: 'slider',
        xAxisIndex: props.showDrawdown ? [0, 1] : [0],
        height: 16,
        bottom: 8,
        borderColor: palette.grid,
        backgroundColor: 'transparent',
        fillerColor: palette.accentFill,
        handleStyle: { color: palette.accent, borderColor: palette.accent },
        moveHandleStyle: { color: palette.accent },
        textStyle: { color: palette.muted, fontSize: 10 },
      },
    ],
    series: [
      {
        name: '策略净值',
        type: 'line',
        data: equity,
        showSymbol: false,
        lineStyle: { width: 2, color: palette.accent },
        areaStyle: {
          color: {
            type: 'linear',
            x: 0,
            y: 0,
            x2: 0,
            y2: 1,
            colorStops: [
              { offset: 0, color: palette.accentFill },
              { offset: 1, color: 'rgba(0,0,0,0)' },
            ],
          },
        },
      },
      ...(props.showBenchmark
        ? [
            {
              name: '基准净值',
              type: 'line' as const,
              data: benchmark,
              showSymbol: false,
              lineStyle: { width: 1, color: palette.benchmark, type: 'dashed' as const },
            },
          ]
        : []),
      ...(props.showDrawdown
        ? [
            {
              name: '回撤%',
              type: 'line' as const,
              xAxisIndex: 1,
              yAxisIndex: 1,
              data: drawdown,
              showSymbol: false,
              lineStyle: { width: 1, color: palette.drawdown },
              areaStyle: { color: palette.drawdownFill },
            },
          ]
        : []),
    ],
  }
})
</script>

<template>
  <EChart :option="option" :height="height" />
</template>
