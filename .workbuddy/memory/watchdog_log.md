> **历史资料** · 保留下文写入时的参数、命令和判断。查当前运行状态请先看 [项目入口](../../AGENTS.md) 和 [现行说明](../../docs/STATUS.md)。

# quant 心跳看门狗 —— 执行记录

> **⛔ 本任务已于 2026-10-22 13:52 删除**（用户指示「删除心跳任务吧，感觉心跳任务没有意义」）。
> 自动化 `6cd65db2` 已移除，配置备份见 `.workbuddy/memory/automations/deleted-6cd65db2-20261022.md`。
> 删除理由（2026-10-22 排查得出）：心跳唯一写入点是 `daily_guard.begin()/record()`（仅 `--begin`/`--step` 调用），
> 而 09:00 自动化只跑 `scripts/daily_panorama.py`（其 `run_step()` 不登记心跳），全项目**无任何 .py 调用 `daily_guard`**
> ⇒ 自动化的执行对心跳完全不可见 ⇒ 看门狗从结构上只能看到「会话内手工跑六步」的痕迹，自 10-22 起必然逐日误报。
> **本文件保留为历史档案**（记录不再新增，除非任务被重建）。

> **只读任务**：每交易日 11:00 检查 `data/live/heartbeat.json` 的最后活动时间，
> 判「**工作日但今天没有更新**」，写 `data/live/watchdog.json`，
> **绝不**采集 / 不选股 / 不生成报告 / 不写回 heartbeat。
>
> 存在意义：主流水线（每交易日 09:00）**整体挂掉**时，`daily_guard --check` 有盲区
> （没人调用它就不会报警），只有「另一个任务」才可能发现。
>
> ⚠️ 2026-10-15：本任务原先挂在自动化 `5ad33aa8-96fb-473e-973c-6bb8b8181590` 下
> （记录见 `.workbuddy/memory/automations/5ad33aa8-*/memory.md`），该自动化在
> **2026-10-14 11:04 之后从调度里消失**（API 查不到）。当日 00:1x **重建为
> `6cd65db2-c293-4d3e-878e-e9825584214e`**（调度不变：周一~周五 11:00），
> 记录统一改写到**本文件**（路径不依赖自动化 id，重建/迁移都不会丢历史）。

## 执行日志

- 2026-10-06 11:48：`daily_guard.py --watchdog` → `WATCHDOG_ALERT_NEEDED=0`，心跳正常，最后活动 2026-10-06 11:46:26。未告警，未做任何写操作。
- 2026-10-07 11:00：→ `WATCHDOG_ALERT_NEEDED=0`，最后活动 2026-10-07 09:07:34（当日 09:00 主流水线已跑）。只读。
- 2026-10-08 11:00：→ `WATCHDOG_ALERT_NEEDED=0`，最后活动 2026-10-08 09:11:32。只读。
- 2026-10-09 11:00：→ `WATCHDOG_ALERT_NEEDED=0`，最后活动 2026-10-09 09:05:15。只读。
- 2026-10-12 11:00：→ `WATCHDOG_ALERT_NEEDED=0`，最后活动 2026-10-12 09:02:54。只读。
- 2026-10-13 11:00：→ `WATCHDOG_ALERT_NEEDED=0`，最后活动 2026-10-13 09:12:34。只读。
- 2026-10-14 11:00：→ `WATCHDOG_ALERT_NEEDED=0`，最后活动 2026-10-14 09:11:58。只读。
- ★ 2026-10-15 00:1x：**本轮未执行 `--watchdog`**（现在跑会把「今天流水线还没到点」误判成断档，
  因为判据是「工作日但今天没更新」而主流水线要到 09:00 才跑）⇒ 只做了重建与留痕。
- 2026-10-15 18:58：`daily_guard.py --watchdog` → `WATCHDOG_ALERT_NEEDED=0`，心跳正常，最后活动 2026-10-15 09:08:23（当日 09:00 主流水线已跑完全部 6 步）。未告警，只读。
（注：本自动化重建后首轮调度落在 10-15 18:58，晚于原定 11:00。）
- 2026-10-16 11:01：`daily_guard.py --watchdog` → `WATCHDOG_ALERT_NEEDED=0`，心跳正常，最后活动 2026-10-16 09:11:53（当日 09:10:13 启动，6 步全 ok：limit_up/pick/playbook/settle/snapshot/smoke）。未告警，只读（未写回 heartbeat）。
- 2026-10-19 11:01：`daily_guard.py --watchdog` → `WATCHDOG_ALERT_NEEDED=0`，心跳正常，最后活动 2026-10-19 09:07:35（当日 09:06:41 启动，6 步全 ok；pick 可下单 0 只、挂单池 0 只）。未告警，只读（未写回 heartbeat；ALERTS.md 不存在属正常）。
- 2026-10-20 11:02：`daily_guard.py --watchdog` → `WATCHDOG_ALERT_NEEDED=0`，心跳正常，最后活动 2026-10-20 09:12:17（当日 09:11:15 启动，6 步全 ok；pick 可下单 7 只、挂单池 3 只）。未告警，只读（只写 watchdog.json；未写回 heartbeat；ALERTS.md 不存在属正常）。
- 2026-10-21 11:02：`daily_guard.py --watchdog` → `WATCHDOG_ALERT_NEEDED=0`，心跳正常，最后活动 2026-10-21 09:05:51（run_id 20261021T090440，6 步全 ok；pick 可下单 2 只、挂单池 2 只，未绑定 2：AI安全/端侧AI）。未告警，只读（只写 watchdog.json；未写回 heartbeat；ALERTS.md 不存在属正常）。
- ★ 2026-10-22 11:00：`daily_guard.py --watchdog` → **`WATCHDOG_ALERT_NEEDED=1`**（exit=1），最后活动 **2026-10-21 09:05:51**（`last_activity_day=20261021`）⇒ 今天 20261022 为工作日但心跳**零更新**，判定「主流水线今天根本没启动」。**已告警**。只读（仅写 watchdog.json；**未**写回 heartbeat；ALERTS.md 不存在；未采集/未选股/未生成报告）。修法顺序：`check_freshness` → `limit_up.engine` → `engine.pick` → `build_playbook` → `settle_playbook` → `smoke`。
  - ★★ **11:19 根因已查明（本条告警属「措辞错判 + 缺口为真」的混合型）**：心跳唯一写入点是
    `daily_guard.begin()/record()`（仅 `--begin`/`--step` 调用），而 09:00 自动化只跑
    `scripts/daily_panorama.py`，其 `run_step()` 不登记心跳，且全项目**无任何 .py 调用 daily_guard**
    ⇒ 自动化的执行对心跳不可见。今天自动化**确实跑了**（09:06:47 news 1727 条、09:06:51 落
    `pick_20261021_0906.json` 因盘前口径 as_of=1021、reports 两份 mtime 为今日）。
    **但**六步中 `limit_up/playbook/settle/snapshot/smoke` 今天确实一步没跑（无 ladder_20261022、
    无 playbook-20261022.html、settlement.jsonl 停在 10-21）⇒ 告警的实质是真缺口，只是「完全没跑」措辞不准。
    10-21 及以前的心跳来自**会话内手工跑六步**，非自动化。⚠ 遗留口径错配：`REQUIRED_STEPS` 仍是旧六步，
    与当前自动化实际步骤不同套。详见 `.workbuddy/memory/2026-10-22.md`。
- ⛔ 2026-10-22 13:52：**本任务（自动化 `6cd65db2`）已按用户指示删除**。当日 11:00 那轮是最后一次执行（`WATCHDOG_ALERT_NEEDED=1`）。
  删除理由：心跳与主流水线脱节（见文件开头封档说明）。配置备份 `memory/automations/deleted-6cd65db2-20261022.md`。
  **同日核对**：`daily_guard.py` 本体**未删**（`sample_progress()` 被 `build_sample_ledger.py` import、`--check` 仍被 selftest/smoke 使用）；
  `data/live/watchdog.json` 保留最后一次判定（`alert_needed=true`）作取证。
