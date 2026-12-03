#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a local EOD rank snapshot for the QuantBox 行情 tab.

LeekBox's rank route depends on Eastmoney's clist gateway, which is frequently
throttled from this host (502). This script turns quant-dragon's latest
marketx snapshot into the same row shape so the panel has an honest local
fallback instead of a blank page.
"""
from __future__ import annotations

import json
import pickle
from datetime import datetime

import tushare as ts
from pathlib import Path

from config.settings import tushare_token

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "data" / "plugin" / "quantbox_rank.json"


def market(code: str) -> str:
    n = code.split(".")[0]
    if n.startswith(("600", "601", "603", "605", "688", "689")):
        return "SH"
    if n.startswith(("000", "001", "002", "003", "300", "301")):
        return "SZ"
    return "BJ"


def pool_of(code: str) -> str:
    n = code.split(".")[0]
    if n.startswith(("688", "689")):
        return "kcb"
    if n.startswith(("300", "301")):
        return "cyb"
    if n.startswith(("4", "8", "92")):
        return "bj"
    if n.startswith(("600", "601", "603", "605", "000", "001", "002", "003")):
        return "main"
    return "other"


def main() -> int:
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    day = sorted(mkt)[-1]
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    quotes = dict(mkt[day])
    try:
        pro = ts.pro_api(tushare_token())
        cal = pro.trade_cal(exchange="SSE", is_open="1", start_date="20260101",
                            end_date=datetime.now().strftime("%Y%m%d"))
        latest = str(cal["cal_date"].max())
        # ★ 2026-12-03 修：盘前跑时 trade_cal 已经把「今天」算成开市日，但 tushare
        #   pro.daily(today) 还是空的。旧代码不管有没有数据都把 day 改成 latest，
        #   于是 12-02 09:02 生成的快照写成 date=20261202、内容却是 12-01 收盘
        #   （价格/涨跌幅整整错一个交易日）。只有真的取到当日行情才认这个日期。
        if latest > day:
            daily = pro.daily(trade_date=latest)
            if daily is not None and len(daily) > 0:
                basic = pro.daily_basic(trade_date=latest, fields="ts_code,turnover_rate,circ_mv")
                bmap = {str(r["ts_code"]): r for _, r in basic.iterrows()} if basic is not None else {}
                for _, r in daily.iterrows():
                    code = str(r["ts_code"]); b = bmap.get(code, {})
                    quotes[code] = {"close": r["close"], "pre_close": r["pre_close"], "open": r["open"],
                                    "high": r["high"], "low": r["low"], "pct_chg": r["pct_chg"],
                                    "amount": r["amount"], "turnover_rate": b.get("turnover_rate", 0),
                                    "circ_mv": b.get("circ_mv", 0)}
                day = latest
            else:
                print(f"[rank] {latest} 尚无日线（盘前/未更新），保持 {day}")
    except Exception as e:  # noqa: BLE001
        print("[rank] Tushare latest failed: " + str(e))
    rows = []
    for code, q in quotes.items():
        m = meta.get(code) or {}
        name = str(m.get("name") or code)
        if str(m.get("delist") or "99999999") <= day:
            continue
        close = float(q.get("close") or 0)
        pre = float(q.get("pre_close") or close)
        if close <= 0:
            continue
        rows.append({
            "symbol": ("sh" if market(code) == "SH" else "sz" if market(code) == "SZ" else "bj") + code.split(".")[0],
            "code": code,
            "name": name,
            "market": market(code),
            "pool": pool_of(code),
            "price": round(close, 3),
            "change": round(close - pre, 3),
            "changePct": round(float(q.get("pct_chg") or 0), 3),
            "open": round(float(q.get("open") or 0), 3),
            "high": round(float(q.get("high") or 0), 3),
            "low": round(float(q.get("low") or 0), 3),
            "volume": None,
            "amount": round(float(q.get("amount") or 0) * 1000, 0),
            "turnoverRate": round(float(q.get("turnover_rate") or 0), 3),
            "pe": None,
            "pb": None,
            "mktcap": None,
            "nmc": round(float(q.get("circ_mv") or 0) * 10000, 0),
            "netflow": None,
        })
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "date": day,
        "source": "quant-dragon marketx + Tushare EOD",
        "rows": rows,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(rows)} rows / {day} -> {OUT} ({OUT.stat().st_size/1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
