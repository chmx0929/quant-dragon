"""分钟穿价的反事实重放。交易日逐日向前，使用历史分钟数据只判定先前报价。"""

from __future__ import annotations

from types import SimpleNamespace
import numpy as np
import pandas as pd

from .config import HERE, filehash, DIRECT, table
from .guarded import History, BASE, COLUMNS
from .reoffer import policy
from .balance import MAIN, weighted
from .combine import discounted, heat_flags
from .single import strategies
from .challenge import canonical
from .penetration import iter_fills
from .resilience import quick, compare

PIN = "cb59e02b469bac089b3393a26078f6d22b72857003afd0137c2a9932837f43f2"
COSTS = tuple(range(0, 61, 5)) + (75,)
SCENES = (
    "plain",
    "two",
    "three",
    "five",
    "eight",
    "fen",
    "price",
    "short_fen",
    "short_price",
    "missing",
    "five_full",
    "only_buy",
    "only_sell",
)


def reject(item, kind):
    if item["opening"] or kind == "plain":
        return False
    n = item["bars"]
    depth = item["extra"]
    thin = depth * 10000 <= 25 * item["reference"]
    brief = 0 <= n < 5
    tests = {
        "two": 0 <= n < 2,
        "three": 0 <= n < 3,
        "five": brief,
        "eight": 0 <= n < 8,
        "fen": depth <= 2,
        "price": thin,
        "short_fen": brief and depth <= 2,
        "short_price": brief and thin,
        "missing": n < 0,
        "five_full": n < 5,
        "only_buy": brief and item["slot"] == 0,
        "only_sell": brief and item["slot"] == 2,
    }
    return tests[kind]


def replay(a, s, r, kind, cache, protect=None, details=False):
    base = int(a.days.searchsorted(s))
    shocks = np.zeros((len(a.days), 3))
    rows = []
    last = -1
    while True:
        seq = a.run(s, r, shock=shocks)
        candidates = np.flatnonzero((seq[:, 10] > 0) | (seq[:, 3] > 0))
        for i in candidates[candidates > last]:
            rec = seq[i]
            key = (i + base, rec[13], rec[14], rec[15], rec[17], rec[19], rec[20])
            if key not in cache:
                mark = SimpleNamespace(**dict(zip(COLUMNS, rec)))
                (item,) = tuple(iter_fills(a, int(a.days[base + i]), mark))
                cache[key] = item
            row = cache[key]
            assert row["slot"] in (0, 2)
            miss = reject(row, kind) and row["day"] != protect
            if miss or details:
                rows.append(dict(**row, missed=miss))
            if miss:
                assert not shocks[i + base].any()
                shocks[i + base, row["slot"]] = 1
                last = i
                break
        else:
            return quick(seq), rows


def evaluate():
    assert __debug__ and filehash(HERE / "FILLS_PLAN.md") == PIN
    a = History(False)
    primary = table("single_depth")
    old = pd.read_csv(HERE / "combined/depth.csv")
    summary = []
    orders = []
    tests = []
    cool, _ = heat_flags(a)
    cache = {}
    for s in (MAIN, DIRECT):
        ratios = strategies(a, s)["hybrid"][2]
        for kind in SCENES:
            base, origin = replay(a, s, BASE, kind, cache, details=True)
            meta = dict(start=s, kind=kind)
            for k in origin:
                if kind in ("plain", "five"):
                    orders.append(dict(**meta, discount=-1, **k))
            for bp in COSTS:
                b = weighted(discounted(a, cool, bp), ratios)
                rule = policy(25, 2)
                result, checks = replay(
                    b,
                    s,
                    rule,
                    kind,
                    cache,
                    details=bp in (0, 25, 50) and kind in ("plain", "five"),
                )
                failures = [k for k in checks if k["missed"]]
                summary.append(
                    dict(
                        **meta,
                        discount=bp,
                        failed=len(failures),
                        base_failed=sum(k["missed"] for k in origin),
                        v4gain=base["gain"],
                        v4dd=base["dd"],
                        v4win=base["win"],
                        **compare(base, result),
                    )
                )
                if bp in (0, 25, 50) and kind in ("plain", "five"):
                    orders.extend([dict(**meta, discount=bp, **k) for k in checks])
                    for fail in failures:
                        out, _ = replay(b, s, rule, kind, cache, protect=fail["day"])
                        tests.append(
                            dict(
                                **meta,
                                discount=bp,
                                **fail,
                                vs_strict=(1 + out["gain"]) / (1 + result["gain"]) - 1,
                                **compare(base, out),
                            )
                        )
                if bp in (0, 50) and kind in (
                    "two",
                    "three",
                    "five",
                    "fen",
                    "price",
                    "missing",
                ):
                    ref = primary if bp == 0 else old
                    tag = "hybrid" if bp == 0 else "L50_hybrid"
                    label, level = {
                        "two": ("bars", 2),
                        "three": ("bars", 3),
                        "five": ("bars", 5),
                        "fen": ("fen", 2),
                        "price": ("bp", 25),
                        "missing": ("missing", 1),
                    }[kind]
                    q = ref[
                        (ref.start == s)
                        & ref.tag.eq(tag)
                        & ref.kind.eq(label)
                        & ref.threshold.eq(level)
                    ].iloc[0]
                    np.testing.assert_allclose(
                        [
                            result["gain"],
                            result["dd"],
                            result["n"],
                            result["w"],
                            len(failures),
                            base["gain"],
                        ],
                        [q.gain, q.dd, q.n, q.w, q.fail, q.v4gain],
                        atol=1e-10,
                        rtol=1e-9,
                    )
    return dict(
        minutes=pd.DataFrame(summary),
        proof=pd.DataFrame(orders),
        restore=pd.DataFrame(tests),
    )


def verify():
    for name, data in evaluate().items():
        target = HERE / "combined" / (name + ".csv")
        if canonical(data) != target.read_text(encoding="utf8"):
            raise ValueError(f"成交穿价复核 {name} 不一致")
        print(name, len(data), "复算一致", flush=True)
