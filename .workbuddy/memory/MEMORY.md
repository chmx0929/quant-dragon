# Quant-Dragon 工作记忆 · 2026-12-13（历史）

> **2026-12-17 状态更新**：现行已切换为 A21337 `a21337_limit_v3`（指纹 `81cfd6ee071b992a`），P01 仅归档；本页以下 P01 内容为 2026-12-13 历史记忆，现行以 [AGENTS](../../AGENTS.md)、[STATUS](../../docs/STATUS.md) 为准。

先读 [AGENTS.md](../../AGENTS.md)、[状态](../../docs/STATUS.md)、[DeepSeek Harness 交接](../../docs/P01_ROLES_RELEASE.md)。本次仅完成本地实现。原平台 9 项与飞书工作簿尚待用户另行发起切换，不得仅看配置认定线上变更成功。

## 当前口径

- P01 目标为 `p01_peer_12_4_19` 单仓，指纹 `5fd30d26240fba23`，自 2026-12-14 收盘起。原 `p01_net` 在 2026-12-08 收盘启用，原指纹 `0c8b2d25e984d2e2` 只作基础档与历史。读取 `config.v7.online_snapshot()`，不能单看 `RULE_PROFILE`。
- 预期只留 2 项任务，09:00 和 20:00。首晨只发切换提示，禁止重发旧买单。两项与飞书均核对成功后才移除 7 项研究调度。保留历史工作簿，不创建重复任务。两段目标正文在 [P01_ROLES_HARNESS](../../docs/P01_ROLES_HARNESS.md)。
- 只在完整收盘后建库，信号日前 1 至 120 个交易日内选段。5.5% < 涨幅 ≤ 9.5%，弹性或小弟弱剔除，同群强优先。收盘空仓可拟买首选，次日开盘达到 3% 高开放弃线就跳过，不换仓、不递补。同群弱、回撤 5%、含买入日满 4 天判卖。详情见[手册](../../docs/V7_PLAYBOOK.md)。
- 96 笔回放收益 +1,255.99%、胜率 56.25%、回撤 21.62%。2026 已参与选参，非实盘收益。旧 156 笔含事后名单，114 笔为时点和同仓位约束的基础 P01 对照。
- 流水与持仓靠实际成交登记。未执行买单不能当持仓。优先读 daily 指针及正式快照。只读预检为 `python -m online.p01.roles_preflight`。

## 本机协作约定

1. 本机 Python 优先用 `E:/anaconda3/python.exe`。长任务日志与临时结果分别落在项目内的 `logs/`、`artifacts/` 或独立报告目录，勿覆盖基准和账本。Windows 命令参数避免反斜杠被 `shlex.split` 吞掉。
2. 先核验日期、单位、交易日历和信号可知时点。缺数据写明缺项，不用样例、未来行情或旧结果补成有效信号。区分策略候选、纸面模拟与实盘。收益须交代费用、回撤口径、样本范围和不可成交假设，不承诺未来表现。
3. 基础档案复核要查看 `as_backtest_args()`、`as_command()`、`scripts/v7_review.py`、生产消费方和参数摘要。调整买卖点或撮合时，检查有信号日和逐笔差异。保持基准凭证与原始记录，避免为通过测试修改旧事实。研究约束见 [RESEARCH_GOVERNANCE](../../docs/RESEARCH_GOVERNANCE.md)。
4. 文档、层表、面板与飞书说明应一致。索引和自检命令见 [AGENTS.md](../../AGENTS.md)。完整测试另含 `scripts/selftest.py`、`scripts/smoke_v7.py`、`scripts/quant_v7.py doctor`，旧系统冒烟为 `scripts/smoke.py`。角色版 `--harness` 会写 P01 工作簿，`--no-push` 仍写本地，`push` 重发前要检查基准日。不得仅为检查运行带推送或真实写表的命令。

本次整理前的 v12 原文保留在本机 `.workbuddy/memory/archive/MEMORY-before-doc-alignment-20261212.md`（目录不入库），其中的旧参数、任务与故障描述只用于追溯。
