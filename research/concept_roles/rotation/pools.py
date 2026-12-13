"""逐收盘建库。联动只用行情起点及更早的数据，确认前不回填角色或成员。

peer 从个股真实联动重建候选群，theme 用已发布的主题行情作参照。
不读当期静态成分、当前存续股票表、事后极值或未来成员信息。
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import pickle

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from research.theme_intraday.library_filter import exclusion_reason
from research.theme_intraday.role_rules import RULESET, assign, names

from .common import (
    DATA,
    END,
    OUT,
    POOLS,
    PRICE_HASH,
    SCREEN,
    TRAIN,
    digest,
    panel,
    read,
    save,
)

# 回看长度、同涨群最低涨幅、最低超额（对前收可知成分等权主板）
BURSTS = ((4, 0.045, 0.022), (10, 0.075, 0.038), (20, 0.11, 0.055))
WINDOW, MIN_CORR, MAX_SIZE = 60, 0.30, 30
FIRST = 140
FILES = ("ths_index", "ths_daily_full", "idx_daily")


def read_themes(p, save_audit=False):
    paths = {key: DATA / "ths" / f"{key}.pkl" for key in FILES}
    inputs = {k: digest(path) for k, path in paths.items()}

    def load(k):
        with paths[k].open("rb") as stream:
            return pickle.load(stream)

    rows, main, aux = map(load, FILES)
    types = {r["ts_code"]: r["type"] for r in rows}
    labels, values, audit, coincident = [], [], [], 0
    for row in sorted(rows, key=lambda r: r["ts_code"]):
        k, name = str(row["ts_code"]), row["name"]
        since = str(row.get("list_date") or "")
        why = exclusion_reason(name, k, types)
        if not why and not (since and since.isdigit() and len(since) == 8):
            why = "缺少发布日期"
        audit.append(
            dict(
                code=k,
                theme=name,
                type=types[k],
                first=since,
                exclusion=why,
                allowed=not bool(why),
            )
        )
        if why or since > p.days[-1]:
            continue
        # 不用今日成分数量过滤。一条指数只按当日确有报价的行参与。
        series = np.full(len(p.days), np.nan)
        daily = main.get(k, {})
        if daily and daily["name"] != name:
            raise ValueError(f"同一代码的名称有冲突 {k}")
        for d, price in zip(
            daily.get("dates", ()), daily.get("close", ()), strict=True
        ):
            if d in p.pos and d >= since and price and price > 0:
                series[p.pos[d]] = price
        for d, bar in aux.get(k, {}).items():
            if d in p.pos and d >= since and bar["close"] and bar["close"] > 0:
                i = p.pos[d]
                if np.isfinite(series[i]):
                    if abs(bar["close"] - series[i]) > 1e-7:
                        raise ValueError(f"主题日线冲突 {k} {d}")
                    coincident += 1
                series[i] = bar["close"]
        labels.append((k, name, since))
        values.append(series)
    if save_audit:
        pd.DataFrame(audit).to_csv(
            OUT / "theme_filter.csv", index=False, encoding="utf-8-sig"
        )
    if not labels or len(set(k for k, _, _ in labels)) != len(labels):
        raise ValueError("缺少可用主题或存在重复代码")
    return (
        np.asarray(values).T.copy(),
        labels,
        dict(
            inputs=inputs,
            agree=coincident,
            categories=dict(Counter(r["exclusion"] or "通过" for r in audit)),
            catalog=len(audit),
        ),
    )


def residuals(returns, market):
    return np.where(np.isfinite(returns), returns - market[:, None], np.nan)


def normalized(x, end, length):
    """列方向归一化。必须完整覆盖行情起点当日及此前 length-1 个收益。"""
    z = x[end - length + 1 : end + 1]
    if len(z) != length:
        raise ValueError("联动预热不足")
    z = z - z.mean(axis=0)
    norm = np.sqrt((z * z).sum(axis=0))
    return np.divide(z, norm, out=np.zeros_like(z), where=norm > 1e-10).T.copy()


def neighbors(corr, width, threshold, skip=-1):
    """不使用 argpartition 的任意并列顺序。输入证券列固定按股票代码递增。"""
    cols = np.flatnonzero(corr >= threshold)
    cols = cols[cols != skip]
    if len(cols) < 6:
        return np.empty(0, dtype=int)
    return cols[np.argsort(-corr[cols], kind="stable")[:width]]


def burst_stats(p, cols, low, high, move):
    """全部数值截至 high。使用起点前的成交额给中军排序，波段中失去资格的股票不记角色。"""
    curve = p.mark[low : high + 1, cols]
    gains = curve[1:] / curve[0] - 1
    gain, end = gains.max(axis=0), gains[-1]
    surge = (curve[1:] / curve[:-1] - 1).max(axis=0)
    hit = gains >= max(0.03, move / 2) - 1e-12
    first = np.where(hit.any(axis=0), hit.argmax(axis=0) + low + 1, -1)
    avg = p.amount[low - 20 : low, cols].mean(axis=0)
    valid = p.suitable[low : high + 1, cols].all(axis=0) & p.available[high, cols]
    valid &= np.isfinite(avg) & (avg > 0) & np.isfinite(gain)
    r = [
        dict(
            code=int(cols[j]),
            gain=float(gain[j]),
            end_gain=float(end[j]),
            surge=float(surge[j]),
            avg_amt=float(avg[j]),
            first=int(first[j]) if first[j] >= 0 else None,
        )
        for j in np.flatnonzero(valid)
    ]
    if len(r) < 6:
        return []
    masks = assign(r, move)
    return [
        dict(**stat, mask=mask) for stat, mask in zip(r, masks, strict=True) if mask
    ]


def detect(
    p,
    kind,
    *,
    lookback=WINDOW,
    threshold=MIN_CORR,
    width=MAX_SIZE,
    first=FIRST,
    log=False,
    save_audit=False,
):
    if kind not in POOLS or first < lookback + 21:
        raise ValueError("异常的分组或预热")
    meta = dict(
        source=kind,
        until=str(p.days[-1]),
        price_hash=PRICE_HASH,
        rules=RULESET,
        lookback=lookback,
        threshold=threshold,
        width=width,
    )
    market = np.r_[np.nan, p.market[1:] / p.market[:-1] - 1]
    rx = residuals(np.where(p.available, p.ret, np.nan), market)
    is_peer = kind == "peer"
    if not is_peer:
        level, labels, details = read_themes(p, save_audit=save_audit)
        meta.update(details)
        change = np.full_like(level, np.nan)
        change[1:] = level[1:] / level[:-1] - 1
        indices = residuals(change, market)
    records, waves = [], []
    last = np.full(
        (len(BURSTS), len(p.codes) if is_peer else len(labels)), -500, np.int32
    )
    occupied = np.full((len(BURSTS), len(p.codes)), -500, np.int32)
    for i in range(first, len(p.days)):
        for k, (span, minimum, excess) in enumerate(BURSTS):
            s = i - span
            benchmark = p.market[i] / p.market[s] - 1
            gain = p.mark[i] / p.mark[s] - 1
            need = max(minimum, benchmark + excess)
            if is_peer:
                # 锚点只提议一组同涨股。触发条件完全剔除锚点自身，以免单票拉高伪造行情。
                can = (
                    p.available[i]
                    & p.available[s]
                    & (gain >= 1.6 * need)
                    & (p.amount[i] >= 50_000)
                    & (i - last[k] >= span)
                    & (i - occupied[k] >= span)
                )
                ids = np.flatnonzero(can)
                ids = ids[np.argsort(-gain[ids], kind="stable")[:48]]
            else:
                theme_gain = level[i] / level[s] - 1
                ids = np.flatnonzero((theme_gain >= need) & (i - last[k] >= span))
                if len(ids):
                    ids = ids[np.isfinite(level[s : i + 1, ids]).all(axis=0)]
            if not len(ids):
                continue
            prior = normalized(rx, s, lookback)
            query = prior[ids] if is_peer else normalized(indices[:, ids], s, lookback)
            # 四舍五入消除不同 BLAS 内核末位浮点差对并列顺序的影响。
            scores = np.round(query @ prior.T, 10)
            n_today = 0
            for a, seed in enumerate(ids):
                if is_peer and i - occupied[k, seed] < span:
                    continue
                peers = neighbors(scores[a], width, threshold, seed if is_peer else -1)
                if not len(peers):
                    continue
                # 停牌延用最后可见价格，退市归零，不按期末可交易性重新筛同行。
                response = np.where(p.delisted[i, peers], -1.0, gain[peers])
                group = float(response.mean())
                breadth = float((response >= 0.5 * minimum).mean())
                if (
                    not np.isfinite(group)
                    or breadth < 0.55
                    or group < (need if is_peer else 0.5 * need)
                ):
                    continue
                if is_peer:
                    if np.mean(i - occupied[k, peers] < span) >= 0.5:
                        continue
                    members = np.r_[peers, seed]
                    tag, label, since = str(p.codes[seed]), "价格联动", ""
                    move = group
                else:
                    members = peers
                    tag, label, since = labels[seed]
                    move = float(theme_gain[seed])
                stats = burst_stats(p, members, s, i, move)
                if not stats:
                    continue
                last[k, seed] = i
                if is_peer:
                    occupied[k, members] = i
                event = len(waves)
                waves.append(
                    dict(
                        wave=event,
                        mode=k,
                        group=tag,
                        label=label,
                        release=since,
                        start_idx=s,
                        confirm_idx=i,
                        start=str(p.days[s]),
                        confirmed=str(p.days[i]),
                        move=move,
                        peer_move=group,
                        excess=move - benchmark,
                        breadth=breadth,
                        members=members.tolist(),
                        n=len(members),
                        roles=len(stats),
                    )
                )
                for stat in stats:
                    j = stat.pop("code")
                    stat.update(
                        wave=event,
                        mode=k,
                        j=j,
                        code=str(p.codes[j]),
                        anchor=(is_peer and j == seed),
                        corr=float(scores[a, j]),
                        roles="、".join(names(stat["mask"])),
                        group=tag,
                        name=label,
                        t=i,
                        confirmed=str(p.days[i]),
                        start=str(p.days[s]),
                    )
                    records.append(stat)
                n_today += 1
                if is_peer and n_today >= 6:
                    break
        if log and i % 200 == 0:
            print(kind, p.days[i], len(waves), len(records), flush=True)
    if not records:
        raise ValueError("角色库为空")
    w, r = pd.DataFrame(waves), pd.DataFrame(records)
    r["first"] = r["first"].fillna(-1).astype(np.int32)
    meta.update(
        waves=len(w),
        records=len(r),
        unique_codes=r.j.nunique(),
        multi=int((r["mask"].map(int.bit_count) > 1).sum()),
        groups=w.group.nunique(),
        confirmed_days=w.confirmed.nunique(),
    )
    return w, r, meta


def source_hashes():
    from research.theme_intraday import role_rules, library_filter, core_filter

    return {
        f.name: digest(f)
        for f in (
            Path(__file__),
            Path(role_rules.__file__),
            Path(library_filter.__file__),
            Path(core_filter.__file__),
        )
    }


def build(p, kind):
    OUT.mkdir(parents=True, exist_ok=True)
    with threadpool_limits(limits=1, user_api="blas"):
        w, r, meta = detect(p, kind, log=True, save_audit=True)
    key = f"{kind}_{p.days[-1]}"
    hashes = {}
    for name, table in (("waves", w), ("roles", r)):
        path = OUT / f"{name}_{key}.parquet"
        table.to_parquet(path, index=False)
        hashes[name] = digest(path)
    meta.update(files=hashes, logic=source_hashes())
    save(OUT / f"pool_{key}.json", meta)
    print(kind, len(w), len(r), "multi", meta["multi"], flush=True)


def load(p, kind):
    key = f"{kind}_{p.days[-1]}"
    meta = read(OUT / f"pool_{key}.json")
    if (
        meta["logic"] != source_hashes()
        or meta["price_hash"] != PRICE_HASH
        or meta["until"] != p.days[-1]
    ):
        raise ValueError("建库版本或区间改变，请重建")
    result = []
    for name in ("waves", "roles"):
        path = OUT / f"{name}_{key}.parquet"
        if digest(path) != meta["files"][name]:
            raise ValueError("角色档案指纹不符")
        result.append(pd.read_parquet(path))
    return tuple(result)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--until", choices=(TRAIN, SCREEN, END), default=SCREEN)
    cli.add_argument("--only", choices=POOLS)
    opts = cli.parse_args()
    prices = panel(opts.until)
    for source in (opts.only,) if opts.only else POOLS:
        build(prices, source)
