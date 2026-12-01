<script setup lang="ts">
/** 运行期系统诊断卡片：展示双线程池隔离状态、缓存、WS Hub、SQLite 行情清单与上游熔断表。 */
import { computed, onMounted, ref } from 'vue'
import { systemApi } from '@/api'
import type { SystemDiagnostics } from '@/types'

const data = ref<SystemDiagnostics | null>(null)
const loading = ref(false)
const error = ref('')

const coolingSources = computed(() =>
  Object.entries(data.value?.sources ?? {})
    .filter(([, info]) => Boolean(info?.cooling))
    .map(([key, info]) => ({
      key,
      cooldown: Number(info?.cooldown_s ?? 0),
      lastError: String(info?.last_error ?? ''),
    })),
)

const totalSources = computed(() => Object.keys(data.value?.sources ?? {}).length)

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    data.value = await systemApi.diagnostics()
  } catch (err) {
    error.value = (err as { message?: string }).message ?? '运行期诊断拉取失败'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="diag-card">
    <div class="diag-head">
      <div>
        <div class="diag-title">运行期资源与健康诊断</div>
        <div class="diag-desc">
          交互线程池与后台同步池物理隔离，实时反映线程池负载、行情清单存储与上游熔断状态。
        </div>
      </div>
      <el-button size="small" :loading="loading" @click="load">
        <el-icon><Refresh /></el-icon>刷新诊断
      </el-button>
    </div>

    <el-alert v-if="error" type="warning" :closable="false" show-icon :title="error" />

    <div v-if="data" class="diag-grid">
      <div class="diag-item">
        <span>交互线程池</span>
        <strong>
          {{ data.executors.interactive?.in_flight ?? 0 }} / {{ data.executors.interactive?.max_workers ?? 0 }}
        </strong>
        <small>
          完成 {{ data.executors.interactive?.completed ?? 0 }} · 超时 {{ data.executors.interactive?.timeouts ?? 0 }}
        </small>
      </div>
      <div class="diag-item">
        <span>后台线程池</span>
        <strong>
          {{ data.executors.background?.in_flight ?? 0 }} / {{ data.executors.background?.max_workers ?? 0 }}
        </strong>
        <small>
          完成 {{ data.executors.background?.completed ?? 0 }} · 超时 {{ data.executors.background?.timeouts ?? 0 }}
        </small>
      </div>
      <div class="diag-item">
        <span>行情清单存储</span>
        <strong>{{ String(data.store?.manifest_backend ?? 'sqlite').toUpperCase() }}</strong>
        <small>{{ data.store?.series ?? 0 }} 条序列 · {{ Number(data.store?.rows ?? 0).toLocaleString() }} 行</small>
      </div>
      <div class="diag-item">
        <span>WS 行情 Hub</span>
        <strong>{{ data.quote_hub.clients }} 连接</strong>
        <small>
          盘口 {{ data.quote_hub.orderbooks }} · 退避市场 {{ Object.keys(data.quote_hub.backoff_markets).length }}
        </small>
      </div>
      <div class="diag-item">
        <span>进程内缓存</span>
        <strong>{{ data.cache.alive ?? 0 }} / {{ data.cache.size ?? 0 }}</strong>
        <small>后台刷新中 {{ data.cache.refreshing ?? 0 }}</small>
      </div>
      <div class="diag-item">
        <span>上游通道健康</span>
        <strong>{{ totalSources - coolingSources.length }} / {{ totalSources }}</strong>
        <small>{{ coolingSources.length ? `${coolingSources.length} 个通道冷却中` : '全部正常' }}</small>
      </div>
    </div>

    <div v-if="coolingSources.length" class="diag-cooling">
      <el-tag
        v-for="item in coolingSources"
        :key="item.key"
        size="small"
        type="warning"
        effect="plain"
        :title="item.lastError"
      >
        {{ item.key }}（冷却 {{ item.cooldown }}s）
      </el-tag>
    </div>
  </div>
</template>

<style scoped>
.diag-card {
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel-2);
}

.diag-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.diag-title {
  color: var(--qp-text);
  font-size: 13px;
  font-weight: 600;
}

.diag-desc {
  margin-top: 2px;
  color: var(--qp-muted-2);
  font-size: 11.5px;
}

.diag-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
}

.diag-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.diag-item span {
  color: var(--qp-muted-2);
  font-size: 11px;
}

.diag-item strong {
  color: var(--qp-text);
  font-family: var(--qp-font-data);
  font-size: 15px;
  font-variant-numeric: tabular-nums;
}

.diag-item small {
  color: var(--qp-muted);
  font-size: 11px;
}

.diag-cooling {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 8px;
}
</style>
