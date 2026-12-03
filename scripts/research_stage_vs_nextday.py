#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检验「题材阶段标签」是否预示次日表现（2026-11-17）。

数据：data/live/pick_*.json 里每个题材的 stage_cn（每日约 15 个题材），
      用 marketx 日线 + 当前成分映射算「次日成分股平均涨幅」。
注意：样本只有 11-09 起的几个交易日，结论只能作方向性参考。
输出：data/backtest/stage_vs_nextday.json
"""
from __future__ import annotations

import json
import pickle
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
MAP = ROOT / "data" / "theme_map" / "stock_themes_20261116.json"
PICK = ROOT / "data" / "live"
OUT = ROOT / "data" / "backtest" / "stage_vs_nextday.json"


def main():
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(mkt)
    idx = {d: i for i, d in enumerate(days)}
    m = json.loads(MAP.read_text(encoding="utf-8"))
    rows = []
    seen = set()
    for f in sorted(PICK.glob("pick_*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        as_of = str(d.get("as_of") or "")
        moments = str(((d.get("regime") or {}).get("moment")) or "")
        if moments != "preopen" or as_of not in idx:
            continue
        j = idx[as_of]
        if j + 1 >= len(days):
            continue
        nxt = days[j + 1]
        for t in ((d.get("action") or {}).get("orders") or {}).get("themes") or []:
            th = str(t.get("theme") or "")
            st = str(t.get("stage_cn") or "")
            if not th or not st:
                continue
            key = (as_of, th)
            if key in seen:
                continue
            seen.add(key)
            codes = [c for c, ts in m.items() if th in ts and c.endswith((".SH", ".SZ"))][:100]
            pcts = []
            for c in codes:
                a = (mkt.get(as_of) or {}).get(c) or {}
                b = (mkt.get(nxt) or {}).get(c) or {}
                try:
                    pcts.append((float(b["open"]) / float(a["close"]) - 1) * 100)
                except (KeyError, TypeError, ValueError):
                    continue
            if len(pcts) >= 5:
                rows.append({"as_of": as_of, "theme": th, "stage": st,
                             "next_pct": round(sum(pcts) / len(pcts), 3), "n": len(pcts)})
    by = {}
    for r in rows:
        by.setdefault(r["stage"], []).append(r["next_pct"])
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "n": len(rows), "stages": {}}
    print("样本", len(rows), "个 (stage, 次日)")
    for st, rr in sorted(by.items(), key=lambda kv: -len(kv[1])):
        avg = sum(rr) / len(rr)
        hit = sum(1 for x in rr if x > 0) / len(rr) * 100
        out["stages"][st] = {"n": len(rr), "next_pct": round(avg, 3), "up_pct": round(hit, 1)}
        print("  %-6s n=%3d 次日开盘涨幅均值 %+6.2f%%  上涨占比 %5.1f%%" % (st, len(rr), avg, hit))
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())