"""Build a dated sector research snapshot and run matched v7 classification comparisons."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import pickle
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from config import v7  # noqa: E402
from datahub.pickle_io import write_pickle  # noqa: E402
from research.rebuild.v7_sector_panel import DEFAULT_SNAPSHOT, PUBLISHED_SNAPSHOT, SNAPSHOT, SOURCES, SW2_FUNDS  # noqa: E402

ARCHIVE = ROOT / "reports/v7_sector_comparison"
FROZEN_BASE = ARCHIVE / "fund_qfq_full/etf.json"
FROZEN_BASE_SHA = "04497da7e54b4bc47e541759027a271acf318f6855a34f2080773202568f6946"
FROZEN_END = "20261204"
# Each sector snapshot also freezes the price basis of the production industry comparison.
FROZEN_RAW_FUNDS = "ca68bf490b4344c96af46c471a2e8044e304e6205f678d9151dad298ee080a7c"
FROZEN_ADJUSTED_FUNDS = "c661f0375060ad4bdc36e11dd3e3801b9f2d5636a5dcf5e20fa0dd03d99b8708"
FROZEN_SECTORS = {
    "7a6893a4f4deca9eb6ac6db11acbdeb35b9ae6a67c4ff6bf7e30b3f8333e3086": FROZEN_RAW_FUNDS,
    "33ffd5df9488d76a5cd806984e5f107fa7b598c22ba4d452a5c3cc92dd8ad1d3": FROZEN_RAW_FUNDS,
    "94f39b05c61a1b6d0068dea00ce6fcf0364087e31c925c671c2ef7a3448b9d91": FROZEN_ADJUSTED_FUNDS,
}


def baseline_params(mode, end, snapshot_digest):
    historical = end == FROZEN_END and snapshot_digest in FROZEN_SECTORS
    if mode == "current" or (mode == "auto" and not historical):
        return None
    source = FROZEN_BASE.read_bytes()
    if hashlib.sha256(source).hexdigest() != FROZEN_BASE_SHA:
        raise ValueError("20261204 冻结行业研究基准指纹不匹配")
    return json.loads(source)["meta"]["params"]


def daily(frame, change_field, name, code):
    if frame is None or frame.empty or frame["trade_date"].duplicated().any():
        raise ValueError(f"无日线或交易日重复 {name} {code}")
    frame = frame.sort_values("trade_date")
    if frame[["close", change_field, "amount"]].isnull().any().any():
        raise ValueError(f"价格或成交额不完整 {name} {code}")
    return {"name": name, "code": code, "dates": frame["trade_date"].astype(str).tolist(),
            "close": frame["close"].astype(float).tolist(), "pct": frame[change_field].astype(float).tolist(),
            "amount": frame["amount"].astype(float).tolist()}


def fetch(start, end):
    from datahub.rate_limit import get_pro
    from scripts.pit_members import _clean
    from scripts.fetch_industry_etf import fund_history
    pro = get_pro()
    l1 = pro.index_classify(level="L1", src="SW2021")
    if len(l1) != 31:
        raise ValueError(f"申万一级分类不完整 {len(l1)}")
    membership, labels, level_ones = set(), {}, {}
    for sec in l1.itertuples():
        name = str(sec.industry_name)
        level_ones[name] = sec.index_code
        for flag in ("Y", "N"):
            frame = pro.index_member_all(l1_code=sec.index_code, is_new=flag)
            if frame is None or len(frame) >= 2000 or (flag == "Y" and not len(frame)):
                raise ValueError(f"核对申万成员分页与完整性 {name} {flag}")
            for x in frame.itertuples():
                subgroup = name + " / " + str(x.l2_name)
                labels[subgroup] = str(x.l2_code)
                membership.add((str(x.ts_code), name, subgroup, _clean(x.in_date), _clean(x.out_date)))
    # Exclude retired L2 classifications that have no members anywhere in the study window.
    active = {m[2] for m in membership if m[3] and m[3] <= end and (not m[4] or m[4] > start)}
    quotes, missing_l2 = {}, {}
    for name, code in {**level_ones, **{k: labels[k] for k in sorted(active)}}.items():
        frame = pro.sw_daily(ts_code=code, start_date=start, end_date=end)
        if (frame is None or frame.empty) and name not in level_ones:
            missing_l2[name] = code
            continue
        quotes[name] = daily(frame, "pct_change", name, code)
    themes = pickle.loads((ROOT / "data/etf/theme_data.pkl").read_bytes())
    themes = {k: {f: v[f] for f in ("members", "etf", "etf_name")} for k, v in themes.items()}
    # Freeze today's industry mapping, but fetch the complete quote and factor history through the requested end.
    industry = pickle.loads((ROOT / "data/etf/industry_etf.pkl").read_bytes())
    study_funds = {code: name for name, code in SW2_FUNDS.items()}
    study_funds.update({info["etf"]: info["etf_name"] for info in themes.values()})
    lookup = {v["code"]: v["name"] for v in industry.values()} | study_funds
    funds, adjusted = {}, {}
    for code, name in sorted(lookup.items()):
        priced, raw = fund_history(pro, code, start, end)
        adjusted[code] = dict(priced, code=code, name=name)
        if code in study_funds:
            funds[code] = daily(raw.reset_index(), "pct_chg", name, code)
    incomplete = [s for s in level_ones if quotes[s]["dates"][-1] < end]
    if incomplete:
        raise ValueError(f"一级指数未更新至 {end}: {incomplete}")
    snapshot = {"fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "start": start, "end": end, "membership": sorted(membership),
                "sw_quotes": quotes, "missing_l2_quotes": missing_l2, "themes": themes, "funds": funds}
    industry_quotes = {s: {**v, **adjusted[v["code"]], "name": v["name"]} for s, v in industry.items()}
    current = dict(snapshot, funds={code: adjusted[code] for code in study_funds},
                   industry_quote_overrides=industry_quotes,
                   fund_price_basis="全部行业和主题基金 OHLC 前复权，官方涨跌幅、成交额沿用原值")
    DEFAULT_SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    for path, payload in ((DEFAULT_SNAPSHOT, snapshot), (PUBLISHED_SNAPSHOT, current)):
        write_pickle(path, payload)
    print(f"Published {end}: {len(membership)} intervals, {len(quotes)} SW indices, {len(adjusted)} adjusted funds", flush=True)


def industry_from_published():
    # A later refresh of the live industry ETF file cannot change this experiment's benchmark.
    snapshot = pickle.loads(PUBLISHED_SNAPSHOT.read_bytes())
    groups = snapshot["industry_quote_overrides"]
    if not groups or not all(q.get("price_basis") == "fund_adj_qfq" for q in groups.values()):
        raise ValueError("研究快照缺少全行业前复权行情，请运行 refresh-run")
    blob = pickle.dumps(groups)
    cache = PUBLISHED_SNAPSHOT.parent / "v7_sector_snapshots" / (hashlib.sha256(blob).hexdigest() + ".pkl")
    cache.parent.mkdir(exist_ok=True)
    if not cache.exists():
        write_pickle(cache, groups)
    return cache


def run(source, cache, end, out_dir, industry_cache=None, frozen=None):
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / (source + ".json")
    if frozen is None:
        cmd = shlex.split(v7.as_command(cache="CACHE", out="OUTPUT", end=end, legacy=True))
        cmd[:1] = [sys.executable, "-X", "utf8"]
        cmd[cmd.index("CACHE")] = str(cache)
        cmd += ["--sector-source", source]
    else:
        cmd = [sys.executable, "-X", "utf8", str(ROOT / "research/rebuild/topdown_v9.py")]
        for key, value in (frozen | {"end": end, "sector_source": source}).items():
            cmd.extend(["--" + key.replace("_", "-"), str(value)])
        cmd += ["--cache", str(cache), "--out", "OUTPUT"]
    if industry_cache is not None:
        cmd += ["--industry-etf-cache", str(industry_cache)]
    with tempfile.TemporaryDirectory(dir=out_dir) as work:
        staged = Path(work) / out.name
        cmd[cmd.index("OUTPUT")] = str(staged)
        subprocess.run(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
        result = json.loads(staged.read_text(encoding="utf-8"))
        if out.is_file() and out_dir in archive_directories():
            old = json.loads(out.read_text(encoding="utf-8"))
            if any(old[k] != result[k] for k in ("trades", "open_positions")):
                raise ValueError(f"回放与已归档 {out} 不同，请用独立 --out-dir")
            print(f"{source}: 逐笔与期末持仓复现，保留归档文件", flush=True)
        else:
            os.replace(staged, out)
    print(source, {k: result.get(k) for k in ("n", "net_cum", "mdd")}, flush=True)


def archive_directories():
    return {ARCHIVE, *(ARCHIVE / folder for folder in ("fund_raw", "fund_qfq", "fund_qfq_full"))}


def summarize(cache, out_dir, snapshot_path=None, industry_cache=None):
    from scripts.v7_nav import build_nav
    from scripts.pit_members import members_on
    from config.fees import report_roundtrip_pct
    from collections import defaultdict
    import numpy as np
    base = json.loads((out_dir / "etf.json").read_text(encoding="utf-8"))
    start, end = base["meta"]["start"], base["meta"]["end"]
    if (ROOT / base["meta"]["cache"]).resolve() != cache.resolve():
        raise ValueError("净值估值须使用逐笔产物中的同一市场缓存")
    baseline_params = {k: v for k, v in base["meta"]["params"].items() if k != "sector_source"}
    with cache.open("rb") as f:
        mkt = pickle.load(f)
    table, trades, exit_days = {}, {}, {}
    snapshot_path = snapshot_path or SNAPSHOT
    industry_cache = industry_cache or Path(base["meta"].get("industry_etf_cache") or ROOT / "data/etf/industry_etf.pkl")
    snapshot = pickle.loads(snapshot_path.read_bytes())
    for name in ("etf", *SOURCES):
        data = json.loads((out_dir / (name + ".json")).read_text(encoding="utf-8"))
        if (data["meta"]["start"], data["meta"]["end"], data["meta"]["cache"]) != (start, end, base["meta"]["cache"]):
            raise ValueError(f"比较输入不一致 {name}")
        bounds = data["meta"].get("price_bounds") or {}
        if not {"matched_quotes", "missing", "suspended"} <= bounds.keys():
            raise ValueError(f"成交产物缺少官方价格边界或停牌诊断 {name}")
        if {k: v for k, v in data["meta"]["params"].items() if k != "sector_source"} != baseline_params:
            raise ValueError(f"除板块来源外存在参数差异 {name}")
        nav = build_nav(data["trades"], mkt, open_positions=data["open_positions"],
                        cost_pct=report_roundtrip_pct(data), start=start, end=end)
        row = {k: nav[k] for k in ("net_cum_pct", "mdd_net_nav_pct", "net_by_year_pct",
                                    "closed_net_win_pct", "closed_net_median_pct", "closed_net_drop_best_pct")}
        row.update(n=data["n"], open_count=len(data["open_positions"]),
                   coverage=data["meta"].get("sector_coverage"), price_bounds=data["meta"]["price_bounds"])
        if name == "theme-etf":
            subgroups = [t["sector"] for t in data["trades"] if " / " in (t.get("sector") or "")]
            row["closed_in_overlay"] = len(subgroups)
            row["overlay_etfs_traded"] = sorted({snapshot["themes"][s.split(" / ")[-1]]["etf"] for s in subgroups})
        elif name == "sw2-etf-pit":
            filled = [t["sector"][4:] for t in data["trades"] if (t.get("sector") or "").startswith("ETF·")]
            row["closed_in_overlay"] = len(filled)
            row["overlay_etfs_traded"] = sorted({SW2_FUNDS[s] for s in filled})
        trades[name] = {(t["d"], t["c"]) for t in data["trades"] + data["open_positions"]}
        exit_days[name] = {(t["d"], t["c"]): t.get("x") for t in data["trades"] + data["open_positions"]}
        table[name] = row
    for name, row in table.items():
        row["same_entries_as_base"] = len(trades[name] & trades["etf"])
    # The theme overlay only subdivides names that already have a baseline industry.
    base_coverage = {k: table["theme-etf"]["coverage"][k] for k in
                     ("quoted_board_stock_days", "assigned_stock_days", "assigned_pct")}
    industry = pickle.loads((ROOT / "research/selection_lab/industry_map.pkl").read_bytes())
    quoted = {c for day in mkt if start <= day <= end for c in mkt[day]}
    base_coverage["groups"] = len({industry[c] for c in quoted if industry.get(c)})
    table["etf"]["coverage"] = base_coverage
    # Count assignment discrepancies among price-observable mainboard tickers at specific dates.
    intervals = defaultdict(list)
    for c, l1, _, begin, stop in snapshot["membership"]:
        intervals[l1].append((c, begin, stop, ""))
    def mapping(day):
        groups = defaultdict(set)
        for sec, cs in members_on({"panel": intervals}, day).items():
            for code in cs:
                groups[code].add(sec)
        return groups
    now = mapping(end)
    samples = []
    for year in sorted({d[:4] for d in mkt if start <= d <= end}):
        first = min(d for d in mkt if d.startswith(year) and start <= d <= end)
        old = mapping(first)
        valid = [c for c, q in mkt[first].items() if not v7.is_excluded_code(c) and q.get("close")]
        samples.append({"date": first, "quoted_mainboard": len(valid),
                        "changed_or_missing": sum(old.get(c) != now.get(c) for c in valid)})
    hashes = {}
    for path in (cache, snapshot_path, ROOT / "research/selection_lab/industry_map.pkl",
                 industry_cache, ROOT / "data/alt/v7_security_master.pkl",
                 ROOT / "config/v7.py", ROOT / "config/fees.py", ROOT / "engine/v7_execution.py",
                 ROOT / "engine/v7_limits.py", ROOT / "research/rebuild/topdown_v9.py",
                 ROOT / "research/rebuild/v7_sector_panel.py", ROOT / "scripts/v7_nav.py"):
        with path.open("rb") as f:
            hashes[path.name] = hashlib.file_digest(f, "sha256").hexdigest()
    archive = ROOT / "data/backtest/cache/v7_sector_snapshots" / (hashes[snapshot_path.name] + ".pkl")
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists():
        shutil.copyfile(snapshot_path, archive)
    pairs = []
    for left, right in (("sw1-static", "sw1-pit"), ("sw1-pit", "sw2-pit"),
                        ("sw2-pit", "sw2-etf-pit"), ("etf", "theme-etf")):
        shared = trades[left] & trades[right]
        pairs.append({"left": left, "right": right, "shared_entries": len(shared),
                      "same_exit_date": sum(exit_days[left][k] == exit_days[right][k] for k in shared),
                      "left_only_entries": len(trades[left] - shared),
                      "right_only_entries": len(trades[right] - shared)})
    gate = {}
    for level in (1, 2):
        hits = []
        for name, quote in snapshot["sw_quotes"].items():
            if (level == 2) != (" / " in name):
                continue
            r = np.asarray([v/100 for day, v in zip(quote["dates"], quote["pct"]) if start <= day <= end])
            if len(r) < 6:
                continue
            windows = np.lib.stride_tricks.sliding_window_view(r[:-1] + 1, 5)
            hits.extend(np.prod(windows, axis=1) - 1 >= baseline_params["min_sec_ret5"] / 100)
        gate[f"sw{level}"] = {"sector_days_with_5_prev_returns": len(hits),
                              "passed_pct": round(100 * float(np.mean(hits)), 2)}
    result = {"start": start, "end": end, "cost_roundtrip_pct": report_roundtrip_pct(base),
              "inputs_sha256": hashes, "industry_etf_sha256": hashes[industry_cache.name],
              "snapshot_fetched": snapshot["fetched_at"],
              "snapshot_archive": archive.relative_to(ROOT).as_posix(),
              "missing_l2": snapshot["missing_l2_quotes"], "first_day_membership_differences": samples,
              "paired_trades": pairs, "sector_5d_gate": gate,
              "results": table}
    if snapshot.get("fund_price_basis"):
        result["fund_price_basis"] = snapshot["fund_price_basis"]
    target = out_dir / "comparison.json"
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("fetch", "run", "refresh-run", "summarize"))
    parser.add_argument("--end", help="研究截止日，默认使用所选行情缓存的最后交易日")
    parser.add_argument("--cache", type=Path, default=ROOT / "data/backtest/cache/marketx_live.pkl")
    parser.add_argument("--industry-etf-cache", type=Path, help="指定原价或前复权的行业 ETF 行情快照")
    parser.add_argument("--baseline", choices=("auto", "frozen-20261204", "current"), default="auto",
                        help="auto 在截止 20261204 且快照 SHA 匹配原实验时用冻结参数，其他实验取当前生产参数")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "reports/v7_sector_comparison/latest",
                        help="默认写入 latest，保留已发布的历史对照")
    parser.add_argument("--sources", nargs="+", choices=("etf", *SOURCES), default=("etf", *SOURCES))
    args = parser.parse_args()
    if not args.end and args.action != "summarize":
        with args.cache.open("rb") as f:
            args.end = max(pickle.load(f))
    if args.action in ("fetch", "refresh-run"):
        fetch(v7.HISTORY_START, args.end)
        if args.action == "fetch":
            return
        os.environ["V7_SECTOR_SNAPSHOT"] = str(PUBLISHED_SNAPSHOT)
    if args.action == "summarize":
        if args.out_dir.resolve() in archive_directories():
            parser.error("归档汇总保留原 SHA，请在独立 --out-dir 汇总回放")
        summarize(args.cache.resolve(), args.out_dir.resolve(), industry_cache=args.industry_etf_cache)
    else:
        selected = PUBLISHED_SNAPSHOT if args.action == "refresh-run" else SNAPSHOT
        if not selected.is_file() or (not os.environ.get("V7_SECTOR_SNAPSHOT") and selected != PUBLISHED_SNAPSHOT):
            parser.error("缺少已发布前复权研究快照，请运行 python scripts/compare_v7_sectors.py refresh-run")
        raw = selected.read_bytes()
        snapshot_end = pickle.loads(raw)["end"]
        if args.end > snapshot_end:
            parser.error(f"研究快照仅至 {snapshot_end}，所选行情要求 {args.end}。请运行 refresh-run 更新并回放")
        snapshot_sha = hashlib.sha256(raw).hexdigest()
        frozen = baseline_params(args.baseline, args.end, snapshot_sha)
        if args.out_dir.resolve() in archive_directories() and (frozen is None or args.action == "refresh-run"):
            parser.error("请在独立 --out-dir 回放新研究，保留已发布的历史六组")
        print(f"参数来源：{FROZEN_BASE if frozen is not None else 'config/v7.py（当前生产）'}", flush=True)
        industry_cache = args.industry_etf_cache
        if not industry_cache:
            fund_sha = FROZEN_SECTORS.get(snapshot_sha)
            if fund_sha:
                industry_cache = PUBLISHED_SNAPSHOT.parent / "v7_sector_snapshots" / f"{fund_sha}.pkl"
                if hashlib.sha256(industry_cache.read_bytes()).hexdigest() != fund_sha:
                    raise ValueError("归档行业 ETF 行情指纹不一致")
            elif selected == PUBLISHED_SNAPSHOT:
                industry_cache = industry_from_published()
        for source in args.sources:
            run(source, args.cache.resolve(), args.end, args.out_dir.resolve(), industry_cache, frozen)
        if args.action == "refresh-run" and set(args.sources) == {"etf", *SOURCES}:
            summarize(args.cache.resolve(), args.out_dir.resolve(), PUBLISHED_SNAPSHOT, industry_cache)


if __name__ == "__main__":
    main()
