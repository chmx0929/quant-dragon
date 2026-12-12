# QuantBox 策略实验室

`lib/quant-backend.js` 把面板请求转换为命令行参数，再从子进程标准输出读取结果。实验脚本分别源自选股和回测历史实现，后续分开维护。之前的比对数字仅对应当时的数据与代码。即使结果中的 `rule_profile` 显示 `p01_net`，也只表明读取了该配置，实际过滤条件、成交假设和数据仍可能不同。

| 操作 | 路由与实现 | 默认报告 | 行情与执行 |
|---|---|---|---|
| 实验选股 | `/api/quantdragon/lab/screen` → `pick_lab.py` | `reports/_lab_pick.json` | 优先 `marketx_live.pkl`，缺失时取最新日期快照。只生成候选 |
| 实验回测 | `/api/quantdragon/lab/backtest` → `backtest_lab.py` | `reports/_lab_bt.json` | 路由取最新 `marketx_20220104_YYYYMMDD.pkl`，找不到时尝试 20261203 历史路径。面板传 `--cost 0`，结果按毛收益计算 |

直接运行 `backtest_lab.py` 时，默认缓存和 `--end` 固定在 20261127。更换窗口需同时核对 `--cache` 和 `--end`。选股默认按日期解析行业及成员，实验回测使用静态行业和概念表。`insec` 排序先看板块强度，再取当日涨幅较弱的个股，最后取自板块低点涨幅较大的个股。

## 与主项目的边界

- `/api/quantbox/screener` 的本地分支使用 `scripts/screen_v7.py` 转调 `scripts/pick_v7.py`，输出到临时路径。P01 正式收盘任务走 `scripts/quant_v7.py run`。`scripts/v7_review.py` 使用 `research/rebuild/topdown_v9.py` 做正式复盘。`full_net` 是历史配置。
- `data/plugin/quantbox_schemes.json` 是面板快照，V7 版本由 `scripts/export_panel_v7.py` 导出。修改面板实验表单不会更新该快照。`bt*.json` 与 `sentiment_hist.json` 为插件历史实验文件，后者供实验回测情绪参数读取。
- 两个路由固定实验报告路径，每次成功运行会覆盖各自上次结果。选股漏斗写临时文件并在请求结束时清理。CLI 允许直接指定 `--out`、`--funnel-out` 或 `--dump-cands`，参数指向哪里就写哪里，勿指向正式产物。
- 脚本共享本地行情、行业、概念和部分配置。选股可能联网查交易日、补市值与分钟数据，更新 `data/alt/basic_daily_<日期>.pkl`、`data/minute/tail30_cache.pkl`。回测会在线请求上证指数日线。两个脚本从自身所在目录向上定位仓库根目录，需保留 `dsh-plugin-v2/lib/lab/` 目录层级。

## 技术信号与漏斗

`tech.py` 对收盘、最高、最低和成交额矩阵按信号日计算指标。选股和回测均将多选条件按 AND 组合。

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

实验选股按首次不通过的条件剔除，每只股票只计一次。技术条件合并记在 `LAB_TECH`，换手区间记在 `LAB_TURN`，技术赔率记在 `LAB_RR`。无剔除的层不显示。大盘闸门未过时，原始诊断的 `check.mode` 为 `gate_blocked`，`unevaluated` 表示尚未逐票评估的数量。接口仅返回简化计数。

## 参数差异

- `ma_period` 只在实验选股映射为 `--entry-ma`。实验回测的突破定义由 `--breakout-mode` 控制。
- `--turn-min`、`--turn-max` 按信号日换手率百分数过滤。`--min-rr` 默认 0，启用后比较上行空间与下行空间的比值。支撑取 MA7、MA28 和前 20 日最低价中低于现价的最高值。前 20 日高点高于现价时用其差值作上行空间，否则选股用此前 20 日平均高低价差，回测用含当日的 ATR20。回测还可用 `--rr-veto` 选择候选或下单阶段。
- 进阶回测参数由 `quant-backend.js` 的 `LAB_CHOICES`、`LAB_NUM` 过滤，包括形态、排序、卖出模式、共振和板块上限等。留空时先看宿主是否显式传值，再看脚本默认值。
