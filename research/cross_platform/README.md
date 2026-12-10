# 跨平台经验雷达 CROSS-RADAR-v1

当前语料：**13018 篇**（微博4608 / 知乎2962 / B站字幕1037+B站标题96+B站搜索4315）；贴吧正文被反爬拦截，未计入。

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
- 详见 `docs/CROSS_PLATFORM_RADAR_V1.md`；
- 状态：研究；P01 未改。

- `../../scripts/weibo_kol_snapshot.py`：每交易日盘前写飞书「博主荐股追踪」。
