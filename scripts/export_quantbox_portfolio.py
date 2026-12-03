#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Combine the five QuantBox schemes into a 3-slot daily portfolio."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "plugin" / "quantbox_schemes.json"
OUT = ROOT / "data" / "plugin" / "quantbox_portfolio.json"
#: 方案权重。大佬经验=0.8：评分卡未通过独立回测前，不让它压过已验证口径。
#: 大佬三族按风格分开计权：价值族权重最高（PIT 质量），趋势族次之，情绪族最低。
WEIGHTS = {"low_absorb": 1.0, "chase": 1.0, "limit_board": 0.9, "news": 0.8,
           "masters_value": 0.9, "masters_trend": 0.8, "masters_emotion": 0.7,
           "local_system": 1.0}


def main() -> int:
    data = json.loads(SRC.read_text(encoding="utf-8"))
    latest = data.get("market_date") or ""
    by_code = {}
    for key, scheme in (data.get("schemes") or {}).items():
        for p in scheme.get("picks") or []:
            code = p.get("code")
            if not code:
                continue
            score = float(p.get("score") or 0) * WEIGHTS.get(key, 1.0)
            row = {"code": code, "name": p.get("name") or "", "theme": p.get("theme") or "",
                   "scheme": scheme.get("label") or key, "score": round(score, 1),
                   "rank_reason": p.get("rank_reason") or ""}
            old = by_code.get(code)
            if old is None or row["score"] > old["score"]:
                by_code[code] = row
    rows = sorted(by_code.values(), key=lambda r: -r["score"])
    picks = []
    themes = set()
    for r in rows:
        theme = r.get("theme") or r["code"]
        if theme in themes:
            continue
        themes.add(theme)
        picks.append(r)
        if len(picks) >= 3:
            break
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "date": latest,
           "target_trade_date": data.get("target_trade_date") or "",
           "slots": 3, "picks": picks, "source": "八方案合并/去重/同题材最多1只"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
