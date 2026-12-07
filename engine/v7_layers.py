# -*- coding: utf-8 -*-
"""各层买卖点单一事实源（供 README / Feishu / 审计脚本共用）。

原则
----
· 每一条都对应代码里真实存在的开关；validate() 会检查引用的 config 常量存在且值可格式化。
· 回测（topdown_v9.py）与实盘（pick_v7.py / exit_v7.py）消费同一份 config，本模块只做「文字映射」，
  不参与计算，避免文档与代码再次漂移。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import v7 as V  # noqa: E402


def _layers() -> list[dict]:
    """四层 × 买卖点（顺序即展示顺序）。"""
    return [
        {
            "layer": "大盘（市场）",
            "buy": (f"全市场涨停家数 ≥ {V.MIN_LIMIT_UP} 家"
                    f" 且 情绪温度分 ≥ {V.SENT_BUY_MIN}（弱势日不开新仓）"),
            "buy_why": (
                "涨停家数是市场赚钱效应/主线的直接度量。低于门槛说明市场没有主线、没有赚钱效应，"
                "此时的放量突破多为孤立噪声（次日无法持续）；达到门槛说明有资金在做多、有接力，"
                "突破更容易兑现。数据取信号日收盘后的全市场涨停池（PIT，不含未来信息）。"
                f"情绪温度分是市场级广度指标：< {V.SENT_BUY_MIN} 视为弱势日，同样不开新仓（PIT，lag=1 用于卖出侧）。"
            ),
            "sell": (f"上证收盘 < MA{V.MARKET_MA_BACKTEST}（{V.MARKET_MA_BACKTEST} 日均线）⇒ 全部清仓；"
                     f"情绪温度分 > {V.SENT_HOLD_MAX} 时个股/板块常规卖点暂缓（大盘清仓不受抑制）"),
            "sell_why": (
                "指数跌破短期均线代表市场整体转弱，个股再强也难独善其身；这条优先级最高、不受情绪抑制，"
                "是组合的系统性风险开关。买入不看大盘（MARKET_GATE=entry-off），只有卖出受它约束。"
            ),
            "code": "MIN_LIMIT_UP / SENT_BUY_MIN / SENT_HOLD_MAX / MARKET_GATE / MARKET_MA_BACKTEST",
        },
        {
            "layer": "行业 / 板块",
            "buy": (
                f"板块站上自身 MA7；信号日前 5 个交易日累计涨幅 ≥ {V.MIN_SEC_RET5:g}%；近 20 日上涨日量能 > 下跌日量能；"
                "只做满足条件的板块（板块内再排序取票）"
            ),
            "buy_why": (
                "个股突破需要板块共振才有持续性：板块趋势向上（站上 MA7 + 5 日动量）说明资金在行业层面流入，"
                "20 日量能对比用于排除缩量反弹。行业用对应 ETF 代表（无 ETF 的行业用等权成员合成），"
                "ETF 是实盘可直接交易的代理，避免只做「纸面板块」。"
            ),
            "sell": (
                f"A. 板块连续 ≥{V.EXIT_SEC_WEAK_DAYS} 个交易日不在板块 MA7 之上（板块连弱）；"
                f"B. 板块放量下跌：板块当日跌 且 成交额 > {V.EXIT_DUMP_VOL_MULT:g} × 前5日均额；"
                f"C. 板块单日跌幅 < {V.EXIT_SEC_DROP_PCT:g}%（单日大跌）"
            ),
            "sell_why": (
                "板块是持仓的「环境」：连弱=趋势破坏，放量跌=资金出逃，单日大跌=情绪崩塌。"
                "三条并行，触发任一条即卖出；情绪 > SENT_HOLD_MAX 时这三条暂缓（强势日不因板块噪声下车），"
                "但大盘规则不受抑制。"
            ),
            "code": "MIN_SEC_RET5 / EXIT_SEC_WEAK_DAYS / EXIT_DUMP_VOL_MULT / EXIT_SEC_DROP_PCT / SENT_HOLD_MAX",
        },
        {
            "layer": "概念",
            "buy": f"个股须属于至少 1 个「多头排列」概念（CONCEPT_MODE={V.CONCEPT_MODE}，牛市校验）",
            "buy_why": (
                "概念是题材资金的载体：个股有概念共振说明有题材资金关注，突破更容易被接力。"
                "只要求「至少一个多头概念」而不是更多，是因为实测加严（≥2 个）会砍掉大量合格信号"
                "（概念扩散度作过滤/排序均实测为负）。概念池取成员数 ≥ 50 的 68 个窄概念。"
            ),
            "sell": "概念层不直接触发卖出（只作买入前置过滤；卖出由大盘/板块/个股三条链决定）",
            "sell_why": (
                f"概念热度减弱时，持仓继续跟踪板块是否连弱、个股是否跌破此前 {V.STOCK_EXIT_MA} 日均线；"
                "若直接按概念退潮卖出，会在强势股回调时过早下车（实测把卖点交给价格更稳）。"
            ),
            "code": "CONCEPT_MODE / CONCEPT_POOL_MIN_MEMBERS",
        },
        {
            "layer": "个股",
            "buy": (
                "放量突破 B：上穿 MA7（昨收 ≤ MA7 且今收 > MA7）"
                f" + 当日涨幅 > {V.PCT_B:g}%"
                f" + 成交额 > {V.VOL_B:g} × 前5日均成交额"
                f" + 收盘 > MA28（ENTRY_MA28={int(getattr(V, 'ENTRY_MA28', 1))}）"
                f"；过滤：主板非 ST/退 · 成交额 ≥ {V.MIN_AMT/1e8:g} 亿 · 总市值 ≤ {V.MAX_MV_YI:g} 亿"
                f" · 尾盘30分钟涨幅 ≤ {V.TAIL30_MAX:g}% · 换手率 ≤ {V.TURN_RATIO_MAX:g} × 20日均换手"
                f" · 情绪分 ≥ {V.SENT_BUY_MIN}"
                "；排序：先按板块强度，再在板块内取当日涨幅最弱的一只（RANK=insec）"
            ),
            "buy_why": (
                f"MA7 上穿确认短期趋势，涨幅超过 {V.PCT_B:g}% 确认强度，成交额超过前 5 日均额的 {V.VOL_B:g} 倍确认放量，"
                f"收盘站上 MA28 确认中期结构。成交额下限为 {V.MIN_AMT/1e8:g} 亿元，"
                f"总市值上限为 {V.MAX_MV_YI:g} 亿元，尾盘涨幅上限为 {V.TAIL30_MAX:g}%，"
                f"换手上限为 20 日均换手的 {V.TURN_RATIO_MAX:g} 倍。情绪分低于 {V.SENT_BUY_MIN} 时不开新仓。"
                "同板块有多个合格候选时，优先选择当日涨幅较低者。旧 131 笔基准的 41 组可成交配对在 1、3、5 日的相对收益方向不一致。"
            ),
            "sell": (
                f"A. 个股收盘 < 此前 {V.STOCK_EXIT_MA} 个交易日的有效收盘均值（MA{V.STOCK_EXIT_MA}，不含当日）；"
                f"B. 个股放量下跌：当日跌 且 成交额 > {V.EXIT_DUMP_VOL_MULT:g} × 前5日均额；"
                "C. 灾难止损：浮亏 ≥ EXEC_STOP_LOSS（默认 0=关闭；10%/12% 为研究对照）；"
                "无时间止损、无固定止盈；卖出统一在触发日次一交易日开盘执行（T+1）"
            ),
            "sell_why": (
                f"个股收盘跌破此前 {V.STOCK_EXIT_MA} 日均值，或触发放量下跌时，记录收盘卖点。"
                "卖单在下一可成交开盘执行。旧 131 笔口径的分钟止损回放曾提前卖出随后上涨的持仓。"
            ),
            "code": "PCT_B / VOL_B / ENTRY_MA28 / MIN_AMT / MAX_MV_YI / TAIL30_MAX / TURN_RATIO_MAX / SENT_BUY_MIN / STOCK_EXIT_MA / EXIT_DUMP_VOL_MULT / EXEC_STOP_LOSS",
        },
    ]


def execution_rows() -> list[dict]:
    """执行与风控层（跨四层的共同口径）。"""
    gap = getattr(V, "ABORT_OPEN_GAP_PCT", 9.5)
    return [
        {"item": "规则生效", "rule": f"自 {V.RULE_EFFECTIVE_DATE[:4]}-{V.RULE_EFFECTIVE_DATE[4:6]}-{V.RULE_EFFECTIVE_DATE[6:]} 收盘信号起执行 {V.RULE_PROFILE}",
         "why": "已生成的收盘计划沿用当日归档的阈值；次日开盘执行原计划。"},
        {"item": "买入时点", "rule": "信号日收盘后选股 → 次一交易日 开盘买入",
         "why": "收盘信号需要收盘价才能确认，无法在当日收盘前得知；次日开盘是实盘可执行口径。"},
        {"item": "高开放弃", "rule": f"次日开盘涨幅 ≥ {gap:g}% 放弃该笔（不追高、不换票）",
         "why": "大幅高开意味着买点已被抢跑，次日开盘买入的赔率显著变差；实盘也无法在涨停板上成交。"},
        {"item": "T+1", "rule": "T 日买入，T 日收盘可判卖，最早 T+1 交易日卖出",
         "why": "同一开盘先处理旧仓成交，再按释放的资金执行新仓。未成交旧仓继续持有并保留卖单。"},
        {"item": "卖出时点", "rule": "收盘判定卖点 → 次一交易日开盘卖出",
         "why": "收盘后确认规则。开盘卖单未成交时保留原仓位和原始卖出信号。"},
        {"item": "仓位", "rule": f"MAX_POS={V.MAX_POS}：单只满仓，不加杠杆，空仓是常态",
         "why": "用户 2026-12-01 定：只做最强、不做分散；收益与回撤都集中在这一只上。"},
        {"item": "情绪抑制", "rule": f"前一日情绪分 > {V.SENT_HOLD_MAX} 时，板块/个股卖点暂缓（大盘规则除外）",
         "why": "强势日卖出会砍掉右尾（实测 95 优于 85/75/80；97 与关闭只差 1 笔，不采纳）。"},
        {"item": "空仓资金", "rule": "默认现金（不配置 ETF/国债）",
         "why": "2026-12-06 研究：黄金风险调整略优但回撤 +4pp 且 regime 依赖；银行/白酒五年负收益；用户决定不落地。"},
        {"item": "成本口径", "rule": "毛收益用于研究对照；对外只引用净额（往返 0.3691%，含双边滑点）",
         "why": "COST=0 是项目研究口径；实盘规划必须用净额，且滑点假设 0.15%/边。"},
    ]


def validate() -> list[str]:
    """检查引用的 config 常量是否存在（用于 CI / gen_strategy_tables --check）。"""
    bad = []
    for row in _layers():
        for key in str(row.get("code") or "").split("/"):
            name = key.strip()
            if name and not hasattr(V, name):
                bad.append(f"{row['layer']}: config 缺少 {name}")
    return bad


def markdown() -> str:
    rows = _layers()
    out = ["| 层级 | 买点 | 卖点 |", "|---|---|---|"]
    for r in rows:
        buy = r["buy"].replace(chr(10), "<br>")
        sell = r["sell"].replace(chr(10), "<br>")
        out.append(f"| **{r['layer']}** | {buy} | {sell} |")
    out.append('')
    out.append('### 每条规则的依据')
    out.append('')
    for r in rows:
        out.append(f"**{r['layer']} · 买点**：{r['buy_why']}")
        out.append('')
        out.append(f"**{r['layer']} · 卖点**：{r['sell_why']}")
        out.append('')
    out.append('### 执行与风控（跨层共同口径）')
    out.append('')
    out.append('| 项 | 规则 | 依据 |')
    out.append('|---|---|---|')
    for e in execution_rows():
        out.append(f"| {e['item']} | {e['rule']} | {e['why']} |")
    return chr(10).join(out)
