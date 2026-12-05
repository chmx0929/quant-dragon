> ⚠ **该文档描述的系统已于 2026-12-01 删除**（归档：`archive/old_quant_system_20261201/`）。
> 当前线上方案见 [`docs/V7_STRATEGY.md`](V7_STRATEGY.md)。以下内容仅作历史参考。

# 文档地图（INDEX）

> README 现有 **3,393 行 / 29 个二级章节**（编号章节 27 个：1,2,4–28；§3 历史上已并入 §2），
> 承担了「说明书 + 决策记录 + 纪律 + 流水 + 运维」五种职责。
> 直接通读约 2.6 小时。本文按**用途**重新归类，目的是让你 5 分钟内找到该看的那一节。
>
> **本文件只做导航，不复制内容**——所有正文仍在 `README.md`，章节编号未改动，
> 代码与文档里 **约 100 处 `README §x` 引用全部保持有效**（实测 103 处，含 `.workbuddy/memory`）。
> （拆分正文是另一件事，需要一张引用映射表，属独立工期。）
>
> ⚠ **搜 `CHANGELOG.md` 时按标题搜，不要按编号搜**：那份文件的 **48 / 49 / 50 三个编号各出现两次**
> （前半是文档类条目、后半是插件与调度类条目，历史遗留，改动会波及外部引用所以没动）。
> 搜 `49.` 会命中两条互不相干的内容 —— 按标题关键词搜才准。

---

> 🆕 **代码审计结论**：[`docs/AUDIT-20261105.md`](AUDIT-20261105.md) —— P0/P1/P2 清单与修复进展。
>
> 🧩 **板块口径（2026-11-12）**：[`SECTOR_SOURCE.md`](SECTOR_SOURCE.md) ——
> 国金证券板块通道的数据来源、162 条申万行业白名单、**名称级覆盖率 18/128 = 14.06%**、
> 本次实测探针结果，以及"为什么不接选股主链路"。**改板块相关代码前先读这篇。**
>
> 📄 **专题文档（2026-11-08）**：
> [`SYSTEM_COMPARISON.md`](SYSTEM_COMPARISON.md)（两套系统对比与最新结论）、
> [`MODEL_STACK.md`](MODEL_STACK.md)（各环节模型栈：数据/因子/排序/组合/执行、已否证方向）、
> [`OPTIMIZATION.md`](OPTIMIZATION.md)（位置评估与四个被否证的组合层方向）、
> [`QUANT_SYSTEM.md`](QUANT_SYSTEM.md)（运营入口 `quant_system.py` 的配置/推送/定时/留痕手册）、
> [`QUANTBOX.md`](QUANTBOX.md)（**量化看盘 QuantBox**：LeekBox 六标签复刻 + 量化 Tab；独立插件）、
> [`WALKFORWARD_20261115.md`](WALKFORWARD_20261115.md)（**低换手 Top1 walk-forward**：IC +0.0245 但 TopK/净收益为负，结论不进入组合）、
> [`WALKFORWARD_V2_20261115.md`](WALKFORWARD_V2_20261115.md)（**更长 OOS + 2026 holdout**：IC +0.0411/TopK +0.405%，但 Top1 −66.75%，仍不进入组合）、
> [`RANK_TOP1_TOP3_20261115.md`](RANK_TOP1_TOP3_20261115.md)（**Top1 vs Top3 排序能力**：Ridge Top1 略好于 Top3，但 rank1/2/3 不单调、绝对收益为负，无 alpha）、
> [`OPEN_AUCTION_20261115.md`](OPEN_AUCTION_20261115.md)（**次日开盘承接**：Ridge 长 OOS rank1/2/3 单调，但净 Top1 −78.88%，成交/成本吃掉毛超额）、
> [`FIRST_LIMIT_PROB_20261115.md`](FIRST_LIMIT_PROB_20261115.md)（**首板概率 v1**：当前未涨停→次日首次涨停，AUC 0.7908/Top50 lift 6.37x；未校准、非推荐）、
> [`FILLABLE_RANK_20261115.md`](FILLABLE_RANK_20261115.md)（**可成交排序**：P(fill)×E(net)+开盘过滤，Top1 −77.07%/Top3 −87.33%，仍无 alpha）、
> [`REGIME_LOW_20261115.md`](REGIME_LOW_20261115.md)（**稳健低吸研究候选**：MA60超跌+宽度/5日regime，OOS +110.97%/2026 +12.68%，当前regime关闭）、
> [`REGIME_VARIANTS_20261115.md`](REGIME_VARIANTS_20261115.md)（**regime 变体**：breadth-only 2026 更好但为 holdout 后比较，不据此改主规则）、
> [`REGIME_EXIT_20261115.md`](REGIME_EXIT_20261115.md)（**regime 强制退出**：降 MDD 但 2025 收益大减，主候选不采用）、
> [`WALKFORWARD_SELECTION_20261115.md`](WALKFORWARD_SELECTION_20261115.md)（**因子选择过程失败**：每年选中 turnover，2025 −6.32%/2026 −25.22%；dist60 存在选择偏差）、
> [`FIXED_COMPOSITE_20261115.md`](FIXED_COMPOSITE_20261115.md)（**固定经济先验组合**：dist60+turnover 等 2025/2026 转负，未找到稳健组合）、
> [`DATA_INVENTORY_20261115.md`](DATA_INVENTORY_20261115.md)（**Tushare/本地数据盘点**：moneyflow/stk_limit/cyq/stk_factor/龙虎榜/融资/北向/题材均可用）、
> [`FIRST_LIMIT_EVENT_20261115.md`](FIRST_LIMIT_EVENT_20261115.md)（**首板事件回测**：Top1 −79.43%/Top3 −95.58%；概率不是交易信号）、
> [`NEW_FACTORS_2026_20261115.md`](NEW_FACTORS_2026_20261115.md)（**2026 新数据因子**：moneyflow/cyq/stk_factor H2 大多为负，无一通过）、
> [`THEME_ROTATION_2026_20261115.md`](THEME_ROTATION_2026_20261115.md)（**题材轮动**：H2 动量负，反转 Top3 +5.77% 但 Top1 负，不采用）、
> [`FLOW_FACTORS_2026_20261115.md`](FLOW_FACTORS_2026_20261115.md)（**融资/北向/龙虎榜/大宗**：H2 无一同时满足 IC、Top1>Top3、净收益为正）、
> [`TUSHARE_FACTOR_BACKFILL_20261115.md`](TUSHARE_FACTOR_BACKFILL_20261115.md)（**Tushare 量化因子断点续传**：factor_value 1047/1739，stk_factor_pro 已补到 20261113）、
> [`STK_FACTOR_NAN_20261115.md`](STK_FACTOR_NAN_20261115.md)（**stk_factor NaN 审计**：9.143% 均为上市前/退市/停牌结构缺失，actionable=0）、
> [`PREOPEN_TARGET_20261115.md`](PREOPEN_TARGET_20261115.md)（**开盘前刷新与目标交易日**：周日~周四 21:00，数据日→目标日校验；不保证未来涨幅）、
> [`TUSHARE_MCP_20261115.md`](TUSHARE_MCP_20261115.md)（**Tushare MCP 辅助接入**：官方托管端点 282 工具，Python SDK 为主）、
> [`TAILSCALE_REMOTE_20261115.md`](TAILSCALE_REMOTE_20261115.md)（**Tailscale 远程**：443 DSH + 8443 登录桥已通，tailnet 内访问）、
> [`FEISHU_PLUGIN_20261115.md`](FEISHU_PLUGIN_20261115.md)（**飞书插件**：dsh-plugin-feishu 0.7.2 已装，重启 DSH 后扫码建应用）、
> [`ANAN_DISTILL_20261116.md`](ANAN_DISTILL_20261116.md)（**阿楠论股负对照**：10 条规则、6 条可测；无正 alpha，5/6 负显著）、
> [`BILIBILI_COOKIES.md`](BILIBILI_COOKIES.md)（**B站 cookies 安全获取**：本地文件，不发聊天）、
> [`QUANTBOX_REFRESH_20261116.md`](QUANTBOX_REFRESH_20261116.md)（**刷新全部数据改造**：daily_panorama → 八方案 → 首板 → health，异步轮询）、
> [`FACTOR_DIAGNOSTICS_20261116.md`](FACTOR_DIAGNOSTICS_20261116.md)（**37因子诊断**：覆盖/相关性/月度多空/stk互补性；不进入生产）、
> [`FACTOR_HISTORY_2018_2023.md`](FACTOR_HISTORY_2018_2023.md)（**2018-2023因子回补**：独立断点/raw，301/2664，三天定时）、
> [`STOCK_TAXONOMY_20261117.md`](STOCK_TAXONOMY_20261117.md)（**个股概念/板块/行业联动**：详情 chips、成分股行情、点击跳转）、
> [`SELECTION_AUDIT_20261129.md`](SELECTION_AUDIT_20261129.md)（**近期选股审计**：52条T+3，rank1/阶段/拥挤度线索；小样本）、
> [`SELECTION_V2_20261129.md`](SELECTION_V2_20261129.md)（**Selection v2**：Ridge/LGBM/规则的2026 OOS；Ridge为负，LGBM未显著）、
> [`SELECTION_V3_20261129.md`](SELECTION_V3_20261129.md)（**Selection v3**：题材/行业聚合，LGBM Top1 +0.568%/t=1.29，仍未过门槛）、
> [`SELECTION_V4_20261129.md`](SELECTION_V4_20261129.md)（**Selection v4**：三折walk-forward，LGBM Top3 t=1.81，规则+LGBM Top1 t=1.70）、
> [`SELECTION_V5_PRODUCTION.md`]（**Selection v5 生产替换**：生产兼容特征+LGBM Top3，pooled t=2.42；已替换线上模型，含回滚）、
> [`SELECTION_H2_FINAL.md`]（**最终 h2 Ridge**：Top1/持有2日/最多1仓，+178.0%/相对上证胜率51.7%；2026单折45.5%）、
> [`DEEP_ENV_FIX.md`]（**深度训练环境修复**：torch 2.7 CPU、20日序列、LSTM冒烟；未替代线上）、
> [`WINMAX_FINAL.md`]（**胜率最大方案**：LGBM h1 + 上证>0.5% + 宽度>55% + Top1/持有1日；相对上证胜率61.3%/n=80，已上线）、
> [`DEEP_VS_LGBM_20261129.md`]（**深度模型 vs LGBM**：深度最好58.1%，未超过LGBM61.3%；LLM通道不可用）、
> [`CONSISTENCY_AUDIT.md`](CONSISTENCY_AUDIT.md)（**线上/回测/健康/台账口径审计**：
> 哪些一致、哪些不一致、为什么健康度不是实盘）、
> [`dsh-plugin-v2/README.md`](../dsh-plugin-v2/README.md)（**QuantBox 插件**：LeekBox 复刻、
> 量化 Tab、本地/Tushare 回退、安装/安全边界）、
> [`research/institutional/INSTITUTIONAL_PRACTICE.md`](../research/institutional/INSTITUTIONAL_PRACTICE.md)（机构六环节与差距）、
> [`AGENT_ORG.md`](AGENT_ORG.md)（六环节 Agent 分工与工作流）、
> [`research/institutional/WORKERS.md`](../research/institutional/WORKERS.md)（多 Worker 并行框架与首批产出）、
> [`FACTOR_LIBRARY.md`](FACTOR_LIBRARY.md)（因子实验台账）、
> [`FACTOR_PIPELINE.md`](FACTOR_PIPELINE.md)（**因子构建与评估流水线**：模块边界、
> 37 维定义、IC/NW-t/分位价差口径、新增因子四步）、
> [`FACTOR_EXPANSION_20261112.md`](FACTOR_EXPANSION_20261112.md)（27 个候选因子的
> 全量体检：数据范围、FDR/衰减/组合层结果与「0 个晋级」的原因）、
> [`TS_FACTOR_LIBRARY_TEST_20261113.md`](TS_FACTOR_LIBRARY_TEST_20261113.md)
> （Tushare 因子库实测：factor_list 无权限、factor_value 1000 次/天、
> 37 因子 × Ridge/LightGBM/MLP 的样本外对比与自选组合）、
> [`STRATEGY_DIRECTION_OVERSOLD_20261113.md`](STRATEGY_DIRECTION_OVERSOLD_20261113.md)
> （冲高回调 vs 超跌反弹：全市场裸信号 + 同题材池严格对照，结论是不建议整体切换）、
> [`RECENT_PICK_POSTMORTEM_20261113.md`](RECENT_PICK_POSTMORTEM_20261113.md)
> （近期推荐事后核验：买区成交 6/14、6 笔全亏；买区逆向选择与题材闸门缺失）、
> [`UP_PROBABILITY_MODEL_20261113.md`](UP_PROBABILITY_MODEL_20261113.md)
> （1–3 日上涨概率：Top1 可达 73.7%，但平均收益 0.00%；否决现行选股全部跑输）、
> [`STRATEGY_HEALTH_20261113.md`](STRATEGY_HEALTH_20261113.md)
> （健康监控旧基准错配：当前 Ridge 12M +22.27%，旧挂单几何 +8.06%；与上证/中证500/1000/公募量化代理对比）、
> [`DATA_AND_RISK_20261114.md`](DATA_AND_RISK_20261114.md)
> （因子原始响应落盘、断点防覆盖；线上已切 **3 仓等权**，风险定仓仅留作回退）、
> [`THEME_AUDIT.md`](THEME_AUDIT.md)（题材池前视审计）、
> [`research/institutional/README.md`](../research/institutional/README.md)（机构式B归档）、
> [`research/magic_formula/README.md`](../research/magic_formula/README.md)（神奇公式回测）。
>
> 🆕 **先看 [`docs/STATUS.md`](STATUS.md)** —— 当前系统状态速查：
> 生产链路 / 定时任务实况 / 推荐口径（每题材 1 只）/ 已否证方向台账 / 数据资产可重建性。
> 本文（INDEX）是 README 的导航；STATUS 是"现在怎么跑"的单页说明。

## 一、先读这三节（决定数字能不能用）

| 章节 | 讲什么 | 为什么先读 |
|---|---|---|
| `README` 顶部「🔴 数据可信度」 | 哪些数字可信、哪些不可信 | **绝对收益不可信**（成分股前视偏差无法修），只能读衰减趋势与相对结论 |
| §8 已知局限 | 系统性偏差清单 | 先知道边界，再看结论 |
| §9 待办 | 已知未修的问题 | 判断"这个坑是不是早就记着了" |

## 二、系统是什么、怎么用

| 章节 | 讲什么 |
|---|---|
| §1 系统在回答什么问题 | 目标与边界 |
| §2 核心结论（实证研究） | **最长的一节**，所有因子/几何/口径的实证结论 |
| §4 目录结构 | 哪个文件管什么 |
| §5 常用命令 | 日常跑什么 |
| §27 日常操作流程（2026-10-29 定稿） | **每天怎么用，看这节就够** |

## 三、改代码前必读（纪律与闸门）

| 章节 | 讲什么 |
|---|---|
| §7 设计纪律（不可违反） | 约 50 条硬纪律，改任何东西前必读 |
| §6 数据质量闸门 | 哪些检查会拦住你、为什么 |
| §18 策略冻结期 | 什么能改、什么要回测证明 |

## 四、实证结论（做研究/调参时查）

| 章节 | 讲什么 |
|---|---|
| §22 选股层增量研究（2026-10-20） | 因子、口径、抽样噪声 —— 最大的一块 |
| §26 因子/策略增量研究（2026-10-26~27） | 含"单次回测数字不可信"的定量证据 |
| §12 消息驱动选股 + 样本外验证 | 消息通道的来龙去脉 |

## 五、历史流水（已迁出，只在追责/复盘时读）

**正文在 [`docs/CHANGELOG.md`](CHANGELOG.md)**（2026-11-03 从 README 拆出；2026-11-14 文档恢复后实测 2,337 行）：

§10 历史沿革 · §11 审计修复 · §12 消息驱动改造 · §13–§17 各轮专家团 ·
§19–§21 后续轮次 · §23 功能改动汇总 · §24 注释同步 · §25 全链路实跑 · §28 项目清理 ·
§29–§43（2026-11 各轮：因子流水线、超跌/上涨概率、健康口径、3 仓等权）· §44 工程清理（2026-11-14）·
§45 DSH Web 插件「龙头量化 · 每日选股」

> README 里保留了同名标题 + 一行指针，**章节编号一个没改** ⇒ 代码与文档里
> 100 处 `README §x` 引用仍然有效；要看正文按编号去 CHANGELOG 搜同名标题。
> 这部分的价值是"**为什么变成现在这样**"，密度低、时序强，正常使用完全不必读。

---

## 附：本项目各类「文档 / 凭证」的职责

| 位置 | 职责 | 更新时机 |
|---|---|---|
| **`docs/V7_STRATEGY.md`** | ⭐ **当前线上方案（v7 自上而下）的唯一权威文档**：方案 / 卖点 / 仓位 / 回测 / 口径变更史 / 复现命令 | **改策略参数、改基准数字时必须同步** |
| **`docs/CONCEPT_ROLE_EVOLUTION_20261203.md`** | 概念层与角色分层的**31 组进化实验**：概念作排序 −575pp（否决）、作门槛 +510pp 各档稳健（可关）、池子大小**逐笔零变化**（无效）；角色分层 `--role` 三缺陷（`core`=`elastic` 不可区分），**正确形式是「板块内当日涨幅最强」裁决**（胜率 +2.2pp、回撤 −3.91pp）；**滞后性首次量化：中位 7.5 个交易日 / 板块位置 96.1% 分位**，且所有「更早」的尝试全负 | 想加概念因子、想让策略「更早发现」、或看到 +1494% 想调参前必读 |
| **`docs/ASCEND_CONCEPT_EVAL_20261203.md`** | 华为昇腾概念能否接进 v7 选股链路的评估：**结论是不能，隔离实测逐笔零变化**；含「身位分层」为何不可回测的字段级对照、`as_command()` 漏传二次上车参数的事故记录 | 有人提出「把题材/概念因子加进 v7」时先读 |
| **`docs/SECOND_ENTRY_EVAL_20261203.md`** | 二次上车买点的复现修复与**首次质量审计**：**无前视 bug、可复现（130 笔 / +1494.42%）**，但该买点胜率/均值/中位三项全劣于突破日，且把最赚 2 笔换成中位数后累计 +811.35% **低于不加的 +860.33%** ⇒ 尾部依赖，不得当收益预期；含第三处漏参（`v7_review`）与 3 条防复发检查 | **看到 +1494% 想调仓/对外表述前必读**；也是「1 仓下二次上车是替代不是叠加」的出处 |
| **`docs/STATUS.md`** | ⭐ **项目当前状态实况**：生产链路 / 定时任务（**当前仅 deepseek harness 一套**：09:00·09:20·09:25·每30分钟；旧 WorkBuddy 08:05·08:25·周五16:00 ＋ deepseek harness 09:00·每 30 分钟（含卖点）·21:00 等）/ 日常运维三条 / **第八节「口径变更与已知错配」** | 调度或口径变更时 |
| `README.md` | 说明书 + 结论 + 纪律 + 流水（五合一，见上）。**注意主体是旧链路，v7 看上面两篇** | 每次改动 |
| `docs/SECTOR_SOURCE.md` | 板块口径（国金通道 + 申万白名单 + 覆盖率） | 板块通道变更时 |
| `docs/FACTOR_PIPELINE.md` | **因子构建与评估口径**（注册表、37 维定义、IC/NW-t、新增因子流程） | 因子口径变更时 |
| `scripts/README.md` | 脚本清单（**机器生成**，改了脚本必须重跑 `gen_scripts_index.py`） | 机械生成 |
| **`reports/v7_funnel_<as_of>.json`** | ⭐ **逐层选股漏斗**（每天必产出，0 候选也有）：`enter` / `passed` / `cut` / `pass_rate`；`mode=gate_blocked` 表示大盘闸门拦下、逐票未评估 | 每次 `quant_v7.py run` |
| `reports/v7_funnel_<date>.html` | 漏斗可视化看板（由 `artifacts/_gen_funnel_report.py` 读上面那份 JSON **现算**，不手抄） | 改了漏斗口径后重跑 |
| `docs/交易语义.md` | ⚠ 术语定义。**§1–§11 是已下线旧链路**（买区/挂单池/ABCD/题材阶段）；**§12 才是 v7 术语**（放量突破/上穿MA7/漏斗/gate_blocked） | 术语变更时 |
| `.workbuddy/memory/` | 逐日工作流水 + 长期记忆（会话级） | 每轮工作后 |
| `data/**/*.fingerprint` | 产物的口径凭证（**必须入库**，否则 clone 后保护失效） | 产物写入时 |
| `data/sector/*.vintage` | 板块清单快照的口径凭证（sha1/来源/抓取日） | 换快照时 |
| `docs/cleanup-manifest-<date>.json` | 每轮清理的实删清单（路径/字节/sha1_16/理由） | 执行清理时 |

### 附二：**仓库外有消费者**的脚本（`scripts/` 内没有引用 ⇒ 索引器会误判 C 档）

这几个脚本在本仓库里**没有任何代码引用**（调用方是外部插件/面板），
`gen_scripts_index.py` 会因为「查不到引用」把它们归入 C 档 —— **但它们不可删**。
需要归档脚本时，先看这张表。

| 脚本 | 外部调用方 | 作用 |
|---|---|---|
| **`scripts/screen_v7.py`** | DSH「量化看盘」插件 | 本地 v7 选股，JSON 入参可逐项覆盖 `config/v7.py` 的默认值（`pct_min` / `vol_ratio_min` / `sector_gate_pct` / `max_pick` / `as_of` …） |
| **`scripts/export_panel_v7.py`** | 同上（面板数据源） | 产出 `data/plugin/` 下 6~7 个 `quantbox_*.json`（指数与 MA 状态 / 多头概念 / 策略清单 / 涨跌停家数 / 持仓浮盈 / 数据新鲜度 / 市场状态） |
| `scripts/feishu_v7_record.py` | deepseek harness 推送链路 | v7 信号落飞书表格（记账侧） |
| `scripts/feishu_sheet_rebuild.py` / `feishu_sheet_tidy.py` / `feishu_live_start.py` | 手工运维 | 飞书表格重建 / 清理 / 直播起手，**低频但一旦要修就找不到替代** |

> 🔴 **引用回测数字前必读**：基准改过多次，引用前先确认是哪一套——
> ① **当前（2026-12-05 D10）= 77 笔 / 55.8% / +860.63% / 已实现回撤 22.62% / 净值回撤 25.20%**（D7 板块单位修复 + D8 换手上限 3.0 + D10 情绪抑制 95；卖出=触发日次日开盘）
>    （end=20261204，毛收益；已修三处回测实现缺陷 + 放量倍数 1.5 + 情绪抑制进实盘）
> ② 同日早些时候 = 86 笔 / +1831.05% / 13.12%（**回测少一条卖点 + 末日不判卖**，已作废）
> ③ 12-01 股票池修正后 = 108 笔 / +770.52% / 42.69%（排北交所 920 + PIT-ST）
> ④ 更旧 = 111 笔 / +610.9%（`max_mv` 未生效）
> 凡标「旧基准」的表只能做**同一基准内的相对比较**，**不可与 +860.63% 相减相乘**；**D7 前的一切绝对数字作废**。
> 判断规则见 `STATUS.md` 第八节。


> ⚠️ 最后一条最容易踩：`.gitignore:22` 明文写着「那些 `*.fingerprint` **必须入库**，
> 否则 clone 下来所有派生物处于未武装状态」。
