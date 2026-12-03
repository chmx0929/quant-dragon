#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""个股全景分析：把原始表算成可读指标（口径全部显式标注）。

输入：`data/panorama/<code>.json`（由 panorama_fetch.py 产出）
输出：`data/panorama/analysis.json`

几个不能省的约束：
  · **基准日**取 `context.json` 的 `as_of`（盘前跑时它是上一交易日，≠ today），
    下面 `AS_OF = "20261021"` 只是「无 context 单独跑」时的回退默认值。
  · **`in_zone` 一律现算**（现价 vs 买区），不采信外部传入 —— 否则报告与选股表会打架。
  · 三表（income/cashflow/balancesheet）与 `fina_indicator` 的入库时点不同步：
    比率用最新期、绝对额退到最近齐全期，并显式标注 `period_gap`，禁止把中报数字挂三季报标题。
  · 盘中运行：`daily_basic` 可能是「官方值 × 价格比例」的推算结果，`valuation.estimated`
    与 `est_base_date` 会带上，供报告标注。
"""
import json
import os
import sys
import statistics as st
from datetime import datetime, timedelta

# ★ 迁移后：BASE = scripts/panorama/，运行数据改到 data/panorama
BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(BASE))
DIR = os.path.join(ROOT, "data", "panorama")
# ★ 项目根入 sys.path：官方参考买区要 import quant.screen.levels
_ROOT = ROOT
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
AS_OF = "20261021"      # 回退默认值；有 context.json 时以其中的 as_of 为准（见下方 _CTX）

_CTX_FILE = os.path.join(DIR, "context.json")


def _load_ctx():
    try:
        with open(_CTX_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


_CTX = _load_ctx()
if _CTX.get("as_of"):
    AS_OF = str(_CTX["as_of"])

# ⚠ 2026-10-27 修复：内置快照**只在完全没有 context.json 时**（独立手跑 demo）才启用。
#   原写法 `[...] or [内置 7 只]` 会在「本次选股 0 只」时静默回退到 2026-10-21 的旧名单，
#   使报告/结论出现 7 只与本次选股毫无关系的陈旧标的（且买区/阶段来自硬编码 PICK），
#   与「可下单 0 只」直接矛盾 —— 属致命假信息，必须 fail-closed 成空。
_NO_CTX = not _CTX
CODES = [p["ts_code"] for p in (_CTX.get("picks") or [])]
if _NO_CTX:
    CODES = ["600558.SH", "002841.SZ", "002596.SZ", "001283.SZ",
             "603703.SH", "002959.SZ", "603893.SH"]

# 选股结论：由 scripts/daily_panorama.py 写入 context.json；单独跑时回退到内置快照。
# ★ in_zone 不采信外部值，一律在 analyze() 里按「现价 vs 买区」现算（防止两边口径打架）。
PICK = {p["ts_code"]: {
    "theme": p.get("theme") or "", "stage": p.get("stage") or "",
    "buy_lo": p.get("buy_lo"), "buy_hi": p.get("buy_hi"),
    "stop": p.get("stop"), "take": p.get("take"),
    "path": p.get("path") or "", "in_zone": "",
    "order": p.get("order"), "weight": p.get("weight"),
} for p in (_CTX.get("picks") or [])}
if _NO_CTX and not PICK:
    PICK = {
        "600558.SH": {"theme": "水利", "stage": "发酵期", "buy_lo": 4.80, "buy_hi": 4.96,
                      "stop": 2.52, "take": 6.06, "path": "低吸(未涨停放量)", "in_zone": "高于上沿",
                      "order": None, "weight": None},
        "002841.SZ": {"theme": "家用电器/AI眼镜", "stage": "启动期", "buy_lo": 42.55, "buy_hi": 44.08,
                      "stop": 19.26, "take": 55.34, "path": "低吸(未涨停放量)", "in_zone": "高于上沿",
                      "order": None, "weight": None},
        "002596.SZ": {"theme": "水利", "stage": "发酵期", "buy_lo": 3.16, "buy_hi": 3.21,
                      "stop": 1.31, "take": 4.12, "path": "低吸(未涨停放量)", "in_zone": "高于上沿",
                      "order": 3.21, "weight": 1.70},
        "001283.SZ": {"theme": "AI眼镜", "stage": "发酵期", "buy_lo": 47.38, "buy_hi": 49.63,
                      "stop": 18.54, "take": 63.49, "path": "低吸(未涨停放量)", "in_zone": "高于上沿",
                      "order": 49.63, "weight": 1.62},
        "603703.SH": {"theme": "家用电器", "stage": "启动期", "buy_lo": 9.72, "buy_hi": 10.21,
                      "stop": 3.44, "take": 13.23, "path": "低吸(未涨停放量)", "in_zone": "高于上沿",
                      "order": None, "weight": None},
        "002959.SZ": {"theme": "家用电器", "stage": "启动期", "buy_lo": 34.71, "buy_hi": 34.77,
                      "stop": 11.79, "take": 46.21, "path": "低吸(未涨停放量)", "in_zone": "高于上沿",
                      "order": 34.77, "weight": 1.51},
        "603893.SH": {"theme": "半导体", "stage": "启动期", "buy_lo": 193.60, "buy_hi": 201.00,
                      "stop": 56.04, "take": 267.93, "path": "低吸(未涨停放量)", "in_zone": "在买区内",
                      "order": 201.00, "weight": 1.40},
    }


def f(x, nd=2):
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if v != v:
        return None
    return round(v, nd)


def pct(a, b):
    """b/a-1，百分数；a 为 0/None 时返回 None。"""
    if a in (None, 0) or b is None:
        return None
    try:
        return round((float(b) / float(a) - 1) * 100, 2)
    except ZeroDivisionError:
        return None


def dedup_period(rows, key="end_date"):
    """同一报告期可能有多条（更正/更新）⇒ 取 ann_date 最新的一条。"""
    best = {}
    for r in rows:
        k = str(r.get(key) or "")
        if not k:
            continue
        cur = best.get(k)
        if cur is None or str(r.get("ann_date") or "") >= str(cur.get("ann_date") or ""):
            best[k] = r
    return [best[k] for k in sorted(best, reverse=True)]


def percentile(series, cur):
    """分位 = 历史值中 <= 当前值的占比（%）。series 已过滤空值与非正值。"""
    vals = [v for v in series if v is not None]
    if not vals or cur is None or cur <= 0:
        return None, len(vals)
    n = sum(1 for v in vals if v <= cur)
    return round(n / len(vals) * 100, 1), len(vals)


def window_series(rows, field, days, end=None):
    """按交易日窗口取序列（rows 已是 daily_basic）。

    ★ 2026-11-14 修：`end` 原默认写死 "20261021"，而 `daily_basic_5y` 已到 11-04 ⇒
      PE/PB 三年分位自 10-21 起**永不更新**且无提示（四条件 D 用的就是它）。
      现在默认跟 `AS_OF`（有 context.json 时以其中的 as_of 为准）。
    """
    end = str(end or AS_OF)
    dt_end = datetime.strptime(end, "%Y%m%d")
    start = (dt_end - timedelta(days=days)).strftime("%Y%m%d")
    out = []
    for r in rows:
        d = str(r.get("trade_date") or "")
        if start <= d <= end:
            v = r.get(field)
            if v is not None and float(v) > 0:  # 负值（亏损）不参与
                out.append(float(v))
    return out


def analyze(code):
    p = os.path.join(DIR, f"{code.replace('.', '_')}.json")
    raw = json.load(open(p, encoding="utf-8"))
    D = raw["data"]
    out = {"ts_code": code, "as_of": AS_OF, "source_status": raw["status"],
           "intraday": raw.get("intraday") or {}}
    intr = out["intraday"]

    # ---------- 一、基本信息 ----------
    sb = (D.get("stock_basic") or [{}])[0]
    co = (D.get("stock_company") or [{}])[0]
    out["basic"] = {
        "name": sb.get("name"), "industry": sb.get("industry"), "area": sb.get("area"),
        "market": sb.get("market"), "list_date": sb.get("list_date"),
        "is_hs": sb.get("is_hs"), "exchange": sb.get("exchange"),
        "act_name": sb.get("act_name"), "act_ent_type": sb.get("act_ent_type"),
        "fullname": co.get("fullname") or sb.get("fullname") or sb.get("name"),
        "chairman": co.get("chairman"), "manager": co.get("manager"),
        "employees": co.get("employees"), "reg_capital": f(co.get("reg_capital"), 2),
        "setup_date": co.get("setup_date"), "province": co.get("province"), "city": co.get("city"),
        "main_business": (co.get("main_business") or "")[:600],
        "introduction": (co.get("introduction") or "")[:900],
        "website": co.get("website"),
    }

    # ---------- 二、行情 ----------
    d250 = sorted(D.get("daily_250") or [], key=lambda r: str(r["trade_date"]))
    d60 = [r for r in d250 if str(r["trade_date"]) >=
           (datetime.strptime(AS_OF, "%Y%m%d") - timedelta(days=120)).strftime("%Y%m%d")]
    closes = [float(r["close"]) for r in d250 if r.get("close") is not None]
    last = d250[-1] if d250 else {}
    close = f(last.get("close"))
    ma20 = f(sum(closes[-20:]) / 20) if len(closes) >= 20 else None
    ma60 = f(sum(closes[-60:]) / 60) if len(closes) >= 60 else None
    hi60 = f(max(float(r["high"]) for r in d60)) if d60 else None
    lo60 = f(min(float(r["low"]) for r in d60)) if d60 else None
    pos60 = None
    if hi60 is not None and lo60 is not None and hi60 > lo60 and close is not None:
        pos60 = round((close - lo60) / (hi60 - lo60) * 100, 1)
    out["quote"] = {
        "close": close, "pct_chg": f(last.get("pct_chg")),
        "open": f(last.get("open")), "high": f(last.get("high")), "low": f(last.get("low")),
        "pre_close": f(last.get("pre_close")),
        "amount_yi": f(float(last.get("amount") or 0) / 100000, 2),   # 千元 -> 亿元
        "vol_wan_shou": f(float(last.get("vol") or 0) / 10000, 1),    # 手 -> 万手
        "ret20": pct(closes[-21], closes[-1]) if len(closes) >= 21 else None,
        "ret60": pct(closes[-61], closes[-1]) if len(closes) >= 61 else None,
        "ret250": pct(closes[0], closes[-1]),
        "ma20": ma20, "ma60": ma60,
        "ma20_gap": pct(ma20, close) if ma20 else None,
        "ma60_gap": pct(ma60, close) if ma60 else None,
        "hi60": hi60, "lo60": lo60, "pos60": pos60,
        "daily_60": [{"d": str(r["trade_date"]), "c": f(r["close"])} for r in d60],
        "n_bars": len(d250),
        "is_synth": bool(intr.get("synth")),
        "bar_time": intr.get("bar_time"),
        "prev_bar_date": intr.get("prev_bar"),
    }

    # ---------- 三、估值 ----------
    dbt = (D.get("daily_basic_today") or [{}])[0]
    d5y = D.get("daily_basic_5y") or []
    pe_ttm = f(dbt.get("pe_ttm"))
    pb = f(dbt.get("pb"))
    pe_3y, n_pe3 = percentile(window_series(d5y, "pe_ttm", 365 * 3), pe_ttm)
    pe_5y, n_pe5 = percentile(window_series(d5y, "pe_ttm", 365 * 5), pe_ttm)
    pb_3y, n_pb3 = percentile(window_series(d5y, "pb", 365 * 3), pb)
    pb_5y, n_pb5 = percentile(window_series(d5y, "pb", 365 * 5), pb)
    out["valuation"] = {
        "pe_ttm": pe_ttm, "pe_static": f(dbt.get("pe")), "pb": pb,
        "ps_ttm": f(dbt.get("ps_ttm")), "dv_ttm": f(dbt.get("dv_ttm")),
        "total_mv_yi": f(float(dbt.get("total_mv") or 0) / 10000, 2),   # 万元 -> 亿元
        "circ_mv_yi": f(float(dbt.get("circ_mv") or 0) / 10000, 2),
        "turnover_rate": f(dbt.get("turnover_rate")), "turnover_rate_f": f(dbt.get("turnover_rate_f")),
        "volume_ratio": f(dbt.get("volume_ratio")),
        "pe_pct_3y": pe_3y, "pe_pct_5y": pe_5y, "pe_n_3y": n_pe3, "pe_n_5y": n_pe5,
        "pb_pct_3y": pb_3y, "pb_pct_5y": pb_5y, "pb_n_3y": n_pb3, "pb_n_5y": n_pb5,
        "pe_neg": bool(pe_ttm is not None and pe_ttm <= 0),
        "estimated": bool(dbt.get("_estimated")),
        "est_base_date": dbt.get("_base_trade_date") or intr.get("est_base_date"),
        "pe_missing": pe_ttm is None,
    }

    # ---------- 四~七、财务 ----------
    fi = dedup_period(D.get("fina_indicator") or [])
    inc = dedup_period(D.get("income") or [])
    bs = dedup_period(D.get("balancesheet") or [])
    cf = dedup_period(D.get("cashflow") or [])

    def fin_row(rows, end):
        for r in rows:
            if str(r.get("end_date")) == end:
                return r
        return {}

    periods = [str(r["end_date"]) for r in fi][:9]
    # ★ 三表（income/cashflow/balancesheet）与 fina_indicator 的入库时点不同步：
    #   2026-10-21 实测，视源/豪鹏的 fina_indicator 已有 20260930，但 income/cashflow 仍停在
    #   20260630。因此**比率类**用 fina_indicator 最新期，**绝对额/三表**另标实际期，
    #   不得把中报绝对额挂到三季报的标题下。
    inc_periods = {str(r.get("end_date")) for r in inc}
    cf_periods = {str(r.get("end_date")) for r in cf}
    bs_periods = {str(r.get("end_date")) for r in bs}
    fin_hist = []
    for e in periods:
        r = fin_row(fi, e)
        inc_r = fin_row(inc, e)
        cf_r = fin_row(cf, e)
        bs_r = fin_row(bs, e)
        ni = inc_r.get("n_income_attr_p")
        ocf = cf_r.get("n_cashflow_act")
        fin_hist.append({
            "end_date": e, "ann_date": r.get("ann_date"),
            "inc_ok": e in inc_periods, "cf_ok": e in cf_periods, "bs_ok": e in bs_periods,
            "revenue_yi": f(float(inc_r.get("revenue") or 0) / 1e8, 2) if inc_r.get("revenue") else None,
            "n_income_yi": f(float(ni) / 1e8, 2) if ni is not None else None,
            "dedt_profit_yi": f(float(inc_r.get("n_income_attr_p") or 0) / 1e8, 2) if ni is not None else None,
            "gross_margin": f(r.get("grossprofit_margin")),
            "net_margin": f(r.get("netprofit_margin")),
            "roe": f(r.get("roe")), "roe_yearly": f(r.get("roe_yearly")),
            "roa_yearly": f(r.get("roa_yearly")),
            "debt_to_assets": f(r.get("debt_to_assets")),
            "or_yoy": f(r.get("or_yoy")), "netprofit_yoy": f(r.get("netprofit_yoy")),
            "dt_netprofit_yoy": f(r.get("dt_netprofit_yoy")),
            "ocf_yoy": f(r.get("ocf_yoy")),
            "ocf_yi": f(float(ocf) / 1e8, 2) if ocf is not None else None,
            "ocf_to_ni": (f(float(ocf) / float(ni), 2)
                          if (ocf is not None and ni not in (None, 0) and float(ni) > 0) else None),
            "c_fr_sale_yi": f(float(cf_r.get("c_fr_sale_sg") or 0) / 1e8, 2) if cf_r.get("c_fr_sale_sg") else None,
            "cash_to_rev": f(float(cf_r.get("c_fr_sale_sg")) / float(inc_r.get("revenue")), 2)
                           if (cf_r.get("c_fr_sale_sg") and inc_r.get("revenue")) else None,
            "n_cash_inv_yi": f(float(cf_r.get("n_cashflow_inv_act") or 0) / 1e8, 2) if cf_r.get("n_cashflow_inv_act") is not None else None,
            "n_cash_fnc_yi": f(float(cf_r.get("n_cash_flows_fnc_act") or 0) / 1e8, 2) if cf_r.get("n_cash_flows_fnc_act") is not None else None,
            "money_cap_yi": f(float(bs_r.get("money_cap") or 0) / 1e8, 2) if bs_r.get("money_cap") else None,
            "total_assets_yi": f(float(bs_r.get("total_assets") or 0) / 1e8, 2) if bs_r.get("total_assets") else None,
            "total_liab_yi": f(float(bs_r.get("total_liab") or 0) / 1e8, 2) if bs_r.get("total_liab") else None,
            "goodwill_yi": f(float(bs_r.get("goodwill") or 0) / 1e8, 2) if bs_r.get("goodwill") else 0.0,
            "accounts_recv_yi": f(float(bs_r.get("accounts_receiv") or 0) / 1e8, 2) if bs_r.get("accounts_receiv") else None,
            "inventories_yi": f(float(bs_r.get("inventories") or 0) / 1e8, 2) if bs_r.get("inventories") else None,
            "rd_exp_yi": f(float(inc_r.get("rd_exp") or 0) / 1e8, 2) if inc_r.get("rd_exp") else None,
        })
    # 三表实际可用期（取最近一个 income 齐全的报告期）
    stmt_period = next((x["end_date"] for x in fin_hist if x["inc_ok"]), None)
    stmt_row = next((x for x in fin_hist if x["end_date"] == stmt_period), {})
    out["finance"] = {
        "hist": fin_hist,
        "latest": fin_hist[0] if fin_hist else {},
        "annual": next((x for x in fin_hist if str(x["end_date"]).endswith("1231")), {}),
        "stmt_period": stmt_period,
        "stmt": stmt_row,
        "ratio_period": fin_hist[0]["end_date"] if fin_hist else None,
        "period_gap": bool(stmt_period and fin_hist and fin_hist[0]["end_date"] != stmt_period),
        "n_periods": len(fin_hist),
    }

    # ---------- 八、股东筹码 ----------
    hn = []
    _seen = set()
    for r in sorted(D.get("stk_holdernumber") or [], key=lambda r: str(r["end_date"])):
        k = (str(r["end_date"]), r.get("holder_num"))
        if k in _seen:
            continue
        _seen.add(k)
        hn.append(r)
    hn_recent = [{"end_date": str(r["end_date"]), "holder_num": r.get("holder_num")} for r in hn[-5:]]
    hn_chg = None
    if len(hn) >= 2 and hn[-2].get("holder_num"):
        hn_chg = pct(hn[-2]["holder_num"], hn[-1]["holder_num"])
    th = dedup_period(D.get("top10_holders") or [])
    th_latest = th[0] if th else {}
    top10_rows = [r for r in (D.get("top10_holders") or [])
                  if str(r.get("end_date")) == str(th_latest.get("end_date"))]
    top10_sum = round(sum(float(r.get("hold_ratio") or 0) for r in top10_rows), 2) if top10_rows else None
    cyq = sorted(D.get("cyq_perf") or [], key=lambda r: str(r["trade_date"]))
    cyq_last = cyq[-1] if cyq else {}
    out["holders"] = {
        "holder_num_hist": hn_recent, "holder_num_chg": hn_chg,
        "top10_end_date": th_latest.get("end_date"), "top10_ratio_sum": top10_sum,
        "top10": [{"name": r.get("holder_name"), "ratio": f(r.get("hold_ratio")),
                   "type": r.get("holder_type"), "chg": f(r.get("hold_change"), 0)}
                  for r in sorted(top10_rows, key=lambda x: -(float(x.get("hold_ratio") or 0)))][:10],
        "winner_rate": f(cyq_last.get("winner_rate")),
        "weight_avg": f(cyq_last.get("weight_avg")),
        "cost_50": f(cyq_last.get("cost_50pct")), "cost_85": f(cyq_last.get("cost_85pct")),
        "cost_95": f(cyq_last.get("cost_95pct")),
        "cyq_date": str(cyq_last.get("trade_date") or ""),
        "cyq_vs_close": pct(cyq_last.get("weight_avg"), close) if cyq_last.get("weight_avg") else None,
    }

    # ---------- 九、资金 ----------
    mf = sorted(D.get("moneyflow") or [], key=lambda r: str(r["trade_date"]))

    def mf_sum(n):
        sub = mf[-n:]
        if not sub:
            return None, None
        tot = sum(float(r.get("net_mf_amount") or 0) for r in sub)
        big = sum((float(r.get("buy_lg_amount") or 0) + float(r.get("buy_elg_amount") or 0)
                   - float(r.get("sell_lg_amount") or 0) - float(r.get("sell_elg_amount") or 0))
                  for r in sub)
        return round(tot / 10000, 2), round(big / 10000, 2)   # 万元 -> 亿元

    mf5, big5 = mf_sum(5)
    mf10, big10 = mf_sum(10)
    mf20, big20 = mf_sum(20)
    # 连续净流入/流出天数（按交易日倒序数到符号翻转）
    streak, streak_dir = 0, 0
    for r in reversed(mf):
        v = float(r.get("net_mf_amount") or 0)
        s = 1 if v > 0 else (-1 if v < 0 else 0)
        if s == 0:
            break
        if streak_dir == 0:
            streak_dir, streak = s, 1
        elif s == streak_dir:
            streak += 1
        else:
            break
    hk = sorted(D.get("hk_hold") or [], key=lambda r: str(r["trade_date"]))
    mg = sorted(D.get("margin_detail") or [], key=lambda r: str(r["trade_date"]))
    out["funds"] = {
        "mf5_yi": mf5, "mf10_yi": mf10, "mf20_yi": mf20,
        "big5_yi": big5, "big10_yi": big10, "big20_yi": big20,
        "mf_days": len(mf), "mf_first": str(mf[0]["trade_date"]) if mf else None,
        "mf_last": str(mf[-1]["trade_date"]) if mf else None,
        "streak": streak, "streak_dir": streak_dir,
        "mf_series": [{"d": str(r["trade_date"]), "net": round(float(r.get("net_mf_amount") or 0) / 10000, 3)}
                      for r in mf],
        "hk_hist": [{"d": str(r["trade_date"]), "vol": r.get("vol"), "ratio": f(r.get("ratio"))} for r in hk],
        "hk_latest": f(hk[-1].get("ratio")) if hk else None,
        "hk_chg": (round(float(hk[-1].get("ratio") or 0) - float(hk[0].get("ratio") or 0), 2)
                   if len(hk) >= 2 else None),
        "margin_ok": bool(mg),
        "margin_last": ({ "d": str(mg[-1]["trade_date"]),
                          "rzye_yi": f(float(mg[-1].get("rzye") or 0) / 1e8, 2),
                          "rqye_yi": f(float(mg[-1].get("rqye") or 0) / 1e8, 2)}
                        if mg else None),
    }

    # ---------- 十一、重大事件 ----------
    def take(rows, keys, n=6, sort_key=None):
        rows = rows or []
        if sort_key:
            rows = sorted(rows, key=lambda r: str(r.get(sort_key) or ""), reverse=True)
        return [{k: (r.get(k) if not isinstance(r.get(k), float) else f(r.get(k))) for k in keys}
                for r in rows[:n]]

    fc = D.get("forecast") or []
    ex = D.get("express") or []
    pf = sorted(D.get("pledge_stat") or [], key=lambda r: str(r["end_date"]))
    sf = sorted(D.get("share_float") or [], key=lambda r: str(r["float_date"]))
    ht = D.get("stk_holdertrade") or []
    # ★ Tushare 的 stk_holdertrade 会返回重复行（同一公告被重复入库），
    #   实测视源 20260929 的 4 条只对应 2 笔 ⇒ 按 (ann_date, holder_name, change_vol, in_de) 去重。
    _seen_ht, ht_dedup = set(), []
    for r in ht:
        k = (str(r.get("ann_date")), r.get("holder_name"), r.get("change_vol"), r.get("in_de"))
        if k in _seen_ht:
            continue
        _seen_ht.add(k)
        ht_dedup.append(r)
    ht = ht_dedup
    rp = D.get("repurchase") or []
    dv = dedup_period(D.get("dividend") or [])
    rr = D.get("research_report") or []
    an = D.get("anns_d") or []
    sv = D.get("stk_surv") or []

    out["events"] = {
        "forecast": take(fc, ["ann_date", "end_date", "type", "p_change_min", "p_change_max",
                              "net_profit_min", "net_profit_max", "change_reason"], 4),
        "express": take(ex, ["ann_date", "end_date", "revenue", "n_income", "diluted_eps",
                             "yoy_net_profit", "yoy_sales", "perf_summary"], 3),
        "pledge": ({"end_date": str(pf[-1].get("end_date")), "ratio": f(pf[-1].get("pledge_ratio")),
                    "count": pf[-1].get("pledge_count"),
                    "age_days": (datetime.strptime(AS_OF, "%Y%m%d")
                                 - datetime.strptime(str(pf[-1].get("end_date")), "%Y%m%d")).days}
                   if pf else None),
        "pledge_hist": [{"d": str(r.get("end_date")), "ratio": f(r.get("pledge_ratio"))} for r in pf[-6:]],
        "share_float": take(sf, ["float_date", "float_share", "float_ratio", "holder_name", "share_type"], 8),
        "holdertrade": take(ht, ["ann_date", "holder_name", "holder_type", "in_de", "change_vol",
                                 "change_ratio", "avg_price"], 8),
        "repurchase": take(rp, ["ann_date", "proc", "vol", "amount", "repo_goal"], 3),
        "dividend": take(dv, ["end_date", "ann_date", "div_proc", "cash_div_tax", "stk_div"], 5),
        "research": take(rr, ["trade_date", "title", "inst_csname", "report_type"], 5),
        "anns": take(an, ["ann_date", "title"], 12),
        "surv": take(sv, ["surv_date", "rece_mode", "rece_org", "org_type"], 5),
    }

    # ---------- 行业对比 ----------
    out["industry_peers"] = None   # 稍后由 main 填

    # ---------- 选股结论 ----------
    # ★★ 官方口径「参考买区」：剔除盘中合成的未完成 bar，用最近一个已完成交易日重算。
    #   为什么必须并列：盘中 `buy_high = min(技术位, 现价×1.005)` 会让上沿跟着实时价走
    #   （ZONE_CAP_PCT，levels.py:287）⇒ 「现价在买区内」在盘中几乎恒真，A 条件失去筛选力。
    #   回测口径是「T 日收盘算买区 → T+1 挂限价单」，买区固定 ⇒ 本块才是与回测同源的价位。
    out["official_zone"] = None
    try:
        from quant.screen.levels import compute_levels
        # ★ 2026-11-04（用户口径）：`ZONE_SOURCE=realtime` 时**把当日实时合成 bar 一并纳入**，
        #   即买区/止损也按实时数据重算（默认仍为 official=T-1 冻结）。
        #   ⚠️ 代价：levels 的 `buy_high` 有 ZONE_CAP_PCT（=现价×1.005）上限 ⇒ 买区会跟着
        #   现价走，「现价在买区内」几乎恒真（A 条件失去筛选力）；止损也会随价格漂移。
        _zone_src = (os.environ.get("ZONE_SOURCE") or "official").strip().lower()
        if _zone_src == "realtime":
            off = [r for r in (D.get("daily_250") or [])]
        else:
            off = [r for r in (D.get("daily_250") or [])
                   if not (str(r.get("trade_date")) == AS_OF and r.get("source") == "realtime")]
        off.sort(key=lambda r: str(r.get("trade_date") or ""))
        if len(off) >= 30:
            lv = compute_levels(off)
            if lv and lv.buy_high:
                cur = close
                out["official_zone"] = {
                    "signal_date": str(off[-1].get("trade_date")),
                    "buy_low": lv.buy_low, "buy_high": lv.buy_high,
                    "stop": lv.stop_loss, "take": lv.take_profit_1,
                    "in_zone": (lv.buy_low <= cur <= lv.buy_high) if cur else None,
                    "vs_high_pct": round((cur / lv.buy_high - 1) * 100, 2) if cur and lv.buy_high else None,
                    "synth_removed": len(D.get("daily_250") or []) - len(off),
                    "zone_source": _zone_src,
                }
    except Exception as _e:  # noqa: BLE001
        out["official_zone"] = {"error": str(_e)[:80]}

    out["pick"] = dict(PICK[code]) if code in PICK else None
    if out["pick"] and close:
        p = out["pick"]
        _hi = p.get("buy_hi")
        _stop = p.get("stop_price") or p.get("stop")
        p["stop_dist"] = (round((_hi - _stop) / _hi * 100, 2)
                          if _hi and _stop is not None and _hi else None)
        p["take_dist"] = None
        p["rr"] = None
        p["now_vs_buy_hi"] = (round((close - _hi) / _hi * 100, 2) if _hi else None)
        p["now_vs_buy_lo"] = None
        # ★ 可执行性一律现算，不采信外部传入的 in_zone
        _lo = p.get("buy_lo")
        if _lo is not None and _hi is not None and _lo <= close <= _hi:
            p["in_zone"] = "在买区内"
        elif _hi is not None and close > _hi:
            p["in_zone"] = "高于上沿"
        elif _lo is not None:
            p["in_zone"] = "低于下沿"
        else:
            p["in_zone"] = "—"
    return out


def industry_stats(analysis, market):
    """同行业（Tushare 细分行业）当日估值中位数对比。"""
    sb = {r["ts_code"]: r for r in market["stock_basic"]}
    by_ind = {}
    for r in market["daily_basic"]:
        info = sb.get(r["ts_code"])
        if not info:
            continue
        ind = info.get("industry")
        if not ind:
            continue
        by_ind.setdefault(ind, []).append(r)
    for a in analysis:
        ind = a["basic"]["industry"]
        rows = by_ind.get(ind, [])
        pe = [float(r["pe_ttm"]) for r in rows if r.get("pe_ttm") and float(r["pe_ttm"]) > 0]
        pb = [float(r["pb"]) for r in rows if r.get("pb") and float(r["pb"]) > 0]
        mv = [float(r["total_mv"]) / 10000 for r in rows if r.get("total_mv")]
        a["industry_peers"] = {
            "industry": ind, "n": len(rows),
            "pe_med": round(st.median(pe), 2) if pe else None,
            "pe_p25": round(sorted(pe)[len(pe) // 4], 2) if len(pe) >= 4 else None,
            "pe_p75": round(sorted(pe)[len(pe) * 3 // 4], 2) if len(pe) >= 4 else None,
            "pb_med": round(st.median(pb), 2) if pb else None,
            "mv_med_yi": round(st.median(mv), 2) if mv else None,
            "rank_mv": (sum(1 for x in mv if x > a["valuation"]["total_mv_yi"]) + 1
                        if a["valuation"]["total_mv_yi"] and mv else None),
        }
        # 同行业增速比较（当前报告期 or_yoy）
        a["industry_peers"]["n_pe"] = len(pe)


def main():
    market = json.load(open(os.path.join(DIR, "_market.json"), encoding="utf-8"))
    analysis = [analyze(c) for c in CODES]
    industry_stats(analysis, market)
    p = os.path.join(DIR, "analysis.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"as_of": AS_OF, "generated_at": datetime.now().isoformat(timespec="seconds"),
                   "stocks": analysis}, fh, ensure_ascii=False, indent=1)
    print("written", p)
    for a in analysis:
        q, v, fi = a["quote"], a["valuation"], a["finance"]["latest"]
        print(f"{a['basic']['name']:6s} {a['ts_code']} 收盘{q['close']} "
              f"PE={v['pe_ttm']}(3y分位{v['pe_pct_3y']}) PB={v['pb']}({v['pb_pct_3y']}) "
              f"市值{v['total_mv_yi']}亿 最新报告期={fi.get('end_date')} "
              f"ROE年化={fi.get('roe_yearly')} 营收YoY={fi.get('or_yoy')} 净利YoY={fi.get('netprofit_yoy')}")


if __name__ == "__main__":
    main()
