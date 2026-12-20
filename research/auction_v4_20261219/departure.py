"""突破领先同群后的卖出与领涨相关性衰减假设。后者及组合是事后探索。"""

from __future__ import annotations

from itertools import product
import numpy as np

from .config import STARTS, write
from .balance import MAIN
from .partial import samples, frame, CONDITIONS
from .partial_check import winners
from .resilience import quick, compare, scenarios
from .guarded import History
from .exposure import stats
from .evaluate import intervals

RULES = {
    "lead5": (11, 2, 2, 100),
    "rho": (18, 1, 1, 100),
    "lead_half": (11, 2, 2, 50),
    "rho_half": (18, 1, 1, 50),
}
BASE = (0, 0, 0, 0)
PROBE = (1, 1, 0, 100)


def flag(data, kind="lead5", level=None, age=None):
    _, p, f, _ = data
    live = np.isfinite(f[:, :, 6]) & np.isfinite(f[:, :, 8])
    age_index = np.arange(f.shape[1])[None, :]
    if kind == "lead5":
        return (
            live
            & (p[:, 0, None] < 0)
            & (age_index >= (age or 2))
            & (f[:, :, 0] > f[:, :, 6] + (5 if level is None else level))
        )
    if kind == "rho":
        return (
            live
            & (p[:, 0, None] > 0)
            & (age_index >= (age or 1))
            & (f[:, :, 5] < (0.5 if level is None else level))
        )
    raise ValueError(kind)


def from_gate(data, gate):
    """将预先计算的条件布尔值直接作为负值开关。原始同群数据只读，不写回基础样本。"""
    x, p, raw, m = data
    f = raw.copy()
    # 条件序号 1 的逻辑为第 6 列小于 0，前置要求第 6、8 列都有值。
    # 在合并布尔条件时仅用该位传递开关，不当作同伴的真实涨幅。
    f[:, :, 6] = np.where(gate, -1.0, 1.0)
    f[:, :, 8] = 1.0
    return x, p, f, m


def records(data, s, tag):
    x = data[0]
    r = RULES[tag]
    base = frame(data, s, BASE)
    alt = frame(data, s, r)
    gate = flag(data, tag)
    f = frame(from_gate(data, gate), s, PROBE)
    np.testing.assert_array_equal(alt, f)
    v = quick(base.to_numpy())
    rows = []
    # 禁用该股票本次持仓中的可选退出，保留它原期限内后来可能遇到的行情。
    for d, day in alt[alt.early_signal == 1].iterrows():
        lot = int(day.src)
        t = x.days.searchsorted(d)
        sid = abs(int(day.sid))
        new = gate.copy()
        new[lot] = False
        omitted = frame(from_gate(data, new), s, PROBE)
        rec = compare(v, quick(omitted.to_numpy()))
        actual = alt[(alt.src == lot) & (alt.sold > 0)]
        original = base[(base.src == lot) & (base.sold > 0)]
        rows.append(
            dict(
                start=s,
                tag=tag,
                kind="exit",
                signal=x.days[lot],
                day=d,
                code=x.stocks[sid],
                new_sell=int(actual.index[0]) if len(actual) else 0,
                old_sell=int(original.index[0]) if len(original) else 0,
                new_stock=float(actual.gain.iloc[0]) if len(actual) else np.nan,
                old_stock=float(original.gain.iloc[0]) if len(original) else np.nan,
                rho=data[2][lot, t - lot, 5],
                r=data[2][lot, t - lot, 0],
                peer=data[2][lot, t - lot, 6],
                **rec,
            )
        )
    for d, day in alt[(alt.bought == 1) & (base.bought == 0)].iterrows():
        t = x.days.searchsorted(d)
        shock = np.zeros((len(x.days), 3))
        shock[t, 0] = 1.0
        omitted = frame(data, s, r, shock=shock)
        rows.append(
            dict(
                start=s,
                tag=tag,
                kind="extra",
                signal=x.days[t - 1],
                day=d,
                code=x.stocks[abs(int(day.sid))],
                **compare(v, quick(omitted.to_numpy())),
            )
        )
    return rows


def verify_features(data):
    from .config import table

    x, p, f, m = data
    raw = table("peer_rebuild")
    y = f.copy()
    for record in raw.itertuples():
        t = x.days.searchsorted(record.signal)
        assert x.days[t + record.age] == record.day
        assert x.stocks[abs(int(p[t, 0]))] == record.code
        y[t, record.age, [0, 1, 5, 6, 7, 8]] = (
            record.r,
            record.r3,
            record.rho,
            record.peer,
            record.peer3,
            record.breadth,
        )
    out = []
    for tag in ("lead5", "rho"):
        b = (x, p, y, m)
        shifted = flag(b, tag) != flag(data, tag)
        for s in STARTS[:-1]:
            base = frame(data, s, RULES[tag])
            candidate = frame(b, s, RULES[tag])
            out.append(
                dict(
                    tag=tag,
                    start=s,
                    signals=int(shifted.sum()),
                    value=(base.nav - candidate.nav).abs().max(),
                    differences=(base.early_signal != candidate.early_signal).sum(),
                    gain=candidate.nav.iloc[-1] - 1,
                )
            )
    return out


def run():
    assert winners()["peer_all"] == RULES["lead5"] and CONDITIONS[18] == "correlation"
    stats_grid, paths, annual, events = [], [], [], []
    for early in (False, True):
        a = History(early)
        variants = scenarios(a)
        data = samples(early)
        if not early:
            write("departure_rebuild", verify_features(data))
        starts = STARTS[-1:] if early else STARTS[:-1]
        references = {
            (s, mode): quick(frame(data, s, BASE, mode).to_numpy())
            for s, mode in product(
                starts, ("matched", "miss", "direct", "late", "open")
            )
        }
        for tag, thresholds in [
            ("lead5", np.arange(6, 16) * 0.5),
            ("rho", np.arange(40, 61) * 0.01),
        ]:
            for s in starts:
                events += records(data, s, tag)
            for value, age in product(thresholds, (1, 2, 3)):
                modified = from_gate(data, flag(data, tag, value, age))
                for (s, mode), ref in references.items():
                    result = frame(modified, s, PROBE, mode)
                    stats_grid.append(
                        dict(
                            tag=tag,
                            threshold=value,
                            age=age,
                            start=s,
                            mode=mode,
                            triggered=result.early_signal.sum(),
                            **compare(ref, quick(result.to_numpy())),
                        )
                    )
        for tag, g in [
            ("v4", None),
            ("lead5", flag(data)),
            ("rho", flag(data, "rho")),
            ("joint", flag(data) | flag(data, "rho")),
        ]:
            x, p, f, m = from_gate(data, g) if g is not None else data
            rule = PROBE if g is not None else BASE
            for allocation in ("v4", "D20half", "D20", "balance", "active"):
                for s in starts:
                    for mode in (
                        "matched",
                        "miss",
                        "direct",
                        "late",
                        "tick",
                        "adverse",
                        "open",
                    ):
                        b = variants[allocation][0]
                        y = frame((x, b.p, f, m), s, rule, mode)
                        rec = dict(tag=tag, allocation=allocation, start=s, mode=mode)
                        paths.append(
                            dict(**rec, **stats(y), triggered=y.early_signal.sum())
                        )
                        if s == MAIN and mode == "matched":
                            annual.extend(dict(**rec, **r) for r in intervals(y))
    write("departure_grid", stats_grid)
    write("departure_year", annual)
    write("departure_events", events)
    u = write("departure", paths)
    print(
        u[
            (u["mode"] == "matched")
            & (u.start == MAIN)
            & u.allocation.isin(("v4", "D20half"))
        ][["tag", "allocation", "gain", "dd", "w", "n", "triggered"]]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    run()
