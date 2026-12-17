"""Render the review tables directly from the shipped small CSV/JSON files, without research caches."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
DATA = HERE / "records"
DOCUMENT = HERE.parents[2] / "docs/A21337_VALIDATION.md"
WINDOWS = ("20110101", "20170101", "20200101", "20220101", "20240101", "20250116")
LABELS = ("2011–2016", "2017 起", "2020 起", "2022 起", "2024 起", "2025-01-16 起")
STOP = "20261204"


def rows(name):
    with (DATA / name).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def table(header, contents):
    def line(cells):
        assert len(cells) == len(header)
        return "| " + " | ".join(cells) + " |"

    return "\n".join(
        [
            line(header),
            line(["---"] + ["---:"] * (len(header) - 1)),
            *map(line, contents),
        ]
    )


def take(rows, **conditions):
    hits = [item for item in rows if all(item[k] == v for k, v in conditions.items())]
    if len(hits) != 1:
        raise ValueError((conditions, len(hits)))
    return hits[0]


def pct(value, positive=False):
    if value is None or value == "":
        return "—"
    return (f"{float(value):+,.2%}" if positive else f"{float(value):,.2%}").replace(
        "-", "−"
    )


def metric(row):
    return [
        row["w"] + "/" + row["n"] + " · " + pct(row["rate"]),
        pct(row["gain"], True),
        pct(row["dd"]),
    ]


def render():
    annual = rows("annual.csv")
    studies = rows("assumptions.csv")
    components = rows("components.csv")
    bench = rows("benchmark.csv")
    proof = json.loads((DATA / "reconciliation.json").read_bytes())

    def get(w, k="matched", year="total"):
        return take(annual, window=w, variant=k, period=year)

    def sensitivity(w, key):
        return take(studies, window=w, through=STOP, variant=key)

    pair = ["盈利/平仓 · 胜率", "收益", "最大回撤"]

    def duo(a, b):
        return [*(a + x for x in pair), *(b + x for x in pair)]

    result = {}
    result["windows"] = table(
        ["空仓起点", *duo("核验后", "仅直接")],
        [
            [label, *metric(get(w)), *metric(get(w, "direct_only"))]
            for w, label in zip(WINDOWS, LABELS, strict=True)
        ],
    )
    result["versus"] = table(
        ["年份", *duo("限价版", "旧版")],
        [
            [
                "全段" if y == "total" else y,
                *metric(get("20220101", "matched", y)),
                *metric(get("20220101", "original_tuned2026", y)),
            ]
            for y in ["2022", "2023", "2024", "2025", "2026", "total"]
        ],
    )
    result["bridge"] = table(
        ["2022 年起的不同口径", *pair],
        [
            [label, *metric(get("20220101", k))]
            for k, label in [
                ("original_tuned2026", "旧版原始模拟"),
                ("open_cancel", "旧开盘筛单，修订风险，按限价满额预留"),
                ("full", "全天有效，按限价满额预留"),
                ("matched", "全天有效，按限价预留一半"),
                ("direct_only", "预留一半，只认直接竞价"),
            ]
        ],
    )
    result["years"] = table(
        ["年份", *duo("核验后", "仅直接")],
        [
            [
                str(y),
                *metric(get(w, "matched", str(y))),
                *metric(get(w, "direct_only", str(y))),
            ]
            for y in range(2011, 2027)
            for w in ["20110101" if y < 2017 else "20170101"]
        ],
    )
    lines = []
    for w, label in zip(WINDOWS, LABELS, strict=True):
        m = proof[w + "_matched"]["intraday"]
        lines.append(
            [
                label,
                str(m["verified"]) + "/" + str(m["symbol_days"]),
                pct(m["close_dd"]),
                pct(m["observed"]["dd"]),
                pct(m["conservative"]["dd"]),
            ]
        )
    result["minute"] = table(
        ["起点", "分钟通过/证券日", "收盘回撤", "分钟路径回撤", "分钟不利顺序回撤"],
        lines,
    )
    order = [
        ("matched", "实际模型口径"),
        ("quarter", "25% 预算"),
        ("full", "100% 预算"),
        ("one_tick", "双边各差一分"),
        ("later", "额外等一日卖出"),
        ("floor", "跌停开盘当日延卖"),
        ("touch", "只触价也算成交"),
        ("direct_only", "只认直接竞价"),
        ("no_improvement", "每笔不利价"),
    ]
    result["stress"] = table(
        ["2020 年起", *pair],
        [[label, *metric(sensitivity("20200101", k))] for k, label in order],
    )
    cases = [
        ("fixed", "完整规则"),
        ("no_peer_gate", "去掉同群门槛"),
        ("no_peer_score", "去掉同群分数"),
        ("no_peers", "完全去掉同群"),
        ("second", "只取原第二名"),
        ("no_market", "不设市场门"),
    ]
    result["components"] = table(
        ["2020 年起", *pair],
        [
            [
                label,
                *metric(
                    take(
                        components,
                        window="20200101",
                        variant="matched",
                        test=k,
                        through=STOP,
                    )
                ),
            ]
            for k, label in cases
        ],
    )
    lines = []
    for w, label in zip(WINDOWS, LABELS, strict=True):
        values = []
        for weight in ["1", "0.5"]:
            b = take(
                bench,
                window=w,
                benchmark="H00300.CSI",
                variant="matched",
                initial_share=weight,
            )
            assert b["days"] == get(w)["trading_days"]
            values.extend([pct(b["total"], True), pct(b["drawdown"])])
        lines.append([label, *metric(get(w))[1:], *values])
    result["benchmark"] = table(
        [
            "起点",
            "策略收益",
            "策略回撤",
            "指数收益",
            "指数回撤",
            "半额指数收益",
            "半额指数回撤",
        ],
        lines,
    )
    draws, ranks = rows("pool_draws.csv"), rows("pool_ranks.csv")
    pool = []
    for start, stop, label in (
        ("20110101", "20161230", "2011–2016"),
        ("20170101", "20211231", "2017–2021"),
        ("20220101", "20241231", "2022–2024"),
        ("20250116", STOP, "直接竞价起"),
        ("20200101", STOP, "2020 起"),
    ):
        key = dict(mode="matched", start=start, end=stop)
        fixed = take(ranks, rank="fixed", **key)
        full = take(draws, pool="all", **key)
        pair_draw = take(draws, pool="pair", **key)
        pool.append(
            [
                label,
                fixed["opportunities"],
                fixed["median"],
                pct(fixed["gain"], True),
                pct(full["gain_median"], True),
                pct(pair_draw["gain_median"], True),
                pct(pair_draw["gain_at_least"]),
            ]
        )
    result["pool"] = table(
        [
            "区间",
            "入围日",
            "入围数中位",
            "固定首名收益",
            "全池随机收益中位",
            "前二随机收益中位",
            "前二随机达到首名的比例",
        ],
        pool,
    )
    tests = rows("multiple_tests.csv")
    comparison = []
    for key, label in zip(WINDOWS, LABELS, strict=True):
        for variant in ("matched", "direct_only"):
            if key == "20250116" and variant == "direct_only":
                continue
            note = "核验估价" if variant == "matched" else "仅直接证据"
            if key == "20250116":
                note = "两者相同"
            row = [label, note]
            for length in ("20", "60"):
                pick = take(
                    tests, start=key, mode=variant, base="half_index", block=length
                )
                n = int(pick["replicates"])
                for k in ("fixed_hits", "family_hits"):
                    hits = int(pick[k])
                    row.append(f"{hits:,} / {n:,}")
            comparison.append(row)
    result["selection_cost"] = table(
        [
            "空仓起点",
            "开盘估价",
            "20 日块只看固定",
            "20 日块每次取最高",
            "60 日块只看固定",
            "60 日块每次取最高",
        ],
        comparison,
    )
    interrupted = rows("missed_mornings.csv")
    worst, draws_by_day = [], []
    for start, label, mode in (
        ("20110101", "2011–2016", "matched"),
        ("20200101", "2020 起", "matched"),
        ("20200101", "2020 起仅直接证据", "direct_only"),
        ("20250116", "直接竞价起", "matched"),
    ):
        for length in ("1", "5"):
            key = dict(start=start, mode=mode, block=length)
            single = take(interrupted, kind="single", **key)
            draw = take(interrupted, kind="draw", **key)
            worst.append(
                [
                    label,
                    length,
                    single["worst_date"],
                    pct(single["rate_worst_return"]),
                    pct(single["gain_worst_return"], True),
                    pct(single["dd_worst_return"]),
                    single["peak_date"],
                    pct(single["max_dd"]),
                ]
            )
            draws_by_day.append(
                [
                    label,
                    length,
                    pct(draw["rate_p50"]),
                    pct(draw["gain_p05"], True),
                    pct(draw["gain_p50"], True),
                    pct(draw["gain_p95"], True),
                    pct(draw["dd_p50"]),
                    pct(draw["dd_p95"]),
                ]
            )
    result["outage"] = table(
        [
            "空仓起点",
            "天数",
            "最低收益中断首日",
            "该次胜率",
            "该次收益",
            "该次回撤",
            "最大回撤中断首日",
            "最坏回撤",
        ],
        worst,
    )
    result["outage_draw"] = table(
        [
            "空仓起点",
            "组长",
            "胜率中位",
            "收益 5% 分位",
            "收益中位",
            "收益 95% 分位",
            "回撤中位",
            "回撤 95% 分位",
        ],
        draws_by_day,
    )
    return result


def update(source):
    for key, text in render().items():
        begin = f"<!-- RESULTS:{key} -->"
        end = f"<!-- END:{key} -->"
        assert source.count(begin) == 1
        pattern = re.escape(begin) + "(?:.*?" + re.escape(end) + ")?"
        source = re.sub(
            pattern,
            lambda _: begin + "\n" + text + "\n" + end,
            source,
            count=1,
            flags=re.S,
        )
    return source


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    p.add_argument("--check", action="store_true")
    opts = p.parse_args()
    if opts.check and opts.write:
        p.error("Choose only one of --check and --write")
    raw = DOCUMENT.read_text(encoding="utf8")
    new = update(raw)
    if opts.write:
        DOCUMENT.write_text(new, encoding="utf8", newline="\n")
    elif raw != new:
        raise SystemExit(
            "The evidence tables have changed. Review the records before regeneration."
        )
    print(len(render()), "tables", len(new))
