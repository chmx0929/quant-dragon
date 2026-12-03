#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""市场题材热度榜 + 与现有 12 题材池的对照（2026-11-16）。

目的：回答「今天全市场 700+ 概念里，哪些在涨，而我们的 12 个题材漏了什么」。

数据：
- data/plugin/quantbox_concepts.json：全部同花顺概念的当日涨跌幅（Tushare ths_daily）
- data/theme_map/stock_themes_<date>.json：股票→概念（由 build_market_themes.py 生成）
- 最新 pick 产物里的题材池（12 个）

输出：data/theme_map/market_theme_heat_<date>.json + 控制台表。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CONCEPTS = ROOT / "data" / "plugin" / "quantbox_concepts.json"
THEME_DIR = ROOT / "data" / "theme_map"
PICK_DIR = ROOT / "data" / "live"


def latest_pick_themes():
    files = sorted(p for p in PICK_DIR.glob("pick_*.json") if "intent" not in p.name)
    if not files:
        return [], None
    d = json.loads(files[-1].read_text(encoding="utf-8"))
    themes = [t.get("theme") for t in ((d.get("action") or {}).get("orders") or {}).get("themes") or []]
    return [t for t in themes if t], files[-1].name


def main():
    today = datetime.now().strftime("%Y%m%d")
    cmap = json.loads((THEME_DIR / ("stock_themes_" + today + ".json")).read_text(encoding="utf-8"))
    con = json.loads(CONCEPTS.read_text(encoding="utf-8"))
    name2code = {}
    for r in con.get("rows") or []:
        nm = str(r.get("name") or "")
        if nm:
            name2code[nm] = {"code": r.get("code"), "pct": r.get("changePct"), "n": r.get("n")}
    # 概念热度：用概念涨幅 + 覆盖股票数
    board = []
    for nm, meta in name2code.items():
        pct = meta.get("pct")
        if pct is None:
            continue
        board.append({"theme": nm, "code": meta.get("code"), "pct": round(float(pct), 2),
                      "members": int(meta.get("n") or 0)})
    board.sort(key=lambda x: -x["pct"])
    pool, pick_file = latest_pick_themes()
    top = board[:20]
    missed = [x for x in top if x["theme"] not in pool]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "date": today,
           "n_concepts": len(board), "n_stocks_in_map": len(cmap),
           "avg_concepts_per_stock": round(sum(len(v) for v in cmap.values()) / max(len(cmap), 1), 1),
           "current_pool": pool, "pick_file": pick_file,
           "top20": top, "top20_missed_by_pool": missed}
    p = THEME_DIR / ("market_theme_heat_" + today + ".json")
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("概念数", len(board), "覆盖股票", len(cmap), "平均概念/股", out["avg_concepts_per_stock"])
    print("现有题材池", len(pool), ":", "、".join(pool[:15]))
    print("今日概念涨幅 Top20（★=现有池子里没有）:")
    for x in top:
        mark = "  " if x["theme"] in pool else "★ "
        print("%s%-10s %+6.2f%%  成分 %d" % (mark, x["theme"], x["pct"], x["members"]))
    print("现有池漏掉 Top20 中的", len(missed), "个")
    print("OK", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())