# 复算和证据索引

[结论](README.md) · [年度](ANNUAL.md) · [成交与风险](EVIDENCE.md) · [选择前记录](PROTOCOL.md) · [历史证据限制](../../../docs/A21337_VALIDATION.md) · [上轮方法](../REPRODUCE.md)

## 怎样独立复算

在项目根目录运行。默认检查 13 个阶段的清单、CSV 行数与 SHA-256，复核可读表和代码、文档摘要。`--replay` 在新的临时目录用同一套封存输入重建，并比较每个阶段解压后的原始 CSV。`--only review` 和 `--only failures` 可分别复查最后两项压力。均不运行正式任务或远端操作，不覆盖任何旧版结果。

```powershell
$p = 'E:/anaconda3/python.exe'
& $p -B -X utf8 -m research.renewal_v4_20261220.finalists
& $p -B -X utf8 -m research.renewal_v4_20261220.finalists --replay --threads 12
```

本次从原始包重建并对齐全部 13 个阶段。前 11 个阶段一次复算，新增标题、分钟故障各自从新目录重建核查。共 81 张表 454,595 行，包括基准、同义规则和重叠窗口，不是独立样本数。较大的表保存在阶段目录的 `detail.zip`。下例读取交易日的原始订单。根目录 [candidates.csv](candidates.csv) 是近期 17 个代表方案的可读摘录，快慢侧和同日拆单可能同价，按信号日合并计算收益。盘中根数为严格穿价的分钟数。

```python
from research.renewal_v4_20261220.finalists import archive

orders = archive.read("details", "orders")
print(orders[(orders.tag == "GH45") & (orders.start == 20250116)])
```

## 先选再核

日期分割、评分权重和九个维度的规模在[追加探索计划](PROTOCOL.md)中固定，具体离散选项在[网格](grid.py)。该计划是在看过原两轮后确定的，不能理解为原始盲测。`PROTOCOL.md` 的 LF 文本摘要为 `71b5c752641d259a48458316ec5d528b463acfec989b54669b3e220438962b53`。没有按压力成绩回调评分。最终建议另列综合取舍。

- 829,440 个位置。2017 至注册制前、注册制至直接竞价前、2025-01-16 至 2025 年末、近期四段，各七种估价或扰动，加注册制总段正常估价。共 29 组、24,053,760 条账户路径。2025 年子段只用于 2026 起点重选，不重复计入三段总分。分数全用历史截止前物理截断的数据。另在近期及注册制起点从头运行，逐日净值和各矩阵主估价摘要比对。全矩阵仅存量化至 1e−8 的数值摘要、分布、入选行与邻域，需逐行时可通过 `grid.evaluate` 重算。
- 期限扰动只平移两侧领涨和突破的基准到期门，慢侧分批的日序保持不动。市况扰动不改变首名。市场列 9、10 的滚动均值逐日与独立计算比对，81 个截断点核对参数日程。`selection.csv` 中的 F、FS 等为[预设评分](PROTOCOL.md)结果。MaxA、MaxR 单独按原收益选。FR 在各切点只用已有历史选参，架构本身已见过本轮历史。FB 与 FR 在 2023-04-10 以前只作回放压力。
- 对注册制段和近期的 18 个新引擎标签，正常与联合延卖各核对 24,174 个账户前缀，每个前缀只给截至当天的数据。另以独立的 Python 记账、订单原价和实际复权份额重建净值。共 3,518 张按竞价成交和 3,878 张按盘中成交，其他为未成交尝试。主估价在当日某分钟有价格覆盖，不等于首根穿价分钟就存在该价格。首次严格穿价估值与逐单实现另行对齐。
- 等波动收益只事后计算。报价扰动用 0、正负 5 及 10 基点，持有期和上限用 0、正负 1 日，适用的持仓和市况门用 0、正负 1 及 5 分，固定随机种子。重新撮合实际账户，既不调用回测热启动，也不因无法成交改换另一只。
- 12 个连续等长块按账户对数变化计算，整段保留跨块交易和现金。对每一组 6 块取对数增长最高的网格行，观察互补 6 块中的全网格百分位。共 924 种分法。注册制后、近期低于对半水平的比例分别约 8.77%、1.19%。这种折半次序会用到未来块，**只能做事后诊断**，不可把它当成前向年化表现或无过拟合证明。符号压力也只覆盖本轮，不能校正此前二千多万次尝试。
- 公告情景只使用历史包列明的需复核标题。收盘否决会去除该日原首名、当日退出可见标记和之后 20 日活跃度。原始市场与首名的观测秩分不重训，不补选次名。晨核否决只阻止当天新增。两个发生时点各自枚举，不把未证实标题解释为禁买名单。

## 各阶段

| 目录 | 核查内容 | 可从这里开始 |
|---|---|---|
| search | 全网格、分期、配置与分轴分布 | [入选](search/selection.csv) · [参数](search/config.csv) · [摘要](search/digests.csv) |
| details | 逐年、逐笔、双侧账、成交、逐日截断及早段 | [年度](details/annual.csv) · [现金与成交明细](details/detail.zip) · [分钟复核](details/proof.csv) |
| verification | 从冻结额重算买入股数、逐份盯市与现金 | [现金](verification/cash.csv) · [订单](verification/execution.csv) |
| context | 交易本身收益、对数归因、市场分组和两端证据 | [覆盖](context/coverage.csv) · [交易](context/detail.zip) |
| regimes | 相对 v4 的按模块分解，九组 512 个组合再加 256 组中间状态 | [贡献](regimes/allocation.csv) |
| intraday | 首根不利界、分钟开价、第五根、第十根、延卖与错过开盘 | [收益](intraday/summary.csv) · [贡献](intraday/allocation.csv) |
| stress | 逐日执行压力、实际半量、滚动起点 | [清单](stress/manifest.json) |
| resilience | 共同故障和只让选定方案受影响，九类日历 | [分布](resilience/summary.csv) |
| trials | 829,440 个组合的连续账户对数差、符号翻转和折半 | [成对及全族](trials/signs.csv) · [折半](trials/half.csv) |
| stability | 4,096 组参数扰动、重抽区间和等长窗口 | [滚动比较](stability/rolling.csv) · [清单](stability/manifest.json) |
| dependence | 逐笔取消、最大轮次、分批、调拨和续持 | [规则关闭](dependence/components.csv) · [最差漏单](dependence/missing.csv) |
| review | 收盘与次晨否决全部组合 | [标题清单](review/titles.csv) · [分布](review/summary.csv) |
| failures | 分钟估价下漏买、买卖各一次和双日中断 | [成对比较](failures/relative.csv) · [极值](failures/minimum.csv) |

`failures` 中 B 表示当天不接受买入，S 表示不能卖出。`cross` 允许买卖失败发生在同一天，`outage` 是两天都不能买卖。`affected` 按至少一方终值变化统计。`review` 和 `failures` 均保持买卖顺序。两种估价不混在同一个比较内。所有历史结果都受[原始证据缺口](../../../docs/A21337_VALIDATION.md)限制。
