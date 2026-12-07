"""用正式单账户重放联合搜索入选规则，逐笔核对成交、期末持仓与逐日净值。"""
from __future__ import annotations

import hashlib
import json
import pickle
import subprocess
import sys

from config.fees import report_roundtrip_pct
from research.rebuild import v7_alignment_entry as entry
from research.rebuild import v7_frontier as study
from research.rebuild.v7_ma_joint import DESIGN, OUT
from scripts.v7_nav import build_nav


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    summary = study.read(OUT / "summary.json")
    roles = ("time_selected", "full_double", "full_net", "full_win", "unrestricted_net")
    directory = OUT / "official"
    directory.mkdir(exist_ok=True)
    if digest(entry.CACHE) != summary["market_sha256"] or summary["market_sha256"] != entry.CACHE_SHA:
        raise ValueError("行情快照与联合搜索不一致")
    frozen = study.read(entry.BASE)
    etf = entry.ROOT / frozen["meta"]["industry_etf_cache"]
    if digest(etf) != frozen["meta"]["industry_etf"]["sha256"]:
        raise ValueError("复权行业快照与冻结策略不一致")
    outputs, expected = {}, {}
    roles_by_pair = {}
    for role in roles:
        if role not in summary["selected"]:
            continue
        row = summary["selected"][role]
        roles_by_pair.setdefault((row["buy"], row["sell"]), []).append(role)
    for (buy, sell), aliases in roles_by_pair.items():
        role = aliases[0]
        destination = directory / (role + ".json")
        cmd = [sys.executable, "-X", "utf8", "-m", "research.rebuild.v7_alignment_entry",
               "direct", "--profile", buy, "--sell-profile", sell, "--out", str(destination)]
        print(f"{role} ({', '.join(aliases)}) {buy} × {sell}", flush=True)
        receipt = directory / (role + ".run.json")
        source_files = ("v7_alignment_entry.py", "v7_ma_exit.py", "topdown_v9.py")
        request = dict(buy=buy, sell=sell, summary=digest(OUT / "summary.json"),
                       sources={s: digest(study.KERNEL.parent / s) for s in source_files})
        if not (receipt.exists() and destination.exists()
                and study.read(receipt) == dict(request, product=digest(destination))):
            with (directory / (role + ".log")).open("w", encoding="utf-8") as log:
                subprocess.run(cmd, cwd=entry.ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
            study.save(receipt, dict(request, product=digest(destination)))
        raw = study.read(destination)
        if raw["meta"]["industry_etf"]["sha256"] != frozen["meta"]["industry_etf"]["sha256"]:
            raise ValueError("正式内核加载的行业快照发生变化")
        for alias in aliases:
            detail = study.read(OUT / (alias + ".json"))
            for key in ("trades", "open_positions"):
                left, right = raw[key], detail[key]
                if len(left) != len(right):
                    raise ValueError(f"{alias}/{key} 笔数 {len(left)} != {len(right)}")
                for idx, (a, b) in enumerate(zip(left, right, strict=True)):
                    if a != b:
                        delta = {k: [a.get(k), b.get(k)] for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
                        raise ValueError(f"{alias}/{key} 第 {idx+1} 笔不一致 {delta}")
            outputs[alias] = destination
            expected[alias] = detail
    with entry.CACHE.open("rb") as stream:
        market = pickle.load(stream)
    windows = dict(train=(frozen["meta"]["start"], DESIGN["train_end"]),
                   full=(frozen["meta"]["start"], DESIGN["test_end"]),
                   **{"2025": ("20250101", DESIGN["validation_end"]), "2026": ("20260101", DESIGN["test_end"])})
    receipts = {}
    for role, destination in outputs.items():
        raw = study.read(destination)
        fee = report_roundtrip_pct(raw)
        if fee != report_roundtrip_pct(frozen):
            raise ValueError(f"{role} 成本与基准不一致")
        def nav(data):
            return build_nav(data["trades"], market, open_positions=data["open_positions"], cost_pct=fee,
                             start=windows["full"][0], end=windows["full"][1], curve_decimals=None)
        official, reconstructed = nav(raw), nav(expected[role])
        if official != reconstructed:
            raise ValueError(f"{role} 日净值不一致")
        stats = study.periods(official, raw["trades"], fee, windows)
        if stats != expected[role]["periods"]:
            raise ValueError(f"{role} 分期统计不一致")
        receipts[role] = dict(file=destination.name, sha256=digest(destination),
                              n=len(raw["trades"]), open_positions=len(raw["open_positions"]),
                              nav_days=official["n_days"], periods=stats, cost_pct=fee)
    result = dict(summary_sha256=digest(OUT / "summary.json"), market_sha256=summary["market_sha256"],
                  industry_etf_sha256=digest(etf), kernel_runs=len(roles_by_pair), matches=receipts)
    study.save(directory / "verification.json", result)
    print(json.dumps({k: (v["n"], v["open_positions"], v["nav_days"]) for k, v in receipts.items()}))


if __name__ == "__main__":
    main()
