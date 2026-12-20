"""从归档重建全部主报告，独立检查年度净值、成交事件、归因及两个引擎的结果。只读。"""

from __future__ import annotations

import json
import re
from hashlib import sha256

import numpy as np

from . import depend_report, inputs, intro, risk_report, storage, tables, valid_report
from .inputs import DIRECT, FIRST, ROOT
from .phases import PHASES

TRIALS = ("trial_training", "trial_broad", "trial_duration", "trial_components")


def articles():
    tx, cols = tables.transactions()
    return {
        "README.md": intro.report(),
        "ANNUAL.md": tables.annual(),
        "DEPENDENCE.md": depend_report.report(),
        "RISK.md": risk_report.report(),
        "VALIDATION.md": valid_report.report(),
        "complete_annual.csv": tables.annual_csv(),
        "trades.csv": tables.csv(tx, cols),
        "orders.csv": tables.orders_csv(),
        "renewals.csv": tables.csv(
            tables.data("ablate", "renewals"),
            {
                "tag": "方案",
                "start": "窗口首日",
                "signal": "信号日",
                "symbol": "股票",
                "leg": "分支0领涨1突破",
                "wallet": "账户侧",
                "buy": "买入日",
                "base": "基准期限",
                "first": "首次续持决定日",
                "nights": "实际续晚",
                "strength": "首次强度分",
                "market": "首次市场分",
                "weight": "该侧买款占比",
                "otherwise": "不续卖日",
                "sell": "最终卖日",
                "ret0": "不续复权收益",
                "ret": "续后复权收益",
                "gain": "正常账户收益",
                "alternative": "停用该次续持后收益",
                "log_delta": "账户对数增长差",
                "changed": "日买数变化天数",
            },
        ),
        "pressure.csv": tables.csv(
            tables.data("pressure", "scenes"),
            {
                "tag": "方案",
                "start": "窗口首日",
                "scenario": "情景",
                "n": "合并平仓",
                "win": "胜率",
                "gain": "累计收益",
                "dd": "最大收盘回撤",
                "sharpe": "夏普",
                "vol": "年化波动",
                "gross": "平均收盘仓位",
                "worst": "最差日收益",
                "top1": "第一笔贡献占比",
                "top3": "前三笔贡献占比",
                "switch_buys": "同步换入数",
                "extended": "续持侧晚数",
                "still_held": "期末持仓数",
            },
        ),
    }


def clean(buf):
    return buf.replace(b"\r\n", b"\n")


def manifest():
    names = [
        *ROOT.glob("*.py"),
        *ROOT.glob("*.md"),
        *ROOT.glob("*.csv"),
        *storage.SAVED.glob("*/manifest.json"),
    ]
    return {
        p.relative_to(ROOT).as_posix(): sha256(clean(p.read_bytes())).hexdigest()
        for p in sorted(names)
    }


def audit():
    df = tables.data
    for section in ("performance", "pressure"):
        x = df(section, "cut")
        assert (x.cuts.sum(), x.rows.sum()) == (20145, 7470360)
        assert (
            df(section, "account" if section == "performance" else "independent")
            .delta.abs()
            .max()
            < 1.0e-10
        )
    t = storage.get("upstream", "upstream")
    assert (len(t), t.features.min(), t.signal.sum()) == (887, 75, 134)
    assert t.day.iloc[0] == FIRST and t.day.iloc[-1] == inputs.END
    assert storage.get("integrity", "bench")["diff"].abs().max() < 1.0e-9
    z = df("performance", "summary")
    assert set(z.tag) == set(tables.ALL)
    assert not z[~z.tag.isin(inputs.OLD)].switches.any()
    main = z[z["sample"].isin(["strict", "recent"])]
    assert main.loc[main.carry > 0, "tag"].tolist() == ["Peak", "Peak"]
    assert main.carry.sum() == 2
    deals = df("performance", "deals")
    open_deals = deals[deals["sample"].isin(["strict", "recent"]) & (deals.sell == 0)]
    assert (
        len(open_deals) == 2
        and open_deals.symbol.eq("000725.SZ").all()
        and open_deals.tag.eq("Peak").all()
    )
    raw = df("eras", "summary")
    v = raw[
        (raw.tag == "v4") & (raw["sample"] == "old_v4") & (raw.source == "old")
    ].iloc[0]
    assert (v.w, v.n, tables.pct(v.gain), tables.pct(v.dd)) == (
        74,
        107,
        "1282.80%",
        "11.50%",
    )
    for b, scope in ((FIRST, "strict"), (DIRECT, "recent")):
        y = z[z["sample"] == scope].set_index("tag")
        q = df("pressure", "scenes")
        q = q[(q.scenario == "matched") & (q.start == b)].set_index("tag")
        for col in ("gain", "dd", "win", "n", "sharpe"):
            np.testing.assert_allclose(q.loc[y.index][col], y[col], rtol=0, atol=1.0e-9)
        evidence = df("execution", "proof")
        evidence = evidence[evidence["sample"] == scope].set_index("tag")
        assert evidence.no_minute.sum() == 0
        assert evidence.loc[["GH40", "GH45"], "post_gap"].sum() == 0
        late = df("execution", "evidence")
        gap = (
            late[(late["sample"] == scope) & (late.day >= DIRECT) & (late.gap > 0)]
            .groupby("tag")
            .size()
        )
        np.testing.assert_array_equal(
            evidence.post_gap, gap.reindex(evidence.index, fill_value=0)
        )
        marks = storage.get("bounds", "summary")
        checks = marks[(marks.bound == "post") & (marks.start == b)].set_index("tag")
        for old in [*inputs.OLD, "GH40", "GH45"]:
            assert checks.loc[old, "adjustments"] == evidence.loc[old, "post_gap"]
        for k in ("GH40", "GH45"):
            x = evidence.loc[k]
            if b == DIRECT:
                assert (
                    x.entries,
                    x.all_direct,
                    x.zero_direct,
                    x.tickets,
                    x.auction,
                ) == (24, 17, 7, 107, 76)
            s = storage.get("effects", "summary")
            u = s[(s.start == b) & (s.tag == k) & (s.change == "renew")].iloc[0]
            assert abs(u.with_policy - y.loc[k].gain) < 1.0e-9
            assert (y.loc[k].w, y.loc[k].n) == ((37, 52) if b == FIRST else (20, 24))
        x = storage.get("misspair", "relative")
        x = x[(x.start == b) & (x.tag == "GH45") & (x.baseline == "L45_U")].sort_values(
            "degree"
        )
        assert x.cases.to_list() == (
            [134, 8911, 392084] if b == FIRST else [66, 2145, 45760]
        )
        if b == DIRECT:
            assert x.above.min() == 1.0
    for source in ("attribution", "effects"):
        signal = storage.get(source, "signals")
        keys = ["tag", "start", "change"]
        detail = signal.groupby(keys).marginal.sum()
        summary = storage.get(source, "summary").set_index(keys).delta
        np.testing.assert_allclose(
            detail, summary.loc[detail.index], rtol=0, atol=1.0e-8
        )
    ledger = storage.get("budget", "shifts")
    single = ledger[
        (ledger.tag == "GH45")
        & (ledger.start == DIRECT)
        & (ledger["shift"] == 1)
        & (ledger.source == "allocation")
    ].iloc[0]
    assert str(single.signals) == "20250901" and abs(single.gap + 0.475614) < 1.0e-5
    crossings = storage.get("independent", "crossings")
    z = crossings[crossings.symbol == "601579.SH"]
    assert z.time.to_list() == list(range(931, 937)) and z.quote.eq(1597).all()
    selected = storage.get("secondary", "leaders")
    for g, row in (("soft", 30894), ("all", 30898)):
        x = selected[(selected.group == g) & (selected["rank"] == 1)].iloc[0]
        assert x.row == row and x.leader == "G45" and x.brk == "H45"


def verify():
    inputs.check()
    outputs = sorted(p.name for p in storage.SAVED.iterdir())
    assert outputs == sorted([*PHASES, *TRIALS])
    size = np.sum([storage.verify(name) for name in outputs], axis=0)
    pinned = json.loads((ROOT / "checksums.json").read_bytes())
    current = manifest()
    assert current == pinned, sorted(
        k for k in set(current) | set(pinned) if current.get(k) != pinned.get(k)
    )
    audit()
    for name, content in articles().items():
        assert clean((ROOT / name).read_bytes()) == content.encode("utf-8"), name
    for doc in ROOT.glob("*.md"):
        text = doc.read_text(encoding="utf8")
        for link in re.findall(r"\]\(([^)]+)\)", text):
            if not link.startswith("https://"):
                assert (doc.parent / link.split("#")[0]).exists(), (doc.name, link)
    print(
        "校验通过",
        len(PHASES),
        "个复算阶段",
        len(TRIALS),
        "个初试归档",
        int(size[0]),
        "张表",
        int(size[1]),
        "行",
    )
