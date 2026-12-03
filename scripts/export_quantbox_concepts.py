#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the THS concept-board supplement for QuantBox's 板块榜.

Eastmoney's m:90+t:3 list has only ~172 concepts; THS has ~1,800 A-share
concepts. Tushare ths_index + ths_daily give the names and daily change in two
calls, so the panel can show the missing concepts (CPO/PCB/MLCC/…).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tushare as ts  # noqa: E402
from config.settings import tushare_token  # noqa: E402

OUT = ROOT / "data" / "plugin" / "quantbox_concepts.json"
ALIASES = {
    "CPO": "共封装光学(CPO)",
    "复合铜板": "PET铜箔",
    "光通信": "光纤概念",
    "风沙治理": "环境治理",
    "CXO": "CRO概念",
    "免疫治疗": "细胞免疫治疗",
}
SKIP = ("指数", "样本股", "成份股", "重仓", "融资融券", "ETF", "基金", "超大盘",
        "含H股", "含B股", "GDR", "国企", "市指数", "行业指数", "A股)", "Ⅲ", "Ⅳ")


def main() -> int:
    pro = ts.pro_api(tushare_token())
    idx = pro.ths_index()
    idx = idx[(idx["exchange"] == "A") & (idx["type"].isin(["N", "I"]))]
    today = datetime.now().strftime("%Y%m%d")
    cal = pro.trade_cal(exchange="SSE", is_open="1", start_date="20260101", end_date=today)
    latest_date = str(cal["cal_date"].max()) if cal is not None and len(cal) else today
    latest = pro.ths_daily(trade_date=latest_date)
    if latest is None or len(latest) == 0:
        # THS 日线通常在 19:30 后才更新；不要用 0 行覆盖上一交易日快照。
        for d in sorted(cal["cal_date"].astype(str).tolist(), reverse=True):
            if d >= latest_date:
                continue
            latest = pro.ths_daily(trade_date=d)
            if latest is not None and len(latest) > 0:
                latest_date = d
                print(f"[concepts] {latest_date} 当日未更新，回退最近可用日", file=sys.stderr)
                break
    if latest is None or len(latest) == 0:
        print("[concepts] no THS daily rows; keep existing snapshot", file=sys.stderr)
        return 2
    daily = {str(r["ts_code"]): r for _, r in latest.iterrows()}
    rows = []
    seen = set()
    # Prefer concept (N) rows, larger membership, then name.
    order = idx.assign(_t=idx["type"].map({"N": 0, "I": 1})).sort_values(["_t", "count"], ascending=[True, False])
    for _, r in order.iterrows():
        name = str(r["name"])
        if name in seen or any(s in name for s in SKIP):
            continue
        code = str(r["ts_code"])
        d = daily.get(code)
        if d is None:
            continue
        seen.add(name)
        rows.append({
            "code": code, "name": name, "index": None,
            "changePct": round(float(d["pct_change"]), 3),
            "netInflow": None, "netInflowPct": None,
            "upCount": None, "downCount": None,
            "leader": "", "leaderChangePct": None,
            "n": int(r["count"] or 0), "source": "tushare-ths",
        })
    by_name = {r["name"]: r for r in rows}
    for alias, target in ALIASES.items():
        base = by_name.get(target)
        if base is None:
            continue
        r = dict(base)
        r.update({"code": "alias:" + alias, "name": alias, "aliasOf": target})
        rows.append(r)
    rows.sort(key=lambda r: (-(r["changePct"] or -9e9), r["name"]))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"),
                               "trade_date": latest_date, "source": "Tushare ths_index + ths_daily",
                               "rows": rows}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(rows)} rows -> {OUT} ({OUT.stat().st_size/1e6:.2f} MB)")
    for t in ("CPO", "PCB", "MLCC", "复合铜板", "苹果", "英伟达", "培育钻石", "光通信",
              "BC电池", "风沙治理", "先进封装", "玻璃基板", "免疫治疗", "CXO", "创新药"):
        hit = next((r for r in rows if r["name"] == t or t in r["name"]), None)
        print(t, "->", hit["name"] if hit else "MISSING", hit["changePct"] if hit else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
