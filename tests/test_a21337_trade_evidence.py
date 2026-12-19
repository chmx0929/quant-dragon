"""按冻结策略重放逐笔资料，对照本机飞书研究页备份。只读取文件，不访问飞书。"""

from collections import Counter
import csv
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from online.a21337 import portfolio as pf, provider as src
from tests.release import reconcile, search, simulation

SOURCE = Path("artifacts/feishu_v4_backtest_trades")
MASTER = src.CACHE / "snapshot/20261217/master.parquet"
REVIEWED = Path("docs/A21337_V4_TRADES_REVIEW.csv")
HEADER = "序号 卖出日 买入日 买入信号日 卖出信号日 代码 名称 分支 买入限价 买入成交价 卖出限价 卖出成交价 预算占比 实际使用占比 持有交易日 单笔收益 盈亏 卖出原因 成交证据 备注".split()


def iso(day):
    return f"{day[:4]}-{day[4:6]}-{day[6:8]}"


def evidence(event):
    basis = pf.fill_basis(event)
    # 历史主估价 matched 在此日之前使用开盘量价代理。正式模型没有这个降级路径。
    if basis == "开盘竞价" and event["day"] < "20250116":
        return "历史开盘代理"
    return basis


def review_rows():
    """独立重建 20 列。旧表其余 19 列必须完全相同，任何差异均停止。"""
    saved = json.loads((SOURCE / "sheet_rows.json").read_bytes())
    trades = json.loads((SOURCE / "trades.json").read_bytes())
    master = pd.read_parquet(MASTER)["name"].to_dict()
    assert saved[0] == HEADER
    active = None
    closed = []
    settle = pf.settle

    def capture(day, previous, morning, ticks):
        nonlocal active
        book, events = settle(day, previous, morning, ticks)
        for event in events:
            if event["kind"] == "模型买入":
                assert active is None and previous["orders"][0]["code"] == event["code"]
                active = (event, previous["account"]["nav"])
            if event["kind"] == "模型卖出":
                pos = previous["account"]["positions"][0]
                buy, nav = active
                assert buy["code"] == event["code"] == pos["code"]
                assert buy["day"] == event["entry_day"] < day
                closed.append((buy, event, nav, pos))
                active = None
        return book, events

    with patch.object(pf, "settle", capture):
        frame, _ = reconcile.run(
            simulation.read(), search.shortlist()["risk1_ma"], "matched", 20200101
        )
    summary = simulation.metrics(frame)
    assert all(
        value == pytest.approx(trades["summary"][field])
        for field, value in summary.items()
    )
    assert (
        active is None and summary["n"] == len(closed) == len(trades["trades"]) == 107
    )
    reviewed = [HEADER]
    counts = Counter()
    for seq, (buy, sell, nav, pos) in enumerate(reversed(closed), 1):
        original = trades["trades"][seq - 1]
        assert original["gain_pct"] == round(sell["gain"] * 100, 4)
        assert original["evidence"] == saved[seq][18]
        notes = []
        if buy["verify"] or sell["verify"]:
            notes.append("含日线不利估价，需人工复核")
        if sell["reopened"]:
            notes.append("跌停打开后成交")
        bases = [evidence(buy), evidence(sell)]
        row = [
            str(seq),
            iso(sell["day"]),
            iso(buy["day"]),
            iso(buy["signal"]),
            iso(sell["signal"]),
            sell["code"],
            master[sell["code"]],
            {"2903": "高相关领涨", "1277": "平台突破"}[str(pos["branch"])],
            *(f"{e[key]:.2f}" for e in (buy, sell) for key in ("limit", "price")),
            f"{buy['budget'] / nav:.2%}",
            f"{buy['used'] / nav:.2%}",
            str(sell["days"]),
            f"{original['gain_pct']:+.2f}%",
            "盈利" if sell["gain"] > pf.EPS else "亏损",
            pos["exit_reason"],
            f"买：{bases[0]}；卖：{bases[1]}",
            "；".join(notes) or "—",
        ]
        assert row[:18] + row[19:] == saved[seq][:18] + saved[seq][19:], (
            seq,
            row,
            saved[seq],
        )
        counts.update(bases)
        counts["更正行数"] += row[18] != original["evidence"]
        counts["穿价错标行数"] += (
            row[18].replace("历史开盘代理", "开盘竞价") != original["evidence"]
        )
        reviewed.append(row)
    return reviewed, counts


def test_research_evidence_in_saved_rows():
    if not (MASTER.is_file() and (SOURCE / "sheet_rows.json").is_file()):
        pytest.skip("未部署研究页备份及原证券主表")
    reviewed, counts = review_rows()
    assert counts == {
        "开盘竞价": 51,
        "历史开盘代理": 125,
        "日线穿价": 36,
        "日线不利估价": 2,
        "更正行数": 86,
        "穿价错标行数": 35,
    }
    with REVIEWED.open(encoding="utf-8-sig", newline="") as file:
        assert list(csv.reader(file)) == reviewed


@pytest.mark.parametrize(
    "kind,op,price,opening_proof,verify,basis",
    [
        ("模型买入", 10, 10, True, False, "日线穿价"),
        ("模型买入", 10.01, 10, True, False, "日线穿价"),
        ("模型买入", 9.90, 9.90, True, False, "开盘竞价"),
        ("模型卖出", 10, 10, True, False, "日线穿价"),
        ("模型卖出", 10.05, 10, False, True, "日线不利估价"),
        ("模型卖出", 10.05, 10.05, True, False, "开盘竞价"),
    ],
)
def test_execution_basis_needs_an_actual_opening_cross(
    kind, op, price, opening_proof, verify, basis
):
    event = dict(
        kind=kind,
        opening=op,
        price=price,
        low=9.89,
        high=10.11,
        limit=10,
        auction=opening_proof,
        verify=verify,
    )
    assert pf.fill_basis(event) == basis
    with pytest.raises(src.InputError, match="严格穿价"):
        pf.fill_basis(dict(event, low=10, high=10))
