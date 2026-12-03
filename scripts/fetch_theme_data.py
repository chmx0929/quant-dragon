#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取精选主题的 ETF 日线 + 成分股（概念成员），供主题层回测使用。

输入：data/etf/theme_etf_candidates.json
输出：data/etf/theme_data.pkl {theme: {etf, etf_name, dates, close, members:[codes]}}
"""
from __future__ import annotations
import json, pickle, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "etf" / "theme_data.pkl"
CAND = ROOT / "data" / "etf" / "theme_etf_candidates.json"


def main() -> int:
    cand = json.loads(CAND.read_text(encoding="utf-8"))
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    narrow = pickle.loads((ROOT / "data" / "backtest" / "cache" / "ths_narrow_739.pkl").read_bytes())
    out = {}
    for theme, v in cand.items():
        etf_code = v.get("etf")
        conc = v.get("concept")
        if not etf_code:
            continue
        try:
            df = pro.fund_daily(ts_code=etf_code, start_date="20220104", end_date="20261201")
            time.sleep(0.08)
        except Exception as e:  # noqa: BLE001
            print(f"  {theme} ETF 失败 {type(e).__name__}", flush=True)
            continue
        if df is None or len(df) < 200:
            continue
        df = df.sort_values("trade_date")
        members = list(narrow.get(v.get("concept_name") or "", []))
        if not members and conc:
            try:
                md = pro.ths_member(ts_code=conc)
                time.sleep(0.08)
                members = [str(r["con_code"]) for _, r in md.iterrows()] if md is not None else []
            except Exception:  # noqa: BLE001
                members = []
        out[theme] = {"etf": etf_code, "etf_name": v.get("etf_name"),
                      "dates": [str(x) for x in df["trade_date"]],
                      "close": [float(x) for x in df["close"]],
                      "pct": [float(x) for x in df["pct_chg"]],
                      "members": members}
        print(f"{theme}: ETF {len(df)} 天 | 成分 {len(members)} 只", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(pickle.dumps(out))
    print(f"[done] {len(out)} 个主题", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
