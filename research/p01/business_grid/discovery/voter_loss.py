"""全量检查第一名、第二名的观察账户是否持有普通退市头寸。只用作验后诊断。"""

import argparse
from time import perf_counter
from hashlib import sha256
from types import SimpleNamespace
import json

import numpy as np
import pandas as pd

from . import (
    bank,
    catalog_change as cc,
    catalog_speed as fast,
    early_settlement as es,
    lookback_grid as lk,
    market_grid as mg,
    nested,
    relearn as rl,
    settlement_catalog as sc,
    single_rank as sr,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = es.DIR / "voters"


def zero_dates():
    with np.load(nested.read(es.DIR / "recent", "update.npz")) as f:
        z = SimpleNamespace(**{k: f[k] for k in ("days", "codes", "zero")})
    z.limit = np.r_[z.zero, len(z.days)]
    z.limit[z.limit == len(z.days)] += 1
    return z


def hits(past, recent, policies, z):
    require(
        np.array_equal(recent.days, z.days) and np.array_equal(recent.codes, z.codes),
        "证券或日历错位",
    )
    pick, sold = recent.prices[:2]
    affected = np.column_stack(np.nonzero(sold >= z.limit[pick]))
    if len(affected) == 0:
        return [], []
    with fast.faster():
        order, gates = rl.schedule(recent, past)
    g = policies.group.to_numpy()
    k = policies.gate.to_numpy()
    keys = np.stack([g, k], axis=1).astype(np.int32)
    evidence = []
    loss = []
    for rank in (0, 1):
        eligible = np.zeros(len(g), bool)
        pairs = []
        for expert, t in affected:
            route = (order[g, rank, t] == expert) & gates[k, expert, t]
            who = np.flatnonzero(route)
            eligible |= route
            stock = pick[expert, t]
            pairs.append((expert, t, stock, who))
        closed = np.zeros(len(g), bool)
        actually = np.flatnonzero(eligible)
        for start in range(0, len(actually), 2048):
            ids = actually[start : start + 2048]
            routes = sr.prepare(keys[ids], order, gates, rank)
            nav = bank.exposures(routes, *recent.prices, 0, len(z.days))[0]
            require(np.isfinite(nav).all() and (nav >= 0).all(), "观察路径无效")
            dead = nav[:, -1] == 0
            for i in np.flatnonzero(dead):
                end = int(np.argmax(nav[i] == 0))
                require((nav[i, end:] == 0).all(), "归零后又发生交易")
                route = routes[i]
                trace = bank.shadow(route, *recent.prices, 0, len(z.days))
                entered = int(np.flatnonzero(trace[:end, 2])[-1])
                expert = int(route[entered - 1])
                code = pick[expert, entered - 1]
                require(
                    sold[expert, entered - 1] == z.limit[code] == end,
                    "出现未知事件导致净值归零",
                )
                loss.append(
                    dict(
                        side=rank,
                        plan=policies.plan.iat[ids[i]],
                        expert=expert,
                        day=z.days[entered - 1],
                        code=z.codes[code],
                        delist=z.days[end],
                    )
                )
            closed[ids] = dead
        for expert, t, stock, who in pairs:
            evidence.append(
                dict(
                    side=rank,
                    expert=expert,
                    day=z.days[t],
                    code=z.codes[stock],
                    exit=z.days[sold[expert, t]],
                    opportunities=len(who),
                    zero_users=int(closed[who].sum()),
                )
            )
    return evidence, loss


def sources(kind):
    if kind == "catalog":
        a, b = sc.inputs()
        _, entries = cc.source()
        for key, entry in entries.items():
            yield key, cc.build(a, entry), cc.build(b, entry)
    elif kind == "market":
        left, right = mg.data(True), mg.data(False)
        days = pd.read_csv(nested.read(mg.DIR, "periods.csv"))
        seen = set()
        for *_, mask in mg.masks(days.score.to_numpy(), days["count"].to_numpy()):
            key = sha256(mask.tobytes()).hexdigest()[:20]
            if key in seen:
                continue
            seen.add(key)
            n = len(left[0].days)
            yield key, mg.market(left, mask[:n]), mg.market(right, mask[n:])
    elif kind == "width":
        left, right = lk.load(True), lk.load(False)
        for a, b in lk.variants():
            yield f"{a}_{b}", lk.replace(left, a, b), lk.replace(right, a, b)
    else:
        raise ValueError(kind)


def process(kind, limit):
    tic = perf_counter()
    root = DIR / kind
    root.mkdir(exist_ok=True, parents=True)
    z = zero_dates()
    policies = rl.policies()
    rows = []
    all_hits = []
    losses = []
    source = digest(__file__)
    for i, (key, old, cur) in enumerate(sources(kind)):
        if limit and i >= limit:
            break
        output = root / (key + ".json")
        if output.exists():
            details = json.loads(output.read_bytes())
            require(details["key"] == key and details["code"] == source, "审计程序改动")
            exposure, failed = details["exposure"], details["failed"]
        else:
            exposure, failed = hits(old, cur, policies, z)
            base = dict(exposure=exposure, failed=failed, code=source, key=key)
            dump(
                output,
                json.loads(
                    json.dumps(
                        base, default=lambda value: value.item(), ensure_ascii=False
                    )
                ),
            )
        rows.append(
            dict(
                key=key,
                events=len(exposure) // 2,
                choices=sum(v["opportunities"] for v in exposure),
                failed=len(failed),
            )
        )
        all_hits.extend(dict(**q, key=key) for q in exposure)
        losses.extend(dict(**q, key=key) for q in failed)
        if i % 10 == 0 or failed:
            print(
                i + 1,
                kind,
                len(all_hits),
                len(losses),
                round(perf_counter() - tic, 1),
                flush=True,
            )
    if limit:
        return
    require(
        len(rows) == {"catalog": 1001, "market": 181, "width": 256}[kind],
        "候选组数变化",
    )
    table(root / "summary.csv", pd.DataFrame(rows))
    table(root / "exposure.csv", pd.DataFrame(all_hits))
    table(
        root / "losses.csv",
        pd.DataFrame(
            losses, columns=["side", "plan", "expert", "day", "code", "delist", "key"]
        ),
    )
    dump(
        root / "audit.json",
        dict(
            kind=kind,
            studies=len(rows),
            pairs=len(policies) * 2,
            failed=len(losses),
            source=source,
            files={
                q: digest(root / q)
                for q in ["summary.csv", "exposure.csv", "losses.csv"]
            },
        ),
    )
    print(kind, len(rows), len(losses), round(perf_counter() - tic, 1), flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("kind", choices=["catalog", "market", "width"], nargs="+")
    p.add_argument("--limit", type=int, default=0)
    a = p.parse_args()
    init()
    for k in a.kind:
        process(k, a.limit)


if __name__ == "__main__":
    main()
