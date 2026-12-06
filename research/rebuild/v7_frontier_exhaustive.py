"""Cross every registered entry threshold independently; report endpoint maxima without reselecting the live rule."""
import argparse
from collections import Counter
import gzip
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import pickle
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from research.rebuild import v7_frontier as study  # noqa: E402
from scripts.v7_nav import build_nav  # noqa: E402

LEVELS = {"pct_b": (5.5, 6, 6.5), "vol_b": (1.1, 1.2, 1.3), "tail30_max": (.75, .95, 1.15),
          "min_amt": (75e6, 100e6, 125e6), "min_limit_up": (30, 35, 40, 45, 50),
          "min_sec_ret5": (2, 2.5, 3, 3.5, 4), "sent_min": (30, 35, 40)}
SUMMARY = study.OUT / "exhaustive.json"
TABLE = study.OUT / "exhaustive.jsonl.gz"


def contribution(lot, end, market, days, net_factor):
    if lot["d"] > end:
        return 0., 0, 0
    if lot.get("x", "99999999") <= end:
        factor = lot["exit_px"] / lot["entry_px"] * net_factor
        return math.log(factor), 1, int(factor > 1)
    for d in reversed(days):
        if d > end:
            continue
        if d < lot["d"]:
            break
        px = (market[d].get(lot["c"]) or {}).get("close")
        if px is not None and math.isfinite(px) and px > 0:
            return math.log(px / lot["entry_px"] * math.sqrt(net_factor)), 0, 0
    return math.log(math.sqrt(net_factor)), 0, 0


def aggregate(terms, selected):
    net_log, n, wins = 0., 0, 0
    for lot in selected:
        profit, closed, won = terms[id(lot)]
        net_log += profit
        n += closed
        wins += won
    return {"net": round(100 * math.expm1(net_log), 4), "n": n, "wins": wins, "win": round(100*wins/n, 4)}


def pack(params, sell):
    return tuple(params[k] for k in LEVELS) + (sell,)


def scan():
    base, _, outcomes = study.load_study()
    original = study.read(study.OUT / "results.json")
    initial = {}
    params = base["meta"]["params"]
    for name, stats in original["results"].items():
        key = name.split(".")
        initial[pack(params | study.overrides(key), key[2])] = stats
    rows = study.read(study.OUT / "lots/base.json")["rows"]
    with Path(base["meta"]["cache"]).open("rb") as f:
        market = pickle.load(f)
    days = sorted(market)
    cost = study.report_roundtrip_pct(base)
    cutoffs = {"train": study.TRAIN_END, "full": base["meta"]["end"]}
    terms = {p: {id(lot): contribution(lot, end, market, days, 1-cost/100)
                 for table in outcomes.values() for lot in table.values()} for p, end in cutoffs.items()}
    best, minimums = {}, {}
    baseline = original["results"][study.name_of(study.CONTROL)]
    counts = Counter()
    for period in cutoffs:
        minimums[period] = math.ceil(baseline[period]["n"] * 2 / 3)
    filename = TABLE.with_suffix(f".{os.getpid()}.tmp.gz")
    with gzip.open(filename, "wt", encoding="utf8") as out:
        for values in itertools.product(*LEVELS.values()):
            entry = dict(zip(LEVELS, values, strict=True))
            orders = study.day_orders(rows, entry)
            for x, table in outcomes.items():
                closed, opened = study.replay(orders, table)
                selected = closed + opened
                scores = {p: aggregate(t, selected) for p, t in terms.items()}
                config = {k: v for k, v in (entry | study.EXIT[x]).items() if params[k] != v}
                item = {"levels": values, "exit": x, **scores}
                out.write(json.dumps(item, separators=(",", ":")) + "\n")
                counts["enumerated"] += 1
                known = initial.get((*values, x))
                if known:
                    for p, score in scores.items():
                        if score != {k: known[p][k] for k in score}:
                            raise ValueError(f"端点净值与正式日盯市不一致 {values} {x} {p}: {score} {known[p]}")
                    counts["verified_initial"] += 1
                for p, score in scores.items():
                    if score["n"] < minimums[p]:
                        counts[f"{p}_below_sample"] += 1
                    for objective, other in (("net","win"), ("win","net")):
                        label = f"{p}_{objective}"
                        rank = (-score[objective], -score[other], len(config), values, x)
                        if label not in best or rank < best[label][0]:
                            best[label] = rank, {**item, "overrides": config}
    if counts["enumerated"] != math.prod(map(len, LEVELS.values()))*len(study.EXIT) or counts["verified_initial"] != 1331:
        raise ValueError(f"网格覆盖不完整 {counts}")
    try:
        os.link(filename, TABLE)
    except FileExistsError:
        with gzip.open(filename, "rb") as fresh, gzip.open(TABLE, "rb") as archived:
            if hashlib.file_digest(fresh, "sha256").digest() != hashlib.file_digest(archived, "sha256").digest():
                raise ValueError("新枚举与冻结的逐组合数据不同")
    finally:
        filename.unlink(missing_ok=True)
    # Confirm the four maxima using the original daily NAV function, including drawdowns and cross-year positions.
    leaders = {}
    for label, (_, item) in best.items():
        e = dict(zip(LEVELS, item["levels"], strict=True))
        closed, opened = study.replay(study.day_orders(rows, e), outcomes[item["exit"]])
        nav = build_nav(closed, market, open_positions=opened, cost_pct=cost,
                        start=base["meta"]["start"], end=cutoffs["full"], curve_decimals=None)
        stats = study.periods(nav, closed, cost, {"full": (days[0], cutoffs["full"]),
                             "train": (days[0], cutoffs["train"]), "2025": ("20250101","20251231"),
                             "2026": ("20260101",cutoffs["full"])})
        for p in cutoffs:
            if item[p] != {k: stats[p][k] for k in item[p]}:
                raise ValueError(f"{label} 与逐日净值不一致")
        leaders[label] = {**item, "stats": stats, "open_end": len(opened)}
    result = dict(levels=LEVELS, exits=study.EXIT, counts=dict(counts), minimums=minimums,
                  table=TABLE.name, leaders=leaders, base_sha256=hashlib.sha256(study.BASE.read_bytes()).hexdigest())
    if SUMMARY.is_file():
        archived = study.read(SUMMARY)
        if "verified_direct" in archived:
            result["verified_direct"] = archived["verified_direct"]
    study.save_frozen(SUMMARY, result)
    print(dict(counts), {k:v["overrides"] for k,v in leaders.items()})


def verify():
    summary = study.read(SUMMARY)
    base, _, outcomes = study.load_study()
    rows = study.read(study.OUT / "lots/base.json")["rows"]
    folder = study.OUT / "exhaustive_direct"
    folder.mkdir(exist_ok=True)
    checked = []
    for label, entry in summary["leaders"].items():
        target = folder / f"{label}.json"
        tmp = target.with_suffix(f".{os.getpid()}.tmp")
        if not target.exists():
            subprocess.run([sys.executable, "-X", "utf8", str(study.KERNEL),
                            *study.kernel_args(base, entry["overrides"]), "--out", str(tmp)],
                           cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
            try:
                os.link(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
        e = dict(zip(LEVELS, entry["levels"], strict=True))
        official = study.read(target)
        if official["meta"]["price_bounds"]["missing"] or official["meta"]["industry_etf"] != base["meta"]["industry_etf"]:
            raise ValueError(f"{label} 行情口径异常")
        study.compare_direct(label, official, study.replay(study.day_orders(rows, e), outcomes[entry["exit"]]))
        checked.append(label)
    if "verified_direct" in summary:
        if summary["verified_direct"] != checked:
            raise ValueError("已冻结的独立验证清单发生变化")
    else:
        study.save_frozen(study.OUT / "exhaustive_verification.json", {"verified_direct": checked})
    print(f"Matched {len(checked)} endpoint winners")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["scan", "verify"])
    (scan if parser.parse_args().action == "scan" else verify)()
