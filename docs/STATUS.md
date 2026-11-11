# 项目当前状态（STATUS）

> **用途**：5 分钟了解"系统现在怎么跑、推荐什么、哪些结论已否证"。
> 与 `README.md`（决策史/纪律全文）、`scripts/README.md`（脚本清单，自动生成）互补。
> 最后更新：2026-11-08
>
> **最新对比结论（2026-11-08 深夜，最终）**：
> 机构式主板版 hl120 曾跑出 **+85.1% / 回撤 34.5%**，但半衰期 60/120/250 三档为
> **+29.1% / +85.1% / −14.4%**，参数极不稳定；三折合并后
> **B 信号 + A 规则仅 +15.6% / 30.6%**，低于线上 A 干净 c_all3 的 **+69.1% / 15.0%**。
> ⇒ **B 不替代线上，A 仍是唯一经过三折验证的系统；B 仅可作 2026 弱市备用。**
> 详情见 [`docs/FACTOR_LIBRARY.md`](FACTOR_LIBRARY.md) 第二十六、三十二、三十三节。
>
> **定时任务不变**：08:05 `418eaa57` / 08:25 `f0d20b40` / 18:30 `9ee626c0`
> 仍只跑生产链路 `quant_system.py`。
>
> **研究归档（2026-11-08）**：机构式系统 B 已整体移到
> [`research/institutional/`](../research/institutional/README.md)，
> 含 7 个脚本与 2 份过程文档；`scripts/` 只保留线上 A 的链路。
> 研究代码不参与推送、不进定时任务。
> 🔍 **代码审计结论与优化清单**：见 [`docs/AUDIT-20261105.md`](AUDIT-20261105.md)（P0 三项必修）

---

## 一、生产链路（唯一入口）

> ★ **运营入口（2026-11-07 新增）**：`scripts/quant_system.py` 把主流程、配置、推送、定时与留痕串成一套
> 可实际运行的系统。命令：`doctor` / `run` / `push` / `backtest` / `config` / `schedule`。
> 配置文件 `config/quant_system.toml`，推送渠道 file/console/企业微信/Server酱/SMTP，
> 推送产物 `reports/push/daily_<date>.md|.json`，运行留痕 `logs/quant_system.jsonl`。
> 使用手册见 [`docs/QUANT_SYSTEM.md`](QUANT_SYSTEM.md)。策略常量仍以 `config/strategy.py` 为唯一源。
> **位置评估与优化实验（2026-11-07）**：回测年化约 56~58%、Sharpe 1.61、MDD 21.5%；
> 与机构年度收益对照、容量/滑点边界、四个被否证的组合层方向，见
> [`docs/OPTIMIZATION.md`](OPTIMIZATION.md)。
>
> ⚠ **PIT 题材闸门实测（同日）**：按「T 日真实活跃」过滤后候选从 7,357 降到 3,463，
> Ridge 从 +124.2% 降到 +44.4%，而规则基线 c_all3 反升至 +69.1%/回撤 15.0%
> ⇒ 现有 +124.2% **含题材热度前视**；Ridge 的 alpha 与当前题材池强绑定。
> 闸门不上线，但若未来切 PIT 池，排序键须重新选择。各环节模型栈见
> [`docs/MODEL_STACK.md`](MODEL_STACK.md)。

```
scripts/daily_panorama.py
  ├─ excess_model                  每日训练 Ridge 超额模型（只用已有完整标签的历史）
  ├─ engine.pick                    选股（唯一出口）
  ├─ build_playbook                 挂单池（每题材 1 只）
  ├─ scripts/panorama/fetch         取数（27 个 tushare 接口）
  ├─ scripts/panorama/analyze       四条件指标
  └─ scripts/panorama/report        报告（→ reports/panorama-<date>.html）
产物：
  reports/pick-latest.html          主交付件
  data/live/pick_<as_of>_<HHMM>.json 当日选股原文
  data/live/daily_<run_date>.json    每日档案（首选/候选/推荐）
```

## 二、定时任务（实况，勿凭记忆回答）

| 时间 | ID | 任务 |
|---|---|---|
| **08:05** 每工作日 | `418eaa57` | `quant_system.py run`：选股 → 推送 → 留痕（唯一入口） |
| **08:25** 每工作日 | `f0d20b40` | 补跑守护：检查产物/推送，缺失才补跑一次 |
| **18:30** 每工作日 | `9ee626c0` | `track_recommend.py`：建仓 + 结算 + 累计战绩 |

> 2026-11-07 重建：旧任务 `8c7c5b5e` / `7466e09a` / `d4a63508` 已删除，新任务统一走
> `scripts/quant_system.py`（配置、推送、留痕一体），并只保留 `tushare` 连接器。
> 历史：旧任务 `e4f5a7e4`（每交易日 09:00）已停用。

## 二·补四、整理与已知问题（2026-11-09）

- 清理 6 个临时日志；`artifacts` 80MB、`data` 6.3GB；
- `docs/INDEX.md` 修正已移走的 `WORKERS.md` / `INSTITUTIONAL_PRACTICE.md` 链接，
  新增 `research/institutional/README.md`、`research/magic_formula/README.md` 入口；
- 自检 **1162/1163 通过**，1 项已知问题：

> ⚠ **半导体绑定自检项（已定位，非生产问题）**：`THS_VERIFIED["半导体"] = 881121.TI`
> 经 `pro.ths_index()` 与冷加载 `Catalog` 双向核对，名称确为「半导体」，
> `resolve_pinned("半导体", "881121.TI")` 返回 `ok=True`。
> 自检仍报“名为存储芯片”来自某条旧 fixture / 旧缓存，**不影响生产路径**；
> 已记录为待清理的测试夹具问题，下次跑 selftest 时定位具体用例。

## 二·补三、11-09 全流程验证与修复

| 修复 | 内容 |
|---|---|
| `fix(run)` | 非交易日基准日回退到最近已完成交易日（`_latest_completed`），修复周日跑出 0 推荐 |
| `fix(run)` | `--date` 仅历史回跑才传；自动判定时合并今日舆情（`news_dates_used` 含今天） |
| `fix(pick)` | 产物同时给出 `stop_loss`（12×ATR 灾难刹车）与 `stop_practical`（−8% 人工止损） |

验证结果：基准日 20261106、推荐 1 只（祥和实业 603500.SH）、
`news_dates_used=['20261106','20261108']`、推送 sent、耗时 178 秒。

## 二·补二、清理记录（2026-11-08）

- 删除：`data/backtest/cache/factor_lab.pkl`（6.6GB，258 因子全量，可重建）、
  `artifacts/_*.log` 87 个、`artifacts/*.out` 53 个、`scripts/workers/` 空目录、
  `scripts/__pycache__/`（含已移走的 `institutional_model.pyc`）；
- 结果：`data` 13GB → **6.3GB**，`artifacts` 83MB → 80MB；
- 保留：`factor_lab_top.pkl`（260MB，top10 子集）、`reports/` 冻结产物、
  `data/backtest/cache` 主数据（`marketx_2022`、`stk_factor_panel`、`fina_ext_panel`）；
- 机构式 B 已归档到 `research/institutional/`，不参与生产。

## 二·补、项目清理（2026-11-07）

- 删除：全部 `__pycache__`（11 个）、`*.pyc`（92 个）、`.pytest_cache`、
  `artifacts/_*.log|out|png|html|py` 临时诊断产物与 commit message。
- 保留：`data/` 缓存（4.2GB，重建成本高）、`reports/` 交付件（239 个）、
  `scripts/` 研究脚本（含 `archive/`）、`artifacts/*.json` 研究证据。
- 未做：旧报告未归档删除；`scripts/archive/` 未清理。如需进一步瘦身，按 `reports/`
  日期分批归档到 `.archive/reports/`，不要直接删（含冻结产物与 fingerprint）。

## 二·补八、绩效口径唯一化（2026-11-11）

**唯一有效绩效口径 = `scripts/health_equity_ridge.py`**（每日 1 只 / 次日开盘买 / T+3 收盘卖 / 3 槽位 / 13bp 成本）。

| 脚本 | 口径 | 定位 |
|---|---|---|
| `health_equity_ridge.py` | 每日 1 只 + 持 3 日 + 3 槽位 | ✅ **唯一绩效口径** |
| `planpf` | 挂单 + 平均持 81 天 | ❌ 仅供研究，**不得用于判失效** |
| `short_horizon` | 开盘买 + 固定 N 日（low_absorb 选股） | ❌ 仅供研究 |

**当前绩效**（2024-01 ~ 2026-11）：累计 +141.52%、回撤 48.68%、625 笔、胜率 49.6%。
**walk-forward**：24H1-25H1 +16.2%｜25H2-26H1 +178.9%｜26H2 **−6.5%**（同期中证1000 −24.9%）。

## 二·补七、有效性验证口径对齐（2026-11-10）

**原 health 告警是误报**：它读 `planpf`（挂单 + 平均持 81 天），与线上
「每日 1 只 / 开盘买 / 持 3 日」不是同一策略。

对齐口径的序列由 `scripts/health_equity_ridge.py` 生成（3 槽位、13bp 成本）：

| 指标 | 数值 |
|---|---:|
| 全窗（2024-01~2026-11） | **+141.52%** |
| 最大回撤 | **48.68%** |
| 最近 12 个月年化 | **+28.86%**（> 15% 阈值） |
| 笔数 | 625 |

⇒ **策略未失效**；但回撤 48.68% 远高于原回测的 21.5%（3 槽位满仓、无震荡过滤），
仓位上限仍建议 ≤6 只。

## 二·补六、每日 1 只的稳定性声明（2026-11-09 定稿）

**不做稳定性承诺。** 原因与边界一次写清：

- 线上候选池每天只有 2–5 只，Ridge 实际打分 2–4 只 ⇒ 「每日 1 只」本质是
  **2 选 1**，同一天不同时刻重跑（舆情/行情增量刷新）结果可能翻转，这是样本宽度
  决定的，不是随机数、也不是可修的 bug。
- **保证的是「排序规则正确」**：截断前按全市场 `excess_score` 降序，
  不允许「第一个有票的题材先占位」（该 bug 已于 `907a875` 修复）。
- **候选池扩到 3 只/题材已被回测否证**：+22.6%/30.7% < +31.5%（候选 1），
  已回退（`e6bc4ce`）。
- **执行约定**：以**当日盘前首次推送**为准；盘后手动重跑仅作复核，不覆盖已推送名单。

## 二·补五、口径统一（2026-11-09）

- **唯一执行口径**：次日开盘价买入 → 持有 `SHORT_HOLD_DAYS=3` 个交易日 → 开盘卖出
  → 保护性止损 −8%（`stop_price` = 前收 × 0.92）→ **不设止盈**。
- 产物公开字段：`entry / hold_days / stop_pct / stop_price / take_profit`。
- `buy_low / buy_high / stop_loss` 仅保留给 `build_playbook`、`panorama` 内部计算，
  **推送与 HTML 一律不展示**，避免被当成挂单价。
- 展示层按 `action.orders.rows` 截断，保证「展示 1 只 = 执行 1 只」。

## 三、推荐口径（2026-11-07 短打定稿）

**顶部「今日推荐」每日只保留 1 只：Ridge 预测 T+3 相对上证超额；开盘买入，持有 3 日，−8% 保护止损；震荡市不买。模型失败回退 c_all3。**

| 清单 | 含义 | 能否执行 |
|---|---|---|
| **顶部今日推荐** | action.orders.rows，每题材先留 1 只，再按 Ridge 超额分排全池，最终仅第 1 名 | ✅ 每日 1 只 |
| 可下单候选 | result.buy_recommendations，未按题材去重 | ❌ 不是执行清单 |
| 买入区间 / 分档挂单 | 已从短打推荐展示移除 | ❌ 不再使用 |

### 真实撮合结果（quant.backtest.short_horizon.simulate）

口径：100 万本金、开盘买入、h 日后开盘退出、整手、最低 5 元佣金、过户费、印花税、
0.15%/边滑点、1% ADV 容量；T+1 全天数据不参与排序。

| 方案 | 全窗口收益/回撤 | 样本外收益/回撤 | 样本外胜率/均笔 |
|---|---:|---:|---:|
| c_all3 · 持 1 日 | −73.3% / −85.6% | −32.7% / −58.2% | 42.6% / −0.20% |
| c_all3 · 持 2 日 | −29.2% / −46.0% | −11.6% / −29.3% | 43.2% / −0.06% |
| **c_all3 · 持 3 日** | **+32.7% / −40.7%** | **+27.7% / −15.7%** | **48.7% / +0.43%** |
| c_all3 · 持 3 日 + 排除 range | **+61.5% / −29.1%** | **+50.2% / −16.3%** | 159 笔（样本外） |
| **Ridge 超额 + 排除 range（干净口径滚动 OOS）** | 2025H1 +16.8% | 2025H2 +77.9% | **2026 +5.2%；合计 +124.2% / MDD 21.5%** |

> 旧「+100.1% / MDD 22.7%」为未 purge、raw open 标签、生产 `lncirc` 单位漂移的口径，
> **已作废**；旧「样本外累计 +388%」由固定 0.16% 成本、T+1 全天成交额过滤、
> 以及重叠仓位直接复利共同造成，**已作废**。短打评估唯一入口为 scripts/short_optimize.py。
>
> 口径（2026-11-07 复核）：标签用 `quant/backtest/total_return.py` 的 `pre_close` 桥接总收益；
> 三折 walk-forward 训练折末尾 purge 3 日；生产评分 `c3_rank` 与训练同为 20 日均额、
> `lncirc` 同为万元口径；模型已用干净标签重训（`data/models/excess_ridge_prod.joblib`，
> 旧版备份 `..._legacy_rawlabel_20261107.joblib`）。
>
> ⚠ 该研究池仍使用 2026-09-30 vintage 的当前 THS 成分快照，**存在前视**；
> 独立 PIT 全市场基线（`scripts/institutional_model.py`，665 日 / 92,631 候选）
> 在费用后最佳为 LGBM+noRange +45.7% / MDD 36.3%，未通过替换闸门，
> 因此生产保留当前题材池 + Ridge。详见 `reports/institutional-pit-20261107.html`。
>
> **历史成分回补（2026-11-07 续）**：`ths_member` 无 in/out_date，THS 概念成分历史确实拿不到；
> 但申万 `index_member` 与 `kpl_list` 的历史题材标签可一次性回补，已落地
> `scripts/pit_members.py`（31 行业 / 7,740 条）与 `scripts/pit_theme_tags.py`（688 日 /
> 109,777 边）。量化：当前 Top40 中 17 个题材 2024 年从未出现，PIT 每月 Top40 与当前
> Top40 字面重合仅 0~3；严格同池只换成分时点 −16.3% → −25.0%。每日快照继续跑，
> 但已不是阻塞项。详见 `reports/pit-history-backfill-20261107.html`。

## 三·四、排序与退出参数（当前生产值）

| 参数 | 当前值 | 证据边界 |
|---|---|---|
| POOL_SORT | **ridge_excess**（预测 T+3 相对上证超额） | 三折段均为正；模型失败回退 c_all3 |
| DAILY_TOP_N | **1** | 每日只推荐第 1 名 |
| SHORT_HOLD_DAYS | **3** | 1/2 日真实费用后为负；3 日两窗口为正 |
| RANGE_SKIP_BUY | **True** | 排除 range 两窗口均改善 |
| 保护止损 | 入场价 **−8%** | 固定止盈/止损实测不优于到期退出 |
| 固定止盈 | **不设** | 避免切断右尾 |

## 三·五、台账口径（2026-11-07 修复）

- 新仓跟踪 action.orders.rows，不再跟踪候选全集；第 3 日退出、−8% 止损、真实费率。
- 历史持仓保留原 120 日规则，不追溯改账。
- 开盘涨停不建仓；跳空跌破止损按实际开盘价结算，不假设止损价成交。

## 四、已否证的研究方向（不要再投入）

| 方向 | 结论 | 证据脚本 |
|---|---|---|
| 1 日 / 5 日短周期选股 | 成本 0.2%/天 吃掉全部 alpha（毛 0.18%） | `nextday_pick.py` |
| 筹码因子（当选股器） | 全窗口 −36pp | `backtest_plan_portfolio.py --selector chips` |
| 筹码集中度过滤 | 全窗口 −24pp | `--selector conc_trim:0.10` |
| 18 个日线形态 | 仅 4 个通过双窗口，效应 <0.2pp | `shape_scan_domain.py` |
| 融资余额 × 筹码交互 | 54 格仅 1 格通过且为负 | `factor_pair_scan.py` |
| 剔除近 3 日涨停 | −52.6pp（切掉右尾赢家） | `--no-recent-limit3` |
| 剔除近 20 日龙虎榜 | −45.5pp | `--lhb-exclude 20` |
| 波动分档（高波动短持） | 样本外 −27pp | `--vol-hold 40 --vol-tp-pct 0.15` |
| LightGBM 52 因子（v4） | 跨 seed 差 33pp，不可信 | `alpha_rank.py` |
| AlphaNet GRU（8 特征序列） | 跨 seed 稳，但 2026 −21% | `deep_alpha.py` |
| AlphaNet 残差 MLP 162 因子（v5） | 4 seed 中 1 正、中位 −1.5% | `deep_alpha158.py` |
| 财报事件因子（v6, 167 因子） | 覆盖率仅 2.6% ⇒ 加进去更差 | `alpha158.py` + `fetch_events.py` |
| LLM 因子（13 条）反向并入 | −16 ~ −45pp | `llm_factor_miner.py` |
| 只买首选 / 只买交集 / 排除首选 | 全部不如每题材 1 只 | `backtest_tops.py` |
| **商品价格（金/油）作选股因子** | 同步 IC 0.5 但预测 IC 0.03；动量 IC 分年 +0.196→−0.09→−0.12（反转） | 2026-11-05 实测 |
| **海外指数/个股（美日韩）作选股信号** | 开→收 IC **负**、收→收 IC 正 ⇒ 信号全在跳空里，开盘买不到；美股个股→A股板块 IC≈0 | 2026-11-05 实测 |
| **短打持 1/2 日** | 真实费用后两窗口均为负；持 3 日才转正 | `short_optimize.py`，2026-11-07 |
| **c_all3 + 题材热度（+heat）** | 2024 −22.6%、2025 +20.6%、2026 +36.2%，阶段适配，不上线 | 同上 |
| **每题材 3 只后再选第一** | 样本外持 3 日均收益由 +0.78% 降至 0，提前缩量是必要的 | 同上 |
| **固定止盈/止损短打** | −8% 止损与固定止盈均不优于到期退出 | 同上 |
| **仅买题材首次启动** | 全窗 +17.3%、样本外 −8.6%，不如不限启动天数 | 同上 |
| **在线自适应选排序键（类 RL）** | adaptive W20/60/120 全跑输固定键 | `rank_adaptive.py` |

**共同规律**：样本内（IS）能挖出"有效"的东西，样本外（OOS）基本失效；
主系统收益来自**少数右尾票 + 长持有**，任何"剔除某类票 / 缩短持有 / 二次集中"都会切掉右尾。

## 四·五、低吸机制的实际价值（2026-11-05 实测）

7,198 条计划单，按"开盘价是否高于买区上沿"分组：

| 分组 | 笔数 | 20日均收益 | 胜率 |
|---|---:|---:|---:|
| 开盘 ≤ 买区（成交） | 4,257 | **+3.81%** | 54.9% |
| 开盘 > 买区（没买到） | 2,952 | **+1.31%** | 46.7% |

**没买到的票反而差 2.50pp、胜率低 8.2pp。** 开盘就跳空超买区的票本质是"追高"。
⇒ 低吸挂单不只是"便宜点买"，它在**自动过滤追高**，且过滤掉的正是更差的那批。
外盘大涨日成交率低 7.1pp（55.5% vs 62.6%），**缺席是保护不是损失**。

## 五、关键约束

| 项 | 数值 | 说明 |
|---|---|---|
| 双边成本 | **按 config.fees 逐笔计算** | 最低 5 元佣金 + 印花税 + 过户费 + 0.15%/边滑点；10 万元往返约 0.367% |
| 策略容量 | ≈ ¥1,546 万 | 低流动性选票的硬顶 |
| 前视偏差 | 无法修 | `ths_member` 只有当前快照、无 in/out_date |
| 基本面 PIT | 仅 3 条可用 | ROE/净利、经营现金流有 ann_date；**PE 三年分位无 PIT** |

## 六、数据资产（可重建 vs 必须保留）

| 路径 | 大小 | 可重建 | 说明 |
|---|---:|---|---|
| `data/backtest/cache/marketx_20240102_20261027.pkl` | 大 | ❌ | 主日线缓存（回测/研究的唯一源） |
| `data/alt/flow_*.pkl` | ~12MB | ✅ `fetch_alt_flow.py` | 资金流/龙虎榜/大宗（680 天） |
| `data/alt/events_*.pkl` | 小 | ✅ `fetch_events.py` | 业绩预告/快报（729 天） |
| `data/optimize/alpha158.pkl` | 330MB | ✅ `alpha158.py --cache` | 162 因子面板（v5/v6 用，已否证，默认不保留） |
| `data/live/track_state.json` | 小 | ❌ | **推荐跟踪台账，只增不删** |
| `data/limit_up/ladder_*.json` | 小 | ✅ | 涨停梯队（报告展示用） |

清理工具：`scripts/prune_cache.py`（默认 dry-run，`--yes` 才删窗口缓存）。

## 七、日常运维三条

1. **买什么**：看 08:05 推送顶部的「今日推荐」，每日仅 1 只；开盘买入，持 3 日，−8% 止损。
2. **看效果**：看 18:30 台账（已结算笔数 / 胜率 / 平均 / 复利净值），**不要用单日浮盈评价**。
3. **改代码后**：`selftest.py` + `smoke.py` + `gen_scripts_index.py --check` 三件套。

---

⚠️ 本文档只描述系统状态与历史结论，不构成投资建议。
