# -*- coding: utf-8 -*-
"""旧题材策略及兼容研究的参数源。A21337 的现行参数见 config.a21337_gh45。

为什么需要（2026-11-05 审计 P1-2）
  同一批几何参数散落多处，已经漂移：
    · 线上 `quant/screen/levels.py` 的 `STOP_ATR_MULT = 12.0`
    · 但 `backtest_theme_geometry.py` / `_multilabel.py` / `_source.py` 三处
      仍写死 `TP_MULT, STOP_MULT = 6.0, 6.0`
  ⇒ 那 3 份回测报告描述的止损宽度是线上的**一半**，数字自洽、无人报警。
  改一处忘另一处就会让回测与线上分叉，且分叉是静默的。

★ 重要说明：把 STOP 从 6.0 对齐到 12.0 会**改变**上述脚本未来重跑的结果。
  已归档的那几份报告是按 6.0 生成的，读它们时要记得这一点。
  如需复现旧数字，显式传 `--stop-mult 6.0`（各脚本均支持覆盖）。

改动纪律
  新增/调整参数只改这里；改完必须重跑 selftest（其中有"A股策略常量单一源"断言）。
"""
from __future__ import annotations

# ---- 交易几何（ATR 倍数）----
TP_ATR_MULT = 6.0        # 止盈：入场 − / + 6×ATR（低吸路径）
STOP_ATR_MULT = 12.0     # 止损：灾难刹车（**勿再调窄**，回测证明更窄更差）
MAX_HOLD_DAYS = 120      # 兜底最长持有（交易日）

# ---- 组合与并发 ----
PLAN_PER_THEME = 1       # 每题材挂单数（定稿 = 1；每题材 3 只实测 -37.7pp）
MAX_POS = 1              # 2026-11-29 用户定：每天最多买 Top1，单仓滚动
MIN_LIMIT_UP = 3         # 题材进池的最小涨停家数

# ---- 挂单池排序口径 ----
# ★★ 2026-11-06 变更：由 "stop_dist"（止损距离升序）改为 "ma20_dist"（距 MA20 升序）。
#   依据 scripts/rank_ability.py（585 天全窗口 + 273 天样本外，12 个排序键对比）：
#     · 现行 stop_dist 样本外第 1 名 **-0.92%**，是 12 个键里最差的（低于随机 +0.82%）
#     · ma20_dist 全窗口 +2.54% / 样本外 +1.68%，vs 现行 +2.60pp（1.7σ）
#     · 注意：1.7σ **未达显著**（项目纪律 <2σ 视为不可分辨）⇒ 属方向性修正，
#       不要据此认为"排第一的就会涨"。
#   可选值：c_all3 | ma20_dist | stop_dist | amt_desc | pct_desc
#
# ★★ 2026-11-06 二次变更（用户目标改为「短打」）：默认键改为 c_all3
#   目标 = 开盘价买入（竞价挂高价保证成交）、持有 1-3 日、追求胜率与累计收益。
#   依据 quant.backtest.short_horizon.simulate（真实费率、整手、容量，2026-11-07 复核）：
#     · c_all3 持3日：全窗 +32.7% / 样本外 +27.7%（胜率 48.7%、均笔 +0.43%）
#     · 排除 range 后：全窗 +61.5% / 样本外 +50.2%
#     · H1/H2 真实费用后为负；ma20_dist 样本外为负。
#   旧「样本外 +388%」由 T+1 前视过滤、低估成本与重叠仓位复利造成，已作废。
#
# ★★ 2026-11-07 三次变更：改为 ridge_excess（正则线性模型预测 T+3 相对上证超额）。
#   ★ 同日复核修正：旧「+100.1% / MDD 22.7%」为「未 purge + raw open 标签 +
#     生产 lncirc 单位漂移」口径，已作废。干净口径（pre_close 复权标签 + 折边界
#     purge 3 日 + c3_rank/lncirc train-serve 同源）：
#       2025H1 +16.8%、2025H2 +77.9%、2026 +5.2%，合计 +124.2% / MDD 21.5%；
#       c_all3+noRange 同口径 +40.7% / MDD 26.3%。
#   ⚠ 该研究池使用当前 THS 成分快照（2026-09-30 vintage），存在前视；
#     独立 PIT 全市场基线见 research/institutional/institutional_model.py（2026-11-08 移入
#     research/，旧路径 scripts/institutional_model.py 已不存在），费用后最佳 +45.7%，
#     未通过替换闸门，因此生产仍保留当前题材池 + Ridge。
#   Ridge 无随机种子；LGBM 单种子与集成均不稳定，未采用。
POOL_SORT = "ridge_excess"

# 每日最终推荐只保留第 1 名（2026-11-07 用户口径）。
DAILY_TOP_N = 1

# ---- 短打持有期（2026-11-06；2026-11-07 真实撮合复核）----
# 用户执行方式：竞价挂高价确保开盘价成交，持有到第 3 日卖出。
# H3 全窗 +32.7% / 样本外 +27.7%；H1/H2 扣费后为负。
# ⚠ c_all3 在 2024 年收益为负；最大回撤可达 40%+，实盘必须配合仓位管理。
SHORT_HOLD_DAYS = 1

# ---- 震荡市不买（2026-11-06 新增）----
# 依据 scripts/regime_test.py（开盘价买入口径，T 日收盘可知、T+1 开盘买，无前视）：
#   按上证 vs MA20 + MA20 方向分三档，排序第 1 只的 20 日收益：
#     · down（空头排列）：全窗 +5.02% / 样本外 +4.09%（胜率 59.5%）
#     · up（多头排列）  ：全窗 +1.09% / 样本外 +0.52%
#     · range（震荡）   ：全窗 -1.54% / 样本外 -1.78%   ← 两窗口都亏
#   反事实：排除 range 后，全窗 +1.50%→+2.48%、样本外 +0.87%→+1.82%（两窗口一致 +1pp）
# ⚠ 单窗口显著性不足（down vs 全部 1.85σ、排除 range 0.69σ），主要依据是**两窗口复制**。
#   开关只影响「买不买」，不改仓位与选股逻辑，可随时回退。
RANGE_SKIP_BUY = False   # 2026-11-29 胜率方案：市场过滤改由模型 idx/breadth 条件执行，不再按 range 一刀切

# ---- 执行口径（2026-11-13 用户定：与回测 entry_at_open 对齐）----
# 线上旧口径是「回踩买区挂单」，但 Ridge 回测用的是 T+1 开盘无条件买入；
# 近期核验显示买区挂单存在逆向选择（成交的 6 笔全亏）。改为开盘主路径，
# 买区仅作回踩备选。改回 "pullback" 即恢复旧文案（不删代码，便于回退）。
ENTRY_MODE = "next_open"          # next_open | pullback

# ---- 题材闸门（2026-11-13；2026-11-16 用户定：关闭）----
# 题材指数在 MA20 下方、涨停家数 <3、炸板率 >=0.5 时，不给「可下单」，降为观察。
# ★ 关闭原因（2026-11-16）：题材池只有 ~12 个（舆情 + 涨停梯队），而市场实际有 700+
#   同花顺概念；闸门一次性把 12 个全拦掉，等于「用 12 个样本判断整个市场」。
#   关闭后 theme_gate 字段仍照常计算、只展示不拦截，便于日后用影子数据复核。
THEME_GATE_ENABLED = False

# ---- 题材阶段闸门（2026-11-17 用户定：关闭）----
# 之前：只允许「启动期/发酵期」的题材出候选（加速/高潮/分歧/退潮一律降为观察）。
# 关掉依据（scripts/backtest_stage_gate.py，2025-01~2026-11，995 题材 × 452 日）：
#   · 未来 3 日均值：启动期 +0.343% / 退潮期 +0.211% / 发酵期 +0.102%；
#     **退潮期反而好于发酵期** —— 闸门在统计上没有过滤掉坏东西。
#   · 组合（持 3 日、等权、单边 13bp）：有闸门 −9.68% vs 无闸门 −9.13%，回撤几乎相同。
# 关闭后阶段标签仍照常计算（stage_cn 照常展示），只是不再阻止出候选。
STAGE_GATE_ENABLED = False
THEME_GATE_MIN_LIMIT = 3
THEME_GATE_MAX_BROKEN = 0.5

# ---- 选股闸门（2026-11-27）----
# walk-forward（sel3 信号，453 天）实测：不加闸门 +0.218%/笔、2026 −0.03%；
# 只做「预测超额 > 0 才推荐」→ +0.298%/笔、胜率 45.3%、2026 +0.03%（n=422，跳过 31 天）。
# 即：模型自己都认为要跑输的交易日，不硬推一只票。
SKIP_IF_NONPOS_EXCESS = True
# ---- 价格下限（2026-11-24 用户定：硬规则）----
# 收盘价 < 1.2 元 ⇒ 不进推荐。理由：① 面值退市风险（连续 20 个交易日收盘 <1 元即退市，
# 实测 2026-11-24 当天推荐了 0.99 元的金科股份）；② 0.01 元最小变动 = 1%，止损/ATR 几何失真；
# ③ 低价股流动性陷阱。注意：这是**风控规则**不是收益优化 —— 历史上 <2 元的信号只有 11/627（1.8%），
# 3 日均笔 +3.57%（反而高于其余 +0.62%，样本小、方差大），所以不能用回测来"证明"它更赚钱。
MIN_PRICE_YUAN = 1.2

# ---- 市场题材池（2026-11-16 用户要求）----
# 线上题材池只有 ~12 个（舆情 + 涨停梯队），而全市场有 700+ 同花顺概念。
# MARKET_THEME_TOP_K > 0 时，额外并入「全市场概念涨幅 Top-K」作为题材，再走同一套
# 阶段/候选/排序流程；0 = 关闭（默认，先观察再决定是否常开）。
# 概念涨幅来自 data/plugin/quantbox_concepts.json（21:00 刷新，盘前=上一交易日口径）。
MARKET_THEME_TOP_K = 5
MARKET_THEME_MIN_PCT = 0.5
MARKET_THEME_MIN_MEMBERS = 5

# ---- 单笔风险定仓（2026-11-14 单一源）----
# 固定分数风险法：单笔最多亏账户的 1%；仓位 = 1% / 止损距离，上限 5%。
# 例：止损距离 50% → 仓位 2%；止损距离 10% → 5%（触顶）。
RISK_PER_TRADE_PCT = 1.0
MAX_POSITION_PCT = 5.0

# ★ 2026-11-14 用户确认：线上执行口径 = 3 仓等权，每仓 1/3（与短持有回测一致）。
# 这与 1% 风险定仓是两种不同口径，二者只能选一个：
#   equal_weight：仓位 = 100% / MAX_POS（当前，33.33%）
#   risk：仓位 = 1% / 止损距离，上限 5%（旧口径，仅保留回退）
POSITION_MODE = "equal_weight"
EQUAL_WEIGHT_PCT = 100.0 / MAX_POS

# ---- 线上执行口径（健康/回测/台账统一引用）----
# 2026-11-14 曾按 16 组样本内网格选「stop=0、exit=open」。
# ★ 2026-11-26 恢复 −8% 保护止损：实盘台账 8 笔（2026-11-10~11-25）复盘，
#   同样 8 笔加 −8% 止损后累计从 **−36.77% 改善到 −29.69%**：
#   中视传媒 −13.13%→−8.26%、恒为科技 −15.19%→−10.17%、航锦科技 −9.00%→−8.26%；
#   代价是良信股份 −6.95%→−8.26%（止损后继续反弹）。尾部风险显著收敛，故恢复。
#   注：那次「stop=0 最优」是样本内 16 选 1，且当时用来排名的 plan 代理**没有模型分数**
#   （见 datahub/input_fingerprint 同日复盘），证据强度不足。
# ★ 2026-11-26 用户明确：**不要止盈止损、不要仓位控制**，优化只聚焦「选股效果」。
#   ⇒ 止损保持 0（此前基于 8 笔台账的 −8% 试探已回退，证据保留在下方注释里）。
EXEC_STOP_PCT = 0.0               # 0=不设保护止损（用户口径）；8=旧试探
EXEC_EXIT_MODE = "open"           # open | close


def position_pct(stop_distance_pct: float,
                 risk_per_trade_pct: float = RISK_PER_TRADE_PCT,
                 max_position_pct: float = MAX_POSITION_PCT) -> float:
    """按止损距离算单票目标仓位（%），触顶返回上限。"""
    if stop_distance_pct is None or stop_distance_pct <= 0:
        return 0.0
    return min(risk_per_trade_pct / stop_distance_pct * 100.0, max_position_pct)


# ---- 止损距离展示（2026-11-13 专家建议）----
# MAX_RISK_PCT 是“风险预算上限”，不是“可接受止损距离”。这里单独给出
# 展示阈值：超过 MAX_STOP_PCT 的标的在 verdict 里标注“偏宽”，但不改变
# feasible（是否入选）—— 是否强制收紧必须另做回测，不能静默改闸门。
MAX_STOP_PCT = 20.0
ENFORCE_STOP_PCT = False

# ---- 不追涨（2026-11-13）----
# 候选 20 日涨幅上限；全量回测 mom20<=20% 把 2026 折从 -5.6% 拉到 +22.2%。
MAX_MOM20_PCT = 20.0

# ---- 环境档位策略（**唯一源**）----
# tier -> (最多新开笔数, 总仓位上限%)
# ★ 2026-11-14 修「三份副本 + 键名漂移」：此前 config 写 "balance"、
#   scripts/build_playbook.py 写 "neutral"、scripts/backtest_plan_portfolio.py 又各抄
#   一份 TIER_MAXPOS/TIER_CAP。三处数值相同但键名不同 ⇒ 任何把调用方切到 config 的改动
#   都会 KeyError；改一处忘另一处则静默漂移（项目最忌讳的两套口径）。
#   现在只有本文件定义，build_playbook 与回测脚本都 import。
# ★ 该表线上生效、但**从未被回测背书**：TIER_POLICY_ENABLED=False 时档位不改仓位，
#   只写进 checks 供复盘；要恢复压制需先有回测结论（见 build_playbook 同名注释）。
ENV_POLICY = {
    "attack": (20, 100.0),
    "neutral": (14, 70.0),
    "defend": (10, 50.0),
}

__all__ = [
    "TP_ATR_MULT", "STOP_ATR_MULT", "MAX_HOLD_DAYS",
    "PLAN_PER_THEME", "MAX_POS", "MIN_LIMIT_UP", "ENV_POLICY", "POOL_SORT", "RANGE_SKIP_BUY", "SHORT_HOLD_DAYS", "DAILY_TOP_N", "THEME_GATE_ENABLED", "STAGE_GATE_ENABLED", "MIN_PRICE_YUAN",
               "SKIP_IF_NONPOS_EXCESS",
    "ENTRY_MODE", "THEME_GATE_MIN_LIMIT", "THEME_GATE_MAX_BROKEN", "MAX_MOM20_PCT",
    "MAX_STOP_PCT", "ENFORCE_STOP_PCT", "RISK_PER_TRADE_PCT", "MAX_POSITION_PCT",
    "EXEC_STOP_PCT", "EXEC_EXIT_MODE",
    "POSITION_MODE", "EQUAL_WEIGHT_PCT", "position_pct",
]
