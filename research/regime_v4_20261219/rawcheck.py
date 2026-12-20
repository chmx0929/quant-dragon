"""从只读历史行情、证券名录和逐日 ST 原件重做复权、市场基准、互选和首名。

不执行归档程序。历史的调查和解禁筛除沿用原封存资格掩码，另做原行情交叉检验。
"""

from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
import io
import pickle
import numpy as np
import pandas as pd
from .panel import ROOT, verify, restore, get, model, cfg
from .signal_audit import PEER, with_peers
from .validation import persist


OLD = ROOT / "artifacts/p01_business_replacement_20261215/discovery/history"
NEW = ROOT / "artifacts/subjective/roles_20261213/prices.npz"
MASTER = ROOT / "data/alt/v7_security_master.pkl"
FIELDS = "open high low close pre_close amount pct_chg factor ceiling floor".split()


class Plain(pickle.Unpickler):
    def find_class(self, module, name):
        raise ValueError("只接受本地原始基础类型名录")


def parquet(path):
    return pd.read_parquet(
        verify(path, get(path.with_suffix(".json"))["sha256"]), use_threads=False
    )


def raw_day(day, codes):
    def read(key):
        f = parquet(OLD / "source" / key / (day + ".parquet"))
        assert f.trade_date.eq(day).all() and f.ts_code.is_unique
        return f.set_index("ts_code")

    z = read("daily").reindex(codes)
    z["factor"] = read("adj_factor").adj_factor
    limits = read("stk_limit")
    z["ceiling"] = limits.up_limit
    z["floor"] = limits.down_limit
    return z[FIELDS].to_numpy(float)


def past():
    # 每次直接读取并校验原行情，避免复现时命中旧的派生缓存。
    codes = np.load(PEER / "past/graph_codes.npy", allow_pickle=False)
    calendar = verify(
        OLD / "calendar.csv",
        "7a7b2502121bb5b441e2fdbf80c4c786e26d09cbace408b16308b36a9b83d1c2",
    )
    days = pd.read_csv(calendar, dtype=str).trade_date.to_numpy(str)
    raw = verify(
        MASTER, "84be74a11f37e81541a52c8162451b5ce7c827750041f8c14cabf76e83807827"
    )
    data = Plain(io.BytesIO(raw.read_bytes())).load()
    ok = np.zeros((len(days), len(codes)), bool)
    ended = ok.copy()
    for j, c in enumerate(codes):
        board, start, stop = data["stocks"][c]
        assert board == "主板"
        first = days.searchsorted(start) + cfg.LISTED_MIN_DAYS
        finish = days.searchsorted(stop) if stop else len(days)
        ended[finish:, j] = True
        for left, right, name in reversed(data["names"].get(c, ())):
            lo = max(first, days.searchsorted(left))
            hi = min(finish, days.searchsorted(right, "right")) if right else finish
            ok[lo:hi, j] = bool(name) and "ST" not in name.upper() and "退" not in name
    special = pd.concat(
        [parquet(f) for f in sorted((OLD / "source/stock_st").glob("*.parquet"))],
        ignore_index=True,
    )
    assert set(special.trade_date) == set(days)
    f = special[special.ts_code.isin(codes)]
    ok[days.searchsorted(f.trade_date), codes.searchsorted(f.ts_code)] = False
    raw = np.empty((len(days), len(codes), len(FIELDS)))
    with ThreadPoolExecutor(4) as executor:
        for i, arr in enumerate(executor.map(lambda d: raw_day(d, codes), days)):
            raw[i] = arr
            if i % 400 == 0:
                print("原件", days[i], flush=True)
    q = dict(
        days=days,
        codes=codes,
        suitable=ok,
        delisted=ended,
        **{k: raw[:, :, i] for i, k in enumerate(FIELDS)},
    )
    return q


def recent():
    path = verify(
        NEW, "841fcd18de52259e3734aab0670525980ba7e4c0558ef22c5b26a3b1e1c26490"
    )
    with np.load(path, allow_pickle=False) as z:
        q = {k: z[k] for k in ("days", "codes", "delisted", *FIELDS)}
        q["suitable"] = z["valid"] & z["seasoned"]
        assert np.array_equal(
            z["seasoned"],
            np.arange(len(q["days"]))[:, None]
            >= z["listed"][None, :] + cfg.LISTED_MIN_DAYS,
        )
    return q


def returns(q):
    adj = q["close"] * q["factor"]
    priced = (
        np.isfinite(adj)
        & (q["amount"] > 0)
        & (q["low"] > 0)
        & (q["high"] >= q["close"])
        & (q["low"] <= q["close"])
    )
    marked = pd.DataFrame(np.where(priced, adj, np.nan)).ffill().to_numpy()
    ret = np.full_like(marked, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        ret[1:] = marked[1:] / marked[:-1] - 1
    ret[q["delisted"]] = -1.0
    # 昨日符合资格、已有盯市依据的股票。可停牌。退市首日若昨日仍合格，计入损失。
    prior = np.zeros_like(priced)
    prior[1:] = q["suitable"][:-1] & np.isfinite(marked[:-1]) & np.isfinite(ret[1:])
    avg = model.session_sum(ret, prior) / np.maximum(1, prior.sum(axis=1))
    r = np.where(q["suitable"] & priced, 100 * (ret - avg[:, None]), np.nan)
    return adj, r


def signals(t, q, adj):
    v = np.full((len(q["codes"]), 36), np.nan, np.float32)
    close = q["close"][t]
    hi, lo = q["high"][t], q["low"][t]
    amount = q["amount"]

    def ratio(a, b):
        return 100 * (a / b - 1)

    with np.errstate(invalid="ignore", divide="ignore"):
        v[:, 0] = q["pct_chg"][t]
        for col, k in enumerate((3, 5, 10, 20), 1):
            v[:, col] = ratio(adj[t], adj[t - k])
        v[:, 5] = ratio(close, q["open"][t])
        v[:, 6] = np.where(hi - lo > 1e-10, (close - lo) / (hi - lo), 0.5)
        v[:, 7] = amount[t] / 100000
        v[:, 8] = close
        v[:, 9] = amount[t] / amount[t - 5 : t].mean(axis=0)
        for k, col in ((5, 12), (20, 14)):
            d = ratio(adj[t], adj[t - k : t].mean(axis=0))
            v[:, col] = np.where(abs(d) <= cfg.MA_ZERO_TOL, 0, d)
        v[:, 15] = ratio(
            adj[t], (q["high"][t - 10 : t] * q["factor"][t - 10 : t]).max(axis=0)
        )
        v[:, 19] = ratio(adj[t - 1], adj[t - 5])
    v[~np.isfinite(v)] = np.nan
    return v


def replay_sources(p, b):
    audit = []
    changes = []
    for section, loader in [("past", past), ("recent", recent)]:
        q = loader()
        dates = q["days"].astype(int)
        cols = p.codes.searchsorted(q["codes"])
        np.testing.assert_array_equal(p.codes[cols], q["codes"])
        adj, r = returns(q)
        periods = np.flatnonzero(
            p.days < 20220101 if section == "past" else p.days >= 20220101
        )
        loc = dates.searchsorted(p.days[periods])
        np.testing.assert_array_equal(dates[loc], p.days[periods])
        eligible = periods[b.gated[periods]]
        residual = np.load(
            PEER / section / "residual.npy", mmap_mode="r", allow_pickle=False
        )
        assert np.array_equal(
            q["codes"], np.load(PEER / section / "graph_codes.npy", allow_pickle=False)
        )
        original = r[loc]
        support = np.isfinite(residual) == np.isfinite(original)
        errors = np.abs(original - residual)
        print(
            section,
            "残差覆盖差异",
            int((~support).sum()),
            "残差误差超过 0.001",
            (errors > 0.001).sum(),
            "最大差异",
            np.nanmax(errors),
            flush=True,
        )
        for i, day in enumerate(eligible):
            t = dates.searchsorted(int(p.days[day]))
            assert dates[t] == p.days[day] and t >= 41
            valid = p.valid[day, cols]
            signal = signals(t, q, adj)
            f = with_peers(signal, r[t - 40 : t], valid)
            leg = cfg.LEADER if b.bull[day] else cfg.BREAKOUT
            j = model.rank(f, p.eligible[day, cols], leg)[0]
            original_best = model.rank(p.f[day], p.eligible[day], leg)[0]
            name = p.codes[original_best] if original_best >= 0 else ""
            selected = q["codes"][j] if j >= 0 else ""
            veto = j >= 0 and leg == cfg.LEADER and not f[j, 12] >= 5
            calculated = selected if selected and not veto else ""
            current = str(b.x.stocks[abs(int(b.base[day, 0]))])
            strength = abs(float(f[j, 25] - p.f[day, cols[j], 25])) if j >= 0 else 0
            audit.append(
                dict(
                    day=p.days[day],
                    pool=section,
                    watermark=dates[t - 1],
                    expected=name,
                    result=selected,
                    raw_diff=selected != name,
                    expected_order=current,
                    actual_order=calculated,
                    order_diff=current != calculated,
                    strength_error=strength,
                )
            )
            if current != calculated:
                changes.append((day, calculated))
            if (i + 1) % 100 == 0:
                print(section, i + 1, flush=True)
        del q, adj, r, original, residual
    z = persist("raw_signals", audit)
    print("原始复原差", len(z), z.raw_diff.sum(), z.order_diff.sum(), flush=True)
    print(z[z.raw_diff | z.order_diff].head(9).to_string(index=False))
    return changes


def impact(p, b, alternate, tag):
    # 仅作为口径敏感性。替换发生偏差的候选，剩余信号、委托时钟、额度与退出按同一系统。
    from .inputs import Quotes, Inputs
    from .engine import SID, VETO, simulate, metrics
    from .nested import fixed

    x = b.x
    data = []
    plans = {label: b.plan(fixed()[label]) for label in ("V4", "L50H")}
    if alternate:
        symbols = list(x.stocks)
        added = []
        for day, code in alternate:
            uid = 0
            if code:
                col = p.codes.searchsorted(code)
                assert p.eligible[day, col]
                uid = len(symbols)
                symbols.append(code)
                added.append((day, col))
            for plan in plans.values():
                plan[day, SID] = uid if b.bull[day] else -uid
                plan[day, VETO] = 0
        if added:
            # 指向备用证券的只读行情，不修改原始数据和缓存。
            used = np.unique([v[1] for v in added])
            offset = x.bars.values.shape[1]
            q = p.bars(np.arange(len(p.days))[:, None], used[None, :])
            index = np.vstack(
                [
                    x.bars.index,
                    np.array([(d, offset + used.searchsorted(k)) for d, k in added]),
                ]
            ).astype("i4")
            x = Inputs(
                x.days,
                x.frame,
                x.ids,
                np.array(symbols),
                x.features,
                Quotes(np.concatenate([x.bars.values, q], axis=1), index, x.days),
            )
    for lo in (20170101, 20200101, 20240101, 20250116):
        for label, plan in plans.items():
            for mode in ("matched", "direct_only"):
                f = simulate(x, plan, lo, mode=mode)
                data.append(
                    dict(start=lo, mode=mode, code=label, source=tag, **metrics(f))
                )
    return data


def main():
    from .revisit import full_book
    from .panel import OUT

    p = restore()
    b = full_book()
    diffs = replay_sources(p, b)
    t = pd.read_csv(OUT / "signal_check.csv", keep_default_na=False)
    varied = []
    for y in t[t.diff_combined].itertuples():
        when = p.days.searchsorted(y.day)
        sym = y.recreated
        if sym and b.bull[when] and p.f[when, p.codes.searchsorted(sym), 12] < 5:
            sym = ""
        varied.append((when, sym))
    records = impact(p, b, diffs, "raw") + impact(p, b, varied, "previous_quoted")
    persist("source_impact", records)


if __name__ == "__main__":
    main()
