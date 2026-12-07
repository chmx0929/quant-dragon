"""按策略净值的交易区间计算上证价格指数收益、策略净收益与算术超额。"""
from __future__ import annotations

from collections import defaultdict
import json
from math import isfinite
from pathlib import Path
import pickle
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config.fees import report_roundtrip_pct  # noqa: E402


def benchmark_returns(days, sse):
    """首段从区间首日收盘起算，以后各年承接上一年末收盘。"""
    if not days or days != sorted(set(days)):
        raise ValueError("策略交易日必须有序且唯一")
    first = days[0]
    year_end = {day[:4]: day for day in days}

    def close(day):
        value = (sse.get(day) or {}).get("close")
        if value is None or not isfinite(value) or value <= 0:
            raise ValueError(f"{day} 缺少有效上证收盘，无法作同期对照")
        return float(value)

    initial = previous = close(first)
    by_year = {}
    for year, end in year_end.items():
        last = close(end)
        by_year[year] = (last / previous - 1) * 100
        previous = last
    return by_year, (previous / initial - 1) * 100, year_end


def make_report(base, nav, sse):
    days = nav["days"]
    if base["last_date"] != days[-1] or base["meta"]["start"] > days[0]:
        raise ValueError("基准与日净值区间不一致")
    by_year, total, year_end = benchmark_returns(days, sse)
    cost = report_roundtrip_pct(base)
    if cost is None:
        raise ValueError("基准缺少往返成交成本")
    stats = defaultdict(list)
    for trade in base["trades"]:
        stats[trade["x"][:4]].append(trade["exit_px"] / trade["entry_px"])
    rows = []
    for year, bench in by_year.items():
        factors = stats[year]
        n = len(factors)
        net = nav["net_by_year_pct"][year]
        rows.append({"year": year, "n": n,
                     "win_gross_pct": round(100 * sum(f > 1 for f in factors) / n, 1) if n else None,
                     "win_net_pct": round(100 * sum(f * (1 - cost/100) > 1 for f in factors) / n, 1) if n else None,
                     "strat_net_pct": net, "bench_pct": round(bench, 2), "excess_pp": round(net - bench, 2)})
    return {"start": days[0], "end": days[-1], "rows": rows, "bench_total_pct": round(total, 2),
            "strat_nav_net_pct": nav["net_cum_pct"], "excess_pp": round(nav["net_cum_pct"] - total, 2),
            "cost_pct": cost, "bench_year_end": year_end}


def main():
    reports = ROOT / "reports"
    base = json.loads((reports / "v7_base_latest.json").read_text(encoding="utf-8"))
    nav = json.loads((reports / "v7_nav.json").read_text(encoding="utf-8"))
    with (ROOT / "data/index/sse_daily.pkl").open("rb") as stream:
        report = make_report(base, nav, pickle.load(stream))
    payload = json.dumps(report, ensure_ascii=False, indent=1)
    (reports / "v7_annual_vs_sse.json").write_text(payload, encoding="utf-8")
    print(payload)


if __name__ == "__main__":
    main()
