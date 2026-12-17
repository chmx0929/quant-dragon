"""Execution and signal controls specified before the validation split is opened."""

from __future__ import annotations

from copy import copy

import numpy as np

from . import evidence as ev, flow, factors, focus, learn, lock, offers, rules, ladder, execution as ex
from .data import END, tape, put, read


def dispersion(stats):
    n = stats[:, 0]
    z = np.column_stack((n, stats[:, 1] / np.maximum(1, n), stats[:, 5] - 1, stats[:, 6]))
    fields = ("n", "rate", "gain", "dd")
    return dict(
        samples=len(n),
        positive=float(np.mean(z[:, 2] > 0)),
        **{
            name: dict(
                zip(
                    ["p05", "p20", "median", "p80", "p95"],
                    np.quantile(col, [0.05, 0.20, 0.5, 0.80, 0.95]),
                )
            )
            for name, col in zip(fields, z.T)
        },
    )


def alternatives(a, policy, p, gate, start):
    param = ev.route(policy)
    price = np.array(policy["ask"], np.int32)

    def once(title, **changes):
        x = p[:1]
        g = gate[None]
        c = param.copy()
        s = price.copy()
        if "cap" in changes:
            c[3] += changes["cap"]
        if "ask" in changes:
            s[1] += changes["ask"]
        if "hold" in changes:
            c[4] = max(1, c[4] + changes["hold"])
        if "k" in changes:
            c[2] = min(x.shape[2], max(1, c[2] + changes["k"]))
        if "slices" in changes:
            c[8] = changes["slices"]
        if "fraction" in changes:
            c[9] = changes["fraction"]
        if "offset" in changes:
            x = x.copy()
            offset = changes["offset"]
            x[:, :, :-offset] = x[:, :, offset:]
            x[:, :, -offset:] = -1
        if "disable" in changes:
            if changes["disable"] == "gate":
                g = np.ones_like(g)
            elif changes["disable"] == "ask":
                s[:] = 0
            else:
                x = p[changes["disable"] : changes["disable"] + 1]
        return title, ladder.run(a, x, g, c, start, END, mode=ev.MODE, exits=s)[0]

    data = [once("reference"), once("no_gate", disable="gate"), once("no_ask", disable="ask")]
    data.extend(once(f"signal_{i}", disable=i) for i in range(1, len(p)))
    data.extend(
        once(f"offset_{n}", offset=n)
        for n in sorted({1, 2, policy["slots"], 5})
        if n + policy["slots"] <= p.shape[2]
    )
    data.extend(once(f"bid_{n:+d}", cap=n) for n in (-100, -50, -25, -10, 10, 25, 50, 100))
    if price[0]:
        data.extend(once(f"ask_{n:+d}", ask=n) for n in (-100, -50, -25, -10, 10, 25, 50, 100))
    data.extend(once(f"hold_{n:+d}", hold=n) for n in (-1, 1, 2) if policy["hold"][0] + n > 0)
    data.extend(once(f"k_{n:+d}", k=n) for n in (-2, -1, 1, 2) if 0 < policy["slots"] + n <= p.shape[2])
    data.extend(once(f"slices_{k}", slices=k) for k in (0, 2, 3) if policy["slices"] != k)
    data.extend(once(f"fraction_{k}", fraction=k) for k in (5000, 7500) if policy["fraction"] != k)
    return {key: dict(n=int(s[0]), rate=s[1] / max(1, s[0]), gain=s[5] - 1, dd=s[6]) for key, s in data}


def variations(a, policy, p, gate, start, dest):
    record = {}
    for name, mode in [
        ("day", ex.DAY),
        ("touch", ex.RANGE_TOUCH),
        ("open", ex.OPEN),
        ("exact", ex.EXACT_OPEN),
        ("limit", ex.LIMIT),
        ("proxy", ex.CHECK),
        ("range", ex.RANGE),
        ("no_improvement", ex.ADVERSE),
        ("tick", ex.RANGE_TICK),
        ("delay", ex.RANGE_DELAY),
        ("defer", ex.RANGE_DEFER),
    ]:
        df, trades = ev.simulate(a, p, gate, policy, start, mode)
        record[name] = ev.summary(df)
        df.to_csv(dest / f"{name}.csv", index=False)
    # Model uncertainty if every date before direct auctions is treated as unsupported.
    q = copy(a)
    q.auction = a.auction.copy()
    q.auction[a.days < "20250116"] = False
    record["require_direct_range"] = ev.summary(ev.simulate(q, p, gate, policy, start, ex.RANGE)[0])
    steps = a.days.searchsorted(start)
    offsets = np.asarray(
        [
            ladder.run(
                a, p[:1], gate[None], ev.route(policy), s, END, mode=ev.MODE, exits=policy["ask"]
            )[0]
            for s in a.days[steps : steps + 61]
        ]
    )
    record["starts"] = dispersion(offsets)
    rng = np.random.default_rng(ev.RANDOM)
    n = 500
    for share in (0.10, 0.25):
        g = gate[None] & (rng.random((n, a.n)) >= share)
        c = np.tile(ev.route(policy), (n, 1))
        c[:, 1] = np.arange(n)
        stats = ladder.run(a, p[:1], g, c, start, END, mode=ev.MODE, exits=policy["ask"])
        record[f"random_missing_{int(100 * share)}pct"] = dispersion(stats)
    record["yearly_fresh"] = {}
    for y in range(int(start[:4]), int(a.days[-1][:4]) + 1):
        df, _ = ev.simulate(a, p, gate, policy, str(y) + "0101", end=str(y) + "1231")
        record["yearly_fresh"][str(y)] = ev.summary(df)
    record["perturbations"] = alternatives(a, policy, p, gate, start)
    put(dest / "execution.json", record)
    return record


def preselect(pool, k, rng, samples):
    """Independent random permutations without replacement within one signal date."""
    out = np.full((samples, k), -1, np.int16)
    if len(pool):
        size = min(k, len(pool))
        for i in range(size):
            available = rng.integers(0, len(pool), size=samples)
            invalid = np.any(out[:, :i] == pool[available, None], axis=1)
            while invalid.any():
                available[invalid] = rng.integers(0, len(pool), size=invalid.sum())
                invalid = np.any(out[:, :i] == pool[available, None], axis=1)
            out[:, i] = pool[available]
    return out


def match(pool, cohort, cap, vol, rng, samples):
    """Sample uniformly among the nearest peers in size and historical volatility at the signal."""
    out = np.full((samples, len(cohort)), -1, np.int16)
    if not len(pool):
        return out
    for i, j in enumerate(cohort):
        if j < 0 or len(pool) <= i:
            continue
        distances = abs(cap[pool] - cap[j]) + abs(vol[pool] - vol[j])
        distances = np.nan_to_num(distances, nan=3.0)
        size = min(len(pool), max(30, 3 * len(cohort)))
        selected = pool[np.argpartition(distances, size - 1)[:size]]
        indices = rng.integers(0, len(selected), size=samples)
        duplicate = np.any(out[:, :i] == selected[indices, None], axis=1)
        while duplicate.any():
            indices[duplicate] = rng.integers(0, len(selected), size=duplicate.sum())
            duplicate = np.any(out[:, :i] == selected[indices, None], axis=1)
        out[:, i] = selected[indices]
    return out


def null_rankers(a, policy, p, gate, gn, g, start, samples=500):
    # Rankers do not use realized fills or trade dates, the accounts are independently simulated.
    k = policy["slots"]
    rng = np.random.default_rng(ev.RANDOM + 33)
    pos = int(a.days.searchsorted(start))
    x = factors.get(a, lo=pos)
    valid = learn.eligible(a)
    use_flow = any(signal["family"] == "cashflow" for signal in policy["signals"])
    if use_flow:
        flow_valid = flow.eligible(a, flow.get(a))
    candidates = np.full((2, samples, a.n, k), -1, np.int16)
    for t in range(pos, a.n):
        if not gate[t]:
            continue
        features = rules.split(x[t - pos])
        masks = focus.masks(features, valid[t])
        active = policy["signals"]
        route = policy["switch"]
        if route not in ("joint", "single"):
            active = [active[0 if g[gn.index(route), t] else 1]]
        mask = np.logical_or.reduce(
            [
                masks[s["mask"]] & flow_valid[t] if s["family"] == "cashflow" else masks[s["mask"]]
                for s in active
            ]
        )
        pool = np.flatnonzero(mask)
        cohort = p[0, t, :k]
        assert mask[cohort[cohort >= 0]].all()
        candidates[0, :, t] = preselect(pool, k, rng, samples)
        candidates[1, :, t] = match(
            pool, cohort, features["rank_cap"], features["rank_volatility20"], rng, samples
        )
    settings = np.tile(ev.route(policy), (samples, 1))
    settings[:, 0] = np.arange(samples)
    result = {}
    actual = ladder.run(
        a, p[:1], gate[None], ev.route(policy), start, END, mode=ev.MODE, exits=policy["ask"]
    )[0]
    for key, z in zip(("same_mask_random", "size_and_volatility_matched"), candidates):
        st = ladder.run(a, z, gate[None], settings, start, END, mode=ev.MODE, exits=policy["ask"])
        result[key] = dispersion(st)
        result[key]["fraction_at_least_observed"] = dict(
            gain=float(np.mean(st[:, 5] >= actual[5])),
            dd=float(np.mean(st[:, 6] <= actual[6])),
            rate=float(np.mean(st[:, 1] / np.maximum(1, st[:, 0]) >= actual[1] / max(1, actual[0]))),
        )
    return result


def masks_control(a, policy, gate, gn, g, start):
    """Retain ranking, relax stock restrictions. Peer features still enter a learned score."""
    output = {}
    for mask in ("base", "peer"):
        rankings = []
        for s in policy["signals"]:
            kind = s["family"]
            mod = {
                "rules": rules,
                "neural": lock.blend,
                "trees": lock.blend,
                "cashflow": focus,
                "price": focus,
            }[kind]
            params = (a,) if mod is rules else (a, kind)
            _, p = mod.build(
                *params, start=int(start[:4]), stop=2026, k=10, custom=[(mask, s["signal"])]
            )
            rankings.append(p[0])
        z = lock.combine(rankings, policy, gn, g)
        output["all_basic" if mask == "base" else "peer_only"] = ev.summary(
            ev.simulate(a, z[None], gate, policy, start)[0]
        )
    return output


def accept(record, execution):
    r = record["total"]
    guard = lock.GUARD
    verdict = dict(
        min_exits=r["n"] >= guard["min_exits"],
        min_entry_days=r["entry_days"] >= guard["min_entry_days"],
        min_winning_years=sum(item["gain"] > 0 for item in record["annual"].values())
        >= guard["min_winning_years"],
        min_win_rate=r["rate"] >= guard["min_win_rate"],
        max_drawdown=r["dd"] <= guard["max_drawdown"],
    )
    for scenario in guard["require_positive"]:
        value = (
            record["concentration"][scenario]
            if scenario.startswith("drop")
            else execution[scenario]["gain"]
        )
        verdict[scenario] = value > 0
    return dict(passed=all(verdict.values()), checks=verdict)


def run():
    a = offers.proxy(tape(END))
    policy, p, gate, gn, g = lock.use(a)
    start = ev.TRIAL
    dest = ev.DEST / start / "controls"
    dest.mkdir(parents=True, exist_ok=True)
    status = variations(a, policy, p, gate, start, dest)
    verdict = accept(read(dest.parent / "report.json"), status)
    print("eligibility", verdict, flush=True)
    put(dest / "decision.json", verdict)
    result = null_rankers(a, policy, p, gate, gn, g, start)
    print("random controls", result, flush=True)
    put(dest / "random.json", result)
    masks = masks_control(a, policy, gate, gn, g, start)
    put(dest / "filters.json", masks)
    print("filters", masks, flush=True)


if __name__ == "__main__":
    run()
