"""单独分析“剔新”在原情绪分、家数、炸板和涨跌广度中的口径。"""

from __future__ import annotations

import hashlib
import io
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from research.regime_v4_20261219.panel import IDENT, ROOT
from research.regime_v4_20261219.rawcheck import OLD, Plain, parquet

from .prices import MAIN, master


def raw_market():
    """按股票代码合并相同证券。历史 300114 与 302132 使用同一上市日。"""
    p = ROOT / "data/backtest/cache/marketx_raw_20220104_20261204.pkl"
    with p.open("rb") as f:
        assert (
            hashlib.file_digest(f, "sha256").hexdigest()
            == "c5e977e7e8d06c08a7c04e74e41de58f78820546f1a865dd5fd10666e80728b5"
        )
    with p.open("rb") as f:
        recent = Plain(f).load()
    for key in sorted(recent):
        day = int(key)
        yield day, {k: v["pct_chg"] for k, v in recent.pop(key).items()}


def daily_old(day):
    f = parquet(OLD / "source" / "daily" / (str(day) + ".parquet"))
    assert f.ts_code.is_unique and f.trade_date.eq(str(day)).all()
    return day, dict(zip(f.ts_code, f.pct_chg))


def quotes():
    session = pd.read_csv(IDENT / "market.csv").set_index("day")
    with ThreadPoolExecutor(4) as pool:
        yield from pool.map(daily_old, session.loc[MAIN:20211231].index)
    yield from raw_market()


def signed():
    """按已知上市日划分。绝不依赖退市时间。遇到无法识别的标的单列核对。"""
    session = pd.read_csv(IDENT / "market.csv").set_index("day")
    names = master()["stocks"]
    listed = {
        k: session.index.searchsorted(int(t)) for k, (_, t, _) in names.items() if t
    }
    rows = []
    unknown = set()
    for day, d in quotes():
        i = session.index.get_loc(day)
        if "300114.SZ" in d and "302132.SZ" in d:
            assert d["300114.SZ"] == d["302132.SZ"]
            del d["300114.SZ"]
        codes = list(d)
        up = np.array(list(d.values()), dtype=float)
        age = np.array([i - listed[c] if c in listed else -1 for c in codes])
        bj = np.array([code.endswith(".BJ") for code in codes])
        if (age < 0).any():
            unknown.update(np.array(codes)[age < 0])
        pos = up > 0
        neg = up < 0
        rows.append(
            dict(
                day=day,
                up=pos.sum(),
                down=neg.sum(),
                before_list=(age < 0).sum(),
                shsz_up=(pos & ~bj).sum(),
                shsz_down=(neg & ~bj).sum(),
                young_up=(pos & (age >= 0) & (age < 60)).sum(),
                young_down=(neg & (age >= 0) & (age < 60)).sum(),
                shsz_old_up=(pos & ~bj & (age >= 60)).sum(),
                shsz_old_down=(neg & ~bj & (age >= 60)).sum(),
                listed_up=(pos & (age >= 0)).sum(),
                listed_down=(neg & (age >= 0)).sum(),
                mature_up=(pos & (age >= 60)).sum(),
                mature_down=(neg & (age >= 60)).sum(),
            )
        )
    df = pd.DataFrame(rows).set_index("day")
    seen = session.loc[MAIN:]
    np.testing.assert_array_equal(df.index, seen.index)
    for col in ("up", "down"):
        assert seen[col].eq(df[col]).all(), (
            col,
            df.loc[seen[col] != df[col]].head().to_dict(),
        )
    # 部分 BJ 前身挂牌记录早于主档上市日期。保留原统计作为基准，另报剔除此类和只计沪深。
    assert all(c in names and c.endswith(".BJ") for c in unknown)
    return df


def broken(index):
    path = ROOT / "data/limit/limit_list_z.pkl"
    source = Plain(io.BytesIO(path.read_bytes())).load()
    early = pd.read_parquet(OLD / "breadth/events.parquet").query("limit=='Z'")
    old = [
        (int(d), c) for d, c in zip(early.trade_date, early.ts_code) if int(d) >= MAIN
    ]
    new = [
        (int(d), item["ts_code"])
        for d, items in source.items()
        if "20220101" <= d <= "20261204"
        for item in items
    ]
    f = pd.DataFrame(old + new, columns=["day", "code"])
    assert not f.duplicated().any()
    names = master()["stocks"]
    listed = np.array([int(names[c][1]) for c in f.code])
    age = index.searchsorted(f.day) - index.searchsorted(listed)
    assert (age >= 0).all()
    return f.groupby("day").size(), f[age >= 60].groupby("day").size()


def prepare_data():
    v = signed()
    ix = pd.read_csv(IDENT / "market.csv").set_index("day")
    total, valid = broken(ix.index)
    v["broken"] = total.reindex(v.index, fill_value=0)
    assert v.broken.eq(ix.loc[v.index, "broken"]).all()
    v["mature_broken"] = valid.reindex(v.index, fill_value=0)
    return v


def mood(up, down, count, broken, maximum):
    """与正式情绪规则相同，先按同一精度把每一项归一化，再用 Python round。"""

    def unit(x, lo, hi):
        return min(100.0, max(0.0, (x - lo) / (hi - lo) * 100.0))

    assert up + down > 0
    items = [(unit(up / (up + down), 0.3, 0.7), 0.4), (unit(count, 10, 110), 0.25)]
    if count + broken:
        items.append((unit(count / (count + broken), 0.35, 0.9), 0.2))
    if maximum:
        items.append((unit(maximum, 1, 8), 0.15))
    return round(sum(x * w for x, w in items) / sum(w for _, w in items))


def variants(z, s, raw):
    """原门、只剔板高、只剔家数及各项同步。计算降温时补足上市年龄口径的价格预热。"""
    m = pd.read_csv(IDENT / "market.csv").set_index("day")
    z0 = m.loc[MAIN:]
    assert s.index.equals(z0.index)
    base = s.copy()
    base["count"] = z0["count"]
    base["board"] = z0.board
    results = {}
    young = z.older_hits.copy()
    earlier = raw[raw.price_age >= 60].groupby("day").size()
    young.loc[:20191231] = earlier.reindex(young.loc[:20191231].index, fill_value=0)
    assert young.loc[20191009:].notna().all()
    for key in (
        "original",
        "old_max",
        "max_score",
        "max_only_count",
        "counts",
        "all_limit",
        "all_limit_cold",
        "all_market",
        "no_prelist",
        "no_prelist_old",
        "shsz_breadth",
        "mature_shsz_breadth",
    ):
        r = base.copy()
        # old_max 只影响最高板风控。max_score 还影响 15% 的情绪高度项。
        if key in (
            "max_score",
            "all_limit",
            "all_limit_cold",
            "all_market",
            "no_prelist_old",
            "mature_shsz_breadth",
        ):
            r["board"] = z.older_top.loc[MAIN:]
        if key in (
            "counts",
            "all_limit",
            "all_limit_cold",
            "all_market",
            "no_prelist_old",
            "mature_shsz_breadth",
        ):
            r["count"] = z.older_hits.loc[MAIN:]
            r["broken"] = s.mature_broken
        uses_old_count = key in (
            "all_limit_cold",
            "all_market",
            "no_prelist_old",
            "mature_shsz_breadth",
        )
        if key in (
            "all_market",
            "no_prelist",
            "no_prelist_old",
            "shsz_breadth",
            "mature_shsz_breadth",
        ):
            for field in ("up", "down"):
                if key == "no_prelist":
                    r[field] = s["listed_" + field]
                elif key == "all_market":
                    # 只去掉已知上市 0–59 日的证券，保留原数据的挂牌部分。敏感性另见 no_prelist_old。
                    r[field] = s[field] - s["young_" + field]
                elif key == "no_prelist_old":
                    r[field] = s["mature_" + field]
                else:
                    r[field] = s[
                        ("shsz_" if key == "shsz_breadth" else "shsz_old_") + field
                    ]
        r["score"] = [
            mood(*map(int, row))
            for row in r[["up", "down", "count", "broken", "board"]].itertuples(
                index=False, name=None
            )
        ]
        if key == "original":
            assert r.score.eq(z0.score).all(), (
                z0.loc[r.score.ne(z0.score)].head().to_dict()
            )
        r["gate_count"] = (
            z.older_hits.loc[MAIN:] if key == "max_only_count" else r["count"]
        )
        r["gate"] = (r.gate_count >= 80) & (r.score >= 70)
        old_risk = key not in ("original", "no_prelist", "shsz_breadth")
        results[key] = (
            r,
            young if uses_old_count else z["count"],
            z.older_top if old_risk else z.board,
        )
    return results


def gate_review(a, q, z, s, raw):
    from copy import copy

    from research.auction_v4_20261219.balance import weighted
    from research.auction_v4_20261219.config import DIRECT
    from research.auction_v4_20261219.exposure import scale, stock
    from research.auction_v4_20261219.feedback import feedback, signal
    from research.auction_v4_20261219.single import R25, checked
    from research.auction_v4_20261219.study import cooling
    from research.regime_v4_20261219.policies import core

    from .accounts import MAIN, H, L, V, X, Y, brief, daily, ledger, split
    from .prices import high

    choices = variants(z, s, raw)
    state = a.x.frame
    lead = state.above20.to_numpy() >= 0.5
    gate = (state.score.ge(70) & state["count"].ge(80)).to_numpy()
    precomputed = feedback(a)
    atr = stock(a, 14)[0].atr.to_numpy()
    strength = np.clip(np.where(np.isfinite(atr), atr / 4, 1.0), 0.5, 1.5)
    ref = daily(q[X])
    years = []
    rows = []
    gates = []
    receipts = []
    tickets = []
    for key, (m, counts, maximum) in choices.items():
        init = gate.copy()
        init[a.days >= MAIN] = m.gate
        removed = lead & gate & ~init
        # 逐日门控全是原信号的子集。删掉当批观察，不能保留被删日的统计反馈。
        if (lead & ~gate & init).any():
            raise ValueError(
                "出现新开放的观察日，需要新增当天完整观察组并重建第 12 日收益"
            )
        active = precomputed[~precomputed.signal.isin(a.days[removed])]
        boost = signal(a.days, active) > 0
        k = scale(np.where(boost, (1 + strength) * 0.5, 1.0))
        first = core(a.x, ag=init)
        assert (first[removed, 0] == 0).all()
        np.testing.assert_array_equal(first[~removed], a.p[~removed])
        hi = high(maximum).to_numpy()
        cold = cooling(counts)
        base_plan = copy(a)
        base_plan.p = first.copy()
        base_plan.p[cold, 1] -= 50
        base_plan.p[hi, 0] = 0
        trial = base_plan, (weighted(base_plan, k), R25, k)
        f, _, _ = checked(base_plan, MAIN, trial[1], "matched", False)
        if key in ("original", "old_max"):
            np.testing.assert_allclose(
                f, ref if key == "original" else daily(q[Y]), atol=1e-10
            )
        tr = ledger(trial, f)
        for j in np.flatnonzero((a.days >= MAIN) & (a.p[:, 0] != 0)):
            day = a.days[j]
            gates.append(
                dict(
                    variant=key,
                    day=day,
                    code=a.x.stocks[abs(int(a.p[j, 0]))],
                    leader=lead[j],
                    age_gate_count=m.loc[day, "gate_count"],
                    score=m.loc[day, "score"],
                    before=state.score.iat[j],
                    original_count=state["count"].iat[j],
                    removed=bool(removed[j]),
                    cold=cold[j],
                    high=hi[j],
                    multiplier=k[j],
                    sent=bool(f.order.loc[day]),
                    filled=day in set(tr.signal),
                )
            )
        receipts.extend(dict(variant=key, **row) for row in tr.to_dict("records"))
        years.extend(split(f, key))
        for start in [MAIN, 20220101, 20230410, DIRECT]:
            for mode in ("matched", "direct", "open", "late"):
                rows.append(
                    dict(
                        variant=key,
                        start=start,
                        mode=mode,
                        groups_lost=len(precomputed) - len(active),
                        gate_days_lost=removed.sum(),
                        candidate_days_lost=(removed & (a.p[:, 0] != 0)).sum(),
                        **brief(trial, start, mode),
                    )
                )
        if key in ("original", "all_market", "no_prelist"):
            # 同样的资格变化，去掉额外风险开关后再分别测原买价和降温价，避免把两者混为一项。
            for step in (V, H, L):
                original = copy(a)
                original.p = first.copy()
                if step == L:
                    original.p[cold, 1] -= 50
                test = (
                    (original, (original, q[V][1][1], np.ones_like(k)))
                    if step == V
                    else (original, (weighted(original, k), R25, k))
                )
                for start in (MAIN, 20220101, DIRECT):
                    for mode in ("matched", "direct"):
                        tickets.append(
                            dict(
                                variant=key,
                                step=step,
                                start=start,
                                mode=mode,
                                **brief(test, start, mode),
                            )
                        )
    return dict(
        aligned=pd.DataFrame(rows),
        aligned_annual=pd.DataFrame(years),
        aligned_gates=pd.DataFrame(gates),
        aligned_trades=pd.DataFrame(receipts),
        aligned_without_high=pd.DataFrame(tickets),
    )
