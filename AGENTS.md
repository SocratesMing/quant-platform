# Quant Research Platform — Workspace Rules

## 每次更新前后端功能后必须重启前后端服务

- **每次修改 `frontend/` 或 `backend/` 目录下的任何代码 / 配置 / 依赖后，都必须重启前后端两个服务，不能只依赖 Vite HMR 或后端热重载。**
- 统一使用：`.\scripts\serve.ps1 restart`（默认 `-Target both`，同时重启后端 `8081` 与前端 `5175`）。
  - Windows 下重启前建议设置 `$env:PYTHONIOENCODING='utf-8'`、`$env:QUANT_SYNC_BLOCK_STARTUP='false'`，避免启动同步阻塞。
- 重启后必须做 HTTP 探活，两个都要 200：
  - 后端：`GET http://127.0.0.1:8081/api/v1/system/info`
  - 前端：`GET http://127.0.0.1:5175/`
  - 再用 `.\scripts\serve.ps1 status` 确认进程存活（不是随子终端退出而被终止）。
- 如果只改了后端，也要按上面步骤重启前后端，保持两边版本一致；如果只改了前端，同样两个都重启。
