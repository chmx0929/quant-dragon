"""按同一波段、同一概念逐项检验主营、收入领先、同伴和量价门槛的敏感性。"""

import argparse
import json
from itertools import product
from unittest.mock import patch
import numpy as np
import pandas as pd

from . import (
    audit,
    disclosures,
    events,
    fin_universe,
    halt,
    peers,
    receipts,
    replay,
    themes,
)
from .settings import OUT, check, require

ROOT = OUT / "proof_axes"
# largest10 除占比外，要求该条收入在同一张分产品或分行业表内为最大单项。
SHARES = ("s10", "s20", "s30", "s50", "largest10", "s05")
LEADERS = ("top10", "top1", "deep", "none")
PEERS = ("p1", "p2", "p4", "both")
PRICES = ("replace", "strict", "bull", "fast", "slow")
KEYS = ("share", "lead", "peer", "price")
BASE = (SHARES[0], LEADERS[0], PEERS[0], PRICES[0])
CHECK = {
    BASE: "joint_fin",
    ("s05", "top10", "p1", "replace"): "joint_fin_share05",
    ("s20", "top10", "p1", "replace"): "joint_fin_share20",
    ("s10", "none", "p1", "replace"): "joint_fin_main",
    ("s10", "top10", "p2", "replace"): "joint_fin_two",
    ("s10", "top10", "p4", "replace"): "joint_fin_four",
    ("s10", "top10", "both", "replace"): "joint_fin_peer",
    **{("s10", "top10", "p1", key): "joint_fin_" + key for key in PRICES[1:]},
}


def definitions():
    return list(product(SHARES, LEADERS, PEERS, PRICES))


def business_rows(frame):
    # 接口在同一表追加“产品”“行业”两条口径总数。保留“其他业务”等真实分项。
    headings = {
        "产品",
        "行业",
        "合计",
        "总计",
        "分部合计",
        "合计特别调整",
        "分部间抵销",
        "营业收入合计",
        "主营业务合计",
    }
    return frame.loc[~frame.bz_item.isin(headings)]


def largest():
    inventory = pd.read_csv(
        disclosures.CACHE / "inventory.csv", dtype={"period": str}
    ).set_index(["period", "source"])
    periods = pd.read_parquet(
        OUT / "financial_evidence.parquet", columns=["period"]
    ).period.unique()
    tables = []
    for period in sorted(periods):
        data = business_rows(receipts.period_data(period, inventory))
        tables.append(
            data.groupby(["period", "code", "bz_code"]).bz_sales.max().rename("largest")
        )
    return pd.concat(tables)


def related(a):
    """同伴也按信号当时的披露核验，每个组合重新判断，不用默认门槛的缓存计数。"""
    p = a.p
    reg = peers.registry(p, a.base)
    valid = peers.group.prices(p)
    member = np.load(OUT / "members.npy")
    signals = (
        pd.read_parquet(OUT / "financial_edges_base.parquet")
        .query("link")
        .reset_index(drop=True)
    )
    rows = []
    for row in signals.itertuples():
        w = row.wave
        require(
            row.code == p.codes[row.j]
            and member[row.k, row.j]
            and 1 <= row.t - reg.times[w] == row.age <= 120,
            "波段或成员不一致",
        )
        n = 0
        for j in reg.cols[w]:
            if j < 0:
                break
            if (
                j == row.j
                or not member[row.k, j]
                or not valid[row.t, j]
                or reg.invalid[row.t, j] >= reg.times[w]
            ):
                continue
            n += 1
            rows.append((row.Index, row.k, row.period, p.codes[j], row.day))
        require(n == row.other_n and n >= 1, "同群成员未对齐")
    edges = pd.DataFrame(rows, columns=["rid", "k", "period", "code", "day"])
    require(not edges.duplicated(["rid", "code"]).any(), "重复同伴")
    peers_data = receipts.ranked(
        pd.read_parquet(OUT / "financial_evidence.parquet"), edges
    )
    tops = largest()
    for frame in (signals, peers_data):
        equal = frame.join(
            tops, on=["period", "code", "bz_code"], validate="many_to_one"
        ).largest
        require(
            (equal >= frame.bz_sales).all() and (frame.announced < frame.day).all(),
            "金额或时间不符",
        )
        frame["largest"] = equal.eq(frame.bz_sales)
    return signals, peers_data


def condition(frame, share, lead):
    require(share in SHARES and lead in LEADERS, "未知业务门槛")
    if share == "largest10":
        main = frame.largest & frame.ratio.ge(0.10)
    else:
        main = frame.ratio.ge(int(share[1:]) / 100)
    n = frame.comparables
    if lead == "top10":
        cut = np.where(n >= 5, np.minimum(3, (n + 9) // 10), 0)
    if lead == "top1":
        cut = np.where(n >= 10, 1, 0)
    if lead == "deep":
        cut = np.where(n >= 20, np.minimum(2, (n + 19) // 20), 0)
    if lead == "none":
        cut = np.zeros(len(n), np.int32)
    return main, frame.sales_rank.le(cut), cut


def apply_business(signals, others, share, lead):
    x = signals.copy()
    main, leader, cut = condition(x, share, lead)
    x["direct"], x["leader"], x["sales_cut"] = main, leader, cut
    x["leading"] = leader
    x["qualified"] = x["match"] = main | leader
    x["main_kw"] = np.where(main, x.hit, "")
    x["intro_kw"] = np.where(leader, x.hit, "")
    pm, pl, _ = condition(others, share, lead)
    accepted = others[pm | pl].groupby("rid").code
    x["confirmed_peer_count"] = accepted.size().reindex(x.index, fill_value=0)
    x["confirmed_peer"] = accepted.first().reindex(x.index, fill_value="")
    require((x.confirmed_peer_count <= x.other_n).all(), "同伴核验数量异常")
    if share == "s10" and lead == "top10":
        require(
            main.equals(signals.is_main)
            and leader.equals(signals.is_front)
            and np.array_equal(cut, signals.sales_cut)
            and np.array_equal(x.confirmed_peer_count, signals.confirmed_peer_count),
            "基线主营或同伴证据不一致",
        )
    return x[x.qualified].copy()


def select(x, peer, price):
    if peer == "both":
        frame = x[x.confirmed_peer_count > 0].copy()
        frame["other"] = frame.confirmed_peer
    else:
        frame = x[x.other_n >= int(peer[1:])]
    chosen = themes.pick(frame, price)
    metadata = frame.set_index(["rid", "k"])[fin_universe.METADATA + ["largest"]]
    selected = (
        chosen.reset_index()
        .join(metadata, on=["rid", "k"], validate="one_to_one")
        .set_index("rid")
    )
    require(
        selected.link.all()
        and selected.qualified.all()
        and (selected.other_n >= 1).all()
        and (selected.direct | selected.leading).all(),
        "业务、概念和同群必须共存",
    )
    return selected


def folder(spec):
    return ROOT / "_".join(spec)


def tape(a, q):
    with patch.object(events, "universe", return_value=q):
        return events.tape(a, "joint_fin", stock=False)


def evaluate(a, q, spec):
    if spec in CHECK:
        old = pd.read_parquet(OUT / f"chosen_base_{CHECK[spec]}.parquet")
        # 既有诊断只变更候选门槛，同伴附注保留 10% 和默认龙头口径。
        # 本轮重算同伴资格。只在采用相同定义时比较这两列。
        if spec[:2] == BASE[:2]:
            require(
                np.array_equal(old.confirmed_peer_count, q.confirmed_peer_count),
                "同伴资格不一致",
            )
        if spec[1] == BASE[1]:
            require(old.leading.equals(q.leading), "龙头判别不一致")
        else:
            require(not q.leading.any() and q.direct.all(), "主营单独检验含龙头")
        require(
            old.index.equals(q.index)
            and all(
                np.array_equal(q[k], old[k])
                for k in (
                    "k",
                    "strength",
                    "gain",
                    "rising",
                    "wave",
                    "other_n",
                    "direct",
                )
            ),
            "既有业务口径无法对齐 " + str(spec),
        )
    x = tape(a, q)
    h, o = audit.trace(x)
    if spec in CHECK:
        reference = (
            pd.read_csv(OUT / "financial_fixed.csv").set_index("mode").loc[CHECK[spec]]
        )
        z = audit.summary(h, o)
        require(
            all(
                np.isclose(z[c], reference[c], atol=1.0e-10, rtol=0)
                for c in ("equity", "dd", "n", "w")
            ),
            "固定账户复现失败",
        )
    seg = audit.slices(h, o)
    n_front = (
        (o.evidence == "概念内分项收入龙头") & o.exit.notna()
        if len(o)
        else pd.Series(dtype=bool)
    )
    return dict(
        **dict(zip(KEYS, spec, strict=True)),
        slug="_".join(spec),
        signals=len(q),
        eligible=len(x.df),
        leaders=int(n_front.sum()),
        **audit.summary(h, o),
        **halt.stopped(h, o),
        train=seg.at["train", "equity"],
        later=seg.at["later", "equity"] - 1,
        r26=seg.at["2026", "equity"] - 1,
    )


def prepare():
    ROOT.mkdir(parents=True, exist_ok=True)
    a = events.assets()
    events.with_book(a, "base")
    signals, others = related(a)
    signals.to_parquet(ROOT / "signals.parquet", index=False)
    others.to_parquet(ROOT / "peers.parquet", index=False)
    print("financial", len(signals), len(others), flush=True)
    results = []
    for sh, ld in product(SHARES, LEADERS):
        x = apply_business(signals, others, sh, ld)
        for peer, price in product(PEERS, PRICES):
            spec = (sh, ld, peer, price)
            q = select(x, peer, price)
            row = evaluate(a, q, spec)
            path = folder(spec)
            path.mkdir(exist_ok=True)
            q.to_parquet(path / "chosen.parquet")
            results.append(row)
        print(sh, ld, len(results), flush=True)
    d = pd.DataFrame(results)
    require(len(d) == len(definitions()) and d.slug.is_unique, "业务轴遗漏")
    replay.persist(ROOT, "fixed", d)
    print(
        d.groupby("share").equity.agg(["min", "median", "max"]).to_string(), flush=True
    )


def query(spec, bi, si):
    from . import design

    path = folder(spec)
    a = events.assets()
    events.with_book(a, "base")
    x = tape(a, pd.read_parquet(path / "chosen.parquet"))
    b, s = design.grid("strategy")
    require(0 <= bi < len(b) and 0 <= si < len(s), "坐标越界")
    h, o = audit.trace(x, b[bi], s[si])
    dest = path / f"lookup_{bi}_{si}"
    result = dict(**audit.summary(h, o), **halt.stopped(h, o))
    replay.persist(dest, "account", pd.DataFrame([result]))
    replay.persist(dest, "periods", audit.slices(h, o).reset_index())
    replay.persist(dest, "nav", h)
    replay.persist(dest, "orders", o)
    print(dest, json.dumps(result, ensure_ascii=False, default=float), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--read", nargs=4, metavar=tuple(KEYS))
    parser.add_argument("--buy", type=int, default=96532)
    parser.add_argument("--sell", type=int, default=975)
    args = parser.parse_args()
    check()
    if args.read:
        require(tuple(args.read) in definitions(), "未知业务口径")
        query(tuple(args.read), args.buy, args.sell)
    else:
        prepare()


if __name__ == "__main__":
    main()
