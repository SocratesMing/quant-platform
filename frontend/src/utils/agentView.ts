import type { AgentSessionSummary } from '@/types'

export function filterAgentSessions(
  sessions: AgentSessionSummary[],
  query: string,
): AgentSessionSummary[] {
  const text = query.trim().toLowerCase()
  if (!text) return sessions
  return sessions.filter((session) =>
    [
      session.title,
      session.preview,
      session.market,
      session.symbol,
      session.period,
    ].some((value) => String(value ?? '').toLowerCase().includes(text)),
  )
}

export function isAbortError(error: unknown): boolean {
  return (
    typeof error === 'object' &&
    error !== null &&
    String((error as { name?: unknown }).name ?? '') === 'AbortError'
  )
}

export function plainTextPreview(value: string, limit = 180): string {
  const text = String(value ?? '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[[^\]]*]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]+)]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/__([^_]+)__/g, '$1')
    .replace(/^\s{0,3}(?:>\s*|[-*+]\s+|\d+[.)]\s+)/gm, '')
    .replace(/\s+/g, ' ')
    .trim()
  return text.length > limit ? `${text.slice(0, limit).trimEnd()}…` : text
}

export function shouldFollowLatest(
  scrollTop: number,
  scrollHeight: number,
  clientHeight: number,
  threshold = 120,
): boolean {
  return scrollHeight - scrollTop - clientHeight <= threshold
}
