"""独立成分、回复与同群资金的历史证据。任何外部名单至少滞后一个交易日。"""

import argparse
from time import perf_counter
import json
import pandas as pd
import numpy as np
from numba import njit, prange
from ..settings import require
from . import (
    membership_evidence as me,
    company_claims as cc,
    alignment as al,
    cohorts,
    flow,
    blend_grid as bg,
)
from .common import init, dump, table, digest


@njit(cache=True, parallel=True)
def ledgers(raw, t, j, h):
    x = np.empty((len(t), 4), np.float32)
    for i in prange(len(t)):
        for k in range(2):
            c, p = flow.corr(raw[k], t[i], j[i], h[i], 40)
            x[i, 2 * k] = c
            x[i, 2 * k + 1] = p
    return x


def flows(a, z, e):
    data = flow.read(a)
    window = slice(int(z.t.min()) - 40, int(z.t.max()))
    require(window.start >= 0 and window.stop < a.stop, "资金窗口越界")
    for k in range(2):
        observed = np.where(a.p.available[window], data[k, window], np.nan)
        require(np.isfinite(observed).any(axis=1).all(), "相关窗口内整日资金缺失")
        data[k, window] -= np.nanmedian(observed, axis=1)[:, None]
    ids = e.link.to_numpy()
    t = z.t.to_numpy()[ids]
    j = z.j.to_numpy()[ids]
    h = e.firm.to_numpy()
    x = ledgers(data, t, j, h)
    require((j != h).all() and (t >= 40).all(), "重复或未来同行")
    for i in np.linspace(0, len(t) - 1, 301).astype(int):
        for k in (0, 1):
            v = data[k, t[i] - 40 : t[i], [j[i], h[i]]]
            active = np.isfinite(v).all(axis=0)
            if active.sum() < 32:
                require(np.isnan(x[i, k * 2]), "流量配对过少")
            else:
                value = np.corrcoef(v[:, active])[0, 1]
                require(
                    np.isclose(value, x[i, k * 2], atol=1.0e-5, equal_nan=True),
                    "资金相关复算有差异",
                )
    return pd.DataFrame(x, columns=["net", "hit_net", "big", "hit_big"])


def pack(z, e):
    rows = z[["t", "j", "k"]]
    idx = e.link.to_numpy()
    other = rows.iloc[idx].copy()
    other["j"] = e.firm.to_numpy()
    return pd.concat([rows, other], ignore_index=True)


def replies(a, z, e):
    info = json.loads((cc.DIR / "evidence.json").read_bytes())
    path = cc.DIR / "events.parquet"
    require(info["sources"] == 3371 and info["sha"] == digest(path), "问答采集未完成")
    data = cc.timeline(a.p, pd.read_parquet(path))
    both = pack(z, e)
    days = np.asarray(a.p.days)[both.t]
    status = {}
    for delay in (365, 730, 1460):
        key = "answer" + str(delay)
        status[key] = cc.lookup(data, days, both.j, both.k, delay)
        r = np.random.default_rng(397 + delay)
        for day in ("20220524", "20230413", "20241231", "20250820", "20261031"):
            ids = np.flatnonzero(days <= day)
            ids = r.choice(ids, min(len(ids), 2000), replace=False)
            check = cc.lookup(
                data[data.visible < day],
                days[ids],
                both.j.to_numpy()[ids],
                both.k.to_numpy()[ids],
                delay,
            )
            require(
                np.array_equal(check, status[key][ids]),
                "删去后续回复导致当期答复状态改变",
            )
        print(delay, np.bincount(status[key]), flush=True)
    return pd.DataFrame(status)


def external(a, z, e):
    both = pack(z, e)
    u, idx = np.unique(
        (both.t.to_numpy(np.int64) * 323 + both.k.to_numpy()) * len(a.p.codes)
        + both.j.to_numpy(),
        return_inverse=True,
    )
    g, j = np.divmod(u, len(a.p.codes))
    t, k = np.divmod(g, 323)
    thin = pd.DataFrame(dict(t=t, j=j, k=k, witness1=-1, witness2=-1))
    results = {}
    for vendor in me.SOURCES:
        got = me.apply(a, thin, vendor)
        for key, item in got.items():
            require((item < 4).all(), "成员查询意外包含未指定见证")
            results[key] = item[idx]
    return pd.DataFrame(results)


def prepare(a, z, e, style):
    start = perf_counter()
    out = al.folder() / "facts"
    data = {"flows": flows, "answers": replies, "external": external}[style](a, z, e)
    path = out / (style + ".parquet")
    table(path, data)
    dump(
        path.with_suffix(".json"),
        dict(
            label=style,
            rows=len(data),
            split=len(z),
            sha=digest(path),
            source=digest(al.folder() / "summary.json"),
        ),
    )
    print("assembled", style, len(data), round(perf_counter() - start, 1), flush=True)


def read(name, n, m):
    path = al.folder() / "facts" / (name + ".parquet")
    meta = json.loads(path.with_suffix(".json").read_bytes())
    require(
        meta["source"] == digest(al.folder() / "summary.json")
        and meta["sha"] == digest(path)
        and meta["rows"] == m
        and meta["split"] == n,
        "公司证据指纹不符",
    )
    return pd.read_parquet(path)


def indicators(z, e, style):
    n = len(z)
    m = n + len(e)
    fee = read("flows", n, len(e))
    hit = e.rho.to_numpy() >= 0.35

    def amount(flag):
        return np.bincount(e.link, weights=np.asarray(flag) & hit, minlength=n).astype(
            np.int16
        )

    positive = (fee.net.gt(0.1) & fee.big.gt(0.1)).to_numpy()
    weak = (fee.net.gt(0) & fee.big.gt(0)).to_numpy()
    intense = (
        fee.net.ge(0.2) & fee.big.ge(0.2) & fee.hit_net.ge(0.55) & fee.hit_big.ge(0.55)
    ).to_numpy()
    anchor = e.proof.mod(4).ge(2).to_numpy()
    links = amount(np.ones(len(e), bool))
    require(np.array_equal(z.sources, amount(anchor)), "高相关财报同伴数变化")
    data = dict(
        near=links,
        confirmed=amount(positive),
        weak=amount(weak),
        intense=amount(intense),
        funded=amount(positive & anchor),
    )
    if style == "flows":
        return pd.DataFrame(data)
    src = read("answers", n, m) if style in ("answers", "all") else None
    market = read("external", n, m) if style in ("external", "all") else None
    if src is not None:
        for span in (365, 730, 1460):
            flag = src["answer" + str(span)].to_numpy()
            supply = flag[n:] == 2
            key = str(span)
            data["answer" + key] = flag[:n]
            data["said" + key] = amount(supply)
            data["filed" + key] = amount(anchor | supply)
            data["denials" + key] = amount(flag[n:] == 3)
    if market is not None:
        for delay in me.LAGS:
            suffix = str(delay)
            codes = np.stack([market[v + suffix].to_numpy() for v in me.SOURCES])
            listed = (codes & 2) > 0
            company = listed[:, :n]
            own = company.any(axis=0)
            ok = ((codes[:, :n] & 1) > 0)[
                [i for i, v in enumerate(me.SOURCES) if v != "kpl"]
            ].sum(axis=0)
            affiliate = listed[:, n:]
            together = np.any(affiliate & company[:, e.link.to_numpy()], axis=0)
            consensus = affiliate.any(axis=0)
            same = amount(consensus)
            data["listed" + suffix] = own
            data["vendors" + suffix] = company.sum(axis=0)
            data["known" + suffix] = ok
            data["beside" + suffix] = same
            data["shared" + suffix] = amount(together)
            data["trace" + suffix] = amount(anchor | consensus)
            if src is not None:
                reply = src.answer730.to_numpy()[n:]
                trust = anchor | ((consensus | (reply == 2)) & (reply != 3))
                data["support" + suffix] = amount(trust)
                data["aligned" + suffix] = amount(positive & trust)
                data["resilient" + suffix] = amount(intense & trust)
    return pd.DataFrame(data)


def trials(a, z, e, style):
    f = indicators(z, e, style)
    table(al.folder() / style / "counts.parquet", f)
    total = z.k.ge(0)
    direct = z.ranked.eq(1)
    support = z.sources.ge(1)
    strong = z.clear.eq(1)
    firm = direct | support
    yield "原顺序", total, None
    if style == "flows":
        for key in ("weak", "confirmed", "intense", "funded"):
            for n in (1, 2, 3):
                pos = f[key].ge(n)
                yield f"只限同向资金_{key}_{n}", direct | pos, None
                yield f"主营同伴或同向资金_{key}_{n}", firm | pos, None
                yield f"择优同向资金_{key}_{n}", total, direct | pos
        for cutoff in (0.25, 0.5, 0.75):
            yield (
                f"高相关同伴资金占比{cutoff:g}",
                direct | f.confirmed.ge(f.near * cutoff),
                None,
            )
        yield (
            "多位共振且行业外相关",
            firm | (f.confirmed.ge(2) & z.partial.ge(0.25)),
            None,
        )
    if style == "answers":
        for n in (365, 730, 1460):
            key = str(n)
            pos = f["answer" + key].eq(2)
            reject = f["answer" + key].eq(3)
            npeer = f["said" + key]
            other = f["filed" + key]
            yield f"排除公司否定_{key}", direct | ~reject, None
            yield f"排除否定含财报_{key}", ~reject, None
            yield f"否定仅降序_{key}", total, ~reject
            yield f"优先答复_{key}", direct | ~reject, direct | pos
            yield (
                f"优先主营同伴或答复_{key}",
                direct | ~reject,
                direct | pos | other.ge(1),
            )
            yield f"优先任一同伴有答复_{key}", direct | ~reject, direct | npeer.ge(1)
            yield f"要求公司有分项或答复_{key}", direct | pos, None
            yield (
                f"要求公司或同伴有收入或答复_{key}",
                direct | (~reject & (pos | other.ge(1))),
                None,
            )
            yield (
                f"要求公司或两同伴有收入或答复_{key}",
                direct | (~reject & (pos | other.ge(2))),
                None,
            )
    if style == "external":
        for n in me.LAGS:
            key = str(n)
            ok = f["known" + key].gt(0)
            company = f["listed" + key]
            group = f["shared" + key].ge(1)
            peer = f["beside" + key].ge(1)
            evidence = f["trace" + key].ge(2)
            yield f"可核时要求公司_{key}", direct | company | ~ok, None
            yield f"可核时要求公司及同伴_{key}", direct | group | ~ok, None
            yield f"名单可核时公司或同伴_{key}", direct | company | peer | ~ok, None
            yield f"有收入或有同伴双方在表_{key}", firm | group, None
            yield f"任二同伴有收入或在表_{key}", direct | company | evidence, None
            yield f"优先外部公司_{key}", total, company
            yield f"优先同一名单_{key}", total, group
            yield f"优先本人财报或双重证据_{key}", total, direct | company | evidence
            yield f"优先有两表佐证_{key}", total, direct | f["vendors" + key].ge(2)
    if style == "all":
        for lag in me.LAGS:
            key = str(lag)
            firm_hit = direct | f.answer730.eq(2) | f["listed" + key]
            qualified = direct | f.answer730.ne(3)
            seen = f["known" + key].gt(0)
            other = f["support" + key]
            approved = firm_hit | other.ge(2)
            benefit = other.ge(1)
            improved = f["aligned" + key].ge(1)
            money = f.confirmed.ge(2)
            for name, criteria in [
                ("本人有佐证", firm_hit),
                ("至少一位已确认", firm_hit | benefit),
                ("本人或两位同伴", approved),
                ("资金同向且同伴有证", firm_hit | improved),
                ("两位同伴或资金独立确认", approved | (money & z.partial.ge(0.25))),
                ("同群特别强", approved | (money & f.near.ge(3) & z.rho2.ge(0.45))),
                ("有证或无可核名单", approved | ~seen),
                ("同伴有证且本人有证", direct | (firm_hit & benefit)),
                ("有证且已见资金同向", direct | (approved & money)),
                ("两位同伴及资金同向", direct | (other.ge(2) & money)),
            ]:
                yield f"硬门_{name}_{key}", qualified & criteria, None
                yield f"优先_{name}_{key}", qualified, criteria
            yield (
                f"多源强度_{key}",
                qualified,
                4 * direct.astype(int)
                + 2 * firm_hit.astype(int)
                + np.minimum(other, 3)
                + np.minimum(f["aligned" + key], 2),
            )
            yield (
                f"同群置首且优先有佐证_{key}",
                qualified,
                2 * approved.astype(int) + strong.astype(int),
            )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", nargs="+", choices=["flows", "answers", "external"])
    opt = parser.parse_args()
    init()
    a = bg.sources("lagged")
    z, e = al.read(cohorts.read(a))
    for style in opt.inputs:
        prepare(a, z, e, style)


if __name__ == "__main__":
    main()
