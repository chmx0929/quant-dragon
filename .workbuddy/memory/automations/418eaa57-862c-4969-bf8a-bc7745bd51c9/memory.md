# 自动化执行记忆 · quant_system run（工作日 08:05 主盘前选股）

## 2026-11-09 08:05 首次记录
- 命令 `scripts/quant_system.py run`：退出码 0，耗时 330s，push_overall=sent（仅 file+console）。
- ★ 发现口径缺陷（重要，后续必查）：`quant_system.py` 的 `[run]` 摘要把选股产物解析成
  `data/live/pick_20261108_2147.json`（11-08 用户指定口径旧档，0 推荐），据此生成的
  `reports/push/daily_20261109.md` 写「今日不买 0 只」；而本次 engine.pick 真实产物为
  `data/live/pick_20261106_0813.json`（as_of=20261106，可下单 1 只，祥和实业 603500.SH）。
  成因：产物路径按文件名排序取最大（20261108 > 20261106），未解析 `[pick] → <path>`。
  ⇒ 出现「push 0 只 / panorama 结论 1 只」双口径，需人工裁决；已在当日汇报中如实披露。
- 其它异常：push 标题基准日写成执行日 20261109（口径应为信号日 20261106）；
  `panorama_report` 梯队区块注入失败（UnboundLocalError `_lt`）；ladder/theme_pick/playbook
  三个 freeze 均 refused（保留旧档）。
- 策略健康：滚动 12 月年化 +8.06%（截至 20261027，阈值 15%）⚠ 疑似失效，建议持仓上限 6 只。
- 汇报采用策略：push 原文照抄（0 只→今天不买）+ 单列「口径冲突」段引真实产物，不自补名单。

## 2026-11-10 08:06 执行（信号日 20261109 · 预开盘）
- 退出码 0，推荐 1 只（旭升集团 603305.SH / 汽车零部件 / 预测超额 -0.16% / 止损 10.95），耗时 217.7s。
- ★ 昨日「产物路径按文件名排序」缺陷未复现：本次产物 = `data/live/pick_20261109_0809.json`，与 `[pick] →` 行一致，as_of=20261109、moment=preopen、push 与 panorama 口径一致（均 1 只）。
- push 状态 `sent`（sent=2 / failed=0 / skipped=0）= 仅 file+console；`config/quant_system.toml` 的 wecom/serverchan/smtp 均为空。
- 策略健康沿用旧值：滚动 12 月年化 +8.06%（截至 20261027，阈值 15%），建议持仓上限 6 只，⚠ 失效告警；LAST_RUN 登记时间仍为 2026-11-03（管线段未刷新，非本次新增）。
- 已知常驻告警（非故障）：ladder/theme_pick/playbook 三个 freeze 均 refused 保留旧档；题材「一般零售」「燃气Ⅱ」未绑定 A 股同花顺指数；4 个题材处分歧期不出个股。
- 日志文件 `artifacts/quant_system_run_<基准日>.log` 为**追加式**，含当日多次运行块；取结论须定位最后一个 `===== <时间> =====` 块，不能整文件 tail。

## 2026-11-11 08:18 执行（信号日 20261110 · 预开盘）
- 两条命令均退出码 0（quant_system run 155.7s + concept_ladder），推送到 file+console。
- 推荐 1 只：奋达科技 002681.SZ（家用电器/消费电子，止损 4.27，持 3 日）；产物 `data/live/pick_20261110_0820.json`，与 `[pick] →` 一致；当日舆情增量刷新 1517→1994 行（+477）。
- 策略健康沿用旧值 ⚠：滚动 12 月年化 +8.06%（截至 20261027，阈值 15%），建议 ≤6 只；LAST_RUN 仍为 2026-11-03。
- ★ 新发现：`scripts/concept_ladder.py` 产出的 `artifacts/concept_ladder.json` 里 `date=20261109`，而同一 run 的 engine ladder 基准日为 20261110 ⇒ 该脚本自带基准日解析存在 T-2 偏移（疑 prev_trading_day 而非 latest_completed），梯队数字比当日实际滞后一天。汇报时已在行内标注基准日。
- 舆情口径：今日条数/强信号数取 `pick.json → theme_meta.by_theme` 各题材 `news_count`/`news_strong` 求和（本次 19/13）；活跃题材按 `news_max_score` 排序取前 3。
- 已知常驻告警未变：ladder freeze refused 保留旧档。

## 2026-11-12 08:23 执行（信号日 20261111 · 预开盘）
- 两条命令均退出码 0（quant_system run 53.9s + concept_ladder 1s）。产物 `data/live/pick_20261111_0823.json`（as_of=20261111/preopen），n=0。
- 0 只原因：regime=range（收 3680.64、MA20 3675.29 且 MA20 下行）⇒ 震荡市制度性清空，非数据缺失。
- `[run]` 摘要仍报「未能从日志解析产物，回退到 pick_20261111_0823.json」——本次回退目标恰为本次产物，结论一致，但解析缺陷未修（11-09 同款）。
- `artifacts/concept_ladder.json` 自带 date=20261109（T-2 偏移确认，pick 的 ladder_date=20261111），汇报时行内标注梯队档期。
- 舆情求和取自 theme_meta.by_theme：558 条 / 强信号 125 / 9 题材；news_max_score 四题材并列 4.0，按条数破并取 CPO/算力租赁/人工智能。
- 策略健康 ⚠ 沿用：滚动 12 月年化 +8.06%（截至 20261027，阈值 15%），建议 ≤6 只；LAST_RUN 仍 2026-11-03。

## 2026-11-13 08:25 执行（信号日 20261112 · 预开盘）
- 两条命令均退出码 0。quant_system run 总耗时 1150s（≈19min），其中 Ridge 超额模型训练单步 797s ⇒ 本自动化 08:25 触发，成品 08:44 才落地。★ 后续给 quant_system 预留 ≥25min 预算，poll 超时别当失败。
- 产物 `data/live/pick_20261112_0843.json`（as_of=20261112/preopen），n=1：天虹股份 002419.SZ（题材农业，预测超额 +0.26%，止损 4.64）。`[run]` 本次直接认到正确产物，路径解析缺陷未复现。
- 舆情（by_theme 求和）289 条 / 强信号 21 / 活跃题材 CPO(4.0,148)、算力租赁(4.0,86)、人工智能(2.0,49)。
- 外盘 overnight：ixic -0.39 / spx -0.35 / gold -2.38 / oil +0.98，alert=false。
- `artifacts/concept_ladder.json` 仍 date=20261109（较 pick 基准日 20261112 落后 3 个交易日，比此前记录的 T-2 更旧）⇒ 梯队口径滞后加剧，汇报时已行内标注档期，建议后续查该脚本基准日解析。
- 策略健康 ⚠ 未变：滚动 12 月年化 +8.06%（截至 20261027，阈值 15%），建议 ≤6 只，报「失效」。

## 2026-11-16 08:57 执行（信号日 20261113 · 预开盘）
- 两条命令退出码均 0，quant_system run 仅 58.9s（快于 11-13 的 1150s，模型走了缓存训练，非漏跑：heartbeat 报 8 步全非 fail）。
- 产物 `data/live/pick_20261113_0857.json`（as_of=20261113/preopen，`[run]` 直接认到该路径，解析缺陷未复现），n=1：中视传媒 600088.SH（题材影视院线/发酵期，预测超额 -0.22%）。
- ★ 该唯一推荐 `stop_loss=5.36` 对收盘 13.80 等于 -61%，被自身 verdict 标为「过宽（>20% 展示阈值）」——即 STOP_ATR_MULT=12 的灾难刹车位，不是可执行止损；技术备注给的真实结构位是「前低 13.65 / MA20 失守 12.9」。汇报按字段输出 5.36，但心里记：这票的实质风控在 12.9~13.65。
- ★ 策略健康**由失效转正常**：滚动 12 个月年化 +62.29%（截至 20261112，阈值 15%），序列中位 +43.61%/最低 +30.89%，建议持仓上限 3 只（旧记录 8.06%/≤6 只 已过期，来源换成了 `health_equity_current.json`）。
- 舆情（by_theme 求和）31 条 / 强信号 7 / 10 条被跟踪题材；`theme_meta.news_rows=460`（全量匹配行，含 20261113+20261116 合并）与 by_theme 求和口径差很大，按既有约定仍用 by_theme 求和。活跃题材并列 2.0 分按条数破并：储能(14)、锂电池(10)、医疗服务(3)。
- `artifacts/concept_ladder.json` date=20261113，与 pick 的 ladder_date 一致 ⇒ 此前记录的 T-2 偏移本次未复现（ladder_stale_days=0）。
- 外盘 overnight：ixic -0.91 / spx -0.40 / dji +0.10 / hsi -1.55 / a50 -0.60 / gold -1.58 / oil +3.67，alert=false。

## 2026-11-17 08:12
- 执行 `quant_system.py run`（exit 0，68s）+ `concept_ladder.py`（exit 0）
- 基准日 20261116 盘前重算版 pick_20261116_0812.json：可下单 1 只（TCL智家 002668.SZ，一带一路，止损不设/灾难线 5.06）
- 梯队 20261116：AI应用 3家/5板/文投控股 领先；gate=defend（上证空头排列、涨停家数 35→30）；外盘纳指 -2.49% 触发 alert
- 舆情：题材命中 286 条 / 强信号 16 条，CPO 与算力租赁最强

## 2026-11-18 08:11 执行（信号日 20261117 · 预开盘）
- 两条命令退出码均 0（quant_system run 76.9s + concept_ladder）。产物 `data/live/pick_20261117_0812.json`（as_of=20261117/preopen，`[run]` 直接认到该路径），n_buy=1：恒为科技 603496.SH（人工智能/算力租赁/军工）。
- 该推荐 `stop_price=null`、`stop_loss=9.95`（对收盘 20.03 为 -49.6%，12ATR 灾难线，verdict 标「过宽」）⇒ 按「止损 不设（灾难线 9.95）」口径输出，与推送文案一致。
- funnel：15 题材 / 52 只候选 / 1 只可下单 / 34 只观察 / 1 题材未绑定（IT服务Ⅱ，A 股指数目录 1532 条中不存在，常驻告警）。
- 策略健康 ✓ **正常**：滚动 12 月年化 +62.09%（截至 20261117，阈值 15%），序列中位 +43.61%/最低 +30.89%，建议持仓上限 3 只，2026 YTD +22.08%。
- `artifacts/concept_ladder.json` date=20261117，与 pick 基准日一致（无滞后）；top3：算力 6家/3板/华东重机、华为概念 3家/2板/北投科技、AI眼镜 3家/2板/瀛通通讯。
- 舆情（by_theme 求和，15 题材）590 条 / 强信号 65；`theme_meta.news_rows=3375`（全量匹配行，口径差大，仍按 by_theme 求和）。活跃题材按 news_max_score→条数破并：CPO(4.0/166)、人工智能(4.0/150)、半导体(4.0/80)；算力租赁 2.0/120 落选。
- 外盘 overnight：ixic -0.74 / spx -1.03 / dji -1.64 / hsi -1.03 / a50 -0.31 / gold +0.48 / oil -6.35，alert=false。

## 2026-11-19 08:05 执行（信号日 20261118 · 预开盘）
- ★ 首次遇到「bash 后台任务报 EXIT_CODE=127 但 python 仍在跑」：Ridge 超额模型训练单步耗时 ~13min，
  父 shell 被回收报 127，子进程 PID 存活继续跑（08:21 才落产物）。**判据：先查 tasklist python.exe + 日志时间戳，
  不要据此重跑**，否则会并发两个 run 争抢同一产物文件。等待方式：`tasklist` 轮询到无 python.exe 再读日志尾。
- quant_system run 耗时约 16min（08:05→08:21），产物 `data/live/pick_20261118_0821.json`（as_of=20261118/preopen），
  `[pick] →` 直接认到该路径；n_buy=1：航锦科技 000818.SZ（CPO/人工智能/算力租赁/算力）。
- 该推荐 `stop_price=null`、`stop_loss=5.15`（对收盘约 10 元即 -48.8%，12ATR 灾难线，verdict 标「过宽」）⇒ 输出「止损 不设（灾难线 5.15）」。
- funnel：14 题材 / 45 候选 / 1 只可下单 / 34 观察 / 1 题材未绑定（常驻告警）。
- 策略健康 ✓ 正常：滚动 12 月年化 +62.09%（截至 20261117，阈值 15%），建议持仓上限 3 只，2026 YTD +22.08%。
- `artifacts/concept_ladder.json` date=20261118 与 pick 一致；top3（文件排序，按最高板优先）：通信 4家/5板/北纬科技、
  算力 23家/4板/华东重机、GPU 2家/4板/华东重机。注意「通信」家数少但板高排第一，非家数排序。
- 舆情（by_theme 14 题材求和）488 条 / 强信号 95；活跃题材按 news_max_score→条数破并：CPO(4.0/144)、人工智能(4.0/112)、算力租赁(4.0/102)。
- 外盘 overnight：ixic +0.42 / spx -0.23 / dji -1.11 / hsi -0.91 / a50 +0.28 / gold -2.44 / oil -0.91，alert=false。

## 2026-11-20 08:20 执行（信号日 20261119 · 预开盘）
- 两条命令退出码均 0。quant_system run 175.3s（本轮无 Ridge 长训练），产物 `data/live/pick_20261119_0823.json`（as_of=20261119/preopen，`[pick] →` 直接认到该路径）。
- n_buy=1：TCL智家 002668.SZ（人工智能/发酵期，last_close 9.18，买区 8.76~9.03，stop_loss 5.3 = -40.4% 12ATR 灾难线且 `stop_price=null`）⇒ 输出「止损 不设（灾难线 5.3）」。funnel：14 题材 / 51 候选 / 1 可下单 / 38 观察 / 0 未绑定。
- 策略健康 ✓ 正常：滚动 12 月年化 +62.09%（截至 20261117，阈值 15%），建议持仓上限 3 只，2026 YTD +22.08%。
- `artifacts/concept_ladder.json` date=20261119=requested_date（无滞后），10 题材；top3：先进封装 5家/3板/盛剑科技、算力 4家/3板/真视通、光刻机 2家/3板/全筑股份。
- 舆情（by_theme 14 题材求和）539 条 / 强信号 82；活跃题材按 news_max_score→条数破并：算力租赁(4.0/143)、人工智能(4.0/137)、CPO(4.0/99)。
- 外盘 overnight：ixic -2.25 / spx -2.02 / dji -2.19 / hsi -1.95 / a50 +0.04 / gold -1.21 / oil +1.70，**alert=true**（纳指跌超 2%，次日 A 股低开概率 91%）。外盘 alert 不等于策略失效，汇报行 2 仍写「正常」并加注 alert。

## 2026-11-24 08:09 执行（信号日 20261123 · 预开盘）
- 两条命令退出码均 0。quant_system run 18m19s（Ridge 训练单步 825s），产物 `data/live/pick_20261123_0826.json`（as_of=20261123/preopen，`[pick] →` 直接认到该路径，解析缺陷未复现）。★ 注意今日 run 的日志文件名为 `artifacts/quant_system_run_20261123.log`（按信号日命名，非执行日），找日志别按 20261124 找。
- n_buy=1：菜百股份 605599.SH（黄金概念/发酵期，last_close 14.96，买区 14.15~14.65，`stop_price=null`、stop_loss=7.68=−46.7% 12ATR 灾难线，verdict 标「过宽」）⇒ 输出「止损 不设（灾难线 7.68）」。funnel：15 题材 / 52 候选 / 1 可下单 / 46 观察 / 0 未绑定。
- 策略健康 ✓ 正常（沿用 11-17 快照）：roll12 +62.09%（阈值 15%）、建议持仓上限 3 只、contract_hash 42e3aca3773c 与 pick 一致。
- `artifacts/concept_ladder.json` date=20261123=requested_date（无回退、无滞后），48 题材；top3：机器人概念 56家/6板/北纬科技、通信 2家/6板/北纬科技、算力 13家/5板/华东重机（排序按最高板优先，非家数）。
- 舆情（by_theme 15 题材求和）535 条 / 强信号 99；活跃题材按 news_max_score→条数破并：CPO(4.0/156)、算力租赁(4.0/118)、人工智能(4.0/97)。
- 外盘 overnight：ixic **+6.51** / spx +4.73 / dji +3.01 / hsi −0.12 / a50 −0.44 / gold +1.61 / oil −0.85，**alert=true**（纳指涨超 2%，A 股次日高开概率 72%，低吸单更难成交）。纳指单日 +6.51% 属异常大值，未复核数据源，按产物口径输出。

## 2026-11-23 08:15 执行（信号日 20261120 · 预开盘）
- 两条命令退出码均 0。quant_system run 930.4s（≈15.5min，含 Ridge 长训练），产物 `data/live/pick_20261120_0830.json`（as_of=20261120/preopen，`[run]` 直接认到该路径，解析缺陷未复现）。
- 同一基准日已有 2103/0949 两版旧档，本次生成第 3 版；`[run]` 报「输入指纹变化（news_rows/ladder_date/marketx_* 等）⇒ 结果不同属预期」。产物含 `theme_pick_preopen` 分支，执行以盘前版为准。
- n_buy=1：TCL科技 000100.SZ（题材人工智能/PCB，分歧期；last_close 4.90，买区 4.80~4.92，`stop_price=None`、stop_loss=3.28=−33% 12ATR 灾难线，verdict 标「过宽」）⇒ 输出「止损 不设（灾难线 3.28）」。funnel 14 题材 / 37 只（1 可下单 + 36 观察）/ 1 未绑定。
- 策略健康 ✓ 正常（沿用 11-17 快照）：roll12 +62.09%（阈值 15%）、maxDD −13.88%、YTD +22.08%，contract_hash 42e3aca3773c 与 pick 一致；来源 `artifacts/health_equity_current.json`（不在 data/ 下，glob data/** 找不到，须查 artifacts/）。
- `artifacts/concept_ladder.json` date=20261120=requested_date（date_source=自动=最近已完成交易日，无回退），14 题材；top3：算力 3家/4板/真视通、先进封装 3家/4板/盛剑科技、芯片 2家/4板/盛剑科技。
- 舆情（by_theme 14 题材求和）178 条 / 强信号 83；活跃题材按 news_max_score→条数破并：黄金概念(4.0/59)、锂电池(4.0/20)、人工智能(2.0/50)。
- 外盘 overnight：ixic **−5.28** / spx −3.70 / dji −1.93 / hsi −1.89(非隔夜) / a50 −0.03 / gold −4.45 / oil +0.87，alert=true（纳指跌超 2%）。

## 2026-11-25 08:16 执行（信号日 20261124 · 预开盘）
- 两条命令均退出码 0。quant_system run 19m04s（含 Ridge 长训练），产物 `data/live/pick_20261124_0835.json`（as_of=20261124/preopen，`[run]` 直接认到该路径）。同基准日已有 1452/2105 等旧档，本次为盘前重算版（`theme_pick_20261124_preopen.json`），指纹 68206891c716→ad56f6c9040e 变化属预期。
- n_buy=1：巨星农牧 603477.SH（AI应用/分歧期，last_close 15.63，买区 15.05~15.61，`stop_price=null`、stop_loss=7.95=−48.1% 12ATR 灾难线，verdict 标「过宽」）⇒ 输出「止损 不设（灾难线 7.95）」。funnel：15 题材 / 42 候选 / 1 可下单 / 41 观察 / 1 题材未绑定（binding_layer=theme_unbound）。
- 策略健康 ✓ 正常（沿用 11-17 快照 `roll12 +62.09%`，阈值 15%），建议持仓上限 3 只；本次 run 输出中无「⚠ 失效」行，唯一 ⚠ 为指纹差异提示。
- `artifacts/concept_ladder.json` date=20261124=requested_date（无滞后），8 条 top；前三：算力 9家/6板/华东重机、端侧AI 4家/4板/中京电子、地产链 2家/4板/全筑股份（排序按最高板优先，非家数）。
- 舆情（by_theme 求和）429 条 / 强信号 63（仅 5 个题材有数据：人工智能106/22、算力租赁92/3、黄金概念81/31、CPO79/7、消费电子71/0）；`news_rows=3050`。活跃题材按 news_max_score→条数破并：人工智能(4.0/106)、算力租赁(4.0/92)、黄金概念(4.0/81)。
- 外盘 overnight：ixic −1.48 / spx −0.50 / dji +0.85 / hsi −0.73 / a50 +0.69 / gold −0.06 / oil −2.54，alert=false。
- 汇报按要求只输出 5 行，未贴日志；HTML 产物已 present_files。

## 2026-11-26 08:13 执行（信号日 20261125 · 预开盘）
- 两条命令均退出码 0。quant_system run 17m48s（Ridge 长训练，snapshot 后单步 >12min 无心跳属正常，勿重跑）。产物 `data/live/pick_20261125_0830.json`（as_of=20261125/preopen，`theme_pick_20261125_preopen.json` 为执行口径）。同基准日已有 2106 版，本次为盘前重算（指纹 cbf97d→9eb696，属预期）。
- n_buy=1：老百姓 603883.SH（药店/医药商业，退潮期，last_close 14.98，买区 14.11~14.54，`stop_price=null`、stop_loss=8.55=−43% 12ATR 灾难线，verdict 标「过宽」）⇒ 输出「止损 不设（灾难线 8.55）」。funnel：15 题材 / 44 候选 / 1 可下单 / 36 观察 / 2 题材未绑定（光模块、光通信）。
- 策略健康 ✓ 正常（沿用 11-17 快照 roll12 +62.09%，阈值 15%），contract_hash 42e3aca3773c 与 pick 一致。
- 梯队 date=20261125=requested_date（无回退），20 题材；top3：算力 4家/5板/全筑股份、端侧AI 3家/5板/中京电子、地产链 2家/5板/全筑股份（按最高板优先）。
- 舆情（by_theme 15 题材求和）413 条 / 强信号 72；活跃前三 黄金概念(4.0/96)、算力租赁(4.0/87)、人工智能(4.0/81)；news_rows=3135（含 20261126 当日补抓 1618 行）。
- 外盘 overnight：ixic −0.62 / spx −0.25 / dji +0.33 / hsi −1.14 / a50 −1.45 / gold −2.95 / oil +0.47，alert=false。
- 汇报按要求只输出 5 行；HTML 已 present_files。

## 2026-11-27 08:24 执行（信号日 20261126 · 预开盘）
- 两条命令均退出码 0。quant_system run 204.7s（本轮无 Ridge 长训练），产物 `data/live/pick_20261126_0823.json`（as_of=20261126/preopen，`[run]` 直接认到该路径）。指纹 3c44e6621034→a5e5aad613c2（news_rows/ladder_date/concepts_trade_date/themes 变化，属预期）。
- n_buy=1：山东威达 002026.SZ（军工/新能源汽车/通用设备，分歧期，last_close 11.37，买区 11.02~11.43，`stop_price=null`、stop_loss=5.14=−54.2% 12ATR 灾难线，verdict 标「过宽」）⇒ 输出「止损 不设（灾难线 5.14）」。funnel：15 题材 / 50 候选 / 1 可下单 / 45 观察 / 0 未绑定。
- 策略健康 ✓ 正常（沿用 11-17 快照 roll12 +62.09%，阈值 15%），建议持仓上限 3 只，contract_hash 42e3aca3773c，2026 YTD +22.08%。
- 梯队 date=20261126=requested_date（date_source=自动，无回退），8 条 top；前三：光刻胶 2家/7板/盛剑科技、芯片 2家/7板/盛剑科技、地产链 5家/6板/全筑股份（按最高板优先，非家数）。
- 舆情（by_theme 15 题材求和）419 条 / 强信号 65；活跃题材按 news_max_score→条数破并：人工智能(4.0/123)、军工(4.0/94)、算力租赁(4.0/81)；news_rows=3255。
- ★ 外盘 overnight **未刷新**：date=20261125（与 11-26 那次完全相同 ixic−0.62/spx−0.25/gold−2.95/oil+0.47），as_of 已到 20261126 ⇒ 少了昨夜（11-26 美股）一档。汇报按用户要求仍取 pick.overnight，行进内标注「档期 11-25」。后续宜查 overnight 抓取步骤为何跳过。
- 汇报按要求只输出 5 行（第 5 行带档期注）；`reports/pick-latest.html` + `reports/panorama-20261126.html` 已 present_files。

## 2026-12-01 08:13 执行（信号日 20261130 · 预开盘）
- 两条命令均退出码 0。quant_system run 5m38s（本轮无 Ridge 长训练），产物 `data/live/pick_20261130_0818.json`（as_of=20261130/preopen，`[run]` 直接认到该路径）。指纹 1cb7b1f7f588→55a90977a26a（news_rows/ladder_date/concepts_trade_date/themes，属预期）。
- ★ contract_hash 由 42e3aca3773c 变为 958dcb8c0edc：策略口径已改为 **持有 1 个交易日**（`SHORT_HOLD_DAYS=1`，push 明写「持有 1 日」），旧记录里的「持 3 日」已过期；`artifacts/health_equity_current.json` 仍是 11-17 旧快照（文件内仍写 3 日）⇒ 两者不一致，以 push 为准。
- n_buy=1：梦网科技 002123.SZ（算力租赁/人工智能/算力，高潮期；last_close 7.21，买区 6.66~6.96，`stop_price` 字段缺失、stop_loss=2.77=−59.3% 12ATR 灾难线，verdict 标「过宽」）⇒ 输出「止损 不设（灾难线 2.77）」。funnel：14 题材 / 51 候选 / 1 可下单 / 40 观察 / 2 题材未绑定。
- 策略健康 ✓ 正常：滚动 12 月年化 +62.09%（截至 20261117，阈值 15%），建议持仓上限 1 只（旧记录写 3 只，本次 push 已改为 1）。
- 梯队 date=20261130=requested_date（自动，无回退），8 条 top；前三：算力 34家/8板/全筑股份、地产链 5家/8板/全筑股份、家电 2家/6板/九阳股份（按最高板优先）。
- 舆情（by_theme 14 题材求和）410 条 / 强信号 68；活跃前三 CPO(4.0/113)、算力租赁(4.0/90)、人工智能(4.0/78)；news_rows=3170。
- 外盘 overnight date=20261130（已刷新，非旧档）：ixic +1.45 / spx +0.65 / dji +0.10 / hsi +0.92 / a50 +0.81 / gold −0.02 / oil −0.71，alert=false。
- 汇报按要求只输出 5 行；`pick-latest.html` + `panorama-20261130.html` 已 present_files。

## 2026-12-02 08:14 执行（基准日 20261201 · v7 新链路首次）
- 入口已换为 `scripts/quant_v7.py run`（旧 quant_system 链路已下线），exit 0，25.6s。运行日 20261202 / 基准日 20261201。
- 候选 0 只 → 今日不买（熊市，20 个多头板块但无符合条件标的；0 只是有效信号非漏报）。
- 持仓 1 只：恒铭达 002947.SZ（元器件）继续持有，浮盈 +0.69%（收 48.25 / MA7 42.26，上证 3653.22 > MA7 3550.78）；触发卖点 0 只。买入当日 T+1 锁定。
- 数据口径三者对齐 20261201（daily/etf/concept），`data_dates.aligned=true`；日线缓存 marketx_live.pkl。
- 产物：`data/live/v7/pick_20261201_0814.json`、`data/live/daily_20261202.json`、`reports/push/daily_20261201.md|json`、`reports/exit_v7.json`、`data/live/paper_v7.json`。
- exit_v7 有 `Mean of empty slice` RuntimeWarning（MA7/量比窗口含 nan），不影响结论，但值得查持仓上市时长不足时的窗口裁剪。

## 2026-12-04 21:15 执行（基准日 20261204 · 收盘口径）
- `scripts/quant_v7.py run` exit 0，46.3s；运行日=基准日=20261204（当日收盘后跑，非盘前）。
- 候选 0 只 → 今日不买。熊市，多头板块 23 个；漏斗 12 层，全库 5778，主因为 **S18「今日上穿 MA7」50 只全被剔除（0.0%）**，末层前存活 50 只，属市场未突破而非参数过严。
- 持仓为空（`[exit] 持仓为空 → 无卖点`），无卖点、无浮盈。
- 数据口径 daily/etf/concept 均 20261204，aligned=true；日线当日补 2 天缺口（20261203~20261204，5578 只），marketx_live.pkl 1192 天。
- 产物：`data/live/v7/pick_20261204_2115.json`、`data/live/daily_20261204.json`、`reports/push/daily_20261204.md|json`、`reports/v7_funnel_20261204.json`；push sent(2/0/0)。本次无 HTML 漏斗页生成（只有 json），故未 present_files。
