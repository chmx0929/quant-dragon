# 心跳看门狗（自动化 6cd65db2-c293-4d3e-878e-e9825584214e）

> 只读任务：每工作日 11:00 跑 `scripts/daily_guard.py --watchdog`，
> 读 `data/live/heartbeat.json` 最后活动时间，判「工作日但今天没更新」，
> 写 `data/live/watchdog.json`。**绝不**采集/选股/生成报告/写回 heartbeat。
> 详细执行日志统一写在 `.workbuddy/memory/watchdog_log.md`（不依赖自动化 id）。

## 执行历史（概要）

- 2026-10-15 18:58：`WATCHDOG_ALERT_NEEDED=0`，心跳正常，最后活动 2026-10-15 09:08:23。未告警，只读。
  - 注：本自动化由旧 id `5ad33aa8` 于 2026-10-15 00:1x 重建，这是重建后首轮执行（调度落在 18:58，晚于原定 11:00）。
