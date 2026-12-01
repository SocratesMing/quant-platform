/** 损益曲线刷新周期：后台每轮拉取行情后会立即落权益快照，前端短轮询即可看到新点。 */
export const SIMULATION_PNL_REFRESH_MS = 30 * 1000

/** 运行状态、头寸、订单和信号的前端刷新周期。 */
export const SIMULATION_OPERATIONAL_REFRESH_MS = 30 * 1000
