"""对冻结训练赢家与生产基准的样本外日收益和已平仓胜率做配对分块自助检验。"""
import argparse
import hashlib
import json
from pathlib import Path
import pickle
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from config.fees import report_roundtrip_pct  # noqa: E402
from research.rebuild.v7_frontier import BASE, OUT, canonical, save_frozen  # noqa: E402
from scripts.v7_nav import build_nav  # noqa: E402

SEED = 20261206
REPEATS = 3000
BLOCK_DAYS = 20


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sampled_days(n):
    if n < BLOCK_DAYS:
        raise ValueError("样本外交易日不足一个区块")
    rng = np.random.default_rng(SEED)
    starts = rng.integers(0, n, size=(REPEATS, (n + BLOCK_DAYS - 1) // BLOCK_DAYS))
    indices = (starts[:, :, None] + np.arange(BLOCK_DAYS)) % n
    return indices.reshape(REPEATS, -1)[:, :n]


def day_stats(report, market, cost, holdout):
    meta = report["meta"]
    def nav_at(fee):
        return build_nav(report["trades"], market, open_positions=report["open_positions"],
                         cost_pct=fee, start=meta["start"], end=meta["end"], curve_decimals=None)

    nav = nav_at(cost)
    days = np.asarray(nav["days"])
    keep = (days >= holdout[0]) & (days <= holdout[1])
    valid_days = days[keep]
    index = {day: i for i, day in enumerate(valid_days)}
    wins = np.zeros(len(index), dtype=int)
    trades = np.zeros(len(index), dtype=int)
    for trade in report["trades"]:
        i = index.get(trade["x"])
        if i is not None:
            trades[i] += 1
            gross = float(trade["exit_px"]) / float(trade["entry_px"])
            wins[i] += int(gross * (1 - cost / 100) > 1)
    # 先在完整时间轴上算净值日收益，再截样本外，以保留首日隔夜回报。
    log_returns = np.diff(np.log(np.r_[1.0, nav["net_nav"]]))[keep]
    full_period = {}
    for name, fee, result in (("standard", cost, nav), ("plus_0_2pp", cost + 0.2, nav_at(cost + 0.2))):
        full_period[name] = {"roundtrip_cost_pct": fee, "net_cum_pct": result["net_cum_pct"],
                             "daily_net_mdd_pct": result["mdd_net_nav_pct"]}
    return valid_days, (log_returns, wins, trades), full_period


def compare(base, candidate, draws):
    lr, wins, trades = candidate
    br, bw, bt = base
    edge = lr - br
    def ratio(w, t):
        return np.divide(w, t, out=np.full(np.shape(w), np.nan, dtype=float), where=t > 0)
    def interval(observed, samples):
        finite = samples[np.isfinite(samples)]
        ci = np.percentile(finite, [2.5, 97.5]).round(4).tolist() if len(finite) else None
        return {"point": round(float(observed), 4) if np.isfinite(observed) else None,
                "percentile_ci95": ci, "valid_resamples": len(finite)}
    drawn_edge = edge[draws].sum(axis=1)
    drawn_win = ratio(wins[draws].sum(axis=1), trades[draws].sum(axis=1))
    drawn_base_win = ratio(bw[draws].sum(axis=1), bt[draws].sum(axis=1))
    return {
        "relative_terminal_wealth_pct": interval(100*np.expm1(edge.sum()), 100*np.expm1(drawn_edge)),
        "annualized_net_log_return_diff_pp": interval(100*244*edge.mean(), 100*244*drawn_edge/len(edge)),
        "closed_net_win_rate_diff_pp": interval(100*(ratio(wins.sum(), trades.sum()) - ratio(bw.sum(), bt.sum())),
                                               100*(drawn_win-drawn_base_win)),
        "candidate_closed": int(trades.sum()), "candidate_wins": int(wins.sum()),
        "baseline_closed": int(bt.sum()), "baseline_wins": int(bw.sum()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--training", type=Path, default=OUT / "training.json")
    parser.add_argument("--out", type=Path, default=OUT / "diagnostics.json")
    args = parser.parse_args()
    training = read(args.training)
    if training["through"] > "20241231" or not training["winners"]:
        raise ValueError("训练期与检验期重叠或没有冻结赢家")
    baseline = read(BASE)
    cache = Path(baseline["meta"]["cache"]).resolve()
    candidates = {name: canonical(tuple(name.split("."))) for name in sorted(set(training["winners"].values()))}
    reports = {name: read(path) for name, path in candidates.items()}
    cost = report_roundtrip_pct(baseline)
    if cost is None:
        raise ValueError("基准缺少往返费率")
    holdout = ("20250101", min("20261231", baseline["meta"]["end"]))
    for name, report in reports.items():
        meta = report["meta"]
        if (Path(meta["cache"]).resolve() != cache or report_roundtrip_pct(report) != cost
                or any(meta[k] != baseline["meta"][k] for k in ("start", "end"))
                or meta["industry_etf"]["sha256"] != baseline["meta"]["industry_etf"]["sha256"]):
            raise ValueError(f"{name} 的市场行情、行业代理、费用或全期边界不一致")
    with cache.open("rb") as f:
        market = pickle.load(f)
    days, base_stats, base_full = day_stats(baseline, market, cost, holdout)
    draws = sampled_days(len(days))
    result = {"winners": training["winners"], "training_sha256": hashlib.sha256(args.training.read_bytes()).hexdigest(),
              "holdout": [str(days[0]), str(days[-1])], "n_days": len(days), "seed": SEED,
              "block_trading_days": BLOCK_DAYS, "resamples": REPEATS, "annual_trading_days": 244,
              "method": "首日等概率、有放回的循环连续区块，截断到原窗口长度。所有策略共用交易日序列。"
                        "胜率以平仓日归属且扣足往返费用，全期净值含期末在持、按日盯市。",
              "baseline_full": base_full, "strategies": {}}
    for name, report in reports.items():
        d, stats, full = day_stats(report, market, cost, holdout)
        if not np.array_equal(d, days):
            raise ValueError(f"{name} 的交易日日历不一致")
        result["strategies"][name] = {"ledger": str(candidates[name]), "oos_paired": compare(base_stats, stats, draws),
                                      "full": full}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    save_frozen(args.out, result)
    print(args.out)


if __name__ == "__main__":
    main()
