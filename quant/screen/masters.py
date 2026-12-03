# -*- coding: utf-8 -*-
"""大佬经验选股：把九位投资者的核心原则蒸馏成可计算、可解释的评分卡。

⚠ 这是「代理」，不是他们本人的完整方法论。
   日线只能表达价格 / 成交量 / 换手 / 市值 / 行业；财报 PIT、调研、仓位管理都不在本模块内。
   每条规则都写明「来自哪句话」「可计算代理」「代理丢掉了什么」，避免把代理当成原方法论。

2026-11-16 改版：按用户要求补上**针对 A 股**的大佬（段永平 / 张磊 / 陈小群），
并把本土风格权重提到 60%。原来的海外经典（利弗莫尔 / 欧奈尔 / 巴菲特 / 林奇）降到 40%，
因为它们的原始语境是美股（无涨跌停、T+0、机构主导），在 A 股只能算「通用原则」。

设计约束
--------
1. 只用 T 日收盘前可见的数据（含过去 20 日 OHLCV、当日行业与全市场情绪），无未来函数。
2. 导出脚本与回测脚本共用 score_masters，禁止两处各写一套（本项目踩过漂移）。
3. 可解释：返回逐位大佬的子分与命中原因。
4. 不承诺 alpha：有没有超额收益只由 scripts/backtest_schemes.py 回答。
"""
from __future__ import annotations

import math
import statistics

#: 九位大佬。group=A股 / 海外；A 股权重合计 0.58（本土风格优先）
MASTERS = (
    {
        "key": "fengliu", "name": "冯柳", "family": "emotion", "group": "A股", "weight": 0.16,
        "principle": "弱者体系：在下跌里买，赚的是别人情绪修复的钱",
        "proxy": "20 日跌幅≥8% + 当日止跌（涨跌幅≥-1.5%）+ 缩量（量比≤0.95）+ 距 MA20 -18%~-2%",
        "lost": "不看基本面是否恶化，也不看长期逻辑，只做情绪代理",
    },
    {
        "key": "duan", "name": "段永平", "family": "value", "group": "A股", "weight": 0.13,
        "principle": "买股票就是买公司：看懂的好公司、合理价格、拿得住（本分 + 长期）",
        "proxy": "流通市值≥300 亿 + 换手≤5% + 日波动≤2.5% + 20 日温和上行 0~15% + 站上 MA20；"
                 "有 PIT 财报时再加 ROE 前 40% + 负债≤60% + 每股经营现金流>0",
        "lost": "没有商业模式/企业文化/现金流（无 PIT 财报）⇒ 用「大市值 + 低换手 + 低波动」代理",
    },
    {
        "key": "zhang", "name": "张磊", "family": "trend", "group": "A股", "weight": 0.11,
        "principle": "长期主义 + 赛道：找结构性变化里最强的行业，买行业里最好的公司",
        "proxy": "所属行业中位 20 日动量>0（赛道在走强）+ 个股动量全市场前 40% + 站上 MA20",
        "lost": "只有行业动量，没有产业研究；也没有「最好公司」的基本面判据",
    },
    {
        "key": "chen", "name": "陈小群", "family": "emotion", "group": "A股", "weight": 0.12,
        "principle": "分歧转一致：昨天还在分歧（跌/平），今天用涨停把分歧打成一致，换手要够",
        "proxy": "今日涨停 + 昨日涨跌幅≤0（反包）+ 换手 5%~20% + 成交额≥3 亿 + 全市场涨停≥25 家",
        "lost": "没有封单/首封时间/盘口，也分不清「合力」还是「对倒」",
    },
    {
        "key": "zhao", "name": "赵老哥", "family": "emotion", "group": "A股", "weight": 0.06,
        "principle": "只做最强的：连板接力，龙头不服就继续打",
        "proxy": "今日涨停 + 昨日也涨停（2 板+）+ 成交额≥3 亿 + 流通市值 30~300 亿",
        "lost": "没有板数与封单（需要 limit_list_d），只能用「连续两天涨停」当连板代理；"
                "本项目实测「打板」族为负（-86%），故权重最低",
    },
    {
        "key": "livermore", "name": "利弗莫尔", "family": "trend", "group": "海外", "weight": 0.12,
        "principle": "只在关键点突破时买，顺着最小阻力线，不做逆势",
        "proxy": "收盘创 20 日新高 + 放量（量比≥1.3）+ 站上 MA20",
        "lost": "不看试探-加码的仓位管理，也不看大盘最小阻力线；原始语境是美股",
    },
    {
        "key": "oneil", "name": "欧奈尔", "family": "trend", "group": "海外", "weight": 0.12,
        "principle": "CAN SLIM：买相对强度最强的成长股，突破要放量",
        "proxy": "20 日动量全市场分位前 15% + 站上 MA20 + 放量（量比≥1.2）",
        "lost": "没有 EPS/营收增速（C/A）、没有机构持仓（I），只有价格强度",
    },
    {
        "key": "buffett", "name": "巴菲特", "family": "value", "group": "海外", "weight": 0.11,
        "principle": "好公司 + 安全边际，长期持有，不赚市场的快钱",
        "proxy": "低波动（≤3.5%）+ 20 日回撤浅（≥-8%）+ 站上 MA20 + 流通≥100 亿；"
                 "有 PIT 财报时用 ROE 前 30% + 负债≤50% + 现金流>0 替代一半权重",
        "lost": "没有 ROE/负债/现金流（无 PIT 财报）⇒ 用价格质量代理，弱得多",
    },
    {
        "key": "lynch", "name": "彼得·林奇", "family": "value", "group": "海外", "weight": 0.07,
        "principle": "PEG<1 的成长股，买自己看得懂、热度别太高的",
        "proxy": "20 日动量 5%~30% + 换手 2%~15% + 波动可控 + 站上 MA20；"
                 "有 PIT 财报时用真 PEG = PE(TTM)/净利同比 ≤ 1.5",
        "lost": "没有 PIT 财报 ⇒ 用动量/换手/波动代理 PEG，不是真的 PEG",
    },
)

WEIGHT_SUM = sum(m["weight"] for m in MASTERS)

#: 三个风格族。价值（买便宜/买好公司）与趋势/情绪（买强势）方向相反 ——
#: 混在一张卡里会互相抵消，所以拆成三张独立评分卡：各自出票、各自回测、各自进组合。
FAMILIES = {
    "value": {"label": "大佬·价值", "desc": "段永平/巴菲特/林奇：PIT 质量 + 温和趋势",
              "members": ("duan", "buffett", "lynch")},
    "trend": {"label": "大佬·趋势", "desc": "利弗莫尔/欧奈尔/张磊：关键点突破 + 相对强度 + 赛道",
              "members": ("livermore", "oneil", "zhang")},
    "emotion": {"label": "大佬·情绪", "desc": "冯柳/陈小群/赵老哥：逆向修复 + 反包 + 连板",
                "members": ("fengliu", "chen", "zhao")},
}


def family_score(detail, family):
    """从 score_masters 的 detail 里算某一族的分数（不同族方向相反，不能混算）。

    返回 None（该族今天没有票成立）或 {"score","hits","masters","reason"}。
    """
    info = FAMILIES.get(family)
    if not info or not detail:
        return None
    pool = [m for m in MASTERS if m["key"] in info["members"]]
    fired = [(m, detail.get(m["key"], 0.0)) for m in pool if detail.get(m["key"], 0.0) > 0]
    if not fired:
        return None
    base = sum(m["weight"] * s for m, s in fired) / sum(m["weight"] for m, _ in fired)
    conf = 1.0 if len(fired) >= 2 else 0.8
    return {"score": round(_clip(base * conf), 1), "hits": len(fired),
            "masters": [m["name"] for m, _ in fired],
            "reason": " / ".join(m["name"] + " " + format(s, ".0f") for m, s in fired)
                      + "（" + str(len(fired)) + " 位共识）"}


def _num(v, default=0.0):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if f == f else default          # 过滤 NaN


def _pct_change_vol(closes):
    """收益率日波动（总体标准差），数据不足返回 None。"""
    rs = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes)) if closes[i - 1]]
    if len(rs) < 10:
        return None
    mu = sum(rs) / len(rs)
    return math.sqrt(sum((r - mu) ** 2 for r in rs) / len(rs))


def _max_drawdown(closes):
    peak, mdd = -1e18, 0.0
    for c in closes:
        peak = max(peak, c)
        if peak > 0:
            mdd = min(mdd, c / peak - 1)
    return mdd


def _clip(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, v))


def percentile_map(values):
    """{code: 值} -> {code: 分位 0~1}；用于横截面动量排名。"""
    items = [(v, c) for c, v in values.items() if v is not None]
    if not items:
        return {}
    items.sort()
    n = len(items)
    return {c: (i / (n - 1) if n > 1 else 1.0) for i, (_, c) in enumerate(items)}


def industry_momentum(moms, industry_of):
    """{code: mom20} + {code: industry} -> {industry: 该行业中位动量}。"""
    buckets = {}
    for code, m in moms.items():
        ind = industry_of.get(code) or ""
        if not ind or m is None:
            continue
        buckets.setdefault(ind, []).append(m)
    return {k: statistics.median(v) for k, v in buckets.items() if v}


def _score_fengliu(pct, vr, dist, mom20):
    if mom20 > -0.08 or pct < -1.5 or vr > 0.95 or not (-18 <= dist <= -2):
        return 0.0
    return _clip(40 * min((-mom20 * 100 - 8) / 12, 1.0)
                 + 30 * (1 - min(vr / 0.95, 1.0))
                 + 30 * (1 - min(abs(dist + 8) / 10, 1.0)))


def _score_duan(close, ma20, mom20, turnover, vol, circ_yi, fund=None):
    if circ_yi < 300 or turnover > 5 or vol is None or vol > 0.025:
        return 0.0
    m = mom20 * 100
    if not (0 <= m <= 15) or close < ma20 * 0.98:
        return 0.0
    base = (30 * min(circ_yi / 1000, 1.0)
            + 25 * (1 - min(vol / 0.025, 1.0))
            + 25 * (1 - min(turnover / 5, 1.0))
            + 20 * max(0.0, 1 - abs(m - 7) / 8))
    # ★ 有 PIT 财报时加质量闸门（ROE 全市场前 40% + 负债≤60% + 每股经营现金流>0 + 净利率>0）
    if fund and fund.get("roe_pct") is not None:
        if (fund["roe_pct"] < 0.60 or (fund.get("debt") or 999) > 60
                or (fund.get("ocfps") or 0) <= 0 or (fund.get("np_margin") or 0) <= 0):
            return 0.0
        base = 0.6 * base + 0.4 * (100 * fund["roe_pct"])
    return _clip(base)


def _score_zhang(close, ma20, mom20_pct, ind_mom):
    if ind_mom is None or ind_mom <= 0 or mom20_pct is None or mom20_pct < 0.60:
        return 0.0
    if close <= ma20:
        return 0.0
    return _clip(45 * mom20_pct + 35 * min(ind_mom / 0.10, 1.0) + 20)


def _score_chen(pct, prev_pct, turnover, amount_yi, circ_yi, market):
    if pct < 9.8 or prev_pct > 0:
        return 0.0
    if not (5 <= turnover <= 20 and amount_yi >= 3 and 30 <= circ_yi <= 300):
        return 0.0
    lim = (market or {}).get("limit_up")
    if lim is not None and lim < 25:          # 情绪冰点不打反包
        return 0.0
    return _clip(40 * min(amount_yi / 10, 1.0)
                 + 30 * (1 - min(abs(turnover - 12) / 8, 1.0))
                 + 30 * min((lim or 60) / 80, 1.0))


def _score_zhao(pct, prev_pct, amount_yi, circ_yi):
    if pct < 9.8 or prev_pct < 9.8:
        return 0.0
    if amount_yi < 3 or not (30 <= circ_yi <= 300):
        return 0.0
    return _clip(60 * min(amount_yi / 10, 1.0)
                 + 40 * (1 - min(abs(circ_yi - 150) / 150, 1.0)))


def _score_livermore(close, ma20, high20, vr, pct):
    if close <= ma20 or close < high20 * 0.998 or vr < 1.3 or pct >= 9.8:
        return 0.0
    return _clip(60 + 40 * min(vr / 3.0, 1.0))


def _score_oneil(close, ma20, vr, mom20_pct):
    if mom20_pct is None or mom20_pct < 0.85 or close <= ma20 or vr < 1.2:
        return 0.0
    dist = (close / ma20 - 1) * 100 if ma20 else 0.0
    return _clip(50 * mom20_pct + 30 * min(vr / 2.5, 1.0)
                 + 20 * max(0.0, 1 - abs(dist) / 12))


def _score_buffett(close, ma20, vol, mdd20, circ_yi, fund=None):
    if vol is None or close <= ma20 or circ_yi < 100:
        return 0.0
    if vol > 0.035 or mdd20 < -0.08:
        return 0.0
    base = (40 * (1 - min(vol / 0.035, 1.0))
            + 30 * (1 - min(abs(mdd20) / 0.08, 1.0))
            + 30 * min(circ_yi / 300, 1.0))
    # ★ 有 PIT 财报时用「质量」替代一半权重：ROE 前 30% + 负债≤50% + 经营现金流>0
    if fund and fund.get("roe_pct") is not None:
        if (fund["roe_pct"] < 0.70 or (fund.get("debt") or 999) > 50
                or (fund.get("ocfps") or 0) <= 0):
            return 0.0
        base = 0.5 * base + 0.5 * (100 * fund["roe_pct"])
    return _clip(base)


def _score_lynch(close, ma20, mom20, turnover, vol, fund=None):
    if vol is None or close < ma20 * 0.99:
        return 0.0
    m = mom20 * 100
    if not (5 <= m <= 30 and 2 <= turnover <= 15):
        return 0.0
    base = (40 * min((m - 5) / 25, 1.0)
            + 30 * (1 - min(vol / 0.05, 1.0))
            + 30 * (1 - min(abs(turnover - 7) / 8, 1.0)))
    # ★ 有 PIT 财报时用真 PEG：PE(TTM) / 净利同比增速；growth<=0 或 pe 缺失则不成立
    if fund and fund.get("pe") is not None and fund.get("growth") is not None:
        g, pe = fund["growth"], fund["pe"]
        if g <= 0 or pe <= 0:
            return 0.0
        peg = pe / g
        if peg > 1.5:
            return 0.0
        base = 0.6 * base + 0.4 * max(0.0, 1 - peg / 1.5) * 100
    return _clip(base)


def score_masters(q, closes, amts, mom20_pct=None, industry_mom=None, market_ctx=None,
                  fund=None):
    """对单只票打分（九位大佬评分卡）。

    参数
    ----
    q            当日行情（close / pct_chg / amount 千元 / turnover_rate / circ_mv 万元）
    closes       最近 <=21 个交易日收盘价（含当日）
    amts         同长度的成交额（千元）
    mom20_pct    当日全市场 20 日动量分位（0~1）
    industry_mom 所属行业的当日中位 20 日动量（小数，0.05 = +5%）
    market_ctx   全市场情绪 {"limit_up": 涨停家数, "up_ratio": 上涨家数占比}
    fund         PIT 财务（{"roe_pct","debt","ocfps","np_margin","pe","growth"}）；
                 缺失时段永平/巴菲特/林奇自动退回纯价格代理（不会报错）

    返回 None 或 {"score", "hits", "masters", "detail", "reason"}。
    """
    if not closes or len(closes) < 21:
        return None
    close = closes[-1]
    if close <= 0:
        return None
    ma20 = sum(closes[-20:]) / 20.0
    if ma20 <= 0:
        return None
    high20 = max(closes[-20:])
    prev5 = sum(amts[-6:-1]) / 5.0 if len(amts) >= 6 else 0.0
    vr = (amts[-1] / prev5) if prev5 > 0 else 0.0
    mom20 = close / closes[-21] - 1 if closes[-21] else 0.0
    dist = (close / ma20 - 1) * 100
    vol = _pct_change_vol(closes)
    mdd20 = _max_drawdown(closes[-20:])
    pct = _num(q.get("pct_chg"))
    amount_yi = _num(q.get("amount")) / 1e5
    turnover = _num(q.get("turnover_rate"))
    circ_yi = _num(q.get("circ_mv")) / 1e4
    prev = closes[-2] / closes[-3] - 1 if len(closes) >= 3 and closes[-3] else 0.0
    prev_pct = prev * 100

    detail = {
        "fengliu": _score_fengliu(pct, vr, dist, mom20),
        "duan": _score_duan(close, ma20, mom20, turnover, vol, circ_yi, fund),
        "zhang": _score_zhang(close, ma20, mom20_pct, industry_mom),
        "chen": _score_chen(pct, prev_pct, turnover, amount_yi, circ_yi, market_ctx),
        "zhao": _score_zhao(pct, prev_pct, amount_yi, circ_yi),
        "livermore": _score_livermore(close, ma20, high20, vr, pct),
        "oneil": _score_oneil(close, ma20, vr, mom20_pct),
        "buffett": _score_buffett(close, ma20, vol, mdd20, circ_yi, fund),
        "lynch": _score_lynch(close, ma20, mom20, turnover, vol, fund),
    }
    fired = [(m, detail[m["key"]]) for m in MASTERS if detail[m["key"]] > 0]
    if not fired:
        return None
    base = sum(m["weight"] * s for m, s in fired) / sum(m["weight"] for m, _ in fired)
    conf = 1.0 if len(fired) >= 2 else 0.8
    score = round(_clip(base * conf), 1)
    names = [m["name"] for m, _ in fired]
    reason = " / ".join(m["name"] + " " + format(detail[m["key"]], ".0f") for m, _ in fired)
    return {"score": score, "hits": len(fired), "masters": names,
            "detail": {k: round(v, 1) for k, v in detail.items()},
            "reason": reason + "（" + str(len(fired)) + " 位共识）"}