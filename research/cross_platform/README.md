# 跨平台经验雷达 CROSS-RADAR-v1

> 博主推荐已转为仅追踪。历史文字重算只保留[第三版](weibo_verified_recalc3.py)，旧结论不能代替带实际抓取时戳的[当前台账](../../docs/WEIBO_KOL_RADAR_V1.md)。见[结项记录](../LESSONS.md)。

采集时的历史语料快照为**13018 篇**（微博4608 / 知乎2962 / B站字幕1037+B站标题96+B站搜索4315）；贴吧正文被反爬拦截，未计入。

## 使用边界

盘中荐股追踪见[微博博主流程](../../docs/WEIBO_KOL_RADAR_V1.md)。本目录中的 `weibo_kol_portfolio.py` 用旧语料单独评估 MA20 条件。大部分早期采集和探索脚本在模块顶层执行，导入可能访问网络或改写本地语料。仅阅读项目时请直接查看源码。

## 采集
- `collect_weibo_mass.py`：微博多关键词/多页，主采集器；
- `collect_zhihu_mass.py`：知乎多关键词搜索+正文，失败保留摘要；
- `collect_zhihu.py` / `collect_weibo.py`：早期小样本采集；
- `collect_tieba.py` / `collect_tieba_links.py`：贴吧尝试（正文/搜索页被反爬，未纳入）；
- `build_bili_meta.py`：B站无字幕视频的标题/简介补充；

## 统计/验证
- `build_manifest.py`：生成语料总清单与分母；
- `keyword_stats_mass.py`：跨平台主题频次；
- `weak_to_strong.py`：弱转强事件验证；

## 结论
- 语料扩容不改变首轮结论：弱转强无稳定超额，回马枪仅纸面，暂无 P01 增量；
- 详见[跨平台语料报告](../../docs/CROSS_PLATFORM_RADAR_V1.md)。
- 状态：研究；P01 未改。

## 博主推荐

- [现行盘中流程与验证](../../docs/WEIBO_KOL_RADAR_V1.md) 对应 `scripts/weibo_intraday_scan.py` 和 `scripts/feishu_blogger_ledger_sync.py`。
- `weibo_kol_portfolio.py` 使用旧文本样本离线比较前收盘与 MA20，按事件汇总净胜率和笔均净涨跌。其输入为 `artifacts/weibo_kol/analysis2.json` 的 `rows` 字段，运行 `weibo_kol_report.py` 会覆盖这份旧样本。历史排名不能代替盘中台账。
- `weibo_classify_pool.py` 导入即改写 `classified_bloggers.json`，会影响后续盘中订阅名单。`stock_score` 统计关键词命中，不能解释为交易表现。
