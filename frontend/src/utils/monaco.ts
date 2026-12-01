import 'monaco-editor/esm/vs/editor/editor.all.js'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import 'monaco-editor/min/vs/editor/editor.main.css'
import 'monaco-editor/esm/vs/basic-languages/python/python.contribution'
import 'monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution'
import 'monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution'
import 'monaco-editor/esm/vs/language/json/monaco.contribution'
import editorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'
import jsonWorker from 'monaco-editor/esm/vs/language/json/json.worker?worker'

export { monaco }

interface MonacoEnvironmentLike {
  getWorker: (_moduleId: string, label: string) => Worker
}

;(globalThis as typeof globalThis & { MonacoEnvironment?: MonacoEnvironmentLike }).MonacoEnvironment = {
  getWorker(_moduleId, label) {
    if (label === 'json') {
      return new jsonWorker()
    }
    return new editorWorker()
  },
}

export type IdeLanguage = 'python' | 'json' | 'markdown' | 'yaml' | 'plaintext'

export function resolveMonacoLanguage(pathOrLang: string): IdeLanguage {
  const lower = pathOrLang.trim().toLowerCase()
  if (lower === 'python' || lower.endsWith('.py')) return 'python'
  if (lower === 'json' || lower.endsWith('.json')) return 'json'
  if (lower === 'markdown' || lower === 'md' || lower.endsWith('.md') || lower.endsWith('.markdown')) {
    return 'markdown'
  }
  if (lower === 'yaml' || lower === 'yml' || lower.endsWith('.yaml') || lower.endsWith('.yml')) {
    return 'yaml'
  }
  return 'plaintext'
}

export function languageDisplayLabel(lang: IdeLanguage): string {
  switch (lang) {
    case 'python':
      return 'Python'
    case 'json':
      return 'JSON'
    case 'markdown':
      return 'Markdown'
    case 'yaml':
      return 'YAML'
    default:
      return 'Plain Text'
  }
}

export interface OutlineSymbol {
  name: string
  kind: 'class' | 'method' | 'function' | 'param' | 'constant'
  line: number
  column: number
  detail?: string
  parent?: string
}

/**
 * 轻量级 Python 源码结构解析：供左侧「代码大纲」和顶层面包屑导航使用。
 */
export function parsePythonOutline(source: string): OutlineSymbol[] {
  const lines = source.split(/\r?\n/)
  const symbols: OutlineSymbol[] = []
  let currentClass: { name: string; indent: number } | null = null

  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i]
    const trimmed = raw.trim()
    if (!trimmed || trimmed.startsWith('#')) continue
    const indent = raw.length - raw.trimStart().length

    if (currentClass && indent <= currentClass.indent) {
      currentClass = null
    }

    const classMatch = /^class\s+([A-Za-z_]\w*)\s*(?:\(([^)]*)\))?\s*:/.exec(trimmed)
    if (classMatch) {
      const name = classMatch[1]
      const base = classMatch[2]?.trim()
      currentClass = { name, indent }
      symbols.push({
        name,
        kind: 'class',
        line: i + 1,
        column: indent + 1,
        detail: base ? `(${base})` : undefined,
      })
      continue
    }

    const defMatch = /^(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(([^)]*)\)/.exec(trimmed)
    if (defMatch) {
      const name = defMatch[1]
      const args = defMatch[2].trim()
      symbols.push({
        name,
        kind: currentClass && indent > currentClass.indent ? 'method' : 'function',
        line: i + 1,
        column: indent + 1,
        detail: args ? `(${args.slice(0, 36)}${args.length > 36 ? '…' : ''})` : '()',
        parent: currentClass && indent > currentClass.indent ? currentClass.name : undefined,
      })
      continue
    }

    if (currentClass && indent > currentClass.indent) {
      const paramMatch = /^([A-Za-z_]\w*)\s*=\s*(IntParam|FloatParam|BoolParam|ChoiceParam)\s*\(/.exec(trimmed)
      if (paramMatch) {
        symbols.push({
          name: paramMatch[1],
          kind: 'param',
          line: i + 1,
          column: indent + 1,
          detail: paramMatch[2],
          parent: currentClass.name,
        })
      }
      continue
    }

    if (indent === 0) {
      const constMatch = /^(PARAMS|[A-Z][A-Z0-9_]{2,})\s*(?::[^=]+)?=/.exec(trimmed)
      if (constMatch) {
        symbols.push({
          name: constMatch[1],
          kind: constMatch[1] === 'PARAMS' ? 'param' : 'constant',
          line: i + 1,
          column: 1,
          detail: constMatch[1] === 'PARAMS' ? '参数定义' : '常量',
        })
      }
    }
  }

  return symbols
}

let initialized = false

interface QuantDocEntry {
  label: string
  insertText: string
  detail: string
  documentation: string
  kind: monaco.languages.CompletionItemKind
  isSnippet?: boolean
}

const QUANT_COMPLETIONS: QuantDocEntry[] = [
  {
    label: 'Strategy',
    insertText: 'Strategy',
    detail: 'akquant.Strategy',
    documentation: 'AKQuant 策略基类。子类需实现信号/权重计算方法（如 evaluate_signals / evaluate_weights）。',
    kind: monaco.languages.CompletionItemKind.Class,
  },
  {
    label: 'IntParam',
    insertText: 'IntParam(${1:20}, ge=${2:1}, le=${3:200}, title="${4:参数名称}", description="${5:参数说明}")',
    detail: 'akquant.IntParam',
    documentation: '声明整数类型策略参数，平台将自动渲染为右侧参数面板的数字输入控件。',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'FloatParam',
    insertText: 'FloatParam(${1:0.25}, ge=${2:0.0}, le=${3:1.0}, title="${4:参数名称}", description="${5:参数说明}")',
    detail: 'akquant.FloatParam',
    documentation: '声明浮点类型策略参数，平台将自动渲染为右侧参数面板的步进控件。',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'BoolParam',
    insertText: 'BoolParam(${1:True}, title="${2:开关名称}", description="${3:参数说明}")',
    detail: 'akquant.BoolParam',
    documentation: '声明布尔开关参数，平台将自动渲染为开关控件。',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'ChoiceParam',
    insertText: 'ChoiceParam("${1:ema}", choices=[${2:"ema", "sma"}], title="${3:选项名称}", description="${4:参数说明}")',
    detail: 'akquant.ChoiceParam',
    documentation: '声明枚举下拉参数，平台将自动渲染为下拉选择器。',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'evaluate_signals',
    insertText: [
      'def evaluate_signals(self, df: pd.DataFrame, params: dict) -> pd.Series:',
      '    """返回每根 K 线的目标仓位信号（1=做多, 0=空仓, -1=做空）。"""',
      '    close = df["close"].astype(float)',
      '    ${1:signal = pd.Series(0, index=df.index)}',
      '    return signal',
    ].join('\n'),
    detail: '单标的策略信号入口',
    documentation: '平台调试与回测引擎调用的单标的信号生成方法，返回与 df.index 对齐的目标仓位 Series。',
    kind: monaco.languages.CompletionItemKind.Method,
    isSnippet: true,
  },
  {
    label: 'evaluate_weights',
    insertText: [
      'def evaluate_weights(self, df: pd.DataFrame, params: dict) -> pd.Series:',
      '    """返回连续仓位权重序列（[-1.0, 1.0]）。"""',
      '    ${1:weights = pd.Series(0.0, index=df.index)}',
      '    return weights',
    ].join('\n'),
    detail: '仓位权重入口',
    documentation: '返回连续仓位权重序列，适合动态仓位管理与风险平价策略。',
    kind: monaco.languages.CompletionItemKind.Method,
    isSnippet: true,
  },
  {
    label: 'evaluate_portfolio_weights',
    insertText: [
      'def evaluate_portfolio_weights(self, frames: dict[str, pd.DataFrame], params: dict, universe: list[str]) -> pd.DataFrame:',
      '    """返回多标的组合权重矩阵（index=时间, columns=标的代码）。"""',
      '    ${1:pass}',
    ].join('\n'),
    detail: '多标的组合策略入口',
    documentation: '组合轮动引擎入口，输入标的字典与标的范围，返回各交易日目标权重 DataFrame。',
    kind: monaco.languages.CompletionItemKind.Method,
    isSnippet: true,
  },
  {
    label: 'akquant-strategy',
    insertText: [
      'import numpy as np',
      'import pandas as pd',
      'import talib',
      'from akquant import FloatParam, IntParam, Strategy',
      '',
      '',
      'class ${1:CustomStrategy}(Strategy):',
      '    fast_period = IntParam(10, ge=2, le=120, title="快线周期")',
      '    slow_period = IntParam(30, ge=5, le=250, title="慢线周期")',
      '',
      '    def evaluate_signals(self, df: pd.DataFrame, params: dict) -> pd.Series:',
      '        fast = int(params.get("fast_period", self.fast_period))',
      '        slow = int(params.get("slow_period", self.slow_period))',
      '        close = df["close"].astype(float).to_numpy()',
      '        ma_fast = talib.EMA(close, timeperiod=fast)',
      '        ma_slow = talib.EMA(close, timeperiod=slow)',
      '        signal = np.where(ma_fast > ma_slow, 1, 0)',
      '        return pd.Series(signal, index=df.index).fillna(0).astype(int)',
    ].join('\n'),
    detail: 'Snippet · AKQuant 策略模板',
    documentation: '快速生成包含参数声明与 TA-Lib 指标计算的标准 AKQuant 策略框架。',
    kind: monaco.languages.CompletionItemKind.Snippet,
    isSnippet: true,
  },
  {
    label: 'talib.EMA',
    insertText: 'talib.EMA(${1:close}, timeperiod=${2:20})',
    detail: 'TA-Lib 指数移动平均',
    documentation: 'Exponential Moving Average: `talib.EMA(real, timeperiod=30)`',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'talib.SMA',
    insertText: 'talib.SMA(${1:close}, timeperiod=${2:20})',
    detail: 'TA-Lib 简单移动平均',
    documentation: 'Simple Moving Average: `talib.SMA(real, timeperiod=30)`',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'talib.RSI',
    insertText: 'talib.RSI(${1:close}, timeperiod=${2:14})',
    detail: 'TA-Lib 相对强弱指标',
    documentation: 'Relative Strength Index: `talib.RSI(real, timeperiod=14)`',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'talib.MACD',
    insertText: 'macd, signal, hist = talib.MACD(${1:close}, fastperiod=${2:12}, slowperiod=${3:26}, signalperiod=${4:9})',
    detail: 'TA-Lib MACD 指标',
    documentation: 'Moving Average Convergence/Divergence: 返回 `(macd, macdsignal, macdhist)`。',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'talib.ATR',
    insertText: 'talib.ATR(${1:high}, ${2:low}, ${3:close}, timeperiod=${4:14})',
    detail: 'TA-Lib 平均真实波幅',
    documentation: 'Average True Range: 常用于移动止损与波动率仓位控制。',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'talib.ADX',
    insertText: 'talib.ADX(${1:high}, ${2:low}, ${3:close}, timeperiod=${4:14})',
    detail: 'TA-Lib 平均趋向指数',
    documentation: 'Average Directional Movement Index: 衡量趋势强弱。',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'talib.BBANDS',
    insertText: 'upper, middle, lower = talib.BBANDS(${1:close}, timeperiod=${2:20}, nbdevup=${3:2}, nbdevdn=${4:2})',
    detail: 'TA-Lib 布林带',
    documentation: 'Bollinger Bands: 返回 `(upperband, middleband, lowerband)`。',
    kind: monaco.languages.CompletionItemKind.Function,
    isSnippet: true,
  },
  {
    label: 'PARAMS',
    insertText: [
      'PARAMS = [',
      '    {',
      '        "name": "${1:param_name}",',
      '        "label": "${2:参数名称}",',
      '        "type": "${3|float,int,bool,enum|}",',
      '        "default": ${4:0.25},',
      '        "min": ${5:0.0},',
      '        "max": ${6:1.0},',
      '        "step": ${7:0.05},',
      '        "description": "${8:参数说明}",',
      '    },',
      ']',
    ].join('\n'),
    detail: '策略参数清单 PARAMS',
    documentation: '声明式参数定义列表，用于生成策略面板的参数表单与默认值。',
    kind: monaco.languages.CompletionItemKind.Snippet,
    isSnippet: true,
  },
]

const HOVER_DOCS: Record<string, string> = {
  Strategy: '**`akquant.Strategy`** — 策略基类。定义参数属性与 `evaluate_signals` / `evaluate_weights` 等入口方法。',
  IntParam: '**`IntParam(default, ge=..., le=..., title=..., description=...)`** — 整数策略参数，自动映射为参数面板数字控件。',
  FloatParam: '**`FloatParam(default, ge=..., le=..., title=..., description=...)`** — 浮点策略参数，自动映射为参数面板步进控件。',
  BoolParam: '**`BoolParam(default, title=..., description=...)`** — 布尔策略参数，自动映射为参数面板开关。',
  ChoiceParam: '**`ChoiceParam(default, choices=[...], title=..., description=...)`** — 枚举策略参数，自动映射为下拉选项。',
  PARAMS: '**`PARAMS`** — 策略声明式参数表（`list[dict]`），可替代或补充类属性参数定义。',
  evaluate_signals: '**`evaluate_signals(self, df, params)`** — 返回目标仓位信号序列（`1` 多头 / `0` 空仓 / `-1` 空头）。',
  evaluate_weights: '**`evaluate_weights(self, df, params)`** — 返回连续仓位权重序列（范围 `[-1.0, 1.0]`）。',
  evaluate_portfolio_weights: '**`evaluate_portfolio_weights(self, frames, params, universe)`** — 多标的轮动组合权重矩阵。',
  generate_signals: '**`generate_signals(df, params)`** — 函数式单标的信号生成入口（兼容旧版策略）。',
  talib: '**`talib`** — 技术指标库（支持 `EMA`, `SMA`, `RSI`, `MACD`, `ATR`, `ADX`, `BBANDS` 等 150+ 指标）。',
}

export function ensureMonacoSetup(): void {
  if (initialized) return
  initialized = true

  monaco.editor.defineTheme('quant-dark', {
    base: 'vs-dark',
    inherit: true,
    rules: [
      { token: 'comment', foreground: '6a7892', fontStyle: 'italic' },
      { token: 'keyword', foreground: '7cb3ff' },
      { token: 'string', foreground: '6fd6bc' },
      { token: 'number', foreground: 'f5b971' },
      { token: 'type', foreground: 'a5d6ff' },
      { token: 'identifier', foreground: 'e7ecf5' },
    ],
    colors: {
      'editor.background': '#0f131c',
      'editor.foreground': '#e7ecf5',
      'editorLineNumber.foreground': '#5a667d',
      'editorLineNumber.activeForeground': '#b7c2d6',
      'editorCursor.foreground': '#60a5fa',
      'editor.selectionBackground': '#264f78aa',
      'editor.inactiveSelectionBackground': '#264f7855',
      'editor.lineHighlightBackground': '#182030',
      'editor.lineHighlightBorder': '#222b3c80',
      'editorIndentGuide.background1': '#1f2838',
      'editorIndentGuide.activeBackground1': '#3b4a66',
      'editorGutter.background': '#0f131c',
      'editorWidget.background': '#141924',
      'editorWidget.border': '#2f3b52',
      'editorSuggestWidget.background': '#141924',
      'editorSuggestWidget.border': '#2f3b52',
      'editorSuggestWidget.selectedBackground': '#243a61',
      'editorHoverWidget.background': '#141924',
      'editorHoverWidget.border': '#2f3b52',
      'editorStickyScroll.background': '#141924',
      'editorStickyScrollHover.background': '#1b2230',
      'diffEditor.insertedTextBackground': '#08b38c26',
      'diffEditor.removedTextBackground': '#f2364526',
      'diffEditor.insertedLineBackground': '#08b38c18',
      'diffEditor.removedLineBackground': '#f2364518',
      'minimap.background': '#0f131c',
      'scrollbarSlider.background': '#2f3b5266',
      'scrollbarSlider.hoverBackground': '#4b5c7d99',
    },
  })

  monaco.editor.defineTheme('quant-light', {
    base: 'vs',
    inherit: true,
    rules: [
      { token: 'comment', foreground: '76869e', fontStyle: 'italic' },
      { token: 'keyword', foreground: '1d4ed8' },
      { token: 'string', foreground: '058060' },
      { token: 'number', foreground: 'b45309' },
      { token: 'type', foreground: '0369a1' },
      { token: 'identifier', foreground: '0f172a' },
    ],
    colors: {
      'editor.background': '#ffffff',
      'editor.foreground': '#0f172a',
      'editorLineNumber.foreground': '#94a3b8',
      'editorLineNumber.activeForeground': '#334155',
      'editorCursor.foreground': '#1d4ed8',
      'editor.selectionBackground': '#bfdbfeaa',
      'editor.inactiveSelectionBackground': '#dbeafe99',
      'editor.lineHighlightBackground': '#f6f8fc',
      'editor.lineHighlightBorder': '#e2e8f0',
      'editorIndentGuide.background1': '#e8edf5',
      'editorIndentGuide.activeBackground1': '#cbd5e1',
      'editorGutter.background': '#ffffff',
      'editorWidget.background': '#ffffff',
      'editorWidget.border': '#cbd5e1',
      'editorSuggestWidget.background': '#ffffff',
      'editorSuggestWidget.border': '#cbd5e1',
      'editorSuggestWidget.selectedBackground': '#e8f0fe',
      'editorHoverWidget.background': '#ffffff',
      'editorHoverWidget.border': '#cbd5e1',
      'editorStickyScroll.background': '#f8fafc',
      'editorStickyScrollHover.background': '#eef2f8',
      'diffEditor.insertedTextBackground': '#05806022',
      'diffEditor.removedTextBackground': '#d92d2022',
      'diffEditor.insertedLineBackground': '#05806014',
      'diffEditor.removedLineBackground': '#d92d2014',
      'minimap.background': '#ffffff',
      'scrollbarSlider.background': '#cbd5e188',
      'scrollbarSlider.hoverBackground': '#94a3b8aa',
    },
  })

  monaco.languages.registerCompletionItemProvider('python', {
    triggerCharacters: ['.', '_'],
    provideCompletionItems(model, position) {
      const word = model.getWordUntilPosition(position)
      const linePrefix = model.getLineContent(position.lineNumber).slice(0, position.column - 1)
      const isTalibMember = /talib\.\w*$/.test(linePrefix)
      const range: monaco.IRange = {
        startLineNumber: position.lineNumber,
        endLineNumber: position.lineNumber,
        startColumn: word.startColumn,
        endColumn: word.endColumn,
      }

      const items = QUANT_COMPLETIONS
        .filter((entry) => (isTalibMember ? entry.label.startsWith('talib.') : true))
        .map((entry) => {
          const label = isTalibMember ? entry.label.replace(/^talib\./, '') : entry.label
          const insertText = isTalibMember ? entry.insertText.replace(/^talib\./, '') : entry.insertText
          return {
            label,
            kind: entry.kind,
            detail: entry.detail,
            documentation: entry.documentation,
            insertText,
            insertTextRules: entry.isSnippet
              ? monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet
              : undefined,
            range,
          } satisfies monaco.languages.CompletionItem
        })

      return { suggestions: items }
    },
  })

  monaco.languages.registerHoverProvider('python', {
    provideHover(model, position) {
      const word = model.getWordAtPosition(position)
      if (!word) return null
      const doc = HOVER_DOCS[word.word]
      if (!doc) return null
      return {
        range: new monaco.Range(
          position.lineNumber,
          word.startColumn,
          position.lineNumber,
          word.endColumn,
        ),
        contents: [{ value: doc }],
      }
    },
  })
}
