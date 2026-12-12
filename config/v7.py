#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P01 主系统生产参数及回测命令，末尾另列四方向的预期调度。

参数变更需复核完整交易路径、更新 docs/V7_STRATEGY.md 和自动生成的分层表。
选参采用五年全样本净收益，2026 年参与筛选。对照与前向证据分开记录。
回测命令及参数快照不包含实盘持仓、资金、成交队列或账户停机状态。
"""
from __future__ import annotations

from pathlib import Path
import hashlib
import json

# P01 使用全期选择的 p01_net。train_net / full_net 为历史档案，影子组的同名键不表示切换参数。
# reports/v7_base_latest.json 和 reports/v7_nav.json 为冻结研究，使用事后成分与开盘足额成交。
# 逐日行业、已观测 ETF 与概念的重放见 research/rebuild/p01_pit_audit.py，不能混用两组收益。
# 旧实验和参数依据见 docs/CHANGELOG.md、docs/STRATEGY_LIBRARY.md 及 docs/V7_STRATEGY.md。

# 信号日收盘按放量突破 B 筛选，正式入口仅接受 B。
RULE_PROFILE = "p01_net"
RULE_FREEZE_DATE = "20261208"
RULE_EFFECTIVE_DATE = "20261208"  # 此交易日收盘起生成新规则的计划（P01 全期冠军）
TYPES = "B"          # 只做放量突破 B，正式入口不接受 A/C
PCT_B = 6.0          # 信号日涨幅必须严格大于该百分数
VOL_B = 1.1          # 当日成交额必须严格大于此前 5 个交易日平均成交额的此倍数
                     # ⚠ 是成交额(amount)不是成交量(vol/shares)；门槛 1.0~2.0 实测见 CHANGELOG 172/174。
ENTRY_MA28 = 1       # 要求当日收盘严格高于此前 28 日均线
PCT_MAX = 99.0       # 涨幅上限（%），99 = 不设
# pctile 仅供研究，正式入口通过 live_unimplemented_switches 防止启用不支持的参数。
PCT_B_MODE = "abs"   # "abs"=绝对阈值（现行）/ "pctile"=横截面分位
PCT_B_PCTILE = 95.0  # pctile 模式的分位（%）；仅当 PCT_B_MODE="pctile" 生效
TURN_RATIO_MAX = 1e9  # P01：关闭换手率上限（原 train_net 为 3.0）

# 高开放弃线是开盘约束。用当日官方参考价计算并向上取整至分，达到或超过即放弃。
# 信号日先按原始收盘价给出提示，除权日按新参考价重算。对照试验见 overview.md。
ABORT_OPEN_GAP_PCT = 9.5
# 独立的竞价涨幅过滤器默认关闭。不要把其研究阈值当作高开放弃线。
AUCTION_MAX_GAIN_PCT = 0.5
AUCTION_FILTER = 0        # 0=关闭（2026-12-05 用户口径：默认不拦）；1=启用（仅作对照实验）

# 板块与概念。正式 run_mode=bull，牛市由上证均线状态决定。
# 信号日可观察的行业 ETF 优先，缺代理时使用行业成员等权序列。
ALIGN_MODE = 1       # 牛市要求板块 MA7>MA28>MA56，正式 run_mode=bull 不触发红利分支
CONCEPT_MODE = 1     # 个股须属于至少一个「概念多头排列」的概念（仅牛市生效）
# 概念门仅在牛市生效，历史回放的名称证据与成分快照限制见 docs/PIT_IMPACT_20261211.md。
CONCEPT_POOL_MIN_MEMBERS = 50   # 概念池：成员数 >= 50（ge50）

# 排序由 engine/v7_rank.py 处理，使用板块强度、同板块当日涨幅等键。
RANK = "insec"   # 板块内当日涨幅**最弱**优先（板块强度仍是第一键）      # sector | gain | conc | insec
# ret5 是排序依据，独立于下方 MIN_SEC_RET5 过滤开关。
SECTOR_RANK = "ret5" # ret5 | ret1 | trend
# TOP_SECTOR 为 0 时不限制板块名次。
TOP_SECTOR = 0
# train_net 曾要求行业 5 日涨幅至少 2.5%，该阈值不适用于 P01。
MIN_SEC_RET5 = -99.0  # P01：关闭行业 5 日涨幅门槛（原 train_net 为 2.5）

# 保留回测专用或默认关闭的研究开关。
MIN_SHARE_CHG = -99.0   # 行业 ETF 份额 5 日变化率下限（-99=不设；回测专用）
MIN_RESONANCE = 0       # 要求所属概念中至少 N 个 5 日上涨（0=不设；回测专用）
# DIVETFS 只用于研究的 run_mode=bear 分支。
DIVETFS = {"银行", "保险", "煤炭开采", "火力发电", "水力发电", "新型电力", "石油开采", "黄金", "白酒"}

ETF_SCORE = 0           # 1=启用综合评分（已证伪，默认关）
MIN_REL5 = -99.0        # 个股相对行业 ETF 的 5 日超额下限（-99=不设）

# 买点市场门按信号日读取，另需涨停数达到 MIN_LIMIT_UP。任何一项缺失均不开新仓。
SENT_BUY_MIN = 40
# 上证收盘 ≥ MA7 且前一交易日情绪严格超过阈值时，才暂缓新触发的常规卖点。
SENT_HOLD_MAX = 95
# 已经触发的待卖订单不因情绪变化撤销。
SENT_LAG = 1               # 正式卖点读取前一交易日情绪分，且上证收盘 ≥ MA7 才能暂缓
MV_MODE = "fixed"          # 市值约束口径（fixed=绝对 800 亿；实验见 CHANGELOG 127/128）
TAIL30_MAX = 0.75         # 信号日最后30根分钟线首尾收盘涨幅上限（%），超过则不买
# TAIL30_MAX 比较 14:31 和 15:00 两根分钟收盘价，缺任一尾盘分钟即剔除候选。
SECOND_ENTRY_DAYS = 0    # 二次入场仅供对照，0 表示关闭

MAX_POS = 1          # 最多持有一只，按排序与账户状态生成计划
MAX_PER_SEC = 9      # 单行业最多持有数

# 买入市场门与个股成交额门。涨停数按证券代码去重，成交额单位为元。
MIN_LIMIT_UP = 50    # 信号日全市场涨停家数低于此值或缺记录时不开新仓
MIN_AMT = 100_000_000  # P01：成交额下限 1 亿（原 train_net 1.25 亿）

# 以下指标不能替代涨停家数和情绪双门。P01 不额外要求上证成交额或收盘高于均线。
MARKET_AMT_MIN_YI = 0.0   # 上证成交额下限（亿元），**市场级**；0=不限

MARKET_MA = 0             # 买入侧指数均线门，0 为关闭
# 指数均线仍用于牛熊状态与卖点暂缓。
MARKET_GATE = "entry-off"  # P01 买入不看指数均线，破 MA7 清仓由 DISABLE_SELL_RULES 关闭
# 保留 MA7 计算。大盘跌破 MA7 不形成 P01 卖单。
MARKET_MA_BACKTEST = 7    # 卖出侧大盘均线周期（买侧由 MARKET_GATE 控制）

# 股票池按日期核对证券资格，见 engine/v7_universe.py。
MIN_LIST_DAYS = 60        # 上市不足 60 个交易日（约3个月）不做；与 ST/科创/创业/北交合并为股票池一行
# 交易日数以交易日历及证券主表为准。
MIN_MA_VALID = 7          # ★ 2026-12-04 新增：MA7 必须由 **7 个真实收盘价**算出。
# 代码前缀仅为范围过滤，不能替代历史上市状态与风险警示检查。
EXCLUDE_PREFIX = ("688", "689", "300", "301", "302", "8", "4", "920")
EXCLUDE_NOTE = "默认仅沪深主板 A 股，信号日与开盘日均核对上市、ST/退状态"


# 板块开关（2026-12-02）：把 EXCLUDE_PREFIX 拆成三组，策略页的「市场范围」可以
# 只排除其中一部分（例如放开创业板看看当天有没有票）。默认三组全排 = 上面的现口径。
BOARD_PREFIXES = {
    "kcb": ("688", "689"),      # 科创板（20% 涨跌幅）
    "cyb": ("300", "301", "302"),
    "bj": ("8", "4", "920"),    # 北交所旧段 8x/4x + 新段 920（30% 涨跌幅）
}


def excluded_prefixes(exclude_kcb: bool = True, exclude_cyb: bool = True,
                      exclude_bj: bool = True) -> tuple[str, ...]:
    """按板块开关拼出要排除的前缀集合；默认三块全排，等价于 EXCLUDE_PREFIX。"""
    out: list[str] = []
    if exclude_kcb:
        out.extend(BOARD_PREFIXES["kcb"])
    if exclude_cyb:
        out.extend(BOARD_PREFIXES["cyb"])
    if exclude_bj:
        out.extend(BOARD_PREFIXES["bj"])
    return tuple(out)


def is_excluded_code(code: str, prefixes: tuple[str, ...] = EXCLUDE_PREFIX) -> bool:
    """代码段是否在本策略做多范围外。**所有脚本必须调这里**，别再各写一份元组。

    prefixes 默认取 EXCLUDE_PREFIX；策略页按板块开关传 excluded_prefixes(...) 的结果。
    """
    symbol, sep, exchange = str(code).partition(".")
    if not sep or len(symbol) != 6 or not symbol.isascii() or not symbol.isdigit():
        return True
    if exchange == "SH" and symbol.startswith(("600", "601", "603", "605")):
        return False
    if exchange == "SZ" and ("000001" <= symbol <= "000999" or "001200" <= symbol <= "004999"):
        return False
    # 研究界面可显式打开其它股票板块。B股、基金、存托凭证与未知代码始终排除。
    return not any(exchange == venue and symbol.startswith(group) and not symbol.startswith(prefixes)
                   for venue, group in (("SH", BOARD_PREFIXES["kcb"]), ("SZ", BOARD_PREFIXES["cyb"]),
                                        ("BJ", BOARD_PREFIXES["bj"])))

# total_mv 面板及 --max-mv 使用亿元，只有旧接口 MAX_MV 使用元。
MAX_MV_YI = 800.0    # 总市值上限（亿元）；超过视为大盘股，弹性不足
MAX_MV = MAX_MV_YI * 1e8   # 兼容旧引用（元），新代码一律用 MAX_MV_YI

# 固定止损在 P01 回测及正式判定中均关闭，持仓最高收盘回撤另看 P01_TRAIL_GIVE_PCT。
BACKTEST_STOP_LOSS = 0.0

EXEC_STOP_LOSS = 0.0

# 原始模拟交易 ret 使用 COST。对照净收益另按 config/fees.py 计入往返费用和滑点，
# 避免重复扣费。实盘流水的净收益估算按每次买卖现金流计算。
COST = 0.0

# 放量比较按成交额。P01 使用个股放量跌，板块放量跌已关闭。
EXIT_DUMP_VOL_MULT = 1.5   # 「放量」定义：成交额 > N × 前5日均额（个股与板块共用）
# 以下两个阈值保留供研究，相关卖点经 DISABLE_SELL_RULES 关闭。
EXIT_SEC_WEAK_DAYS = 2     # 旧板块连弱天数，P01 禁用
EXIT_SEC_DROP_PCT = -2.5   # 旧板块单日跌幅阈值，P01 禁用

# 禁用项名称由 engine/v7_exit.py 检查。stock_break 是旧 MA7 规则，与独立 MA5 卖点不同。
# 旧板块三项关闭后，板块均线趋势失守仍可触发。浮盈暂缓仅为研究开关。
DISABLE_SELL_RULES = "market_break,stock_break,sector_weak,sector_dump,sector_drop"  # P01 另保留个股 MA5、放量跌、两条趋势失守、峰值回撤与限时退出
HOLD_IF_PROFIT_ABOVE = -1.0   # <0=关闭；浮盈阈值（%）

# 账户级风控见 engine/v7_kill_switch.py 和 docs/P01_KILL_SWITCH.md。L1 仅阻止新仓与换入。
# 比较从初始净值 1 开始的最大回撤，不能用回测报告代替实盘账户。L0、L2 仅提示复核。
# L2 按完整已平周期计算，当前净值相对于最近窗口峰值的回撤达到阈值时告警。
KILL_SWITCH_ENABLED = True
KILL_L0_DD = 30.0        # 账户最大回撤告警线（%）
KILL_L1_DD = 40.0        # 账户最大回撤停新仓线（%），继续处理持仓退出
KILL_L2_LOSSES = 6       # 连续净收益 ≤ 0 的已平仓周期数
KILL_L2_WINDOW = 20      # 滚动窗口笔数
KILL_L2_DD = 15.0        # 滚动窗口回撤告警线（%）


def as_profile_args() -> dict:
    """列出内核原生参数尚未覆盖的规则。P01 已全部下沉，故返回空字典。

    此处只核对规则参数，历史名单和预热证据仍由具体回放入口选择。
    """
    return {}


def repro_command(out: str = "reports/v7_base_latest.json",
                  expected: str = "reports/v7_forward_validation/legacy/full_net.json") -> str:
    """用冻结的买卖点及风控组合生成独立复核命令。

    该路径使用 verify_factorial_direct，与 as_command(..., legacy=True) 在相同冻结样本及 ETF 下核对逐笔。
    默认输出会写入基准报告，独立分析时请另传 out。
    """
    return (
        f"E:/anaconda3/python.exe -m research.rebuild.verify_factorial_direct "
        f"--buy {FACTORIAL_BUY_PROFILE} --sell {FACTORIAL_SELL_PROFILE} "
        f"--risk-index {FACTORIAL_RISK_INDEX} "
        f"--expected {expected} --out {out}"
    )


def live_unimplemented_switches() -> list[str]:
    """**只在回测内核实现、实盘未实现**的研究开关（2026-12-07 审查新增）。

    为什么要有这个函数：本项目已复发 4 次「加了参数但消费方漏接」。
    当前 `PCT_B_MODE` / `HOLD_IF_PROFIT_ABOVE` 只在 `topdown_v9` 里生效，
    `pick_v7` / `exit_v7` / `check_sell_v7` 都没有实现 ⇒ 一旦有人把 config 改成非默认，
    **回测/复盘立刻变、实盘不变**，正是 2026-12-01「实盘 AB、回测 B」的同一类事故。
    ⇒ 实盘入口在开跑前调用本函数，非空即拒绝（fail-closed），而不是静默分叉。
    `DISABLE_SELL_RULES` 不算：它已接进 `engine/v7_exit.decide()`，两侧同源。
    """
    bad: list[str] = []
    if str(PCT_B_MODE) != "abs":
        bad.append(f"PCT_B_MODE={PCT_B_MODE!r}（pick_v7 未实现分位买点）")
    if float(HOLD_IF_PROFIT_ABOVE) >= 0:
        bad.append(f"HOLD_IF_PROFIT_ABOVE={HOLD_IF_PROFIT_ABOVE:g}（decide() 未实现浮盈抑制）")
    return bad



# 研究封存规则见 docs/RESEARCH_GOVERNANCE.md。research_allowed 只校验传入的日期及用途。
# 研究脚本需显式调用，不能据此推断所有脚本都已自动拦截。
VALIDATION_SEALED_FROM = "20270101"


def research_allowed(as_of: str, purpose: str = "tuning") -> tuple[bool, str]:
    """判断某个数据日期是否可用于指定用途。返回 (是否允许, 说明)。

    purpose
    -------
    "tuning"      选参 / 改参数 / 淘汰候选 / 比较方案优劣  → 封存期**禁止**
    "validation"  验收（一次性 benchmark，回答「过 / 不过」） → 封存期**允许**
    "monitor"     实盘运行、盯盘、生成信号                    → 任何日期都允许

    `as_of` 非 8 位数字时报错而不是放行（fail-closed：宁可早报错，
    也不要因为日期格式不对而把封存期当成可用数据）。
    """
    d = str(as_of or "").strip()
    if len(d) != 8 or not d.isdigit():
        raise ValueError(f"as_of 需为 YYYYMMDD，收到 {as_of!r}")
    if purpose not in ("tuning", "validation", "monitor"):
        raise ValueError(f"未知 purpose={purpose!r}（可选 tuning/validation/monitor）")
    if purpose in ("validation", "monitor"):
        return True, f"{purpose} 不受封存限制（{d}）"
    if d < VALIDATION_SEALED_FROM:
        return True, f"{d} 早于封存起始日 {VALIDATION_SEALED_FROM}，可用于选参"
    return False, (f"{d} 已进入封存验证集（起始 {VALIDATION_SEALED_FROM}）⇒ "
                   f"禁止用于选参/淘汰候选/比较优劣；只可用于一次性验收（purpose='validation'）")


# 板块日收益用小数，等权成员涨跌百分数需除以 100。指数和板块窗口与个股卖点分开。
EXIT_MA_WINDOW = 7         # 指数及行业的均线窗口（交易日）
# MA5 取判定日前固定 5 个交易日。正式调用要求至少 3 个有效收盘，不向前补足停牌缺值。
STOCK_EXIT_MA = 5          # 个股卖点独立比较此前五日有效收盘的均值，不含信号日

# 买点的个股多头和板块非空头用信号日前数据。卖点的趋势失守比较昨日与今日的状态。
# 买入日收盘记第 0 日。持仓回撤、限时退出与两条趋势失守均受前述暂缓条件约束。
ENTRY_STOCK_MA_BULL = (5, 20, 60)
ENTRY_SECTOR_MA_NONBEAR = (10, 30, 60)
EXIT_STOCK_TREND_MA = (5, 10, 20)
EXIT_SECTOR_TREND_MA = (5, 20, 60)
P01_TRAIL_GIVE_PCT = 5.0
P01_MAX_HOLD_DAYS = 3

# 冻结研究坐标供 repro_command 的独立回放校验。P01 六项买卖和持仓参数已由内核原生支持。
FACTORIAL_BUY_PROFILE = "d88_p6_v1.1_a100000000__bull_5_20_60__nonbear_10_30_60"
FACTORIAL_SELL_PROFILE = "m06_w0__stock_lost_bull_5_10_20__sector_lost_bull_5_20_60"
FACTORIAL_RISK_INDEX = 4   # exit_risk_factorial 的组合序号；= {stop_loss 0, take_profit 0, trail_give 5, max_hold 3}

# 触发日收盘只产生卖点，卖单最早在下一交易日开盘按可成交报价模拟。
EXIT_AT_NEXT_OPEN = True
# 受阻时待卖保留至后续可成交开盘。期末仍占用仓位的交易在 open_positions 单列估值。

# ---------------------------------------------------------------- 数据

HISTORY_START = "20220104"   # 回测起点
MARKET_INDEX = "000001.SH"   # 大盘基准（上证）

# ★ 实盘回看窗口必须与回测**同一语义**（2026-12-01 对齐）
# 排序键 `gain_since_low` = 个股现价 / 个股在「板块近 LOOKBACK_TDAYS 交易日最低点」
# 那天的收盘 - 1。回测里信号日 i 满足 `lo = i-250`；实盘原来只取 120 **自然日**
# （约 80 个交易日），`lo = max(0, i-250)` 恒等于 0 ⇒ 实际算的是「窗口内低点」，
# 与回测的「近一年板块低点」不是同一个点，排序结论不可复现。
LOOKBACK_TDAYS = 250   # 板块低点回看（交易日），与 topdown_v9 的 `i-250` 一致
WARMUP_TDAYS = 12      # 预热：MA56 / 20 日量能 / 5 日强度 全在 250 内，留少量余量
# 实盘取数窗口 = LOOKBACK + WARMUP 个交易日（而非自然日），保证 `lo > 0` 真正回溯
START_TDAYS = LOOKBACK_TDAYS + WARMUP_TDAYS


def as_backtest_args() -> dict:
    """生成与当前配置等价的回测参数（供 `v7_review` 与文档复现使用）。"""
    return {
        "types": TYPES, "pct_b": PCT_B, "pct_max": PCT_MAX, "vol_b": VOL_B,
        "entry_ma28": ENTRY_MA28, "align_mode": ALIGN_MODE,
        "concept_mode": CONCEPT_MODE, "concept_pool": "ge50",
        "rank": RANK, "sector_rank": SECTOR_RANK,
        "top_sector": TOP_SECTOR, "min_sec_ret5": MIN_SEC_RET5,
        "min_share_chg": MIN_SHARE_CHG, "min_resonance": MIN_RESONANCE,
        "max_pos": MAX_POS, "max_per_sec": MAX_PER_SEC,
        "min_amt": MIN_AMT, "max_mv": MAX_MV_YI, "stop_loss": BACKTEST_STOP_LOSS,
        "min_limit_up": MIN_LIMIT_UP,
        "abort_open_gap": ABORT_OPEN_GAP_PCT,
        "sec_weak_days": EXIT_SEC_WEAK_DAYS, "min_ma_valid": MIN_MA_VALID, "exit_sec_drop": EXIT_SEC_DROP_PCT,
        "exit_ma": STOCK_EXIT_MA,
        # ★★ 2026-12-09（六规则下沉）：P01 的六条规则已接进 `topdown_v9` 的 argparse
        #   （`--entry-stock-ma-bull` / `--entry-sector-ma-nonbear` /
        #    `--exit-stock-trend-ma` / `--exit-sector-trend-ma` / `--trail-give` / `--max-hold`）。
        #   此前它们只由研究 harness 注入 ⇒ 照 `as_command()` 跑是 **214 笔 / 净 +516.04%**，
        #   而基准是 **156 笔 / +8221.63%**，差 15.9 倍且不报错。
        #   ⚠ 六个键缺任何一个都会退回这套「另一策略」；改这里必须重跑下沉验收
        #     （逐笔全等，见 docs/OPTIMIZATION_20261209.md）。
        "max_hold": P01_MAX_HOLD_DAYS,
        "trail_give": P01_TRAIL_GIVE_PCT,
        "entry_stock_ma_bull": ",".join(map(str, ENTRY_STOCK_MA_BULL)),
        "entry_sector_ma_nonbear": ",".join(map(str, ENTRY_SECTOR_MA_NONBEAR)),
        "exit_stock_trend_ma": ",".join(map(str, EXIT_STOCK_TREND_MA)),
        "exit_sector_trend_ma": ",".join(map(str, EXIT_SECTOR_TREND_MA)),
        # ★ 2026-12-02：三个可选闸门**显式**进回测参数，不再依赖 argparse 默认值。
        #   值与原默认完全一致（7 / 0.0 / 0）⇒ 基线数字不变，只是把「隐式默认」变成
        #   「显式传递」，避免将来有人改了 `topdown_v9` 的默认值后复盘口径悄悄漂移。
        "market_ma": MARKET_MA_BACKTEST,
        "market_gate": MARKET_GATE,
        # ★ 2026-12-04 补：情绪闸门此前**没进 as_command**（生成命令缺 --sent-*，跑出来是旧口径 95 笔），
        #   违返本函数「生成与当前配置等价的回测参数」承诺，已修。
        "sent_min": SENT_BUY_MIN,
        "sent_hold": SENT_HOLD_MAX,
        "sent_lag": SENT_LAG,
        "mv_mode": MV_MODE,
        "market_amt_min_yi": MARKET_AMT_MIN_YI,
        "min_list_days": MIN_LIST_DAYS,
        # ★ 2026-12-03 补：`SECOND_ENTRY_DAYS` 此前**只写在 config、没进 as_command**，
        #   而 `topdown_v9 --second-entry-days` 的 argparse 默认值是 **0（关闭）**
        #   ⇒ 照 `as_command()` 生成的命令跑出来是 **109 笔 / +860.39% / 回撤 42.69%**（end=20261202），
        #      而线上口径（=10）是 **130 笔 / +1494.47% / 回撤 39.92%**。差 21 笔、634pp。
        #   这是本函数「生成与当前配置等价的回测参数」承诺的**实际违约**，已修。
        #   ⚠ 仍存在已知不对称：`pick_v7` 默认取 config(10)、`topdown_v9` 默认 0。
        #      不动 topdown_v9 默认值，避免改动既有回测基线；一律显式传参。
        "second_entry_days": SECOND_ENTRY_DAYS,
        "tail30_max": TAIL30_MAX,
        # 两侧保留换手率上限参数，P01 以极大值关闭该过滤。
        "turn_ratio_max": TURN_RATIO_MAX,
        # ★ 2026-12-05：成交口径也进参数表。此前它只是模块常量 ⇒ 命令里看不出来、
        #   结果文件里也没有 ⇒ 一晚换四次口径后无法区分文件。现与其它参数同等对待。
        # ★ 2026-12-05（D10）：放量倍数也进参数表。此前它只是模块常量、内核直接引用
        #   ⇒ 个股/板块两条「放量下跌」卖点**从未被 A/B 过**（D9 重验只能打探针副本）。
        #   参数化后与其它阈值同等对待：命令里可见、结果文件里可区分。
        "dump_vol_mult": EXIT_DUMP_VOL_MULT,
        "exit_at_next_open": int(EXIT_AT_NEXT_OPEN),
        # ★ 2026-12-05（D1）：竞价确认进参数表。此前只存在于 `auction_check.py` 的字面量里，
        #   回测压根不知道这条规则 ⇒ 研究口径与实盘口径静默分叉。
        "auction_max_gain": (AUCTION_MAX_GAIN_PCT if AUCTION_FILTER else -1.0),
        # 五年冠军关闭原个股破 MA7 规则，使用上面独立的 exit_ma=5。两个参数都须传给内核。
        "pct_b_mode": PCT_B_MODE,
        "pct_b_pctile": PCT_B_PCTILE,
        "disable_sell_rules": DISABLE_SELL_RULES,
        "hold_if_profit_above": HOLD_IF_PROFIT_ABOVE,
    }


def replay_defaults(cache: str) -> dict:
    """标准回放的证据口径。只有匹配的冻结行情才挂载已校验的前置包。"""
    settings = dict(warmup_mode="live", sector_source="fine-pit", fine_proxies="observed",
                    concept_members="observed", signal_cutoff="20:00:00", avoid_open_rotation=1)
    if Path(cache).name == "marketx_20220104_20261204.pkl":
        settings.update(industry_etf_cache="data/etf/industry_etf_qfq_20261204.pkl",
                        prehistory_dir="data/backtest/v7_prehistory_20220104")
    return settings


def replay_inputs(cache: str, *, legacy: bool = False) -> list[str]:
    if legacy:
        return ["--warmup-mode", "legacy"]
    return [item for k, v in replay_defaults(cache).items() for item in ("--" + k.replace("_", "-"), str(v))]


def as_command(cache: str, out: str, end: str, *, legacy: bool = False) -> str:
    """当前 P01 参数及收盘时点回放。legacy=True 仅用于旧实验复现。"""
    replay = " ".join(replay_inputs(cache, legacy=legacy))
    cache = f'"{cache}"' if " " in str(cache) else cache
    out = f'"{out}"' if " " in str(out) else out
    a = as_backtest_args()
    return (
        f"E:/anaconda3/python.exe research/rebuild/topdown_v9.py "
        f"--start {HISTORY_START} --end {end} {replay} "
        f"--types {a['types']} --pct-b {a['pct_b']} --pct-max {a['pct_max']} "
        f"--vol-b {a['vol_b']} --entry-ma28 {a['entry_ma28']} "
        f"--align-mode {a['align_mode']} --concept-mode {a['concept_mode']} "
        f"--concept-pool {a['concept_pool']} --rank {a['rank']} "
        f"--sector-rank {a['sector_rank']} --top-sector {a['top_sector']} "
        f"--min-sec-ret5 {a['min_sec_ret5']} "
        f"--min-share-chg {a['min_share_chg']} --min-resonance {a['min_resonance']} "
        f"--max-pos {a['max_pos']} --max-per-sec {a['max_per_sec']} "
        f"--min-amt {a['min_amt']:.0f} --max-mv {a['max_mv']:.0f} --abort-open-gap {a['abort_open_gap']:g} "
        f"--min-limit-up {a['min_limit_up']} "
        f"--sec-weak-days {a['sec_weak_days']} --min-ma-valid {a['min_ma_valid']} --exit-sec-drop {a['exit_sec_drop']:g} "
        f"--exit-ma {a['exit_ma']} "
        f"--market-ma {a['market_ma']:.0f} --market-gate {a['market_gate']} "
        f"--sent-min {a['sent_min']:.0f} --sent-hold {a['sent_hold']:.0f} --sent-lag {a['sent_lag']} "
        f"--mv-mode {a['mv_mode']} "
        f"--market-amt-min-yi {a['market_amt_min_yi']:g} "
        f"--min-list-days {a['min_list_days']} "
        f"--stop-loss {a['stop_loss']} --second-entry-days {a['second_entry_days']} --tail30-max {a['tail30_max']} "
        f"--turn-ratio-max {a['turn_ratio_max']:g} "
        f"--dump-vol-mult {a['dump_vol_mult']:g} "
        f"--exit-at-next-open {a['exit_at_next_open']} "
        f"--auction-max-gain {a['auction_max_gain']:g} "
        f"--pct-b-mode {a['pct_b_mode']} --pct-b-pctile {a['pct_b_pctile']:g} "
        f"--disable-sell-rules \"{a['disable_sell_rules']}\" "
        f"--hold-if-profit-above {a['hold_if_profit_above']:g} "
        # 六个参数都传给原生内核。冻结研究另需配套的行情缓存及成分。
        f"--max-hold {a['max_hold']} --trail-give {a['trail_give']:g} "
        f"--entry-stock-ma-bull \"{a['entry_stock_ma_bull']}\" "
        f"--entry-sector-ma-nonbear \"{a['entry_sector_ma_nonbear']}\" "
        f"--exit-stock-trend-ma \"{a['exit_stock_trend_ma']}\" "
        f"--exit-sector-trend-ma \"{a['exit_sector_trend_ma']}\" "
        f"--cache {cache} --out {out}"
    )


def params_snapshot() -> dict:
    """当前档案的**可核验参数快照**（含 sha256），用于把 RULE_FREEZE_DATE 从「标签」变成「指纹」。

    2026-12-07/08 两轮审计都指出：`RULE_FREEZE_DATE` 只是个日期字符串，
    它并不物理冻结参数 —— 之后改任何常量，"同一冻结档案"的回放就会变，而没人能发现。
    现在回测产物把这份快照（含 hash）写进 `meta.params_snapshot`，
    selftest 用「产物 hash == 现算 hash」判定「改了 config 却没有重跑基准」。
    """
    payload = {
        "profile": RULE_PROFILE,
        "effective_date": RULE_EFFECTIVE_DATE,
        "freeze_date": RULE_FREEZE_DATE,
        "backtest_args": as_backtest_args(),
        "profile_args": as_profile_args(),
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return {**payload, "sha256": hashlib.sha256(blob.encode()).hexdigest()[:16]}


# ===== 定时任务清单（单一事实源）=====
# ★★ 2026-12-08 用户明确告知：**实际调度部署在 DeepSeek harness 上，不在 WorkBuddy 平台**。
#   所以「本机 automation 列表」与「本机 logs/quant_v7.jsonl 留痕」都**不是**调度状态的证据：
#     · 平台任务列表为空 ≠ 任务没在跑（可能跑在别处）；
#     · 本机留痕停更   ≠ 策略停跑（外部调度若产出不回写本目录，留痕天然不更新）。
#   任何「停跑/在跑」的结论都必须先问「哪台机器、哪个调度器」，不得由本机留痕单独推断。
SCHEDULE_PLATFORM = "DeepSeek harness（外部调度，非本机 automation 平台）"
SCHEDULE_TELEMETRY_NOTE = (
    "本机 logs/quant_v7.jsonl 记录**在项目目录下执行**的 run 和 push 等事件；"
    "若任务在外部 harness 运行且产出不回写本目录，留痕停更属正常，须到 harness 侧核对。"
)
# 仅记录预期命令，不证明外部调度的实际状态。盘中主题没有交易调度。
SCHEDULE: tuple[dict, ...] = (
    {"time": "工作日 20:00", "task": "主选股（数据、情绪、选股、影子账户、对账、收盘卖点、账户风控与推送）",
     "cmd": "scripts/quant_v7.py run",
     "rrule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=20;BYMINUTE=0"},
    {"time": "工作日 09:00", "task": "晨间提醒（重推按文件名排序的最后一份正式快照，需核对基准日）",
     "cmd": "scripts/quant_v7.py push",
     "rrule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9;BYMINUTE=0"},
    {"time": "工作日 14:46", "task": "H01 尾盘回马枪纸面扫描（等待 14:50 报价并写本地结果，表格同步另行执行）",
     "cmd": "scripts/huimaqiang_scan.py --mode live",
     "rrule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=14;BYMINUTE=46",
     "paper_only": True},
    {"time": "工作日 09:00–14:50 每10分钟", "task": "微博博主盘中扫描",
     "cmd": "scripts/weibo_intraday_scan.py",
     "rrule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9,10,11,12,13,14;BYMINUTE=0,10,20,30,40,50",
     "paper_only": True},
    {"time": "工作日 09:29", "task": "微博 09:20 起专项扫描",
     "cmd": "scripts/weibo_intraday_scan.py --since 09:20",
     "rrule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9;BYMINUTE=29", "paper_only": True},
    {"time": "工作日 15:00", "task": "微博收官扫描",
     "cmd": "scripts/weibo_intraday_scan.py",
     "rrule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=15;BYMINUTE=0", "paper_only": True},
    {"time": "工作日 20:30", "task": "博主推荐板块追踪",
     "cmd": "scripts/feishu_sector_tracker_sync.py",
     "rrule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=20;BYMINUTE=30", "paper_only": True},
    {"time": "工作日 20:40", "task": "博主推荐台账及胜率更新",
     "cmd": "scripts/feishu_blogger_ledger_sync.py",
     "rrule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=20;BYMINUTE=40", "paper_only": True},
)
