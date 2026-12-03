#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取申万一级行业：成员（index_member_all）+ 日线（sw_daily），供板块层使用。"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "sw"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    cls = pro.index_classify(level="L1", src="SW2021")
    codes = [(str(r["index_code"]), str(r["industry_name"])) for _, r in cls.iterrows()]
    print(f"[L1] {len(codes)} industries", flush=True)
    members = {}
    for code, name in codes:
        try:
            df = pro.index_member_all(l1_code=code)
            time.sleep(0.1)
        except Exception as e:  # noqa: BLE001
            print(f"  {code} member 失败 {type(e).__name__}", flush=True)
            continue
        cur = [str(r["ts_code"]) for _, r in df.iterrows() if str(r.get("is_new")) == "Y"]
        if cur:
            members[code] = {"name": name, "codes": cur}
        print(f"  {name} {len(cur)} 只", flush=True)
    (OUT / "sw_l1_members.pkl").write_bytes(pickle.dumps(members))
    daily = {}
    for code, name in codes:
        try:
            df = pro.sw_daily(ts_code=code, start_date="20220104", end_date="20261127")
            time.sleep(0.1)
        except Exception as e:  # noqa: BLE001
            print(f"  {code} daily 失败 {type(e).__name__}", flush=True)
            continue
        if df is None or len(df) == 0:
            continue
        df = df.sort_values("trade_date")
        daily[code] = {
            "name": name,
            "dates": [str(x) for x in df["trade_date"]],
            "close": [float(x) for x in df["close"]],
            "pct": [float(x) for x in df["pct_change"]],
            "amount": [float(x or 0) for x in df["amount"]],
        }
    (OUT / "sw_l1_daily.pkl").write_bytes(pickle.dumps(daily))
    print(f"[done] members {len(members)} daily {len(daily)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
