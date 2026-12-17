"""Export small, deterministic review records from the original frozen studies.

Rerender only after verifying both lock files. Never transfer credentials, raw
market panels, training weights, private paths, or service responses into docs.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json

import numpy as np
import pandas as pd

from config import a21337 as cfg
from . import dashboard as dash, lock, sizing, trade_audit
from .data import ARTIFACTS, OUT, END, ROOT, read, digest

EV = OUT / "evaluation"
EVIDENCE = dash.RECORDS
SUMMARY = "begin end trading_days n w rate gain dd end_held peak trough recovery holding_days".split()


def cut(row):
    return {key: row[key] for key in SUMMARY if key in row}


def encoded(data):
    return (
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        + "\n"
    ).encode("utf-8")


def csv(data):
    return (
        pd.DataFrame(data)
        .to_csv(index=False, lineterminator="\n", float_format="%.12g")
        .encode("utf-8-sig")
    )


def campaign():
    result = {}
    for family in ("rules", "trees", "neural", "price", "cashflow"):
        root = OUT / "campaign" / family
        meta = read(root / "manifest.json")
        offers = read(root / "offers.json")
        row = dict(
            ranks=len(read(OUT / (family + ".json"))),
            settings=(
                int(np.prod(meta["shape"][:-1])) if "shape" in meta else meta["size"]
            ),
            offer_comparisons=offers["orders"],
            source=digest(root / "manifest.json"),
        )
        if (root / "stagger.json").exists():
            row["stagger"] = read(root / "stagger.json")["size"]
            row["split"] = read(root / "split.json")
        result[family] = row
    result["routing"] = read(OUT / "campaign/routing/index.json")["count"]
    local = read(OUT / "review/neighborhood.json")
    result["robustness"] = dict(
        signals=local["signals"],
        per_signal=len(local["variations"]),
        total=local["total"],
    )
    return result


def selection():
    frozen = lock.verified()
    assert sizing.method() == "fixed_5000"
    assert digest(sizing.FILE) == cfg.CAPITAL_SHA
    assert frozen["selection_id"] == 1408
    selected = read(OUT / "review/selected.json")
    assert selected["decision"] == frozen["decision"]
    candidate = read(EV / "20240101/report.json")
    outcome = read(EV / "20240101/controls/decision.json")
    equity = read(EV / "equality.json")
    score_checks = [test for y in equity.values() for test in y["models"].values()]
    assert not outcome["passed"] and not outcome["checks"]["max_drawdown"]
    assert candidate["total"]["dd"] > frozen["review"]["max_drawdown"]
    capital = read(sizing.FILE)
    assert capital["source"] == "a21337_tuned2026"
    assert cfg.BUDGET_BP == 5000 and capital["selection"]["selected"] == "fixed_5000"
    return dict(
        search=campaign(),
        frozen=dict(
            sha=digest(OUT / "freeze.json"),
            **{
                k: frozen[k]
                for k in [
                    "utc",
                    "develop",
                    "validation",
                    "purge_sessions",
                    "review",
                    "sources",
                ]
            },
            **selected,
        ),
        challenger=dict(
            total=cut(candidate["total"]),
            annual={k: cut(v) for k, v in candidate["annual"].items()},
            outcome=outcome,
            scores=sum(z["n"] for z in score_checks),
            unequal=sum(z["unequal"] for z in score_checks),
            independent=read(EV / "ledger.json"),
        ),
        incumbent=dict(
            sha=cfg.CAPITAL_SHA,
            **{
                k: capital[k]
                for k in [
                    "source",
                    "source_fingerprint",
                    "utc",
                    "entry",
                    "exit",
                    "pricing",
                    "selection",
                    "sources",
                ]
            },
        ),
        deployed=dict(
            profile=cfg.RULE_PROFILE,
            fingerprint=cfg.FINGERPRINT,
            effective=cfg.EFFECTIVE,
            budget=cfg.BUDGET_BP,
            seeds=cfg.SEEDS,
            receipt_cutoff=cfg.MORNING_STOP,
        ),
    )


def references():
    home = ARTIFACTS / "cninfo/papers"
    result = {}
    for name in ("orders", "order_windows"):
        original = read(home / (name + ".json"))
        checked = read(home / ("checks_" + name + ".json"))
        assert original.keys() == checked.keys()
        for aid, entry in sorted(original.items()):
            info = {k: entry[k] for k in ("code", "day", "url")}
            assert info["url"].startswith("https://static.cninfo.com.cn/finalpage/")
            assert info["url"].lower().endswith("/" + aid + ".pdf")
            info.update(sha256=checked[aid]["sha256"])
            assert result.setdefault(aid, info) == info
    coverage = read(ARTIFACTS / "cninfo/order_review/coverage.json")
    counts = {k: v for k, v in coverage.items() if k != "files"}
    counts["empty_around"] = read(ARTIFACTS / "cninfo/order_review/adjacent.json")
    return dict(sources=result, coverage=counts)


def stats(variant, start, report):
    base = dict(variant=variant, window=start, through=report["total"]["end"])
    return [
        dict(**base, period=k, **cut(q))
        for k, q in [("total", report["total"]), *report["annual"].items()]
    ]


def ranking_controls():
    meta = read(dash.SOURCE / "pool_control.json")
    assert meta["seed"] == 20261217 and meta["samples"] == 4096
    payload = {}
    for name, count in (("pool_draws.csv", 32), ("pool_ranks.csv", 80)):
        path = dash.SOURCE / name
        assert meta["files"][name] == digest(path)
        table = pd.read_csv(path)
        assert len(table) == count and set(table["mode"]) == {"matched", "direct_only"}
        payload[name] = csv(table)
    source = dash.SOURCE / "multiple_tests.csv"
    study = read(dash.SOURCE / "multiple_tests.json")
    assert digest(source) == study["sha"]
    sample = pd.read_csv(source)
    assert len(sample) == 48 and (sample.paths == 2001).all()
    assert (sample.replicates == 4000).all()
    payload[source.name] = csv(sample)
    source = dash.SOURCE / "missed_mornings.csv"
    verification = read(source.with_suffix(".json"))
    assert verification["sha"] == digest(source)
    assert len(verification["windows"]) == 12
    assert all(r["worst"] < 1.0e-10 for r in verification["windows"])
    sample = pd.read_csv(source, dtype={"worst_date": str, "peak_date": str})
    assert len(sample) == 48 and sample.trials.sum() == verification["total"]
    assert sample.loc[sample.kind.eq("draw"), "trials"].eq(4096).all()
    payload[source.name] = csv(sample)
    return payload


def evidence():
    series = []
    assumptions = []
    proof = {}
    stability = {}
    components = []
    windows = 0
    for when in ("earlier", ""):
        root = dash.SOURCE / when
        info = read(root / "study.json")
        assert info["fingerprint"] == cfg.FINGERPRINT
        assert info["comparison_sha"] == digest(root / "comparisons.csv")
        stop = "20161230" if when else END
        for row in info["studies"]:
            assumptions.append(
                dict(
                    variant=row["study"],
                    window=row["from_date"],
                    through=row["through_date"],
                    **cut(row),
                )
            )
        for start in info["windows"]:
            primary = root / "matched" / (start + "_" + stop)
            windows += 1
            for mode in ("matched", "direct_only", "full", "open_cancel"):
                folder = root / mode / (start + "_" + stop)
                source = read(folder / "report.json")
                series.extend(stats(mode, start, source))
                if mode not in dash.MODES:
                    continue
                minute = read(folder / "minute_review.json")
                ledger = read(folder / "cash_proof.json")
                path = read(folder / "production.json")
                assert (
                    path["fingerprint"] == cfg.FINGERPRINT
                    and ledger["closed"] == source["total"]["n"]
                )
                assert ledger["abs_error"] < 1e-9 and path["max_error"] < 1e-9
                proof[start + "_" + mode] = dict(
                    ledger=ledger,
                    model=path,
                    intraday={k: v for k, v in minute.items() if k != "unverified"},
                    unverified=len(minute["unverified"]),
                    blocks=source["blocks"],
                    removed=source["removed"],
                    by_branch=source["by_branch"],
                    inputs={
                        n: digest(folder / n)
                        for n in (
                            "orders.csv",
                            "daily.csv",
                            "cash_proof.csv",
                            "production.json",
                            "minute_review.json",
                        )
                    },
                )
            if (primary / "stability.json").exists():
                st = read(primary / "stability.json")
                stability[start] = {
                    k: st[k]
                    for k in [
                        "same_pattern",
                        "nearby_risk",
                        "threshold_jitter",
                        "miss_10",
                        "miss_25",
                        "restart",
                    ]
                }
        for v in read(root / "components/report.json"):
            for k, r in v["summary"].items():
                paired = v["paired_log_ratio"]["60"].get(k, {})
                components.append(
                    dict(
                        variant=v["study"],
                        window=v["start"],
                        through=v["end"],
                        test=k,
                        **cut(r),
                        log_gap_05=paired.get("p05"),
                        log_gap_95=paired.get("p95"),
                    )
                )
        for name in ("with_proxy", "direct_only"):
            diag = read(root / "transfer" / name / "report.json")
            stability[("early_" if when else "recent_") + name] = {
                k: v for k, v in diag.items() if k != "annual"
            }
    assert windows == len(dash.PERIODS)
    series.extend(
        stats(
            "original_tuned2026",
            "20220101",
            read(EV / "comparison/20220101/report.json")["original"],
        )
    )
    series.extend(
        stats("challenger_1408", "20240101", read(EV / "20240101/report.json"))
    )
    return {
        **ranking_controls(),
        "annual.csv": csv(series),
        "assumptions.csv": csv(assumptions),
        "components.csv": csv(components),
        "reconciliation.json": encoded(proof),
        "stability.json": encoded(stability),
        "benchmark.csv": csv(pd.read_csv(dash.SOURCE / "benchmark.csv")),
        "lockdown.json": encoded(read(dash.SOURCE / "lockdown.json")),
    }


def cross_checks():
    result = {}
    for when in ("earlier", ""):
        name = "2011_2016" if when else "2017_2026"
        branch = dash.SOURCE / when
        root = branch / "independent"
        coverage = OUT / "verified/print_source" / when
        bounds = read(branch / "bounds/report.json")
        result[name] = dict(
            bands=read(branch / "price_audit/report.json"),
            prices=read(coverage / "coverage.json"),
            minute_price=[
                dict(start=x["start"], mode=x["mode"], **cut(x)) for x in bounds
            ],
            fresh=read(root / "counts.json"),
            decimal=read(root / "ledgers.json"),
            raw_clock=read(branch / "vintage_clock.json"),
            restored_clock=read(branch / "restored_clock.json"),
        )
        assert result[name]["fresh"]["wrong_bars"] == 0
    counts = trade_audit.collect()
    observed = pd.read_csv(
        dash.SOURCE / "opening_counts.csv", dtype={"start": str, "through": str}
    )
    assert observed.to_dict("records") == counts
    result["opening_counts"] = counts
    result["overlap"] = read(OUT / "verified/overlap.json")["all"]
    result["benchmark"] = read(dash.SOURCE / "benchmark.json")
    result["clocks"] = {
        name: read(dash.SOURCE / (name + ".json"))
        for name in ("prefixes", "formation", "rank_roundtrip")
    }
    quotes = read(dash.SOURCE / "preopen_quotes.json")
    assert quotes["source"] == digest(dash.SOURCE / "preopen_quotes.csv")
    assert quotes["fingerprint"] == cfg.FINGERPRINT and len(quotes["trials"]) == 12
    result["clocks"]["preopen"] = quotes
    result["clocks"]["book_drill"] = read(OUT / "book_drill.json")
    drill = read(OUT / "handoff_drill.json")
    result["clocks"]["handoff_drill"] = {
        k: drill[k]
        for k in (
            "fixture_only",
            "profile",
            "fingerprint",
            "handoff",
            "idempotent",
            "no_live_writes",
            "tamper_rejected",
            "prior_days",
            "synthetic_days",
            "table_width",
            "calls",
        )
    }
    result["clocks"]["interruptions"] = read(dash.SOURCE / "missed_mornings.json")
    result["clocks"]["early_effect"] = read(dash.SOURCE / "earlier/anchor_effect.json")
    result["clocks"]["final_early"] = read(dash.SOURCE / "earlier/final_clock.json")
    for row in (result["clocks"]["final_early"], result["2017_2026"]["restored_clock"]):
        assert row["failures"] == {} and row["fingerprint"] == cfg.FINGERPRINT
        assert row["compared"] == row["days"] * 2
        for key in (
            "valid_difference",
            "signal_change",
            "gate_difference",
            "pick_1277",
            "pick_2903",
            "score_1277",
            "score_2903",
            "funnel_1277",
            "funnel_2903",
        ):
            assert row["totals"][key] == 0, (row["begin"], key)
    result["rehearsal"] = {
        k: v for k, v in read(OUT / "rehearsal.json").items() if k != "dates"
    }
    result["source_files"] = {
        p.relative_to(OUT).as_posix(): digest(p)
        for p in [
            OUT / "old_anchors/sources.json",
            OUT / "extended_before_2010/manifest.json",
            OUT / "rehearsal.json",
            OUT / "float_recheck.json",
            OUT / "boundary_probe.json",
            OUT / "book_drill.json",
            OUT / "handoff_drill.json",
            OUT / "pages_audit.json",
            OUT / "supplement/summary.json",
            OUT / "market_recent.json",
            OUT / "reconstruction_past.json",
            OUT / "verified/verification/summary.json",
            OUT / "verified/earlier/verification/summary.json",
        ]
    }
    return result


def deployed_sources():
    result = {}
    for item in [
        ROOT / "config/a21337.py",
        ROOT / "engine/a21337_peer.py",
        ROOT / "scripts/a21337.py",
        ROOT / "online/__main__.py",
        *sorted((ROOT / "online/a21337").glob("*.py")),
        *[
            dash.HERE / n
            for n in (
                "price_audit.py",
                "benchmark.py",
                "lockdown.py",
                "tables.py",
                "horizon.py",
                "verify_records.py",
                "book_drill.py",
                "handoff_drill.py",
                "bundle.py",
                "historical_clock.py",
                "anchor_history.py",
                "extended_panel.py",
                "distant_panel.py",
                "aligned.py",
                "aligned_signal.py",
                "market_identity.py",
                "order_sources.py",
                "CONTROL_DESIGN.md",
                "pool_control.py",
                "draws.py",
                "multiple_tests.py",
                "MULTIPLE_TESTS.md",
                "missed_mornings.py",
                "trade_audit.py",
                "MISSED_MORNINGS.md",
                "rank_roundtrip.py",
                "issuer_windows.py",
                "stock_path.py",
                "morning_clock.py",
                "components.py",
                "settled.py",
                "cash_proof.py",
                "decision_path.py",
                "print_source.py",
                "dashboard.py",
                "review_template.html",
                "publication.py",
                "transfer.py",
                "minute_bound.py",
                "resilience.py",
            )
        ],
    ]:
        result[item.relative_to(ROOT).as_posix()] = digest(item)
    return result


def make():
    issued = selection()
    docs = references()
    source = cross_checks()
    checks = [
        x["fresh"] for x in source.values() if isinstance(x, dict) and "fresh" in x
    ]
    assert sum(x["orders"] for x in checks) == docs["coverage"]["inputs"]
    assert sum(x["bought"] for x in checks) == docs["coverage"]["bought"]
    assert dash.page(dash.dataset()) == dash.HTML.read_text(encoding="utf8")
    payloads = dict(evidence())
    payloads["order_sources.json"] = encoded(docs)
    payloads["decisions.json"] = encoded(issued)
    payloads["cross_checks.json"] = encoded(source)
    checksum = {k: sha256(v).hexdigest() for k, v in payloads.items()}
    payloads["manifest.json"] = encoded(
        dict(
            profile=cfg.RULE_PROFILE,
            fingerprint=cfg.FINGERPRINT,
            handoff=cfg.HANDOFF_SHA,
            handoff_input=cfg.HANDOFF_INPUT_SHA,
            execution=deployed_sources(),
            review=digest(dash.HTML),
            records=checksum,
        )
    )
    return payloads


def write(check):
    records = make()
    if not check:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
    for name, data in records.items():
        path = EVIDENCE / name
        if not check:
            tmp = path.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(path)
        assert path.read_bytes() == data, path
    print(
        "records",
        len(records),
        sum(map(len, records.values())),
        digest(EVIDENCE / "manifest.json"),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    write(p.parse_args().check)
