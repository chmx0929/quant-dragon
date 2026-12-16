"""公告证据重建股票池并更新全部历史入选与执行。"""

import argparse
from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import (
    announced_input as ai,
    issue_runner as run,
    issue_radar as rd,
    menu_cases as mc,
    month_shuffle as ms,
    nominal,
    relearn as rl,
    risk_candidates as rc,
    risk_channels as channel,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = rc.DIR / "comparison"


def differences(p, days, original, accepted, masks):
    before, sold = original
    a, b = accepted
    close, opened = masks
    pos = np.searchsorted(np.asarray(p.days), days)
    require(np.array_equal(np.asarray(p.days)[pos], days), "交易日错位")
    t, x = np.where((before != a) | (sold != b))
    out = pd.DataFrame(dict(expert=t, signal=days[x]))
    for label, plan, sales in (("old", before, sold), ("new", a, b)):
        j = plan[t, x]
        col = np.r_[np.asarray(p.codes), np.array([""])]
        out[label] = col[j]
        out[label + "_fills"] = sales[t, x] >= 0
    for key, mask, offset in (("dropped", close, 0), ("denied", opened, 1)):
        j = before[t, x]
        eligible = (j >= 0) & ((pos[x] + offset) < len(mask))
        tag = np.zeros(len(x), bool)
        tag[eligible] = mask[pos[x[eligible]] + offset, j[eligible]]
        out[key] = tag
    return out


def generate(early, selected):
    tic = perf_counter()
    stage = rl.STAGES[int(not early)]
    with rc.base(early) as (b, rows, old):
        original = [nominal.reference(early, k) for k in (1, 2, 3)]
        flags = ms.eligibility(b.a)
        revised = list(ai.extra_grants(b.a.p, flags))
        for i, mask in ai.masks(b.a.p, old, selected):
            settings = revised if i else flags
            rule = ai.RULES[i]
            dest = DIR / str(i) / stage
            dest.mkdir(parents=True, exist_ok=True)
            p, s, stats = run.changed(b, rows, settings, mask, original)
            if i == 0:
                require(
                    all(
                        np.array_equal(p[k], x) and np.array_equal(s[k], y)
                        for k, (x, y) in enumerate(original)
                    ),
                    "原始决策变化",
                )
            z = differences(
                b.a.p,
                b.dates,
                original[1],
                (p[1], s[1]),
                (mask[0] | settings[1][0], mask[1] | settings[1][1]),
            )
            if rule.provider:
                require((z.dropped | z.denied).all(), "并集口径中有其他差异")
            table(dest / "changes.parquet", z)
            files = ["changes.parquet", "series.npz", "masks.npz"]
            if not early:
                close, morning = settings[1]
                with mc.rebuilt(b, p[1], close | mask[0], morning | mask[1]) as cur:
                    run.control(cur, dest, i == 0)
                files.extend(["control.csv", "tape.parquet", "daily.parquet"])
            np.savez_compressed(
                dest / "series.npz",
                picks=p,
                sold=s,
                days=b.dates,
                codes=np.array(b.a.p.codes, dtype=str),
            )
            np.savez_compressed(
                dest / "masks.npz",
                days=b.a.p.days,
                codes=b.a.p.codes,
                close=b.a.risk.all | settings[1][0] | mask[0],
                pre=b.a.risk.morning | settings[1][1] | mask[1],
            )
            dump(
                dest / "audit.json",
                dict(
                    label=rule.label,
                    source=digest(__file__),
                    parent=digest(ai.DIR / "audit.json"),
                    differences=len(z),
                    files={f: digest(dest / f) for f in files},
                    **stats,
                ),
            )
            print(
                stage,
                i,
                rule.label,
                len(z),
                stats,
                round(perf_counter() - tic, 2),
                flush=True,
            )


def compare(selected):
    with patch.object(rd, "RULES", ai.RULES):
        run.regrade(DIR, selected)
        run.summarize(DIR, selected)


def channels(choice):
    with (
        patch.object(run, "DIR", rc.DIR),
        patch.object(channel, "DIR", rc.DIR / "channels"),
    ):
        channel.run_trial("comparison", choice)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "task", choices=["past", "recent", "grade", "summary", "all", "channels"]
    )
    cli.add_argument("--include", nargs="+", type=int)
    a = cli.parse_args()
    init()
    selected = a.include or list(range(len(ai.RULES)))
    if a.task in ("past", "all"):
        generate(True, selected)
    if a.task in ("recent", "all"):
        generate(False, selected)
    if a.task in ("grade", "all"):
        compare(selected)
    if a.task == "summary":
        with patch.object(rd, "RULES", ai.RULES):
            run.summarize(DIR, selected)
    if a.task == "channels":
        for i in a.include or [5, 16]:
            channels(i)


if __name__ == "__main__":
    main()
