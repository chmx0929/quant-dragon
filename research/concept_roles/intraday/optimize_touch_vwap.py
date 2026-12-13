"""独立复核 V7 回踩后的 VWAP 下限。只读取离线缓存，结果写入单独的实验目录。

沿用 V7 的核心角色、观测时点、事件冷却和首次可成交回踩。按原组去重后才筛选，
被剔除的证券当天不再寻找第二个信号。收益按交易事件统计，不能当作账户复利。
"""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from math import isclose, isfinite
from pathlib import Path
from statistics import fmean
import sys
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from config.v7 import research_allowed  # noqa: E402
from research.concept_roles.intraday import HISTORY  # noqa: E402
from research.concept_roles.intraday import backtest_minute_v7 as v7  # noqa: E402


SOURCE = HISTORY / "backtest_v7_corrected.json"
OUT = ROOT / "reports/optimization_20261212/theme/touch_vwap.json"
END = "20261211"
SPLIT = "20250101"
PRIMARY = "correlation"


def baseline(source):
    """只用封存期以前的同一版 V7 样本，避免误把追加数据用于选参。"""
    ok, reason = research_allowed(source["through"], "tuning")
    if not ok:
        raise ValueError(reason)
    if (
        source["through"] != END
        or source["from"] != "20220104"
        or source["cost"] != v7.COST
    ):
        raise ValueError("回放期间或费用与预登记不同")
    rows = []
    for r in source["details"]:
        if r["strategy"] != "touch":
            continue
        if (
            r["membership"] not in v7.MODES
            or not source["from"] <= r["date"] <= END
            or not r["confirmed"] < r["date"]
            or r["front"] == r["code"]
            or (
                r["membership"] == "observed"
                and not (r["observed"] and r["observed"] < r["date"])
            )
            or not r["date"] < r["exit_date"] <= END
        ):
            raise ValueError(f"V7 事件日期或成员异常 {r}")
        rows.append(r)
    unique = list(v7.unique_orders(rows))
    for mode in v7.MODES:
        original = source["variants"][f"{mode}|touch"]
        group = [r for r in unique if r["membership"] == mode]
        if any(v != original[k] for k, v in v7.stats(group).items()):
            raise ValueError(f"{mode} 回踩基准与明细不符")
    return unique


def vwap_test(bars, signal_time):
    """按信号分钟收盘可见的原价与全部有成交分钟的金额、股数比较，包含等号。"""
    amount = volume = 0.0
    for i, (minute, _, close, vol, value) in enumerate(bars):
        if (
            minute != 570 + i
            or not (isfinite(vol) and isfinite(value))
            or min(vol, value) < 0
        ):
            break
        signal = v7.hm(minute) == signal_time
        if min(vol, value) > 0:
            volume += vol
            amount += value
            if signal and isfinite(close) and close > 0:
                vwap = float(amount / volume)
                if close > vwap * 1.005:
                    raise ValueError("回踩信号超过 V7 上界")
                return dict(
                    signal_close=float(close), vwap=vwap, accepted=bool(close >= vwap)
                )
        if signal:
            break
    raise ValueError(f"缺少可核对的连续分钟 {signal_time}")


def market_for(rows):
    """先缩小原价截面，再载入复权因子与分钟线，避免常驻全市场行情。"""
    raw = v7.load(f"backtest/cache/marketx_raw_20220104_{END}.pkl")
    days = sorted(raw)
    if days[-1] != END:
        raise ValueError("原价缓存截止日与实验不符")
    codes = {r["code"] for r in rows}
    for d in days:
        raw[d] = {c: raw[d][c] for c in codes if c in raw[d]}
    master = v7.load("alt/v7_security_master.pkl")
    if master["through"] < END:
        raise ValueError("证券主表落后")
    return SimpleNamespace(
        raw=raw,
        days=days,
        index={d: i for i, d in enumerate(days)},
        master=master,
        factors=v7.load("adj/adj_factor.pkl"),
    )


def replay(rows):
    """复核触发、信号、可成交性和跨日退出。任一笔与冻结基准不合即停止比较。"""
    market = market_for(rows)
    bounds = v7.Bounds(market.days)
    required = defaultdict(set)
    for r in rows:
        for code in (r["code"], r["front"]):
            required[code].add(r["date"])
    minute = {c: v7.minute_days(c, days) for c, days in required.items()}

    def inputs(c, d):
        bars = minute[c].get(d)
        if bars is None:
            bars = bounds.missing_bars(c, d)
        limits = bounds.get(c, d)
        if bars is None or not limits or not v7.eligible(market.master, c, d):
            raise ValueError(f"分钟、边界或资格不符 {c} {d}")
        return bars, limits, bounds.halts.get((d, c), ())

    for r in rows:
        d, c = r["date"], r["code"]
        front, limits, stops = inputs(r["front"], d)
        t = v7.first_limit(front, limits[0])
        if (
            t is None
            or v7.hm(t) != r["front_time"]
            or v7.halted_at(stops, r["front_time"])
        ):
            raise ValueError(f"触板时间改变 {r['front']} {d}")
        bars, limits, stops = inputs(c, d)
        fill = v7.entry(bars, t, limits, "touch")
        if (
            not fill
            or any(r[k] != v for k, v in fill.items())
            or v7.halted_at(stops, r["entry_time"])
        ):
            raise ValueError(f"回踩或成交与基准不同 {c} {d}")
        signal = vwap_test(bars, fill["signal_time"])
        exit_info = v7.settle(market, bounds, c, d, fill["entry"])
        if any(
            exit_info.get(k) != r[k]
            for k in ("exit_date", "exit_price", "delayed_days")
        ) or not isclose(exit_info["ret"], r["ret"], abs_tol=1e-10):
            raise ValueError(f"退出或复权收益与基准不同 {c} {d}")
        yield {**r, **signal, **exit_info}


def summary(rows):
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["date"]].append(r["ret"])
    return {
        **v7.stats(rows),
        "days": len(by_day),
        "day_equal_mean": round(100 * fmean(map(fmean, by_day.values())), 3)
        if by_day
        else None,
        "extra_cost_20bp": v7.stats([{"ret": r["ret"] - 0.002} for r in rows]),
        "to_2024": v7.stats([r for r in rows if r["date"] < SPLIT]),
        "from_2025": v7.stats([r for r in rows if r["date"] >= SPLIT]),
    }


def decisions(rows):
    """预注册判据按未舍入的收益执行。分段缺样时不能入选。"""
    kept = [r for r in rows if r["accepted"]]

    def improves(metric, mask=lambda r: True):
        a, b = ([metric(r) for r in group if mask(r)] for group in (rows, kept))
        return bool(b) and fmean(b) > fmean(a)

    trimmed = sorted(r["ret"] for r in kept)[:-3]
    return {
        "at_least_60": len(kept) >= 60,
        "higher_win": improves(lambda r: r["ret"] > 0),
        "higher_mean": improves(lambda r: r["ret"]),
        "positive_trimmed_mean": bool(trimmed) and fmean(trimmed) > 0,
        "early_mean_improves": improves(
            lambda r: r["ret"], lambda r: r["date"] < SPLIT
        ),
        "late_mean_improves": improves(
            lambda r: r["ret"], lambda r: r["date"] >= SPLIT
        ),
    }


def day_bootstrap(rows, *, seed=20261212, count=5000):
    """同一信号日整组重采样，基准与新增筛选共享日期权重。仅作敏感性描述。"""
    by_day = defaultdict(lambda: np.zeros((2, 3)))
    for r in rows:
        value = (1, r["ret"] > 0, r["ret"])
        by_day[r["date"]][0] += value
        if r["accepted"]:
            by_day[r["date"]][1] += value
    if not by_day:
        return None
    days = np.stack(list(by_day.values()))
    rng = np.random.default_rng(seed)
    weights = rng.multinomial(len(days), [1 / len(days)] * len(days), size=count)
    samples = (weights @ days.reshape(len(days), -1)).reshape(count, 2, 3)
    valid = samples[samples[:, 1, 0] > 0]
    if not len(valid):
        return None
    means = valid[:, :, 1:] / valid[:, :, 0:1]
    delta = (means[:, 1] - means[:, 0]) * 100
    lo_hi = np.percentile(delta, [2.5, 97.5], axis=0).T.round(3)
    return dict(
        seed=seed,
        draws=count,
        valid=len(valid),
        win_delta_pp=lo_hi[0].tolist(),
        mean_delta_pp=lo_hi[1].tolist(),
    )


def main():
    raw = SOURCE.read_text(encoding="utf-8")
    data = json.loads(raw)
    results = list(replay(baseline(data)))
    groups = {}
    for mode in v7.MODES:
        rows = [r for r in results if r["membership"] == mode]
        groups[mode] = {
            "touch": summary(rows),
            "vwap_floor": summary([r for r in rows if r["accepted"]]),
            "excluded": summary([r for r in rows if not r["accepted"]]),
            "day_bootstrap": day_bootstrap(rows),
        }
    checks = decisions([r for r in results if r["membership"] == PRIMARY])
    report = {
        "source": SOURCE.relative_to(ROOT).as_posix(),
        "source_sha256_lf": hashlib.sha256(raw.encode()).hexdigest(),
        "through": END,
        "split": SPLIT,
        "cost": v7.COST,
        "primary": PRIMARY,
        "units": "ret 和 cost 为小数，汇总胜率和收益为百分数，差值为百分点",
        "checks": checks,
        "pass": all(checks.values()),
        "groups": groups,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(
            {**report, "details": results},
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
