#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""个股全景取数（一次性抓取，供 panorama_report.py 组装）。

不落盘任何交易决策；只负责「把 Tushare 的原始表按标的收齐 + 记录每个接口的成败」。

盘中兜底（`detect_official_today` + `apply_intraday`）
----------------------------------------------------
Tushare 的日频四源（`daily` / `daily_basic` / `moneyflow` / `cyq_perf`）**盘中没有当日数据**，
而 `engine.pick` 盘中走实时叠加层、as_of = today。若不兜底，全景报告的「现价」会停在昨收、
估值整块显示「—」，与选股结论的实时价直接打架。处理原则：**能推算的推算、不能推算的明确标注**。
  · 行情 → 腾讯快照合成当日未完成 bar（复用 `datahub.realtime.build_bar`，单位已对齐）
  · PE / PB / PS → 前一交易日官方值 × 价格比例（**必须保持 Tushare 口径**，
    否则历史分位不可比；实测腾讯 PB 与 Tushare PB 差 0.7%~2%，不能直接混用）
  · 总市值 / 流通市值 / 换手率 / 量比 → 快照实时值（实测与 Tushare 完全一致）
  · 资金流 / 筹码 / 龙虎榜 → 无盘中口径，保持最近可得日，由 analyze/report 标注落后天数

传入方式：定时任务通过 `panorama/context.json` 传 `as_of` + 选股清单；
直接跑时可 `python scripts/panorama/panorama_fetch.py 600558.SH 603893.SH` 指定标的。
"""
import json
import os
import sys
import time
import traceback
from datetime import datetime, timedelta

# ★ 2026-11-27：Windows 控制台/管道默认 cp936，本文件会打印 "⇒"（U+21D2）等非 GBK 字符，
#   被 QuantBox 插件以管道方式拉起时会 UnicodeEncodeError 直接崩掉整轮刷新
#   （实测 quantbox_refresh_status: local_system rc=1，traceback 落在本文件第 107 行）。
#   这里把输出流降级为「不可编码字符用 ? 替代」，保证任何字符都不会中断流程。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except (AttributeError, OSError, ValueError):
        _NO_RECONFIGURE = True   # 老式/被替换的流不支持 reconfigure：不兜底，靠子进程 UTF-8 环境变量

# ★ 迁移后深一层：scripts/panorama/xxx.py → 项目根需上溯 3 层
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import datahub.rate_limit as rl  # noqa: E402

import sys as _sys

# ★ 运行数据放 data/panorama（代码在 scripts/panorama，两者分离）
OUT_DIR = os.path.join(ROOT, "data", "panorama")
_CTX_FILE = os.path.join(OUT_DIR, "context.json")


def _load_ctx():
    """定时任务通过 `context.json` 传参（as_of + 选股清单）；单独跑时回退默认值。"""
    try:
        with open(_CTX_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


_CTX = _load_ctx()
CODES = _sys.argv[1:] or [p["ts_code"] for p in (_CTX.get("picks") or [])] or \
    ["600558.SH", "002841.SZ", "002596.SZ", "001283.SZ", "603893.SH"]
# ★ 基准日必须取选股产物的 as_of（盘前跑时它 ≠ today），不能写死也不能取今天
AS_OF = str(_CTX.get("as_of") or datetime.now().strftime("%Y%m%d"))


def ymd(d):
    return d.strftime("%Y%m%d")


def df_records(df, fields=None):
    if df is None or len(df) == 0:
        return []
    if fields:
        cols = [c for c in fields if c in df.columns]
        df = df[cols]
    out = df.to_dict(orient="records")
    cleaned = []
    for r in out:
        row = {}
        for k, v in r.items():
            if v is None:
                row[k] = None
            elif isinstance(v, float) and v != v:  # NaN
                row[k] = None
            else:
                row[k] = v
        cleaned.append(row)
    return cleaned


def call(pro, tag, api, **kw):
    """调用一个接口，返回 (rows, status)。绝不因单接口失败中断整体。"""
    try:
        df = getattr(pro, api)(**kw)
        rows = df_records(df, kw.pop("fields", None) if False else None)
        n = len(rows)
        print(f"    {tag:22s} {api:22s} rows={n}", flush=True)
        return rows, {"api": api, "ok": True, "rows": n, "params": {k: str(v) for k, v in kw.items()}}
    except Exception as e:  # noqa: BLE001
        msg = str(e)[:200]
        print(f"    {tag:22s} {api:22s} FAIL {msg}", flush=True)
        return [], {"api": api, "ok": False, "rows": 0, "error": msg,
                    "params": {k: str(v) for k, v in kw.items()}}


# ------------------------------------------------------------------ 盘中兜底
# ★ Tushare 的日频四源（daily / daily_basic / moneyflow / cyq_perf）盘中都**没有当日数据**，
#   而 `engine.pick` 盘中走实时叠加层、as_of = today。若不兜底，全景报告里的「现价」会停在昨收、
#   估值会整块显示「—」，与选股结论的实时价直接打架。
#   处理原则：**能推算的推算、不能推算的明确标注落后**，绝不静默把昨日当今日。

def detect_official_today(pro, as_of):
    """当日全市场 `daily` 是否已发布（>1000 行视为已发布）。"""
    try:
        df = pro.daily(trade_date=as_of)
        n = 0 if df is None else len(df)
        print(f"  [probe] daily({as_of}) 全市场 {n} 行 ⇒ "
              f"{'官方已发布' if n > 1000 else '未发布（需实时兜底）'}", flush=True)
        return n > 1000
    except Exception as e:  # noqa: BLE001
        print(f"  [probe] daily 全市场探测失败：{str(e)[:80]} ⇒ 按未发布处理", flush=True)
        return False


def apply_intraday(pro, rec, code, as_of, official_today, quotes, lookback_start):
    """当日日频缺失时：用实时快照合成当日 bar，并按价格比例推算估值。

    返回标记块（写进 paylaod['intraday']），供 analyze / report 显式标注口径。
    """
    info = {"official": bool(official_today), "synth": False, "est_valuation": False,
            "note": "", "bar_time": None, "prev_bar": None, "ratio": None, "est_base_date": None}
    if official_today:
        return info

    from datahub import realtime as _rt  # 延迟导入，避免无网络场景下整个脚本挂掉

    rows = rec.get("daily_250") or []
    last_d = max((str(r.get("trade_date")) for r in rows if r.get("trade_date")), default=None)
    name = ((rec.get("stock_basic") or [{}])[0].get("name")) or ""
    q = (quotes or {}).get(code)

    # ① 行情：合成当日未完成 bar
    if q and last_d and last_d < as_of:
        bar = _rt.build_bar(code, q, as_of, name)
        rows.append(bar)
        rec["daily_250"] = rows
        info.update(synth=True, bar_time=str(q.get("quote_ts") or ""), prev_bar=last_d,
                    close=bar["close"], vol=bar["vol"])
        print(f"    [intraday] {code} 合成当日 bar：收 {bar['close']} "
              f"(前收 {bar['pre_close']}, {bar['pct_chg']:+.2f}%) "
              f"快照 {q.get('quote_ts') or '—'}", flush=True)

    # ② 估值：取最近可得日 daily_basic 为基数
    #    · PE / PS / PB 用**价格比例**推算 —— 必须保持 Tushare 口径，否则历史分位不可比
    #      （实测腾讯 PB 与 Tushare PB 差 0.7%~2%，直接混用会让分位失真）
    #    · 总市值 / 流通市值 / 换手率 / 量比 用**快照实时值** —— 实测与 Tushare 完全一致且更准
    if not (rec.get("daily_basic_today") or []):
        try:
            base = pro.daily_basic(ts_code=code, start_date=lookback_start, end_date=as_of)
            brows = df_records(base)
            if brows:
                brows.sort(key=lambda r: str(r.get("trade_date")))
                b = dict(brows[-1])
                info["est_base_date"] = str(b.get("trade_date"))
                if info["synth"] and b.get("close"):
                    k = float(info["close"]) / float(b["close"])
                    info["ratio"] = round(k, 4)
                    for f in ("pe", "pe_ttm", "pb", "ps", "ps_ttm"):
                        if b.get(f) not in (None, 0):
                            b[f] = round(float(b[f]) * k, 4)
                    b["total_mv"] = round(float(b.get("total_mv") or 0) * k, 2) if b.get("total_mv") else None
                    b["circ_mv"] = round(float(b.get("circ_mv") or 0) * k, 2) if b.get("circ_mv") else None
                    info["est_valuation"] = True
                    # 快照实时值覆盖（口径已校准一致）
                    live = {}
                    if q:
                        for src, dst, scale in (("total_mv_yi", "total_mv", 10000.0),   # 亿 → 万
                                                ("circ_mv_yi", "circ_mv", 10000.0),
                                                ("turnover", "turnover_rate", 1.0),
                                                ("volume_ratio", "volume_ratio", 1.0)):
                            try:
                                vv = float(q.get(src))
                            except (TypeError, ValueError):
                                continue
                            if vv > 0:
                                b[dst] = round(vv * scale, 4)
                                live[dst] = round(vv * scale, 4)
                    if "turnover_rate" in live:
                        b["turnover_rate_f"] = live["turnover_rate"]
                    info["live_fields"] = sorted(live)
                b["trade_date"] = as_of
                b["_estimated"] = bool(info["est_valuation"])
                b["_base_trade_date"] = info["est_base_date"]
                rec["daily_basic_today"] = [b]
                print(f"    [intraday] {code} 估值兜底：基数日 {info['est_base_date']}"
                      f"，价格比例 {info['ratio']}，实时覆盖 {info.get('live_fields') or '无'}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"    [intraday] {code} 估值兜底失败：{str(e)[:90]}", flush=True)

    if info["synth"]:
        info["note"] = ("盘中口径：行情为实时快照合成的未完成 bar；PE/PB/PS 按「前一交易日 daily_basic × 价格比例」"
                        "推算以保持 Tushare 口径可比；总市值/流通市值/换手率/量比取快照实时值（已校准一致）；"
                        "资金流 / 筹码 / 龙虎榜等日频数据无盘中口径，仍为最近可得日。")
    return info


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    pro = rl.get_pro()
    as_of = datetime.strptime(AS_OF, "%Y%m%d")
    d5y = ymd(as_of - timedelta(days=365 * 5 + 10))
    d1y = ymd(as_of - timedelta(days=365))
    d250 = ymd(as_of - timedelta(days=400))
    d60 = ymd(as_of - timedelta(days=120))
    d20 = ymd(as_of - timedelta(days=40))
    d6m = ymd(as_of - timedelta(days=185))
    d3m = ymd(as_of - timedelta(days=95))
    d6f = ymd(as_of + timedelta(days=200))
    d12 = ymd(as_of - timedelta(days=12))     # 估值兜底的回看窗口（跨周末/假期够用）

    # ---------- 盘中兜底探测（一次性，全市场级别） ----------
    official_today = detect_official_today(pro, AS_OF)
    quotes, rt_fails = {}, 0
    if not official_today and CODES:
        from datahub import realtime as _rt
        quotes, rt_fails = _rt.fetch_quotes(CODES)
        print(f"  [intraday] 实时快照 {len(quotes)}/{len(CODES)} 只（失败 {rt_fails}）", flush=True)

    meta = {}
    for code in CODES:
        print(f"[{code}]", flush=True)
        rec, sts = {}, []

        def add(tag, api, **kw):
            rows, st = call(pro, tag, api, **kw)
            rec[tag] = rows
            sts.append(st)
            return rows

        # 一、基本信息
        add("stock_basic", "stock_basic", ts_code=code,
            fields="ts_code,symbol,name,area,industry,market,list_date,act_name,act_ent_type,is_hs,exchange,fullname,list_status")
        add("stock_company", "stock_company", ts_code=code)
        # 二、行情
        add("daily_60", "daily", ts_code=code, start_date=d60, end_date=AS_OF)
        add("daily_250", "daily", ts_code=code, start_date=d250, end_date=AS_OF)
        add("daily_basic_today", "daily_basic", ts_code=code, trade_date=AS_OF)
        add("daily_basic_5y", "daily_basic", ts_code=code, start_date=d5y, end_date=AS_OF,
            fields="ts_code,trade_date,close,pe,pe_ttm,pb,ps_ttm,dv_ttm,total_mv,circ_mv,turnover_rate")
        # 四、财务
        add("fina_indicator", "fina_indicator", ts_code=code, start_date=ymd(as_of - timedelta(days=365 * 3)),
            end_date=AS_OF)
        add("income", "income", ts_code=code, start_date=ymd(as_of - timedelta(days=365 * 3)), end_date=AS_OF)
        add("balancesheet", "balancesheet", ts_code=code, start_date=ymd(as_of - timedelta(days=365 * 3)), end_date=AS_OF)
        add("cashflow", "cashflow", ts_code=code, start_date=ymd(as_of - timedelta(days=365 * 3)), end_date=AS_OF)
        # 八、股东筹码
        add("top10_holders", "top10_holders", ts_code=code, start_date=d1y, end_date=AS_OF)
        add("top10_floatholders", "top10_floatholders", ts_code=code, start_date=d1y, end_date=AS_OF)
        add("stk_holdernumber", "stk_holdernumber", ts_code=code,
            start_date=ymd(as_of - timedelta(days=365 * 2)), end_date=AS_OF)
        add("cyq_perf", "cyq_perf", ts_code=code, start_date=d20, end_date=AS_OF)
        # 九、资金
        add("moneyflow", "moneyflow", ts_code=code, start_date=d20, end_date=AS_OF)
        add("hk_hold", "hk_hold", ts_code=code, start_date=d1y, end_date=AS_OF)
        add("margin_detail", "margin_detail", ts_code=code, start_date=d20, end_date=AS_OF)
        # 十一、事件
        add("forecast", "forecast", ts_code=code, start_date=d1y, end_date=AS_OF)
        add("express", "express", ts_code=code, start_date=d1y, end_date=AS_OF)
        add("stk_surv", "stk_surv", ts_code=code, start_date=d6m, end_date=AS_OF)
        add("pledge_stat", "pledge_stat", ts_code=code)
        add("share_float", "share_float", ts_code=code, start_date=ymd(as_of - timedelta(days=95)), end_date=d6f)
        add("repurchase", "repurchase", ts_code=code, start_date=d1y, end_date=AS_OF)
        add("stk_holdertrade", "stk_holdertrade", ts_code=code, start_date=d1y, end_date=AS_OF)
        add("dividend", "dividend", ts_code=code)
        add("research_report", "research_report", ts_code=code, start_date=d3m, end_date=AS_OF)
        add("anns_d", "anns_d", ts_code=code, start_date=d3m, end_date=AS_OF)

        # ★ 盘中兜底：补当日 bar + 推算估值（官方已发布时是空操作）
        intr = apply_intraday(pro, rec, code, AS_OF, official_today, quotes, d12)

        payload = {"ts_code": code, "as_of": AS_OF, "fetched_at": datetime.now().isoformat(timespec="seconds"),
                   "window": {"d5y": d5y, "d1y": d1y, "d250": d250, "d60": d60, "d20": d20,
                              "d6m": d6m, "d3m": d3m, "d6f": d6f},
                   "intraday": intr,
                   "data": rec, "status": sts}
        p = os.path.join(OUT_DIR, f"{code.replace('.', '_')}.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, default=str)
        meta[code] = {"ok": sum(1 for s in sts if s["ok"]), "total": len(sts),
                      "failed": [s["api"] for s in sts if not s["ok"]]}
        time.sleep(0.2)

    # 行业截面（全市场当日 daily_basic + stock_basic）供同行业对比
    print("[market]", flush=True)
    mkt = {}
    sb, st1 = call(pro, "stock_basic_all", "stock_basic", exchange="", list_status="L",
                   fields="ts_code,name,industry,market,total_share,float_share")
    mkt["stock_basic"] = sb
    db, st2 = call(pro, "daily_basic_all", "daily_basic", trade_date=AS_OF,
                   fields="ts_code,close,pe_ttm,pb,ps_ttm,dv_ttm,total_mv,circ_mv,turnover_rate")
    mkt["daily_basic"] = db
    mkt["status"] = [st1, st2]
    with open(os.path.join(OUT_DIR, "_market.json"), "w", encoding="utf-8") as f:
        json.dump(mkt, f, ensure_ascii=False, default=str)

    print("\n=== 汇总 ===")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    with open(os.path.join(OUT_DIR, "_fetch_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
