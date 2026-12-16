"""清洗原目录，按日建立股票与概念的配对。分类证据有快照偏差，禁止接入生产。"""

import json
import pickle
from collections import defaultdict

import numpy as np
import pandas as pd

from research.p01.business_filter import Data

from .settings import END, OUT, ROOT, START, check, csv, require, save

TICKETS = (
    ROOT / "distillation/analysis/business_elastic_250/business_position_tickets.json"
)
TAX = ROOT / "data/plugin/quantbox_taxonomy.json"
# 先冻结名称处置；不使用个股收益。保留有具体产品、服务、产业链或工程需求的主题。
EXCLUDE = {
    "自由贸易港": "区域或关税政策",
    "新疆振兴": "区域",
    "西部大开发": "区域",
    "中俄贸易概念": "地域贸易",
    "特色小镇": "区域开发政策",
    "俄乌冲突概念": "地缘事件",
    "中国AI 50": "样本指数",
    "人民币贬值受益": "汇率暴露",
    "独角兽概念": "估值或持股属性",
    "中船系": "集团归属",
    "兵装重组概念": "重组事件",
    "成飞概念": "集团重组及关联",
    "供销社": "组织归属",
    "三胎概念": "人口政策",
    "统一大市场": "综合政策",
    "土地流转": "土地权益与政策",
    "军民融合": "跨行业政策",
    "风沙治理": "环境治理行业的别名，无独立概念指数与成分",
}
MODES = (
    "replace",
    "strict",
    "bull",
    "fast",
    "slow",
    "no_biz",
    "no_wave",
    "text",
    "snapshot",
    "full250",
    "official_vol",
    "active",
    "main",
    "no_flow",
    "no_low",
    "top2",
    "observed",
)


def source():
    data = Data()
    tax = json.loads(TAX.read_bytes())
    require(tax["date"] == "20261202", "概念快照发生变化")
    raw = {v["name"]: v for v in data.tax.values() if v["type"] == "concept"}
    origin = json.loads(TICKETS.read_bytes())
    valid = {r["name"] for r in origin if r["status"] == "ok"}
    require(len(raw) == len(origin) == 388 and len(valid) == 346, "原概念目录改变")
    require(
        set(raw) == {r["name"] for r in origin} and EXCLUDE.keys() <= valid,
        "清洗表与目录不符",
    )
    log, alias, keep = [], defaultdict(list), []
    for name, info in sorted(raw.items()):
        why = ""
        action = "保留"
        if name not in valid:
            action, why = "原排除", "原业务表标记 style"
        elif name in EXCLUDE:
            action, why = "追加排除", EXCLUDE[name]
        elif info.get("aliasOf"):
            original = info["aliasOf"]
            require(
                original in valid - EXCLUDE.keys()
                and data.CM[name] == data.CM[original],
                name,
            )
            alias[original].append(name)
            action, why = "别名合并", original
        else:
            keep.append((info["code"], name))
        log.append(
            dict(
                name=name,
                code=info["code"],
                action=action,
                why=why,
                members=len(data.CM[name]),
            )
        )
    keep.sort()
    require(
        len(keep) == len(set(k for k, _ in keep)) == 323
        and all(k.endswith(".TI") for k, _ in keep),
        "去重后数量变化",
    )
    return data, keep, alias, pd.DataFrame(log)


def load_market(p, keep):
    ths = ROOT / "data/ths"

    def read(name):
        with (ths / (name + ".pkl")).open("rb") as f:
            return pickle.load(f)

    meta = {r["ts_code"]: r for r in read("ths_index")}
    full, daily = read("ths_daily_full"), read("idx_daily")
    n = p.pos[END] + 1
    close = np.full((n, len(keep)), np.nan)
    vol = np.full_like(close, np.nan)
    for k, (code, name) in enumerate(keep):
        item = meta[code]
        require(
            item["type"] == "N" and item["name"] == name and code in daily,
            f"无独立概念 {name}",
        )
        hist = full.get(code, {})
        old = dict(zip(hist.get("dates", ()), hist.get("close", ()), strict=True))
        for t, day in enumerate(p.days[:n]):
            if day < item["list_date"]:
                continue
            row = daily[code].get(day, {})
            if day in old and "close" in row:
                require(abs(row["close"] - old[day]) < 0.001, "两份指数不一致 " + name)
            close[t, k] = row.get("close", old.get(day, np.nan))
            vol[t, k] = row.get("vol", np.nan)
    require((np.nanmin(close, axis=0) > 0).all(), "缺少概念指数")
    return close, vol


def rolling(values, window, op="mean", lag=1):
    x = pd.DataFrame(values).rolling(window)
    return getattr(x, op)().shift(lag).to_numpy()


def trends(c, amt, vol):
    r = np.full_like(c, np.nan)
    r[1:] = c[1:] / c[:-1] - 1

    def strength(n):
        out = np.full_like(c, np.nan)
        out[n + 1 :] = c[n:-1] / c[: -n - 1] - 1
        return out

    def flow(a):
        diff = np.where(np.isfinite(r) & np.isfinite(a), np.sign(r) * a, np.nan)
        return rolling(diff, 20, "sum") >= 0

    means = {i: rolling(c, i) for i in (5, 7, 10, 20, 28, 30, 40, 56, 60, 80)}

    def bull(a, b, e):
        return (means[a] > means[b]) & (means[b] > means[e])

    def nonbear(a, b, e):
        return np.isfinite(means[e]) & ~((means[a] < means[b]) & (means[b] < means[e]))

    low = np.full(c.shape, -1, np.int32)
    for t in range(250, len(c)):
        block = c[t - 250 : t + 1]
        low[t] = (
            t - 250 + np.argmin(np.where(np.isfinite(block), block, np.inf), axis=0)
        )
    return dict(
        bull=bull(7, 28, 56),
        fast_bull=bull(5, 20, 40),
        slow_bull=bull(10, 40, 80),
        regular=(c > means[7]) & nonbear(10, 30, 60),
        fast_reg=(c > means[5]) & nonbear(5, 20, 40),
        slow_reg=(c > means[10]) & nonbear(10, 40, 80),
        flow=flow(amt),
        official_vol=flow(vol),
        full250=np.isfinite(rolling(c, 251, lag=0)),
        low=low,
        strength=strength(5),
        strength3=strength(3),
        strength10=strength(10),
    )


def observed_edges(p, keep):
    # 线上凭证只抽选了少量概念。核验其全表哈希后可复核全表同一时点的成员。
    from pathlib import Path

    from engine.v7_members import signal_day
    from research.p01.verify_online import digest

    result = {}
    for path in sorted((ROOT / "data/member_snapshots/v7_verified").glob("*.json")):
        doc = json.loads(path.read_bytes())
        effective = signal_day(doc["observed_at"], "20:00:00")
        if effective > END:
            continue
        raw = Path(doc["source"])
        require(
            raw.resolve().is_relative_to((ROOT / "data").resolve())
            and digest(raw) == doc["source_sha256"],
            "成员凭证已变化",
        )
        if raw.suffix == ".pkl":
            rows = {k: v["members"] for k, v in pickle.loads(raw.read_bytes()).items()}
        else:
            rows = json.loads(raw.read_bytes())["boards"]
        for k, (code, name) in enumerate(keep):
            if rows.get(code):
                codes = {m["code"] if isinstance(m, dict) else m for m in rows[code]}
                result.setdefault(k, []).append((effective, codes))
    return result


def build(p, waves, df, mv):
    data, keep, aliases, log = source()
    csv("concept_audit.csv", log)
    c, v = load_market(p, keep)
    edges = observed_edges(p, keep)
    np.save(OUT / "concept_close.npy", c)
    amount = np.full_like(c, np.nan)
    real = np.zeros_like(c, dtype=np.int32)
    first = np.full(len(p.codes), len(p.days), np.int32)
    for w in waves:
        first[list(w.members)] = np.minimum(first[list(w.members)], w.confirmed)
    info = []
    frames = []
    bycode = defaultdict(list)
    for i, code in enumerate(df.code):
        bycode[code].append(i)
    for k, (ticker, name) in enumerate(keep):
        members = sorted(data.CM[name])
        names = [name, *aliases[name]]
        keys = list(dict.fromkeys(x for nm in names for x in data.keywords(nm)))
        _, core = data.core_industries(name)
        core.discard("?")
        core.discard(None)
        core.discard("")
        original = set().union(*(data.classify(nm)["biz"].keys() for nm in names))
        cols = [p.all_col[x] for x in members if x in p.all_col]
        a = p.all_amount[: len(c), cols]
        require(len(cols) >= 5, "概念成员不足 " + name)
        real[:, k] = np.isfinite(a).sum(axis=1)
        amount[:, k] = np.where(real[:, k] >= 5, np.nansum(a, axis=1), np.nan)
        indices = [i for code in members for i in bycode.get(code, [])]
        r = df.loc[indices, ["t", "j", "code"]].copy()
        t = r.t.to_numpy()
        j = r.j.to_numpy()
        n = max(3, min(10, int(np.ceil(len(members) * 0.1))))
        # 每个信号日重新计算总市值前列，边界同值按股票代码排序。
        unique, inv = np.unique(t, return_inverse=True)
        sizes = mv[np.ix_(unique, cols)]
        order = np.argsort(-sizes, axis=1, kind="stable")[:, :n]
        leaders = np.zeros(sizes.shape, dtype=bool)
        np.put_along_axis(leaders, order, True, axis=1)
        leaders &= np.isfinite(sizes) & (sizes > 0)
        colmap = {p.all_codes[x]: y for y, x in enumerate(cols)}
        lead = leaders[inv, [colmap[x] for x in r.code]]

        def mention(code, field):
            text = (data.comp.get(code, {}).get(field) or "").lower()
            return next((x for x in keys if x.lower() in text), "")

        mains = {x: mention(x, "main_business") for x in members}
        intros = {x: mention(x, "introduction") for x in members}
        inds = {x for x in members if data.basic.get(x, {}).get("industry") in core}
        observed = np.zeros(len(t), bool)
        for dt, codes in edges.get(k, []):
            ix = t >= np.searchsorted(p.days, dt)
            observed[ix] = r.code.isin(codes).to_numpy()[ix]
        r["rid"] = r.index
        r["k"] = k
        r["main_kw"] = r.code.map(mains)
        r["intro_kw"] = r.code.map(intros)
        r["core"] = r.code.isin(inds)
        r["leader"] = lead
        r["prior"] = first[j] < t
        r["observed"] = observed
        r["snapshot"] = r.code.isin(original)
        frames.append(r)
        available = np.flatnonzero(np.isfinite(c[:, k]))
        info.append(
            dict(
                k=k,
                code=ticker,
                name=name,
                aliases="、".join(aliases[name]),
                members=len(members),
                in_market=len(cols),
                core="、".join(sorted(core)),
                keywords="、".join(keys),
                main_hits=sum(bool(x) for x in mains.values()),
                core_hits=len(inds),
                first=p.days[available[0]],
                last=p.days[available[-1]],
                days=len(available),
                seen_from=edges[k][0][0] if k in edges else "",
            )
        )
    pairs = pd.concat(frames, ignore_index=True)
    t, k, j = (pairs[x].to_numpy() for x in ("t", "k", "j"))
    for name, arr in trends(c, amount, v).items():
        pairs[name] = arr[t, k]
    ref = p.adj[pairs.low.to_numpy(), j]
    pairs["gain"] = p.adj[t, j] / ref - 1
    pairs["liquid"] = real[t, k] >= 5
    pairs["market"] = df.bull.to_numpy()[pairs.rid.to_numpy()]
    pairs["text"] = (pairs.main_kw != "") | ((pairs.intro_kw != "") & pairs.leader)
    pairs["business"] = pairs.text | pairs.core
    pairs["match"] = pairs.business & pairs.prior
    require(
        not pairs.duplicated(["rid", "k"]).any() and (pairs.low <= pairs.t).all(),
        "配对穿越",
    )
    pairs.to_parquet(OUT / "edges.parquet", index=False)
    csv("concepts.csv", pd.DataFrame(info))
    save(
        "coverage.json",
        dict(
            counts=log.action.value_counts().to_dict(),
            kept=len(keep),
            stocks=len(set.union(*(data.CM[n] for _, n in keep))),
            days=len(c) - p.pos[START],
            pair_count=len(pairs),
            business_count=int(pairs.match.sum()),
            observed_from=min(d for seq in edges.values() for d, _ in seq)
            if edges
            else None,
            observed_themes=len(edges),
        ),
    )
    return pairs


def pick(pairs, mode):
    """一个合格概念同时负责量价、相关性、低点和排序。禁止跨概念拼条件。"""
    require(mode in MODES, mode)
    x = pairs
    biz = x.match
    if mode == "no_biz":
        biz = x.prior
    if mode == "no_wave":
        biz = x.business
    if mode == "text":
        biz = x.text & x.prior
    if mode == "main":
        biz = (x.main_kw != "") & x.prior
    if mode == "snapshot":
        biz = x.snapshot
    if mode == "observed":
        biz = x.match & x.observed
    bull = x.bull
    regular = x.regular
    strength = x.strength
    if mode == "fast":
        bull, regular, strength = x.fast_bull, x.fast_reg, x.strength3
    if mode == "slow":
        bull, regular, strength = x.slow_bull, x.slow_reg, x.strength10
    flow = x.official_vol if mode == "official_vol" else x.flow
    allowed = biz & x.liquid & (bull | ~x.market) & regular
    if mode != "no_flow":
        allowed &= flow
    if mode == "strict":
        allowed &= bull
    if mode == "bull":
        allowed = biz & x.liquid & bull & np.isfinite(strength)
    if mode == "full250":
        allowed &= x.full250
    if mode != "no_low":
        allowed &= x.gain >= 0
    selected = x.loc[
        allowed,
        ["rid", "k", "gain", "main_kw", "intro_kw", "leader", "core", "observed"],
    ].copy()
    selected["strength"] = strength[allowed]
    selected["rising"] = bull[allowed].astype(int)
    selected["rising"] = selected.groupby("rid").rising.transform("sum")
    if mode == "top2":
        selected = selected[selected.groupby("rid").k.transform("size") >= 2]
    if mode == "no_low":
        selected["gain"] = 0.0
    selected = selected.sort_values(
        ["rid", "strength", "k"], ascending=[True, False, True]
    )
    return selected.drop_duplicates("rid").set_index("rid")


def main():
    check()
    with (OUT / "panel.pkl").open("rb") as f:
        p, waves = pickle.load(f)
    df = pd.read_parquet(OUT / "universe.parquet")
    pairs = build(p, waves, df, np.load(OUT / "daily_cap.npy", mmap_mode="r"))
    for mode in MODES:
        if mode == "active":
            continue
        s = pick(pairs, mode)
        s.to_parquet(OUT / f"chosen_{mode}.parquet")
        print(mode, len(s), flush=True)


if __name__ == "__main__":
    main()
