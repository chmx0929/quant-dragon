#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材「热度→次日」关系：动量还是反转（2026-11-17）。

用 marketx 日线 + 当前成分映射，按题材算每日成分股平均涨幅，检验
  corr(今日涨幅, 次日涨幅) 的符号与分组均值 —— 回答「热度高的题材是不是次日更差」。
注意：成分用当前快照（有前视），只能看方向性。
输出：data/backtest/theme_heat_momentum.json
"""
from __future__ import annotations

import json
import pickle
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
MAP = ROOT / "data" / "theme_map" / "stock_themes_20261116.json"
IMPACT = ROOT / "data" / "backtest" / "news_impact_20261116.json"
OUT = ROOT / "data" / "backtest" / "theme_heat_momentum.json"
START = "20250101"


def main():
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = [d for d in sorted(mkt) if d >= START]
    m = json.loads(MAP.read_text(encoding="utf-8"))
    themes = [t["theme"] for t in json.loads(IMPACT.read_text(encoding="utf-8"))["top"]]
    themes += ["光刻机", "光刻胶", "创新药", "人工智能", "机器人"]
    themes = sorted(set(themes))
    series = {}
    for th in themes:
        codes = [c for c, ts in m.items() if th in ts and c.endswith((".SH", ".SZ"))][:80]
        if len(codes) < 5:
            continue
        s = []
        for d in days:
            bar = mkt.get(d) or {}
            pcts = []
            for c in codes:
                q = bar.get(c) or {}
                try:
                    pcts.append(float(q["pct_chg"]))
                except (KeyError, TypeError, ValueError):
                    continue
            s.append(sum(pcts) / len(pcts) if pcts else None)
        series[th] = s
    pairs = []
    for th, s in series.items():
        for i in range(len(s) - 1):
            if s[i] is None or s[i + 1] is None:
                continue
            pairs.append((s[i], s[i + 1]))
    if len(pairs) < 100:
        print("样本不足", len(pairs), file=sys.stderr)
        return 2
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    cov = sum((a - mx) * (b - my) for a, b in pairs)
    sx = sum((a - mx) ** 2 for a in xs) ** 0.5
    sy = sum((b - my) ** 2 for b in ys) ** 0.5
    r = cov / (sx * sy) if sx and sy else 0
    pairs.sort()
    k = len(pairs) // 5
    groups = {"最低20%": pairs[:k], "次低": pairs[k:2 * k], "中": pairs[2 * k:3 * k],
              "次高": pairs[3 * k:4 * k], "最高20%": pairs[4 * k:]}
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "window": [days[0], days[-1]], "n_pairs": len(pairs), "themes": len(series),
           "corr": round(r, 4), "groups": {}}
    print("样本 %d 个 (题材,日) 对；corr(今日涨幅, 次日涨幅) = %.4f" % (len(pairs), r))
    for name, g in groups.items():
        if not g:
            continue
        avg_prev = sum(p[0] for p in g) / len(g)
        avg_next = sum(p[1] for p in g) / len(g)
        out["groups"][name] = {"n": len(g), "today_pct": round(avg_prev, 3),
                               "next_pct": round(avg_next, 3)}
        print("  %-6s n=%5d 今日 %+6.2f%% → 次日 %+6.3f%%" % (name, len(g), avg_prev, avg_next))
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())