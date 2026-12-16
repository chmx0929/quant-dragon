> 2026-12-16：P01 已归档（tag p01-peer-12-4-19-final），本目录 P01 代码仅作归档复核与回滚，不再运行旧任务。A21337 为迁移目标，当前入口 scripts/a21337.py 为研究延伸管线桥接（仅 20261216），独立生产引擎尚未完成。见 docs/A21337_PRODUCTION.md。

# 线上系统 · P01（归档）

[项目入口](../AGENTS.md) · [角色验收与交接](../docs/P01_ROLES_RELEASE.md) · [两条任务正文](../docs/P01_ROLES_HARNESS.md) · [操作手册](../docs/V7_PLAYBOOK.md)

本地目标 `p01_peer_12_4_19`，自 2026-12-14 收盘信号起。首晨取消旧计划，只报切换。原 `p01_net` 自 2026-12-08 收盘生效，保留历史复核与旧仓退出。2026-12-13 只完成本地交付，外部任务与飞书变更另由用户发起。

## 查什么

| 问题 | 实现与证据 |
|---|---|
| 参数与调度 | [基础及路由](../config/v7.py) 的 `online_snapshot(as_of)` 和 `SCHEDULE`，[角色设置](../config/roles_online.py) |
| 程序入口 | [quant_v7](p01/quant_v7.py) → [roles_run](p01/roles_run.py)。`scripts/quant_v7.py` 和 `python -m online` 转发至同一实现 |
| 收盘数据 | [联网刷新](p01/roles_refresh.py)、[历史原价](p01/roles_data.py)、[行业和时点](p01/roles_market.py)、[联动群](../engine/v7_peer.py) |
| 候选与买卖 | [选股](p01/roles_pick.py)、[卖点及单仓计划](p01/roles_exit.py)、[持仓对账](p01/roles_account.py)、[风控](../docs/P01_KILL_SWITCH.md) |
| 归档与飞书 | [收盘归档](p01/roles_archive.py)、[工作簿](p01/roles_sheet.py)、[同日数据维护](p01/roles_maintenance.py) |
| 已登记成交 | [登记](p01/v7_fill.py)、[对账](p01/v7_reconcile.py)、[流水回放](../engine/v7_ledger.py)。以券商回报为准，程序不会下单 |

## 本地检查

```powershell
python -m online --json
python scripts/quant_v7.py schedule
python -m online.p01.roles_run check --date 20261211
python -m pytest tests/test_roles_online.py
```

正式 `run` 会写本地归档，`--no-push` 只关闭独立通知。正式 `--harness` 会写 P01 飞书表，通过 Harness 原会话返回正文。不要用这些命令试跑。部署完成后仅保留早晚两条，研究不调度。原影子、回测及研究工作簿继续保留。
