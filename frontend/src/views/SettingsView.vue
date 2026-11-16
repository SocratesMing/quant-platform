<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useSettingsStore } from '@/stores/settings'
import type {
  LlmProviderPreset,
  SettingsField,
  SettingsGroup,
  SettingsTestResult,
  SettingsTestTarget,
} from '@/types'

const store = useSettingsStore()

const drafts = reactive<Record<string, any>>({})
const original = reactive<Record<string, any>>({})
const testResults = reactive<Record<string, SettingsTestResult>>({})
const saving = ref(false)
const activeSection = ref('datasource')

const groups = computed(() => store.view?.groups ?? [])
const activeGroup = computed(() => groups.value.find((group) => group.key === activeSection.value))
const security = computed(() => store.view?.security)
const llm = computed(() => store.view?.llm)
const llmProviders = computed<LlmProviderPreset[]>(() => store.view?.llm_providers ?? [])
const activeProvider = computed<LlmProviderPreset | null>(
  () => llmProviders.value.find((item) => item.id === drafts['llm.provider']) ?? null,
)
const modelSuggestions = computed(() => activeProvider.value?.models ?? [])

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
  for (const group of groups.value) {
    for (const field of group.fields) {
      drafts[field.key] = normalize(field)
      original[field.key] = normalize(field)
    }
  }
}

const dirtyKeys = computed(() =>
  Object.keys(drafts).filter((key) => drafts[key] !== original[key]),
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

onMounted(async () => {
  await store.load()
  activeSection.value = groups.value[0]?.key ?? 'security'
  syncDrafts()
})
</script>

<template>
  <div class="settings-page page-stack" v-loading="store.loading">
    <el-alert
      v-if="store.error"
      type="error"
      :closable="false"
      show-icon
      :title="store.error"
    >
      <el-button size="small" @click="reload">重试</el-button>
    </el-alert>

    <section class="settings-toolbar">
      <div class="toolbar-copy">
        <div class="toolbar-sub">
          数据源、模型、策略与信号推送统一配置；敏感字段加密保存，保存后立即生效。
        </div>
      </div>
      <div class="hero-actions">
        <el-tag v-if="llm" :type="llm.configured ? 'success' : 'warning'" effect="plain" size="small">
          大模型{{ llm.configured ? '已配置' : '未配置' }}
        </el-tag>
        <el-button :loading="store.loading" @click="reload">重新加载</el-button>
        <el-button
          type="primary"
          :loading="saving || store.saving"
          :disabled="!dirtyKeys.length"
          @click="save"
        >
          保存并生效{{ dirtyKeys.length ? `（${dirtyKeys.length}）` : '' }}
        </el-button>
      </div>
    </section>

    <div class="settings-shell">
      <nav class="settings-nav" aria-label="配置分区">
        <button
          v-for="group in groups"
          :key="group.key"
          type="button"
          class="settings-nav-item"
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
          class="settings-nav-item"
          :class="{ active: activeSection === 'security' }"
          @click="selectSection('security')"
        >
          <span class="nav-label">安全存储</span>
          <span class="nav-meta">凭据</span>
        </button>
      </nav>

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

          <section v-if="activeGroup.key === 'llm'" class="provider-section">
            <div class="provider-head">
              <div>
                <div class="section-title">模型服务提供商</div>
                <div class="group-desc">
                  选择预设会自动填入兼容地址和常用模型；Base URL 始终可编辑。
                </div>
              </div>
              <el-tag v-if="activeProvider" type="success" effect="plain" size="small">
                {{ activeProvider.label }}
              </el-tag>
            </div>
            <div class="provider-grid">
              <button
                v-for="provider in llmProviders"
                :key="provider.id"
                type="button"
                class="provider-card"
                :class="{ active: drafts['llm.provider'] === provider.id }"
                @click="selectProvider(provider)"
              >
                <span class="provider-card-head">
                  <strong>{{ provider.label }}</strong>
                  <el-tag v-if="provider.badge" size="small" effect="plain">{{ provider.badge }}</el-tag>
                </span>
                <span class="provider-desc">{{ provider.description }}</span>
                <span v-if="provider.models.length" class="provider-models">
                  {{ provider.models.slice(0, 3).join(' · ') }}
                </span>
                <span v-else class="provider-models">填写任意 OpenAI Chat Completions 兼容地址</span>
              </button>
            </div>
            <div v-if="activeProvider" class="provider-detail">
              <div class="provider-detail-copy">
                <strong>{{ activeProvider.label }}</strong>
                <span>{{ activeProvider.description }}</span>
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
            v-for="section in sectionsFor(activeGroup)"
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
                      :label="String(choice)"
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
                <div class="group-title">安全存储与生效机制</div>
                <div class="group-desc">凭据只在进程内存和加密配置文件中出现。</div>
              </div>
              <el-tag type="success" effect="plain" size="small">Fernet</el-tag>
            </div>
          </template>
          <div v-if="security" class="security-meta">
            <div><span>加密方式</span><strong>{{ security.encryption }}</strong></div>
            <div>
              <span>主密钥来源</span>
              <strong>{{ security.key_source === 'env' ? '环境变量 QUANT_SECRET_KEY' : '本地密钥文件' }}</strong>
            </div>
            <div><span>配置文件</span><strong class="mono">{{ security.settings_file }}</strong></div>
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
  </div>
</template>

<style scoped>
.settings-page {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: none;
  margin: 0;
}

.settings-toolbar {
  position: sticky;
  top: 0;
  z-index: 9;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 10px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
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

.settings-shell {
  display: grid;
  grid-template-columns: 176px minmax(0, 1fr);
  align-items: start;
  gap: 1px;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-border);
}

.settings-nav {
  position: sticky;
  top: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px;
  border: 0;
  border-radius: 0;
  background: var(--qp-panel);
}

.settings-nav-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  min-height: 36px;
  padding: 0 10px;
  border: 0;
  border-radius: var(--qp-radius-sm);
  background: transparent;
  color: var(--qp-text-2);
  font: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.settings-nav-item:hover {
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
}

.settings-nav-item.active {
  background: var(--qp-accent-bg);
  color: var(--qp-accent-text);
  font-weight: 600;
  box-shadow: inset 2px 0 0 var(--qp-accent);
}

.nav-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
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
  width: 100%;
  min-width: 0;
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

.provider-section {
  padding: 2px 0 20px;
  margin-bottom: 18px;
  border-bottom: 1px solid var(--qp-border);
}

.provider-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.provider-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 8px;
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

.provider-models {
  margin-top: auto;
  overflow: hidden;
  color: var(--qp-muted-2);
  font-family: var(--qp-font-data);
  font-size: var(--qp-font-caption);
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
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
  .settings-shell {
    grid-template-columns: 1fr;
  }

  .settings-nav {
    position: static;
    flex-direction: row;
    overflow-x: auto;
  }

  .settings-nav-item {
    width: auto;
    flex: 0 0 auto;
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
