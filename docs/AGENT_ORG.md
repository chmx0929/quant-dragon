# 量化研究组织：环节差距、Agent 分工与工作流（2026-11-08）

> 目标：把「对齐机构」从一句口号，拆成 6 个环节、6 个 Manager、18 个 Worker、
> 每条都有输入/输出/验收标准的工作流。成本/执行环节受账户与牌照限制，标记 N/A，
> 不用系统硬解。

## 一、差距总表（2026-11-08 晚更新）

| # | 环节 | 机构做法 | 我们现状 | 差距 | 优先级 |
|---|---|---|---|---|---|
| 1 | Universe | 流动性 + Piotroski 质量分 + PIT | 7 条低吸规则；质量分脚本已完成（6,672 只、最新一期 34% 通过），**未接入主流程** | 质量分未接入 | P1 |
| 2 | Alpha | Z-score/缩尾 + 行业/Size 残差 + IC>0.05/IR>0.5 | 49 维（含 rc 4 因子）；IC 0.03–0.07；中性化实测 **−21.6%**（失败）；rc 对 Ridge +20pp 但融合不稳 | **IC 宽度不足**；中性化不适用 | **P0** |
| 3 | Validation | purged + embargo + 多 seed + 嵌套 CV | purge 3 日 + stride 3；embargo **零边际**；无多 seed/滚动稳定性（hl 60/120/250 = **+29/+85/−14**） | **稳定性筛选缺失** | **P0** |
| 4 | Synthesis | ICIR 加权 / GBDT | 三模型等权（IC/日频 IC 均失败）；异构特征集恢复融合到 +35.4% | 小 | P2 |
| 5 | Portfolio | 100–300 只 + 风险模型 + 均值-方差 + 换手 | Top1 等权；Top2/3/5 均失败；SLSQP 原型通过但**未接真实 alpha** | 组合构建未上线（受窄 alpha 限制） | P1 |
| 6 | Execution/成本 | 冲击模型 + 拆单 | 固定 0.15% 滑点 + 1% ADV；**主板过滤已上**（收益 +85.1% 但单点） | 成本 N/A（资金量小） | — |
| 7 | 数据 | 分析师预期、另类数据、宏观 regime | `report_rc` 4 因子已接；质量分、北向/外盘/商品探针可用**但未接** | 新数据只接了 1/5 | **P0** |

**一句话：** 机构六个环节里，我们「有工具但没上线」的是 Universe/Portfolio，
「上了但失败」的是 Alpha 中性化、Synthesis 加权、Portfolio 多持仓，
「缺方法」的是 Validation 稳定性筛选，「N/A」的是 Execution 成本。

## 二、组织架构

```
                     ┌─────────────────────────────┐
                     │  Meta / 迭代 Manager         │
                     │  差距扫描 · 实验登记 · 文档同步 │
                     └──────────────┬──────────────┘
        ┌───────────┬───────────┬───┴───────┬───────────┬────────────┐
   Universe     Alpha      Validation   Portfolio   Execution     Synthesis
   Manager      Manager     Manager      Manager     Manager       Manager
   ├流动性      ├因子构建    ├purged CV   ├风险模型    ├成本模型(N/A) ├等权/ICIR
   ├质量分      ├中性化      ├embargo     ├优化器      ├容量         └模型库
   └PIT 校验    └IC/IR 筛选  └多 seed     └约束/换手
```

### 各 Manager 的职责边界

| Manager | 负责 | 不负责 | 交付物 |
|---|---|---|---|
| Universe | 候选池定义、质量过滤、PIT 校验 | 因子、模型 | `universe_panel`、漏斗统计 |
| Alpha | 因子构建、标准化/缩尾、中性化、IC/IR | 组合权重 | `factor_ic.json`、`features_*` |
| Validation | 折划分、purge/embargo、稳健性 | 收益归因 | `*_purged3.json`、稳健性报告 |
| Portfolio | 风险模型、优化器、约束、换手 | 因子选择 | 目标权重、组合回测 |
| Execution | 成本、容量、拆单 | 选股 | 成本参数、容量上限（本轮 N/A） |
| Synthesis | 融合方式、模型库 | 单因子 | `fusion` 配置、对比表 |
| Meta | 差距扫描、实验登记、文档 | 具体研究 | `org_status`、周报 |

## 三、工作流（每个环节的输入/步骤/输出/验收）

### 1. Universe Manager

- **输入**：`marketx`、`stock_basic`、`fina_indicator_vip`
- **Worker 1 流动性**：剔除成交额 <5000 万、上市 <60 日、ST、涨停开盘
- **Worker 2 质量分**：Piotroski F-score（ROA>0、CFO>0、ΔROA>0、CFO>净利、
  Δ杠杆<0、Δ流动比率>0、无增发、Δ毛利率>0），剔除最差 20%
- **Worker 3 PIT 校验**：财务按 `ann_date`、指数成分按生效日、禁用未来数据
- **输出**：`data/backtest/cache/universe_<date>.pkl` + 漏斗表
- **验收**：每日候选数 200–400；剔除原因可追溯；无 `ann_date > day` 的记录

### 2. Alpha Manager

- **输入**：候选池、45/160 维原始因子
- **Worker 1 因子构建**：横截面 Z-score + 3σ 缩尾
- **Worker 2 中性化**：对行业哑变量 + ln(市值) 回归，取残差
- **Worker 3 IC/IR 筛选**：逐日 rank IC；保留 `|Mean IC|>0.02` 且 `IR>0.3` 的因子
- **输出**：`factor_ic.json`、`features_neutral` 列表
- **验收**：入选因子在至少两折 IC 同号；IC>0.05 的因子数 ≥5

### 3. Validation Manager

- **输入**：面板、特征、模型
- **Worker 1 折划分**：expanding/rolling，purge = 标签跨度（3 日）
- **Worker 2 embargo**：测试期开始前再剔除 3 个交易日
- **Worker 3 稳健性**：3 个 seed、±20% 超参、Top1/Top2 对比
- **输出**：`*_purged3.json`、稳健性表
- **验收**：同一配置 3 seed 的收益标准差 <5pp；否则标「不可分辨」

### 4. Portfolio Manager

- **输入**：alpha 分数、行业/市值/波动暴露、协方差
- **Worker 1 风险模型**：行业 + 市值 + 波动三因子，暴露矩阵
- **Worker 2 优化器**：`max w'α − λw'Σw − 成本`，约束权重和/单票/行业/换手
- **Worker 3 约束与换手**：单票 ≤20%、行业 ≤2 只、周换手 ≤50%
- **输出**：目标权重、组合回测
- **验收**：相对 Top1 的回撤下降 ≥20%，收益下降 ≤30%；否则回退

### 5. Execution Manager（本轮 N/A）

- 成本模型、容量、拆单：受资金量与账户限制，不做系统实现；只用 0.15% 滑点 + 1% ADV。

### 6. Synthesis Manager

- **输入**：各模型分数
- **Worker 1 融合**：等权 / ICIR / 日频 IC（均已试，等权最优）
- **Worker 2 模型库**：Ridge/LGBM/HGB/ET，新增模型需过同一闸门
- **验收**：新融合方式需在 3 折中至少 2 折优于等权，否则不采纳

### 7. Meta / 迭代 Manager

- **输入**：`org_status.py` 输出、实验日志
- **Worker 1 差距扫描**：每周对比六环节状态，输出本周优先动作
- **Worker 2 实验登记**：每个实验记录配置、结果、结论（写入 `docs/FACTOR_LIBRARY.md`）
- **Worker 3 文档同步**：`STATUS.md`、`AGENT_ORG.md`、`README` 的实况更新
- **验收**：每周至少一条「已对齐/已否证」结论；文档与代码一致

## 四、持续研究循环（不是定时任务）

`scripts/research_loop.py`：按优先级采样配置 → 回测 → 记录 → 与线上基准比较，
循环直到时间用完或出现超过线上基准的配置。

- **候选**：17 组，按「单变量 → 组合」排序（baseline、vol_gate 1.2/1.5/1.8、
  window 2 年、top 2/3、risk 0.15/0.3，再交叉组合）；
- **记录**：每组完成立即写 `artifacts/research_loop/leaderboard.jsonl`；
- **续跑**：`--resume` 跳过已完成 tag，进程被杀不丢进度；
- **达标线**：累计 > `69.12%` 且回撤 < `15.00%`（A 龙头 c_all3 干净口径）⇒
  写 `STOP` 并退出；
- **边界**：只做研究与记录，不改生产配置、不自动上线。

首批 3 组（已验证机制）：

| 配置 | 累计 | 回撤 | Calmar |
|---|---:|---:|---:|
| baseline | +35.1% | 19.4% | 1.81 |
| vg1.2 | +14.1% | 21.4% | 0.66 |
| vg1.5 | +33.6% | 17.2% | 1.95 |

**运行方式**：`python scripts/research_loop.py --hours 8`（整夜）；
若会话结束导致进程回收，下次用 `--hours 8 --resume` 从断点继续。

## 四·补、自迭代节奏

> ⚠ **2026-12-01 19:50 澄清：两套调度并存，不要混着核对。**
> - **WorkBuddy automation（本机平台，`automation list` 实测）**：只有 3 个 ID —— `418eaa57` / `f0d20b40` / `32a182cd`。
>   旧的 `schedule-43727de6`（09:00 pick_v7）、`9ee626c0`（18:30 台账）确实不存在了。
> - **deepseek harness（用户侧环境）**：另有 09:00 / 09:20 / 10:00~14:30 每 30 分钟 / 每 30 分钟（含卖点）
>   共 7 个时间点，**没在本机自动化平台注册**，所以 `automation list` 查不到 ≠ 写错。
> 两套对照表见 `docs/V7_PLAYBOOK.md` 第四节、`docs/STATUS.md` 第二节。

| 频率 | 动作 | 执行方式 |
|---|---|---|
| 每交易日 **08:05** | 数据守卫 → 刷新 → 选股 → 卖点 → 推送 → 留痕 | 自动化 `418eaa57`（`quant_v7.py run`）｜deepseek harness 另有 **09:00** 同链 |
| 每交易日 **08:25** | 补跑守护（判据 `daily_<今天>.json` + `push/daily_<as_of>.md`） | 自动化 `f0d20b40`｜deepseek harness 另有 **09:20** 同职责 |
| 盘中 **每 30 分钟（含卖点）** | 卖点巡检 + 持仓同步 | **仅 deepseek harness**（`check_sell_v7` → `feishu_position_sync`） |
| 盘中 **10:30 / 11:30 / 13:30 / 14:30** | 板块强弱扫描 | **仅 deepseek harness**（`sector_hourly.py`） |
| ~~每交易日 21:00~~ | 数据刷新（**已删除**，2026-12-01） | 原 deepseek harness（`quantbox_refresh.py`） |
| 每周五 **16:00** | 策略复盘（近 20 笔 / 持仓 / 卖出原因分布） | 自动化 `32a182cd`（`v7_review.py`） |
| 每月首个周末 | 六环节复盘，更新本文件 | 手工触发 |

**边界**：自动化只做「扫描/分析/建议」，不自动改生产配置、不自动上线模型。
任何上线动作必须人工确认，并在 `logs/` 留痕。

## 五、落地顺序

| 阶段 | 动作 | 预期 |
|---|---|---|
| P0-1 | Validation：加 embargo + 3 seed | 让后续结论可信 |
| P0-2 | Alpha：标准化/缩尾 + 行业/Size 残差中性化 | 提升 IC 稳定性 |
| P1-1 | Universe：Piotroski 质量分 | 提升候选质量 |
| P1-2 | Portfolio：Top2–3 + 单票/行业/换手上限 | 降回撤，不摊薄太多 |
| P2 | Portfolio：简化风险模型 + SLSQP 优化 | 机构式组合构建 |
| — | Execution/成本 | N/A |

---

**风险提示：以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎。**
