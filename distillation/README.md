# distillation — 十一位博主经验蒸馏独立研究目录

本目录集中存放 B 站博主视频抓取、文本/关键帧语料、多博主经验蒸馏与选股候选假设。**只读研究，不接入生产**：不导入 \`config/\`、\`engine/\`、\`online/\`、\`scripts/quant_v7.py\`，不修改 P01 参数、任务或飞书表。

## 定位：学习经验，不是从视频里抄荐股

**本目录不把博主提到的个股当股票池，不做“视频推荐哪只就买哪只”，也不做跟单。**

要学习的是博主的：

1. **市场状态判断**：冰点/退潮/分歧/高潮/修复、仓位、回撤、国家队/散户情绪；
2. **题材阶段判断**：主线、启动/发酵/高潮/分歧/退潮、切换；
3. **选股标准**：龙头/中军/弹性/小弟、放量/缩量、突破/回踩、资金净额、开板/炸板；
4. **卖点与风控**：什么情况去弱留强、什么情况兑现/休息、什么情况不能追；
5. **观察方法**：每日复盘顺序、盘面证据、反对意见和适用边界。

然后把这些经验转成**可回测的候选假设/特征**，映射到 P01/角色单仓已有层或新增候选层：

\`\`\`text
视频/字幕/关键帧
  → 逐条结构化：市场阶段、题材、操作倾向、技术/风控条件
  → 提炼跨博主共识/分歧
  → 映射到选股层：市场门 / 板块层 / 个股层 / 退出层
  → 量化定义（PIT、无前视、可计算）
  → 与P01/角色单仓同口径回测、样本外复核
  → 只有通过准入的才进入研究候选，不直接上生产
\`\`\`

**个股提及只作关注度/语料观察，不作为推荐、股票池或买入依据。**

## 视频×行情结合（V3）

蒸馏不只针对视频文本。每条视频按盘后日期对齐当日市场状态与未来1/3/5日结果：

- 上证1/3/5日收益、MA7/20/56、多头/空头/震荡；
- 情绪温度（低<40、中40-70、高≥70）；
- 涨停家数（低<50、中50-80、高≥80）、跌停、炸板；
- 上涨/下跌家数、成交额；
- 次日open→close、未来3日/5日close-to-close。

核心发现：**同一句“退潮/冰点/反弹”在低情绪和高情绪下含义不同，必须条件化使用**。详见 \`DISTILLATION_V3.md\`。

## V4候选验证（D1/D9/D10/D11）

按建议先对四个候选做可回测验证，结果是**没有可直接接入P01的新过滤器**：

- **D1 多UP风险共识**：不通过。宽口径风险标签在候选和96笔上都不悲观；阶段风险（冰点/退潮）只在2025-26候选偏负，2022-24无样本，且96笔方向相反；
- **D9 放量/缩量过左峰**：不通过，方向为负；过60/120日左峰、放量过左峰在候选和96笔均更差；缩量过左峰在P01量能约束下无样本；
- **D10 汇金/国家队卖出**：未验证；本机缺汇金/国家队持仓、宽基ETF申赎或可追溯卖出数据；
- **D11 涨停/炸板/连板温度**：未形成干净增量门；涨停≥80偏正但与现有门重叠、训练段走平；最高连板≥10偏负但样本少；炸板率不稳定；
- 同时修正了V3上下文的炸板/跌停数据源：原脚本从只含涨停的 limit_list.pkl 读 Z/D，导致 broken/limit_down 恒为0；现改用 limit_list_z/d。

详见 `DISTILLATION_V4.md` 和 `analysis/v4_validation.json`。

## V5 跟进：D10宽基ETF代理、D11账户级检验

- **D10代理不成立**：宽基ETF份额下降（赎回）没有对应更差次日，反而偏正；该代理只是全市场申赎，不是汇金持仓，D10仍缺真实数据；
- **D11账户级**：基线96笔+1255.99%、逐笔回撤18.31%；跳过最高连板≥10后84笔+1304.31%、回撤16.01%，但改善集中在2022、2026反向、阈值≥8到≥11差异大，不稳定；
- 只做涨停≥80（40笔+363.68%）、跳过炸板≥30（73笔+696.75%）、D1风险跳过均变差；
- 结论：仍无新的P01过滤器；下一步转向D2/D3/D4等未验证候选，或补真实国家队数据。

详见 `DISTILLATION_V5.md` 和 `analysis/v5_validation.json`。

## V6 候选验证：D3中军净额/龙头开板、D4题材阶段

- **D3 不通过**：候选层中军净额<0不区分收益；龙头开板反而偏正（+1.0% vs +0.1%，训练/检验同向）；持仓观察245日中225日龙头开板，次日收益+0.9% vs +0.6%，不支持提前卖；
- **D4 不通过**：行业20日/60日涨幅前20%在训练段为负、检验段为正，符号翻转；早期阶段无稳定增量；
- 仅事件研究，未做完整组合重放；未改P01。

详见 `DISTILLATION_V6.md` 和 `analysis/v6_validation.json`。

## V7 候选验证：D13指数/成交额/主线轮动

- 指数趋势、成交额、行业主线、扩散、轮动均未形成稳定市场门；
- 候选层指数/成交额/扩散在训练/检验段方向不一致；96笔跳过指数MA20下/bear/轮动高均大幅少赚；
- 仅“跳过行业扩散前20%”表面略好（+1334% vs +1256%），但训练段为负、只跳19笔，不稳定；
- D5分时数据已确认存在（5780个分钟parquet），留待下一轮单独验证；未改P01。

详见 `DISTILLATION_V7.md` 和 `analysis/v7_validation.json`。

## V8 候选验证：D5分时抗跌/主动修复

- 信号日分时特征（close_loc、VWAP溢价、下午、尾盘、低点修复）均无稳定区分；96笔也无优势；
- 次日开盘30分钟确认只能用于延迟买入；按10:00入场后first30强弱无优势；开盘价口径的强结果属于机械相关/单位问题，已纠正；
- 不通过；未改P01；D12竞价/D2国家队留待后续。

详见 `DISTILLATION_V8.md` 和 `analysis/v8_validation.json`。

## V9 剩余两项：D12竞价/主力图形、D2国家队/韭菜情绪

- **D12不通过**：信号日竞价强度无稳定增量；买入日竞价涨幅≥0反而更差（+0.2% vs+0.6%）；竞价跳过规则账户均大幅少赚；只有竞价量价，无逐笔委托/封单，不能当主力图形；
- **D2代理不通过**：宽基ETF份额增加（国家队买入代理）更弱、赎回更强；两融/散户资金无单调风险；96笔账户跳过全部变差；真实汇金/开户/股吧数据仍缺；
- 13个候选均已覆盖；不再围绕96笔反复调参；未改P01。

详见 `DISTILLATION_V9.md` 和 `analysis/v9_validation.json`。

## 2023-2026 细概念弹性票图（67个）

- 只取同群弹性角色（mask&4），按全区间年化波动率取前20只高波动篮子；上证指数虚线作波动参考；
- 篮子波动普遍55%-96%（上证15%），与大盘明显分化；
- 索引：`analysis/elastic_theme_cycles/README.md`；PDF：`analysis/elastic_theme_cycles/elastic_theme_cycles_2023_2026.pdf`；人形机器人：`analysis/elastic_theme_cycles/concepts/humanoid_robot.png`；
- 报告：`REPORT_2023_2026_ELASTIC_THEME_CYCLES.md`；脚本：`scripts/build_elastic_theme_cycles.py`；数据：`analysis/elastic_theme_cycles/elastic_theme_cycles.json`。

## 2023-2026 更细颗粒度概念图（62个）

- 细概念池：同花顺概念成员1-600只，剔除机器人1256/AI1095/新能源车1086/华为1012等宽概念；
- 同群龙头+中军为主，THS只作归类；机器人拆成人形机器人/减速器/传感器/机器视觉/工业母机/PEEK材料等；
- 索引：`analysis/fine_theme_cycles/README.md`；PDF：`analysis/fine_theme_cycles/fine_theme_cycles_2023_2026.pdf`；减速器：`analysis/fine_theme_cycles/concepts/reducer.png`；
- 报告：`REPORT_2023_2026_FINE_THEME_CYCLES.md`；脚本：`scripts/build_fine_theme_cycles.py`；数据：`analysis/fine_theme_cycles/fine_theme_cycles.json`。

## 2023-2026 同群主线主题全量图（93个）

- 以同群龙头+中军为主、同花顺概念/行业仅作归类；93个主题（44概念+49行业）单图 + PDF；
- 索引：`analysis/theme_cycles/README.md`；PDF：`analysis/theme_cycles/theme_cycles_2023_2026.pdf`；机器人：`analysis/theme_cycles/concepts/robot.png`；
- 报告：`REPORT_2023_2026_THEME_CYCLES.md`；脚本：`scripts/build_theme_cycles.py`；数据：`analysis/theme_cycles/theme_cycles.json`。

## 概念区间位置与弹性票

- 报告：research/p01/CONCEPT_RANGE_POSITION_250.md；图：analysis/elastic_theme_cycles/range_position_250.png；数据：analysis/elastic_theme_cycles/range_position_250.json；
- 250日窗口高低点；当前位置=(当前-低)/(高-低)；63个细概念；弹性票按当前简称剔除ST/退市；

## 全量388概念近250交易日区间走势图

- 387张单图：analysis/all_concepts_250/charts/；PDF：analysis/all_concepts_250/all_concepts_250d_trend.pdf（387页）；索引：analysis/all_concepts_250/TREND_250D_README.md；报告：research/p01/ALL_CONCEPTS_250D_CHARTS.md；
- 窗口 i-250..i（251交易日）；同群弹性篮子指数；标250日高/低/当前与区间位置；

## 全量388个同花顺概念（同群过滤）

- 388概念：同群相关（任一角色）→同群弹性（mask&4，剔除ST/退市）→高波动前20篮子；250日区间位置；代表弹性票（市值≤800亿，388表内出现次数最多/最少，同次数取波动率更大）；
- 387个有效；1个无同群相关（科创次新股）；报告：research/p01/ALL_CONCEPTS_250.md；数据：analysis/all_concepts_250/all_concepts_position_tickets.json；

## 更细题材（华为链/AI/算力，19个）

- 华为昇腾、华为鲲鹏、华为欧拉、华为海思、华为盘古、华为数字能源、华为手机、鸿蒙、DeepSeek、智谱AI、多模态AI、AI语料、AI PC、AI手机、AI视频、AI眼镜、英伟达、AIGC、AIDC；
- 报告：research/p01/CONCEPT_SUBTHEMES_250.md；图：analysis/subtheme_cycles/subtheme_cycles_2023_2026.pdf；索引：analysis/subtheme_cycles/README.md；
- 同群弹性角色全波段 + 高波动篮子 + 250日区间位置 + 代表弹性票（最多/最少）；

## 概念代表弹性票

- 每细概念只保留1只代表弹性票：市值≤800亿；在63概念弹性票表中出现次数最多；同次数取波动率更大；并增加“出现最少”列（同候选池、次数最少、并列取波动率更大）；
- 数据：analysis/elastic_theme_cycles/ticket_selection_250.json；脚本：research/p01/select_representative_tickets.py；详见 CONCEPT_RANGE_POSITION_250.md；

## 概念距250日窗口高点

- 线上核对：线上无250日高点规则；250交易日用于板块低点；回撤高点是买入以来；
- 报告：`research/p01/CONCEPT_HIGH_DISTANCE_250.md`；数据：`analysis/elastic_theme_cycles/high_distance_250.json`（65个细概念弹性篮子，按250交易日窗口 i-250..i 最高收盘）；

## 2023年至今单个概念/行业波动

- 机器人概念2023-2026等权指数+同群热度（高潮/低谷）：`REPORT_2023_2026_CONCEPT_CYCLES.md`；
- 图：`analysis/2023_2026_机器人概念_cycle.png`；8个概念对照：`analysis/2023_2026_concept_cycles_gallery.png`；
- 脚本支持任意概念/行业：`scripts/plot_concept_cycles.py --concept 机器人概念`、`--sector 电力`；
- 数据：`analysis/2023_2026_robot_concept_index.csv`、`analysis/2023_2026_robot_concept_heat.csv`。

## 2023年至今波动折线图

- 上证指数2023-01-03至2026-12-14波动折线：`REPORT_2023_2026_VOLATILITY_CHART.md`；
- 单图：`analysis/2023_2026_sse_line.png`；组合图（走势+20日滚动波动率+同群热度）：`analysis/2023_2026_market_volatility.png`；
- 脚本：`scripts/plot_2023_2026_volatility.py`；序列：`analysis/2023_2026_market_series.csv`、`analysis/2023_2026_same_group_daily.csv`。

## 2025→2026年同群行情时间线

按角色库同群波段，整理2025-01-02至2026-12-14的行业/概念对照：

- 2026年：8个阶段 + 12个月明细，见 `REPORT_2026_SAME_GROUP_TIMELINE.md`、`analysis/2026_timeline.json`（脚本 `scripts/build_2026_timeline.py`）；
- 2025→2026年：2025年8个阶段 + 2025年月度明细 + 2026对照，见 `REPORT_2025_2026_SAME_GROUP_TIMELINE.md`、`analysis/2025_timeline.json`（脚本 `scripts/build_2025_timeline.py`）；
- 2025年共1070个波段/191个交易日，2025-2026合计2218个波段/385个交易日。

## 目录

| 路径 | 内容 |
|---|---|
| \`README.md\` | 本说明 |
| \`DISTILLATION_V1.md\` | 六位博主经验蒸馏、选股候选假设与验证优先级 |
| \`DISTILLATION_V2.md\` | 九位扩展版：新增股林盟主、桃哥复盘、陈小群，D9-D11候选 |
| \`DISTILLATION_V3.md\` | 十位版：视频×行情上下文结合蒸馏，条件化风险/题材规则 |
| \`DISTILLATION_V4.md\` | 候选验证：D1多UP风险共识、D9过左峰、D10国家队、D11涨停/炸板/连板 |
| \`DISTILLATION_V2.md\` | 九位博主扩展版蒸馏（新增股林盟主、桃哥复盘、陈小群o） |
| \`reports/\` | 全量研究报告、补全版历史报告 |
| \`reports/legacy/\` | 早期UP研究（QL/UP_RADAR/UP_DISTILL/向阳单视频） |
| \`scripts/\` | 抓取、字幕/ASR、抽帧、语料分析、蒸馏脚本 |
| \`analysis/\` | 覆盖度、结构化统计、蒸馏规则JSON、后台日志 |
| \`data/lists/\` | 九位UP全量视频清单 |
| \`data/subtitles/\` | wbi字幕/原始字幕备份（部分字幕存在错配，见报告） |
| \`data/videos/\` | 视频逐条JSON（标题、ASR、关键帧OCR）；本地数据，不提交Git |

## 数据范围

| UP | UID | 视频 | 文本 | 关键帧5帧 | 有帧 |
|---|---|---:|---:|---:|---:|
| 擒龙先生 | 3546929266952873 | 263 | 263 | 263 | 263 |
| 来去由心 | 11430504 | 16 | 16 | 16 | 16 |
| 牛散赵哥 | 1593359860 | 436 | 436 | 436 | 436 |
| 土豆看财报 | 3706972811561025 | 244 | 233 | 244 | 244 |
| 海螺复盘 | 471949556 | 1319 | 1292 | 1289 | 1312 |
| _向阳阳阳阳 | 3706966528494365 | 216 | 216 | 215 | 216 |
| 股林盟主_ | 1124741569 | 25 | 25（ASR） | 25 | 25 |
| 桃哥复盘- | 625315686 | 1500 | 1424（字幕+ASR） | 1377 | 1490 |
| 陈小群o | 95391373 | 116 | 115（已有+补） | 91 | 112 |
| 财经导师大将之风 | 415328137 | 161 | 161（ASR） | 120 | 132 |
| 新晋作手 | 1730633213 | 561 | 561（wbi+ASR） | 559 | 559 |
| 合计 | — | 4857 | 4742 | 4635 | 4805 |

准确帧数/缺失以 \`analysis/coverage_*.json\` 为准。

**全量帧状态（2026-12-15 完成一轮全量）**：
- 4857条全部尝试过 videoshot 抽帧；至少1帧 **4805条（98.9%）**；
- 5帧完整 **4635条（95.4%）**；
- 222条不足5帧：其中52条源站无可用videoshot（0帧），170条源站只返回2–4个索引；不是任务未跑完；
- 文本4742条，缺115条（无可用音轨/字幕），不可补。

## 关键数据说明

- B站 \`player/v2\` 的AI字幕存在严重错配（如股票标题对应游戏/电影/科普字幕）；
- 本项目改用 \`player/wbi/v2\`（aid+cid）取字幕，缺失/低置信度由音轨ASR补齐；
- 牛散赵哥304条错配字幕已全部改用ASR；
- 音频/字幕不可得的少量视频只保留标题与抽帧；
- 前10位文本缺失115（土豆11、海螺27、桃哥76、陈小群1）；大将之风161条已全部ASR；
- 新晋作手561条：wbi字幕174条 + ASR补齐，已全部有文本；全量文本4742/4857；
- 关键帧OCR是真实视频抽帧（videoshot），不是标题/字幕替代。

## 任务完成状态

- \`fetch_frames_full.py\`：全量5帧OCR一轮已完成，无剩余后台任务；
- \`collect_xinjin.py\`：新晋作手561条文本已全部完成；
- \`analyze_corpus.py\`：已生成当前覆盖度、UP画像与统计；
- \`distill_experience.py\` / \`market_context_distill.py\`：已生成候选假设与视频×行情统计；
- 本目录任务不运行生产任务，不写飞书，不改P01。

## 结论一句话

> 多博主经验适合蒸馏为**市场风险/题材阶段/风控语料**与少量可验证的选股候选假设；现有统计不支持“照视频/照荐股”直接产生稳定alpha。把经验用在“怎么筛、什么时候筛、什么时候不筛”，而不是“视频说买哪只就买哪只”。
