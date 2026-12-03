#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取同花顺概念指数日线（用于概念层板块判断）。

选概念：在 ths_narrow_739 成员表里，成员数 >= 15 的概念，取前 60 个（按成员数）。
输出：data/ths/concept_daily.pkl {name: {code, dates, close, pct, amount}}
"""
from __future__ import annotations
import pickle, sys, time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "ths"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    mem = pickle.loads((ROOT / "data" / "backtest" / "cache" / "ths_narrow_739.pkl").read_bytes())
    try:
        idx = pro.ths_index()
        time.sleep(0.1)
    except Exception as e:  # noqa: BLE001
        print("ths_index 失败", type(e).__name__, str(e)[:120])
        return 2
    name2code = {}
    for _, r in idx.iterrows():
        nm = str(r.get("name") or "")
        code = str(r.get("ts_code") or "")
        if nm and code:
            name2code.setdefault(nm, code)
    import os
    from config import v7 as _V7
    # 默认抓全部（0=不限），最低成员数取 config/v7 的口径，避免"刷新后只剩 60 个概念"
    _top = int(os.environ.get("CONCEPT_TOP", "0"))
    _min_mem = int(os.environ.get("CONCEPT_MIN_MEMBERS", str(_V7.CONCEPT_POOL_MIN_MEMBERS)))
    cands = [(nm, name2code[nm], len(cs)) for nm, cs in mem.items()
             if nm in name2code and len(cs) >= _min_mem]
    cands.sort(key=lambda x: -x[2])
    if _top > 0:
        cands = cands[:_top]
    print(f"[concepts] {len(cands)} 个", flush=True)
    out = {}
    for nm, code, n in cands:
        try:
            _end = datetime.now().strftime("%Y%m%d")
            df = pro.ths_daily(ts_code=code, start_date="20220104", end_date=_end)
            time.sleep(0.08)
        except Exception as e:  # noqa: BLE001
            print(f"  {nm} 失败 {type(e).__name__}", flush=True)
            continue
        if df is None or len(df) < 100:
            continue
        df = df.sort_values("trade_date")
        out[nm] = {"code": code, "members": n,
                    "dates": [str(x) for x in df["trade_date"]],
                    "close": [float(x) for x in df["close"]],
                    "pct": [float(x) for x in df["pct_chg"]] if "pct_chg" in df.columns else [],
                    "amount": [float(x or 0) for x in df["amount"]] if "amount" in df.columns else []}
    (OUT / "concept_daily.pkl").write_bytes(pickle.dumps(out))
    print(f"[done] {len(out)} 个概念", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
