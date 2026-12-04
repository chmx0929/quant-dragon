# -*- coding: utf-8 -*-
"""把 THS 全量数据整理成回测可用的概念池（N 概念 + TH 主题 + S 特色）。

输出 data/backtest/cache/ths_pool_<type>.pkl：
  {"concepts": {name: [codes]}, "daily": {name: {"dates": [...], "close": [...], "pct": [...]}}}
"""
from __future__ import annotations
import pickle, sys
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
THS = ROOT / "data" / "ths"
CACHE = ROOT / "data" / "backtest" / "cache"


def main() -> int:
    idx = pickle.loads((THS / "ths_index.pkl").read_bytes())
    daily = pickle.loads((THS / "idx_daily.pkl").read_bytes())
    mem = pickle.loads((THS / "member_all.pkl").read_bytes())
    meta = {x["ts_code"]: x for x in idx}
    for typ in ("N", "TH", "S", "I"):
        concepts, series = {}, {}
        for code in meta:
            if meta[code]["type"] != typ:
                continue
            rows = daily.get(code) or {}
            cs = mem.get(code) or []
            if not rows or not cs:
                continue
            name = meta[code]["name"]
            concepts[name] = cs
            ds = sorted(rows)
            series[name] = {"code": code,
                            "dates": ds,
                            "close": [rows[d]["close"] for d in ds],
                            "pct": [rows[d]["pct_chg"] for d in ds]}
        out = CACHE / f"ths_pool_{typ.lower()}.pkl"
        out.write_bytes(pickle.dumps({"concepts": concepts, "daily": series}))
        print(f"[{typ}] 概念 {len(concepts)} 个 → {out.name} ({out.stat().st_size/1048576:.1f}MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
