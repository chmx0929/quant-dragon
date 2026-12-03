#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Snapshot the four headline indices from Tushare for QuantBox's offline fallback."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tushare as ts  # noqa: E402
from config.settings import tushare_token  # noqa: E402

OUT = ROOT / "data" / "plugin" / "quantbox_indices.json"
CODES = [("000001.SH", "sh000001", "上证指数", "SH"), ("399001.SZ", "sz399001", "深证成指", "SZ"),
         ("399006.SZ", "sz399006", "创业板指", "SZ"), ("000688.SH", "sh000688", "科创50", "SH")]


def main() -> int:
    pro = ts.pro_api(tushare_token())
    out = []
    for ts_code, code, name, market in CODES:
        df = pro.index_daily(ts_code=ts_code, start_date="20260101", end_date="20261231")
        if df is None or len(df) == 0:
            continue
        r = df.sort_values("trade_date").iloc[-1].to_dict()
        out.append({
            "code": code, "name": name, "market": market,
            "price": round(float(r["close"]), 2), "prevClose": round(float(r["pre_close"]), 2),
            "open": round(float(r["open"]), 2), "high": round(float(r["high"]), 2),
            "low": round(float(r["low"]), 2), "change": round(float(r["change"]), 2),
            "changePct": round(float(r["pct_chg"]), 2),
            "volume": float(r.get("vol") or 0), "amount": round(float(r.get("amount") or 0) / 10, 0),
            "time": str(r["trade_date"]) + "150000", "turnoverRate": None, "pe": None, "pb": None,
            "amplitude": round((float(r["high"]) - float(r["low"])) / float(r["pre_close"]) * 100, 2) if float(r["pre_close"]) else None,
            "limitUp": -1, "limitDown": -1, "volumeRatio": None,
        })
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"),
                               "source": "tushare index_daily", "indices": out}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(out)} indices -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
