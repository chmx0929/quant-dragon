# 量化看盘 QuantBox

> Phase 1：以 **LeekBox（韭菜盒子）v0.19.5** 的 MIT 源码为基线，做一比一功能复刻，
> 并新增「策略」Tab（原「量化」Tab 让位）接 quant-dragon 的本地策略实验室。
>
> 旧 `dsh-quant-dragon`（量化选股）入口已移除；其 host 路由已并入
> `lib/quant-backend.js`，所以 QuantBox 的量化 Tab 不依赖旧插件。旧源码归档在
> `archive/dsh-plugin-20261114/`。

## 功能

LeekBox 标签（「选股」已并入「策略」实验室，不再单独占一个 Tab）：

| Tab | 功能 |
|---|---|
| 大盘 | 上证/深成/创业板/科创50 指数、市场情绪温度计、涨跌停/炸板/封板率/连板 |
| 行情 | 搜索、沪深A股/主板/非主板等榜单、板块、龙虎榜 |
| 自选 | 分组、持仓成本/浮盈、价格预警、导入导出 |
| 快讯 | 新浪/东财/金十 7×24 三源聚合 |
| 分析 | AI 个股分析（服务端代理模型调用） |

新增：

| Tab | 功能 |
|---|---|
| 策略 | 大盘（闸门：上证收盘 ≥ MA_N，N 可填、0=不看；市场范围：排除 ST/创业板/科创板/北交所 + 上市天数 + 上证成交额下限）/ 板块 / 个股三层约束，默认/宽松/严格预设一屏切换；一屏内跑 `scripts/pick_v7.py` 选股与 `research/rebuild/topdown_v9.py` 回测，结果直接出表（点击行看 K 线），0 只时显示逐层漏斗（按「通过多少只进入下一层」读，条件写成正向）。接口 `/api/quantdragon/lab/screen`、`/api/quantdragon/lab/backtest` |
| 量化（暂未挂在标签栏） | 今日 / 低吸 / 策略 / 健康 / 台账 / 回测 / 计划书；代码与渲染分支保留，可在 `panel.js` 的 TABS 里加回来 |

## 实验能力（插件内，不动本地选股/回测引擎）

策略 Tab 跑的是**插件内副本**：`lib/lab/pick_lab.py` + `lib/lab/backtest_lab.py`
（本地 `scripts/pick_v7.py` / `research/rebuild/topdown_v9.py` 的快照，只多了实验开关；
不传实验参数时与本地引擎逐位一致）。生产链路（quant_v7 / 飞书 / 每日自动选股）仍然
调用本地脚本，不经过这里。详见 `lib/lab/README.md`。

- **个股层新增**：换手率区间（信号日 turnover_rate）；最小赔率（压力空间/支撑空间，
  压力=近20日最高、创新高用 1×ATR20 外推，支撑=MA7/MA28/近20日最低中低于现价者）。
- **技术信号（AND）**：MACD金叉 / KDJ金叉 / RSI超卖<30 / 站上MA60 / 放量>2× /
  创60日新高 / 连涨≥3 / 破布林上轨；选股与回测同时生效，漏斗各占一层（S26..S33）。
- **进阶参数（仅回测）**：买入形态、突破定义、排序键、板块排序、卖出模式、破MA56、
  假突破止损、触压卖出、换手区间、最小赔率、ETF评分、概念共振、单板块上限、
  大盘缓冲、概念池、熊市模式 —— 留空 = 跟随基线。

## 数据源

- Phase 1 沿用 LeekBox 的公开适配器：腾讯行情、东方财富榜单/F10、新浪/东财/金十快讯。
- 策略 Tab：直接起本地 python（`E:/anaconda3/python.exe`，可用 `QUANT_DRAGON_PY` 覆盖）跑 quant-dragon 的 v7 选股 / v9 回测，读本地行情缓存；不联网、不下单。
  股票池口径（板块前缀 / ST / 次新股）全部走 `config/v7.py` 的 `BOARD_PREFIXES` + `excluded_prefixes()` 单一源，
  UI 的「市场范围」只是开关，不在前端另写一份代码段。
  子进程固定 `PYTHONIOENCODING=utf-8`：Windows 的 Python 默认按 cp936 写管道，中文会变成 `���`。
- 分析取数：日 K 走「腾讯 fqkline 优先、东财兜底」（东财 push2his 会整段不可用，
  只调它会出现「图上能看 K 线、分析里没有 K 线」）；新闻抓 3 源各 100 条，
  个股新闻为空时补 3 条大盘快讯并在 prompt 里单列「大盘新闻（非个股）」。
- 漏斗：选股接口每次带 `--funnel-out <临时文件>`，后端压缩成「每层剔除/剩余」计数后删文件，
  响应里的 `funnel` 直接在面板画条形图；大盘成交额闸门拦下时 `funnel=null`，面板改画 `market_gate`。
- 量化 Tab（保留未挂）：quant-dragon 的本地 `data/live`、`artifacts/current_strategy_health.json`、`data/strategy/current.json`、`data/live/track_state.json`。
- `/api/quantbox/rank` 在东方财富 clist 失败时会回退到本地 EOD 快照
  （先跑 `python scripts/export_quantbox_rank.py` 生成 `data/plugin/quantbox_rank.json`）。

> Phase 2A 已完成：量化 Tab 含今日/策略/健康/台账/回测；rank/search/news/indices 加本地回退；
> 选股器与 K线/板块的完全本地化仍在 Phase 2B。

## 安装

已链接到 desktop profile：

```
C:\Users\chmx0\.dsh\profiles\desktop\node_modules\dsh-quantbox -> E:\quant-dragon\dsh-plugin-v2
```

`cordis.patch.yml` 追加：

```yaml
- insert:
    - id: quantbox
      name: 'dsh-quantbox'
```

## 路由

`/api/quantbox/*`：health / indices / quote / kline / search / rank / sector / sentiment /
longhu / news / watchlist / alerts / screener / analysis。

`/api/quantdragon/*`：health / summary / playbook / screen / backtest / lab/screen / lab/backtest。

## 改前端

浏览器半边只在 `vendor/dsh-leekbox/src/client/` 里改，然后：

```
cd vendor/dsh-leekbox && node build.mjs
copy lib\client.js ..\..\dsh-plugin-v2\lib\client.js
```

前端产物刷新页面即可生效；`lib/quant-backend.js` 这类 host 改动要重启宿主
（或走 `dsh-market` 的自重启）才生效。

## 许可与归属

本目录包含 **dsh-leekbox**（Copyright (c) SuCriss, MIT）的修改版本。
原始项目：https://github.com/SuCriss/dsh-leekbox
修改：品牌改为「量化看盘」、路由前缀 `/api/quantbox`、持久化文件改为 `.quantbox-*`、
新增「量化」Tab 与本地 EOD rank fallback。详见 `NOTICE.md` 与 `LICENSE`。
