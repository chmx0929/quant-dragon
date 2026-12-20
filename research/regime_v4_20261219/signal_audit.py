"""对 320 个市场门通过日重建信号。只读取当日或更早价格，图的尾日固定为 T−1。"""

from __future__ import annotations
import numpy as np
from .panel import ROOT, model, restore, cfg, digest
from .inputs import load
from .policies import Book
from .validation import persist
from engine.a21337_peer import graph, local_groups, peer_features

PEER = ROOT / "artifacts/a21337_peer_research_v2"


def raw_residual(p):
    out = np.full_like(p.arrays["mark"], np.nan, dtype=float)
    rows = []
    # 日期与代码对齐后再跨年切窗，不能把 2022 年第一天当作没有历史。
    for folder in ("past", "recent"):
        home = PEER / folder
        vals = {
            k: np.load(home / (k + ".npy"), mmap_mode="r", allow_pickle=False)
            for k in ("residual", "graph_days", "graph_codes", "mark")
        }
        days = vals["graph_days"].astype(int)
        t = p.days.searchsorted(days)
        cols = p.codes.searchsorted(vals["graph_codes"])
        np.testing.assert_array_equal(p.days[t], days)
        np.testing.assert_array_equal(p.codes[cols], vals["graph_codes"])
        r = vals["residual"]
        out[np.ix_(t, cols)] = r
        mark = vals["mark"]
        with np.errstate(divide="ignore", invalid="ignore"):
            form = 100 * (mark[1:] / mark[:-1] - 1)
        # 同日超额收益相对原始收益只应有同一个横截面平移。
        delta = np.where(np.isfinite(form), form - r[1:], np.nan)
        err = np.abs(delta - np.nanmedian(delta, axis=1)[:, None])
        rows.append(
            dict(
                dataset=folder,
                days=len(days),
                pairs=int(np.isfinite(err).sum()),
                over_001=int((err > 0.001).sum()),
                maxerr=float(np.nanmax(err)),
                sha=digest(home / "residual.npy"),
            )
        )
    persist("residual", rows)
    return out


def independent(p):
    # 严格只用截至 t 的数据。以昨日有效主板为比较组，在停牌和退市处与线上全主档口径可能不同。
    mark = p.arrays["mark"]
    with np.errstate(divide="ignore", invalid="ignore"):
        changes = np.vstack(
            [np.full(len(p.codes), np.nan), 100 * (mark[1:] / mark[:-1] - 1)]
        )
    prior = np.vstack([np.zeros(len(p.codes), bool), p.valid[:-1]]) & np.isfinite(
        changes
    )
    avg = np.where(prior, changes, 0).sum(axis=1) / np.maximum(prior.sum(axis=1), 1)
    return np.where(p.valid & np.isfinite(changes), changes - avg[:, None], np.nan)


def technical(p, t):
    """复原跳过停牌的未填充价格数组。盘中价保留整数分，复权只用于跨日比值。"""
    a = p.arrays
    op, hi, lo, ref = [
        a[name][t].astype(float) for name in ("open", "high", "low", "ref")
    ]
    seg = slice(t - 20, t + 1)
    adj = np.where(
        (a["open"][seg] > 0) & (a["factor"][seg] > 0), a["mark"][seg], np.nan
    )
    v = np.full((len(op), 36), np.nan, np.float32)
    with np.errstate(divide="ignore", invalid="ignore"):
        close = np.rint(100 * adj[-1] / a["factor"][t])
        v[:, 0] = np.round(100 * (close / ref - 1), 4)
        for pos, k in enumerate((3, 5, 10, 20), 1):
            v[:, pos] = 100 * (adj[-1] / adj[-1 - k] - 1)
        v[:, 5] = 100 * (close / op - 1)
        v[:, 6] = np.where(hi > lo, (close - lo) / (hi - lo), 0.5)
        v[:, 7] = p.f[t, :, 7]
        v[:, 8] = close / 100
        v[:, 9] = v[:, 7].astype(float) / p.f[t - 5 : t, :, 7].astype(float).mean(
            axis=0
        )
        for pos, k in ((12, 5), (14, 20)):
            dev = 100 * (adj[-1] / adj[-1 - k : -1].mean(axis=0) - 1)
            v[:, pos] = np.where(abs(dev) <= cfg.MA_ZERO_TOL, 0, dev)
        high = a["high"][t - 10 : t] * a["factor"][t - 10 : t] / 100
        v[:, 15] = 100 * (adj[-1] / np.where(high > 0, high, np.nan).max(axis=0) - 1)
        v[:, 19] = 100 * (adj[-2] / adj[-6] - 1)
    v[~np.isfinite(v)] = np.nan
    return v


def with_peers(x, hist, valid):
    h, r = graph(hist)
    groups, card = local_groups(h[None], r[None])
    assert not np.any(groups[0] == np.arange(len(x))[:, None])
    y = x.copy()
    y[:, 24:28] = card[0]
    y[:, 26:] = np.nan
    peer_features(y[None], groups, valid[None])
    return y


def main():
    p = restore()
    b = Book(load())
    residual = raw_residual(p)
    rebuilt = independent(p)
    rows = []
    for i, t in enumerate(np.flatnonzero(b.gated)):
        assert t >= 41
        leg = cfg.LEADER if b.bull[t] else cfg.BREAKOUT

        def choose(z):
            j = model.rank(z, p.eligible[t], leg)[0]
            return str(p.codes[j]) if j >= 0 else ""

        x = p.f[t]
        y = with_peers(x, residual[t - 40 : t], p.valid[t])
        fresh = technical(p, t)
        z = with_peers(fresh, rebuilt[t - 40 : t], p.valid[t])
        old = choose(x)
        a = choose(y)
        alt = choose(z)
        m = choose(without_peers(fresh, x))
        j = p.codes.searchsorted(old) if old else 0
        rows.append(
            dict(
                day=p.days[t],
                cut=p.days[t - 1],
                side=leg.buy,
                expected=old,
                peer=a,
                price=m,
                recreated=alt,
                diff_peer=a != old,
                diff_price=m != old,
                diff_combined=alt != old,
                actual=bool(b.base[t, 0]),
                strength=x[j, 25] if old else np.nan,
                replay_strength=z[j, 25] if old else np.nan,
            )
        )
        if (i + 1) % 80 == 0:
            print(i + 1, "日", flush=True)
    frame = persist("signal_check", rows)
    print(
        frame[["diff_peer", "diff_price", "diff_combined"]].sum().to_dict(), flush=True
    )
    print(
        frame[frame.diff_peer | frame.diff_price | frame.diff_combined]
        .head(15)
        .to_string(index=False)
    )


def without_peers(price, tape):
    v = price.copy()
    v[:, 24:] = tape[:, 24:]
    return v


if __name__ == "__main__":
    main()
