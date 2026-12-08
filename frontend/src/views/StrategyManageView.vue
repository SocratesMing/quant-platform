<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useStrategyStore } from '@/stores/strategy'
import SymbolSearch from '@/components/SymbolSearch.vue'
import { dateTime } from '@/utils/format'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type { MarketKey, StrategyRead } from '@/types'

const route = useRoute()
const router = useRouter()
const store = useStrategyStore()

const createVisible = ref(false)
const submitting = ref(false)
const drawerVisible = ref(false)
const activeStrategy = ref<StrategyRead | null>(null)
let releasePageRefresh: (() => void) | null = null

const form = reactive({
  name: '',
  description: '',
  template: 'dual_ma',
  symbol: '',
  tags: [] as string[],
})

const markets: Array<{ label: string; value: MarketKey }> = [
  { label: 'A 股', value: 'a_share' },
  { label: '期货', value: 'futures' },
  { label: '贵金属', value: 'metals' },
  { label: '外汇', value: 'forex' },
  { label: '美股', value: 'us_stock' },
  { label: '港股', value: 'hk_stock' },
]

const statusOptions = [
  { label: '草稿', value: 'draft' },
  { label: '运行中', value: 'running' },
  { label: '已停止', value: 'stopped' },
  { label: '异常', value: 'error' },
]

const selectedTemplate = computed(() => store.templates.find((item) => item.key === form.template))

const statusTone: Record<string, 'success' | 'info' | 'warning' | 'danger'> = {
  running: 'success',
  draft: 'info',
  stopped: 'warning',
  error: 'danger',
  archived: 'info',
}

function marketLabel(value: string): string {
  return markets.find((item) => item.value === value)?.label ?? value
}

async function openCreate() {
  await store.loadTemplates()
  form.name = ''
  form.description = ''
  form.template = store.templates[0]?.key ?? 'dual_ma'
  form.symbol = ''
  form.tags = []
  createVisible.value = true
}

watch(selectedTemplate, (template) => {
  if (template && !form.symbol) form.symbol = template.symbol
})

async function submitCreate() {
  if (!form.name.trim()) {
    ElMessage.warning('请填写策略名称')
    return
  }
  submitting.value = true
  try {
    const created = await store.create({
      name: form.name.trim(),
      description: form.description,
      template: form.template,
      symbol: form.symbol || selectedTemplate.value?.symbol,
      tags: form.tags,
    })
    createVisible.value = false
    ElMessage.success('策略已创建')
    await router.push(`/strategies/${created.id}/panel`)
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '创建失败')
  } finally {
    submitting.value = false
  }
}

async function openVersions(item: StrategyRead) {
  activeStrategy.value = item
  await store.loadDetail(item.id)
  drawerVisible.value = true
}

async function doAction(item: StrategyRead, action: 'start' | 'stop' | 'archive' | 'restore') {
  try {
    await store.action(item.id, action)
    const text = { start: '已启动', stop: '已停止', archive: '已归档', restore: '已恢复' }[action]
    ElMessage.success(text)
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '操作失败')
  }
}

async function remove(item: StrategyRead) {
  try {
    await ElMessageBox.confirm(`确认删除策略「${item.name}」？该操作不可撤销。`, '删除确认', { type: 'warning' })
    await store.remove(item.id)
    ElMessage.success('已删除')
  } catch (error) {
    if (error !== 'cancel') ElMessage.error((error as { message?: string }).message ?? '删除失败')
  }
}

function gotoBacktest(item: StrategyRead) {
  void router.push({ path: '/backtests', query: { strategy_id: String(item.id) } })
}

onMounted(async () => {
  releasePageRefresh = registerPageRefresh(() => store.loadList())
  await store.loadTemplates()
  await store.loadList()
  if (route.meta.create) await openCreate()
})

onUnmounted(() => releasePageRefresh?.())
</script>

<template>
  <div class="manage page-stack">
    <div class="toolbar">
      <el-input
        v-model="store.filters.keyword"
        placeholder="搜索策略名称 / 描述"
        clearable
        style="width: 240px"
        @keyup.enter="store.loadList()"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-select v-model="store.filters.market" aria-label="市场筛选" placeholder="全部市场" clearable style="width: 140px">
        <el-option v-for="item in markets" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-select v-model="store.filters.status" aria-label="状态筛选" placeholder="全部状态" clearable style="width: 140px">
        <el-option v-for="item in statusOptions" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-checkbox v-model="store.filters.includeArchived" @change="store.loadList()">包含已归档</el-checkbox>
      <el-button :loading="store.loading" @click="store.loadList()">查询</el-button>
      <el-button type="primary" @click="openCreate">
        <el-icon><Plus /></el-icon>新建策略
      </el-button>
    </div>

    <el-alert
      v-if="store.error"
      type="error"
      :closable="false"
      show-icon
      :title="store.error"
    >
      <el-button size="small" @click="store.loadList()">重试</el-button>
    </el-alert>

    <el-card shadow="never">
      <el-table v-loading="store.loading" :data="store.items" style="width: 100%">
        <el-table-column prop="name" label="策略名称" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <el-link type="primary" @click="router.push(`/strategies/${row.id}/panel`)">{{ row.name }}</el-link>
            <div class="desc">{{ row.description }}</div>
          </template>
        </el-table-column>
        <el-table-column label="市场" width="100" align="center">
          <template #default="{ row }">{{ marketLabel(row.market) }}</template>
        </el-table-column>
        <el-table-column prop="symbol" label="标的" width="110" />
        <el-table-column prop="period" label="周期" width="80" align="center" />
        <el-table-column label="状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTone[row.status] ?? 'info'" effect="dark">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="版本" width="90" align="center">
          <template #default="{ row }">
            <el-link @click="openVersions(row)">v{{ row.latest_version }}</el-link>
          </template>
        </el-table-column>
        <el-table-column label="标签" min-width="140">
          <template #default="{ row }">
            <el-tag v-for="tag in row.tags" :key="tag" size="small" effect="plain" class="tag">{{ tag }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="updated_at" label="更新时间" width="170">
          <template #default="{ row }">{{ dateTime(row.updated_at) || '--' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="260" fixed="right" align="center">
          <template #default="{ row }">
            <el-button size="small" link @click="gotoBacktest(row)">回测</el-button>
            <el-button
              v-if="row.status !== 'running'"
              size="small"
              link
              type="success"
              @click="doAction(row, 'start')"
            >
              启动
            </el-button>
            <el-button v-else size="small" link type="warning" @click="doAction(row, 'stop')">停止</el-button>
            <el-button size="small" link @click="doAction(row, row.archived ? 'restore' : 'archive')">
              {{ row.archived ? '恢复' : '归档' }}
            </el-button>
            <el-button size="small" link type="danger" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!store.items.length && !store.loading" description="暂无策略，点击右上角「新建策略」开始" />
    </el-card>

    <el-dialog
      v-model="createVisible"
      title="新建策略"
      width="min(620px, calc(100vw - 24px))"
    >
      <el-form label-width="90px">
        <el-form-item label="策略名称" required>
          <el-input v-model="form.name" placeholder="例如：双均线-平安银行日线" />
        </el-form-item>
        <el-form-item label="基于模板">
          <div class="templates">
            <div
              v-for="template in store.templates"
              :key="template.key"
              class="template"
              :class="{ active: form.template === template.key }"
              @click="form.template = template.key"
            >
              <strong>{{ template.name }}</strong>
              <span>{{ template.description }}</span>
              <div class="template-meta">
                <el-tag size="small" effect="plain" type="info">TA-Lib 指标</el-tag>
                <el-tag v-for="tag in template.tags" :key="tag" size="small" effect="plain">{{ tag }}</el-tag>
              </div>
            </div>
          </div>
        </el-form-item>
        <el-form-item label="标的代码">
          <SymbolSearch
            :market="selectedTemplate?.market ?? null"
            :model-value="form.symbol"
            :placeholder="selectedTemplate?.symbol ? `留空使用模板默认 ${selectedTemplate.symbol}` : '搜索代码 / 名称'"
            width="100%"
            @update:model-value="(value: string) => (form.symbol = value)"
          />
        </el-form-item>
        <el-form-item label="标签">
          <el-select v-model="form.tags" multiple filterable allow-create default-first-option style="width: 100%">
            <el-option v-for="tag in selectedTemplate?.tags ?? []" :key="tag" :label="tag" :value="tag" />
          </el-select>
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="2" :placeholder="selectedTemplate?.description" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitCreate">创建并进入面板</el-button>
      </template>
    </el-dialog>

    <el-drawer
      v-model="drawerVisible"
      :title="`${activeStrategy?.name ?? ''} · 版本历史`"
      size="min(480px, 100vw)"
    >
      <el-timeline>
        <el-timeline-item
          v-for="version in store.current?.versions ?? []"
          :key="version.version_no"
          :timestamp="dateTime(version.created_at)"
          placement="top"
          type="primary"
        >
          <div class="version">
            <div class="version-head">
              <strong>v{{ version.version_no }}</strong>
              <span class="note">{{ version.note }}</span>
              <el-button size="small" link type="primary" @click="store.rollback(activeStrategy!.id, version.version_no)">
                回滚
              </el-button>
            </div>
            <pre class="code">{{ version.code.slice(0, 240) }}{{ version.code.length > 240 ? ' …' : '' }}</pre>
          </div>
        </el-timeline-item>
      </el-timeline>
      <el-empty v-if="!store.current?.versions?.length" description="暂无版本" />
    </el-drawer>
  </div>
</template>

<style scoped>
.manage {
  display: flex;
  flex-direction: column;
}

.toolbar {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
  padding: 8px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
}

.desc {
  color: var(--qp-muted);
  font-size: 12px;
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tag {
  margin-right: 4px;
}

.templates {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px;
  width: 100%;
}

.template {
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  padding: 10px 12px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 6px;
  transition:
    background-color var(--qp-duration-fast) var(--qp-ease-out),
    border-color var(--qp-duration-fast) var(--qp-ease-out);
  background: var(--qp-panel-2);
}

.template:hover {
  border-color: var(--qp-accent);
}

.template.active {
  border-color: var(--qp-accent);
  background: var(--qp-accent-bg);
}

.template span {
  font-size: 12px;
  color: var(--qp-muted);
  line-height: 1.5;
}

.template-meta {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}

.version {
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  padding: 10px 12px;
  background: var(--qp-panel-2);
}

.version-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.note {
  color: var(--qp-muted);
  font-size: 12px;
}

.version-head .el-button {
  margin-left: auto;
}

.code {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--qp-muted);
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 96px;
  overflow: hidden;
}

@media (max-width: 700px) {
  .toolbar :deep(.el-input),
  .toolbar :deep(.el-select) {
    width: 100% !important;
  }

  .templates {
    grid-template-columns: 1fr;
  }
}
</style>
