"""数据源健康度与熔断。

所有上游（本地库 / akshare 各站点 / OANDA / Polygon / IB）共用一张健康表：
某个源连续失败达到阈值后进入冷却期，冷却期内会被链路跳过，避免每次都等它超时。
冷却结束后自动恢复尝试，成功即清零。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from app.core.logging import logger

FAIL_THRESHOLD = 3
COOLDOWN_SECONDS = 120.0


@dataclass
class SourceState:
    key: str
    fails: int = 0
    successes: int = 0
    last_error: str = ""
    last_fail_at: float = 0.0
    last_ok_at: float = 0.0
    cooldown_until: float = 0.0
    extra: dict[str, object] = field(default_factory=dict)

    @property
    def cooling(self) -> bool:
        return self.cooldown_until > time.monotonic()


class HealthRegistry:
    """进程内数据源健康表。"""

    def __init__(self, fail_threshold: int = FAIL_THRESHOLD, cooldown: float = COOLDOWN_SECONDS) -> None:
        self._states: dict[str, SourceState] = {}
        self.fail_threshold = fail_threshold
        self.cooldown = cooldown

    def state(self, key: str) -> SourceState:
        return self._states.setdefault(key, SourceState(key=key))

    def is_healthy(self, key: str) -> bool:
        return not self.state(key).cooling

    def record(self, key: str, ok: bool, error: str = "") -> None:
        state = self.state(key)
        now = time.monotonic()
        if ok:
            state.fails = 0
            state.successes += 1
            state.last_ok_at = now
            state.cooldown_until = 0.0
            state.last_error = ""
            return
        state.fails += 1
        state.last_fail_at = now
        state.last_error = error[:300]
        if state.fails >= self.fail_threshold:
            state.cooldown_until = now + self.cooldown
            if state.fails == self.fail_threshold:
                logger.warning(
                    "数据源 {} 连续失败 {} 次，暂停 {:.0f}s：{}",
                    key,
                    state.fails,
                    self.cooldown,
                    state.last_error,
                )

    def mark(self, key: str, **extra: object) -> None:
        """记录附加信息（例如本地库的行数 / 最新日期）。"""
        self.state(key).extra.update(extra)

    def report(self) -> dict[str, dict[str, object]]:
        return {
            key: {
                "fails": state.fails,
                "successes": state.successes,
                "cooling": state.cooling,
                "cooldown_s": round(max(0.0, state.cooldown_until - time.monotonic()), 1),
                "last_error": state.last_error,
                **state.extra,
            }
            for key, state in sorted(self._states.items())
        }

    def reset(self) -> None:
        self._states.clear()


health = HealthRegistry()
