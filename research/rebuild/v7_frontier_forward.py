"""在本地收盘数据更新后，按冻结的收益、胜率和年度稳定性三个档位进行纸面回放。

运行 python research/rebuild/v7_frontier_forward.py，可用 --end YYYYMMDD 限定截止日。
forward/YYYYMMDD/summary.json 的净值以冻结前最后收盘为 1。跨界平仓保留原入场日，
closed 内单笔收益覆盖完整持有期间，daily 与 cumulative_net_pct 仅计算冻结之后。
"""
from __future__ import annotations

import argparse
from datetime import datetime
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
from config.fees import report_roundtrip_pct  # noqa: E402
from datahub.fund_prices import load_industry_etfs  # noqa: E402
from research.rebuild import v7_frontier as study  # noqa: E402
from scripts.v7_nav import build_nav  # noqa: E402

FREEZE = "20261206"   # Decisions were made on Sunday, after the 2026-12-04 close.
LAST_CLOSE = "20261204"
FROZEN_MARKET = "fca58bec67ec1cf3c0e26161e4f1418c5e713d18f659cdc4a7c907b77be962e2"
FROZEN_BASE = "04497da7e54b4bc47e541759027a271acf318f6855a34f2080773202568f6946"
FROZEN_TRAINING = "bc3618bc1513bae428f939630af79b234347ccd55e4ff1a804da75e34e24d14f"
OBJECTIVES = ("net", "win", "steady")
DEFAULT_MARKET = ROOT / "data/backtest/cache/marketx_live.pkl"
DEFAULT_ETF = ROOT / "data/etf/industry_etf.pkl"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def signature(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def prefix(product, through):
    """Dates and identities survive price rescaling. Keep queued sells for a boundary lot."""
    closed, held = [], []
    for lot in product["trades"] + product["open_positions"]:
        if lot["d"] > through:
            continue
        identity = [lot["d"], lot["c"], lot["sector"]]
        signal = lot.get("exit_signal_date") or ""
        pending = [signal, lot["exit_rules"]] if signal and signal <= through else ["", []]
        if lot.get("x", "99999999") <= through:
            closed.append([*identity, lot["x"], *pending])
        else:
            held.append([*identity, *pending])
    return signature([sorted(closed), sorted(held)])


def choices(path):
    training = study.read(path)
    scores = training["scores"]
    minimum = (2 * scores[study.name_of(study.CONTROL)]["n"] + 2) // 3
    winners = study.training_choice(scores, minimum)
    if (training["through"] != study.TRAIN_END or training["minimum_closed"] != minimum
            or winners != training["winners"] or set(winners) != set(OBJECTIVES)):
        raise ValueError("冻结训练门槛或三位入选策略与原登记不符")
    return {obj: winners[obj] for obj in OBJECTIVES}


def picked(dump):
    # The official kernel appends every candidate for that day, then appends the selected first one.
    return dict(dump)


def orders_in(orders, end):
    return {d: c for d, c in orders.items() if FREEZE < d <= end}


def run_kernel(baseline, official, name, market, industry, end, scratch):
    expected = baseline["meta"]["params"] | study.overrides(name.split("."))
    control = {k: v for k, v in official["meta"]["params"].items() if k not in ("dump_cands", "observe_last_close")}
    model = {k: v for k, v in expected.items() if k not in ("dump_cands", "observe_last_close")}
    if control != model or official["meta"]["end"] != LAST_CLOSE:
        raise ValueError(f"{name} 的冻结逐笔参数与登记不一致")
    dump, result = scratch / (name + ".orders"), scratch / (name + ".json")
    replay = model | {"end": end}
    cmd = [sys.executable, "-X", "utf8", str(study.KERNEL)]
    for key, value in replay.items():
        cmd.extend(["--" + key.replace("_", "-"), str(value)])
    cmd += ["--cache", str(market), "--industry-etf-cache", str(industry),
            "--dump-cands", str(dump), "--observe-last-close", "--out", str(result)]
    subprocess.run(cmd, cwd=ROOT, check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, "ENTRY_MODE": "open"})
    report = study.read(result)
    if (report["meta"]["price_bounds"]["missing"] or report["meta"]["index_missing"]["n"]
            or report["mv_filter"]["days_without_panel"]):
        raise ValueError(f"{name} 的官方成交边界、大盘日线或候选日市值截面有缺口")
    if prefix(report, LAST_CLOSE) != prefix(official, LAST_CLOSE):
        raise ValueError(f"{name} 截至冻结日的成交或持仓发生变化，不能发布前向结果")
    orders = picked(study.read(dump))
    boundary = study.read(study.OUT / "official" / f"{name}.boundary.json")
    if boundary["date"] != LAST_CLOSE or orders.get(LAST_CLOSE) != boundary["code"]:
        raise ValueError(f"{name} 冻结前最后一个收盘的首选买单发生变化")
    return report, orders


def increments(report, orders, end, market, cost):
    # Include the original opening cost and the previous close of lots held across the freeze.
    nav = build_nav(report["trades"], market, open_positions=report["open_positions"], cost_pct=cost,
                    start=report["meta"]["start"], end=end, curve_decimals=None)
    daily = []
    prior = anchor = None
    for day, value in zip(nav["days"], nav["net_nav"]):
        if day <= FREEZE:
            anchor = prior = value
            continue
        if prior is None or anchor is None:
            raise ValueError("无法找到冻结前最后交易日的净值")
        daily.append({"day": day, "net_change_pct": (value / prior - 1)*100,
                      "net_nav": value / anchor})
        prior = value
    all_lots = report["trades"] + report["open_positions"]
    sell = [{"day": t["exit_signal_date"], "code": t["c"], "rules": t["exit_rules"]}
            for t in all_lots if (t.get("exit_signal_date") or "") > FREEZE]
    buys = [{"day": t["d"], "code": t["c"], "price": t["entry_px"]}
            for t in all_lots if t["d"] > FREEZE]
    return dict(boundary_buy=orders.get(LAST_CLOSE), buy_signals=orders_in(orders, end),
                sell_signals=sorted(sell, key=lambda x: x["day"]),
                buys=sorted(buys, key=lambda x: x["day"]),
                closed=[dict(t, carried_from_freeze=(t["d"] <= FREEZE))
                        for t in report["trades"] if t["x"] > FREEZE],
                open_positions=report["open_positions"], daily=daily,
                cumulative_net_pct=(daily[-1]["net_nav"]-1)*100, path_sha256=prefix(report, end))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", help="研究截止日 YYYYMMDD，默认取本地已到达的最后收盘")
    parser.add_argument("--market", type=Path, default=DEFAULT_MARKET)
    parser.add_argument("--industry-etf", type=Path, default=DEFAULT_ETF)
    args = parser.parse_args()
    today = datetime.now().strftime("%Y%m%d")
    as_of = args.end or today
    if datetime.strptime(as_of, "%Y%m%d").strftime("%Y%m%d") != as_of or as_of > today or as_of < FREEZE:
        parser.error(f"截止日须在 {FREEZE} 与今天之间")
    market_path, industry = args.market.resolve(), args.industry_etf.resolve()
    digest = sha(market_path)
    if digest == FROZEN_MARKET:
        days = [LAST_CLOSE]  # Known final key of this exact 722 MB file; avoid loading its dictionary.
    else:
        with market_path.open("rb") as stream:
            days = sorted(pickle.load(stream))
    covered = [d for d in days if d <= as_of]
    if not covered:
        raise ValueError("本地股票行情缺少可用交易日")
    end = covered[-1]
    new = [d for d in covered if d > FREEZE]
    out = study.OUT / "forward"
    training = study.OUT / "training.json"
    frozen_sha = sha(training)
    if frozen_sha != FROZEN_TRAINING:
        raise ValueError("已登记的训练文件指纹发生变化，不能变更前向档位")
    winners = choices(training)
    summary = dict(freeze=FREEZE, last_frozen_close=LAST_CLOSE, through=end, new_trading_days=len(new),
                   market_sha256=digest, training_sha256=frozen_sha, objectives=winners,
                   recorded_at=datetime.now().astimezone().isoformat())
    if not new:
        summary["status"] = "冻结后暂无交易日"
        path = out / as_of / "summary.json"
        if path.exists() and study.read(path).get("new_trading_days"):
            raise ValueError("当前行情落后于已发布的同日前向结果")
        study.save(path, summary)
        print(f"{end} 为已到达的最后收盘。冻结后新增 0 个交易日。")
        return
    if LAST_CLOSE not in covered:
        raise ValueError(f"股票行情缺少净值衔接需要的冻结前最后收盘 {LAST_CLOSE}")
    if sha(study.BASE) != FROZEN_BASE:
        raise ValueError("原始基准指纹不匹配")
    quotes, etf_meta = load_industry_etfs(industry)
    if etf_meta["price_basis"] != ["fund_adj_qfq"] or not all(
            set(new).issubset(q["dates"]) for q in quotes.values()):
        raise ValueError(f"生产行业 ETF 前复权行情未完整覆盖 {end}")
    for path in ("data/sentiment/series.pkl", "data/limit/limit_list.pkl"):
        with (ROOT / path).open("rb") as stream:
            absent = set(new) - pickle.load(stream).keys()
        if absent:
            raise ValueError(f"{path} 缺少前向交易日 {sorted(absent)}")
    with (ROOT / "data/ths/concept_daily.pkl").open("rb") as stream:
        concepts = pickle.load(stream)
    if not set(new).issubset({d for q in concepts.values() for d in q["dates"]}):
        raise ValueError("概念指数行情尚未完整覆盖前向日期")
    baseline = study.read(study.BASE)
    old = sorted(p for p in out.glob("*/summary.json") if p.parent.name <= end)
    prior = next((r for p in reversed(old) if (r := study.read(p)).get("new_trading_days")), None)
    if prior and (prior["training_sha256"] != frozen_sha or prior["objectives"] != winners):
        raise ValueError("此前已记录的前向档位与当前训练文件不一致")
    reports, signals = {}, {}
    with tempfile.TemporaryDirectory(prefix="v7-forward-") as work:
        for name in dict.fromkeys(winners.values()):
            official = study.read(study.canonical(name.split(".")))
            report, orders = run_kernel(baseline, official, name, market_path, industry, end, Path(work))
            if prior:
                history = prior["strategies"][name]
                if (prefix(report, prior["through"]) != history["path_sha256"]
                        or orders_in(orders, prior["through"]) != history["buy_signals"]):
                    raise ValueError(f"{name} 已记录的前向成交、持仓或收盘订单发生变化")
            reports[name], signals[name] = report, orders
    with market_path.open("rb") as stream:
        market = pickle.load(stream)
    strategies = {}
    for name, product in reports.items():
        stats = increments(product, signals[name], end, market, report_roundtrip_pct(baseline))
        if prior:
            # Keep previously published marks when a later adjustment changes the displayed price scale.
            history = prior["strategies"][name]["daily"]
            daily = list(history)
            level = daily[-1]["net_nav"]
            for row in stats["daily"]:
                if row["day"] > prior["through"]:
                    level *= 1 + row["net_change_pct"] / 100
                    daily.append(dict(row, net_nav=level))
            stats.update(daily=daily, cumulative_net_pct=(level-1)*100)
        strategies[name] = stats
    summary.update(status="前向研究", industry_etf=etf_meta, strategies=strategies)
    if sha(market_path) != digest or sha(industry) != etf_meta["sha256"]:
        raise ValueError("回放时输入行情发生更新，请重新执行")
    target = out / end / "summary.json"
    study.save(target, summary)
    print(f"{end}，冻结后新增 {len(new)} 个交易日，{target}")


if __name__ == "__main__":
    main()
