"""附加行情只替换 12 月 4 日以后的空槽，接缝当天单独比较原始行情。"""

from types import SimpleNamespace
from unittest.mock import patch
import argparse
import json
import numpy as np
import pandas as pd
from engine import v7_peer
from engine.v7_limits import halted_at
from online.p01 import roles_data as rd, roles_market as rm, roles_risk
from research.p01.verify_online import PRICE
from ..settings import require, START, OUT
from .. import peers, risk_view
from . import forward_source as fs, prior_input as pi, strict, pool, warmup
from .common import table, dump, digest, init, ROOT
from scripts.sentiment_daily import score_of

RAW = (
    "open",
    "high",
    "low",
    "close",
    "pre_close",
    "pct",
    "amount",
    "factor",
    "ceiling",
    "floor",
)


def append(old, n, count, value=np.nan):
    result = np.full((count, *old.shape[1:]), value, dtype=old.dtype)
    result[:n] = old[:n]
    return result


def inputs(last):
    fs.verify()
    dest = fs.ROOT / last
    folder = dest / "source"
    cfg = json.loads((folder / "complete.json").read_bytes())
    require(
        cfg["last"] == last
        and cfg["lock"] == fs.HASH
        and cfg["sha"] == digest(folder / "queries.csv"),
        "原始数据索引异常",
    )
    rows = pd.read_csv(folder / "queries.csv", dtype={"key": str})
    by = {}
    for r in rows.itertuples():
        block = fs.load(folder, r.name, r.key)
        require(len(block) == r.count, "原始文件行数变化")
        by.setdefault(r.name, {})[r.key] = block
    return dest, cfg, by


def extend(dest, cfg, by):
    p, w = peers.load_panel()
    warmup.apply(p)
    base = p.pos[fs.LAST] + 1
    require(base == 1453, "样本日期变动")
    extra = cfg["days"][1:]
    days = p.days[:base] + extra
    count = len(days)
    original = p.index[base - 1]
    codes, valid, seasoned, delisted = rd.population(p.master, days)
    require(
        codes == p.codes
        and np.array_equal(valid[:base], p.valid[:base])
        and np.array_equal(seasoned[:base], p.seasoned[:base])
        and np.array_equal(delisted[:base], p.delisted[:base]),
        "证券主档或可用范围变化",
    )
    p.original_days = p.days
    p.days = days
    p.pos = {d: i for i, d in enumerate(p.days)}
    p.valid, p.seasoned, p.delisted = valid, seasoned, delisted
    with np.load(PRICE) as z:
        p.low = z["low"]
    for k in RAW + ("index", "all_pct", "all_amount"):
        setattr(p, k, append(getattr(p, k), base, count))
    p.halted = append(p.halted, base, count, False)
    cap = append(np.load(OUT / "daily_cap.npy"), base, count)
    themes = append(np.load(OUT / "concept_close.npy"), base, count)
    symbols = (
        pd.read_csv(ROOT / "features/dates.csv", dtype=str)
        .sort_values("k", key=lambda s: s.astype(int))
        .code.tolist()
    )
    require(len(symbols) == len(set(symbols)) == 323, "概念数变动")
    differences = []
    for day in cfg["days"]:
        t = p.pos[day]
        with patch.object(pi, "SRC", dest / "source"):
            _, ix, v, _ = pi.quotes(day, p.col)
        daily = by["daily"][day].set_index("ts_code")
        missing = daily.index.difference(p.all_col)
        # 避免只因上市不足 60 日标的未加入主档而遗漏全市场板块收益。
        require(len(missing) == 0, "全市场主档需要补充 " + str(missing.tolist()[:8]))
        ids = np.array([p.all_col[c] for c in daily.index])
        px = (
            by["ths_daily"][day]
            .set_index("ts_code")
            .close.reindex(symbols)
            .to_numpy(float)
        )
        sse = by["index_daily"][day]
        require(
            sse.ts_code.tolist() == ["000001.SH"] and (px > 0).all(), "指数报价异常"
        )
        index = sse.close.iat[0]
        require(np.isfinite(v).all() and (v[:, 7] > 0).all(), "开盘或复权缺失")
        if day == fs.LAST:
            require(
                index == original
                and np.allclose(px, themes[t], atol=1.0e-8, rtol=0, equal_nan=True),
                "接缝指数不同",
            )
            for offset, field in enumerate(RAW):
                ref = getattr(p, field)[t, ix]
                diff = ~np.isclose(
                    ref, v[:, offset], atol=1.0e-8, rtol=0, equal_nan=True
                )
                for k in np.where(diff)[0]:
                    differences.append(
                        dict(
                            day=day,
                            code=p.codes[ix[k]],
                            field=field,
                            prior=ref[k],
                            later=v[k, offset],
                        )
                    )
                require(not diff.any() or field == "factor", "接缝原价或限价不同")
            continue
        for k, field in enumerate(RAW):
            getattr(p, field)[t, ix] = v[:, k]
        themes[t] = px
        p.index[t] = index
        p.all_pct[t, ids] = daily.pct_chg.to_numpy()
        p.all_amount[t, ids] = daily.amount.to_numpy()
        cap[t, ids] = (
            by["daily_basic"][day]
            .set_index("ts_code")
            .reindex(daily.index)
            .total_mv.to_numpy()
            / 1e4
        )
        for row in by["suspend_d"][day].itertuples():
            if row.ts_code in p.col and halted_at(
                [str(row.suspend_timing or "")], "09:30"
            ):
                p.halted[t, p.col[row.ts_code]] = True
    table(
        dest / "joins.csv",
        pd.DataFrame(differences, columns=["day", "code", "field", "prior", "later"]),
    )
    old = p.market[:base]
    p.bounded = rd.regular(p.ceiling, p.floor)
    rd.reprice(p)
    require(np.array_equal(old, p.market[:base]), "历史市场变动")
    p.aopen = p.open * p.factor
    return p, w, cap, themes


def emotion(p, by, dest):
    m = pd.read_csv(OUT / "market_days.csv", dtype={"day": str})[
        ["t", "day", "score", "count", "bull"]
    ]
    logs = []
    for d, raw in by["daily"].items():
        t = p.pos[d]
        q = by["limit_list_d"][d]
        up = q.loc[q.limit.eq("U")]
        num = up.ts_code.nunique()
        broken = q.loc[q.limit.eq("Z")].ts_code.nunique()
        highest = int(up.limit_times.fillna(1).max()) if num else 0
        positive = int(raw.pct_chg.gt(0).sum())
        negative = int(raw.pct_chg.lt(0).sum())
        score = score_of(positive, negative, num, broken, highest)[0]
        row = dict(t=t, day=d, score=score, count=num, bull=rm.bull(p.index, t))
        if d == fs.LAST:
            require(m.iloc[-1].to_dict() == row, "接缝情绪不同")
        logs.append(
            row | dict(up=positive, down=negative, broken=broken, highest=highest)
        )
    z = pd.DataFrame(logs).sort_values("day")
    table(dest / "emotion.csv", z)
    m = pd.concat([m, z.loc[z.day.gt(fs.LAST), m.columns]], ignore_index=True)
    require(m.day.to_list() == p.days[p.pos[START] :], "市场日历错位")
    table(dest / "market_days.csv", m)
    return m


def flags(p, by, cfg, dest):
    first = p.pos[fs.LAST]
    stop = len(p.days)
    original = SimpleNamespace(days=p.original_days, codes=p.codes)
    prior = pool.load(original)
    with np.load(strict.ROOT / "constraints/recent/mask.npz") as data:
        oldclose = prior.all | data["close"]
        oldopen = data["investigation"] | data["unlock"]
    prior_unlock, prior_news = risk_view.snapshot()
    news = pd.concat(list(by["anns_d"].values()), ignore_index=True)

    def add(active, method):
        if method == "old":
            src = pd.DataFrame(prior_news, columns=["ann_date", "ts_code", "title"])
            add = news.loc[news.title.str.contains(roles_risk._KW)]
            src = pd.concat(
                [src, add[src.columns]], ignore_index=True
            ).drop_duplicates()
            src["eligible"] = src.ann_date.map(pool.plus)
        else:
            src = pd.concat(
                [pd.read_parquet(pool.SOURCE / "notice.parquet"), news],
                ignore_index=True,
            )
            src = src[src.ts_code.isin(p.col)].drop_duplicates(
                ["ann_date", "ts_code", "title"]
            )
            vis = pool.visible if method == "close" else strict.morning
            src["eligible"] = [
                vis(a, c) for a, c in zip(src.ann_date, src.rec_time, strict=True)
            ]
        with patch.object(pool, "END", p.days[-1]):
            case, log = pool.cases(p, src, method != "old")
        table(dest / f"cases_{method}.csv", log)
        active |= case

    close = np.zeros_like(p.valid)
    opened = close.copy()
    add(close, "old")
    add(close, "close")
    add(opened, "morning")
    release = pd.concat(
        [x for x in by["share_float"].values() if not x.empty], ignore_index=True
    )
    all_events = pd.concat(
        [
            pd.DataFrame(prior_unlock),
            pd.read_parquet(
                pool.SOURCE / "float.parquet",
                columns=["ts_code", "ann_date", "float_date", "float_ratio"],
            ),
            release,
        ],
        ignore_index=True,
    )
    all_events = all_events[
        all_events.ann_date.le(p.days[-1])
        & all_events.ts_code.isin(p.col)
        & all_events.float_date.ge(fs.LAST)
    ]
    for day in cfg["days"]:
        t = p.pos[day]
        next_day = p.days[t + 1] if t + 1 < stop else cfg["next_day"]
        # 信号时先排当下未来 30 自然日及买入日窗口，开盘再查隔夜新增的披露。
        known = all_events[(all_events.ann_date < day)]
        morning = known.float_date.between(day, pool.plus(day, 30))
        future = known.float_date.between(pool.plus(day), pool.plus(next_day, 30))
        close[t, known.ts_code[future].map(p.col).to_numpy(int)] = True
        opened[t, known.ts_code[morning].map(p.col).to_numpy(int)] = True
        special = by["stock_st"][day]
        st = special.ts_code[special.ts_code.isin(p.col)].map(p.col).to_numpy(int)
        close[t, st] = True
        opened[t, st] = True
    # 样本最后一个交易日原来没有次日交易窗口。该日决策仍以旧版锁定结果为准。
    table(
        dest / "seam_risk.csv",
        pd.DataFrame(
            [
                dict(
                    day=fs.LAST,
                    code=p.codes[j],
                    old=oldclose[first, j],
                    extended=close[first, j],
                )
                for j in np.flatnonzero(oldclose[first] != close[first])
            ],
            columns=["day", "code", "old", "extended"],
        ),
    )
    close[: first + 1] = oldclose[: first + 1]
    opened[: first + 1] = oldopen[: first + 1]
    return SimpleNamespace(all=close, morning=opened)


def detect(p, dest):
    from hashlib import sha256
    from pathlib import Path

    h = sha256(Path(v7_peer.__file__).read_bytes())
    for data in (
        p.market,
        p.available,
        p.ret,
        p.mark,
        p.amount,
        p.delisted,
        p.pct,
        p.adj,
    ):
        h.update(np.ascontiguousarray(data).view(np.uint8))
    path = dest / "links.json"
    if path.exists():
        obj = json.loads(path.read_bytes())
        if obj["key"] == h.hexdigest():
            return [
                v7_peer.Wave(
                    **(q | dict(members=tuple(q["members"]), masks=tuple(q["masks"])))
                )
                for q in obj["values"]
            ]
    waves = v7_peer.detect(p)
    dump(path, dict(key=h.hexdigest(), values=[vars(w) for w in waves]))
    return waves


def build(last):
    dest, cfg, by = inputs(last)
    p, original, cap, prices = extend(dest, cfg, by)
    market = emotion(p, by, dest)
    risk = flags(p, by, cfg, dest)
    table(
        dest / "eligibility.csv",
        pd.DataFrame(
            [
                dict(
                    day=d,
                    base=int(p.available[t].sum()),
                    allowed=int((p.available[t] & p.bounded[t] & ~risk.all[t]).sum()),
                    overnight=int(
                        (p.available[t - 1] & ~risk.all[t - 1] & risk.morning[t]).sum()
                    ),
                )
                for d in cfg["days"]
                if (t := p.pos[d])
            ]
        ),
    )
    print(
        "calendar", p.days[-1], "timing", market.tail(2).to_dict("records"), flush=True
    )
    waves = detect(p, dest)
    prev = [w for w in original if w.confirmed <= p.pos[fs.LAST]]
    prefix = [w for w in waves if w.confirmed <= p.pos[fs.LAST]]
    require(prev == prefix, "加入未来日线后历史同群发生变化")
    print("waves", len(prev), len(waves), flush=True)
    np.save(dest / "daily_cap.npy", cap)
    np.save(dest / "concept_close.npy", prices)
    np.savez(dest / "bounds.npz", codes=p.codes, days=p.days, low=p.low)
    np.savez_compressed(dest / "risk.npz", all=risk.all, morning=risk.morning)
    dump(
        dest / "panel.json",
        dict(
            waves=len(waves),
            prefix=len(prefix),
            stocks=len(p.codes),
            days=p.days[-len(cfg["days"]) :],
            lock=fs.HASH,
        ),
    )
    return SimpleNamespace(
        p=p,
        risk=risk,
        market=market,
        waves=waves,
        begin=p.pos[START],
        stop=len(p.days),
        prices=prices,
        dest=dest,
        cut=p.pos[fs.LAST],
    )


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--last", default="20261215")
    init()
    build(c.parse_args().last)


if __name__ == "__main__":
    main()
