# PIT 归档与验证 SOP（2026-12-11）

## 每天存什么

20:00 主任务在数据刷新后执行：

`python scripts/v7_pit_history.py capture`

写入三类 PIT：

| 内容 | 路径 | 当前覆盖 |
|---|---|---|
| 细行业归属（行业/板块） | `data/v7_membership/fine/YYYYMMDD.json.gz` | 2020-11-02～2026-12-10，1481个交易日 |
| 行业ETF映射 | `data/v7_membership/proxies/YYYYMMDD.json` | 2026-12-06起逐日，5个交易日 |
| 概念成员 | `data/member_snapshots/v7/YYYYMMDD.json` | 2026-12-06起逐日，5个交易日 |
| ETF报价 | `data/v7_membership/fund_quotes/*.pkl` | 每日更新 |

12-10实测：

- 细行业 5587只，observed_at 2026-12-10T20:03:09+08:00；
- ETF映射 50个行业，observed_at 20:03:09；
- 概念 68个，observed_at 20:03:13。

## 校验命令


`python scripts/check_pit_archive.py --date 20261210`

检查三项文件是否存在、行数是否正常；全部OK退出0，否则1。

## 能不能以后验证

- **从2026-12-06起**可以逐日重建行业/ETF/概念，未来可做严格PIT回放；
- 细行业有更长历史（2020-11-02起），但ETF映射/概念成员在2026-12-06前没有逐日归档；
- 更早的概念观测是零散证据（2026-10-02、11-16、12-03），不能覆盖全部历史；
- 因此：**向前验证可以，历史全量PIT回放仍受限**。

## 注意事项

- PIT capture 失败不阻断选股，但必须写运行日志；
- 20:00任务已加入 `check_pit_archive.py` 校验，失败记录WARN/FAIL，不阻断；
- 归档在本地 `data/`，不入库；备份/迁移时需一并保留；
- 以后验证时只用“信号日已观测”文件，不得用期末名单回填。