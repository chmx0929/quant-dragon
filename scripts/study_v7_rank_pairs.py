"""同一信号日、同一行业内配对比较合格候选；未来收益只用于事后评价。"""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import pickle
from statistics import mean, median
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from config import v7  # noqa: E402
from engine.v7_execution import PriceScale, trade_price  # noqa: E402
from engine.v7_limits import DailyPriceBounds  # noqa: E402
from engine.v7_universe import eligible, load_master, stock_name  # noqa: E402


def buy_leg(master, bounds, scale, code, day, row, previous_close):
    """按默认回测处理买入日资格、开盘停牌、官方限价及高开放弃线。"""
    result = {"code": code, "day": day, "opening_qfq": (row or {}).get("open"),
              "signal_close_qfq": previous_close, "abort_open_above_qfq": previous_close *
              (1 + v7.ABORT_OPEN_GAP_PCT / 100)}
    if not eligible(master, code, day):
        return dict(result, reason="ineligible_security")
    quote = bounds.quote(code, day, row)
    if not quote:
        if (day, code) in bounds.halted:
            reason = "suspended_at_open"
        elif (day, code) in bounds.missing:
            reason = "missing_price_bounds"
        else:
            reason = "missing_open_quote"
        return dict(result, reason=reason)
    factor = scale(code, day)
    px = trade_price(quote, side="buy", code=code, date=day,
                     name=stock_name(master, code, day), scale=factor)
    result.update(official_up_limit_raw=quote.get("up_limit"), price_scale=factor,
                  no_price_limit=bool(quote.get("no_price_limit")))
    if px is None:
        limit = result["official_up_limit_raw"]
        opening = result["opening_qfq"]
        reason = ("limit_up_at_open" if opening and limit and opening >= limit * factor - 1e-8
                  else "unfillable_open")
    elif px >= result["abort_open_above_qfq"]:
        reason = "open_gap"
    else:
        reason = "filled"
    return dict(result, reason=reason)


def compare(cache, end, industry_etf_cache=None):
    # 解除账户容量对市场信号的截断；下游只读取市场候选，不使用多仓模拟收益。
    with tempfile.TemporaryDirectory(prefix="v7_rank_") as tmp:
        dump = Path(tmp) / "candidates.json"
        args = {**v7.as_backtest_args(), "max_pos": 99999, "max_per_sec": 99999}
        cmd = [sys.executable, "-X", "utf8", str(ROOT / "research/rebuild/topdown_v9.py"), "--end", end,
               "--cache", str(cache), "--out", str(Path(tmp) / "run.json"), "--dump-cands", str(dump)]
        if industry_etf_cache is not None:
            cmd.extend(["--industry-etf-cache", str(industry_etf_cache)])
        for key, value in args.items():
            cmd.extend(["--" + key.replace("_", "-"), str(value)])
        subprocess.run(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
        pairs = json.loads(dump.read_text(encoding="utf8"))
    with cache.open("rb") as f:
        mkt = pickle.load(f)
    with (ROOT / "research/selection_lab/industry_map.pkl").open("rb") as f:
        sectors = pickle.load(f)
    master = load_master(end)
    bounds = DailyPriceBounds(v7.HISTORY_START, end)
    scale = PriceScale(cache, ROOT / "data/adj/adj_factor.pkl")
    days = sorted(d for d in mkt if d <= end)
    index = {d: i for i, d in enumerate(days)}
    groups = defaultdict(set)
    for day, code in pairs:
        groups[day, sectors[code]].add(code)  # dump 同时包含 top1 标记，按股票去重
    rows, exclusions = [], []
    multiple = tied = skipped = 0
    for (sig, sector), codes in sorted(groups.items()):
        if len(codes) < 2:
            continue
        multiple += 1
        ranked = sorted(codes, key=lambda c: (mkt[sig][c]["pct_chg"], c))
        weak, strong = ranked[0], ranked[-1]
        if mkt[sig][weak]["pct_chg"] == mkt[sig][strong]["pct_chg"]:
            tied += 1
            exclusions.append({"date": sig, "sector": sector, "candidates": ranked, "reason": "equal_gain_tie"})
            continue
        i = index[sig] + 1
        buy = days[i]
        legs = [buy_leg(master, bounds, scale, c, buy, mkt[buy].get(c), mkt[sig][c]["close"])
                for c in (weak, strong)]
        row = {"date": sig, "sector": sector, "weak": weak, "strong": strong,
               "candidates": ranked, "legs": legs}
        if any(leg["reason"] != "filled" for leg in legs):
            skipped += 1
            exclusions.append(row)
            continue
        opening = [leg["opening_qfq"] for leg in legs]
        for horizon in (1, 3, 5):
            if i + horizon >= len(days):
                continue
            future = mkt[days[i + horizon]]
            px = [(future.get(c) or {}).get("open") for c in (weak, strong)]
            if all(x and math.isfinite(x) for x in px):
                # 两股相对同一行业基准的超额收益之差等于两股收益之差。
                row[str(horizon)] = 100 * (px[0] / opening[0] - px[1] / opening[1])
        rows.append(row)
    summary = {}
    for period in ["all", *sorted({r["date"][:4] for r in rows})]:
        result = {}
        sample = [r for r in rows if period == "all" or r["date"][:4] == period]
        for h in ("1", "3", "5"):
            values = [r[h] for r in sample if h in r]
            result[h] = {"n": len(values), "mean_spread_pp": round(mean(values), 4) if values else None,
                         "median_spread_pp": round(median(values), 4) if values else None,
                         "weak_wins": sum(v > 0 for v in values)}
        summary[period] = result
    etf_path = industry_etf_cache or ROOT / "data/etf/industry_etf.pkl"
    return {"end": end, "cache": str(cache), "industry_etf_cache": str(etf_path),
            "industry_etf_sha256": hashlib.sha256(etf_path.read_bytes()).hexdigest(),
            "multi_candidate_sector_days": multiple,
            "signal_candidates": sum(map(len, groups.values())), "signal_sector_days": len(groups),
            "signal_groups": [{"date": d, "sector": s, "codes": sorted(codes)}
                              for (d, s), codes in sorted(groups.items())],
            "equal_gain_ties": tied, "entry_pair_ineligible": skipped, "exclusions": exclusions,
            "official_bounds": {"matching_attempts": bounds.official, "missing": sorted(bounds.missing),
                                "halted_at_open": sorted(bounds.halted)},
            "measurement": "同日同行业最低/最高涨幅，从次开到第1/3/5个后续开盘的收益差；退出价是行情观测，非委托撮合。并列按代码；以板块日等权。",
            "summary": summary, "pairs": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", required=True)
    parser.add_argument("--cache", type=Path, default=ROOT / "data/backtest/cache/marketx_live.pkl")
    parser.add_argument("--industry-etf-cache", type=Path, help="覆盖行业 ETF 行情，以同一文件重放所有候选")
    parser.add_argument("--out", type=Path, default=ROOT / "reports/v7_rank_pairs.json")
    args = parser.parse_args()
    result = compare(args.cache.resolve(), args.end,
                     args.industry_etf_cache.resolve() if args.industry_etf_cache else None)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print(result["summary"]["all"])
