export type SignalPushMode = 'resend' | 'reevaluate'
export type SignalPushFeedbackType = 'success' | 'warning' | 'error'

export interface SignalPushPlan {
  title: string
  message: string
  confirmText: string
}

export function describeSignalPush(slotLabel: string, mode: SignalPushMode): SignalPushPlan {
  if (mode === 'reevaluate') {
    return {
      title: `重跑并发送${slotLabel}信号`,
      message:
        `将重新运行当前策略，可能产生新订单；完成后会把最新信号发送到已启用的外部渠道。`,
      confirmText: '重跑并发送',
    }
  }
  return {
    title: `补发${slotLabel}信号`,
    message:
      `将把当前目标发送到已启用渠道。此次不重新求值，因此不会产生新订单。`,
    confirmText: '仅补发信号',
  }
}

export function signalPushFeedback(result: {
  dispatched: boolean
  reason: string
}): { type: SignalPushFeedbackType; message: string } {
  if (result.dispatched) {
    return { type: 'success', message: '信号已发送' }
  }
  if (result.reason === 'failed') {
    return { type: 'error', message: '渠道发送失败，信号已存档' }
  }
  if (result.reason === 'partial_failure') {
    return { type: 'warning', message: '部分渠道发送失败，信号已存档' }
  }
  if (result.reason === 'no_channels' || result.reason === 'push_disabled') {
    return { type: 'warning', message: '未启用推送渠道，信号已存档' }
  }
  return { type: 'warning', message: result.reason || '信号已处理' }
}
