"""锁定月度研究方案的短期接续检验，沿用旧仓和已结算的观察账户。只写隔离研究目录。"""

from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import argparse
import json

import numpy as np
import pandas as pd

from . import (
    allocations,
    bank,
    basket,
    confirm_menu as cm,
    continuity as ct,
    continuity_review as cr,
    continuity_variants as cv,
    event_checks as ec,
    forward_choices as fc,
    forward_panel as fp,
    forward_replay as fr,
    forward_source as fs,
    guarded,
    labels,
    manual,
    period_bank as pb,
    prior_grid as pg,
    prior_input as pi,
    rank_slots as slots,
    reference,
    regulatory,
    rolling,
    roster,
)
from .common import init, dump, digest, table
from ..settings import require, OUT

DIR = ct.DIR / "extension"
LOCK = DIR / "locked.json"
TZ = timezone(timedelta(hours=8))


def dependencies():
    result = {}
    base = Path(__file__).parent
    for short in [
        "continuity.py",
        "roster.py",
        "confirm_menu.py",
        "smooth.py",
        "period_bank.py",
        "month_links.py",
        "guarded.py",
        "continuity_review.py",
        "continuity_variants.py",
        "CONTINUATION.md",
    ]:
        result[short] = digest(base / short)
    for path in [
        ct.DIR / "recent/schedule.npz",
        ct.DIR / "recent/layout.csv",
        cr.DIR / "rankings.csv",
        cr.DIR / "daily.parquet",
        cr.DIR / "orders.parquet",
        guarded.DIR / "fixed/accounts.parquet",
        guarded.DIR / "fixed/orders.parquet",
        guarded.DIR / "additional.npz",
        fs.ROOT / "lock.json",
        slots.source("verified/2") / "execution.npz",
        slots.source("verified/2") / "calendar.npz",
        pb.ROOT / "2/series.npz",
        ec.DIR / "verified_vesting.csv",
        ec.DIR / "cases_verified/instruments.csv",
    ]:
        result[str(path.relative_to(OUT)).replace(chr(92), "/")] = digest(path)
    return result


def freeze():
    fs.verify()
    layout = ct.layout()[3]
    orders = {}
    data = cr.read(cr.DIR, "rankings.csv")
    for cfg, label in zip(cv.KEYS, cv.NAMES, strict=True):
        q = layout.loc[cfg]
        z = data[(data.algo == label) & (data.signal == 20261130) & (data["rank"] <= 2)]
        require(len(z) == 2 and q.gate == 4, "没有月末名单")
        orders[label] = dict(
            rule=cfg,
            group=int(q.group),
            first=float(q["first"]),
            gate=int(q.gate),
            last=z.sort_values("rank").expert.astype(int).tolist(),
        )
    saved = dict(asof=fs.LAST, previous=fs.HASH, orders=orders, hashes=dependencies())
    if LOCK.exists():
        old = json.loads(LOCK.read_bytes())
        old.pop("timestamp")
        require(saved == old, "预设依赖变化，拒绝重写")
    else:
        dump(LOCK, dict(timestamp=datetime.now(TZ).isoformat(), **saved))
    print(digest(LOCK), orders, flush=True)
    return saved


def build(last):
    source, cfg, by = fp.inputs(last)
    target = DIR / last
    target.mkdir(exist_ok=True, parents=True)
    quotes = pi.quotes

    def from_base(day, col):
        with patch.object(pi, "SRC", source / "source"):
            return quotes(day, col)

    with (
        patch.object(pi, "quotes", from_base),
        patch.object(fp, "inputs", lambda _: (target, cfg, by)),
    ):
        a = fp.build(last)
    return a, cfg, by, source


def cases(p, last, clock):
    path = ec.DIR / "cases_verified"
    file = path / "instruments.csv"
    info = json.loads((path / "cases.json").read_bytes())
    require(digest(file) == info["files"]["instruments"], "立案记录有变")
    q = pd.read_csv(file, dtype=str, keep_default_na=False)
    q["progress"] = q.progress.eq("True")
    intervals = regulatory.intervals(q, clock, last)
    mask = np.zeros_like(p.valid)
    days = np.asarray(p.days)
    for item in intervals.itertuples():
        if item.code not in p.col:
            continue
        start = days.searchsorted(item.start)
        stop = days.searchsorted(item.end) if item.end else len(days)
        mask[start:stop, p.col[item.code]] = True
    return mask, intervals


def risks(a, src, by, cfg):
    p = a.p
    close, morning = ec.periods(p, ec.load("verified"), days=60, both=True)
    case, log = cases(p, p.days[-1], "close_seen")
    new, extra = cases(p, p.days[-1], "open_seen")
    table(a.dest / "extra_close.csv", log)
    table(a.dest / "extra_open.csv", extra)
    mask = close | case
    deny = morning | new
    anchor = a.cut + 1
    reference0 = guarded.load()
    for key, calc in (("close", mask), ("before", deny)):
        old = reference0[key]
        require(
            np.array_equal(old[:anchor], calc[:anchor]),
            "追加后改变原有风险 "
            + key
            + " "
            + str(int((old[:anchor] != calc[:anchor]).sum())),
        )
    a.risk.all |= mask
    a.risk.morning |= deny
    a.p.valid &= ~a.risk.morning
    require(
        np.array_equal(a.risk.all[:anchor], src.a.risk.all[:anchor])
        and np.array_equal(a.risk.morning[:anchor], src.a.risk.morning[:anchor]),
        "主区间风控有变",
    )
    incoming = pd.concat(list(by["anns_d"].values()), ignore_index=True)
    tail = incoming[(incoming.ann_date > "20261215") & incoming.ts_code.isin(p.col)]
    # 本次最多追加 12 月 16 日一种新披露日。日期未知时沿用下一日可知原则。
    pattern = (
        r"调查通知|被立案|立案告知|解除限售|解锁条件|解除限.*成就|授予完成|登记完成"
    )
    highlights = tail[tail.title.str.contains(pattern, na=False)].copy()
    if len(highlights):
        from . import pool, strict

        for row in highlights.itertuples():
            j = p.col[row.ts_code]
            a.risk.all[
                np.asarray(p.days) >= pool.visible(row.ann_date, row.rec_time), j
            ] = True
            a.risk.morning[
                np.asarray(p.days) >= strict.morning(row.ann_date, row.rec_time), j
            ] = True
        a.p.valid &= ~a.risk.morning
    table(a.dest / "latest.csv", highlights)
    require(
        p.days[-1] == cfg["last"]
        and p.days[-1] <= fs.LIMIT
        and all(x[:6] == "202612" for x in cfg["days"]),
        "跨月时须重排",
    )
    table(
        a.dest / "effective_risks.csv",
        pd.DataFrame(
            [
                dict(
                    day=day,
                    cut=int(a.risk.all[t].sum()),
                    open_excluded=int(a.risk.morning[t].sum()),
                    extra=int(mask[t].sum()),
                    before=int(deny[t].sum()),
                )
                for day in cfg["days"]
                if (t := p.pos[day]) >= a.cut
            ]
        ),
    )


def with_prices(a, account, book):
    account.index = a.prices
    account.low = a.p.low
    with patch.object(
        bank, "load_candidates", lambda *args, **kw: (account, account.series)
    ):
        return bank.create(a, book)


def compose(a, b, start, frame):
    ac = manual.Account(a)
    ac.mode = "priority"
    ac.kind = "lagged"
    ac.scope = "all"
    meta = SimpleNamespace(a=a, tags=ac, book=b.book)
    new = cm.picks(meta, frame)
    i = start - a.begin
    size = b.size[1]
    require(
        np.array_equal(b.picks[:, i:], new[:, i:size]),
        "追加后 576 个模板首选有变化 "
        + str(int((b.picks[:, i:] != new[:, i:size]).sum())),
    )
    new[:, :i] = b.picks[:, :i]
    ac.series = new
    frame = frame[frame.k.ge(0)]
    t, j = frame.t.to_numpy(int), frame.j.to_numpy(int)
    values = (
        frame.ranked + 2 * frame.clear + 4 * frame.strong + 8 * frame.weak
    ).to_numpy(np.uint8)
    for attr, raw in (("wave", frame.wave), ("theme", frame.k), ("quality", values)):
        older = getattr(b.tags, attr)
        current = np.full(
            (a.stop, len(a.p.codes)), 0 if attr == "quality" else -1, older.dtype
        )
        current[:start] = older[:start]
        current[t, j] = np.asarray(raw)
        setattr(ac, attr, current)
    ii, dd = np.where(ac.series >= 0)
    require((ac.theme[dd + a.begin, ac.series[ii, dd]] >= 0).all(), "拟单缺少主题")
    table(
        a.dest / "selected.csv",
        pd.DataFrame({"t": dd + a.begin, "j": ac.series[ii, dd], "expert": ii}).query(
            "t>=@start"
        ),
    )
    current = with_prices(a, ac, b.book)
    require(np.array_equal(current.picks[:, :size], b.picks), "历史首选变化")
    return current


def online(a, base, source, start):
    loader = fs.load
    with patch.object(
        fs, "load", lambda _, name, key: loader(source / "source", name, key)
    ):
        fc.online(a, start)
    data = pd.read_csv(a.dest / "online.csv", dtype={"day": str})
    ac = manual.Account(a)
    reference.set_control(ac)
    for m in data.itertuples():
        ac.series[0, m.t - a.begin] = m.j
        if m.j >= 0:
            ac.wave[m.t, m.j] = m.wave
    require(np.array_equal(ac.series[:, : base.size[1]], base.picks), "基准名单有变化")
    return with_prices(a, ac, base.book)


def observed(b):
    raw = allocations.series(b)
    old = pb.observations(False, 2)
    n = old[0].shape[1]
    for x, y in zip(raw, old, strict=True):
        require(np.array_equal(x[:, :n], y), "观察账户被新增数据改写")
    pre = pb.observations(True, 2)
    offset = pre[0].shape[1]
    full = [np.column_stack([pre[i], raw[i] + pre[i][:, -1:]]) for i in (1, 2)]
    active = np.ascontiguousarray(roster.observer(*full, 7, 4, 1)[:, offset:])
    with np.load(ct.DIR / "recent/schedule.npz") as src:
        require(np.array_equal(active[:, :n], src["enabled"][4]), "跨期改变历史开关")
    return active


def history(name, start):
    if name == "online":
        base = guarded.DIR / "fixed"
        curves = pd.read_parquet(base / "accounts.parquet")
        trades = pd.read_parquet(base / "orders.parquet")
    else:
        curves = cr.read(cr.DIR, "daily.parquet")
        trades = cr.read(cr.DIR, "orders.parquet")
    return [q[(q.algo == name) & (q.begin == start)] for q in (curves, trades)]


def verify_prefix(h, o, name, origin):
    earlier, prior = history(name, origin)
    old = h[h.day <= fs.LAST]
    require(
        np.array_equal(earlier.day, old.day)
        and np.allclose(earlier.nav, old.nav, atol=1.0e-11, rtol=1.0e-11),
        "旧净值不同 " + name,
    )
    keys = ["signal", "entry", "exit_signal", "exit", "code", "reason"]
    left = prior.copy()
    right = o[o.signal <= fs.LAST].copy()
    for col in ("entry", "exit_signal", "exit"):
        right.loc[right[col] > fs.LAST, col] = ""
    right.loc[right.exit_signal.eq(""), "reason"] = ""
    for x in (left, right):
        x["reason"] = x.reason.fillna("")
    require(
        np.array_equal(
            left.sort_values(["signal", "code"])[keys].fillna(""),
            right.sort_values(["signal", "code"])[keys].fillna(""),
        ),
        "交界交易记录不同 " + name,
    )


def evaluate(b, base, config):
    flags = observed(b)
    themes = basket.contexts(b)
    n = b.size[1]
    seam = b.stamp(fs.LAST)
    rows = []
    logs = []
    orders = []
    detail = []
    plans = config["orders"]
    with np.load(ct.DIR / "recent/schedule.npz") as raw:
        prior = raw["order"]
    for name in (*plans, "online"):
        if name == "online":
            book = base
            active = np.ones((1, n), bool)
            schedule = np.zeros((1, n), np.int16)
            subjects = np.full((1, n), -1, np.int16)
            design = slots.designs().iloc[24].copy()
            design["width"] = 1
            weight = 1.0
        else:
            meta = plans[name]
            book = b
            active = flags
            subjects = themes
            earlier = prior[meta["group"]]
            require(
                np.array_equal(earlier[:, -1], meta["last"])
                and earlier.shape[1] == seam + 1,
                "未使用截止日选择",
            )
            schedule = np.column_stack(
                [earlier, np.repeat(earlier[:, -1:], n - earlier.shape[1], axis=1)]
            )
            design = slots.designs().iloc[0]
            weight = meta["first"]
        for t in range(seam, n):
            for pos in range(len(schedule)):
                r = schedule[pos, t]
                detail.append(
                    dict(
                        algo=name,
                        day=b.dates[t],
                        slot=pos,
                        expert=r,
                        active=bool(active[r, t]),
                        picked=int(book.picks[r, t]),
                        as_of=b.dates[t - 1],
                    )
                )
        for start in (2022, 2023, 2024, 2025, 2026, 0):
            first = max(0, b.stamp(str(start) + "0101") - 1) if start else seam
            h, o = slots.verify(book, schedule, active, subjects, design, first, n)
            if name != "online":
                h["nav"] = weight * h.slot_0 + (1.0 - weight) * h.slot_1
            if start:
                verify_prefix(h, o, name, start)
            piece = h[h.day >= fs.LAST].copy()
            for k in ("n", "w"):
                piece[k] = piece[k] - piece[k].iat[0]
            piece["total"] = piece.nav
            piece["nav"] = piece.nav / piece.nav.iat[0]
            stamp = dict(algo=name, begin=start)
            logs.append(piece.assign(**stamp))
            v = rolling.stats(
                piece.nav.to_numpy(),
                piece.n.to_numpy(),
                piece.w.to_numpy(),
                0,
                len(piece),
            )
            campaign = dict(
                **stamp,
                n=int(v[0]),
                w=int(v[1]),
                win=v[1] / v[0] if v[0] else np.nan,
                equity=v[2],
                dd=v[3],
                sessions=len(piece) - 1,
                full=piece.total.iat[-1],
            )
            if len(o):
                z = o[
                    (o.signal >= fs.LAST)
                    | (o.entry.ne("") & (o.exit.eq("") | (o.exit > fs.LAST)))
                ].copy()
            else:
                z = o
            if len(z):
                p = b.a.p
                for x in z[z.entry.ne("")].itertuples():
                    d = x.t + 1
                    require(
                        p.days[d] == x.entry
                        and not book.a.risk.all[x.t, x.j]
                        and not book.a.risk.morning[d, x.j]
                        and not p.halted[d, x.j]
                        and p.open[d, x.j] < p.ceiling[d, x.j],
                        "接续买入无效",
                    )
                    if x.exit:
                        u = p.pos[x.exit]
                        require(
                            d < u
                            and x.entry <= x.exit_signal < x.exit
                            and p.open[u, x.j] > p.floor[u, x.j]
                            and np.isclose(
                                p.aopen[u, x.j] / p.aopen[d, x.j] - 1.0,
                                x.net,
                                atol=1e-11,
                                rtol=1e-11,
                            ),
                            "接续成交无效",
                        )
                require(
                    int((z.exit > fs.LAST).sum()) == v[0]
                    and int(z.net.gt(0.0).sum()) == v[1],
                    "接续平仓计数不符",
                )
                orders.append(z.assign(**stamp))
            else:
                require(v[0] == 0, "缺失订单")
            rows.append(campaign)
    dest = b.a.dest
    outcomes = pd.DataFrame(rows)
    actual = pd.concat(orders, ignore_index=True)
    table(dest / "comparison.csv", outcomes)
    table(dest / "daily.parquet", pd.concat(logs, ignore_index=True))
    table(dest / "orders.parquet", actual)
    table(dest / "decisions.csv", pd.DataFrame(detail))
    fr.record(b.a, actual)
    print(
        outcomes[outcomes.begin.isin([0, 2022])].round(5).to_string(index=False),
        flush=True,
    )


def run(last):
    config = freeze()
    a, cfg, by, source = build(last)
    start = a.cut - 29
    with pb.assets(False) as b:
        base = rolling.control(b.a)
        risks(a, b, by, cfg)
        frame = fc.join(a, start)
        with (
            patch.object(labels, "END", last),
            patch.object(labels, "quotes", pg.padded),
        ):
            plus = compose(a, b, start, frame)
            p01 = online(a, base, source, start)
            evaluate(plus, p01, config)
    outputs = [
        "comparison.csv",
        "daily.parquet",
        "orders.parquet",
        "decisions.csv",
        "selected.csv",
        "ledger.csv",
        "online.csv",
        "effective_risks.csv",
        "proof.parquet",
        "seam_risk.csv",
    ]
    dump(
        a.dest / "audit.json",
        dict(
            locked=digest(LOCK),
            through=last,
            days=cfg["days"][1:],
            prefix=(a.cut + 1 - a.begin) * 576,
            checked=(a.cut - start + 1) * 576,
            source=digest(source / "source/complete.json"),
            files={k: digest(a.dest / k) for k in outputs},
        ),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--last", default="20261215")
    parser.add_argument("--freeze", action="store_true")
    opts = parser.parse_args()
    init()
    if opts.freeze:
        freeze()
    else:
        run(opts.last)


if __name__ == "__main__":
    main()
