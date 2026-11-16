import type { MarketKey } from '@/types'

export interface MarketPresentation {
  label: string
  shortLabel: string
  accent: string
  description: string
}

export const MARKET_PRESENTATION: Record<MarketKey, MarketPresentation> = {
  a_share: {
    label: 'A 股',
    shortLabel: 'A股',
    accent: '#8fb1ff',
    description: '沪深北股票与指数',
  },
  futures: {
    label: '商品期货',
    shortLabel: '期货',
    accent: '#8fb1ff',
    description: '国内商品与金融期货',
  },
  metals: {
    label: '贵金属',
    shortLabel: '贵金属',
    accent: '#8fb1ff',
    description: '黄金、白银与现货品种',
  },
  forex: {
    label: '外汇',
    shortLabel: '外汇',
    accent: '#8fb1ff',
    description: '主要货币对与人民币汇率',
  },
  us_stock: {
    label: '美股',
    shortLabel: '美股',
    accent: '#8fb1ff',
    description: '纳斯达克、纽交所与美交所',
  },
  hk_stock: {
    label: '港股',
    shortLabel: '港股',
    accent: '#8fb1ff',
    description: '港交所主板与创业板',
  },
}

export const MARKET_ORDER = Object.keys(MARKET_PRESENTATION) as MarketKey[]

export function isMarketKey(value: string): value is MarketKey {
  return value in MARKET_PRESENTATION
}

export function marketLabel(value: string): string {
  return isMarketKey(value) ? MARKET_PRESENTATION[value].label : value
}

export function marketPresentation(value: string): MarketPresentation {
  if (isMarketKey(value)) return MARKET_PRESENTATION[value]
  return {
    label: value,
    shortLabel: value,
    accent: '#9aa0ad',
    description: '',
  }
}
