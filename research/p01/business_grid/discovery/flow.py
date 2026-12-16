"""从逐日净买入、大单差额独立检查价格同群。信号 t 最多读取 t-1 流水。"""

from contextlib import contextmanager
from time import perf_counter
from unittest.mock import patch
import argparse
import json
import numpy as np
import pandas as pd
from numba import njit, prange

from ..settings import require
from . import gross, lagged, links, money, panel, plans, prior_features as pf, recipes
from .common import init, table, dump, digest

WINDOWS = (1, 3, 5, 10)
TYPES = ("net", "big")
BASE = ["own", "peers", "joint", "gap"]
FLOW = [x + "_" + name + str(w) for name in TYPES for w in WINDOWS for x in BASE] + [
    x + "_" + name + str(w)
    for name in TYPES
    for w in (20, 40)
    for x in ("rho", "lo", "joint_pct")
]
GATES = (
    "同伴净流入",
    "个股和同伴净流入",
    "大单合力",
    "资金相关",
    "大单回流",
    "资金分歧",
    "价格资金同向",
    "资金或分项",
)
SCORES = (
    "趋势加净额",
    "承接加大单",
    "价格和资金领涨",
    "同伴先动",
    "资金相关度",
    "大单启动",
    "净流入增强",
    "强群和业务",
)
RAW_RANKS = recipes.ranks
RAW_FILTERS = recipes.filters
RAW_ALIGNED = panel.aligned


def directory(early=False):
    return money.DIR / ("prior" if early else "recent")


def assemble(a, early):
    folder = directory(early)
    prices = a.p
    nt = a.stop
    dates = prices.days[:nt]
    raw = np.full((2, nt, len(prices.codes)), np.nan, np.float32)
    checks = []
    start = perf_counter()
    for t, day in enumerate(dates):
        path = money.DIR / "daily" / (day + ".parquet")
        inventory = json.loads(path.with_suffix(".json").read_bytes())
        require(inventory["sha256"] == digest(path), "原始资金文件变化")
        q = pd.read_parquet(path)
        q = q[q.ts_code.isin(prices.col)]
        col = q.ts_code.map(prices.col).to_numpy()
        require(
            q.trade_date.eq(day).all() and q.ts_code.is_unique, "资金流日期错位或重股"
        )
        large = (
            q.buy_lg_amount - q.sell_lg_amount + q.buy_elg_amount - q.sell_elg_amount
        ).to_numpy()
        total = q.net_mf_amount.to_numpy()
        volume = prices.amount[t, col]
        # 资金单位万元，行情成交额千元。无量、全额净值越界不补零。
        for k, v in enumerate([total, large]):
            ratio = np.divide(
                v * 10.0, volume, where=volume > 0, out=np.full(len(v), np.nan)
            )
            ratio[np.abs(ratio) > 1.005] = np.nan
            raw[k, t, col] = np.clip(ratio, -1, 1)
        ok = prices.available[t]
        checks.append(
            dict(
                day=day,
                candidates=int(ok.sum()),
                observed=int(np.isfinite(raw[:, t, ok]).all(axis=0).sum()),
                raw=len(q),
                median_abs=float(np.nanmedian(np.abs(raw[0, t]))),
                sha256=inventory["sha256"],
            )
        )
        if t % 400 == 0:
            print("cash", t, len(dates), round(perf_counter() - start, 1), flush=True)
    qc = pd.DataFrame(checks)
    total = int(qc.candidates.sum())
    observed = int(qc.observed.sum())
    require(observed > total * 0.96, "资金覆盖率偏低")
    table(folder / "time.csv", qc)
    np.save(folder / "daily.npy", raw)
    np.save(folder / "codes.npy", np.asarray(prices.codes, dtype=str))
    meta = dict(
        days=len(dates),
        first=dates[0],
        end=dates[-1],
        active=total,
        observed=observed,
        absolute=float(qc.median_abs.median()),
        sha256=digest(folder / "daily.npy"),
        codes=digest(folder / "codes.npy"),
        source=digest(folder / "time.csv"),
    )
    dump(folder / "status.json", meta)
    print(meta, flush=True)
    return raw


def read(a, early=False):
    folder = directory(early)
    meta = json.loads((folder / "status.json").read_bytes())
    require(
        all(
            meta[key] == digest(folder / file)
            for key, file in [
                ("sha256", "daily.npy"),
                ("codes", "codes.npy"),
                ("source", "time.csv"),
            ]
        ),
        "资金来源变化",
    )
    require(
        np.array_equal(np.load(folder / "codes.npy"), a.p.codes)
        and pd.read_csv(folder / "time.csv", dtype={"day": str}).day.to_list()
        == a.p.days[: a.stop],
        "原始资金证券或日期错位",
    )
    return np.load(folder / "daily.npy")


@njit(cache=True)
def corr(x, t, j, h, w):
    sx = sy = sxx = syy = sxy = 0.0
    n = agree = 0
    for d in range(t - w, t):
        left = x[d, j]
        right = x[d, h]
        if np.isfinite(left) and np.isfinite(right):
            n += 1
            sx += left
            sy += right
            sxx += left * left
            syy += right * right
            sxy += left * right
            agree += int(left * right > 0)
    if n * 5 < w * 4:
        return np.nan, np.nan
    den = (n * sxx - sx * sx) * (n * syy - sy * sy)
    if den <= 1e-12:
        return np.nan, agree / n
    return max(-1.0, min(1.0, (n * sxy - sx * sy) / np.sqrt(den))), agree / n


@njit(cache=True, parallel=True)
def features(raw, centered, keys):
    x = np.full((len(keys), 44), np.nan, np.float32)
    for i in prange(len(keys)):
        t, j, h, g = keys[i]
        pos = 0
        for k in range(2):
            for w in WINDOWS:
                own = peers = joint = 0.0
                n0 = n1 = n2 = 0
                for d in range(t - w, t):
                    v = raw[k, d, j]
                    if np.isfinite(v):
                        own += v
                        n0 += 1
                    combined = 0.0
                    n = 0
                    for ix in (h, g):
                        if ix >= 0 and np.isfinite(raw[k, d, ix]):
                            combined += raw[k, d, ix]
                            n += 1
                    if n:
                        n1 += 1
                        peers += combined / n
                        if np.isfinite(v):
                            joint += int(combined > 0 and v > 0)
                            n2 += 1
                if n0 * 5 >= w * 4:
                    x[i, pos] = own / n0
                if n1 * 5 >= w * 4:
                    x[i, pos + 1] = peers / n1
                if n2 * 5 >= w * 4:
                    x[i, pos + 2] = joint / n2
                x[i, pos + 3] = x[i, pos] - x[i, pos + 1]
                pos += 4
        for k in range(2):
            for w in (20, 40):
                low = 1.0
                agg = aligned = 0.0
                n = 0
                for ix in (h, g):
                    if ix >= 0:
                        rho, ratio = corr(centered[k], t, j, ix, w)
                        if np.isfinite(rho):
                            low = min(low, rho)
                            agg += rho
                            aligned += ratio
                            n += 1
                if n > 0:
                    x[i, pos] = agg / n
                    x[i, pos + 2] = aligned / n
                if n == 2:
                    x[i, pos + 1] = low
                pos += 3
    return x


def make(a, early, raw):
    folder = directory(early)
    # 只按各日有行情标的做市场去中心，不对历史日用未来交易或上市状态补缺。
    centered = raw.copy()
    active = a.p.available[: a.stop]
    for k in range(2):
        med = np.nanmedian(np.where(active, raw[k], np.nan), axis=1)
        centered[k] -= med[:, None]
    z = []
    hashes = []
    rng = np.random.default_rng(24683)
    inspected = 0
    start = perf_counter()
    for first, end in links.blocks(a.p):
        frame = panel.block(a, first, ["r1"])
        cols = ["t", "j", "witness1", "witness2"]
        q = (
            frame.loc[panel.basic(frame, "priority"), cols + ["k", "clear", "ranked"]]
            .copy()
            .reset_index(drop=True)
        )
        keys = q[cols].to_numpy(np.int32).copy(order="C")
        require(
            (keys[:, 0] >= 40).all()
            and (
                (keys[:, 2] >= 0)
                | (
                    (keys[:, 3] < 0)
                    & (q.ranked.to_numpy() == 1)
                    & (q.clear.to_numpy() == 0)
                )
            ).all()
            and (keys[:, 2] != keys[:, 1]).all()
            and (keys[:, 3] != keys[:, 1]).all()
            and ((keys[:, 3] != keys[:, 2]) | (keys[:, 3] == -1)).all(),
            "同伴数量或时点有误",
        )
        data = features(raw, centered, keys)
        missing = keys[:, 2] < 0
        require(
            np.isnan(data[missing, FLOW.index("peers_net3")]).all(),
            "缺同伴时发生负索引",
        )
        sample = rng.choice(len(q), min(20, len(q)), replace=False)
        for i in sample:
            t, j, h, g = keys[i]
            # 独立截去 t 起所有数据，逐行核对。
            for k, name in enumerate(TYPES):
                peers = [id0 for id0 in (h, g) if id0 >= 0]
                window = raw[k, t - 5 : t, :]
                own = window[:, j]
                mean = pd.DataFrame(window[:, peers]).mean(axis=1)
                expected = mean.mean() if mean.count() >= 4 else np.nan
                require(
                    np.isclose(
                        expected,
                        data[i, FLOW.index("peers_" + name + "5")],
                        equal_nan=True,
                        atol=1e-6,
                    )
                    and np.isclose(
                        own[-1],
                        data[i, FLOW.index("own_" + name + "1")],
                        equal_nan=True,
                        atol=1e-6,
                    ),
                    "资金归属时间错位",
                )
                checks = pd.DataFrame(centered[k, t - 40 : t][:, [j, *peers]]).corr(
                    min_periods=32
                )
                verify = checks.iloc[0, 1:].mean()
                require(
                    np.isclose(
                        verify,
                        data[i, FLOW.index("rho_" + name + "40")],
                        equal_nan=True,
                        atol=5e-6,
                    ),
                    f"回看相关性与独立计算不一致 {t} {j} {peers} {name} {verify} {data[i, FLOW.index('rho_' + name + '40')]}",
                )
            inspected += 1
        target = pd.concat([q, pd.DataFrame(data, columns=FLOW)], axis=1)
        path = folder / f"flow_{first}.parquet"
        table(path, target)
        hashes.append(dict(first=first, stop=end, n=len(target), sha=digest(path)))
        part = target.assign(funded=(target.rho_big40 > 0.1) & (target.rho_net40 > 0.1))
        z.append(
            part.groupby(["ranked", "clear"])
            .agg(
                n=("j", "size"),
                joint=("funded", "sum"),
                net=("rho_net40", "sum"),
                large=("rho_big40", "sum"),
                valid=("rho_big40", "count"),
            )
            .reset_index()
        )
    result = (
        pd.concat(z).groupby(["ranked", "clear"]).sum(numeric_only=True).reset_index()
    )
    table(folder / "coverage.csv", result)
    table(folder / "files.csv", pd.DataFrame(hashes))
    dump(
        folder / "checks.json",
        dict(
            checked=inspected,
            source=digest(folder / "status.json"),
            sha=digest(folder / "files.csv"),
        ),
    )
    print("signals", round(perf_counter() - start, 1), inspected, flush=True)
    print(result.to_string(index=False), flush=True)


@contextmanager
def attach(early=False):
    folder = directory(early)
    summary = json.loads((folder / "checks.json").read_bytes())
    require(
        digest(folder / "files.csv") == summary["sha"]
        and digest(folder / "status.json") == summary["source"],
        "资金特征发生变化",
    )
    meta = pd.read_csv(folder / "files.csv")

    def expand(a, q, mode, scope="all"):
        out = RAW_ALIGNED(a, q, mode, scope)
        first = int(q.t.min())
        path = folder / f"flow_{first}.parquet"
        require(
            digest(path) == meta.loc[meta["first"] == first, "sha"].iat[0],
            "资金特征文件变化",
        )
        data = pd.read_parquet(path)
        idx = pd.MultiIndex.from_frame(data[["t", "j"]]).get_indexer(
            pd.MultiIndex.from_frame(out[["t", "j"]])
        )
        require(
            (idx >= 0).all()
            and np.array_equal(data.k.to_numpy()[idx], out.theme.to_numpy()),
            "资金流未对齐",
        )
        extra = data.loc[idx, FLOW].copy()
        extra.index = out.index
        return pd.concat([out, extra], axis=1, copy=False)

    with patch.object(panel, "aligned", expand):
        yield


def gates(x):
    profiles, _ = RAW_FILTERS(x)
    tests = [
        (x.peers_net3 > 0),
        (x.own_net3 > 0) & (x.peers_net3 > 0),
        (x.own_big5 > 0) & (x.peers_big5 > 0),
        (x.rho_net40 > 0.1) & (x.rho_big40 > 0.1),
        (x.own_big1 > x.own_big10) & (x.peers_big1 > 0),
        (x.own_net3 <= 0) & (x.peers_net3 > 0),
        (x.companions > 0) & (x.participation >= 0.5) & (x.peers_big3 > 0),
        (x.verified > 0) | ((x.lo_big40 > 0) & (x.rho_net40 > 0.1)),
    ]
    return profiles, np.column_stack(tests)


def ranks(x):
    base = RAW_RANKS(x)

    def num(s):
        return (s.fillna(0.0).clip(-0.4, 0.4) * 24.0).to_numpy()

    values = [
        num(x.own_net5 + x.peers_net5),
        num(x.own_big3 + x.peers_big3),
        num(x.gap_big3),
        num(-x.gap_net3),
        num((x.rho_big40 + x.rho_net40) / 2),
        num(x.own_big1 - x.own_big10),
        num(x.own_net3 - x.own_net10),
        num(x.peers_net5 + x.peers_big5),
    ]
    return (base + np.column_stack(values)).astype(np.float32)


def generate(a, early, modes):
    folder = gross.DIR / ("entries_flow_prior" if early else "entries_flow")
    with (
        attach(early),
        patch.object(plans, "DIR", folder),
        patch.object(recipes, "filters", gates),
        patch.object(recipes, "ranks", ranks),
        patch.object(recipes, "THEMES", GATES),
        patch.object(recipes, "SORT", SCORES),
    ):
        for mode in modes:
            plans.create(a, mode, "all")


def main():
    c = argparse.ArgumentParser()
    c.add_argument("task", choices=["all", "base", "plans", "features"])
    c.add_argument(
        "--modes", nargs="+", default=["priority", "agree", "clear", "backed"]
    )
    c.add_argument("--early", action="store_true")
    opt = c.parse_args()
    init()
    a = pf.assets() if opt.early else panel.assets()
    with pf.early() if opt.early else lagged.alternate(a):
        if opt.task in ("all", "base", "features"):
            raw = (
                assemble(a, opt.early) if opt.task != "features" else read(a, opt.early)
            )
            make(a, opt.early, raw)
        if opt.task in ("all", "plans"):
            generate(a, opt.early, opt.modes)


if __name__ == "__main__":
    main()
