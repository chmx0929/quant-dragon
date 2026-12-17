# 研究产物与 artifacts/ 边界

更新：2026-12-17。本文说明 `artifacts/` 的用途、线上依赖、保留要求与本次清理结果。项目入口见 [AGENTS](../AGENTS.md)，生产边界见 [A21337_PRODUCTION](A21337_PRODUCTION.md)。

## 一、artifacts/ 是什么

`artifacts/` 存放研究、回测、验证与历史审计的中间产物和证据，例如：

- `artifacts/a21337_validation_20261217/`：现行 `a21337_limit_v3` 的冻结研究、验证与发布证据（15.2 GB）；
- `artifacts/a21337_peer_research_v2/`：全池同群联合寻优的行情/净值/拟单数据（10.5 GB）；
- `artifacts/p01_business_replacement_20261215/`：旧 P01 研究与冻结输入（清理后约 147 GB）；
- `artifacts/role_lab_20261213/`、`artifacts/subjective/`、`artifacts/backtests/`、`artifacts/discovery/`：旧 P01/角色/主观研究及历史看板资料；
- `tmp/pdfs/`：验证脚本引用的公告 PDF 临时缓存（不在 artifacts 下，保留）。

## 二、删除是否影响线上系统

**不影响每天 09:00/20:00 的 A21337 线上模型运行。**

- 生产入口 `online/a21337/` 只读取 `data/a21337/`、`data/live/a21337/`、`config/a21337*/`、`scripts/feishu*` 等；
- `scripts/check_project_isolation.py --offline` 明确隔离在线代码与 `research/`、`artifacts/`；
- `doctor` / `audit` / `replay` 只依赖封存输入、快照和 `data/live` 档案，不读取 `artifacts/`。

**但删除会影响离线验收、研究复现和历史审计，不能把 artifacts 当作普通缓存整目录删除：**

- `verify_records`、发布/风险/核实测试依赖 `research/a21337/validation/records/` 与 `artifacts/a21337_validation_20261217/`；
- `research/a21337/` 的复核、同群验证依赖 `artifacts/a21337_peer_research_v2/` 与 `artifacts/p01_business_replacement_20261215/discovery/reviewed/` 下的冻结行情和证据；
- `artifacts/role_lab_20261213/`、`artifacts/subjective/`、`artifacts/backtests/` 仍被旧 P01 看板、研究脚本和 `tests/test_subjective.py` 引用；
- 当前 `AGENTS.md` 保留“不能批量删除或迁移 artifacts/ 或历史证据”的边界；任何清理都应逐项核验并保留证据。

## 三、2026-12-17 清理结果

在用户明确要求清理旧研究中间产物、释放磁盘空间后，逐项确认无当前线上/验收/文档引用，删除以下旧 P01 临时、弃用和网格中间产物：

| 删除路径 | 体积 | 性质 |
|---|---:|---|
| `artifacts/p01_business_replacement_20261215/tmp` | 7.82 GB | 旧 P01 报告/PDF 临时目录 |
| `artifacts/p01_business_replacement_20261215/grids` | 81.68 GB | 旧 P01 参数网格中间结果 |
| `artifacts/p01_business_replacement_20261215/superseded_profile_preview` | 17.28 GB | 被替代的旧预览 |
| `artifacts/p01_business_replacement_20261215/superseded_unseparated_sports` | 2.42 GB | 被替代的旧未拆分板块结果 |
| `data/live/a21337/group_backtest/full_features.parquet` | 0.36 GB | 已判定失效的旧同群实验特征缓存（仅保留对应 JSON 记录） |

- 合计释放约 **109.6 GB**；E: 可用空间由约 **22.1 GiB** 增至 **124.2 GiB**。
- 未删除：`artifacts/a21337_validation_20261217/`、`artifacts/a21337_peer_research_v2/`、`artifacts/p01_business_replacement_20261215/discovery/`、`role_lab/subjective/backtests/discovery`、`tmp/pdfs/`、`data/` 及全部封存记录。
- 旧 P01 的参数网格/被替代预览/临时报告不再可用于复算；P01 最终归档、验收结果与 `discovery` 冻结输入仍保留。现行 A21337 v3 证据、测试和离线验收不受影响。

## 四、后续清理原则

1. 清理前先跑引用检索，确认当前 `online/`、`tests/`、`verify_records`、发布证据和文档均不依赖；
2. 保留当前证据、冻结输入、历史封存记录与 `data/`；不重建/改写已封存摘要；
3. 大目录清理前先列出绝对路径、体积与保留理由，清理后复核测试与可用空间；
4. 不删除正式任务、封存计划、风险底表、飞书回写凭据或 `research/selection_lab/`。
