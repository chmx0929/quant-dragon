# -*- coding: utf-8 -*-
"""回补历史「每日活跃题材 → 成分股」PIT 面板（kpl_list.theme，按月切分）。

为什么能替代每日积累 THS 快照
------------------------------
`ths_member` 无历史成分，只能每天存快照。但题材**活跃度与题材名**本身是历史可回补的：
开盘啦 `kpl_list` 返回每日涨停股及其 `theme` 标签，支持 start_date/end_date 区间查询。
★ 单次上限 8000 行（实测整年只覆盖 62~111 个交易日），必须**按月切分**才能拿全：
  2024-01 按月 → 22 个交易日 / 1010 行，覆盖完整。

用途：给「题材清单 / 题材热度 / 题材启动日」提供 PIT 版本，修掉当前
`ths_index` 按当前 count 选 Top40 的清单前视（1666 个概念中 504 个 2024 后才上市）。

注意语义边界：这里的成分股是**当日涨停股**，不是概念的全部成分股；
它能回答「当日哪些题材在动、龙头是谁」，不能替代完整成分表。

运行：python scripts/pit_theme_tags.py --refresh
"""
from __future__ import annotations

import argparse
import calendar
import json
import pickle
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data" / "backtest" / "cache" / "pit_theme_tags.pkl"


def month_ranges(start: str, end: str) -> list[tuple[str, str]]:
    y0, m0 = int(start[:4]), int(start[4:6])
    y1, m1 = int(end[:4]), int(end[4:6])
    out, y, m = [], y0, m0
    while (y, m) <= (y1, m1):
        # ★ 必须用真实月末：硬编码 31 会生成 20241131 这类不存在的日期
        #   （selftest 2026-11-07 抓到）。Tushare 虽容忍，但口径不该依赖接口容错。
        last = f"{y:04d}{m:02d}{calendar.monthrange(y, m)[1]:02d}"
        first = f"{y:04d}{m:02d}01"
        out.append((max(first, start), min(last, end)))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def fetch(pro, start="20240101", end="20261106") -> dict:
    """{YYYYMMDD: {题材名: set(当日该题材涨停股代码)}}；带逐月覆盖日志。"""
    panel: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    log = []
    for s, e in month_ranges(start, end):
        try:
            df = pro.kpl_list(start_date=s, end_date=e)
        except Exception as ex:  # noqa: BLE001
            log.append({"window": [s, e], "err": f"{type(ex).__name__}: {str(ex)[:80]}"})
            time.sleep(0.4)
            continue
        n = 0 if df is None else len(df)
        days = set()
        for rec in (df.to_dict("records") if n else []):
            if str(rec.get("tag") or "") != "涨停":
                continue
            day = str(rec.get("trade_date") or "")
            code = str(rec.get("ts_code") or "")
            raw = str(rec.get("theme") or "")
            if not day or not code:
                continue
            days.add(day)
            for t in raw.replace("，", "、").split("、"):
                t = t.strip()
                if t and t.lower() not in ("none", "nan", "-"):
                    panel[day][t].add(code)
                    n += 0  # 计数以原始行为准
        log.append({"window": [s, e], "rows": n, "days": len(days),
                    "hit_cap": n >= 8000})
        print(f"[tags] {s[:6]} {n} 行 / {len(days)} 日", flush=True)
        time.sleep(0.35)
    return {"panel": {d: dict(v) for d, v in panel.items()},
            "log": log, "source": "kpl_list(start_date,end_date) 按月回补",
            "window": [start, end],
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "n_days": len(panel),
            "n_edges": sum(len(v) for dd in panel.values() for v in dd.values())}


def load(pro=None, refresh=False) -> dict:
    if CACHE.exists() and not refresh:
        return pickle.loads(CACHE.read_bytes())
    if pro is None:
        import scripts.backtest_plan_portfolio as B
        pro = B.TX._pro()
    d = fetch(pro)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_bytes(pickle.dumps(d))
    CACHE.with_suffix(".pkl.vintage").write_text(d["fetched_at"], encoding="utf-8")
    return d


def coverage(d: dict) -> dict:
    """回补完整性 + 题材清单前视规模。"""
    days = sorted(d["panel"])
    all_themes = set()
    by_year: dict[str, set] = defaultdict(set)
    for day in days:
        ts = set(d["panel"][day])
        all_themes |= ts
        by_year[day[:4]] |= ts
    caps = [m for m in d["log"] if m.get("hit_cap")]
    return {"n_days": len(days), "span": [days[0], days[-1]] if days else [],
            "n_edges": d["n_edges"], "n_distinct_themes": len(all_themes),
            "by_year": {k: len(v) for k, v in sorted(by_year.items())},
            "months_at_8000_cap": len(caps),
            "n_months": len([m for m in d["log"] if "err" not in m]),
            "errors": [m for m in d["log"] if "err" in m]}


def drift(d: dict) -> dict:
    """题材清单本身的漂移/前视：PIT 每月 Top40 vs 当前 THS Top40。

    注意两套标签命名体系不同（开盘啦标签 vs 同花顺概念名），字面重合只能作**下界**；
    但「当前 Top40 里有多少题材名在 2024 年从未出现过」是硬证据。
    """
    cur40 = set(pickle.loads((CACHE.parent / "portfolio_themes_40.pkl").read_bytes()).keys())
    by_month: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    for day, themes in d["panel"].items():
        for t, codes in themes.items():
            by_month[day[:6]][t] |= codes
    monthly, prev = [], None
    for mon in sorted(by_month):
        top = sorted(by_month[mon].items(), key=lambda x: (-len(x[1]), x[0]))[:40]
        names = {t for t, _ in top}
        monthly.append({"month": mon, "overlap_with_current40": len(names & cur40),
                        "overlap_with_prev_month": len(names & prev) if prev else None,
                        "top5": [t for t, _ in top[:5]]})
        prev = names
    ever = set().union(*(set(v) for v in by_month.values()))
    y2024 = set().union(*(set(v) for m, v in by_month.items() if m.startswith("2024")))
    return {"current_ths_top40": len(cur40),
            "literal_overlap_with_pit_anytime": len(cur40 & ever),
            "literal_overlap_with_pit_2024": len(cur40 & y2024),
            "current40_absent_in_2024": sorted(cur40 - y2024)[:20],
            "n_current40_absent_in_2024": len(cur40 - y2024),
            "n_pit_distinct_2024": len(y2024),
            "monthly": monthly,
            "note": "开盘啦标签与同花顺概念命名体系不同，字面重合为下界"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--drift", action="store_true", help="输出题材清单漂移/前视统计")
    a = ap.parse_args()
    d = load(refresh=a.refresh)
    st = coverage(d)
    print(json.dumps(st, ensure_ascii=False, indent=2))
    if a.drift:
        dr = drift(d)
        print("\n[题材清单漂移] " + json.dumps(
            {k: v for k, v in dr.items() if k != "monthly"}, ensure_ascii=False, indent=2))
        print("[月度重合度] " + json.dumps(
            [{k: m[k] for k in ("month", "overlap_with_current40", "overlap_with_prev_month")}
             for m in dr["monthly"]], ensure_ascii=False))
        out = ROOT / "artifacts" / "pit_theme_drift.json"
        out.write_text(json.dumps(dr, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"结果 → {out.relative_to(ROOT)}")
    out = ROOT / "artifacts" / "pit_theme_tags_coverage.json"
    out.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
