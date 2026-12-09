"""Replay a factorial buy/sell pair in the official V7 single-account engine."""
import argparse
from contextlib import redirect_stdout
import math
import os
from pathlib import Path
import re
import sys

from research.rebuild import entry_factorial as entries
from research.rebuild import exit_factorial as exits
from research.rebuild import topdown_v9
from research.rebuild import v7_alignment_entry as alignment
from research.rebuild import v7_frontier as study
from research.rebuild import v7_frontier_diagnostics as diagnostics
from research.rebuild import v7_ma_exit as frozen
from config.fees import report_roundtrip_pct
from config import v7 as V7
from scripts.v7_nav import build_nav


def run(buy, sell, out, expected=None, sector_source=None, warmup_mode=None, *, prehistory_dir=None,
        risk_index=0, risk_override=None, concept_members=None, fine_proxies=None, min_limit_up=None,
        sent_min=None, entry_filter_name=None, entry_overrides=None):
    profile = entries.decode_profile(buy)
    base = study.read(alignment.BASE)
    frozen.validate(base)
    entry_filter = alignment.EntryFilter(entry_filter_name or "__".join(("base", profile["stock"], profile["industry"])))
    exit_filter = exits.OfficialExit(sell)
    overrides = profile["params"] | exit_filter.required_overrides
    if sector_source:
        overrides["sector_source"] = sector_source
    if warmup_mode:
        overrides["warmup_mode"] = warmup_mode
    if prehistory_dir:
        overrides["prehistory_dir"] = str(Path(prehistory_dir).resolve())
    for key, value in (("concept_members", concept_members), ("fine_proxies", fine_proxies),
                       ("min_limit_up", min_limit_up), ("sent_min", sent_min)):
        if value is not None:
            overrides[key] = value
    overrides.update(entry_overrides or {})
    # ★ 2026-12-09：min_list_days 是股票池资格，config 单源；旧 base 元数据可能仍是 0，
    #   未显式覆盖时取当前 config（否则「config 改 60、基准仍 0」会让 smoke 参数一致性失败）。
    if "min_list_days" not in (entry_overrides or {}):
        overrides.setdefault("min_list_days", int(V7.MIN_LIST_DAYS))
    from research.rebuild.exit_risk_factorial import CONFIGS, LEVELS, risk_flags
    # risk_override 允许在固定 81 格 CONFIGS 之外指定任意阈值（加密扫描用）；
    # 未给出的规则一律视为关闭，与 risk_index 指向的档位语义保持一致。
    if risk_override is not None:
        unknown = set(risk_override) - set(LEVELS)
        if unknown:
            raise ValueError(f"Unknown holding risk rules {sorted(unknown)}")
        risk_profile = {rule: int(risk_override.get(rule, 0)) for rule in LEVELS}
        # 只保留「关闭 + 目标阈值」两种候选，避免把整套 LEVELS 都算一遍。
        risk_levels = {rule: ((0, value) if value else (0,)) for rule, value in risk_profile.items()}
    else:
        if not 0 <= risk_index < len(CONFIGS):
            raise ValueError(f"Unknown holding risk index {risk_index}")
        risk_profile = dict(zip(LEVELS, CONFIGS[risk_index], strict=True))
        risk_levels = LEVELS
    risk_active = any(risk_profile.values())

    def holding_rules(closes, entry, hold):
        import numpy as np
        return [rule for (rule, threshold), flags in risk_flags(closes, entry, np.bool_(hold), risk_levels)
                if risk_profile[rule] == threshold and flags[-1]]
    args = frozen.frozen_args(base, overrides)
    out = Path(out).resolve()
    tmp = out.with_suffix(out.suffix + ".tmp")
    previous = sys.argv
    try:
        sys.argv = [str(study.KERNEL), *args, "--out", str(tmp)]
        with open(os.devnull, "w", encoding="utf-8", errors="replace") as stream, redirect_stdout(stream):
            code = topdown_v9.main(entry_filter=entry_filter, exit_study=exit_filter,
                                   holding_rules=holding_rules if risk_active else None)
        if code:
            raise RuntimeError(f"V7 engine exited with {code}")
        report = study.read(tmp)
        report["meta"]["factorial_pair"] = dict(buy=buy, sell=sell, **profile,
                                                market_sha256=frozen.MARKET_SHA)
        if risk_active:
            report["meta"]["factorial_pair"]["risk"] = risk_profile
        # ★ 2026-12-08 审计（A2）：让产物**自描述真实生效值**。
        #   此前 `meta.params` 只记 topdown_v9 的 argparse 值，于是同一份产物里
        #   `params.max_hold=0 / trail_give=0`，而逐笔 `exit_rules` 里 `max_hold` 出现 73 次、
        #   `trail_give` 25 次 ⇒ 自相矛盾。任何按 params 复现的人都会跑出另一套策略。
        #   现把 factorial 注入的买点参数与 risk 组合**写回 params**，并新增 alignment_study。
        effective = dict(report["meta"].get("params") or {})
        effective.update(profile.get("params") or {})
        if risk_active:
            effective.update(risk_profile)
        # ★★ 2026-12-09（六规则下沉）：四个 MA 窗口由**档案名**注入（`bull_5_20_60` 之类），
        #   argparse 侧是空串 ''。若照抄 argparse 值，meta.params 又会自相矛盾
        #   （逐笔里 `stock_lost_bull_5_10_20` 生效、params 却写 ''）—— 这正是 A2 修掉的老问题。
        #   因此沿用 A2 的原则：meta.params 必须自描述**真实生效值**，从档案名解析后写回。
        #   解析不出三元组就保持原值（不放行猜测）；'any' 之类无窗口档案必然是空串。
        def _triple(name) -> str:
            match = re.search(r"(\d+)_(\d+)_(\d+)$", str(name or ""))
            return ",".join(match.groups()) if match else ""
        _aligned = exit_filter.aligned or {}
        for key, value in (
            ("entry_stock_ma_bull", _triple(profile.get("stock"))),
            ("entry_sector_ma_nonbear", _triple(profile.get("industry"))),
            ("exit_stock_trend_ma", _triple(_aligned.get("stock"))),
            ("exit_sector_trend_ma", _triple(_aligned.get("sector"))),
        ):
            if value:
                effective[key] = value
        report["meta"]["params"] = effective
        report["meta"]["alignment_study"] = dict(
            entry=f"{profile['stock']}__{profile['industry']}", sell=sell,
            stock=profile["stock"], industry=profile["industry"],
            windows=alignment.WINDOWS, risk=risk_profile if risk_active else None,
            source="research/rebuild/verify_factorial_direct.py",
        )
        # ★ 2026-12-08 审计（D4′）：把参数指纹写进产物，让「冻结档案」可核验。
        #   RULE_FREEZE_DATE 本身不会物理冻结参数；有了 params_snapshot.sha256，
        #   「改了 config 却没重跑基准」就能被 selftest 直接判红。
        report["meta"]["params_snapshot"] = V7.params_snapshot()
        check_key = "mapping_sha256" if prehistory_dir else "sha256"
        if report["meta"]["industry_etf"][check_key] != base["meta"]["industry_etf"][check_key]:
            raise ValueError("Official replay industry snapshot differs")
        if expected is not None:
            archived = study.read(expected)
            for field in ("trades", "open_positions"):
                if report[field] != archived[field]:
                    raise ValueError(f"Official replay {field} differs from {expected}")
        study.save(tmp, report)
        tmp.replace(out)
        print(f"{buy} x {sell}: {len(report['trades'])} closed, {len(report['open_positions'])} open")
    finally:
        sys.argv = previous
        tmp.unlink(missing_ok=True)


def reconcile(folder):
    """Compare official fills, pending sales, marked period NAV, wins and counts."""
    folder = Path(folder)
    summary = folder.parent / "core/summary.json"
    selected = study.read(summary)["selected"]
    selected["stock_bull_7_28_56"] = dict(buy=entries.CONTROL.replace("__any__any", "__bull_7_28_56__any"),
                                          sell=exits.BASELINE)
    ids, matrix, aliases = entries.load_entries()
    by_name = {name: i for i, group in enumerate(aliases) for name in group}
    keys = {v: k for k, v in ids.items()}
    grid = exits.ExitGrid()
    base = study.read(alignment.BASE)
    checked = {}
    for role in ("time_selected", "full_double", "full_net", "full_win", "stock_bull_7_28_56"):
        path = folder / (role + ".json")
        result = study.read(path)
        buy, sell = selected[role]["buy"], selected[role]["sell"]
        if (result["meta"]["factorial_pair"]["buy"], result["meta"]["factorial_pair"]["sell"]) != (buy, sell):
            raise ValueError(f"Wrong official profile at {path}")
        orders = [keys[k] for k in matrix[by_name[buy]] if k]
        expected = study.replay(orders, grid.lots(sell, orders))
        archive_file = summary.parent / "details" / (role + ".json")
        archive = study.read(archive_file) if role != "stock_bull_7_28_56" else None
        for key, batch in zip(("trades", "open_positions"), expected, strict=True):
            if result[key] != batch or (archive is not None and result[key] != archive[key]):
                raise ValueError(f"{role}/{key} differs from official replay")
        used = {r["c"] for group in (*expected, base["trades"], base["open_positions"]) for r in group}
        marks = {day: {c: {"close": grid.closes[c][i]} for c in used} for i, day in enumerate(grid.days)}
        fee = report_roundtrip_pct(result)
        nav = build_nav(result["trades"], marks, open_positions=result["open_positions"], cost_pct=fee,
                        start=grid.days[0], end=grid.days[-1], curve_decimals=None)
        if archive is not None and (archive["days"] != nav["days"] or any(
                not math.isclose(x, y, rel_tol=1e-12, abs_tol=1e-12)
                for x, y in zip(archive["net_nav"], nav["net_nav"], strict=True))):
            raise ValueError(f"{role} daily marked NAV differs from audit")
        periods = study.periods(nav, result["trades"], fee, frozen.PERIODS)
        for period, metrics in periods.items():
            if period not in selected[role]:
                continue
            for metric in ("net", "win", "wins", "n"):
                official, fast = metrics[metric], selected[role][period][metric]
                if official != fast and not math.isclose(official, fast, abs_tol=0.000055):
                    raise ValueError(f"{role}/{period}/{metric}: {official} vs {fast}")
        checked[role] = dict(buy=buy, sell=sell, periods=periods, closed=len(expected[0]), open=len(expected[1]),
                             drop_best=nav["closed_net_drop_best_pct"], report_sha256=frozen.digest(path))
        if role == "stock_bull_7_28_56":
            dates, trial, stress = diagnostics.day_stats(result, marks, fee, frozen.PERIODS["2026"])
            _, control, _ = diagnostics.day_stats(base, marks, fee, frozen.PERIODS["2026"])
            checked[role]["paired_2026"] = diagnostics.compare(control, trial, diagnostics.sampled_days(len(dates)))
            checked[role]["stress"] = stress
    destination = folder.parent / "verification.json"
    study.save(destination, dict(verified=checked, summary_sha256=frozen.digest(summary),
                                 market_sha256=frozen.MARKET_SHA))
    print(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--buy")
    parser.add_argument("--sell")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--warmup-mode", choices=("live", "legacy"), help="预热检验，默认沿用冻结报告参数")
    parser.add_argument("--risk-index", type=int, default=0, help="冻结持仓风控组合索引 0–80")
    parser.add_argument("--prehistory-dir", type=Path)
    parser.add_argument("--concept-members", choices=("legacy", "observed"))
    parser.add_argument("--fine-proxies", choices=("static", "observed"))
    parser.add_argument("--sector-source", choices=("sw2-etf-pit", "sw1-pit", "fine-pit", "fine-static"),
                        help="Replace the reference industry panel by an existing dated-membership panel")
    parser.add_argument("--reconcile", type=Path, help="Verify all saved official reports in this directory")
    parser.add_argument("--expected", type=Path, help="Compare closed and open lots with a detailed grid result")
    args = parser.parse_args()
    if args.reconcile:
        reconcile(args.reconcile)
    elif args.buy and args.sell and args.out:
        run(args.buy, args.sell, args.out, args.expected, args.sector_source, args.warmup_mode,
            prehistory_dir=args.prehistory_dir, risk_index=args.risk_index,
            concept_members=args.concept_members, fine_proxies=args.fine_proxies)
    else:
        parser.error("provide --reconcile DIR or --buy, --sell and --out")
