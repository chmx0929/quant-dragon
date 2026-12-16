"""在同一原池概念内测量直接的同伴联动。先剥离等权市场，再比较个股收益。"""

import argparse
import numpy as np
import pandas as pd
from numba import njit
from .. import peers
from ..settings import OUT, require
from .common import ROOT, init, table
from . import warmup

DIR = ROOT / "priority"
VARIANTS = (
    "priority",
    "strict",
    "group",
    "clear",
    "fresh",
    "loose",
    "broad",
    "theme",
    "income",
    "plain",
    "direct",
    "simple",
)


@njit(cache=True)
def corr2(ret, t, j, k, win):
    # 信号日涨幅不参与计算，不把单日异动本身当作同群证明。
    n = 0
    x = y = xx = yy = xy = 0.0
    for i in range(t - win, t):
        a, b = ret[i, j], ret[i, k]
        if not (np.isfinite(a) and np.isfinite(b)):
            continue
        n += 1
        x += a
        y += b
        xx += a * a
        yy += b * b
        xy += a * b
    denom = (n * xx - x * x) * (n * yy - y * y)
    if n * 5 < win * 4 or denom <= 1e-20:
        return -2.0
    return min(1.0, max(-1.0, (n * xy - x * y) / np.sqrt(denom)))


@njit(cache=True)
def adjacent(query, rv, valid, cols, times, last_bad, member):
    metrics = np.zeros((len(query), 9))
    for i in range(len(query)):
        t, j, k, w = query[i]
        if w < 0:
            continue
        count = 0
        j1 = j2 = -1
        high = second = -2.0
        total = up = strong = 0
        for other in cols[w]:
            if other < 0:
                break
            if (
                j == other
                or last_bad[t, other] >= times[w]
                or not valid[t, other]
                or not member[k, other]
            ):
                continue
            count += 1
            z = corr2(rv, t, j, other, 40)
            if z > high:
                high, second = z, high
                j1, j2 = other, j1
            elif z > second:
                second, j2 = z, other
            if z >= 0.35:
                strong += 1
            total += rv[t, other]
            if rv[t, other] > 0:
                up += 1
        metrics[i, 0] = count
        metrics[i, 1] = strong
        metrics[i, 2] = high
        metrics[i, 3] = second
        metrics[i, 4] = j1
        metrics[i, 5] = j2
        metrics[i, 6] = total / max(1, count)
        metrics[i, 7] = up / max(1, count)
        metrics[i, 8] = times[w]
    return metrics


def residual(p):
    market = np.zeros(len(p.days))
    market[1:] = p.market[1:] / p.market[:-1] - 1
    return np.where(p.available & p.bounded, p.ret - market[:, None], np.nan)


def build(p, waves, book="base"):
    reg = peers.registry(p, peers.waves_for(p, waves, book))
    member = np.load(OUT / "members.npy")
    require(member.shape == (323, len(p.codes)), "不得增补概念")
    z = pd.read_parquet(
        OUT / f"joint_edges_{book}.parquet",
        columns=[
            "t",
            "j",
            "code",
            "rid",
            "k",
            "bull",
            "regular",
            "market",
            "flow",
            "liquid",
            "strength",
            "gain",
            "other_n",
            "other",
            "wave",
            "age",
            "role",
            "link",
            "qualified",
            "observed",
        ],
    )
    z = z[z.liquid & z.strength.notna() & z.gain.notna()].reset_index(drop=True)
    raw = pd.read_parquet(OUT / "financial_ranks.parquet").drop(columns="concept")
    z = z.merge(raw, on=["rid", "k", "code"], how="left", validate="one_to_one")
    ok = z.announced.notna()
    require(
        (z.loc[ok, "announced"].astype(str) < np.array(p.days)[z.loc[ok, "t"]]).all(),
        "财报日越界",
    )
    q = z[["t", "j", "k", "wave"]].to_numpy(np.int32)
    require(member[q[:, 2], q[:, 1]].all(), "非原池成分")
    valid = peers.group.prices(p)
    rv = residual(p)
    arr = adjacent(q, rv, valid, reg.cols, reg.times, reg.invalid, member)
    require(
        np.array_equal(z.other_n, arr[:, 0]) and np.array_equal(z.link, arr[:, 0] > 0),
        "联动交集数复算不符",
    )
    require(
        (arr[z.link.to_numpy(), 8] < z.loc[z.link, "t"].to_numpy()).all(),
        "确认日不早于信号日",
    )
    z["same35"] = arr[:, 1].astype(int)
    z["rho1"] = arr[:, 2]
    z["rho2"] = arr[:, 3]
    names = np.array([*p.codes, ""])
    for m in (1, 2):
        z["peer" + str(m)] = names[
            np.where(z.other_n >= m, arr[:, 3 + m].astype(int), -1)
        ]
    z["relative"] = arr[:, 6]
    z["breadth"] = arr[:, 7]
    z["main"] = z.is_main.eq(True)
    z["front"] = z.is_front.eq(True)
    z["financial"] = z.main | z.front
    z["uncertain"] = (
        (z.code == "603199.SH") & z.period.eq("20230630") & z.bz_item.eq("索道缆车业务")
    )
    z["audited"] = z.financial & ~z.uncertain
    z["clear"] = z.link & (z.same35 >= 2) & (z.age <= 60)
    z["regular0"] = (z.bull | ~z.market) & z.regular & z.flow & (z.gain >= 0)
    z["day"] = np.array(p.days)[z.t.to_numpy()]
    z["basis"] = np.select(
        [z.main & z.audited, z.front & z.audited, z.clear & ok, z.clear, z.link],
        [
            "主营",
            "收入领先",
            "同群优先·有分项未过门槛",
            "同群优先·分项缺失",
            "弱证据对照",
        ],
        default="无同伴对照",
    )
    return z


def allowed(z, mode):
    if mode == "theme":
        return z.regular0
    if mode == "income":
        return z.regular0 & z.audited
    if mode == "strict":
        return z.regular0 & z.link & z.financial
    if mode == "group":
        return z.regular0 & z.link
    if mode == "clear":
        return z.regular0 & z.clear
    if mode == "fresh":
        return z.regular0 & z.link & (z.audited | ((z.rho2 >= 0.45) & (z.age <= 30)))
    if mode == "loose":
        return z.regular0 & z.link & (z.audited | (z.rho2 >= 0.25))
    if mode == "broad":
        return z.regular0 & z.link & (z.audited | (z.other_n >= 3))
    if mode == "direct":
        return z.regular0 & z.link & (z.audited | ((z.rho1 >= 0.50) & (z.other_n >= 2)))
    if mode == "plain":
        return z.link & (z.audited | z.clear) & (z.gain >= 0)
    if mode in ("priority", "simple"):
        return z.regular0 & z.link & (z.audited | z.clear)
    raise ValueError(mode)


def choose(z, mode):
    rows = z[allowed(z, mode)].copy()
    rows["rising"] = rows.groupby("rid").bull.transform("sum")
    order = ["rid", "strength", "k"]
    if mode in ("priority", "plain", "fresh", "loose", "broad", "direct"):
        order = ["rid", "clear", "audited", "rho2", "strength", "k"]
    rows = rows.sort_values(order, ascending=[c in ("rid", "k") for c in order])
    keep = [
        "k",
        "strength",
        "gain",
        "rising",
        "other_n",
        "other",
        "wave",
        "age",
        "role",
        "link",
        "financial",
        "main",
        "front",
        "audited",
        "clear",
        "basis",
        "same35",
        "rho1",
        "rho2",
        "peer1",
        "peer2",
        "relative",
        "breadth",
        "period",
        "announced",
        "bz_item",
        "ratio",
        "sales_rank",
        "comparables",
        "uncertain",
    ]
    chosen = rows.drop_duplicates("rid").set_index("rid")[keep].sort_index()
    if mode in ("priority", "simple", "plain"):
        require(
            (chosen.link & (chosen.audited | chosen.clear)).all(), "未达到同群主条件"
        )
        allow = chosen[~chosen.audited]
        require(
            (
                (allow.peer2 != "")
                & (allow.peer1 != allow.peer2)
                & (allow.rho2 >= 0.35)
                & (allow.age <= 60)
            ).all(),
            "同伴不足",
        )
    return chosen


def run(opt):
    init()
    p, base = peers.load_panel()
    warmup.apply(p)
    stat = []
    for book in opt.books:
        print(book, flush=True)
        z = build(p, base, book)
        table(DIR / f"edges_{book}.parquet", z)
        for mode in VARIANTS:
            x = choose(z, mode)
            if mode == "strict":
                ref = pd.read_parquet(
                    OUT / f"chosen_{book}_joint_fin.parquet"
                ).sort_index()
                require(
                    x.index.equals(ref.index) and x.k.equals(ref.k), "财报严格组未重现"
                )
            table(DIR / f"{book}_{mode}.parquet", x, index=True)
            stat.append(
                dict(
                    mode=mode,
                    book=book,
                    n=len(x),
                    concepts=x.k.nunique(),
                    clear=x.clear.sum(),
                    overrides=(x.clear & ~x.audited).sum(),
                    business=x.audited.sum(),
                )
            )
    table(DIR / "coverage.csv", pd.DataFrame(stat))
    print(pd.DataFrame(stat).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--books",
        nargs="+",
        default=["base", "quick", "long"],
        choices=list(peers.BOOKS),
    )
    run(parser.parse_args())
