"""核对冻结日线账户的同区间、同成本结果。分钟样本单独展示，均不下单。"""

import csv
import json
from math import isclose, isfinite
from pathlib import Path

from .intraday import HISTORY

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "artifacts/subjective/p01_core_costs_20261213"
# 对应 2026-12-13 固定成交序列的历史费用，不能随线上配置变动重标旧结果。
COST_PCT = 0.36908
PERIODS = {"full": 1192, "last47": 47}
CASES = {
    "p01-standard": "P01 标准",
    "p01-rotation": "P01 同开盘换仓",
    "balanced-fine": "均衡 · 细分行业",
    "balanced-sw": "均衡 · 申万",
    "friday-sw": "周五缩量弹性 · 申万",
    "friday-fine": "周五缩量弹性 · 细分行业",
    "frozen-sw": "事前冻结 · 申万",
    "frozen-fine": "事前冻结 · 细分行业",
}


def _read(path):
    with path.open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))


def _metrics(curve, start):
    """从区间前一日收盘净值起算，保留首日损益和跨期持仓。"""
    if not all(isfinite(x) and x > 0 for x in curve):
        raise ValueError("净值缺失或非正")
    seed = curve[start - 1] if start else 1.0
    high, dd = seed, 0.0
    for value in curve[start:]:
        high = max(high, value)
        dd = max(dd, 1 - value / high)
    return 100 * (curve[-1] / seed - 1), 100 * dd


def compare(period="full", directory=SNAPSHOT):
    """从日净值复算累计收益和最大回撤，与平仓统计逐行交叉检查。"""
    nav = _read(directory / "net_nav.csv")
    dates = [row["date"] for row in nav]
    if (
        len(dates) != PERIODS["full"]
        or dates != sorted(set(dates))
        or (dates[0], dates[-47], dates[-1]) != ("20220104", "20260923", "20261204")
    ):
        raise ValueError("共同交易日与冻结区间不符")
    length = PERIODS[period]
    left = len(dates) - length
    summary = [
        row
        for row in _read(directory / "same_period.csv")
        if (row["from_day"], row["to_day"]) == (dates[left], dates[-1])
        and float(row["cost_pct"]) == COST_PCT
    ]
    results = []
    for key, title in CASES.items():
        selected = [row for row in summary if row["case"] == key]
        if len(selected) != 1 or int(selected[0]["sessions"]) != length:
            raise ValueError(f"{key} 同期同费率记录缺失、重复或交易日数不符")
        row = selected[0]
        ret, dd = _metrics([float(r[key]) for r in nav], left)
        count, wins = int(row["n"]), int(row["wins"])
        win = wins * 100 / count if count else None
        if not 0 <= wins <= count or (win is None) != (not row["win"]):
            raise ValueError(f"{key} 平仓数与胜笔数不一致")
        for column, value in (("ret", ret), ("dd", dd), ("win", win)):
            if value is not None and not isclose(
                value, float(row[column]), abs_tol=1e-8
            ):
                raise ValueError(f"{key} 复算不一致 {column}")
        results.append(
            dict(
                id=key,
                title=title,
                closed=count,
                win_pct=win,
                return_pct=ret,
                drawdown_pct=dd,
                carry_in=int(row["carry_in"]),
                open_end=int(row["open_end"]),
            )
        )
    return dict(
        start=dates[left],
        end=dates[-1],
        sessions=length,
        cost_pct=COST_PCT,
        accounts=results,
    )


def observed(path=HISTORY / "backtest_v7_corrected.json"):
    """只列当时已观测成员，相关性代理与静态回填不进入该分母。"""
    report = json.loads(path.read_bytes())
    return {
        "start": report["from"],
        "end": report["through"],
        "events": {
            key: {
                field: report["variants"]["observed|" + key][field]
                for field in ("n", "win", "mean", "unresolved")
            }
            for key in ("touch", "confirm")
        },
    }
