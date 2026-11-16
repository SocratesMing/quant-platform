"""统一日志配置，基于 loguru。"""

from __future__ import annotations

import sys

from loguru import logger

from app.core.config import settings


def setup_logging() -> None:
    logger.remove()
    logger.add(
        sys.stderr,
        level="DEBUG" if settings.debug else "INFO",
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
            "<level>{level: <7}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan> - <level>{message}</level>"
        ),
        colorize=True,
        backtrace=settings.debug,
        diagnose=settings.debug,
    )
    log_dir = settings.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logger.add(
        log_dir / "app.log",
        rotation="10 MB",
        retention="7 days",
        encoding="utf-8",
        level="INFO",
        enqueue=True,
    )


__all__ = ["logger", "setup_logging"]
