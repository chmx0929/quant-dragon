#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the eight QuantBox 选股方案 on the latest completed trading day.

Schemes: 只输出「本地系统」（2026-11-27 用户要求，其余对照方案用 ONLY_LOCAL=False 恢复）。
Every pick carries a numeric score and a rank_reason; sorting is by that score.
Local marketx is extended with Tushare daily+daily_basic for the newest day.
"""
from __future__ import annotations

import glob
import json
import os
import pickle
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.screen.masters import (FAMILIES, MASTERS, family_score,  # noqa: E402
                                  industry_momentum, percentile_map, score_masters)
from quant.screen.pit_fund import PitFund  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "data" / "plugin" / "quantbox_schemes.json"
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")

#: 交易日历查询上界。原来写死 "20261231"：2027 年起「下一交易日」查不到 ⇒ target 静默为空。
CAL_END = (datetime.now() + timedelta(days=400)).strftime("%Y%m%d")


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _main(code: str) -> bool:
    return code.split(".")[0].startswith(MAIN)


def _is_st(name: str) -> bool:
    return "ST" in (name or "").upper()


def _next_trade_date(after: str) -> str:
    try:
        import tushare as ts
        from config.settings import tushare_token
        pro = ts.pro_api(tushare_token())
        cal = pro.trade_cal(exchange="SSE", is_open="1", start_date=after, end_date=CAL_END)
        ds = sorted(str(d) for d in cal["cal_date"].tolist() if str(d) > after)
        return ds[0] if ds else ""
    except Exception:  # noqa: BLE001
        return ""


def _tushare():
    import tushare as ts
    from config.settings import tushare_token
    return ts.pro_api(tushare_token())


def _latest_trade_date(pro) -> str:
    try:
        cal = pro.trade_cal(exchange="SSE", is_open="1", start_date="20260101",
                            end_date=datetime.now().strftime("%Y%m%d"))
        return str(cal["cal_date"].max())
    except Exception:  # noqa: BLE001
        return datetime.now().strftime("%Y%m%d")


def load_market():
    p = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(p.read_bytes())
    days = sorted(mkt)
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    warning = ""
    try:
        pro = _tushare()
        latest = _latest_trade_date(pro)
        if latest > days[-1]:
            daily = pro.daily(trade_date=latest)
            basic = pro.daily_basic(trade_date=latest, fields="ts_code,turnover_rate,circ_mv")
            bmap = {str(r["ts_code"]): r for _, r in basic.iterrows()} if basic is not None else {}
            rows = {}
            for _, r in daily.iterrows():
                code = str(r["ts_code"])
                b = bmap.get(code, {})
                rows[code] = {
                    "open": _num(r.get("open")), "high": _num(r.get("high")),
                    "low": _num(r.get("low")), "close": _num(r.get("close")),
                    "pre_close": _num(r.get("pre_close")), "pct_chg": _num(r.get("pct_chg")),
                    "amount": _num(r.get("amount")),
                    "turnover_rate": _num(b.get("turnover_rate")),
                    "circ_mv": _num(b.get("circ_mv")),
                }
            if len(rows) > 1000:
                mkt[latest] = rows
                days.append(latest)
            else:
                warning = f"Tushare {latest} 返回 {len(rows)} 行，未覆盖；使用本地 {days[-1]}"
    except Exception as e:  # noqa: BLE001
        warning = f"Tushare 最新日扩展失败（{type(e).__name__}: {e}）；使用本地 {days[-1]}"
    return days, mkt, meta, warning


def _hist(mkt, days, code):
    closes, amts = [], []
    for d in days[-21:]:
        q = mkt[d].get(code)
        if q is None:
            continue
        closes.append(_num(q.get("close")))
        amts.append(_num(q.get("amount")))
    return closes, amts


def scheme_low(days, mkt, meta, warning):
    day = days[-1]
    picks = []
    for code, q in mkt[day].items():
        if not _main(code):
            continue
        name = str((meta.get(code) or {}).get("name") or "")
        if _is_st(name):
            continue
        pct = _num(q.get("pct_chg"))
        amount = _num(q.get("amount")) / 1e5
        turnover = _num(q.get("turnover_rate"))
        circ = _num(q.get("circ_mv")) / 1e4
        closes, amts = _hist(mkt, days, code)
        if len(closes) < 21 or len(amts) < 6:
            continue
        if pct >= 9.8 or not (-1 <= pct <= 7):
            continue
        if not (amount >= 2 and 2 <= turnover <= 15 and circ >= 30):
            continue
        ma20 = sum(closes[-20:]) / 20
        dist = (closes[-1] / ma20 - 1) * 100 if ma20 else 0
        if dist < -3:
            continue
        prev5 = sum(amts[-6:-1]) / 5
        vr = amts[-1] / prev5 if prev5 > 0 else 0
        if vr < 1.2:
            continue
        mom20 = (closes[-1] / closes[-21] - 1) * 100 if closes[-21] else 0
        if mom20 > 20:
            continue
        score = (40 * min(vr / 3, 1) + 25 * max(0, 1 - abs(dist) / 5)
                 + 20 * min(amount / 20, 1) + 15 * max(0, 1 - abs(pct - 3) / 6))
        picks.append({
            "code": code, "name": name, "theme": str((meta.get(code) or {}).get("industry") or ""),
            "close": round(closes[-1], 3), "pct": round(pct, 2),
            "amount_yi": round(amount, 2), "turnover": round(turnover, 2),
            "vol_ratio": round(vr, 2), "dist_ma20": round(dist, 2), "mom20": round(mom20, 2),
            "score": round(score, 1),
            "rank_reason": f"量比{vr:.2f}× / 距MA20 {dist:+.1f}% / 成交{amount:.1f}亿",
        })
    picks.sort(key=lambda r: -r["score"])
    return {"date": day, "picks": picks[:10], "candidates": len(picks),
            "sort_rule": "评分=量比40% + 贴近MA20 25% + 成交额20% + 涨幅适中度15%",
            "warnings": [w for w in (warning, "低吸=EOD 8条，不含题材/LLM/闸门/Ridge。") if w]}


def scheme_chase(days, mkt, meta, warning):
    day = days[-1]
    rows = []
    ret5_all = []
    for code, q in mkt[day].items():
        if not _main(code):
            continue
        closes, _ = _hist(mkt, days, code)
        if len(closes) >= 6 and closes[-6]:
            ret5_all.append(closes[-1] / closes[-6] - 1)
    med5 = sorted(ret5_all)[len(ret5_all) // 2] if ret5_all else 0.0
    for code, q in mkt[day].items():
        if not _main(code):
            continue
        name = str((meta.get(code) or {}).get("name") or "")
        if _is_st(name):
            continue
        pct = _num(q.get("pct_chg")); amount = _num(q.get("amount")) / 1e5
        turnover = _num(q.get("turnover_rate")); circ = _num(q.get("circ_mv")) / 1e4
        closes, amts = _hist(mkt, days, code)
        if len(closes) < 21 or len(amts) < 6:
            continue
        ma5 = sum(closes[-5:]) / 5
        ma20 = sum(closes[-20:]) / 20
        prev5 = sum(amts[-6:-1]) / 5
        vr = amts[-1] / prev5 if prev5 > 0 else 0
        mom20 = (closes[-1] / closes[-21] - 1) * 100 if closes[-21] else 0
        if not (3 <= pct <= 8.5 and amount >= 3 and 3 <= turnover <= 20 and circ >= 30):
            continue
        if vr < 1.5 or closes[-1] < ma5 or closes[-1] < ma20 or not (0 <= mom20 <= 30):
            continue
        ret5 = closes[-1] / closes[-6] - 1 if closes[-6] else 0
        rel5 = (ret5 - med5) * 100
        if rel5 < 0:
            continue
        breakout = closes[-1] >= max(closes[-21:-1]) * 0.995 if len(closes) >= 21 else False
        score = (30 * min(pct / 8.5, 1) + 20 * min(vr / 3, 1)
                 + 15 * min(mom20 / 30, 1) + 15 * min(rel5 / 10, 1)
                 + 10 * min(amount / 20, 1) + 10 * (1 if breakout else 0))
        rows.append({
            "code": code, "name": name, "theme": str((meta.get(code) or {}).get("industry") or ""),
            "close": round(closes[-1], 3), "pct": round(pct, 2),
            "amount_yi": round(amount, 2), "turnover": round(turnover, 2),
            "vol_ratio": round(vr, 2), "ma5": round(ma5, 3), "ma20": round(ma20, 3),
            "mom20": round(mom20, 2), "ret5": round(ret5 * 100, 2), "rel5": round(rel5, 2),
            "breakout": bool(breakout), "score": round(score, 1),
            "rank_reason": f"涨{pct:.1f}% / 量比{vr:.1f}× / 5日相对{rel5:+.1f}% / 突破{'是' if breakout else '否'}",
        })
    rows.sort(key=lambda r: -r["score"])
    return {"date": day, "picks": rows[:10], "candidates": len(rows),
            "sort_rule": "评分=涨幅30% + 放量20% + 动量15% + 5日相对强度15% + 成交10% + 突破10%",
            "warnings": [w for w in (warning, "追涨=EOD 突破条件，不是实时买入信号。") if w]}


def scheme_limit(days, meta, warning):
    day = days[-1]
    picks = []
    warnings = [w for w in (warning,) if w]
    try:
        pro = _tushare()
        df = pro.limit_list_d(trade_date=day, limit_type="U")
        for _, r in df.iterrows():
            code = str(r.get("ts_code") or ""); name = str(r.get("name") or "")
            if not _main(code) or _is_st(name):
                continue
            times = int(_num(r.get("limit_times"))); opened = int(_num(r.get("open_times")))
            if times < 1 or times > 3 or opened > 1:
                continue
            seal = _num(r.get("fd_amount")) / 1e8
            first = str(r.get("first_time") or "")
            score = (min(times, 3) * 25 + (20 if opened == 0 else 5)
                     + min(seal / 2, 1) * 20 + (15 if first and first <= "100000" else 5)
                     + min(_num(r.get("amount")) / 1e8 / 10, 1) * 10) / 1.4
            picks.append({
                "code": code, "name": name, "industry": str(r.get("industry") or ""),
                "theme": str(r.get("industry") or ""),
                "close": round(_num(r.get("close")), 3), "pct": round(_num(r.get("pct_chg")), 2),
                "limit_times": times, "open_times": opened, "first_time": first,
                "fd_amount_yi": round(seal, 2), "amount_yi": round(_num(r.get("amount")) / 1e8, 2),
                "score": round(score, 1),
                "rank_reason": f"{times}板 / 开板{opened}次 / 封单{seal:.2f}亿 / 首封{first or '—'}",
            })
        picks.sort(key=lambda r: -r["score"])
        warnings.append("打板=EOD 涨停池；封板质量、排队与次日竞价需盘中确认。")
    except Exception as e:  # noqa: BLE001
        warnings.append(f"Tushare limit_list_d 不可用（{type(e).__name__}），打板方案为空。")
    return {"date": day, "picks": picks[:15], "candidates": len(picks),
            "sort_rule": "评分=板数25 + 未开板20 + 封单20 + 首封时间15 + 成交额10",
            "warnings": warnings}


def scheme_news(days, mkt, meta, warning):
    files = sorted((ROOT / "data" / "news").glob("news_*.jsonl"))
    if not files:
        return {"date": "", "picks": [], "candidates": 0, "sort_rule": "",
                "warnings": ["没有本地 news_*.jsonl。"]}
    latest = files[-1]
    seen = set()
    text_items = []
    for line in latest.read_text(encoding="utf-8", errors="ignore").splitlines()[:2000]:
        try:
            d = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        key = str(d.get("dedup_key") or d.get("title") or "")
        if key in seen:
            continue
        seen.add(key)
        src = str(d.get("source") or "")
        weight = 1.5 if any(x in src for x in ("新华", "证券时报", "财联社", "中国证券报")) else 1.0
        text_items.append((str(d.get("title") or "") + " " + str(d.get("content") or ""),
                           _num(d.get("sentiment_score")), weight))
    idx = pickle.loads((CACHE / "ths_index_meta.pkl").read_bytes())
    members = pickle.loads((CACHE / "ths_full_893.pkl").read_bytes())
    # 只保留 THS 概念型（type=N, A股）名称，排除地区/行业/宽基导致的假命中。
    try:
        pro = _tushare()
        df = pro.ths_index()
        concept_names = set(df[(df["exchange"] == "A") & (df["type"] == "N")]["name"].astype(str))
    except Exception:  # noqa: BLE001
        concept_names = set(idx)
    skip = ("指数", "样本", "成份", "重仓", "融资", "ETF", "基金", "A股)", "Ⅲ", "Ⅳ")
    regions = set("黑龙江 吉林 辽宁 北京 上海 天津 重庆 广东 江苏 浙江 山东 河南 河北 湖南 湖北 安徽 福建 江西 山西 陕西 甘肃 青海 宁夏 新疆 西藏 四川 云南 贵州 广西 海南 内蒙古 香港 澳门 台湾".split())
    themes = [n for n in idx if n in concept_names and 3 <= len(n) <= 12 and n not in regions and not any(s in n for s in skip)]
    scores = {}
    for text, senti, weight in text_items:
        for name in themes:
            if name in text:
                s = scores.setdefault(name, {"count": 0.0, "sentiment": 0.0})
                s["count"] += weight; s["sentiment"] += senti * weight
    ranked = sorted(((n, s) for n, s in scores.items() if n in members),
                    key=lambda kv: (-kv[1]["count"], kv[0]))[:10]
    day = days[-1]
    picks = []
    for name, s in ranked:
        theme_score = min(s["count"] / 5, 1) * 40 + max(0, min(s["sentiment"] / max(s["count"], 1), 1)) * 20
        cand = []
        for code in members.get(name) or set():
            q = mkt[day].get(code)
            if q is None:
                continue
            pct = _num(q.get("pct_chg")); amount = _num(q.get("amount")) / 1e5
            score = theme_score + min(max(pct, 0) / 10, 1) * 25 + min(amount / 20, 1) * 15
            cand.append({"code": code, "name": str((meta.get(code) or {}).get("name") or ""),
                         "pct": round(pct, 2), "amount_yi": round(amount, 2),
                         "theme": name, "news_count": s["count"],
                         "sentiment": round(s["sentiment"] / max(s["count"], 1), 2),
                         "score": round(score, 1),
                         "rank_reason": f"{s['count']}条新闻 / 情绪{s['sentiment']/max(s['count'],1):+.1f} / 涨{pct:.1f}%"})
        cand.sort(key=lambda x: -x["score"])
        picks.extend(cand[:2])
    picks.sort(key=lambda x: -x["score"])
    return {"date": latest.stem.replace("news_", ""), "picks": picks[:15], "candidates": len(ranked),
            "sort_rule": "评分=新闻命中40 + 情绪20 + 题材内涨幅25 + 成交额15",
            "warnings": [w for w in (warning, "舆情=本地关键词命中 THS 题材，不是 LLM 实时研判。") if w]}


def schemes_masters(days, mkt, meta, warning):
    """九位大佬按风格拆成三张独立评分卡：价值 / 趋势 / 情绪。

    ★ 为什么拆：价值族（买便宜、买好公司）与趋势族、情绪族（买强势、买涨停）方向相反，
      混在一张卡里会互相抵消（实测综合版 −19.0%，但那是两个方向平均出来的结果）。
      拆开后各自出票、各自回测、各自进组合，才能看出哪一族真的有 alpha。
    """
    day = days[-1]
    win = days[-21:]
    closes_by, amts_by = {}, {}
    for code in list(mkt[day].keys()):
        if not _main(code):
            continue
        name = str((meta.get(code) or {}).get("name") or "")
        if _is_st(name):
            continue
        cl, am = [], []
        for d in win:
            qq = mkt[d].get(code)
            if qq is None:
                continue
            cl.append(_num(qq.get("close")))
            am.append(_num(qq.get("amount")))
        if len(cl) >= 21:
            closes_by[code], amts_by[code] = cl, am
    moms = {c: (cl[-1] / cl[-21] - 1) for c, cl in closes_by.items() if cl[-21]}
    pm = percentile_map(moms)
    ind_of = {c: str((meta.get(c) or {}).get("industry") or "") for c in closes_by}
    ind_mom = industry_momentum(moms, ind_of)
    _rows = list(mkt[day].values())
    _n = len(_rows) or 1
    mctx = {"limit_up": sum(1 for x in _rows if _num(x.get("pct_chg")) >= 9.8),
            "up_ratio": round(sum(1 for x in _rows if _num(x.get("pct_chg")) > 0) / _n, 3)}
    try:
        _pit = PitFund()
        fund_snap = _pit.snapshot_with_pct(day)
    except Exception as _e:  # noqa: BLE001
        fund_snap = {}
        warning = (warning + "；" if warning else "") + f"PIT 财报不可用（{type(_e).__name__}），价值三规则退回价格代理"
    hit_stat = {m["key"]: 0 for m in MASTERS}
    buckets = {fam: [] for fam in FAMILIES}
    for code, cl in closes_by.items():
        q = mkt[day].get(code)
        r = score_masters(q, cl, amts_by[code], mom20_pct=pm.get(code),
                          industry_mom=ind_mom.get(ind_of.get(code)),
                          market_ctx=mctx, fund=fund_snap.get(code))
        if not r:
            continue
        for k, v in r["detail"].items():
            if v > 0:
                hit_stat[k] += 1
        am = amts_by[code]
        prev5 = sum(am[-6:-1]) / 5 if len(am) >= 6 else 0
        vr = am[-1] / prev5 if prev5 > 0 else 0
        mom20 = (cl[-1] / cl[-21] - 1) * 100 if cl[-21] else 0
        f = fund_snap.get(code) or {}
        base_row = {
            "code": code, "name": str((meta.get(code) or {}).get("name") or ""),
            "industry": str((meta.get(code) or {}).get("industry") or ""),
            "theme": str((meta.get(code) or {}).get("industry") or ""),   # 组合页按 theme 去重
            "roe_rank": (round(f["roe_pct"] * 100, 1) if f.get("roe_pct") is not None else None),
            "pe": (round(f["pe"], 1) if f.get("pe") else None),
            "debt": (round(f["debt"], 1) if f.get("debt") is not None else None),
            "close": round(cl[-1], 3), "pct": round(_num(q.get("pct_chg")), 2),
            "amount_yi": round(_num(q.get("amount")) / 1e5, 2),
            "turnover": round(_num(q.get("turnover_rate")), 2),
            "vol_ratio": round(vr, 2), "mom20": round(mom20, 2),
        }
        for fam in FAMILIES:
            fr = family_score(r["detail"], fam)
            if not fr:
                continue
            buckets[fam].append({**base_row, "masters": "、".join(fr["masters"]),
                                 "hit_masters": fr["hits"], "score": fr["score"],
                                 "rank_reason": fr["reason"]})
    out = {}
    for fam, info in FAMILIES.items():
        members = [m for m in MASTERS if m["key"] in info["members"]]
        weight_txt = "/".join(f"{m['name']}{m['weight'] * 100:.0f}" for m in members)
        rows = sorted(buckets[fam], key=lambda x: -x["score"])[:15]
        common_warn = [w for w in (
            warning,
            "同族内加权；只命中 1 位时打 0.8 折。权重是人工先验，未做参数寻优。",
            "族内代理只覆盖价格/量能/PIT 财报，不含调研与仓位管理。",
        ) if w]
        entry = {
            "label": info["label"], "desc": info["desc"], "date": day,
            "picks": rows, "candidates": len(buckets[fam]),
            "sort_rule": f"{len(members)} 位同族共识（{weight_txt}）；日线代理 + PIT 财报质量",
            "rules": [{"key": m["key"], "name": m["name"], "group": m["group"],
                       "weight": m["weight"], "principle": m["principle"],
                       "proxy": m["proxy"], "lost": m["lost"]} for m in members],
            "hit_stats": {k: v for k, v in hit_stat.items() if k in info["members"]},
            "market_ctx": mctx,
            "warnings": common_warn,
        }
        out["masters_" + fam] = entry
    return out


def scheme_local(meta):
    files = [p for p in glob.glob(str(ROOT / "data" / "live" / "pick_2026*.json"))
             if "intent" not in os.path.basename(p)]
    files.sort(key=os.path.getmtime, reverse=True)
    latest_path = files[0] if files else ""
    picks = []
    skip = ""
    funnel = None
    latest_date = ""
    if latest_path:
        try:
            d = json.load(open(latest_path, encoding="utf-8"))
            r = d.get("result") or {}
            orders = ((d.get("action") or {}).get("orders") or {})
            latest_date = d.get("as_of") or r.get("date") or ""
            skip = str(r.get("skip_reason") or orders.get("skip_reason") or "")
            funnel = r.get("funnel")
            # ★ 2026-11-15：优先用 action.orders.rows —— 那才是「今日推荐/可执行清单」
            #   （每日 DAILY_TOP_N 只，带 excess_score）。原实现读 result.buy_recommendations
            #   （候选全集：未按题材去重、且没有 excess_score ⇒ 卡片分数恒为 0）。
            rows = orders.get("rows") or []
            if rows:
                for x in rows:
                    code = x.get("ts_code") or x.get("code") or ""
                    picks.append({"code": code,
                                  "name": x.get("name") or str((meta.get(code) or {}).get("name") or ""),
                                  "theme": x.get("theme") or "",
                                  "stage": x.get("theme_stage") or x.get("stage_cn") or "",
                                  "score": round(_num(x.get("excess_score")) * 100, 1),
                                  "rank_reason": "engine.pick 生产排序（今日推荐）"})
            else:
                recs = list(r.get("buy_recommendations") or [])
                # 没有 action.orders 时，卡片也按生产模型排序，避免展示原始候选顺序。
                try:
                    from quant.excess_ridge import sort_rows as _ridge_sort
                    env = dict((d.get("action") or {}).get("env") or {})
                    if env.get("pct_chg") is None:
                        env["pct_chg"] = _num((d.get("regime") or {}).get("pct_chg"))
                    if env.get("regime") is None:
                        env["regime"] = str((d.get("regime") or {}).get("regime") or "")
                    ranked = _ridge_sort(recs, d, env)
                    if ranked is not None:
                        recs = ranked
                except Exception as _e:  # noqa: BLE001
                    skip = f"模型排序失败：{type(_e).__name__}"
                for x in recs:
                    code = x.get("ts_code") or x.get("code") or ""
                    score = _num(x.get("excess_score")) * 100
                    picks.append({"code": code,
                                  "name": x.get("name") or str((meta.get(code) or {}).get("name") or ""),
                                  "theme": x.get("theme") or "", "stage": x.get("stage") or "",
                                  "score": round(score, 1) if score else 0,
                                  "rank_reason": "engine.pick 候选（非执行清单）"})
        except Exception as e:  # noqa: BLE001
            skip = f"{type(e).__name__}: {e}"
    if picks and max(float(x.get("score") or 0) for x in picks) <= 0:
        picks = []
        skip = (skip + "；" if skip else "") + "模型预测 T+3 超额≤0，今日不推"
    warnings = ["本地系统=最新一份 engine.pick 产物；不是实时信号。"]
    if not picks:
        warnings.append("最新产物 0 推荐" + (f"：{skip}" if skip else ""))
        for old_path in files[1:12]:
            try:
                old = json.load(open(old_path, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            oldr = old.get("result") or {}
            if oldr.get("buy_recommendations"):
                warnings.append(f"最近有推荐：{old.get('as_of') or oldr.get('date')}（{len(oldr['buy_recommendations'])} 只，仅供参考，不是最新）")
                break
    return {"date": latest_date, "picks": picks[:1], "candidates": len(picks),
            "funnel": funnel, "skip_reason": skip,
            "sort_rule": "生产链路排序（Ridge/题材闸门/资金流）",
            "warnings": warnings}


#: ★ 2026-11-27 用户要求：量化看盘里**只保留本地选股系统**，
#: 低吸/追涨/打板/舆情/大佬 五类对照方案不再输出（函数保留，改 False 可恢复）。
ONLY_LOCAL = True


def main() -> int:
    days, mkt, meta, warning = load_market()
    schemes = {}
    if not ONLY_LOCAL:
        schemes.update({
            "low_absorb": {"label": "低吸", "desc": "8 条低吸 + 量价/均线评分",
                           **scheme_low(days, mkt, meta, warning)},
            "chase": {"label": "追涨", "desc": "涨幅 3~8.5% + 放量 + 站上 MA5/MA20",
                      **scheme_chase(days, mkt, meta, warning)},
            "limit_board": {"label": "打板", "desc": "涨停池 1~3 板、开板≤1 次",
                            **scheme_limit(days, meta, warning)},
            "news": {"label": "舆情", "desc": "本地新闻命中 THS 题材 + 情绪分",
                     **scheme_news(days, mkt, meta, warning)},
            **schemes_masters(days, mkt, meta, warning),
        })
    schemes["local_system"] = {"label": "本地系统", "desc": "最新 engine.pick 生产推荐",
                               **scheme_local(meta)}
    target = _next_trade_date(days[-1])
    for s in schemes.values():
        s["target_trade_date"] = target
    payload = {"generated_at": datetime.now().isoformat(timespec="seconds"),
               "market_date": days[-1], "target_trade_date": target, "schemes": schemes}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{OUT} ({OUT.stat().st_size/1e6:.2f} MB)")
    for k, v in schemes.items():
        print(k, v["date"], len(v["picks"]), v["candidates"], v.get("sort_rule"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
