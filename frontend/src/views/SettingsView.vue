<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { dataApi } from '@/api'
import SystemDiagnosticsCard from '@/components/SystemDiagnosticsCard.vue'
import { useAppStore } from '@/stores/app'
import { useSettingsStore } from '@/stores/settings'
import { useSignalBoxStore } from '@/stores/signalBox'
import { registerPageRefresh } from '@/utils/pageRefresh'
import type {
  DataSourceMarketRoute,
  LlmProviderPreset,
  ProviderInfo,
  ProviderOverview,
  SettingsField,
  SettingsGroup,
  SettingsTestResult,
  SettingsTestTarget,
} from '@/types'

const app = useAppStore()
const store = useSettingsStore()
const signalBox = useSignalBoxStore()

const drafts = reactive<Record<string, any>>({})
const original = reactive<Record<string, any>>({})
const testResults = reactive<Record<string, SettingsTestResult>>({})
const fallbackDatasource = ref<ProviderOverview | null>(null)
const saving = ref(false)
const activeSection = ref('datasource')
let releasePageRefresh: (() => void) | null = null

const appVersion = computed(() => app.systemInfo?.version ?? '0.2.0')
const groups = computed(() => store.view?.groups ?? [])
const activeGroup = computed(() => groups.value.find((group) => group.key === activeSection.value))
const security = computed(() => store.view?.security)
const llm = computed(() => store.view?.llm)
const llmProviders = computed<LlmProviderPreset[]>(() => store.view?.llm_providers ?? [])
const datasourceOverview = computed(() => store.view?.datasource ?? fallbackDatasource.value)
const datasourceProviders = computed<ProviderInfo[]>(() => datasourceOverview.value?.providers ?? [])
const marketRoutes = computed<DataSourceMarketRoute[]>(() => datasourceOverview.value?.markets ?? [])
const activeProvider = computed<LlmProviderPreset | null>(
  () => llmProviders.value.find((item) => item.id === drafts['llm.provider']) ?? null,
)
const modelSuggestions = computed(() => activeProvider.value?.models ?? [])

const MARKET_SHORT_LABELS: Record<string, string> = {
  a_share: 'A股',
  futures: '期货',
  metals: '贵金属',
  forex: '外汇',
  us_stock: '美股',
  hk_stock: '港股',
}

const SOURCE_LABELS: Record<string, string> = {
  inherit: '跟随全局',
  auto: '智能自动',
  akshare: 'AkShare',
  fuyao: 'Fuyao · 同花顺',
  oanda: 'OANDA',
  polygon: 'Polygon.io',
  ib: 'IB',
  local: '本地库',
  sim: '模拟',
}

const ENUM_CHOICE_LABELS: Record<string, Record<string, string>> = {
  'data.mode': {
    live: '真实行情 (live)',
    auto: '真实优先 · 失败降级模拟 (auto)',
    sim: '仅离线模拟 (sim)',
  },
  'akshare.prefer': {
    auto: '自动择优 (auto)',
    em: '东方财富优先 (em)',
    sina: '新浪优先 (sina)',
  },
  'oanda.env': {
    practice: '模拟环境 (practice)',
    live: '实盘环境 (live)',
  },
}

const datasourceCards = computed(() => {
  const autoCard = {
    key: 'auto',
    label: '智能自动路由',
    badge: '推荐',
    description: '按市场自动择优（已配置第三方增强源优先，内置 AkShare 免费通道兜底）。',
    available: true,
    reason: '默认统一调度策略',
    markets: ['a_share', 'futures', 'metals', 'forex', 'us_stock', 'hk_stock'],
    testable: false,
  }
  const providerCards = datasourceProviders.value.map((item) => ({
    key: item.key,
    label: item.label || SOURCE_LABELS[item.key] || item.key,
    badge: item.badge || (item.builtin ? '内置免费' : '增强源'),
    description: item.description || item.reason,
    available: item.available,
    reason: item.reason,
    markets: item.markets,
    testable: true,
  }))
  return [autoCard, ...providerCards]
})

function choiceLabel(field: SettingsField, choice: unknown): string {
  const key = String(choice)
  if (field.key.startsWith('datasource.market.') || field.key === 'datasource.primary') {
    return SOURCE_LABELS[key] ?? key
  }
  return ENUM_CHOICE_LABELS[field.key]?.[key] ?? key
}

function marketSourceChoices(market: string): string[] {
  const field = store.fields.find((item) => item.key === `datasource.market.${market}`)
  if (field?.choices?.length) return field.choices.map((item) => String(item))
  return ['inherit', 'auto', 'akshare']
}

const knownFieldKeys = computed(() => new Set(store.fields.map((field) => field.key)))
const supportsDatasourceRouting = computed(() => knownFieldKeys.value.has('datasource.primary'))

function selectPrimarySource(key: string) {
  if (!supportsDatasourceRouting.value) {
    ElMessage.warning('请先重启后端服务，再切换统一行情数据源路由')
    return
  }
  drafts['datasource.primary'] = key
}

function setMarketSource(market: string, value: string) {
  const fieldKey = `datasource.market.${market}`
  if (!knownFieldKeys.value.has(fieldKey)) {
    ElMessage.warning('请先重启后端服务，再保存分市场数据源覆盖')
    return
  }
  drafts[fieldKey] = value
}

function setDatasourceFallback(value: boolean) {
  if (!knownFieldKeys.value.has('datasource.fallback')) {
    ElMessage.warning('请先重启后端服务，再修改异常降级开关')
    return
  }
  drafts['datasource.fallback'] = value
}

function visibleSectionsFor(group: SettingsGroup): SettingsSection[] {
  const list = sectionsFor(group)
  if (group.key === 'datasource') {
    return list.filter(
      (section) =>
        section.key !== '统一行情数据源路由' && section.key !== '分市场数据源覆盖',
    )
  }
  return list
}

const testLabels: Record<SettingsTestTarget, string> = {
  akshare: 'akshare',
  oanda: 'OANDA',
  polygon: 'Polygon',
  fuyao: 'Fuyao',
  ib: 'IB',
  llm: '大模型',
  email: '邮件',
  feishu: '飞书',
  wecom: '企业微信',
} as Record<SettingsTestTarget, string>

function normalize(field: SettingsField): string | number | boolean {
  const raw = field.value === null || field.value === undefined ? field.default : field.value
  if (field.kind === 'bool') return Boolean(raw)
  if (field.kind === 'int' || field.kind === 'float') {
    const num = Number(raw)
    return Number.isFinite(num) ? num : 0
  }
  return raw === null || raw === undefined ? '' : String(raw)
}

function syncDrafts() {
  for (const key of Object.keys(drafts)) delete drafts[key]
  for (const key of Object.keys(original)) delete original[key]
  for (const group of groups.value) {
    for (const field of group.fields) {
      drafts[field.key] = normalize(field)
      original[field.key] = normalize(field)
    }
  }
}

const dirtyKeys = computed(() =>
  Object.keys(drafts).filter(
    (key) => knownFieldKeys.value.has(key) && drafts[key] !== original[key],
  ),
)

function dirtyCount(group: SettingsGroup): number {
  return group.fields.filter((field) => dirtyKeys.value.includes(field.key)).length
}

function configuredCount(group: SettingsGroup): number {
  return group.fields.filter((field) => field.configured || field.kind === 'bool').length
}

interface SettingsSection {
  key: string
  label: string
  fields: SettingsField[]
}

function sectionsFor(group: SettingsGroup): SettingsSection[] {
  const sections = new Map<string, SettingsSection>()
  for (const field of group.fields) {
    const key = field.section || '__default__'
    const current = sections.get(key) ?? {
      key,
      label: field.section || '配置项',
      fields: [],
    }
    current.fields.push(field)
    sections.set(key, current)
  }
  return [...sections.values()]
}

function testTargets(section: SettingsSection): SettingsTestTarget[] {
  const targets = new Set<SettingsTestTarget>()
  for (const field of section.fields) {
    if (field.provider) targets.add(field.provider as SettingsTestTarget)
  }
  return [...targets]
}

function sourceTag(field: SettingsField): { text: string; type: 'success' | 'info' | 'warning' } {
  if (dirtyKeys.value.includes(field.key)) return { text: '未保存', type: 'warning' }
  if (field.source === 'stored') return { text: '已保存', type: 'success' }
  if (field.source === 'env') return { text: '环境变量', type: 'info' }
  return { text: '默认值', type: 'info' }
}

function clearField(field: SettingsField) {
  drafts[field.key] = field.kind === 'bool' ? false : ''
}

function selectSection(key: string) {
  activeSection.value = key
}

function selectProvider(provider: LlmProviderPreset) {
  drafts['llm.provider'] = provider.id
  if (provider.base_url) drafts['llm.base_url'] = provider.base_url
  if (provider.models.length) drafts['llm.model'] = provider.models[0]
}

function handleProviderChange(providerId: string) {
  const provider = llmProviders.value.find((item) => item.id === providerId)
  if (provider) selectProvider(provider)
}

async function save() {
  if (!dirtyKeys.value.length) {
    ElMessage.info('没有需要保存的改动')
    return
  }
  const values: Record<string, unknown> = {}
  for (const key of dirtyKeys.value) values[key] = drafts[key]
  saving.value = true
  try {
    await store.save(values, [])
    syncDrafts()
    void app.refresh()
    ElMessage.success('配置已加密保存并立即生效')
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '保存失败')
  } finally {
    saving.value = false
  }
}

async function reload() {
  if (dirtyKeys.value.length) {
    try {
      await ElMessageBox.confirm('存在未保存的改动，重新加载会丢弃它们，是否继续？', '提示', {
        type: 'warning',
      })
    } catch {
      return
    }
  }
  await store.load()
  await loadFallbackDatasource()
  if (!groups.value.some((group) => group.key === activeSection.value)) {
    activeSection.value = groups.value[0]?.key ?? 'security'
  }
  syncDrafts()
}

async function runTest(target: SettingsTestTarget) {
  if (dirtyKeys.value.length) {
    ElMessage.warning('请先保存配置，再执行连通性测试')
    return
  }
  try {
    const result = await store.test(target)
    testResults[target] = result
    if (result.ok) ElMessage.success(result.message)
    else ElMessage.error(result.message)
  } catch (error) {
    ElMessage.error((error as { message?: string }).message ?? '测试失败')
  }
}

async function loadFallbackDatasource() {
  if (store.view?.datasource?.providers?.length) return
  try {
    fallbackDatasource.value = await dataApi.providers()
  } catch {
    fallbackDatasource.value = null
  }
}

onMounted(async () => {
  releasePageRefresh = registerPageRefresh(async () => {
    if (dirtyKeys.value.length) throw new Error('设置页有未保存改动，请先保存')
    await store.load()
    await loadFallbackDatasource()
    syncDrafts()
  })
  await store.load()
  await loadFallbackDatasource()
  activeSection.value = groups.value[0]?.key ?? 'security'
  syncDrafts()
})

onUnmounted(() => releasePageRefresh?.())
</script>

<template>
  <div class="settings-page" v-loading="store.loading">
    <el-alert
      v-if="store.error"
      type="error"
      :closable="false"
      show-icon
      :title="store.error"
      class="settings-error"
    >
      <el-button size="small" @click="reload">重试</el-button>
    </el-alert>

    <header class="settings-header">
      <section class="settings-toolbar">
        <div class="toolbar-copy">
          <div class="toolbar-sub">
            数据源、模型、策略与信号推送统一配置；敏感字段加密保存，保存后立即生效。
          </div>
        </div>
        <div class="hero-actions">
          <span class="source-chip">v{{ appVersion }}</span>
          <el-tag v-if="llm" :type="llm.configured ? 'success' : 'warning'" effect="plain" size="small">
            大模型{{ llm.configured ? '已配置' : '未配置' }}
          </el-tag>
          <el-button size="small" :loading="store.loading" @click="reload">重新加载</el-button>
          <el-button
            size="small"
            type="primary"
            :loading="saving || store.saving"
            :disabled="!dirtyKeys.length"
            @click="save"
          >
            保存并生效{{ dirtyKeys.length ? `（${dirtyKeys.length}）` : '' }}
          </el-button>
        </div>
      </section>

      <nav class="settings-tabs" aria-label="配置分区">
        <button
          v-for="group in groups"
          :key="group.key"
          type="button"
          class="settings-tab-item"
          :class="{ active: activeSection === group.key }"
          @click="selectSection(group.key)"
        >
          <span class="nav-label">{{ group.label }}</span>
          <span class="nav-meta">
            <span v-if="dirtyCount(group)" class="dirty-dot">{{ dirtyCount(group) }}</span>
            <span v-else>{{ configuredCount(group) }}</span>
          </span>
        </button>
        <button
          type="button"
          class="settings-tab-item"
          :class="{ active: activeSection === 'security' }"
          @click="selectSection('security')"
        >
          <span class="nav-label">安全存储与关于</span>
          <span class="nav-meta mono">v{{ appVersion }}</span>
        </button>
      </nav>
    </header>

    <main class="settings-content">
        <el-card v-if="activeGroup" shadow="never" class="settings-card">
          <template #header>
            <div class="group-head">
              <div>
                <div class="group-title">{{ activeGroup.label }}</div>
                <div class="group-desc">{{ activeGroup.description }}</div>
              </div>
              <el-tag v-if="dirtyCount(activeGroup)" type="warning" effect="plain" size="small">
                {{ dirtyCount(activeGroup) }} 项待保存
              </el-tag>
            </div>
          </template>

          <section v-if="activeGroup.key === 'datasource'" class="datasource-hub">
            <el-alert
              v-if="!supportsDatasourceRouting"
              type="warning"
              :closable="false"
              show-icon
              class="routing-restart-alert"
              title="当前运行的后端进程尚未加载新版数据源路由配置，请重启后端服务后即可切换并保存主数据源与分市场覆盖（其它已有配置项仍可正常保存）。"
            />
            <div class="provider-head">
              <div>
                <div class="section-title">
                  统一行情数据源选择
                  <span class="section-note">实时报价、K 线、盘口、自选、同步与回测共用同一路由</span>
                </div>
                <div class="group-desc">
                  选择全局主数据源，或在下方的分市场矩阵中按市场精细覆盖；保存后立即清空旧缓存并热切换。
                </div>
              </div>
              <div class="datasource-meta-controls">
                <el-tag v-if="datasourceOverview" size="small" effect="plain" type="info">
                  模式 {{ datasourceOverview.data_mode.toUpperCase() }}
                </el-tag>
                <label class="fallback-toggle">
                  <span>异常自动降级</span>
                  <el-switch
                    :model-value="Boolean(drafts['datasource.fallback'] ?? true)"
                    size="small"
                    :disabled="!supportsDatasourceRouting"
                    @change="(val: string | number | boolean) => setDatasourceFallback(Boolean(val))"
                  />
                </label>
              </div>
            </div>

            <div class="datasource-grid">
              <div
                v-for="card in datasourceCards"
                :key="card.key"
                class="provider-card datasource-card"
                :class="{
                  active: (drafts['datasource.primary'] || 'auto') === card.key,
                  unavailable: !card.available,
                }"
                role="button"
                tabindex="0"
                @click="selectPrimarySource(card.key)"
                @keydown.enter.prevent="selectPrimarySource(card.key)"
                @keydown.space.prevent="selectPrimarySource(card.key)"
              >
                <div class="provider-card-head">
                  <span class="ds-title">
                    <span class="status-dot" :class="card.available ? 'success' : 'warning'" />
                    <strong>{{ card.label }}</strong>
                  </span>
                  <el-tag size="small" effect="plain" :type="card.available ? 'primary' : 'info'">
                    {{ card.badge }}
                  </el-tag>
                </div>
                <span class="provider-desc">{{ card.description }}</span>
                <div class="ds-markets">
                  <span v-for="mkt in card.markets" :key="mkt" class="ds-market-chip">
                    {{ MARKET_SHORT_LABELS[mkt] ?? mkt }}
                  </span>
                </div>
                <div class="ds-footer">
                  <span class="ds-reason" :class="{ ok: card.available }">
                    {{ card.available ? '通道就绪' : card.reason }}
                  </span>
                  <div v-if="card.testable" class="ds-test-wrap" @click.stop>
                    <span
                      v-if="testResults[card.key]"
                      class="ds-latency mono"
                      :class="testResults[card.key].ok ? 'ok' : 'fail'"
                    >
                      {{ testResults[card.key].ok ? `${Math.round(testResults[card.key].elapsed_ms)}ms` : '失败' }}
                    </span>
                    <el-button
                      size="small"
                      link
                      type="primary"
                      :loading="store.testing === card.key"
                      @click="runTest(card.key as SettingsTestTarget)"
                    >
                      测速
                    </el-button>
                  </div>
                </div>
              </div>
            </div>

            <div v-if="marketRoutes.length" class="routing-matrix">
              <div class="routing-head">
                <div>
                  <div class="section-title">分市场统一拉取路由矩阵</div>
                  <div class="group-desc">
                    可单独覆盖某一市场的主数据源；右侧实时展示当前生效的远程行情链与历史 K 线链。
                  </div>
                </div>
                <el-tag size="small" effect="plain" type="success">
                  当前全局：{{ SOURCE_LABELS[drafts['datasource.primary'] || 'auto'] ?? drafts['datasource.primary'] }}
                </el-tag>
              </div>
              <div class="table-scroll">
                <table class="route-table">
                  <thead>
                    <tr>
                      <th>市场</th>
                      <th>数据源选择</th>
                      <th>当前生效主源</th>
                      <th>行情 / 快照链路</th>
                      <th>历史 K 线链路</th>
                      <th>状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="route in marketRoutes" :key="route.market">
                      <td class="route-market">
                        <strong>{{ route.name }}</strong>
                        <span class="mono muted">{{ route.market }}</span>
                      </td>
                      <td class="route-select">
                        <el-select
                          :model-value="String(drafts[`datasource.market.${route.market}`] || route.override_source || 'inherit')"
                          size="small"
                          :disabled="!knownFieldKeys.has(`datasource.market.${route.market}`)"
                          style="width: 156px"
                          @update:model-value="(val: string) => setMarketSource(route.market, val)"
                        >
                          <el-option
                            v-for="choice in marketSourceChoices(route.market)"
                            :key="choice"
                            :label="SOURCE_LABELS[choice] ?? choice"
                            :value="choice"
                          />
                        </el-select>
                      </td>
                      <td>
                        <span class="code-badge">{{ SOURCE_LABELS[route.effective_source] ?? route.effective_source ?? route.adapter }}</span>
                      </td>
                      <td class="route-chain">
                        <span
                          v-for="(node, idx) in route.chains.quote || []"
                          :key="`q-${route.market}-${node}-${idx}`"
                          class="chain-node"
                        >
                          <span class="source-chip">{{ SOURCE_LABELS[node] ?? node }}</span>
                          <span v-if="idx < (route.chains.quote?.length ?? 0) - 1" class="chain-arrow">→</span>
                        </span>
                        <span v-if="!(route.chains.quote?.length)" class="muted">--</span>
                      </td>
                      <td class="route-chain">
                        <span
                          v-for="(node, idx) in route.chains.kline || []"
                          :key="`k-${route.market}-${node}-${idx}`"
                          class="chain-node"
                        >
                          <span class="source-chip">{{ SOURCE_LABELS[node] ?? node }}</span>
                          <span v-if="idx < (route.chains.kline?.length ?? 0) - 1" class="chain-arrow">→</span>
                        </span>
                        <span v-if="!(route.chains.kline?.length)" class="muted">--</span>
                      </td>
                      <td>
                        <el-tag
                          size="small"
                          effect="plain"
                          :type="route.degraded ? 'warning' : 'success'"
                        >
                          {{ route.degraded ? '已降级' : '正常' }}
                        </el-tag>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <SystemDiagnosticsCard />
          </section>

          <section v-if="activeGroup.key === 'llm'" class="provider-section">
            <div class="provider-head">
              <div>
                <div class="section-title">模型服务提供商</div>
                <div class="group-desc">
                  选择预设会自动填入兼容地址和常用模型；Base URL 始终可编辑。
                </div>
              </div>
            </div>
            <div class="provider-picker">
              <span class="provider-picker-label">服务商</span>
              <el-select
                v-model="drafts['llm.provider']"
                class="provider-select"
                filterable
                placeholder="选择模型服务提供商"
                @change="handleProviderChange"
              >
                <el-option
                  v-for="provider in llmProviders"
                  :key="provider.id"
                  :label="provider.label"
                  :value="provider.id"
                >
                  <span class="provider-option">
                    <span class="provider-option-label">{{ provider.label }}</span>
                    <el-tag v-if="provider.badge" size="small" effect="plain" type="info">
                      {{ provider.badge }}
                    </el-tag>
                  </span>
                </el-option>
              </el-select>
            </div>
            <div v-if="activeProvider" class="provider-detail">
              <div class="provider-detail-copy">
                <strong>{{ activeProvider.label }}</strong>
                <span>{{ activeProvider.description }}</span>
                <span v-if="activeProvider.models.length" class="provider-detail-models">
                  常用模型：{{ activeProvider.models.slice(0, 4).join(' · ') }}
                </span>
                <span v-if="!activeProvider.requires_api_key" class="provider-note">
                  本地服务可不填写 API Key。
                </span>
              </div>
              <div class="provider-links">
                <a v-if="activeProvider.docs_url" :href="activeProvider.docs_url" target="_blank" rel="noreferrer">
                  <el-icon><Document /></el-icon>接入文档
                </a>
                <a v-if="activeProvider.api_key_url" :href="activeProvider.api_key_url" target="_blank" rel="noreferrer">
                  <el-icon><Key /></el-icon>获取 API Key
                </a>
              </div>
            </div>
          </section>

          <section
            v-for="section in visibleSectionsFor(activeGroup)"
            :key="section.key"
            class="settings-section"
          >
            <div class="section-head">
              <div class="section-title">
                {{ section.label }}
                <span v-if="section.key === '__default__' && activeGroup.key === 'llm'" class="section-note">
                  Agent 策略生成
                </span>
              </div>
              <div class="section-actions">
                <el-button
                  v-if="section.key === '本地信号盒子'"
                  size="small"
                  type="primary"
                  plain
                  @click="signalBox.setOpen(true)"
                >
                  打开信号盒子
                  <el-tag v-if="signalBox.unread" size="small" type="danger" effect="dark" class="box-badge">
                    {{ signalBox.unread }}
                  </el-tag>
                </el-button>
                <el-button
                  v-if="activeGroup.key === 'llm'"
                  size="small"
                  :loading="store.testing === 'llm'"
                  @click="runTest('llm')"
                >
                  测试连通
                </el-button>
                <el-button
                  v-for="target in testTargets(section)"
                  :key="target"
                  size="small"
                  :loading="store.testing === target"
                  @click="runTest(target)"
                >
                  测试{{ testLabels[target] ?? target }}
                </el-button>
                <el-tag
                  v-if="section.key !== '__default__' && testTargets(section).length"
                  size="small"
                  effect="plain"
                  :type="testTargets(section).some((target) => testResults[target]?.ok) ? 'success' : 'info'"
                >
                  {{ testTargets(section).some((target) => testResults[target]?.ok) ? '通道可用' : '可测试' }}
                </el-tag>
              </div>
            </div>

            <div class="fields">
              <div
                v-for="field in section.fields.filter((item) => item.key !== 'llm.provider')"
                :key="field.key"
                class="field"
              >
                <div class="field-head">
                  <span class="field-label">
                    {{ field.label }}
                    <el-icon v-if="field.secret" class="lock"><Lock /></el-icon>
                  </span>
                  <el-tag size="small" effect="plain" :type="sourceTag(field).type">
                    {{ sourceTag(field).text }}
                  </el-tag>
                </div>

                <div class="field-control">
                  <el-switch v-if="field.kind === 'bool'" v-model="drafts[field.key]" />

                  <el-select
                    v-else-if="field.kind === 'enum'"
                    v-model="drafts[field.key]"
                    style="width: 100%"
                  >
                    <el-option
                      v-for="choice in field.choices"
                      :key="String(choice)"
                      :label="choiceLabel(field, choice)"
                      :value="choice"
                    />
                  </el-select>

                  <el-date-picker
                    v-else-if="field.kind === 'date'"
                    v-model="drafts[field.key]"
                    type="date"
                    value-format="YYYY-MM-DD"
                    :placeholder="field.placeholder || '留空表示上市以来'"
                    clearable
                    style="width: 100%"
                  />

                  <el-input-number
                    v-else-if="field.kind === 'int' || field.kind === 'float'"
                    v-model="drafts[field.key]"
                    :precision="field.kind === 'int' ? 0 : 2"
                    :step="field.kind === 'int' ? 1 : 0.1"
                    style="width: 100%"
                  />

                  <el-select
                    v-else-if="field.key === 'llm.model'"
                    v-model="drafts[field.key]"
                    filterable
                    allow-create
                    default-first-option
                    clearable
                    style="width: 100%"
                    :placeholder="field.placeholder || '选择或输入模型 ID'"
                  >
                    <el-option
                      v-for="model in modelSuggestions"
                      :key="model"
                      :label="model"
                      :value="model"
                    />
                  </el-select>

                  <el-input
                    v-else
                    v-model="drafts[field.key]"
                    :type="field.secret ? 'password' : 'text'"
                    :show-password="field.secret"
                    :placeholder="field.placeholder || (field.secret ? '留空表示未配置' : '')"
                    clearable
                  />

                  <el-button v-if="field.kind !== 'bool'" link class="clear-btn" @click="clearField(field)">
                    清除
                  </el-button>
                </div>

                <div v-if="field.description" class="field-desc">{{ field.description }}</div>
                <div v-if="field.secret && field.configured && field.value" class="field-mask">
                  当前已保存：<span class="mono">{{ field.value }}</span>
                </div>
              </div>
            </div>
          </section>
        </el-card>

        <el-card v-else shadow="never" class="settings-card security-card">
          <template #header>
            <div class="group-head">
              <div>
                <div class="group-title">安全存储与系统版本</div>
                <div class="group-desc">平台版本信息与敏感凭据加密机制说明。</div>
              </div>
              <div class="hero-actions">
                <span class="code-badge">v{{ appVersion }}</span>
                <el-tag type="success" effect="plain" size="small">Fernet</el-tag>
              </div>
            </div>
          </template>
          <div class="security-meta">
            <div><span>系统版本</span><strong class="mono">v{{ appVersion }}</strong></div>
            <div><span>数据模式</span><strong class="mono">{{ app.dataMode }}</strong></div>
            <div><span>主行情源</span><strong>{{ app.primaryDataSourceLabel }}</strong></div>
            <template v-if="security">
              <div><span>加密方式</span><strong>{{ security.encryption }}</strong></div>
              <div>
                <span>主密钥来源</span>
                <strong>{{ security.key_source === 'env' ? '环境变量 QUANT_SECRET_KEY' : '本地密钥文件' }}</strong>
              </div>
              <div><span>配置文件</span><strong class="mono">{{ security.settings_file }}</strong></div>
            </template>
          </div>
          <ul class="notes">
            <li>API Key、SMTP 密码、群机器人 Key / Webhook、签名 Secret 和发布 API Token 均加密落盘。</li>
            <li>接口只回显掩码，从不下发明文凭据。</li>
            <li>保存后写入全局配置并清理相关缓存，无需重启服务。</li>
            <li>启用推送前必须配置发布 API Token；外部调用需携带 Bearer Token。</li>
            <li>生产环境建议使用 KMS 或系统钥匙串托管主密钥。</li>
          </ul>
        </el-card>
      </main>
  </div>
</template>

<style scoped>
.settings-page {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: calc(100dvh - 52px - 40px);
  min-height: 480px;
  margin: 0;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel);
}

.settings-error {
  flex: 0 0 auto;
  border-radius: 0;
  border-inline: 0;
  border-top: 0;
}

.settings-header {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel);
}

.settings-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-2);
}

.toolbar-copy {
  min-width: 0;
}

.toolbar-sub {
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--qp-muted);
}

.hero-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.settings-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 6px 10px;
  overflow-x: auto;
  background: var(--qp-panel);
  scrollbar-width: thin;
}

.settings-tab-item {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  flex: 0 0 auto;
  height: 32px;
  padding: 0 11px;
  border: 1px solid transparent;
  border-radius: var(--qp-radius-sm);
  background: transparent;
  color: var(--qp-text-2);
  font: inherit;
  font-size: 12.5px;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background-color var(--qp-duration-fast) var(--qp-ease-out),
    border-color var(--qp-duration-fast) var(--qp-ease-out),
    color var(--qp-duration-fast) var(--qp-ease-out);
}

.settings-tab-item:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.settings-tab-item.active {
  border-color: var(--qp-accent-border);
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
  font-weight: 600;
}

.nav-label {
  min-width: 0;
  white-space: nowrap;
}

.nav-meta {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--qp-muted);
}

.dirty-dot {
  display: inline-grid;
  min-width: 17px;
  height: 17px;
  place-items: center;
  padding: 0 4px;
  border-radius: var(--qp-radius-sm);
  background: var(--el-color-warning);
  color: #111722;
  font-weight: 700;
}

.settings-content {
  flex: 1;
  min-height: 0;
  width: 100%;
  min-width: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.settings-card {
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.group-head,
.section-head,
.field-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.group-title {
  font-size: 14px;
  font-weight: 600;
}

.group-desc {
  margin-top: 3px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--qp-muted);
}

.settings-section {
  padding: 2px 0 18px;
}

.settings-section + .settings-section {
  padding-top: 18px;
  border-top: 1px solid var(--qp-border);
}

.settings-section:last-child {
  padding-bottom: 2px;
}

.provider-section,
.datasource-hub {
  padding: 2px 0 20px;
  margin-bottom: 18px;
  border-bottom: 1px solid var(--qp-border);
}

.routing-restart-alert {
  margin-bottom: 12px;
}

.datasource-meta-controls {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.fallback-toggle {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 3px 9px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-2);
  color: var(--qp-text-2);
  font-size: 12px;
}

.datasource-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
}

.datasource-card {
  min-height: 124px;
}

.datasource-card.unavailable:not(.active) {
  opacity: 0.78;
}

.ds-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.ds-markets {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.ds-market-chip {
  padding: 1px 6px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-xs);
  background: var(--qp-panel-3);
  color: var(--qp-muted);
  font-size: 11px;
  line-height: 1.4;
}

.ds-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: auto;
  padding-top: 6px;
  border-top: 1px dashed var(--qp-border);
}

.ds-reason {
  overflow: hidden;
  color: var(--qp-muted);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ds-reason.ok {
  color: var(--qp-success);
}

.ds-test-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}

.ds-latency {
  font-size: 11px;
}

.ds-latency.ok {
  color: var(--qp-success);
}

.ds-latency.fail {
  color: var(--qp-danger);
}

.routing-matrix {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--qp-border);
}

.routing-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.route-table {
  width: 100%;
  min-width: 680px;
  border-collapse: collapse;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  overflow: hidden;
  font-size: 12px;
}

.route-table th {
  height: 34px;
  padding: 0 10px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-2);
  color: var(--qp-muted);
  font-weight: 600;
  text-align: left;
}

.route-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel);
  vertical-align: middle;
}

.route-table tr:last-child td {
  border-bottom: 0;
}

.route-market {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.route-market strong {
  color: var(--qp-text);
  font-size: 12.5px;
}

.route-chain {
  white-space: nowrap;
}

.chain-node {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.chain-arrow {
  margin: 0 4px 0 1px;
  color: var(--qp-muted-2);
  font-size: 11px;
}

.provider-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.provider-picker {
  display: flex;
  align-items: center;
  gap: 10px;
}

.provider-picker-label {
  flex: 0 0 auto;
  color: var(--qp-muted);
  font-size: 12px;
}

.provider-select {
  flex: 0 1 420px;
  min-width: 240px;
  max-width: 420px;
}

.provider-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.provider-option-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.provider-card {
  display: flex;
  min-height: 106px;
  flex-direction: column;
  gap: 7px;
  padding: 11px 12px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel-2);
  color: inherit;
  text-align: left;
  cursor: pointer;
  transition:
    border-color 140ms ease,
    background-color 140ms ease,
    transform 140ms ease;
}

.provider-card:hover {
  border-color: var(--qp-accent-border);
  transform: translateY(-1px);
}

.provider-card.active {
  border-color: var(--qp-accent);
  background: var(--qp-accent-bg);
  box-shadow: inset 2px 0 0 var(--qp-accent);
}

.provider-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.provider-card-head strong {
  color: var(--qp-text);
  font-size: 12.5px;
}

.provider-desc {
  color: var(--qp-muted);
  font-size: var(--qp-font-caption);
  line-height: 1.5;
}

.provider-detail-models {
  font-family: var(--qp-font-data);
}

.provider-detail {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px dashed var(--qp-border);
  border-radius: var(--qp-radius-sm);
}

.provider-detail-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 3px;
}

.provider-detail-copy strong {
  color: var(--qp-text-2);
  font-size: 12px;
}

.provider-detail-copy span {
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  line-height: 1.5;
}

.provider-note {
  color: var(--qp-success) !important;
}

.provider-links {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 0 0 auto;
}

.provider-links a {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--qp-accent);
  font-size: var(--qp-font-caption);
  text-decoration: none;
}

.provider-links a:hover {
  text-decoration: underline;
}

.section-head {
  margin-bottom: 12px;
}

.section-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
}

.section-note {
  font-size: var(--qp-font-caption);
  font-weight: 400;
  color: var(--qp-muted);
}

.section-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.box-badge {
  margin-left: 6px;
}

.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr));
  gap: 12px 16px;
}

.field {
  min-width: 0;
}

.field-head {
  margin-bottom: 6px;
}

.field-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  color: var(--qp-text-2);
}

.lock {
  font-size: 12px;
  color: var(--qp-muted);
}

.field-control {
  display: flex;
  align-items: center;
  gap: 8px;
}

.clear-btn {
  flex: 0 0 auto;
  font-size: 12px;
  color: var(--qp-muted-2);
}

.field-desc,
.field-mask {
  margin-top: 5px;
  font-size: var(--qp-font-caption);
  line-height: 1.5;
  color: var(--qp-muted);
}

.security-meta {
  display: grid;
  gap: 8px;
  margin-bottom: 14px;
}

.security-meta > div {
  display: grid;
  grid-template-columns: 110px minmax(0, 1fr);
  gap: 12px;
  font-size: 12px;
}

.security-meta span {
  color: var(--qp-muted-2);
}

.security-meta strong {
  min-width: 0;
  overflow-wrap: anywhere;
  font-weight: 500;
}

.notes {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.85;
  color: var(--qp-muted);
}

@media (max-width: 880px) {
  .settings-page {
    height: auto;
    min-height: 0;
    overflow: visible;
  }

  .settings-content {
    overflow: visible;
  }
}

@media (max-width: 620px) {
  .settings-toolbar {
    align-items: flex-start;
    flex-direction: column;
  }

  .hero-actions {
    width: 100%;
  }

  .group-head,
  .section-head {
    align-items: flex-start;
    flex-direction: column;
  }

  .provider-detail {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
