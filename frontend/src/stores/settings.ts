import { defineStore } from 'pinia'
import { settingsApi } from '@/api'
import type { SettingsField, SettingsTestResult, SettingsTestTarget, SettingsView } from '@/types'

interface SettingsState {
  view: SettingsView | null
  loading: boolean
  saving: boolean
  testing: string
  error: string
  savedAt: string
}

export const useSettingsStore = defineStore('settings', {
  state: (): SettingsState => ({
    view: null,
    loading: false,
    saving: false,
    testing: '',
    error: '',
    savedAt: '',
  }),
  getters: {
    fields(state): SettingsField[] {
      return (state.view?.groups ?? []).flatMap((group) => group.fields)
    },
    llmConfigured(state): boolean {
      return Boolean(state.view?.llm.configured)
    },
  },
  actions: {
    async load() {
      this.loading = true
      try {
        this.view = await settingsApi.read()
        this.error = ''
        this.savedAt = this.view.security.updated_at
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
      } finally {
        this.loading = false
      }
    },
    async save(values: Record<string, unknown>, clear: string[]) {
      this.saving = true
      try {
        this.view = await settingsApi.update({ values, clear })
        this.error = ''
        this.savedAt = this.view.security.updated_at
        return this.view
      } catch (error) {
        this.error = (error as { message?: string }).message ?? String(error)
        throw error
      } finally {
        this.saving = false
      }
    },
    async test(target: SettingsTestTarget, extra: { market?: string; symbol?: string } = {}) {
      this.testing = target
      try {
        const result: SettingsTestResult = await settingsApi.test(target, extra)
        return result
      } finally {
        this.testing = ''
      }
    },
  },
})
