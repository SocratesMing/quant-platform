import editorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'

interface MonacoEnvironmentLike {
  getWorker: (_moduleId: string, label: string) => Worker
}

;(globalThis as typeof globalThis & { MonacoEnvironment?: MonacoEnvironmentLike }).MonacoEnvironment = {
  getWorker(_moduleId, _label) {
    return new editorWorker()
  },
}
