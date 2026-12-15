# B 站博主研究 · BiliDistill v1

独立研究，未接入 P01、微博盘中任务或真实账户。这里的 UP A 为 [3706966528494365](https://space.bilibili.com/3706966528494365/upload/video)，UP B 为 [95391373](https://space.bilibili.com/95391373/upload/video)。不能把标题中的观察名单当作实际推荐或成交记录。

## 先看哪些结果

- [复核报告](FINAL_RESULT.md)记录 2026-12-12 的语料与策略核对。326 条视频中 325 条已转写，含 278 条公开和 47 条充电专属。另 7 位作者的 2066 条视频只做了清单。访问和覆盖仅代表采集当时。
- [标题观察池](UP_A_TITLE_BACKTEST.md)按视频统计命中，并按实际入场日合并组合。仅 UP A 有可评估标题。UP B 的首板教学脚本另以涨停表中连板数为 1 的股票做近似，未把视频发布日期当作荐股日。
- [教学形态复核](../../../distillation/reports/legacy/UP_DISTILL_V1.md)使用另一套事件定义，首板要求此前 5 个交易日未涨停，统计 3、5、10 日结果。其分母与上面的首板试验不同。

## 本地核对

从仓库根目录运行。需要本地 `artifacts/bili_contest/` 语料、前复权日线、历史证券主表和相应涨停表。以下命令均不写飞书。前 3 条去掉 `--dry-run` 将更新本地研究 JSON，最后一条仅打印统计。

```powershell
python research/contest/bili_2026/upA_title_backtest.py --dry-run
python research/contest/bili_2026/upA_title_backtest.py --up B --dry-run
python research/contest/bili_2026/full_analysis.py --dry-run
python research/contest/bili_2026/first_board_test.py
```

## 旧实验及外部操作

- [BiliMethod 日线](STRATEGY_METHOD_V1.md)使用静态股票名称，保留历史近似。[旧分钟实验](MINUTE_TEST_RESULT.md)存在前视和价格混用，已撤回结论。它与[盘中主题 V7](../../theme_intraday/BACKTEST_V7.md)是两套代码。
- [视频方法与研究假设](METHOD_LAYERS.md)、[P01 历史优化试验](P01_OPTIMIZATION.md)、[相似作者扫描](SIMILAR_UP_SCAN.md)均只供追溯。P01 现行规则见[操作手册](../../../docs/V7_PLAYBOOK.md)。
- 视频获取、搜索和转写脚本可能读取本地登录态、访问外部服务或生成语料。旧版日线、分钟、P01 变体等脚本有顶层执行代码，导入就可能启动回测并改写本地结果。阅读源码无需导入。
