import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5175,
    host: '127.0.0.1',
    watch: {
      // 编辑器 / 工具用「临时文件 + rename」做原子写时，会短暂出现一个被锁住的
      // 中间文件；chokidar 去 watch 它会直接以 EBUSY 崩掉整个 dev server
      // （Node 26 + Vite 5 上必现）。这里连同临时目录一起忽略。
      // 注：Vite 会把这里的规则追加到它自己的默认忽略列表之后，不会覆盖默认值。
      ignored: ['**/.*.tmpdir/**', '**/*.tmpdir/**', '**/*.tmp'],
    },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8081',
        changeOrigin: true,
        ws: true,
      },
    },
  },
  build: {
    chunkSizeWarningLimit: 1500,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/monaco-editor')) return 'monaco'
          if (id.includes('node_modules/echarts') || id.includes('node_modules/zrender')) return 'echarts'
          if (id.includes('node_modules/klinecharts')) return 'klinecharts'
          if (id.includes('node_modules/element-plus') || id.includes('node_modules/@element-plus')) return 'element'
          return undefined
        },
      },
    },
  },
})
