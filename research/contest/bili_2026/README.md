# B站博主蒸馏策略赛（BiliDistill v1）

## 目标

把两个B站UP的全部视频蒸馏成可回测规则/观察池，建立独立策略，和现有P01打擂；不修改P01。

## UP

- A: https://space.bilibili.com/3706966528494365/upload/video
- B: https://space.bilibili.com/95391373/upload/video

## 流程

1. 采集全部视频元数据（BVID/标题/时长/发布日/是否充电专属）；
2. 过滤非股票/非复盘内容；
3. 公开视频：下载音轨 -> ffmpeg切30秒 -> DeepSeek ASR；关键帧 -> DeepSeek OCR；
4. 结构化为：股票池/买卖条件/仓位/风控/市场判断；
5. 在独立目录实现信号，使用与P01相同的数据口径、T+1、0.36908%成本；
6. 同一区间回测 + 时间外推；与P01对比收益/回撤/胜率；
7. 只有通过门槛才考虑独立小资金；不并入P01。

## 隔离

- 本目录独立，不改config/v7.py、不改P01参数、不改生产任务；
- 全部为研究纸面。

## 当前状态

- 326条视频元数据已入库；278条公开视频ASR完成；
- UP A标题/情绪策略回测为负；UP B教学规则无直接可回测信号；
- **结论：BiliDistill v1不采用，P01不变**；详见 FINAL_RESULT.md。

## 结果索引

- [FINAL_RESULT.md](FINAL_RESULT.md)：BiliDistill v1最终结论
- [STRATEGY_METHOD_V1.md](STRATEGY_METHOD_V1.md)：向阳阳阳阳方法论日线版
- [MINUTE_TEST_RESULT.md](MINUTE_TEST_RESULT.md)：分钟K线版
- [METHOD_LAYERS.md](METHOD_LAYERS.md)：大盘/板块ETF/个股/仓位四层
- [P01_OPTIMIZATION.md](P01_OPTIMIZATION.md)：P01四项候选全路径（全部不采用）
- [SIMILAR_UP_SCAN.md](SIMILAR_UP_SCAN.md)：306作者/406视频扫描，15候选/45ASR，ETF轮动近似失败

## 结论

- 充电视频可访问，47/47已转写（旧cookies未登录导致此前跳过）；
- 原两UP 326视频/278公开ASR；新7UP 2066条仅清单；
- 没有任何外部策略跑赢P01；P01未改。
