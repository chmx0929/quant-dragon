"""与卖出日期矩阵相独立地从每笔拟单逐日推进并核对零费用账户。"""

from contextlib import contextmanager
from unittest.mock import patch
import argparse
import json
import gc
import numpy as np
import pandas as pd
from ..settings import require
from . import (
    gross,
    gross_sweep as gs,
    panel,
    sweep,
    manual,
    assessment,
    tradepack,
    verify_open,
    metrics,
    recipes,
)
from .common import init, dump, digest, table


@contextmanager
def checks():
    with (
        patch.object(assessment, "COUNTS", gs.STATS),
        patch.object(assessment, "OBJECTIVES", gs.OBJ),
        patch.object(verify_open, "COST", 0.0),
    ):
        yield


def archived(account, rule):
    x = account.rules.iloc[rule.entry].to_dict()
    sale = account.sells[rule.sell]._asdict()
    sale["stop_loss"] = sale.pop("stop")
    return dict(
        entry=rule.entry,
        market=rule.market,
        cap=rule.cap,
        sell=rule.sell,
        market_name=account.labels[rule.market],
        gap_bp=recipes.GAPS[rule.cap],
        **x,
        **sale,
    )


def beats(d, ref, prefix=""):
    return bool(
        d[prefix + "equity"] > ref[0] + 1e-10
        and d[prefix + "dd"] <= ref[1] + 1e-12
        and d[prefix + "win"] >= ref[2] - 1e-12
    )


def manual_scores(v, ref, first, model):
    result = np.full(14, -1.0)
    n = w = 0
    eq = 1.0
    few = 10**6
    for i in range(5):
        y = first + i
        prefix = str(y) + "_"
        n += v[prefix + "n"]
        w += v[prefix + "w"]
        eq *= v[prefix + "equity"]
        if i < int(model):
            continue
        few = min(few, v[prefix + "n"])
        if (
            n >= 12 * (i + 1 - int(model))
            and few >= 4
            and w * 5 >= 3 * n
            and v["upto" + str(i)] <= 0.20 + 1e-12
        ):
            result[i] = eq
        if i in (2, 3):
            result[i + 3] = eq
    gross_value = v["equity"]
    dd = v["dd"]
    if n and w * 20 >= 13 * n and dd <= 0.15 + 1e-12:
        result[7] = gross_value
    result[8] = gross_value
    if dd <= ref[1] + 1e-12:
        result[9] = gross_value
    if beats(v, ref):
        result[10] = gross_value
        if beats(v, ref[3:], "late_"):
            result[11] = gross_value
    if gross_value > ref[0] + 1e-10:
        if dd <= ref[1] + 1e-12:
            result[12] = v["win"]
        if v["win"] >= ref[2] - 1e-12:
            result[13] = 1 - dd
    return result


def stats(h, o, first, model, ref):
    v = gross.split(h, o, first)
    arr = np.r_[1.0, h.nav.to_numpy()]
    dates = h.day.to_numpy(str)
    roll = np.maximum.accumulate(1 - arr / np.maximum.accumulate(arr))
    for i in range(5):
        v["upto" + str(i)] = roll[
            np.searchsorted(dates, str(first + i) + "1231", side="right")
        ]
    obj = manual_scores(v, ref, first, model)
    for i in range(5):
        v.pop("upto" + str(i))
    return v, obj


def validate(account, rule, z, first, strict=True):
    h, o = gross.exact(account, rule)
    stat, scores = stats(h, o, first, z.model, z.control.vector)
    if strict:
        diff = verify_open.check_account(z, rule, h, o)
        future = verify_open.current_series(z, rule)
        v, _ = gs.assess(future, rule.sell, z.data)
        require(
            np.allclose(scores, v, rtol=1e-10, atol=1e-9),
            f"目标值或约束不符 {rule} {scores} {v}",
        )
    else:
        diff = 0.0
    return h, o, stat, scores, diff


def attach(a, account, mode, scope, kind, folder, source, sample, first=2022):
    b = tradepack.create(a, mode, scope, source)
    z = assessment.inputs(b, kind in ("learn", "mix"))
    with checks():
        info, best = verify_open.verify_parts(z, folder, source)
        require(info["checks"] > 0 and info["error"] < 1.0e-9, "缺少 CPU 验证")
        account.attach(mode, scope, kind, source)
        require(np.array_equal(account.gates, z.gate), "大盘过滤矩阵不符")
        chosen = {}
        entries = []
        daily = []
        tickets = []
        errors = []
        audit = 0

        def emit(name, rule, metric=None):
            fixed = isinstance(rule, manual.Rule)
            h, o, v, scores, err = validate(account, rule, z, first, fixed)
            exposure = (
                archived(account, rule)
                if fixed
                else dict(
                    schedule=json.dumps(
                        {
                            y: vars(c)
                            if hasattr(c, "__dict__")
                            else [c.entry, c.market, c.cap, c.sell]
                            for y, c in rule.items()
                        },
                        sort_keys=True,
                    )
                )
            )
            if metric is not None:
                val = scores[gs.OBJ.index(name)]
                require(
                    val >= 0 and np.isclose(metric, val, atol=1e-9, rtol=1e-10),
                    f"{name}冠军复算错误",
                )
            errors.append(err)
            entries.append(dict(objective=name, **exposure, **v))
            daily.append(h.assign(objective=name))
            if len(o):
                tickets.append(o.assign(objective=name))

        for row in best.itertuples():
            current = manual.Rule.from_row(row)
            chosen[row.objective] = current
            emit(row.objective, current, row.metric)
        for goal, tail in (
            ("walk", "pick"),
            ("walk_return", "return"),
            ("walk_gain", "gain"),
            ("walk_hit", "hit"),
            ("walk_safe", "safe"),
        ):
            rules = {}
            for i in range(4):
                key = (tail if i >= 2 else "pick") + str(22 + i)
                if key in chosen:
                    rules[first + i + 1] = chosen[key]
            # 不把没有后两年目标的半截组合当成完整的年度切换。
            if len(rules) == 4:
                emit(goal, rules)
        rng = np.random.default_rng(511923)
        sizes = [len(account.series), len(z.cal), len(recipes.GAPS), len(account.sells)]
        for i in range(sample):
            rule = manual.Rule(*(int(rng.integers(n)) for n in sizes))
            h, o, _, _, err = validate(account, rule, z, first)
            errors.append(err)
            audit += len(o)
        result = pd.DataFrame(entries)
        table(folder / "report.csv", result)
        table(folder / "daily.parquet", metrics.joined(daily))
        table(folder / "orders.parquet", metrics.joined(tickets))
        files = {
            f: digest(folder / f)
            for f in (
                "best.csv",
                "daily.parquet",
                "orders.parquet",
                "report.csv",
                "status.json",
            )
        }
        dump(
            folder / "acceptance.json",
            dict(
                version=info["version"],
                sha256=files,
                checks=info["checks"],
                max_error=max(errors),
                random=sample,
                random_entries=audit,
                signals=len(best),
                start=first,
            ),
        )
        print(kind, mode, info["total"], "checks", sample, max(errors), flush=True)
        print(
            result[
                [
                    "objective",
                    "n",
                    "win",
                    "equity",
                    "dd",
                    "late_win",
                    "late_equity",
                    "late_dd",
                ]
            ]
            .round(5)
            .to_string(index=False),
            flush=True,
        )


def read(mode, scope, kind):
    folder = gs.location(mode, scope, kind)
    doc = json.loads((folder / "acceptance.json").read_bytes())
    for f, h in doc["sha256"].items():
        require(h == digest(folder / f), "验收文件变化 " + str(folder / f))
    return pd.read_csv(folder / "report.csv", float_precision="round_trip")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--pool", default="all")
    cli.add_argument("--kind", default="lagged")
    cli.add_argument(
        "--modes", nargs="+", default=["priority", "agree", "clear", "backed"]
    )
    cli.add_argument("--sample", type=int, default=147)
    opt = cli.parse_args()
    init()
    a = panel.assets()
    account = manual.Account(a)
    with gs.activate():
        for mode in opt.modes:
            folder = gs.location(mode, opt.pool, opt.kind)
            source = sweep.query(mode, opt.pool, opt.kind)
            attach(a, account, mode, opt.pool, opt.kind, folder, source, opt.sample)
            gc.collect()


if __name__ == "__main__":
    main()
