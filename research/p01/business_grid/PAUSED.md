# 业务概念研究 · 暂停记录

**2026-12-16 07:36（上海时间）已按要求停止本轮 7 个进程。** 未设自动续跑。没有改生产配置、任务、飞书或实盘账簿。下列命令参数只供核对原任务，不表示已恢复或排期。

[阶段结论与交易规则](RESULTS.md) · [读数看板](../../../artifacts/p01_business_replacement_20261215/stage/index.html) · [报告数据指纹](../../../artifacts/p01_business_replacement_20261215/stage/manifest.json) · [代码导航](discovery/README.md)

## 已完成的范围

- 主比较为 [W 口径](discovery/GUARDED.md)，位于 [strict/guarded](../../../artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/guarded/)。对两方应用相同的立案和限售补充排除，按收盘和次晨两次核查。较早的 Z 口径位于上一级 strict 目录，只作敏感性对照。
- 原三层网格在 W 口径已经跑完[线上分类](../../../artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/guarded/combined/matched/all/by_strategy/online/summary.json)和[同群优先](../../../artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/guarded/combined/matched/all/by_strategy/recent_priority/summary.json)。每类为 6,561 个个股条件 × 112,616 个买方 × 3,250 个卖方，参数坐标各 2,401,339,122,000。复用相同交易路径后，分别实算 828,423,255,430 与 1,037,067,941,000 组。坐标数不等于独立策略数。其余分类未跑齐，不能宣称全任务完成。
- [双分支开盘与退出交叉](discovery/decision_cross.py)在 X0、X3、X66、X117、X120、X473 上，分别为两侧各 5 档开盘限制 × 419 个退出参数，配 12 个切换条件，合计 316,009,800 项。其后另测分支证据与 60,384 个反弹参照参数。A21337 没有穷举前述全部交叉条件。各轮搜索结果不可直接相乘。
- 主报告只使用截止 2026-12-04 的完整账本。看板列 4 套方案 × 5 个起点，14,172 行每日记录与 1,112 行拟单包含重叠账户。统计按单一方案和起点过滤，勿把重复订单计入总笔数。

## 停止时断点

下表进度按最后已写出的分片或日志。最后一批在停止时可能未写完。日志数不能代替全部原文已验证、账户已对账或试验已完成的标记。

| 记录的模块与参数 | 最后进度 | 待核对 |
|---|---|---|
| `guarded gpu --modes backed` | [3,000 / 6,561](../../../artifacts/p01_business_replacement_20261215/guard_full_backed.log)，60 个完整分片 | W 的 backed 尚未完成，后续 agree、clear 与联合比较未完成 |
| `strict_cross gpu --modes clear` | [1,150 / 6,561](../../../artifacts/p01_business_replacement_20261215/z_full_clear.log)，23 个完整分片 | Z 的 priority、backed、agree 已完成，其他口径不能共用 W 的分片 |
| `release_source retrieve` | [9,750 / 12,321](../../../artifacts/p01_business_replacement_20261215/rq_docs.log) | 日志有 4 项失败，存在未下载及未按原文核对的限售记录 |
| `catalog_resolved` | [600 / 1,001](../../../artifacts/p01_business_replacement_20261215/cr_all.log) | 换股结算影响复核尚未汇总 |
| `voter_loss catalog market width` | [catalog 801 / 1,001](../../../artifacts/p01_business_replacement_20261215/vote_zero.log) | 已记 48 次受影响记录，须去重核查，market 与 width 尚待核查 |
| `pool_execution width` | [154 / 256](../../../artifacts/p01_business_replacement_20261215/bp_exec_width.log) | 市场宽度组合的执行复核未结束 |
| `anchor_extension --last 20261215` | [正式接续未完成](../../../artifacts/p01_business_replacement_20261215/af_20261215.log) | 试运行通过，正式结果未验收，不能当作 12 月 15 日或 16 日业绩 |

[待核对的原文笔记](../../../artifacts/p01_business_replacement_20261215/discovery/pending/anchor_notes.csv)中有 39 条初读草稿、35 条待初读，共 74 条。文件位于研究产物目录，未加入任何 `reviewed_*.csv`，未参与选股或回测。原文中的行业用语、研发项目、供应链及上市公司公开答复都需要区分，不能凭词语命中认定主营或龙头。

## 断点与封存边界

- 工作目录为项目根目录，研究入口前缀为 `E:/anaconda3/python.exe -m research.p01.business_grid.discovery.reviewed strict`。上表第一列为对应模块和参数。GPU 分片每 50 个个股条件写一份，最后一片可较短。必须核对版本、输入哈希与完整分片。其他任务需按各程序核对缓存、失败项和最终校验，不能直接跳到日志行号。
- [12 组参照参数接续方案](discovery/ANCHOR_EXTENSION.md)及[参数锁](../../../artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/guarded/relearn/tapes/decisions/witness/history/anchors/accounts/extension/locked.json)已在 12 月 16 日开市前固定。锁文件 SHA-256 为 `3d6a94c6f0d391f4d2588b0aa354250458c925bd25a8d695dc6c5cb2e446b14e`。如日后获准继续，应先核对锁及父级依赖，再单独验收截至 12 月 15 日的接续。已有部分中间文件不能当成验收成功。
- 看板和表格只依赖既有账本，重建方式见[报告复核](REPLAY.md)。本机产物位于 [artifacts](../../../artifacts/p01_business_replacement_20261215/)，单独复制源码不会带上被 Git 忽略的数据。仅查看阶段结果不需要重建网格、补数据或调用线上入口。
