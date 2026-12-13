# 策略研究 · 概念角色

把原来的盘中主题和主观核心票研究归到同一个问题下。板块或概念发生一轮行情后，识别龙头、中军、跟随、弹性等角色，同一只股票可承担多个角色。再检查后续条件能否提供可执行的买卖点。

## 日线、盘中和展示的边界

最新日线研究使用 [同轮多角色库](rotation/README.md)和 [P01 联合试验](../p01/roles/README.md)。两个主检验都未通过。5.5% 突破、开盘涨幅低于 3%、[买前避弱及持仓时遇弱卖](../p01/roles/FILTERS.md)与三仓分散均为事后试验。2026 年已参与选参。后续仅将价格联动 12/4/19 单仓实现为[本地目标](../../docs/P01_ROLES_RELEASE.md)，平台任务另行切换。[复算指引](../p01/roles/REPLAY.md)列出快照与指纹。

| 分支 | 当前用途 | 依据和限制 |
|---|---|---|
| 价格联动与主题代理 | 同一轮每个角色可以多只，同股可兼任。逐日收盘确认，价格组不依赖当前分类，主题代理剔除地域、指数、分类事件等 | [独立策略](rotation/README.md)第 6 项否决。市场回稳时重回均线的示例对延迟买入敏感 |
| 联合 P01 | 候选范围、排序、入场价、同伴走弱、持有和分仓 | [第 7 项与后续探索](../p01/roles/README.md)。核心优先未改善，价格联动的买前避弱、跟随弱替换普通卖点需新样本验证 |
| 原第 5 项日线 | 保留两组三仓历史对照。主表均衡侧重收益与风险，周五缩量弹性作为低暴露对照。每组在申万二级和细分行业分别核对 | [冻结协议](../subjective/CORE_PROTOCOL.md)、[交易规则和参数](../subjective/CORE_METHOD.md)、[原始零费结果](../subjective/CORE_RESULTS.md)。事前冻结组复核失败，这两个假设来自事后筛选，均未上线 |
| 盘中主题 | 复核成员是否当时可用、分钟成交次序，以及用代理数据会产生多大偏差 | [分钟 V7](../theme_intraday/BACKTEST_V7.md)、[分钟回放程序](intraday/backtest_minute_v7.py)、[追加确认](intraday/optimize_touch_vwap.py)。事件样本不足以确立独立策略，不能把事件笔均串成组合复利 |

只有盘后取得并核验当日完整数据才能更新核心票库。角色确认日之前不可使用该角色，也不可把今天的成分或末日名单回填到历史。日线账户收盘后决策，最早在后续交易日按规则模拟成交。原价判断限价和实际开盘，跨除权按对应交易日因子换算，不能直接比较原价与复权价。[周五展示库](../theme_intraday/CORE_HISTORY.md)仅作展示，不替代任何历史可见名单。周更时间不决定所有方案的交易日。

## 只读复核

新研究用 `python -m research.p01.roles` 查日线对照。`research.concept_roles` 保留原第 5 项的固定成交同费核对与单角色分钟证据，保护旧的 JSON 输出。`compare` 只查原日线，`intraday` 只查原分钟。`validate` 校验第 5 项的归档。

```powershell
python -m research.p01.roles
python -m research.p01.roles --check
python -m research.concept_roles
python -m research.concept_roles compare --period last47
python -m research.concept_roles intraday
python -m research.concept_roles validate
```

- [同成本核对](compare.py)读取本机[日净值](../../artifacts/subjective/p01_core_costs_20261213/net_nav.csv)和[原统计](../../artifacts/subjective/p01_core_costs_20261213/same_period.csv)，复算收益、回撤并核对胜率。往返 0.36908%，共同区间为 2022-01-04 至 2026-12-04 共 1,192 个交易日。末 47 日始于 2026-09-23，沿用区间前真实模拟持仓，分母为已平仓笔数。期末权益含未平仓浮盈亏。这里没有重新选股或重撮合。
- [同口径研究报告](../../artifacts/subjective/p01_core_costs_20261213/REPORT.md)中均衡细分行业累计 +288.09%、最大回撤 17.48%，申万 +223.78%、回撤 21.74%。周五缩量弹性申万 +20.49%、回撤 5.01%，滑点加倍时 −11.15%。单看最高历史曲线会遗漏行业口径差异、暴露和成本敏感性。两项都需新的前向证据。
- [原看板](../../artifacts/subjective/roles_20261213/dashboard.html)和[全项目看板](../../artifacts/backtests/dashboard.html)中的原第 5 项日线账户均为零费用、至 2026-12-11。不能与上述同期净收益混用。两类快照缺失时根据原始方法恢复资料，不允许自动改用最新行情。
- `validate` 比较研究协议、源码和结果指纹，验证归档是否变化。通过验证不等于排除所有前视或证明未来有效。

## 保留的路径

日线的 [corelab](../subjective/corelab/__main__.py) 和 `core_data.py` 是已冻结的研究源，旧查询、原协议和结果路径保留。手工想法、JSON 条件试验见[通用工具](../subjective/README.md)。盘中回放的三份实现已移到 `intraday/`，原 `research/theme_intraday/scripts/` 同名命令仍可调用。周更采集、原始资料与 `backtest_v7_corrected.json` 保持原位置。回放和周更命令可能写入或联网，操作前查对应文档。
