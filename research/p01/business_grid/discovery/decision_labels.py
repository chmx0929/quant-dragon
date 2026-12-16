"""比较在每一个候选股票内部，保留、改变或者拒绝原有业务归属。"""

import argparse
import json
from time import perf_counter

import numpy as np
import pandas as pd
from . import (
    alignment as al,
    confirm_menu as cm,
    decision_links as dl,
    rotate,
    specificity as sp,
    specific_rules as sr,
    universal_links as ul,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = dl.DIR / "assignment"


def data():
    with dl.separate():
        q = ul.get()
        z, e = ul.read(q)
        h = cm.confidence(z)
        x = sp.load()
    require(
        len(z) == len(x) == len(h) and z.row.is_monotonic_increasing, "归属数据不齐"
    )
    return q, z, e, h, x


def checks(z, h, x):
    own = z.ranked.eq(1)
    direct = z.sources.ge(1)
    near = h.near.ge(3)
    same = z.clear.eq(1)
    all_rows = z.k.ge(0)
    ultra = same & near & z.rho2.ge(0.45) & z.own60.ge(0.50) & z.own20.ge(0.35)
    denials = h.answer730.eq(3)
    firm = h.answer730.eq(2)
    quote = h.listed1
    public = (firm | quote) & ~denials
    core = (x.adjusted2.ge(0.2) & x.companion2.ge(0.15)) | (
        x.prototype.ge(0.2) & x.other_proto.ge(0.15) & x.index_proto.ge(0.2)
    )
    yield "同群强证据或财报", own | ultra, None
    yield "仅强价量通道", same, None
    yield "财报同时强同群", own & same, None
    yield "要有财报同伴", z.supports.ge(1), None
    yield "只接受业务收入占比", z.proof.mod(4).eq(3), None
    yield "有同群财报与扣共同因素", own | (direct & core), None
    yield "增加资金认同", own | h.confirmed.gt(0), None
    yield "至少两个资金同伴", own | h.confirmed.ge(2), None
    yield "强资金认同", own | h.intense.gt(0), None
    yield "财报同伴也有资金认同", own | h.funded.gt(0), None
    yield "两种同伴均有", own | (direct & h.confirmed.gt(0)), None
    yield "资金同伴优先", all_rows, own | h.confirmed.gt(0)
    yield "强联动在前再看资金", all_rows, np.minimum(h.confirmed, 3)
    yield "先看财报再看强同群", all_rows, own
    for r in [0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60]:
        yield f"第二位相关至少{r}", own | z.rho2.ge(r), None
        yield f"短窗价格至少{r}", own | z.own20.ge(r), None
        yield f"长窗价格至少{r}", own | z.own60.ge(r), None
    for k in [1, 2, 3, 4, 5, 7, 10]:
        yield "高相关同伴数" + str(k), own | h.near.ge(k), None
    for year in [365, 730, 1460]:
        ans = h["answer" + str(year)]
        yield "联合排除否定线索" + str(year), own | ans.ne(3), None
        yield "联合本人报告或肯定线索" + str(year), own | ans.eq(2), None
        yield (
            "联合本人或同伴肯定线索" + str(year),
            own | ans.eq(2) | h["filed" + str(year)].gt(0),
            None,
        )
    for lag in ["1", "5", "21"]:
        available = h["known" + lag] > 0
        external = h["listed" + lag]
        yield "联合至少一家有记录" + lag, own | external, None
        yield "联合两家以上记录" + lag, own | h["vendors" + lag].ge(2), None
        yield "联合有覆盖才限制" + lag, own | external | ~available, None
        yield "联合企业或第三方" + lag, own | ((firm | external) & ~denials), None
        yield (
            "联合供应和同伴" + lag,
            own | ((firm | external | h["support" + lag].gt(0)) & ~denials),
            None,
        )
        yield "联合有共同来源" + lag, own | h["shared" + lag].ge(1), None
    yield "联合企业为主同群压过", own | public | ultra, None
    yield (
        "联合先价格再业务证据",
        all_rows,
        np.where(
            own,
            4,
            np.where(public, 3, np.where(denials, 0, np.where(direct | core, 2, 1))),
        ),
    )
    yield "联合在场企业优先", all_rows, own | public
    yield "联合独立业务或价格复核", own | public | core, None
    yield "联合明确否认降权", all_rows, ~denials
    yield "联合高相关同伴有企业与资金", own | h.aligned1.ge(1), None


def generate(q, z, e, h, x):
    order = al.order(z)
    base = rotate.choose_links(z, order, np.ones(len(z), bool), None, len(q))
    require(
        (base >= 0).all() and np.array_equal(z.k.to_numpy()[base], q.k),
        "已有归属无法恢复",
    )
    yield "original", "原顺序", "same", base
    for group, rules in [
        ("specific", sr.cases(z, h, x)),
        ("basic", rotate.core(z, e)),
        ("evidence", checks(z, h, x)),
    ]:
        for title, keep, pref in rules:
            if title in ("原序", "原顺序"):
                continue
            if pref is None:
                pruned = np.where(np.asarray(keep)[base], base, -1)
                yield group, title, "veto", pruned
            retain = title != "先看财报再看强同群"
            choice = rotate.choose_links(
                z, order, keep, pref, len(q), group_first=retain
            )
            if pref is None:
                require(
                    np.array_equal(choice[pruned >= 0], pruned[pruned >= 0]),
                    "可行首选意外变化",
                )
            yield group, title, "reassign" if pref is None else "rerank", choice


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--limit", type=int)
    args = cli.parse_args()
    tic = perf_counter()
    init()
    root = DIR if args.limit is None else DIR / "pilot"
    root.mkdir(exist_ok=True, parents=True)
    q, z, e, h, x = data()
    rows = []
    stats = []
    checks = []
    cache = {}
    origin = None
    for i, (block, name, mode, choice) in enumerate(generate(q, z, e, h, x)):
        if args.limit and i >= args.limit:
            break
        if origin is None:
            origin = choice
        raw = np.ascontiguousarray(choice, dtype=np.int32)
        from hashlib import sha256

        token = sha256(raw.tobytes()).hexdigest()
        if token not in cache:
            cache[token] = len(cache)
            loc = raw >= 0
            idx = raw[loc]
            require(
                np.array_equal(z.row.to_numpy()[idx], np.flatnonzero(loc))
                and np.all(
                    (z.ranked.to_numpy()[idx] == 1) | (z.clear.to_numpy()[idx] == 1)
                ),
                "股票错配或身份无证据",
            )
            checks.extend(sr.coverage(name, cache[token], z, h, x, choice))
            rows.append(raw)
        stats.append(
            dict(
                rule=i,
                id=cache[token],
                category=block,
                name=name,
                kind=mode,
                external=name.startswith("联合"),
                dropped=int((choice < 0).sum()),
                moved=int(((choice != origin) & (choice >= 0)).sum()),
                sha=token,
            )
        )
        if i % 25 == 0:
            print(i, len(rows), round(perf_counter() - tic, 2), flush=True)
    files = ["options.csv", "coverage.csv", "map.npy"]
    table(root / files[0], pd.DataFrame(stats))
    table(root / files[1], pd.DataFrame(checks))
    np.save(root / files[2], np.stack(rows), allow_pickle=False)
    inputs = json.loads((dl.DIR / "summary.json").read_bytes())
    dump(
        root / "audit.json",
        dict(
            method=digest(__file__),
            inputs=inputs,
            files={k: digest(root / k) for k in files},
        ),
    )
    print(len(rows), len(stats), round(perf_counter() - tic, 2), flush=True)


if __name__ == "__main__":
    main()
