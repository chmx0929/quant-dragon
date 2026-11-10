# -*- coding: utf-8 -*-
"""概念板块涨停梯队：龙头 / 中军 / 连板结构。

数据源：`kpl_list`（开盘啦，含 `theme` 概念标签与 `status` 连板状态）。
输出：`artifacts/concept_ladder.json`

口径：
- 按 `theme` 字段以 `、,，;；/|` 切分，一票可属多概念
- 每个概念：涨停家数、最高连板、龙头（最高板的股）、2 板以上家数
- 排序：最高连板 desc → 涨停家数 desc
- 只保留涨停 ≥ 2 家的概念（单票概念噪声大）
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "artifacts" / "concept_ladder.json"

_SPLIT = re.compile(r"[、,，;；/|]")


def _boards(status: str) -> int:
    """'首板' -> 1, '2连板' -> 2, '3天2板' -> 2"""
    s = str(status or "")
    m = re.search(r"(\d+)\s*连板", s)
    if m:
        return int(m.group(1))
    m = re.search(r"\d+\s*天\s*(\d+)\s*板", s)
    if m:
        return int(m.group(1))
    return 1 if "首板" in s else 0


def main() -> int:
    import scripts.backtest_plan_portfolio as BP
    pro = BP.TX._pro()
    k = pro.kpl_list(trade_date="20261109")
    if k is None or not len(k):
        # 当日未出，回退上一个交易日
        cal = pro.trade_cal(exchange="SSE", end_date="20261109", is_open="1")
        days = sorted(str(d) for d in cal["cal_date"])[-2:]
        for d in reversed(days):
            k = pro.kpl_list(trade_date=d)
            if k is not None and len(k):
                break
    if k is None or not len(k):
        print("[ladder] 无涨停原因数据", file=sys.stderr)
        return 2

    agg: dict[str, dict] = defaultdict(lambda: {"n": 0, "max_b": 0, "leader": "", "ge2": 0})
    for _, r in k.iterrows():
        b = _boards(r.get("status"))
        if b <= 0:
            continue
        for th in {x.strip() for x in _SPLIT.split(str(r.get("theme") or "")) if x.strip()}:
            a = agg[th]
            a["n"] += 1
            if b >= 2:
                a["ge2"] += 1
            if b > a["max_b"]:
                a["max_b"] = b
                a["leader"] = str(r.get("name") or "")

    rows = [{"theme": t, **v} for t, v in agg.items() if v["n"] >= 2]
    rows.sort(key=lambda x: (-x["max_b"], -x["n"]))
    top = rows[:8]

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"date": str(k.iloc[0]["trade_date"]), "top": top},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    for x in top[:5]:
        print(f"{x['theme']}  涨停{x['n']}家  最高{x['max_b']}板  龙头{x['leader']}  2板+{x['ge2']}家")
    print(f"[ladder] → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
