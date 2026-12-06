"""ETF corporate-action sensitivity for the two sector variants that substitute ETF proxies."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pickle
import shutil
import subprocess
import sys

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
VARIANTS = ("sw2-etf-pit", "theme-etf")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def recorded_path(path):
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def raw_folder(folder):
    legacy = folder / "fund_raw"
    return legacy if (legacy / "comparison.json").is_file() else folder


def raw_industry_path(folder):
    base = read_json(raw_folder(folder) / "comparison.json")
    digest = base.get("industry_etf_sha256") or base["inputs_sha256"]["industry_etf.pkl"]
    path = (ROOT / base["snapshot_archive"]).parent / (digest + ".pkl")
    if not path.is_file():
        raw = (ROOT / "data/etf/industry_etf.pkl").read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise FileNotFoundError(f"缺少旧价行业 ETF 归档 {path}")
        path.write_bytes(raw)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("旧价行业 ETF 归档校验失败")
    return path


def adjusted_quote(quote, bars, factors, ref_factor):
    from datahub.fund_prices import adjust_fund_prices
    dates = quote["dates"]
    ohlc = bars.reindex(dates)[["open", "high", "low", "close"]]
    if not np.allclose(ohlc.close, quote["close"], rtol=0, atol=1e-6):
        raise ValueError(f"{quote['code']} 行情来源与原快照不符，不能解释为单因素对照")
    out = dict(quote)
    adjusted = adjust_fund_prices(ohlc, factors, ref_factor)
    for field in ohlc:
        out[field] = adjusted[field].reindex(dates).tolist()
    # fund_daily pct_chg already uses the ex-right reference. A second adjustment would duplicate the event.
    return out


def prepare(folder):
    from datahub.rate_limit import get_pro
    from research.rebuild.v7_sector_panel import SW2_FUNDS
    base = read_json(raw_folder(folder) / "comparison.json")
    original = ROOT / base["snapshot_archive"]
    raw = original.read_bytes()
    if hashlib.sha256(raw).hexdigest() != original.stem:
        raise ValueError("已归档的原始板块快照 SHA256 不匹配")
    snap = pickle.loads(raw)
    industry = pickle.loads(raw_industry_path(folder).read_bytes())
    pro = get_pro()
    checked, events, panel, overrides = {}, [], {}, {}
    for code in sorted(set(snap["funds"]) | set(SW2_FUNDS.values())):
        q = snap["funds"][code]
        kw = dict(ts_code=code, start_date=base["start"], end_date=base["end"])
        bars = pro.fund_daily(**kw).set_index("trade_date").sort_index()
        factors = pro.fund_adj(**kw).set_index("trade_date").sort_index()["adj_factor"].astype(float)
        if not bars.index.is_unique or not factors.index.is_unique:
            raise ValueError(f"{code} 有重复记录")
        f = factors.reindex(q["dates"])
        ref = float(f.iloc[-1])
        adjusted = adjusted_quote(q, bars, factors, ref)
        snap["funds"][code] = adjusted
        panel[code] = dict(zip(f.index, f.to_list()))
        changes = np.flatnonzero(np.diff(f.to_numpy()) != 0) + 1
        for i in changes:
            raw_pct = 100 * (q["close"][i] / q["close"][i-1] - 1)
            adjusted_pct = 100 * (adjusted["close"][i] / adjusted["close"][i-1] - 1)
            events.append({"code": code, "date": q["dates"][i], "before": f.iloc[i-1],
                           "after": f.iloc[i], "factor_change_pct": round(100*(f.iloc[i]/f.iloc[i-1]-1), 5),
                           "raw_close_ret_pct": round(raw_pct, 5), "official_ret_pct": q["pct"][i],
                           "adjusted_close_ret_pct": round(adjusted_pct, 5)})
        checked[code] = {"name": q["name"], "quoted_days": len(q["dates"]), "factor_days": int(f.notna().sum()),
                         "changes": len(changes), "first_day": q["dates"][0], "last_day": q["dates"][-1]}
        if len(changes):
            for name, parent in industry.items():
                if parent["code"] == code:
                    overrides[name] = adjusted_quote(parent, bars, factors, ref)
    snap["industry_quote_overrides"] = overrides
    snap["fund_price_basis"] = "基金日线 OHLC 前复权，官方涨跌幅、成交额沿用原值"
    snap["fund_adjustment_factors"] = panel
    blob = pickle.dumps(snap)
    digest = hashlib.sha256(blob).hexdigest()
    path = original.parent / (digest + ".pkl")
    if not path.exists():
        path.write_bytes(blob)
    out = folder / "fund_qfq"
    out.mkdir(exist_ok=True)
    info = {"start": base["start"], "end": base["end"], "raw_snapshot": base["snapshot_archive"],
            "adjusted_snapshot": path.relative_to(ROOT).as_posix(), "funds": checked,
            "events": sorted(events, key=lambda e: (e["date"], e["code"])),
            "industry_fallback_overrides": sorted(overrides)}
    write_json(out / "factor_audit.json", info)
    return info


def full_theme_snapshot(folder, info, industry_path):
    source = ROOT / info["adjusted_snapshot"]
    snap = pickle.loads(source.read_bytes())
    data = industry_path.read_bytes()
    adjusted = pickle.loads(data)
    raw = pickle.loads(raw_industry_path(folder).read_bytes())
    if set(adjusted) != set(raw):
        raise ValueError("行业 ETF 数或名单发生变化")
    for sector, q in adjusted.items():
        old = raw[sector]
        if (q["code"] != old["code"] or list(q["dates"]) != list(old["dates"])
                or not np.array_equal(q["amount"], old["amount"])
                or not np.array_equal(q["pct"], old["pct"])):
            raise ValueError(f"行业 ETF 成分或非价格因素不一致 {sector}")
    snap["industry_quote_overrides"] = adjusted
    snap["fund_price_basis"] = "全部行业和主题基金 OHLC 前复权，官方涨跌幅、成交额沿用原值"
    blob = pickle.dumps(snap)
    path = source.parent / (hashlib.sha256(blob).hexdigest() + ".pkl")
    if not path.exists():
        path.write_bytes(blob)
    industry_digest = hashlib.sha256(data).hexdigest()
    archive = source.parent / (industry_digest + ".pkl")
    if not archive.exists():
        archive.write_bytes(data)
    full = dict(info, adjusted_snapshot=path.relative_to(ROOT).as_posix(),
                industry_price_cache=str(industry_path),
                industry_price_archive=archive.relative_to(ROOT).as_posix(),
                industry_price_cache_sha256=industry_digest)
    directory = folder / "fund_qfq_full"
    directory.mkdir(exist_ok=True)
    write_json(directory / "factor_audit.json", full)
    return full


def report(folder, info, out_name="fund_qfq", variants=VARIANTS):
    from scripts.v7_nav import build_nav
    from config.fees import report_roundtrip_pct
    raw = raw_folder(folder)
    reference = read_json(raw / "etf.json")
    with (ROOT / reference["meta"]["cache"]).open("rb") as f:
        market = pickle.load(f)
    output = {}
    for name in variants:
        old, new = (read_json(path / (name + ".json")) for path in (raw, folder / out_name))
        if (not new["meta"]["sector_coverage"].get("fund_price_basis")
                or new["meta"]["params"] != old["meta"]["params"]
                or new["meta"]["cache"] != old["meta"]["cache"]):
            raise ValueError("复权组和原组的回测参数或行情不匹配")
        nav = build_nav(new["trades"], market, open_positions=new["open_positions"],
                        cost_pct=report_roundtrip_pct(new), start=info["start"], end=info["end"])
        def paths(result):
            return {(t["d"], t["c"]): t.get("x") for t in result["trades"] + result["open_positions"]}
        a, b = paths(old), paths(new)
        same = a.keys() & b.keys()
        before = build_nav(old["trades"], market, open_positions=old["open_positions"],
                           cost_pct=report_roundtrip_pct(old), start=info["start"], end=info["end"])
        output[name] = {"closed": new["n"], "open": len(new["open_positions"]),
                        "net_cum_pct": nav["net_cum_pct"], "mdd_net_nav_pct": nav["mdd_net_nav_pct"],
                        "net_cum_delta_pp": round(nav["net_cum_pct"] - before["net_cum_pct"], 2),
                        "net_mdd_delta_pp": round(nav["mdd_net_nav_pct"] - before["mdd_net_nav_pct"], 2),
                        "net_by_year_pct": nav["net_by_year_pct"], "common_entries": len(same),
                        "changed_exits": sorted([list(k) for k in same if a[k] != b[k]]),
                        "raw_only_entries": sorted(map(list, a.keys()-b.keys())),
                        "adjusted_only_entries": sorted(map(list, b.keys()-a.keys())),
                        "price_bounds": new["meta"]["price_bounds"]}
    write_json(folder / out_name / "impact.json", output)
    # Same prior-day windows and strict inequalities as the sector moving averages in the kernel.
    raw_prices = pickle.loads((ROOT / info["raw_snapshot"]).read_bytes())["funds"]
    new_prices = pickle.loads((ROOT / info["adjusted_snapshot"]).read_bytes())["funds"]
    flips = {}
    def signals(quote):
        close = np.asarray(quote["close"])
        ma = {}
        for w in (7, 28, 56):
            values = np.full(len(close), np.nan)
            for i in range(w, len(close)):
                values[i] = close[i-w:i].mean()
            ma[w] = values
        above = close > ma[7]
        weak_two = np.r_[False, (~above[1:]) & (~above[:-1])]
        return above, (ma[7] > ma[28]) & (ma[28] > ma[56]), weak_two
    for fund, q in raw_prices.items():
        a, b = signals(q), signals(new_prices[fund])
        flips[fund] = {key: int(np.count_nonzero(left != right)) for key, left, right in
                       zip(("above_ma7", "bull_alignment", "two_weak_days"), a, b)}
    write_json(folder / out_name / "price_signal_changes.json", flips)
    print(json.dumps(output, ensure_ascii=False, indent=2))


def finalize(folder):
    from scripts.compare_v7_sectors import SOURCES, summarize
    from research.rebuild.v7_sector_panel import PUBLISHED_SNAPSHOT
    full = folder / "fund_qfq_full"
    legacy = folder / "fund_raw"
    original = raw_folder(folder)
    legacy.mkdir(exist_ok=True)
    origins = {}
    for name in ("etf", *SOURCES):
        raw = original / (name + ".json")
        if original != legacy:
            shutil.copyfile(raw, legacy / raw.name)
        if name == "theme-etf":
            source = full / raw.name
        elif name in ("etf", "sw2-etf-pit"):
            source = folder / "fund_qfq" / raw.name
        else:
            source = raw
        if source.parent != full:
            shutil.copyfile(source, full / source.name)
        origins[name] = recorded_path(source)
    if original != legacy:
        shutil.copyfile(original / "comparison.json", legacy / "comparison.json")
    info = read_json(full / "factor_audit.json")
    production = read_json(full / "etf.json")
    industry = ROOT / info["industry_price_archive"] if info.get("industry_price_archive") else Path(info["industry_price_cache"])
    used = ROOT / (production["meta"].get("industry_etf_cache") or "")
    if not used.is_file() or hashlib.sha256(used.read_bytes()).hexdigest() != info["industry_price_cache_sha256"]:
        raise ValueError("现行组必须使用与全复权主题组一致的行业ETF报价")
    summarize(ROOT / production["meta"]["cache"], full, snapshot_path=ROOT / info["adjusted_snapshot"],
              industry_cache=industry)
    result = read_json(full / "comparison.json")
    result["fund_price_basis"] = "行业及主题ETF前复权 OHLC、原始成交额和官方日涨幅；申万价格不变"
    result["source_runs"] = origins
    result["raw_comparison"] = recorded_path(legacy / "comparison.json")
    result["raw_comparison_sha256"] = hashlib.sha256((legacy / "comparison.json").read_bytes()).hexdigest()
    result["raw_industry_snapshot"] = raw_industry_path(folder).relative_to(ROOT).as_posix()
    write_json(full / "comparison.json", result)
    # Publish only after all six matched results and their inputs were verified.
    tmp = PUBLISHED_SNAPSHOT.with_suffix(f".{os.getpid()}.tmp")
    shutil.copyfile(ROOT / info["adjusted_snapshot"], tmp)
    os.replace(tmp, PUBLISHED_SNAPSHOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "run", "report", "run-full-theme", "report-full-theme", "finalize"))
    parser.add_argument("--folder", type=Path, default=ROOT / "reports/v7_sector_comparison")
    parser.add_argument("--industry-qfq-cache", type=Path, help="完整前复权行业ETF缓存，用于 run-full-theme")
    args = parser.parse_args()
    folder = args.folder.resolve()
    if args.action == "finalize":
        finalize(folder)
        return
    manifest = folder / "fund_qfq/factor_audit.json"
    if args.action == "prepare" or not manifest.exists():
        info = prepare(folder)
    else:
        info = read_json(manifest)
    if args.action == "prepare":
        print(f"{len(info['funds'])} funds, {len(info['events'])} factor changes")
        return
    full = args.action.endswith("full-theme")
    out_name = "fund_qfq_full" if full else "fund_qfq"
    variants = ("theme-etf",) if full else VARIANTS
    if args.action == "run-full-theme":
        if not args.industry_qfq_cache:
            parser.error("run-full-theme 需要 --industry-qfq-cache")
        info = full_theme_snapshot(folder, info, args.industry_qfq_cache.resolve())
    elif args.action == "report-full-theme":
        info = read_json(folder / out_name / "factor_audit.json")
    if args.action in ("run", "run-full-theme"):
        adjusted = ROOT / info["adjusted_snapshot"]
        if hashlib.sha256(adjusted.read_bytes()).hexdigest() != adjusted.stem:
            raise ValueError("复权板块快照 SHA256 不匹配")
        cache = read_json(folder / "etf.json")["meta"]["cache"]
        subprocess.run([sys.executable, "-X", "utf8", "scripts/compare_v7_sectors.py", "run",
                        "--sources", *variants, "--cache", cache, "--end", info["end"],
                        "--industry-etf-cache", str(raw_industry_path(folder)),
                        "--out-dir", str(folder / out_name)], cwd=ROOT, check=True,
                       env={**os.environ, "V7_SECTOR_SNAPSHOT": str(adjusted)})
    report(folder, info, out_name, variants)


if __name__ == "__main__":
    main()
