import { defineStore } from 'pinia'

export type ThemeMode = 'light' | 'dark'

const STORAGE_KEY = 'quant-platform-theme'

function readStoredMode(): ThemeMode {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw === 'light' || raw === 'dark') return raw
  } catch {
    /* ignore */
  }
  return 'dark'
}

function applyTheme(mode: ThemeMode): boolean {
  const dark = mode === 'dark'
  const root = document.documentElement
  root.classList.toggle('dark', dark)
  root.dataset.theme = dark ? 'dark' : 'light'
  root.style.colorScheme = dark ? 'dark' : 'light'
  document
    .getElementById('theme-color-meta')
    ?.setAttribute('content', dark ? '#131722' : '#f4f5f8')
  return dark
}

export const useThemeStore = defineStore('theme', {
  state: () => ({
    mode: 'dark' as ThemeMode,
    isDark: true,
  }),
  getters: {
    label: (state) => ({ light: '浅色', dark: '深色' })[state.mode],
  },
  actions: {
    init() {
      this.mode = readStoredMode()
      this.isDark = applyTheme(this.mode)
    },
    setMode(mode: ThemeMode) {
      this.mode = mode
      try {
        localStorage.setItem(STORAGE_KEY, mode)
      } catch {
        /* ignore */
      }
      this.isDark = applyTheme(mode)
    },
    toggle() {
      this.setMode(this.isDark ? 'light' : 'dark')
    },
  },
})
