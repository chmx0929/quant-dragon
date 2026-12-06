#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Short-window backtest for the news/舆情 scheme (2026-09~2026-11 only)."""
from __future__ import annotations

import glob
import json
import math
import pickle
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from scipy.stats import spearmanr  # noqa: E402

from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "data" / "plugin" / "quantbox_news_backtest.json"
NEWS_DIR = ROOT / "data" / "news"
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")


def num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def is_main(code):
    return code.split(".")[0].startswith(MAIN)


def metrics(curve, trades):
    total = curve[-1] / curve[0] - 1 if curve else 0
    n = len(curve)
    rets = [curve[i] / curve[i-1] - 1 for i in range(1, n) if curve[i-1] > 0]
    ann = (1 + total) ** (252 / n) - 1 if n and total > -1 else None
    mdd = min([v / max(curve[:i+1]) - 1 for i, v in enumerate(curve)] or [0])
    return {"total_pct": round(total * 100, 2), "ann_pct": round(ann * 100, 2) if ann is not None else None,
            "mdd_pct": round(mdd * 100, 2), "win_pct": round(100 * sum(1 for t in trades if t["ret"] > 0) / len(trades), 2) if trades else None,
            "mean_trade_pct": round(100 * statistics.fmean(t["ret"] for t in trades), 3) if trades else None,
            "n_trades": len(trades)}


def main() -> int:
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    days = sorted(mkt)
    day_idx = {d: i for i, d in enumerate(days)}
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    members = pickle.loads((CACHE / "ths_full_893.pkl").read_bytes())
    idx = pickle.loads(next(CACHE.glob("index_000001SH_*.pkl")).read_bytes())
    signals = {}
    ics, spreads = [], []
    used_days = []
    for path in sorted(NEWS_DIR.glob("news_2026-*.jsonl")):
        nd = path.stem.replace("news_", "").replace("-", "")
        mday = max((d for d in days if d <= nd), default="")
        if not mday or mday not in day_idx:
            continue
        i = day_idx[mday]
        if i + 4 >= len(days):
            continue
        items = []
        seen = set()
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines()[:3000]:
            try:
                d = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            key = str(d.get("dedup_key") or d.get("title") or "")
            if key in seen:
                continue
            seen.add(key)
            src = str(d.get("source") or "")
            weight = 1.5 if any(x in src for x in ("新华", "证券时报", "财联社", "中国证券报")) else 1.0
            items.append((str(d.get("title") or "") + " " + str(d.get("content") or ""),
                          num(d.get("sentiment_score")), weight))
        scores = {}
        for text, senti, weight in items:
            for theme, mem in members.items():
                if len(theme) >= 3 and theme in text:
                    s = scores.setdefault(theme, {"count": 0.0, "sentiment": 0.0, "members": mem})
                    s["count"] += weight
                    s["sentiment"] += senti * weight
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1]["count"], kv[0]))[:8]
        cand = []
        for theme, s in ranked:
            theme_score = min(s["count"] / 5, 1) * 40 + max(0, min(s["sentiment"] / max(s["count"], 1), 1)) * 20
            for code in s["members"]:
                if not is_main(code):
                    continue
                q = mkt[mday].get(code)
                if q is None:
                    continue
                pct = num(q.get("pct_chg")); amount = num(q.get("amount")) / 1e5
                score = theme_score + min(max(pct, 0) / 10, 1) * 25 + min(amount / 20, 1) * 15
                cand.append((score, code, theme, pct, amount))
        cand.sort(key=lambda x: -x[0])
        top = cand[:5]
        if top:
            signals[i] = [{"code": c, "theme": th, "signal_date": mday,
                           "amount_yuan": num(mkt[mday][c].get("amount")) * 1000}
                          for _, c, th, _, _ in top]
            used_days.append(mday)
        if len(cand) >= 10 and mday in idx and days[i+3] in idx:
            ex = []
            for score, code, _, _, _ in cand:
                q0 = mkt[mday].get(code); q3 = mkt[days[i+3]].get(code)
                if not q0 or not q3 or not q0.get("close"):
                    continue
                fwd = num(q3["close"]) / num(q0["close"]) - 1
                ex.append((score, fwd - (idx[days[i+3]] / idx[mday] - 1)))
            if len(ex) >= 10:
                rho = spearmanr([x[0] for x in ex], [x[1] for x in ex]).correlation
                if rho == rho:
                    ics.append(float(rho))
                ex.sort(key=lambda x: -x[0])
                k = min(5, len(ex) // 2)
                spreads.append(statistics.fmean(x[1] for x in ex[:k]) - statistics.fmean(x[1] for x in ex[-k:]))
    if not signals:
        out = {"ok": False, "reason": "没有可对齐的新闻/行情日"}
    else:
        start = min(signals)
        res = simulate(days, mkt, signals, ShortConfig(hold_days=3, capital=1_000_000, max_positions=3,
                                                       per_theme=10, stop_pct=EXEC_STOP_PCT,
                                                       exit_mode=EXEC_EXIT_MODE), start=start, end=len(days))
        out = {"ok": True, "period": [days[start], days[-1]], "n_news_days": len(used_days),
               **metrics(res["equity_curve"], res["trades"]),
               "top1_ic": round(statistics.fmean(ics), 4) if ics else None,
               "top_minus_bottom_pct": round(statistics.fmean(spreads) * 100, 3) if spreads else None,
               "ic_days": len(ics), "sample_short": True,
               "warnings": ["仅 2026-09~2026-11 本地新闻，样本短，不能外推；新闻→题材为关键词命中。"]}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
