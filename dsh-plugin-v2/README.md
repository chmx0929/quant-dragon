# 量化看盘 QuantBox

QuantBox 基于 LeekBox v0.19.5，保留大盘、行情、自选、快讯和分析功能。「策略」标签打开插件实验室。P01 正式规则由 [config/v7.py](../config/v7.py) 定义，自 2026-12-08 收盘信号起为 `p01_net`。`full_net` 属于历史档案。正式规则见[主策略说明](../docs/V7_STRATEGY.md)。

## 根据需求找入口

| 需求 | 入口 | 数据与结果 |
|---|---|---|
| 查看策略说明快照 | `GET /api/quantbox/quant/schemes`，在 `lib/index.js` 注册 | 读取 `data/plugin/quantbox_schemes.json`。V7 快照由 `scripts/export_panel_v7.py` 生成，展示时先核对引擎、生成时间和行情日期 |
| 从实验室试选股或回测 | `POST /api/quantdragon/lab/screen`、`POST /api/quantdragon/lab/backtest` | `lib/quant-backend.js` 调用插件内的 `lib/lab/pick_lab.py`、`lib/lab/backtest_lab.py`，见[实验室说明](lib/lab/README.md) |
| 使用独立筛选器 | `POST /api/quantbox/screener` | 默认经 `lib/index.js` → `scripts/screen_v7.py` → `scripts/pick_v7.py`，按表单生成临时结果。`engine=leekbox` 走另一套筛选器 |
| 查看 P01 正式收盘计划 | `scripts/quant_v7.py run` | 主项目调用 `scripts/pick_v7.py`，卖点见 `scripts/exit_v7.py`。插件实验结果不参与收盘任务 |
| 核对 P01 周复盘 | `scripts/v7_review.py` | 按正式配置回放 `research/rebuild/topdown_v9.py` 并汇总近期纸面信号，写入 `reports/v7-review-<日期>.md`。`--no-run` 会复用既有回测数据，需核对数据日期与参数 |

`POST /api/quantbox/quant/schemes/refresh` 启动 `scripts/quantbox_refresh.py`。无原快照或原引擎为 `v7-local` 时运行 V7 导出器。旧版字典格式走 legacy 导出流程，无法识别的快照会报错。刷新快照与运行实验是两个操作。旧版「量化」标签在代码中保留，当前未挂到标签栏。其概览还可能读取 `data/strategy/current.json`，与上述面板快照分开。

## 数据与隔离边界

- 实验报告默认写入 `reports/_lab_pick.json`、`reports/_lab_bt.json`。实验选股漏斗使用临时文件，接口返回计数后清理。手动指定 `--out`、`--funnel-out` 或 `--dump-cands` 时请使用独立路径，避免覆盖主项目产物。
- 两个副本共享主项目数据和部分配置。选股可能联网补齐市值、尾盘等缓存，回测会请求上证指数数据。实验选股优先读取 `marketx_live.pkl`，面板回测查找日期快照，二者结束日期可能不同。实验面板回测按毛收益展示。
- 大盘、行情、快讯等仍使用腾讯、东方财富、新浪、金十等适配器。`/api/quantbox/rank` 可回退到 `scripts/export_quantbox_rank.py` 生成的 `data/plugin/quantbox_rank.json`。分析功能会调用服务端模型代理。
- `QUANT_DRAGON_ROOT`、`QUANT_DRAGON_PY` 可调整宿主部分路径。实验脚本从自身所在目录向上定位仓库根目录，支持按原结构迁移。子进程使用 UTF-8 输出。

## 安装

以下是本机 desktop profile 的目录链接示例，实际安装请核对宿主配置。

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

`lib/index.js` 注册 `/api/quantbox/*`。`lib/quant-backend.js` 注册 `/api/quantdragon/*`，后者还保留旧版 `summary`、`playbook`、`screen`、`backtest` 等接口。旧 `/api/quantdragon/screen` 引用 `scripts/screen_conditions.py`，当前仓库缺少该脚本。独立本地筛选请使用 `/api/quantbox/screener`。

## 改前端

浏览器端源码位于仓库根目录下的 `vendor/dsh-leekbox/src/client/`。修改后可从仓库根目录运行以下 PowerShell 命令。

```
Set-Location vendor/dsh-leekbox
node build.mjs
Copy-Item -LiteralPath lib/client.js -Destination ../../dsh-plugin-v2/lib/client.js
```

前端产物刷新页面即可生效；`lib/quant-backend.js` 这类 host 改动要重启宿主
（或走 `dsh-market` 的自重启）才生效。

## 许可与归属

本目录包含 **dsh-leekbox**（Copyright (c) SuCriss, MIT）的修改版本。
原始项目：https://github.com/SuCriss/dsh-leekbox
修改：品牌改为「量化看盘」、路由前缀 `/api/quantbox`、持久化文件改为 `.quantbox-*`、
新增「量化」Tab 与本地 EOD rank fallback。详见 `NOTICE.md` 与 `LICENSE`。
