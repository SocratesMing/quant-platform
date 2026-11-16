<script setup lang="ts">
/**
 * 详情页统一头部：返回按钮 + 标题 + 右侧操作区。
 *
 * 从卡片点进来时用浏览器回退（保留筛选 / 滚动位置），直接打开链接时回到兜底路由。
 */
import { useRouter } from 'vue-router'

const props = withDefaults(
  defineProps<{
    title: string
    subtitle?: string
    tag?: string
    back?: string
  }>(),
  { subtitle: '', tag: '', back: '/markets' },
)

const router = useRouter()

function goBack() {
  const hasHistory = Boolean((window.history.state as { back?: string } | null)?.back)
  if (hasHistory) router.back()
  else void router.push(props.back)
}
</script>

<template>
  <div class="detail-header">
    <el-button link class="back" @click="goBack">
      <el-icon><ArrowLeft /></el-icon>返回
    </el-button>
    <div class="titles">
      <span class="title">{{ title }}</span>
      <span v-if="subtitle" class="subtitle">{{ subtitle }}</span>
      <el-tag v-if="tag" size="small" effect="plain" type="info">{{ tag }}</el-tag>
      <slot name="tags" />
    </div>
    <div class="extra"><slot /></div>
  </div>
</template>

<style scoped>
.detail-header {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 2px 0 12px;
  min-height: 40px;
  border: 0;
  border-bottom: 1px solid var(--qp-border);
  background: transparent;
}

.back {
  color: var(--qp-muted);
}

.titles {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.title {
  color: var(--qp-text);
  font-family: var(--qp-font-heading);
  font-size: 18px;
  font-weight: 600;
}

.subtitle {
  font-family: var(--qp-font-mono);
  font-size: 12px;
  color: var(--qp-muted);
}

.extra {
  margin-left: auto;
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
</style>
