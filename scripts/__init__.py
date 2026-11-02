# -*- coding: utf-8 -*-
"""scripts —— 可直接执行的入口脚本集合。

定位
----
本包**不是通用库**：每个文件都是「一个任务一个入口」（`python scripts/xxx.py --args`）。
少数模块因被复用而被 import（如 `scripts.backtest_ab_tx.la_check`），但那是例外。

活性分类（自动化生成，不要手改）
--------------------------------
`scripts/README.md` 由 `gen_scripts_index.py` 机械生成，按引用证据把每个脚本分档：

| 档 | 含义 | 删了会怎样 |
|:--|:--|:--|
| **A** 线上活跃 | 在 `DAILY_PIPELINE` 明列 ∨ 被自动化跑 ∨ 被 live 代码引用 | **线上会坏** |
| **B** 工具活跃 | 被其它 `.py` 代码引用 ∨ 被 README/FINDINGS 收录 ∨ 被自检覆盖 | 丢可复现性 |
| **C** 疑似孤儿 | 以上全无 | 唯一「可考虑归档」的一档 |

一致性校验：`E:/anaconda3/python.exe scripts/gen_scripts_index.py --check`

★ 三个约定
1. 引用判定走 **AST**（代码引用），不算注释/docstring —— 文本搜索会把「注释里随口一提」当依赖。
2. 新增脚本若属每日流水线，必须在生成器的 `DAILY_PIPELINE` 里**明列并附依据**，
   否则会被漏判到 B 档（自动化提示词存在应用侧，仓库里只有执行记录）。
3. 写完 `reports/` 或改过代码，都要重跑 `gen_scripts_index.py` 与 `selftest.py`。
"""
