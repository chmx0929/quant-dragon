"""财报主检验。身份、同群、量价、业务始终使用同一概念。"""


import numpy as np
import pandas as pd

from . import peers, receipts, themes
from .settings import OUT, check, csv, require

MODES = {
    "joint_fin": "replace",
    "joint_fin_main": "replace",
    "joint_fin_two": "replace",
    "joint_fin_four": "replace",
    "joint_fin_both": "replace",
    "joint_fin_peer": "replace",
    "joint_fin_role": "replace",
    "joint_fin_strict": "strict",
    "joint_fin_bull": "bull",
    "joint_fin_fast": "fast",
    "joint_fin_slow": "slow",
    "joint_fin_250": "full250",
    "joint_fin_vol": "official_vol",
    "joint_fin_seen": "replace",
    "joint_fin_share05": "replace",
    "joint_fin_share20": "replace",
}
CROSS = (
    "joint_fin",
    "joint_fin_strict",
    "joint_fin_bull",
    "joint_fin_fast",
    "joint_fin_slow",
)
METADATA = [
    "direct",
    "leading",
    "cap_rank",
    "max_rank",
    "other_n",
    "other",
    "wave",
    "age",
    "role",
    "link",
    "qualified",
    "bz_item",
    "bz_code",
    "company_sales",
    "bz_sales",
    "period",
    "ratio",
    "announced",
    "actual_date",
    "sales_rank",
    "comparables",
    "sales_cut",
    "hit",
    "also_profile",
    "confirmed_peer_count",
    "confirmed_peer",
]


def both_sides(p, reg, rows, quoted, evidence):
    # 核对同伴也有收入证据的子样本。不能对不在个股信号宽表中的同伴做负面推断。
    witnesses = []
    for r in rows[rows.link].itertuples():
        for j in reg.cols[r.wave]:
            if j < 0:
                break
            if (
                j == r.j
                or not quoted[r.t, j]
                or reg.invalid[r.t, j] >= reg.times[r.wave]
            ):
                continue
            witnesses.append((r.rid, r.k, r.day, r.period, p.codes[j]))
    z = pd.DataFrame(witnesses, columns=["rid", "k", "day", "period", "code"])
    ok = receipts.ranked(evidence, z)
    ok = ok[ok.is_main | ok.is_front]
    return ok.groupby(["rid", "k"]).agg(
        confirmed_peer_count=("code", "nunique"), confirmed_peer=("code", "first")
    )


def candidates(p, reg, book, ranked, quoted, evidence):
    edges = pd.read_parquet(OUT / f"joint_edges_{book}.parquet")
    edges["also_profile"] = edges.qualified
    # 和所有财报曾有正分项的边连接，不能先按旧主营、规模龙头、原行业或已选概念删掉。
    base = edges.merge(
        ranked.drop(columns="concept"),
        on=["rid", "k", "code"],
        how="inner",
        validate="one_to_one",
    )
    others = both_sides(p, reg, base, quoted, evidence)
    base = base.join(others, on=["rid", "k"])
    base["confirmed_peer_count"] = base.confirmed_peer_count.fillna(0).astype(int)
    base["confirmed_peer"] = base.confirmed_peer.fillna("")
    require((base.confirmed_peer_count <= base.other_n).all(), "业务同伴超出价格同群")
    return base


def choose(q, mode):
    share = {"joint_fin_share05": 0.05, "joint_fin_share20": 0.20}.get(mode, 0.10)
    x = q[q.link].copy()
    x["direct"] = x.ratio >= share
    x["leader"] = x.is_front
    x["leading"] = x.is_front
    x["qualified"] = x.direct | x.leading
    x["match"] = x.qualified & x.link
    # 通用买卖回放沿用两条证据字段。财报模式两者存放财报命中词，单独保留原科目全文。
    x["main_kw"] = np.where(x.direct, x.hit, "")
    x["intro_kw"] = np.where(x.leading, x.hit, "")
    if mode == "joint_fin_main":
        x = x[x.direct]
    if mode == "joint_fin_both":
        x = x[x.also_profile]
    if mode == "joint_fin_two":
        x = x[x.other_n >= 2]
    if mode == "joint_fin_four":
        x = x[x.other_n >= 4]
    if mode == "joint_fin_peer":
        x = x[x.confirmed_peer_count >= 1].copy()
        x["other"] = x.confirmed_peer
    if mode == "joint_fin_role":
        x = x[x.role > 0]
    if mode == "joint_fin_seen":
        x = x[x.observed]
    chosen = themes.pick(x, MODES[mode])
    info = x.set_index(["rid", "k"])[METADATA]
    chosen = (
        chosen.reset_index()
        .join(info, on=["rid", "k"], validate="one_to_one")
        .set_index("rid")
    )
    require(
        chosen.qualified.all() and chosen.link.all() and (chosen.other_n >= 1).all(),
        "财报同群校验失败",
    )
    return chosen


def prepare():
    check()
    p, base = peers.load_panel()
    evidence = pd.read_parquet(OUT / "financial_evidence.parquet")
    ranked = pd.read_parquet(OUT / "financial_ranks.parquet")
    raw = pd.read_parquet(OUT / "universe.parquet")
    quoted = peers.group.prices(p)
    coverage = []
    for book in ("base", "quick", "long"):
        reg = peers.registry(p, peers.waves_for(p, base, book))
        r = candidates(p, reg, book, ranked, quoted, evidence)
        r.to_parquet(OUT / f"financial_edges_{book}.parquet", index=False)
        for mode in MODES:
            q = choose(r, mode)
            require(
                (q.announced.to_numpy() < raw.loc[q.index, "day"].to_numpy()).all(),
                "引用未公布财报",
            )
            q.to_parquet(OUT / f"chosen_{book}_{mode}.parquet")
            coverage.append(
                dict(
                    book=book,
                    mode=mode,
                    signals=len(q),
                    sample_stocks=raw.loc[q.index, "code"].nunique(),
                    concepts=q.k.nunique(),
                    main=int(q.direct.sum()),
                    leader_only=int((~q.direct).sum()),
                )
            )
    csv("financial_universe.csv", pd.DataFrame(coverage))
    print(
        pd.DataFrame(coverage).query("book=='base'").to_string(index=False), flush=True
    )


if __name__ == "__main__":
    prepare()
