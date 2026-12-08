<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { freshnessText } from '@/utils/freshness'

const props = withDefaults(
  defineProps<{
    updatedAt?: string | number | Date | null
    loading?: boolean
    stale?: boolean
  }>(),
  { updatedAt: null, loading: false, stale: false },
)

const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | null = null
const text = computed(() => (props.loading ? '刷新中…' : freshnessText(props.updatedAt, now.value)))
const tone = computed(() => {
  if (props.loading) return 'loading'
  if (props.stale || text.value === '数据已过期') return 'stale'
  if (text.value === '等待更新') return 'waiting'
  return 'fresh'
})

onMounted(() => {
  timer = setInterval(() => {
    now.value = Date.now()
  }, 30_000)
})

onUnmounted(() => {
  if (timer !== null) clearInterval(timer)
})
</script>

<template>
  <span class="data-freshness" :class="tone" role="status" aria-live="polite">
    <i aria-hidden="true" />
    {{ text }}
  </span>
</template>

<style scoped>
.data-freshness {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--qp-muted-2);
  font-size: 11px;
  white-space: nowrap;
}

.data-freshness i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.data-freshness.fresh {
  color: var(--qp-success);
}

.data-freshness.stale {
  color: var(--qp-warning);
}

.data-freshness.loading {
  color: var(--qp-info);
}
</style>
