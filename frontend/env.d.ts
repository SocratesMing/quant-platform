/// <reference types="vite/client" />

declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<Record<string, unknown>, Record<string, unknown>, unknown>
  export default component
}

declare module '*?worker' {
  const WorkerFactory: new () => Worker
  export default WorkerFactory
}

declare module 'monaco-editor/esm/vs/editor/editor.worker?worker' {
  const WorkerFactory: new () => Worker
  export default WorkerFactory
}

// Element Plus 的语言包只发布了运行时文件，声明入口需显式补齐。
declare module 'element-plus/es/locale/lang/zh-cn' {
  const zhCn: {
    name: string
    el: Record<string, string>
  }
  export default zhCn
}

