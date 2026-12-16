"""逐公司概念标签的第三方复核与独立时点条件。保留未能复核的分母。"""

from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    alignment as al,
    confirm_menu as cm,
    rotate,
    specificity as sp,
    universal_links as ul,
)
from .common import init, dump, table, digest
from ..settings import OUT, require

DIR = sp.DIR / "labels"
EXTERNAL = "联合"


def cases(z, h, x):
    own = z.ranked.eq(1)
    raw = z.k.ge(0)
    core = x.adjusted2.ge(0.2) & x.companion2.ge(0.15)
    basket = x.prototype.ge(0.2) & x.other_proto.ge(0.15) & x.index_proto.ge(0.2)
    pulse = x.hits.ge(6)
    prior = x.earlier.ge(0.15)
    strong = x.adjusted5.ge(0.20) & x.companion5.ge(0.15)
    evidence = core | basket
    yield "原序", raw, None
    yield "扣两项或财报参照", own | evidence, None
    yield "扣两项或财报参照优先", raw, own | evidence
    yield "只看财报参照", own | basket, None
    yield "可核财报参照才限制", own | basket | x.prototype.isna(), None
    yield "扣五项或财报参照", own | strong | basket, None
    yield "双方均能扣除", own | (strong & core) | basket, None
    yield "至少六日同向", own | (core & pulse) | basket, None
    yield "前六十日也联动", own | (core & prior) | basket, None
    yield "六日同向或前期支持", own | (core & (prior | pulse)) | basket, None
    yield "不要求财报参照", own | core, None
    yield "只看同向且跨窗", own | (pulse & prior), None
    yield (
        "两项强度排序",
        raw,
        own.astype(int) * 3 + core.astype(int) + basket.astype(int),
    )
    for value in (0.1, 0.15, 0.2, 0.25, 0.3, 0.35):
        clear = x.adjusted2.ge(value) & x.companion2.ge(value)
        yield "去共同变化" + str(value), own | clear | basket, None
        yield "个股单独扣除" + str(value), own | x.adjusted2.ge(value), None
    # 下面使用历史财报、公司公开答复或独立成分表。不能再按同一来源的命中率作独立验证。
    firm = h.answer730.eq(2)
    denied = h.answer730.eq(3) & ~own
    public = firm | h.listed1
    supported = public | h.support1.ge(1)
    companion = h.aligned1.ge(1)
    near = h.near.ge(3)
    for name, condition in [
        ("公司或市场", public | evidence),
        ("同伴或市场", supported | evidence),
        ("同伴或强市场", supported | (core & (strong | pulse | prior)) | basket),
        ("公司或双重市场", public | (strong & core) | basket),
        ("资金或市场", public | companion | evidence),
        ("同行与市场", public | (supported & evidence) | basket),
        ("双同伴或市场", public | h.support1.ge(2) | evidence),
        ("资金且去共同变化", public | (companion & core) | basket),
        ("财报同伴或市场", z.sources.ge(1) | evidence),
        ("财报同伴或三人强同向", z.sources.ge(1) | basket | (core & pulse & near)),
        ("至少三人同向", public | basket | (core & pulse & near)),
    ]:
        yield EXTERNAL + name, own | (~denied & condition), None
    yield (
        EXTERNAL + "回复否认后排",
        raw,
        np.where(denied, 0, np.where(own | evidence, 2, 1)),
    )
    yield (
        EXTERNAL + "财报和资金同伴先验",
        raw,
        np.where(
            denied, 0, np.where(own | public | companion, 3, np.where(evidence, 2, 1))
        ),
    )


def coverage(name, index, z, h, x, links):
    selected = np.asarray(links[links >= 0])
    v = z.iloc[selected]
    direct = v.ranked.eq(1).to_numpy()
    f = h.iloc[selected]
    ext = x.iloc[selected]
    parts = []
    # 评分与实际交易隔离，未在第三方清单上不等于反对该归属。
    for target, mask in (
        ("全部", np.ones(len(v), bool)),
        ("同群覆盖", ~direct),
        ("财报", direct),
    ):
        company = (f.answer730.to_numpy() == 2) & mask
        ruled = (f.answer730.to_numpy() == 3) & mask
        valid = (f.known1.to_numpy() > 0) & mask
        listed = f.listed1.to_numpy() & valid

        def ratio(count, denom):
            return float(count.sum() / denom.sum()) if denom.sum() else np.nan

        parts.append(
            dict(
                id=index,
                label=name,
                uses_external=name.startswith(EXTERNAL),
                target=target,
                rows=mask.sum(),
                historical=valid.sum(),
                matched=listed.sum(),
                match_rate=ratio(listed, valid),
                company=company.sum(),
                deny=ruled.sum(),
                business=ratio(company, mask),
                negative=ratio(ruled, mask),
                peer=ratio((v.sources.to_numpy() > 0) & mask, mask),
                prototype=ratio(ext.prototype.notna().to_numpy() & mask, mask),
                cohort=ratio((f.support1.to_numpy() > 0) & mask, mask),
            )
        )
    return parts


def describe(z, h, x):
    # 只分箱原来允许价格覆盖的归属。排除公司已有收入证据的记录，避免和财报参照混用。
    loc = z.ranked.eq(0) & z.clear.eq(1)
    v = h.loc[loc]
    pairs = pd.DataFrame(
        dict(
            member=v.listed1.where(v.known1.gt(0)).astype(float),
            reply=v.answer730.eq(2),
            denial=v.answer730.eq(3),
            anchor=v.support1.gt(0),
        )
    )
    reports = []
    for field in (
        "adjusted2",
        "adjusted5",
        "companion2",
        "companion5",
        "prototype",
        "other_proto",
        "earlier",
        "hits",
    ):
        bins = (
            [-1, 0, 2, 4, 5, 6, 7, 8]
            if field == "hits"
            else [-2, 0, 0.1, 0.2, 0.3, 0.4, 0.5, 2]
        )
        groups = (
            pd.cut(x.loc[loc, field], bins, right=True)
            .astype(str)
            .replace({"nan": "缺失"})
        )
        frame = pairs.groupby(groups, observed=True, dropna=False).agg(
            rows=("member", "size"),
            coverage=("member", "count"),
            rate=("member", "mean"),
            answer=("reply", "mean"),
            negative=("denial", "mean"),
            support=("anchor", "mean"),
        )
        reports.append(frame.rename_axis("bin").reset_index().assign(item=field))
    table(DIR / "separation.csv", pd.concat(reports, ignore_index=True))


def inputs():
    q = ul.get()
    (z,) = ul.read(q, False)
    h = cm.confidence(z)
    x = sp.load()
    require(len(x) == len(h) == len(z), "公司证据错位")
    return q, z, h, x


def main():
    init()
    tick = perf_counter()
    q, z, h, x = inputs()
    describe(z, h, x)
    original = al.order(z)
    report = []
    maps = []
    names = []
    base = []
    for index, (title, mask, priority) in enumerate(cases(z, h, x)):
        links = rotate.choose_links(z, original, mask, priority, len(q))
        if index == 0:
            require(
                np.array_equal(q.k.to_numpy(), z.k.to_numpy()[links]), "未复现原主概念"
            )
        maps.append(links)
        names.append(title)
        report.extend(coverage(title, index, z, h, x, links))
        base.append(
            dict(
                id=index,
                name=title,
                same=int((maps[0] == links).sum()),
                changed=int(((links >= 0) & (links != maps[0])).sum()),
                excluded=int((links < 0).sum()),
            )
        )
        print(
            index,
            title,
            len(q) - base[-1]["excluded"],
            round(perf_counter() - tick, 1),
            flush=True,
        )
    table(DIR / "coverage.csv", pd.DataFrame(report))
    table(DIR / "summary.csv", pd.DataFrame(base))
    np.savez_compressed(
        DIR / "mapping.npz", rows=np.stack(maps), names=np.asarray(names)
    )
    dump(
        DIR / "audit.json",
        dict(
            size=len(maps),
            input=digest(sp.DIR / "audit.json"),
            company=digest(ul.root() / "confidence.json"),
            labels=digest(OUT / "concepts.csv"),
            files={
                k: digest(DIR / k)
                for k in (
                    "summary.csv",
                    "separation.csv",
                    "mapping.npz",
                    "coverage.csv",
                )
            },
        ),
    )


if __name__ == "__main__":
    main()
