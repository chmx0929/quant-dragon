"""只在留存同时点成分的窗口衡量两个群组的重合度。结果只用于诊断，不改变交易。"""

from __future__ import annotations

from bisect import bisect_right
import numpy as np
import pandas as pd

from engine.v7_members import observed_updates
from .common import END, OUT, START, POOLS, save
from research.subjective.corelab.common import OUT as PRICES


def sources():
    catalog = pd.read_csv(OUT / "theme_filter.csv")
    return observed_updates(
        {code: dict(code=code) for code in catalog[catalog.allowed].code},
        cutoff="20:00:00",
        through=END,
    )


def main():
    obs = sources()
    stamps = sorted(obs)
    if not stamps:
        raise ValueError("没有可用的真实成分观测")
    with np.load(PRICES / "prices.npz", allow_pickle=False) as data:
        days = data["days"]
        cut = int(np.searchsorted(days, END, side="right"))
        codes = data["codes"]
        suitable = data["valid"][:cut] & data["seasoned"][:cut]
    columns = {c: i for i, c in enumerate(codes)}
    effective = {}
    coverage = []
    for i, d in enumerate(days[:cut]):
        if d < START:
            continue
        k = bisect_right(stamps, d) - 1
        if k < 0:
            continue
        recorded = stamps[k]
        universe = {
            name: {columns[c] for c in cs if c in columns and suitable[i, columns[c]]}
            for name, cs in obs[recorded].items()
        }
        effective[i] = universe
        coverage.append(
            dict(
                day=str(d),
                as_of=recorded,
                groups=len(universe),
                names=len(set().union(*universe.values())),
            )
        )
    rows = []
    counts = {}
    for src in POOLS:
        z = pd.read_parquet(OUT / f"waves_{src}_{END}.parquet")
        r = pd.read_parquet(
            OUT / f"roles_{src}_{END}.parquet", columns=["wave", "j", "t"]
        )
        r = r[r.t.isin(effective)]
        cores = {k: set(a.j) for k, a in r.groupby("wave")}
        eligible = z[z.confirm_idx.isin(effective)]
        counts[src] = len(eligible)
        for w in eligible.itertuples():
            i = w.confirm_idx
            universe = effective[i]
            group = set(w.members)
            if src == "theme":
                if w.group not in universe:
                    continue
                focus = w.group
            else:
                # 价格群没有主题名。先要求锚点属于该主题，再按集合交并比取最大值，仅作事后描述。
                anchor = columns[w.group]
                labels = [k for k, v in universe.items() if anchor in v]
                if not labels:
                    continue
                focus = max(
                    labels,
                    key=lambda k: len(group & universe[k]) / len(group | universe[k]),
                )
                group.discard(anchor)
            real = set(universe[focus])
            if src == "peer":
                real.discard(anchor)
            if not real or not group:
                continue
            common = len(real & group)
            core = cores.get(w.wave, set()) & group
            rows.append(
                dict(
                    source=src,
                    day=str(days[i]),
                    wave=w.wave,
                    code=focus,
                    detected=len(group),
                    observed=len(real),
                    overlap=common,
                    core=len(core),
                    hits=len(core & real),
                    precision=common / len(group),
                    recall=common / len(real),
                    jaccard=common / len(group | real),
                    uniform=len(real) / int(suitable[i].sum()),
                )
            )
    df = pd.DataFrame(rows)
    output = {}
    for src, part in df.groupby("source"):
        output[src] = dict(
            waves=counts[src],
            matched=len(part),
            groups=part.code.nunique(),
            precision=part.overlap.sum() / part.detected.sum(),
            recall=part.overlap.sum() / part.observed.sum(),
            median_jaccard=part.jaccard.median(),
            core=part.hits.sum() / part.core.sum(),
            random=(part.uniform * part.detected).sum() / part.detected.sum(),
        )
    df.to_csv(OUT / "membership.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(coverage).to_csv(
        OUT / "membership_days.csv", index=False, encoding="utf-8-sig"
    )
    report = dict(
        earliest=stamps[0],
        available=len(coverage),
        first=coverage[0],
        last=coverage[-1],
        data=output,
    )
    save(OUT / "membership.json", report)
    print(report)


if __name__ == "__main__":
    main()
