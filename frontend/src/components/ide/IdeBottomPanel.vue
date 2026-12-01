<script setup lang="ts">
import { computed } from 'vue'
import type { DebugResult, EquityPoint, StrategyDiagnostic } from '@/types'
import EquityCurveChart from '@/components/EquityCurveChart.vue'
import { barTime } from '@/utils/format'

export type BottomTabKey = 'problems' | 'output' | 'preview'

const props = defineProps<{
  activeTab: BottomTabKey
  maximized: boolean
  diagnostics: StrategyDiagnostic[]
  running: boolean
  debugResult: DebugResult | null
  equityPreview: EquityPoint[]
  outputLogs: string[]
}>()

const emit = defineEmits<{
  'update:activeTab': [BottomTabKey]
  'toggle-maximize': []
  close: []
  'jump-diagnostic': [line: number, column: number]
  'run-debug': []
  'clear-output': []
}>()

const errorCount = computed(() => props.diagnostics.filter((d) => d.severity === 'error').length)
const warningCount = computed(() => props.diagnostics.filter((d) => d.severity === 'warning').length)
const signals = computed(() => props.debugResult?.signals ?? [])

function pct(value: number | undefined): string {
  return `${((value ?? 0) * 100).toFixed(2)}%`
}

function returnClass(value: number | undefined): string {
  if (!value) return ''
  return value > 0 ? 'up' : 'down'
}
</script>

<template>
  <section class="bottom-panel" aria-label="IDE 底部工作区">
    <div class="panel-header">
      <div class="panel-tabs" role="tablist">
        <button
          type="button"
          class="ptab"
          :class="{ active: activeTab === 'problems' }"
          role="tab"
          :aria-selected="activeTab === 'problems'"
          @click="emit('update:activeTab', 'problems')"
        >
          <span>问题</span>
          <span
            v-if="diagnostics.length"
            class="badge"
            :class="{ danger: errorCount > 0, warning: errorCount === 0 && warningCount > 0 }"
          >
            {{ diagnostics.length }}
          </span>
        </button>

        <button
          type="button"
          class="ptab"
          :class="{ active: activeTab === 'output' }"
          role="tab"
          :aria-selected="activeTab === 'output'"
          @click="emit('update:activeTab', 'output')"
        >
          <span>调试输出</span>
          <span v-if="running" class="live-dot" />
          <span v-else-if="debugResult && !debugResult.ok" class="badge danger">!</span>
        </button>

        <button
          type="button"
          class="ptab"
          :class="{ active: activeTab === 'preview' }"
          role="tab"
          :aria-selected="activeTab === 'preview'"
          @click="emit('update:activeTab', 'preview')"
        >
          <span>净值与信号预览</span>
          <span v-if="signals.length" class="badge">{{ signals.length }}</span>
        </button>
      </div>

      <div class="panel-controls">
        <template v-if="activeTab === 'output'">
          <button type="button" class="ctrl-btn" title="重新运行调试" @click="emit('run-debug')">
            <el-icon :size="13"><VideoPlay /></el-icon>
          </button>
          <button type="button" class="ctrl-btn" title="清空输出" @click="emit('clear-output')">
            <el-icon :size="13"><Delete /></el-icon>
          </button>
        </template>

        <button
          type="button"
          class="ctrl-btn"
          :title="maximized ? '还原面板高度' : '最大化底部面板'"
          @click="emit('toggle-maximize')"
        >
          <el-icon :size="13">
            <ArrowDown v-if="maximized" />
            <ArrowUp v-else />
          </el-icon>
        </button>

        <button type="button" class="ctrl-btn" title="隐藏底部面板（Ctrl+J）" @click="emit('close')">
          <el-icon :size="13"><Close /></el-icon>
        </button>
      </div>
    </div>

    <div class="panel-body">
      <!-- 问题列表 -->
      <div v-if="activeTab === 'problems'" class="problems-view">
        <div v-if="!diagnostics.length" class="empty-line">
          <el-icon class="ok-icon"><CircleCheck /></el-icon>
          <span>工作区未检测到语法或策略契约问题。</span>
        </div>
        <button
          v-for="(item, index) in diagnostics"
          :key="`${item.source}-${item.code}-${index}`"
          type="button"
          class="problem-row"
          :class="item.severity"
          @click="emit('jump-diagnostic', item.line, item.column)"
        >
          <span class="sev-icon">
            <el-icon v-if="item.severity === 'error'"><CircleCloseFilled /></el-icon>
            <el-icon v-else-if="item.severity === 'warning'"><WarningFilled /></el-icon>
            <el-icon v-else><InfoFilled /></el-icon>
          </span>
          <span class="problem-msg">{{ item.message }}</span>
          <span class="problem-meta mono">{{ item.source }}({{ item.code }})</span>
          <span class="problem-loc mono">strategy.py [{{ item.line }}, {{ item.column }}]</span>
        </button>
      </div>

      <!-- 调试输出终端 -->
      <div v-else-if="activeTab === 'output'" class="output-view">
        <div class="output-bar">
          <el-tag
            size="small"
            effect="dark"
            :type="
              running
                ? 'warning'
                : debugResult
                  ? debugResult.ok
                    ? 'success'
                    : 'danger'
                  : 'info'
            "
          >
            {{ running ? '运行中…' : debugResult ? (debugResult.ok ? '执行成功' : '执行失败') : '待运行' }}
          </el-tag>
          <span v-if="debugResult?.elapsed_ms" class="mono muted">
            耗时 {{ debugResult.elapsed_ms.toFixed(1) }} ms
          </span>
          <span v-if="debugResult?.message" class="muted">{{ debugResult.message }}</span>
        </div>

        <el-progress
          v-if="running"
          :percentage="100"
          :indeterminate="true"
          :duration="1.8"
          :show-text="false"
          class="run-progress"
        />

        <div class="console mono">
          <div v-if="!outputLogs.length && !running" class="console-empty">
            按 Ctrl+Enter 或点击顶部「运行调试」执行策略并查看输出日志。
          </div>
          <div v-for="(line, idx) in outputLogs" :key="idx" class="console-line">
            <span class="line-no">{{ String(idx + 1).padStart(2, '0') }}</span>
            <span class="line-text" :class="{ err: line.startsWith('[ERR]') }">{{ line }}</span>
          </div>
        </div>
      </div>

      <!-- 信号与净值预览 -->
      <div v-else class="preview-view">
        <div v-if="!debugResult" class="preview-empty">
          <span>尚未运行调试，点击「运行调试」或按 Ctrl+Enter 即时查看策略净值曲线与信号明细。</span>
          <el-button size="small" type="primary" :loading="running" @click="emit('run-debug')">
            <el-icon><VideoPlay /></el-icon>立即调试
          </el-button>
        </div>

        <template v-else>
          <div class="kpi-strip">
            <div class="kpi">
              <span class="kpi-label">K 线数量</span>
              <span class="kpi-val data-value">{{ debugResult.metrics?.bars ?? 0 }} 根</span>
            </div>
            <div class="kpi">
              <span class="kpi-label">信号变更</span>
              <span class="kpi-val data-value">{{ debugResult.metrics?.signal_changes ?? signals.length }} 次</span>
            </div>
            <div class="kpi">
              <span class="kpi-label">预览收益</span>
              <span class="kpi-val data-value" :class="returnClass(debugResult.metrics?.total_return)">
                {{ pct(debugResult.metrics?.total_return) }}
              </span>
            </div>
            <div class="kpi">
              <span class="kpi-label">末尾净值</span>
              <span class="kpi-val data-value accent">
                {{ (debugResult.metrics?.final_equity ?? 1).toFixed(4) }}
              </span>
            </div>
            <span class="kpi-msg">{{ debugResult.message }}</span>
          </div>

          <div class="preview-grid">
            <div class="chart-pane">
              <EquityCurveChart
                v-if="equityPreview.length"
                :equity="equityPreview"
                height="100%"
                :show-drawdown="false"
              />
              <div v-else class="empty-line">暂无净值曲线数据</div>
            </div>

            <div class="signal-pane">
              <div class="signal-head">
                <span>最近信号</span>
                <span class="muted mono">共 {{ signals.length }} 次</span>
              </div>
              <el-table
                v-if="signals.length"
                :data="signals.slice(-20).reverse()"
                size="small"
                height="100%"
              >
                <el-table-column label="时间" min-width="136">
                  <template #default="{ row }">{{ barTime(row.time) || '--' }}</template>
                </el-table-column>
                <el-table-column label="信号" width="88" align="center">
                  <template #default="{ row }">
                    <el-tag
                      size="small"
                      :type="row.signal > 0 ? 'danger' : row.signal < 0 ? 'success' : 'info'"
                      effect="dark"
                    >
                      {{ row.reason }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column prop="price" label="价格" min-width="76" align="right" />
              </el-table>
              <div v-else class="empty-line">暂无信号记录</div>
            </div>
          </div>
        </template>
      </div>
    </div>
  </section>
</template>

<style scoped>
.bottom-panel {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  background: var(--qp-panel);
}

.panel-header {
  display: flex;
  height: 32px;
  flex: 0 0 32px;
  align-items: center;
  justify-content: space-between;
  padding: 0 8px 0 12px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-3);
  user-select: none;
}

.panel-tabs {
  display: flex;
  height: 100%;
  align-items: stretch;
  gap: 16px;
}

.ptab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 2px;
  border: 0;
  background: transparent;
  color: var(--qp-muted);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.ptab:hover {
  color: var(--qp-text);
}

.ptab.active {
  color: var(--qp-text);
}

.ptab.active::after {
  content: '';
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  height: 2px;
  background: var(--qp-accent);
}

.badge {
  display: inline-flex;
  min-width: 16px;
  height: 16px;
  align-items: center;
  justify-content: center;
  padding: 0 4px;
  border-radius: 8px;
  background: var(--qp-panel-2);
  border: 1px solid var(--qp-border);
  color: var(--qp-text-2);
  font-family: var(--qp-font-mono);
  font-size: 10px;
}

.badge.danger {
  border-color: transparent;
  background: var(--qp-danger);
  color: #fff;
}

.badge.warning {
  border-color: transparent;
  background: var(--qp-warning);
  color: #111;
}

.live-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--qp-warning);
}

.panel-controls {
  display: flex;
  align-items: center;
  gap: 2px;
}

.ctrl-btn {
  display: inline-flex;
  width: 24px;
  height: 24px;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: var(--qp-radius-xs);
  background: transparent;
  color: var(--qp-muted);
  cursor: pointer;
}

.ctrl-btn:hover {
  background: var(--qp-panel-2);
  color: var(--qp-text);
}

.panel-body {
  min-height: 0;
  flex: 1;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.problems-view {
  flex: 1;
  overflow: auto;
  padding: 4px 0;
}

.empty-line {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 16px 14px;
  color: var(--qp-muted);
  font-size: 12px;
}

.ok-icon {
  color: var(--qp-success);
}

.problem-row {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 8px;
  padding: 5px 14px;
  border: 0;
  background: transparent;
  color: var(--qp-text-2);
  font: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.problem-row:hover {
  background: var(--qp-panel-2);
}

.sev-icon {
  display: inline-flex;
  flex: 0 0 auto;
  font-size: 13px;
}

.problem-row.error .sev-icon {
  color: var(--qp-danger);
}

.problem-row.warning .sev-icon {
  color: var(--qp-warning);
}

.problem-row.info .sev-icon {
  color: var(--qp-info);
}

.problem-msg {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.problem-meta {
  color: var(--qp-muted-2);
  font-size: 11px;
}

.problem-loc {
  color: var(--qp-muted);
  font-size: 11px;
}

.output-view {
  display: flex;
  flex: 1;
  min-height: 0;
  flex-direction: column;
}

.output-bar {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 10px;
  padding: 6px 12px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-2);
  font-size: 12px;
}

.run-progress {
  flex: 0 0 auto;
}

.console {
  flex: 1;
  overflow: auto;
  padding: 8px 12px;
  background: var(--qp-panel-3);
  font-size: 12px;
  line-height: 1.55;
}

.console-empty {
  color: var(--qp-muted-2);
}

.console-line {
  display: flex;
  gap: 10px;
}

.line-no {
  flex: 0 0 auto;
  color: var(--qp-muted-2);
  user-select: none;
}

.line-text {
  color: var(--qp-text-2);
  white-space: pre-wrap;
  word-break: break-word;
}

.line-text.err {
  color: var(--qp-danger);
}

.preview-view {
  display: flex;
  flex: 1;
  min-height: 0;
  flex-direction: column;
}

.preview-empty {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: var(--qp-muted);
  font-size: 12px;
}

.kpi-strip {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
  padding: 6px 12px;
  border-bottom: 1px solid var(--qp-border);
  background: var(--qp-panel-2);
}

.kpi {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}

.kpi-label {
  font-size: 11px;
  color: var(--qp-muted);
}

.kpi-val {
  font-size: 13px;
  font-weight: 600;
  color: var(--qp-text);
}

.kpi-val.accent {
  color: var(--qp-accent-text);
}

.kpi-msg {
  margin-left: auto;
  font-size: 11.5px;
  color: var(--qp-muted);
}

.preview-grid {
  display: grid;
  flex: 1;
  min-height: 0;
  grid-template-columns: minmax(0, 1fr) 340px;
}

.chart-pane {
  min-width: 0;
  min-height: 0;
  padding: 6px 10px;
  border-right: 1px solid var(--qp-border);
}

.signal-pane {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
}

.signal-head {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  padding: 4px 10px;
  border-bottom: 1px solid var(--qp-border);
  font-size: 11.5px;
  font-weight: 600;
  color: var(--qp-text-2);
}

.muted {
  color: var(--qp-muted-2);
  font-size: 11.5px;
}

@media (max-width: 960px) {
  .preview-grid {
    grid-template-columns: minmax(0, 1fr);
    overflow: auto;
  }

  .chart-pane {
    height: 180px;
    border-right: 0;
    border-bottom: 1px solid var(--qp-border);
  }
}
</style>
