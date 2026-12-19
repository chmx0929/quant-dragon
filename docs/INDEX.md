# 维护索引

本机默认 `a21337_limit_v4`，指纹 `bf664a9aff884408`，2026-12-18 生效。先读[状态](STATUS.md)和[项目约定](../AGENTS.md)。

| 工作 | 入口 |
|---|---|
| 核对首跑、晨核、漏斗与逐笔更正 | [2026-12-19 离线核验](A21337_V4_AUDIT.md) |
| 看今天的任务和异常处理 | [执行交接](A21337_HARNESS.md) · [飞书与持仓](A21337_FEISHU.md) |
| 理解选股、预算和卖点 | [完整规则](A21337_STRATEGY.md) · [配置](../config/a21337.py) · [分支调仓](../online/a21337/sizing.py) |
| 交接、核账、确认没有污染历史 | [生产验收](A21337_PRODUCTION.md) · [摘要和版本链](../online/a21337/archive.py) · [账本](../online/a21337/portfolio.py) |
| 评估模拟表现与风险 | [分年度及压力测试](A21337_VALIDATION.md) · [离线复现](../tests/release/README.md) |
| 查数据与磁盘清理记录 | [数据清单](DATA_MANIFEST.md) · [空间与归档](ARTIFACTS.md) |
| 区分本机入口和其他工具 | [命令索引](../scripts/README.md) · [项目边界](PROJECTS.md) |
