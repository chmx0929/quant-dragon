# -*- coding: utf-8 -*-
"""quant.limit_up —— 涨停梯队、题材阶段、中军。

模块分工
--------
| 模块 | 产出 | 说明 |
|:--|:--|:--|
| `engine.py` | `data/limit_up/ladder_<date>.json` | 一天的全流程：涨停明细 → 主板非 ST 池 → 梯队 → 冻结落盘 |
| `ladder.py` | `LadderRow` / `ThemeLadder` | 梯队结构与龙头判定（连板最高 → 开板最少 → 封板最早） |
| `stage.py` | `StageResult` | 题材阶段（启动/发酵/高潮/分歧/退潮），依赖板块指数日线 |
| `theme_ctx.py` | `ThemeContext` | 成分股 ∩ 主板 ∩ 非 ST + 当日行情 + 涨停映射，三条选股路径共用 |
| `zhongjun.py` / `zhongjun_scan.py` | `ZhongJunCandidate` | 中军（大市值 + 大成交）识别，用于判断承接力度 |
| `ths_index.py` | 指数定位 / 成分 | 旧实现，保留 `find_ths_index_legacy`；新代码走 `quant.ths_concept` |

两条常被踩的口径
----------------
1. **涨停池只认主板非 ST**（`MAIN_BOARD_PREFIX` 且不在 ST 名单）——含 ST 会让连板高度虚高。
2. `stage` 的 `buy_allowed` 是**提示**，不是可下单闸门；真正的闸门在 `engine.pick`。
"""
