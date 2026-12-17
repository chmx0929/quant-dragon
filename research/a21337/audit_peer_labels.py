"""只读复核 20261216 分类快照及已存的同群研究事件。无需运行选股或账户。"""

import json
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "data/live/a21337"
HISTORY = LIVE / "group_backtest"
TAPE = ROOT / (
    "artifacts/p01_business_replacement_20261215/discovery/reviewed/"
    "gross/strict/guarded/relearn/tapes/recent"
)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def pair_rates(stocks, field):
    """各无序行业对内，用异组股票对作对照，按同组的有效股票对数加权。"""
    labels = {}
    rows = []
    for item in stocks.values():
        names = item[field]
        if not names or not item["industry"]:
            continue
        # 位集合只用于判断两只股票是否有至少一个相同的原始标签。
        bits = 0
        for name in names if isinstance(names, list) else [names]:
            bits |= 1 << labels.setdefault(name, len(labels))
        rows.append((item["industry"], item["group"], bits))
    strata = defaultdict(lambda: [0, 0, 0, 0])
    for (a, g, x), (b, h, y) in combinations(sorted(rows), 2):
        counts = strata[a, b]
        offset = 0 if g == h else 2
        counts[offset] += 1
        counts[offset + 1] += bool(x & y)
    total = sum(q[0] for q in strata.values())
    common = [q for q in strata.values() if q[0] and q[2]]
    n = sum(q[0] for q in common)
    hits = sum(q[1] for q in common)
    expected = sum(p * k / m for p, _, m, k in common)
    return dict(
        matched_pairs=n,
        unmatched_pairs=total - n,
        shared=hits,
        peer_rate=hits / n if n else None,
        control_rate=expected / n if n else None,
    )


def snapshot():
    data = read_json(LIVE / "classification_20261216.json")
    stocks, groups = data["stocks"], data["groups"]
    sizes = Counter(s["group"] for s in stocks.values())
    if dict(sizes) != {g["group"]: g["size"] for g in groups}:
        raise ValueError("股票和分组人数不一致")
    large = [g for g in groups if g["size"] >= 3]
    return dict(
        stocks=len(stocks),
        groups=len(groups),
        singletons=sum(n == 1 for n in sizes.values()),
        no_wave=sum(g["wave"] is None for g in groups),
        large_stocks=sum(g["size"] for g in large),
        large_aligned=sum(g["aligned_members"] for g in large),
        labels={
            k: pair_rates(stocks, k) for k in ("own_concepts", "own_etf", "own_futures")
        },
    )


def events():
    """只对照已保存的拟选行、收盘风险标记与分支。映射成功不代表成交。"""
    chosen = pd.DataFrame(read_json(HISTORY / "selection_2022_2026.json")["events"])
    saved = read_json(HISTORY / "account_2022_2026.json")
    cols = "t j intra wave regular2 verified clear agreed".split()
    base = pd.read_parquet(TAPE / "features.parquet", columns=cols)
    x = chosen.merge(
        base, on=["t", "j"], how="left", validate="1:1", suffixes=("", "_base")
    )
    market = pd.read_csv(TAPE / "market.csv", dtype={"day": str}).set_index("day")
    x["repair"] = market.loc[x.date, "advance"].to_numpy() >= 0.5
    if not (x.side == x.repair.map({True: 54, False: 75})).all():
        raise ValueError("候选侧与市场路由不一致")
    mapped = x.intra.notna() & (x.verified.eq(1) | x.clear.eq(1))
    found = x[mapped]
    if (
        len(found) != saved["group_selection_mapped_days"]
        or len(x) != saved["group_selection_events"]
        or not found.wave.eq(found.wave_base).all()
        or market.index[found.intra.astype(int)].tolist() != found.date.tolist()
    ):
        raise ValueError("已存账户、日期或波段对照不一致")
    return {
        "repair" if repair else "launch": dict(
            selected=len(rows),
            missing=int(rows.intra.isna().sum()),
            mapped=int(mapped.loc[rows.index].sum()),
            mapped_close_risk_fail=int(
                (mapped.loc[rows.index] & rows.regular2.eq(0)).sum()
            ),
            mapped_agreed_zero=int((mapped.loc[rows.index] & rows.agreed.eq(0)).sum()),
        )
        for repair, rows in x.groupby("repair")
    }


if __name__ == "__main__":
    print(json.dumps(dict(snapshot=snapshot(), events=events()), indent=2))
