"""名称与双向检验。静态成分仅供事后解释，任何交易模块都不导入本文件或读其输出。"""

import json
import pickle
from collections import defaultdict
import numpy as np
import pandas as pd
from numba import njit, prange, set_num_threads

from .common import ROOT, SRC, TAPES, OUT, folder, load, dump, save

SOURCES = ("concept", "etf", "commodity")


def sources(codes):
    from config.a21337_labels import ETF_FALLBACK, FUTURES

    def read(file):
        with (ROOT / file).open("rb") as f:
            return pickle.load(f)

    catalog = pd.read_csv(SRC / "concepts.csv")
    assert len(catalog) == 323
    concept = defaultdict(set)
    ths = read("data/theme_map/ths_members_20261116.pkl")
    for item in catalog.itertuples():
        for code in ths[item.code]["members"]:
            concept[code].add(item.name)
    industry = read("research/selection_lab/industry_map.pkl")
    funds = read("data/etf/industry_etf.pkl")
    lookup = {v["code"]: v["name"] for v in funds.values()}
    direct = {k: v["code"] for k, v in funds.items()}
    direct.update(ETF_FALLBACK)
    direct["文教休闲"] = "512980.SH"
    rows = []
    for code in codes:
        fine = industry.get(code, "")
        fund = direct.get(fine, "")
        products = FUTURES.get(fine, "")
        rows.append(
            [
                sorted(concept[code]),
                [fund + " " + lookup.get(fund, "")] if fund else [],
                sorted(set(products.split("/"))) if products else [],
            ]
        )
    return rows


def encode(rows, k):
    terms = sorted({v for r in rows for v in r[k]})
    ids = {v: i for i, v in enumerate(terms)}
    tab = np.full((len(rows), max(len(r[k]) for r in rows)), -1, "i2")
    for j, r in enumerate(rows):
        for u, name in enumerate(r[k]):
            tab[j, u] = ids[name]
    sizes = np.bincount(tab[tab >= 0], minlength=len(terms))
    return tab, terms, sizes


@njit(cache=True, parallel=True)
def name_classes(members, tag, sizes):
    # 每位同伴对一个标签仅投一次。本人不参与投票。并列选较具体的标签，仍同分按名称序。
    n, m, k = members.shape
    winner = np.full((n, m), -1, np.int16)
    votes = np.zeros((n, m), np.int8)
    for t in prange(n):
        counts = np.zeros(len(sizes), np.int16)
        seen = np.empty(k * tag.shape[1], np.int16)
        for j in range(m):
            nr = 0
            total = 0
            for other in members[t, j]:
                if other < 0:
                    break
                total += 1
                for code in tag[other]:
                    if code < 0:
                        break
                    if counts[code] == 0:
                        seen[nr] = code
                        nr += 1
                    counts[code] += 1
            chosen = -1
            best = 0
            for q in range(nr):
                code = seen[q]
                h = counts[code]
                counts[code] = 0
                if h > best or (
                    h == best and (sizes[code], code) < (sizes[chosen], chosen)
                ):
                    chosen = code
                    best = h
            if best >= 2 and best * 2 >= total:
                winner[t, j] = chosen
                votes[t, j] = best
    return winner, votes


@njit(cache=True)
def future(r, i, j):
    x = y = xx = yy = xy = 0.0
    n = 0
    for k in range(len(r)):
        a, b = r[k, i], r[k, j]
        if np.isfinite(a) and np.isfinite(b):
            x += a
            y += b
            xx += a * a
            yy += b * b
            xy += a * b
            n += 1
    if n < 16 or n * xx - x * x < 1.0e-8 or n * yy - y * y < 1.0e-8:
        return np.nan
    return (n * xy - x * y) / np.sqrt((n * xx - x * x) * (n * yy - y * y))


@njit(cache=True)
def check_day(r, eligible, mem, original, named, tag, seed):
    # 控制按同日同一目标股配对。对照在查看未来收益之前按固定随机序抽选，最多 12 名。
    np.random.seed(seed)
    m = len(eligible)
    order = np.random.permutation(m)
    result = np.full((m, 8), np.nan)
    for j in range(m):
        if not eligible[j] or mem[j, 1] < 0:
            continue
        label = named[j]
        own = label >= 0 and label in tag[j]
        sg = st = sb = sa = ss = 0.0
        ng = nt = nb = na = ns = 0
        for u in mem[j]:
            if u < 0:
                break
            v = future(r, j, u)
            if np.isfinite(v):
                sg += v
                ng += 1
                if own and label in tag[u]:
                    sa += v
                    na += 1
        if ng >= 2:
            result[j, 0] = sg / ng
        if label >= 0:
            result[j, 2] = int(own)
        left = right = 0
        for u in order:
            if u == j or not eligible[u]:
                continue
            old = original[j] >= 0 and original[j] == original[u] and left < 12
            other = own and label in tag[u] and u not in mem[j] and right < 12
            if old or other:
                v = future(r, j, u)
                if old:
                    left += 1
                    if np.isfinite(v):
                        st += v
                        nt += 1
                if other:
                    right += 1
                    if np.isfinite(v):
                        sb += v
                        nb += 1
            if (not own or right >= 12) and (original[j] < 0 or left >= 12):
                break
        if nt >= 2:
            result[j, 1] = st / nt
        if na >= 2 and nb >= 2:
            result[j, 3] = sa / na
            result[j, 4] = sb / nb
        # 随机市场对照，不挑未来报价齐全的替代对象。
        tried = 0
        for u in order:
            if u != j and eligible[u] and u not in mem[j]:
                tried += 1
                v = future(r, j, u)
                if np.isfinite(v):
                    ss += v
                    ns += 1
                if tried >= 12:
                    break
        if ns >= 2:
            result[j, 5] = ss / ns
        result[j, 6] = float(ng)
        result[j, 7] = float(nt)
    return result


def validation(tag, labels, tables):
    mem, eligible, resid, days = [
        load(tag, k) for k in ("members", "eligible", "residual", "graph_days")
    ]
    old = pd.read_parquet(
        TAPES / tag / "features.parquet", columns=["intra", "j", "theme"]
    )
    prior = np.full(eligible.shape, -1, "i2")
    prior[old.intra, old.j] = old.theme
    detail = []
    for t in range(5, len(days) - 20, 20):
        for k, source in enumerate(SOURCES):
            x = check_day(
                resid[t + 1 : t + 21].astype(float),
                eligible[t],
                mem[t],
                prior[t],
                labels[t, :, k],
                tables[k],
                20261216 + t,
            )
            pair = np.isfinite(x[:, 0]) & np.isfinite(x[:, 1])
            same = np.isfinite(x[:, 3]) & np.isfinite(x[:, 4])
            a = x[pair]
            b = x[same]
            detail.append(
                dict(
                    day=days[t],
                    source=source,
                    compared=len(a),
                    peer=a[:, 0].mean(),
                    old=a[:, 1].mean(),
                    market=a[:, 5].mean(),
                    grouped=int(np.isfinite(x[:, 0]).sum()),
                    named=int(np.isfinite(x[:, 2]).sum()),
                    hit=np.nanmean(x[:, 2]),
                    matched=len(b),
                    same_label_peer=b[:, 3].mean() if len(b) else np.nan,
                    same_label_out=b[:, 4].mean() if len(b) else np.nan,
                )
            )
    d = pd.DataFrame(detail)
    d.to_csv(folder(tag) / "validation.csv", index=False)
    print(d.groupby("source").mean(numeric_only=True).round(4).to_string(), flush=True)


def build(tag):
    codes = load(tag, "graph_codes")
    rows = sources(codes)
    mem = load(tag, "members")
    names = np.full((*mem.shape[:2], 3), -1, "i2")
    supports = np.zeros(names.shape, "i1")
    keys = {}
    tables = []
    for k, source in enumerate(SOURCES):
        tab, terms, sizes = encode(rows, k)
        keys[source] = terms
        tables.append(tab)
        names[:, :, k], supports[:, :, k] = name_classes(mem, tab, sizes)
    save(tag, labels=names, label_votes=supports)
    dump(folder(tag) / "label_dict.json", keys)
    d = load(tag, "graph_days")
    out = []
    load_valid = load(tag, "valid")[-1]
    for j, code in enumerate(codes):
        if not load_valid[j]:
            continue
        p = mem[-1, j]
        peers = [codes[i] for i in p if i >= 0]
        item = dict(day=d[-1], code=code, peers=" ".join(peers), peer_n=len(peers))
        for k, source in enumerate(SOURCES):
            index = names[-1, j, k]
            item[source] = keys[source][index] if index >= 0 else ""
            item[source + "_votes"] = int(supports[-1, j, k])
            item[source + "_agrees"] = (index in tables[k][j]) if index >= 0 else None
        out.append(item)
    pd.DataFrame(out).to_csv(
        folder(tag) / "last_classes.csv", index=False, encoding="utf-8-sig"
    )
    validation(tag, names, tables)


def annotate():
    orders = pd.read_csv(OUT / "orders.csv", dtype={"signal": str})
    tag = "recent"
    names, support, mem = [load(tag, k) for k in ("labels", "label_votes", "members")]
    keys = json.loads((folder(tag) / "label_dict.json").read_text(encoding="utf8"))
    days = {d: i for i, d in enumerate(load(tag, "graph_days"))}
    codes = load(tag, "graph_codes")
    col = {c: i for i, c in enumerate(codes)}
    pairs = [(days[d], col[c]) for d, c in zip(orders.signal, orders.code)]
    for k, key in enumerate(SOURCES):
        orders[key] = [
            keys[key][names[t, j, k]] if names[t, j, k] >= 0 else "" for t, j in pairs
        ]
        orders[key + "_votes"] = [int(support[t, j, k]) for t, j in pairs]
    orders["new_peers"] = [
        " ".join(codes[r] for r in mem[t, j] if r >= 0) for t, j in pairs
    ]
    orders.to_csv(OUT / "orders_expost_labels.csv", index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    set_num_threads(10)
    for stage in ("recent", "past"):
        build(stage)
    annotate()
