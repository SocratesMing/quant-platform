"""本地行情分析系统 · 服务入口。

启动方式::

    cd backend
    uv run main.py

所有可配置项统一来自 ``config.yaml``（可用环境变量 ``QUANT_CONFIG_FILE``
指向其它路径），其中 host / port / debug 在本文件中生效。
"""

from __future__ import annotations

import uvicorn

from app.core.config import CONFIG_FILE, settings


def main() -> None:
    print("=" * 72)
    print(f"  {settings.app_name} v{settings.app_version}（本地行情分析系统）")
    print(f"  配置文件 : {CONFIG_FILE}")
    print(f"  行情模式 : {settings.data_mode}")
    print(f"  本地库   : {settings.store_dir}")
    print(f"  标的缓存 : {settings.symbols_cache_file}")
    print(f"  策略目录 : {settings.strategy_root}（编辑器：{settings.strategy_editor}）")
    print(f"  自动同步 : {'开启' if settings.sync_on_startup else '关闭'}"
          f"（每 {settings.sync_interval_minutes} 分钟）")
    print(f"  接口文档 : http://{settings.host}:{settings.port}/docs")
    print("=" * 72)
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
        log_level="debug" if settings.debug else "info",
    )


if __name__ == "__main__":
    main()
