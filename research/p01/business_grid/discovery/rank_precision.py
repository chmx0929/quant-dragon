"""切换边界用比例直接比较。对全部整票及半票求有理数交叉积，再核对封存试验。"""

from fractions import Fraction
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import rank_switch as legacy, rank_records as rec, nested
from .common import init, table, digest, dump
from ..settings import require

DIR = legacy.DIR.parent / "precision"


def triggers(ratios, pts, n, upper, lower, lag):
    require(
        pts[0] == 0 and np.all(np.diff(pts) > 0) and upper >= lower and lag >= 0,
        "切换边界有误",
    )
    dates = np.copy(pts)
    dates[1:] += lag
    require(dates[-1] <= n, "切换超出样本")
    state = np.zeros(len(ratios), bool)
    result = np.zeros((len(state), n), bool)
    for j, before in enumerate(dates):
        reading = ratios[:, j]
        # 将整百分数换为 [0,1] 比例，避免 0.55*100 的向上舍入。
        state = np.isfinite(reading) & (
            reading > np.where(state, lower / 100.0, upper / 100.0)
        )
        stop = dates[j + 1] if j + 1 < len(dates) else n
        result[:, before:stop] = state[:, None]
    return result


def exact(frame):
    limits = sorted({n for pair in legacy.RULES for n in pair})
    rows = []
    for row in frame.itertuples():
        parts = []
        for k in "SCR":
            n = getattr(row, "n" + k)
            value = getattr(row, k)
            if not n:
                require(np.isnan(value), "空组有估计")
                continue
            tick = round(2 * value * n)
            part = Fraction(tick, 2 * n)
            require(abs(float(part) - value) < 1.0e-13, "不能还原半票")
            parts.append((k, part, n))
        total = sum(n for _, _, n in parts)
        require(total == row.samples, "票数不匹配")
        if not total:
            continue
        equal = sum(v for _, v, _ in parts) / len(parts)
        all0 = sum(v * n for _, v, n in parts) / total
        scores = [(k, v) for k, v, _ in parts] + [("均分", equal), ("合并", all0)]
        for key, v in scores:
            old = getattr(row, key)
            require(abs(old - float(v)) < 1.0e-13, "投票占比不符")
            for edge in limits:
                threshold = Fraction(edge, 100)
                if (
                    v == threshold
                    or (old * 100 > edge) != (v > threshold)
                    or (old > edge / 100) != (v > threshold)
                ):
                    rows.append(
                        dict(
                            signal=row.signal,
                            width=row.width,
                            minimum=row.minimum,
                            source=key,
                            edge=edge,
                            share=old,
                            numerator=v.numerator,
                            denominator=v.denominator,
                            equal=v == threshold,
                            desired=v > threshold,
                            reported=old * 100 > edge,
                            now=old > edge / 100,
                        )
                    )
    return pd.DataFrame(rows)


def main():
    init()
    records = pd.read_csv(nested.read(rec.DIR, "fractions.csv"))
    limits = exact(records)
    require((limits.desired == limits.now).all(), "边界没有按精确票数判断")
    table(DIR / "limits.csv", limits)
    checks = []
    for early in (True, False):
        tag = "past" if early else "recent"
        days, plans, offset = legacy.dates(early)
        labels, pts, ratios, individual = legacy.calendar(early, days)
        with patch.object(legacy, "triggers", triggers):
            schema, values = legacy.schedules(days, pts, ratios, individual, labels)
        actual = legacy.arrange(values, plans)
        with np.load(nested.read(legacy.DIR / tag, "schedule.npz")) as f:
            require(
                np.array_equal(f["days"], days) and int(f["first"]) == offset,
                "旧日历发生变化",
            )
            old = f["order"]
            raw = np.unpackbits(f["second"], axis=-1, count=len(days)).astype(bool)
        require(
            np.array_equal(old, actual) and np.array_equal(raw, values),
            "实际发生时点变化，请重新估计",
        )
        checks.append(
            dict(
                sample=tag,
                days=len(days),
                methods=len(schema),
                decisions=actual.size,
                switches=int((raw != values).sum()),
                changes=int(np.count_nonzero(old != actual)),
            )
        )
        print(checks[-1], flush=True)
    table(DIR / "summary.csv", pd.DataFrame(checks))
    dump(
        DIR / "audit.json",
        dict(
            boundaries=len(limits),
            differences=int((limits.desired != limits.reported).sum()),
            files={k: digest(DIR / k) for k in ("limits.csv", "summary.csv")},
        ),
    )


if __name__ == "__main__":
    main()
