<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import {
  ensureMonacoSetup,
  monaco,
  resolveMonacoLanguage,
  type IdeLanguage,
} from '@/utils/monaco'
import { useThemeStore } from '@/stores/theme'
import type { StrategyDiagnostic } from '@/types'

export interface CursorState {
  line: number
  column: number
  selectionLength: number
}

const props = withDefaults(
  defineProps<{
    modelValue: string
    /** 当前打开的文件标识，用于隔离撤销栈与滚动状态 */
    fileKey?: string
    /** 编辑器模式：普通代码 / Diff 对比 */
    mode?: 'code' | 'diff'
    /** Diff 模式下左侧（原始/历史版本）内容 */
    originalValue?: string
    /** Diff 模式下并排还是行内对比 */
    renderSideBySide?: boolean
    height?: string
    readonly?: boolean
    language?: string
    diagnostics?: StrategyDiagnostic[]
    minimap?: boolean
    wordWrap?: 'on' | 'off'
    fontSize?: number
    stickyScroll?: boolean
  }>(),
  {
    fileKey: 'strategy.py',
    mode: 'code',
    originalValue: '',
    renderSideBySide: true,
    height: '100%',
    readonly: false,
    language: 'python',
    diagnostics: () => [],
    minimap: true,
    wordWrap: 'off',
    fontSize: 13,
    stickyScroll: true,
  },
)

const emit = defineEmits<{
  'update:modelValue': [string]
  'cursor-change': [CursorState]
  save: []
  debug: []
}>()

const theme = useThemeStore()
const host = ref<HTMLElement | null>(null)
const codeEditor = shallowRef<monaco.editor.IStandaloneCodeEditor | null>(null)
const diffEditor = shallowRef<monaco.editor.IStandaloneDiffEditor | null>(null)
const activeModel = shallowRef<monaco.editor.ITextModel | null>(null)
const originalModel = shallowRef<monaco.editor.ITextModel | null>(null)

const modelCache = new Map<string, monaco.editor.ITextModel>()
const viewStateCache = new Map<string, monaco.editor.ICodeEditorViewState | null>()
let activeModelKey = ''
let applyingExternalValue = false
let contentDisposable: monaco.IDisposable | null = null
let cursorDisposable: monaco.IDisposable | null = null

function resolvedLang(): IdeLanguage {
  return resolveMonacoLanguage(props.language || props.fileKey)
}

function themeName(): string {
  return theme.isDark ? 'quant-dark' : 'quant-light'
}

function markerSeverity(severity: StrategyDiagnostic['severity']) {
  if (severity === 'warning') return monaco.MarkerSeverity.Warning
  if (severity === 'info') return monaco.MarkerSeverity.Info
  return monaco.MarkerSeverity.Error
}

function applyDiagnostics() {
  if (!activeModel.value) return
  if (props.readonly && props.mode === 'code') {
    monaco.editor.setModelMarkers(activeModel.value, 'strategy-analysis', [])
    return
  }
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
  monaco.editor.setModelMarkers(activeModel.value, 'strategy-analysis', markers)
}

function getOrCreateModel(key: string, value: string, lang: IdeLanguage): monaco.editor.ITextModel {
  let cached = modelCache.get(key)
  if (!cached || cached.isDisposed()) {
    cached = monaco.editor.createModel(value, lang)
    modelCache.set(key, cached)
  } else {
    if (cached.getLanguageId() !== lang) {
      monaco.editor.setModelLanguage(cached, lang)
    }
    if (cached.getValue() !== value) {
      applyingExternalValue = true
      cached.setValue(value)
      applyingExternalValue = false
    }
  }
  return cached
}

function emitCursor(editor: monaco.editor.IStandaloneCodeEditor | null) {
  if (!editor) return
  const pos = editor.getPosition()
  const sel = editor.getSelection()
  const model = editor.getModel()
  const selectionLength =
    sel && model && !sel.isEmpty() ? model.getValueInRange(sel).length : 0
  emit('cursor-change', {
    line: pos?.lineNumber ?? 1,
    column: pos?.column ?? 1,
    selectionLength,
  })
}

function bindEditorEvents(editor: monaco.editor.IStandaloneCodeEditor) {
  contentDisposable?.dispose()
  cursorDisposable?.dispose()

  contentDisposable = editor.onDidChangeModelContent(() => {
    if (applyingExternalValue) return
    const current = editor.getModel()
    if (current) emit('update:modelValue', current.getValue())
  })

  cursorDisposable = editor.onDidChangeCursorSelection(() => {
    emitCursor(editor)
  })

  editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => {
    emit('save')
  })

  editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => {
    emit('debug')
  })

  emitCursor(editor)
}

function editorOptions(): monaco.editor.IStandaloneEditorConstructionOptions {
  return {
    theme: themeName(),
    readOnly: props.readonly,
    domReadOnly: props.readonly,
    automaticLayout: true,
    fontFamily: "'JetBrains Mono', 'Cascadia Mono', Consolas, 'Courier New', monospace",
    fontLigatures: false,
    fontSize: props.fontSize,
    lineHeight: Math.round(props.fontSize * 1.62),
    tabSize: 4,
    insertSpaces: true,
    minimap: {
      enabled: props.minimap,
      renderCharacters: false,
      maxColumn: 96,
      showSlider: 'mouseover',
    },
    stickyScroll: {
      enabled: props.stickyScroll,
      maxLineCount: 4,
    },
    bracketPairColorization: { enabled: true },
    guides: {
      bracketPairs: true,
      indentation: true,
      highlightActiveIndentation: true,
    },
    smoothScrolling: true,
    cursorBlinking: 'smooth',
    cursorSmoothCaretAnimation: 'on',
    scrollBeyondLastLine: true,
    glyphMargin: true,
    folding: true,
    foldingHighlight: true,
    showFoldingControls: 'mouseover',
    lineNumbersMinChars: 4,
    renderLineHighlight: 'all',
    renderWhitespace: 'selection',
    unicodeHighlight: {
      ambiguousCharacters: false,
      invisibleCharacters: false,
      nonBasicASCII: false,
    },
    padding: { top: 10, bottom: 24 },
    wordWrap: props.wordWrap,
    quickSuggestions: { other: true, comments: false, strings: false },
    suggestOnTriggerCharacters: true,
    find: {
      addExtraSpaceOnTop: true,
      autoFindInSelection: 'multiline',
      seedSearchStringFromSelection: 'selection',
    },
    ariaLabel: '策略代码编辑器',
  }
}

function disposeActiveEditors() {
  if (codeEditor.value && activeModelKey) {
    viewStateCache.set(activeModelKey, codeEditor.value.saveViewState())
  }
  contentDisposable?.dispose()
  cursorDisposable?.dispose()
  contentDisposable = null
  cursorDisposable = null

  if (diffEditor.value) {
    diffEditor.value.setModel(null)
    diffEditor.value.dispose()
    diffEditor.value = null
  }
  if (codeEditor.value) {
    codeEditor.value.setModel(null)
    codeEditor.value.dispose()
    codeEditor.value = null
  }
  if (originalModel.value && !originalModel.value.isDisposed()) {
    originalModel.value.dispose()
    originalModel.value = null
  }
}

function mountEditor() {
  if (!host.value) return
  ensureMonacoSetup()
  monaco.editor.setTheme(themeName())
  disposeActiveEditors()

  const lang = resolvedLang()
  const textModel = getOrCreateModel(props.fileKey, props.modelValue, lang)
  activeModel.value = textModel
  activeModelKey = props.fileKey

  if (props.mode === 'diff') {
    const orig = monaco.editor.createModel(props.originalValue, lang)
    originalModel.value = orig
    const diff = monaco.editor.createDiffEditor(host.value, {
      ...editorOptions(),
      originalEditable: false,
      renderSideBySide: props.renderSideBySide,
      ignoreTrimWhitespace: false,
      enableSplitViewResizing: true,
      renderIndicators: true,
    })
    diff.setModel({
      original: orig,
      modified: textModel,
    })
    diffEditor.value = diff
    bindEditorEvents(diff.getModifiedEditor())
  } else {
    const editor = monaco.editor.create(host.value, {
      ...editorOptions(),
      model: textModel,
    })
    const savedState = viewStateCache.get(props.fileKey)
    if (savedState) {
      editor.restoreViewState(savedState)
    }
    codeEditor.value = editor
    bindEditorEvents(editor)
  }

  applyDiagnostics()
}

function switchCodeModel() {
  if (!codeEditor.value) {
    mountEditor()
    return
  }
  if (activeModelKey) {
    viewStateCache.set(activeModelKey, codeEditor.value.saveViewState())
  }
  const lang = resolvedLang()
  const nextModel = getOrCreateModel(props.fileKey, props.modelValue, lang)
  activeModel.value = nextModel
  activeModelKey = props.fileKey
  codeEditor.value.setModel(nextModel)
  codeEditor.value.updateOptions({
    readOnly: props.readonly,
    domReadOnly: props.readonly,
  })
  const savedState = viewStateCache.get(props.fileKey)
  if (savedState) {
    codeEditor.value.restoreViewState(savedState)
  } else {
    codeEditor.value.setScrollTop(0)
    codeEditor.value.setPosition({ lineNumber: 1, column: 1 })
  }
  emitCursor(codeEditor.value)
  applyDiagnostics()
}

function activeStandaloneEditor(): monaco.editor.IStandaloneCodeEditor | null {
  return props.mode === 'diff' ? diffEditor.value?.getModifiedEditor() ?? null : codeEditor.value
}

function revealPosition(line: number, column = 1) {
  const editor = activeStandaloneEditor()
  if (!editor) return
  const safeLine = Math.max(1, line)
  const safeCol = Math.max(1, column)
  editor.revealPositionInCenter({ lineNumber: safeLine, column: safeCol })
  editor.setPosition({ lineNumber: safeLine, column: safeCol })
  editor.focus()
}

function triggerAction(actionId: string) {
  const editor = activeStandaloneEditor()
  if (!editor) return
  editor.focus()
  const action = editor.getAction(actionId)
  if (action) {
    void action.run()
  } else {
    editor.trigger('ide-toolbar', actionId, undefined)
  }
}

function focus() {
  activeStandaloneEditor()?.focus()
}

defineExpose({ revealPosition, triggerAction, focus })

onMounted(() => {
  mountEditor()
})

watch(
  () => props.mode,
  () => {
    mountEditor()
  },
)

watch(
  () => props.fileKey,
  () => {
    if (props.mode === 'diff') mountEditor()
    else switchCodeModel()
  },
)

watch(
  () => props.modelValue,
  (value) => {
    if (!activeModel.value || activeModel.value.getValue() === value) return
    applyingExternalValue = true
    activeModel.value.setValue(value)
    applyingExternalValue = false
  },
)

watch(
  () => props.originalValue,
  (value) => {
    if (originalModel.value && originalModel.value.getValue() !== value) {
      originalModel.value.setValue(value)
    }
  },
)

watch(
  () => props.language,
  () => {
    const lang = resolvedLang()
    if (activeModel.value && activeModel.value.getLanguageId() !== lang) {
      monaco.editor.setModelLanguage(activeModel.value, lang)
    }
    if (originalModel.value && originalModel.value.getLanguageId() !== lang) {
      monaco.editor.setModelLanguage(originalModel.value, lang)
    }
  },
)

watch(
  () => [props.readonly, props.minimap, props.wordWrap, props.fontSize, props.stickyScroll, props.renderSideBySide],
  () => {
    const common = {
      readOnly: props.readonly,
      domReadOnly: props.readonly,
      fontSize: props.fontSize,
      lineHeight: Math.round(props.fontSize * 1.62),
      wordWrap: props.wordWrap,
      minimap: {
        enabled: props.minimap,
        renderCharacters: false,
        maxColumn: 96,
        showSlider: 'mouseover' as const,
      },
      stickyScroll: {
        enabled: props.stickyScroll,
        maxLineCount: 4,
      },
    }
    codeEditor.value?.updateOptions(common)
    diffEditor.value?.updateOptions({
      ...common,
      renderSideBySide: props.renderSideBySide,
    })
  },
)

watch(
  () => theme.isDark,
  () => {
    ensureMonacoSetup()
    monaco.editor.setTheme(themeName())
  },
)

watch(() => props.diagnostics, applyDiagnostics, { deep: true })

onBeforeUnmount(() => {
  disposeActiveEditors()
  for (const cached of modelCache.values()) {
    if (!cached.isDisposed()) cached.dispose()
  }
  modelCache.clear()
  viewStateCache.clear()
  activeModel.value = null
})
</script>

<template>
  <div class="monaco-shell" :style="{ height }" role="group" aria-label="策略代码编辑器">
    <div ref="host" class="monaco-host" />
    <div v-if="readonly && mode === 'code'" class="readonly-badge">只读</div>
  </div>
</template>

<style scoped>
.monaco-shell {
  position: relative;
  min-width: 0;
  min-height: 0;
  width: 100%;
  flex: 1;
  overflow: hidden;
  background: var(--qp-panel);
}

.monaco-host {
  width: 100%;
  height: 100%;
}

.readonly-badge {
  position: absolute;
  top: 8px;
  right: 16px;
  z-index: 4;
  padding: 2px 8px;
  border: 1px solid var(--qp-border);
  border-radius: var(--qp-radius-xs);
  background: var(--qp-panel-2);
  color: var(--qp-muted);
  font-size: 11px;
  font-weight: 500;
  pointer-events: none;
}
</style>
