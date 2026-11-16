<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import 'monaco-editor/min/vs/editor/editor.main.css'
import 'monaco-editor/esm/vs/basic-languages/python/python.contribution'
import '@/utils/monaco'
import { useThemeStore } from '@/stores/theme'
import type { StrategyDiagnostic } from '@/types'

const props = withDefaults(
  defineProps<{
    modelValue: string
    height?: string
    readonly?: boolean
    /** 语法高亮：python（默认）/ text（json、markdown、log 等按纯文本展示） */
    language?: 'python' | 'text'
    diagnostics?: StrategyDiagnostic[]
  }>(),
  {
    height: '460px',
    readonly: false,
    language: 'python',
    diagnostics: () => [],
  },
)

const emit = defineEmits<{ 'update:modelValue': [string] }>()
const theme = useThemeStore()
const host = ref<HTMLElement | null>(null)
const editor = shallowRef<monaco.editor.IStandaloneCodeEditor | null>(null)
const model = shallowRef<monaco.editor.ITextModel | null>(null)
let applyingExternalValue = false
let themesReady = false

function languageId() {
  return props.language === 'python' ? 'python' : 'plaintext'
}

function markerSeverity(severity: StrategyDiagnostic['severity']) {
  if (severity === 'warning') return monaco.MarkerSeverity.Warning
  if (severity === 'info') return monaco.MarkerSeverity.Info
  return monaco.MarkerSeverity.Error
}

function applyDiagnostics() {
  if (!model.value) return
  const markers: monaco.editor.IMarkerData[] = props.diagnostics.map((item) => ({
    startLineNumber: Math.max(1, item.line),
    startColumn: Math.max(1, item.column),
    endLineNumber: Math.max(1, item.end_line ?? item.line),
    endColumn: Math.max(2, item.end_column ?? item.column + 1),
    severity: markerSeverity(item.severity),
    source: item.source,
    code: item.code,
    message: item.message,
  }))
  monaco.editor.setModelMarkers(model.value, 'strategy-analysis', markers)
}

function applyTheme() {
  if (!themesReady) {
    monaco.editor.defineTheme('quant-dark', {
      base: 'vs-dark',
      inherit: true,
      rules: [],
      colors: {
        'editor.background': '#171b26',
        'editor.foreground': '#d1d4dc',
        'editorLineNumber.foreground': '#6f7480',
        'editorLineNumber.activeForeground': '#b2b5be',
        'editorCursor.foreground': '#8fb1ff',
        'editor.selectionBackground': '#29498a80',
        'editor.inactiveSelectionBackground': '#29498a40',
        'editor.lineHighlightBackground': '#252a37',
        'editorIndentGuide.background1': '#2f3440',
        'editorIndentGuide.activeBackground1': '#4b5262',
        'editorGutter.background': '#171b26',
        'editorWidget.background': '#252a37',
        'editorWidget.border': '#3b414e',
        'editorSuggestWidget.selectedBackground': '#29498a70',
        'scrollbarSlider.background': '#3b414e66',
        'scrollbarSlider.hoverBackground': '#59617399',
      },
    })
    monaco.editor.defineTheme('quant-light', {
      base: 'vs',
      inherit: true,
      rules: [],
      colors: {
        'editor.background': '#f8f9fb',
        'editor.foreground': '#131722',
        'editorLineNumber.foreground': '#9296a1',
        'editorLineNumber.activeForeground': '#454955',
        'editorCursor.foreground': '#2962ff',
        'editor.selectionBackground': '#b8c9ff99',
        'editor.inactiveSelectionBackground': '#d9e2ff80',
        'editor.lineHighlightBackground': '#eef1f5',
        'editorIndentGuide.background1': '#dfe3eb',
        'editorIndentGuide.activeBackground1': '#b8bfcc',
        'editorGutter.background': '#f8f9fb',
        'editorWidget.background': '#ffffff',
        'editorWidget.border': '#dfe3eb',
        'editorSuggestWidget.selectedBackground': '#e8edff',
        'scrollbarSlider.background': '#c8ceda88',
        'scrollbarSlider.hoverBackground': '#9ba2b0aa',
      },
    })
    themesReady = true
  }
  monaco.editor.setTheme(theme.isDark ? 'quant-dark' : 'quant-light')
}

onMounted(() => {
  if (!host.value) return
  applyTheme()
  const textModel = monaco.editor.createModel(props.modelValue, languageId())
  const codeEditor = monaco.editor.create(host.value, {
    model: textModel,
    theme: theme.isDark ? 'quant-dark' : 'quant-light',
    readOnly: props.readonly,
    domReadOnly: props.readonly,
    automaticLayout: true,
    fontFamily: "'Cascadia Mono', Consolas, 'Courier New', monospace",
    fontSize: 13,
    lineHeight: 21,
    tabSize: 4,
    insertSpaces: true,
    minimap: { enabled: false },
    scrollBeyondLastLine: false,
    smoothScrolling: true,
    glyphMargin: true,
    folding: true,
    lineNumbersMinChars: 3,
    renderLineHighlight: 'all',
    padding: { top: 10, bottom: 10 },
    wordWrap: 'off',
    ariaLabel: '策略代码编辑器',
  })
  codeEditor.onDidChangeModelContent(() => {
    if (applyingExternalValue) return
    emit('update:modelValue', textModel.getValue())
  })
  model.value = textModel
  editor.value = codeEditor
  applyDiagnostics()
})

watch(
  () => props.modelValue,
  (value) => {
    if (!model.value || model.value.getValue() === value) return
    applyingExternalValue = true
    model.value.setValue(value)
    applyingExternalValue = false
  },
)

watch(
  () => props.language,
  (language) => {
    if (model.value) {
      monaco.editor.setModelLanguage(
        model.value,
        language === 'python' ? 'python' : 'plaintext',
      )
    }
  },
)

watch(
  () => props.readonly,
  (readonly) => editor.value?.updateOptions({ readOnly: readonly, domReadOnly: readonly }),
)

watch(() => theme.isDark, applyTheme)
watch(() => props.diagnostics, applyDiagnostics, { deep: true })

onBeforeUnmount(() => {
  editor.value?.dispose()
  model.value?.dispose()
  editor.value = null
  model.value = null
})
</script>

<template>
  <div class="monaco-shell" :style="{ height }" role="group" aria-label="策略代码编辑器">
    <div ref="host" class="monaco-host" />
    <div v-if="readonly" class="readonly-badge">只读</div>
  </div>
</template>

<style scoped>
.monaco-shell {
  position: relative;
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius);
  background: var(--qp-panel-3);
}

.monaco-host {
  width: 100%;
  height: 100%;
}

.monaco-host :deep(textarea.inputarea) {
  color: var(--qp-text) !important;
  background: var(--qp-panel-3) !important;
}

.readonly-badge {
  position: absolute;
  top: 6px;
  right: 12px;
  z-index: 2;
  padding: 1px 7px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-sm);
  background: var(--qp-panel);
  color: var(--qp-muted-2);
  font-size: var(--qp-font-caption);
  pointer-events: none;
}
</style>
