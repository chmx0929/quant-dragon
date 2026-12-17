# Quant-Dragon 项目入口

适用于本仓库。2026-12-17 核对。当前选股代码为 **`a21337_limit_v3`**，参数指纹 **`81cfd6ee071b992a`**。上海时间 12 月 17 日 09:00 只交接 12 月 16 日 v1 空仓，首个新版收盘计划最早在 17 日 20:00 发布。系统生成模型计划、晨核和模拟账，不连接券商。DeepSeek Harness 定时任务由用户维护。

## 执行边界

- [统一入口](scripts/a21337.py)和 `python -m online` 均调用 [online/a21337](online/a21337/)。默认只读。开发、验收只用下列离线命令，不执行正式任务或远端补表。
- 只承接 `data/live/a21337/plan_20261216.json` 的原始空仓凭据。新档在 `data/live/a21337/limit_v3/`。禁止跨缺失交易日、回填晨核、从研究输出或飞书反推封存计划。可申报晨核须有 09:23 前飞书写表回读凭据，缺失时取消新买、原待卖延续。补表不能补造凭据。实际持仓有差异须人工对账。
- 只在收盘空仓时选一只，最多预留净值 50%。同群截至 T−1，业务概念、业务 ETF 和期货只命名。次晨用当日参考价换算整分限价。全天有效，按穿价而非触价估算。T+1，停牌和封死跌停延卖。误差、缺价或审批失败不得当空仓。
- [专用飞书工作簿](https://my.feishu.cn/sheets/EnCLsqYW9hzwGjtXLzAc2Hfjn5e)按年新增限价晨核、限价计划、限价漏斗、限价持仓四个页签。只同步已封存记录。旧页签与历史表不再追加。
- P01 `p01_peer_12_4_19` 已归档，参数指纹 `5fd30d26240fba23`，Git 标签 `p01-peer-12-4-19-final`。[归档](archive/p01_peer_12_4_19_20261216/README.md)和 `config.v7.SCHEDULE` 只供审计。禁止启动、补跑、回退、重发。`a21337_tuned2026` 只作[离线对照](research/a21337/tuned2026/)。
- 不能批量删除或迁移 `data/`、`artifacts/`、`research/selection_lab/` 或历史证据。`artifacts/` 仅存研究/验证/历史证据，线上运行不读取；当前 A21337 证据（`a21337_validation_20261217`、`a21337_peer_research_v2`）与 `p01_business_replacement_20261215/discovery` 冻结输入必须保留；旧临时/弃用/网格产物已于 2026-12-17 经用户授权清理，见[artifacts 说明](docs/ARTIFACTS.md)。不重新导出实际使用的风险起点，不修改已封存的配置摘要、证据和成交记录。人工解除只采信明确主体、案号和时点的原件。
- [过拟合和历史数据限制](docs/A21337_VALIDATION.md)必须随收益一起报告。研究版本 1408 未达到预设回撤要求，不进入生产。仓库命令、历史计划和模型成交不能证明外部平台已启用或已真实成交。

## 文档与核对

[状态](docs/STATUS.md) · [完整规则](docs/A21337_STRATEGY.md) · [生产验收](docs/A21337_PRODUCTION.md) · [任务交接与故障处理](docs/A21337_HARNESS.md) · [飞书](docs/A21337_FEISHU.md) · [研究复现](research/a21337/validation/README.md) · [文档地图](docs/INDEX.md)

本机 Python 为 `E:/anaconda3/python.exe`，路径参数用正斜杠。`doctor` 需要交接原件，`audit` 和 `replay` 还需本机原始快照。以下命令均不发布计划。

```powershell
python -B -m online doctor --json
python -B -m online audit --json
python -B -m online replay --date 20261216 --json
python -B -S -m research.a21337.validation.verify_records
python -B -S -m research.a21337.validation.tables --check
python -B -m pytest
python -B scripts/check_project_isolation.py --offline
python -B scripts/gen_scripts_index.py --check
python -B scripts/gen_strategy_tables.py --check
python -B scripts/gen_strategy_library_doc.py --check
```

参数和说明一致性见[配置](config/a21337.py)、[收盘](online/a21337/model.py)、[晨核](online/a21337/preopen.py)、[账户](online/a21337/portfolio.py)。只刷新文档时用 `python scripts/gen_strategy_tables.py --write`、`python scripts/gen_scripts_index.py`。
