export function freshnessText(
  updatedAt: string | number | Date | null | undefined,
  now = Date.now(),
): string {
  if (updatedAt === null || updatedAt === undefined || updatedAt === '') return '等待更新'
  const moment =
    updatedAt instanceof Date
      ? updatedAt.getTime()
      : typeof updatedAt === 'number'
        ? updatedAt
        : new Date(updatedAt).getTime()
  if (!Number.isFinite(moment)) return '等待更新'
  const age = Math.max(0, now - moment)
  if (age >= 60 * 60 * 1000) return '数据已过期'
  if (age < 10_000) return '刚刚更新'
  return `${Math.max(1, Math.floor(age / 60_000))} 分钟前更新`
}
