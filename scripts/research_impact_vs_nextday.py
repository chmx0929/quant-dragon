#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检验「新闻影响力」与「次日题材涨跌」的关系（2026-11-17）。

做法：用 data/llm_impact_cache 里的逐条打分重建题材影响力（不重新调 LLM），
再取题材成分股**当日实时涨幅均值**作为次日表现，算 Spearman 相关与分组均值。
输出：data/backtest/impact_vs_nextday.json
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "llm_impact_cache"
MAP = ROOT / "data" / "theme_map" / "stock_themes_20261116.json"
OUT = ROOT / "data" / "backtest" / "impact_vs_nextday.json"


def rebuild():
    """从缓存重建 (texts, scored) 并聚合题材影响力。"""
    texts, scored = [], {}
    for p in sorted(CACHE.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        t = str(d.get("text") or "")
        item = d.get("item") or {}
        if not t or not item:
            continue
        scored[len(texts)] = item
        texts.append(t)
    from datahub.llm_impact import theme_impact
    return texts, theme_impact(scored, texts)


def theme_moves(themes):
    """题材 → 成分股当日涨幅均值（实时行情）。"""
    m = json.loads(MAP.read_text(encoding="utf-8"))
    from datahub.realtime import fetch_quotes
    out = {}
    for th in themes:
        codes = [c for c, ts in m.items() if th in ts and c.endswith((".SH", ".SZ"))][:120]
        if not codes:
            continue
        pcts = []
        for i in range(0, len(codes), 80):
            got, _ = fetch_quotes(codes[i:i + 80])
            for c, q in got.items():
                try:
                    pcts.append(float(q.get("pct_chg")))
                except (TypeError, ValueError):
                    continue
        if pcts:
            out[th] = round(sum(pcts) / len(pcts), 3)
    return out


def spearman(pairs):
    n = len(pairs)
    if n < 5:
        return None
    def ranks(xs):
        order = sorted(range(len(xs)), key=lambda i: xs[i])
        r = [0.0] * len(xs)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r
    xs = ranks([p[0] for p in pairs])
    ys = ranks([p[1] for p in pairs])
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    dx = sum((a - mx) ** 2 for a in xs) ** 0.5
    dy = sum((b - my) ** 2 for b in ys) ** 0.5
    return round(num / (dx * dy), 3) if dx and dy else None


def main():
    texts, agg = rebuild()
    print("重建题材数", len(agg), "打分条数", len(texts))
    moves = theme_moves(list(agg))
    pairs = [(agg[t]["impact"], moves[t], t, agg[t]["n"]) for t in agg if t in moves]
    pairs.sort()
    print("可配对题材", len(pairs))
    rho = spearman([(p[0], p[1]) for p in pairs])
    print("Spearman(影响力, 次日涨幅) =", rho)
    k = max(1, len(pairs) // 5)
    groups = {"最低20%": pairs[:k], "次低": pairs[k:2 * k], "中": pairs[2 * k:3 * k],
              "次高": pairs[3 * k:4 * k], "最高20%": pairs[4 * k:]}
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "n_themes": len(pairs), "spearman": rho, "groups": {}}
    for name, g in groups.items():
        if not g:
            continue
        avg = sum(p[1] for p in g) / len(g)
        avg_imp = sum(p[0] for p in g) / len(g)
        out["groups"][name] = {"n": len(g), "impact_mean": round(avg_imp, 1),
                               "nextday_pct": round(avg, 2)}
        print("  %-6s n=%3d 平均影响力 %7.1f   次日平均 %+6.2f%%" % (name, len(g), avg_imp, avg))
    out["samples"] = [{"theme": t, "impact": round(i, 2), "n": n, "nextday_pct": mv}
                      for i, mv, t, n in pairs[-8:]]
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())