# lib/lab — 策略实验副本（插件专用）

这个目录是**插件内的实验引擎**，目的是让「策略」Tab 可以试组合、跑回测，
而**绝不改动本地选股/回测系统**。

## 来源与纪律

| 文件 | 来源（快照） | 说明 |
|---|---|---|
| `pick_lab.py` | `scripts/pick_v7.py`（2026-12-02 23:08 快照） | 选股实验副本；比原版多 `--tech` |
| `backtest_lab.py` | `research/rebuild/topdown_v9.py`（同一时刻快照） | 回测实验副本；比原版多 `--tech` |
| `tech.py` | 新写 | 技术信号计算（MACD/KDJ/RSI/MA60/量能/新高/连涨/布林） |

规则：

1. **只读本地引擎，不回写。** 本地 `pick_v7.py` / `topdown_v9.py` 的任何改动都
   不会自动进入这里；需要同步时**重新拷贝**并在本文件记录日期，再叠回 `--tech` 补丁。
2. **数据与参数来源。** 副本读取仓库行情、概念及行业表，并同时使用插件内的实验预设。生产账户的成交与卖出规则以主项目为准。
3. **快照校验日期。** 2026-12-02 同参数对照时，选股同票，2026 区间回测同为 15 笔、+32.69%、最大回撤 18.65%。生产 `full_net` 的五年复盘请使用 `scripts/v7_review.py`。
4. **实验参数只影响面板。** 生产链路（quant_v7、飞书、每日自动选股）仍然调用
   `scripts/pick_v7.py`，不会经过这个目录。

## 技术信号口径

`tech.py` 输入矩阵：C 收盘、H 最高、L 最低、A 成交额（元），全部 PIT：
第 i 行只用 <= i 的数据，与 v7 买点同日判定、次日开盘成交，无未来函数。

| key | 条件 |
|---|---|
| macdGold | DIF 上穿 DEA（12/26/9） |
| kdjGold | K 上穿 D（9,3,3） |
| rsiOversold | RSI(14) < 30 |
| aboveMa60 | 收盘 > MA60 |
| volumeSurge | 成交额 > 2 × 前 5 日均额 |
| newHigh60 | 收盘 > 前 60 日最高收盘 |
| upStreak | 连涨 >= 3 日 |
| bollBreak | 收盘 > 布林上轨（20, 2σ） |

勾选多个 = **AND**（全部满足），在 pick_lab 里各自记一层漏斗（S26..S33）。

## 个股层新增过滤（选股 + 回测）

| 参数 | 口径 | 选股 | 回测 |
|---|---|---|---|
| 换手率区间 | 信号日 `turnover_rate`（%），留空 = 不限 | pick_lab `--turn-min/--turn-max` | topdown `--turn-min/--turn-max`（原生） |
| 最小赔率 | (压力−现价)/(现价−支撑)：压力=近20日最高，创新高用 1×ATR20 外推；支撑=MA7/MA28/近20日最低中低于现价者；0=不限 | pick_lab `--min-rr` | topdown `--min-rr`（原生，veto=candidate） |

赔率函数在 pick_lab 里是 topdown `_rr_tech` 的逐行复制，保证两边同口径。
选股结果表会直接显示每只票的「换手 / 赔率」。

## 进阶回测参数（仅回测）

后端白名单透传：`entry_mode`、`breakout_mode`、`rank`、`sector_rank`、
`exit_mode`、`exit_ma56`、`exit_false_break`、`exit_resistance`、
`turn_min/max`、`min_rr`、`rr_veto`、`etf_score`、`min_resonance`、
`min_share_chg`、`max_per_sec`、`market_buf`、`concept_pool`、`bear_mode`、`market_ma28`。

留空 = 不下发 = 跟随基线。
