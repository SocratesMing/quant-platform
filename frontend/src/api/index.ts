/**
 * 统一 API 入口（按领域拆分在 `./modules/*`，`mock.ts` 仅离线时按需懒加载）。
 */
export { ashareApi, dataApi, marketApi, symbolApi } from './modules/market'
export { backtestApi, factorApi, strategyApi } from './modules/strategy'
export { runtimeApi } from './modules/runtime'
export { agentApi, settingsApi, signalBoxApi, syncApi, systemApi, watchlistApi } from './modules/system'
export { connectivity, isOffline, probeBackend } from './http'
