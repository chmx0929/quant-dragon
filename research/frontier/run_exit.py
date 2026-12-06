"""复跑冻结的卖点邻域。正式内核逐组运行，2022–24 训练期按日净值评价。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pickle
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.v7_nav import build_nav  # noqa: E402

BASE = ROOT / "reports/v7_sector_comparison/fund_qfq_full/etf.json"
OUT = ROOT / "reports/v7_frontier/exit"
VARIANTS = {
    "dump14": {"dump_vol_mult": 1.4},
    "dump16": {"dump_vol_mult": 1.6},
    "weak1": {"sec_weak_days": 1},
    "weak3": {"sec_weak_days": 3},
    "drop20": {"exit_sec_drop": -2.0},
    "drop30": {"exit_sec_drop": -3.0},
    "stockma5": {"disable_sell_rules": "stock_break", "exit_ma": 5},
    "stockma9": {"disable_sell_rules": "stock_break", "exit_ma": 9},
    "weak3_ma9": {"sec_weak_days": 3, "disable_sell_rules": "stock_break", "exit_ma": 9},
    "dump16_drop30": {"dump_vol_mult": 1.6, "exit_sec_drop": -3.0},
}


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def check(result, base, params):
    meta = result["meta"]
    assert meta["params"] == params, "运行参数与冻结清单不一致"
    assert meta["industry_etf"]["sha256"] == base["industry_etf"]["sha256"]
    assert (ROOT / meta["cache"]).resolve() == (ROOT / base["cache"]).resolve()
    assert meta["cache_mtime"] == base["cache_mtime"]
    assert result["n"] == len(result["trades"])


def period(days, net, start, end):
    indices = [i for i, day in enumerate(days) if start <= day <= end]
    if not indices:
        raise ValueError(f"期间没有交易日 {start}–{end}")
    before = net[indices[0] - 1] if indices[0] else 1.0
    peak, drawdown = before, 0.0
    for i in indices:
        peak = max(peak, net[i])
        drawdown = max(drawdown, 1 - net[i] / peak)
    return {"net_return_pct": round(100 * (net[indices[-1]] / before - 1), 4),
            "net_max_drawdown_pct": round(100 * drawdown, 4)}


def summarize(results, source):
    meta = source["meta"]
    with (ROOT / meta["cache"]).open("rb") as f:
        mkt = pickle.load(f)
    table = {}
    for name, r in results.items():
        nav = build_nav(r["trades"], mkt, open_positions=r["open_positions"], cost_pct=r["cost_all_in_pct"],
                        start=meta["start"], end=meta["end"])
        spans = {"train": (meta["start"], "20241231"), "validation_2025": ("20250101", "20251231"),
                 "validation_2026": ("20260101", meta["end"]), "full": (meta["start"], meta["end"])}
        row = {k: period(nav["days"], nav["net_nav"], *span) for k, span in spans.items()}
        table[name] = {"n_closed": r["n"], **row}
    def dominated(name):
        a = table[name]["train"]
        for other in table:
            b = table[other]["train"]
            if (b["net_return_pct"] >= a["net_return_pct"] and b["net_max_drawdown_pct"] <= a["net_max_drawdown_pct"]
                    and b != a):
                return True
        return False
    return {"variants": VARIANTS, "train_pareto": [name for name in table if not dominated(name)], "results": table}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="+", choices=list(VARIANTS), help="仅生成指定的独立对照账本")
    selected = parser.parse_args().only
    base = read(BASE)
    meta = base["meta"]
    script = ROOT / meta["kernel"]
    OUT.mkdir(parents=True, exist_ok=True)
    results = {"base": base}
    for name, changes in VARIANTS.items():
        if selected and name not in selected:
            continue
        path = OUT / f"{name}.json"
        params = {**meta["params"], **changes}
        args = [sys.executable, "-X", "utf8", str(script), "--cache", meta["cache"],
                "--industry-etf-cache", meta["industry_etf_cache"], "--out", str(path)]
        for k, v in params.items():
            args.extend(["--" + k.replace("_", "-"), str(v)])
        if not path.exists():
            env = {k: v for k, v in os.environ.items() if k not in ("ENTRY_MODE", "DUMP_DAY")}
            with tempfile.TemporaryDirectory(dir=OUT) as scratch:
                tmp = Path(scratch) / path.name
                args[args.index("--out") + 1] = str(tmp)
                subprocess.run(args, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, check=True)
                fresh = read(tmp)
                check(fresh, meta, params)
                try:
                    os.link(tmp, path)
                except FileExistsError:
                    from research.rebuild.v7_frontier import compare_direct
                    compare_direct(name, read(path), (fresh["trades"], fresh["open_positions"]))
        result = read(path)
        check(result, meta, params)
        results[name] = result
        print(name, result["n"], flush=True)
    if selected:
        return
    summary = summarize(results, base)
    summary["kernel_sha256"] = hashlib.sha256(script.read_bytes()).hexdigest()
    summary["industry_etf_sha256"] = meta["industry_etf"]["sha256"]
    path = OUT.parent / "exit_train_summary.json"
    if path.exists():
        old = read(path)
        if any(old.get(k) != v for k, v in summary.items() if k != "kernel_sha256"):
            raise ValueError("已有卖点对照与本次结果不一致")
    else:
        from research.rebuild.v7_frontier import save_frozen
        save_frozen(path, summary)
    print("训练期非支配方案", summary["train_pareto"], flush=True)


if __name__ == "__main__":
    main()
