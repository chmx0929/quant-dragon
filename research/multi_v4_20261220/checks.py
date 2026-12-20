"""独立从落盘表校验口径并生成 Markdown。读取证据，不会覆盖表格或接受不一致的结果。"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
G = 20230410
MAIN = 20200101
R = 20250116
BASE = ("v4", "S", "D2", "W", "A", "Safety")
DUAL = "MixAll+MixSolo"
AMT = "joint_Protect+MixSolo"
COLD = "frozenS+frozenK"
ROLL = "RollTrainS+RollTrainK"
OTHER = (
    "Pair",
    "Half",
    "Triple",
    "Four",
    "Rank2",
    "MixSolo",
    "MixTogether",
    "MixAll",
    "MixBestVol",
    "MixDelta",
    "MixRich",
)
FAMILY = (
    DUAL,
    AMT,
    "S+W",
    "D2+W",
    "MixDelta+MixSolo",
    "NoSide",
    "NoFactors",
    "Capped",
    "SK50",
    "SW50",
    "DW50",
)
MOVING = ("WalkMulti", "WalkActive", "RollSolo", "RollTogether", COLD, ROLL)
COR = (
    "S20+WK14",
    "S20+W",
    "S+WK14",
    "PeakSR",
    "PeakGain",
    "NextSR",
    "FaultAbsolute",
    "FaultEdge",
    "EarlyAbsolute",
    "EarlyEdge",
    "WalkAbsolute",
    "WalkEdge",
)
LABELS = {
    "PeakSR": "原网格夏普高点",
    "S20+WK14": "S 20 日与 W14",
    "S20+W": "S 20 日与 W",
    "S+WK14": "原 S 与 W14",
    "Without_FaultEdge": "仅原 S",
    "Without_FaultAbsolute": "仅 W14",
    "PeakGain": "原网格收益高点",
    "NextSR": "联动夏普高点",
    "FaultAbsolute": "K 60 日双仓",
    "FaultEdge": "S 20 日双仓",
    "EarlyAbsolute": "冻结绝对分",
    "EarlyEdge": "冻结相对增量",
    "WalkAbsolute": "滚动绝对分",
    "WalkEdge": "滚动相对增量",
    "AmountMix": "量能组合",
    "NoFactors50": "去因子各限 50%",
    "SK50NoSide": "S 与 K 简化去次仓",
    "SW50NoSide": "S 与 W 简化去次仓",
    "DW50NoSide": "D2 与 W 简化去次仓",
    "v4": "线上 v4",
    "S": "原 S",
    "Safety": "成交压力优选",
    "Pair": "D2 普通双仓",
    "Half": "D2 放宽总额",
    "Triple": "三仓",
    "Four": "四仓",
    "Rank2": "D2 同晚前二 75/25",
    "MixSolo": "K 成交额单仓",
    "MixTogether": "K 小额双仓",
    "MixAll": "S 跳空双仓",
    "MixBestVol": "K 低相关双仓",
    "MixDelta": "S 与 K 补充仓",
    "MixRich": "联动收益高点",
    DUAL: "均衡组合",
    AMT: "量能组合",
    "MixDelta+MixSolo": "跨门组合",
    "NoSide": "均衡去补充仓",
    "NoFactors": "均衡去两项调节",
    "Capped": "均衡各限 50%",
    "SK50": "S 与 K 简化",
    "SW50": "S 与 W 简化",
    "DW50": "D2 与 W 简化",
    "WalkMulti": "主网格滚动多仓",
    "WalkActive": "滚动实质多仓",
    "RollSolo": "联动滚动单仓",
    "RollTogether": "联动滚动双仓",
    COLD: "早期冻结组合",
    ROLL: "逐年重选组合",
}
LINKS = "[研究结论](README.md) · [交易和选参](METHOD.md) · [风险和成交](EVIDENCE.md) · [复现](REPRODUCE.md) · [历史数据限制](../../docs/A21337_VALIDATION.md)"


def info(folder):
    return json.loads((ROOT / folder / "manifest.json").read_bytes())


@lru_cache(None)
def frame(key):
    for name in ("results", "extra", "correlation"):
        rows = info(name)
        path = ROOT / name
        file = key + ".csv"
        if file not in rows:
            continue
        item = rows[file]
        if item["place"] == ".":
            data = (path / file).read_bytes()
        else:
            with ZipFile(path / item["place"]) as z:
                data = z.read(file)
        assert sha256(data).hexdigest() == item["sha256"]
        df = pd.read_csv(BytesIO(data))
        assert len(df) == item["rows"]
        return df
    raise KeyError(key)


def manifest(folder):
    root = ROOT / folder
    entries = info(folder)
    names = {x.name for x in root.iterdir()}
    zipped = [k for k, v in entries.items() if v["place"] == "detail.zip"]
    assert names == (set(entries) - set(zipped)) | {"manifest.json", "detail.zip"}
    with ZipFile(root / "detail.zip") as data:
        assert data.namelist() == sorted(zipped)
        for k, v in entries.items():
            raw = data.read(k) if k in zipped else (root / k).read_bytes()
            assert (
                sha256(raw).hexdigest() == v["sha256"]
                and raw.count(b"\n") == v["rows"] + 1
            ), k
    print(
        folder,
        len(entries),
        "表",
        sum(m["rows"] for m in entries.values()),
        "行，清单和原文一致。",
    )


@lru_cache(None)
def union():
    parts = []
    x = frame("annual")
    parts.append(x[x.tag.isin(BASE + OTHER + MOVING)])
    y = frame("duo")
    parts.append(y[y.reset & y.part.eq(0.5) & y.tag.isin(FAMILY)])
    z = frame("cuts")
    parts.append(z[z.tag.isin([COLD, ROLL])])
    a = frame("lean")
    parts.append(
        a[a.tag.isin(FAMILY) & (~a.tag.isin([DUAL, AMT]) | a.origin.eq(20110101))]
    )
    b = frame("second")
    parts.append(b[b.tag.eq("D2") & b.rate.eq(0.25)].assign(tag="Rank2"))
    parts.append(frame("cor_annual"))
    cp = frame("cor_pair")
    parts.append(cp[cp.tag != "S+W"])
    out = pd.concat(parts, ignore_index=True)
    out = out[out["mode"].isin(["matched", "direct"])]
    assert not out.duplicated(["origin", "mode", "tag", "year"]).any()
    return out


def select(origin, pricing):
    f = union()
    return f[(f.origin == origin) & (f["mode"] == pricing)]


def pct(z, sign=False):
    if not np.isfinite(z):
        return "—"
    return f"{z * 100:+.2f}" if sign else f"{z * 100:.2f}"


def triple(x):
    return " / ".join([pct(x.win), pct(x.gain, True), pct(x.dd)])


def label(k):
    return LABELS.get(k, k)


def annual(rows, origin, mode, tags):
    section = select(origin, mode)
    yy = sorted(y for y in section.year.unique() if y)
    rows.append("| 方案 | " + " | ".join(str(y) for y in yy) + " | 全段 | 胜笔/平仓 |")
    rows.append("|---|" + "---:|" * (len(yy) + 2))
    for tag in tags:
        u = section[section.tag.eq(tag)].set_index("year")
        assert set(u.index) == {0, *yy}, (tag, origin)
        data = [triple(u.loc[y]) for y in yy + [0]]
        rows.append(
            "| "
            + label(tag)
            + " | "
            + " | ".join(data)
            + f" | {int(u.loc[0, 'w'])}/{int(u.loc[0, 'n'])} |"
        )
    rows.append("")


def render():
    items = [
        "# 年度表现与单位风险收益",
        "",
        LINKS,
        "",
        "所有数字均为历史模拟。每格依次为 **平仓胜率 / 该年累计收益率 / 最大收盘回撤**，单位为 %。全段按净值复利，最大回撤跨年计峰。年度收益与回撤从上年最后一个收盘净值起算，跨年不清仓、不清历史。交易归入最终卖出年，未平仓只计入净值。同日同股分两侧买入按实际成本合并。",
        "",
        "2023 年注册制后从 4 月 10 日开始，直接证据期从 2025 年 1 月 16 日开始。2026 年截止 12 月 4 日。不同起点分别空仓启动。早期另用独立样本截至 2016 年 12 月 30 日。各段重叠，不能当作独立验证。",
        "",
        "## 注册制后，六个基准和多仓方案",
        "",
    ]
    annual(items, G, "matched", BASE + OTHER + FAMILY)
    items += [
        "## 注册制后，过去窗口选参",
        "",
        "每次重选只影响新订单，旧仓沿用信号日参数。此前已查看过历史，以下仅检查时间顺序。",
        "",
    ]
    annual(items, G, "matched", BASE + MOVING + (DUAL,))
    items += [
        "## 低相关补充仓和非稳健极值",
        "",
        "这些是追加反证，S 20 日与 K 60 日分别按最差增量与最差绝对分选取。比较规则、最差漏单、冻结和滚动见[新增检验](CORRELATION.md)。极值只描述历史。",
        "",
    ]
    annual(items, G, "matched", BASE + COR + (DUAL,))
    items += [
        "## 注册制后，停用早期开盘代理",
        "",
        "缺直接证明的成交取日内不利边界。与另起一个更短的直接证据账户是两种不同的问题。",
        "",
    ]
    annual(items, G, "direct", BASE + OTHER + FAMILY + MOVING + COR)
    items += [
        "## 2020 年起连续运行",
        "",
        "这里的 2023 年包括全年。持仓、分支最近平仓记录及现金均承接上年。",
        "",
    ]
    annual(items, MAIN, "matched", BASE + OTHER + FAMILY + COR[:-2])
    items += ["## 2020 年起，停用早期开盘代理", ""]
    annual(
        items,
        MAIN,
        "direct",
        BASE + ("MixTogether", "MixBestVol", "MixAll", DUAL, AMT, "NoSide", "SK50"),
    )
    items += ["## 直接证据期独立启动", ""]
    annual(items, R, "matched", BASE + OTHER + FAMILY + COR)
    items += [
        "## 早期历史压力",
        "",
        "配对使用同一规则复建。早期数据缺项更多，历史高板和公告口径也存在重建限制。",
        "",
    ]
    # 补入旧年度组合，不拿后见的年度重选回填。
    for mode, title in (("matched", "含早期开盘代理"), ("direct", "关闭早期开盘代理")):
        items += ["### " + title, ""]
        annual(
            items,
            20110101,
            mode,
            BASE + ("MixAll", "MixSolo", "MixTogether", "MixBestVol", DUAL, "SK50"),
        )
    items += [
        "## 注册制后风险指标",
        "",
        "242 日年化，简单日收益计样本波动，零利率。下行波动取日负收益平方均值的平方根并年化，包含现金日。卡玛为年化复利除以全段收盘最大回撤。平均投入按每个收盘的股票市值占总净值计算，多股日按不同证券计。",
        "",
        "| 方案 | 年化复利 % | 波动 % | 夏普 | 下行波动 % | 索提诺 | 卡玛 | 平均投入 % | 多股日 | 同时最多 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    sec = select(G, "matched")
    for tag in BASE + OTHER + FAMILY + MOVING + COR:
        r = sec[sec.tag.eq(tag) & sec.year.eq(0)].iloc[0]
        items.append(
            f"| {label(tag)} | {pct(r.yearly, True)} | {pct(r.vol)} | {r.sharpe:.3f} | {pct(r.downside)} | {r.sortino:.3f} | {r.calmar:.2f} | {pct(r.mean_gross)} | {int(r.multi)} | {int(r.max_held)} |"
        )
    items += [
        "",
        "## 保留原成交后，把年化波动压到 15%",
        "",
        "每次组合空仓后留一部分现金，其余资金照原路径操作。留现金比例用已见全段校准，仅作归因。原波动更低时不放大。胜率与成交不变。",
        "",
        "| 方案 | 可用本金 % | 收益 % | 回撤 % | 波动 % | 夏普 | 卡玛 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    equal = frame("cor_neutral")
    extra = equal[equal.tag.isin(COR + ("Without_FaultEdge", "Without_FaultAbsolute"))]
    for r in (
        pd.concat([frame("idle_cash"), extra], ignore_index=True)
        .query("year == 0")
        .itertuples()
    ):
        items.append(
            f"| {label(r.tag)} | {pct(r.part)} | {pct(r.gain, True)} | {pct(r.dd)} | {pct(r.vol)} | {r.sharpe:.3f} | {r.calmar:.2f} |"
        )
    items += [
        "",
        "## 文件标签",
        "",
        " · ".join(
            f"{label(tag)} `{tag}`" for tag in BASE + OTHER + FAMILY + MOVING + COR
        ),
        "",
        "对应原表见 [单一账户](results/annual.csv)、[双账户](results/duo.csv)、[删减与滚动](results/cuts.csv)、[简化组合](extra/lean.csv)、[只留现金](extra/idle_cash.csv)、[低相关候选](correlation/cor_annual.csv)、[固定配对](correlation/cor_pair.csv)。主表的双账户取 part=0.5 且 reset=True，同晚前二取第二名份额 0.25。",
    ]
    return "\n".join(items) + "\n"


def verify_metrics():
    x = union()
    for _, v in x.groupby(["tag", "origin", "mode"]):
        r = v[v.year == 0].iloc[0]
        z = v[v.year > 0]
        assert r.n == z.n.sum() and r.w == z.w.sum() and r.days == z.days.sum()
        assert r.dd + 1e-10 >= z.dd.max()
        np.testing.assert_allclose((1 + z.gain).prod(), 1 + r.gain, atol=1e-9)
    for key in ("duo_ledger", "cut_ledger", "lean_days", "cor_ledger", "cor_pair_days"):
        for name, v in frame(key).groupby("tag"):
            assert v.day.is_monotonic_increasing and v.day.is_unique and len(v) == 887
            assert v.cash.min() >= -1e-10 and (v.cash <= v.nav + 1e-10).all()
            assert ((v.bought - v.sold).cumsum() == v.held).all()
            if "used" in v:
                assert (v.used <= v.cash.shift(fill_value=1) + 1e-9).all()
                np.testing.assert_allclose(
                    v.cash, 1 + (v.release - v.used).cumsum(), atol=1e-9
                )
            if name in set(x.tag):
                h = select(G, "matched")
                r = h[h.tag.eq(name) & h.year.eq(0)].iloc[0]
                y = v.nav / v.nav.shift(fill_value=1) - 1
                np.testing.assert_allclose(
                    [
                        v.nav.iloc[-1] - 1,
                        1 - (v.nav / v.nav.cummax().clip(lower=1)).min(),
                        y.mean() / y.std() * np.sqrt(242),
                        v.sold.sum(),
                        v.won.sum(),
                    ],
                    [r.gain, r.dd, r.sharpe, r.n, r.w],
                    atol=1e-9,
                )
    legs = frame("order_legs")
    assert (legs.signal < legs.buy).all() and (legs.buy < legs.sell).all()
    assert (legs.paid <= legs.bid).all() and (legs.exit_price >= legs.ask).all()
    assert len(legs) == 116 and len(legs.groupby(["buy", "symbol"])) == 72
    pnl = legs.groupby(["buy", "symbol"])[["proceeds", "cost_amount"]].sum()
    assert (pnl.proceeds / pnl.cost_amount > 1 + 1e-11).sum() == 53
    assert len(frame("prior")) == 276 and frame("prior").max_error.max() < 1e-9
    assert (
        frame("prefixes").max_diff.max() == 0
        and frame("training").rows.sum() == 19540170
    )
    assert frame("multiple").variants.eq(2178018).all()
    assert len(frame("subsets")) == 8192
    assert frame("cor_checks").max_diff.max() < 1e-9
    assert len(frame("cor_grid")) == 4 * 18944
    assert frame("cor_picks").shape[0] == 8
    for k, z in frame("subsets").groupby("channel"):
        d = frame("incremental").query("channel==@k")
        for m in ("dd", "sharpe", "log"):
            assert abs(d[m].sum() - z[m].iloc[-1] + z[m].iloc[0]) < 1e-9
    assert len(frame("random")) == 259 and frame("random").error.max() < 1e-9


def table(name, head):
    lines = (ROOT / (name + ".md")).read_text(encoding="utf-8").splitlines()
    start = next(i for i, k in enumerate(lines) if k.startswith(head)) + 2
    entries = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        entries.append(
            [x.strip().replace("**", "") for x in line.strip("|").split("|")]
        )
    return entries


def key_tables():
    """既检查自动年度表，也检查手写正文中会被直接用来做判断的数值表。"""

    h = select(G, "matched")
    names = {label(tag): tag for tag in h.tag.unique()}
    names.update({"v4": "v4", "去掉补充仓": "NoSide"})
    for row in table("README", "| 方案 | 胜笔/平仓 |"):
        tag = names[row[0]]
        r = h[h.year.eq(0) & h.tag.eq(tag)].iloc[0]
        assert row[1:] == [
            f"{int(r.w)}/{int(r.n)}",
            pct(r.win) + "%",
            pct(r.gain, True) + "%",
            pct(r.dd) + "%",
            pct(r.vol) + "%",
            f"{r.sharpe:.3f}",
            str(int(r.multi)),
        ], (row, tag)
    cases = frame("stress")
    cases = pd.concat(
        [cases[cases.origin.eq(G)], frame("duo_stress")], ignore_index=True
    )
    for row in table("EVIDENCE", "| 方案 | 主估价 |"):
        tag = names[row[0]]
        compare = cases[cases.tag.eq(tag)].set_index("mode")
        for m, col in zip(
            ("matched", "direct", "five", "eight", "late", "joint"),
            row[1:],
            strict=True,
        ):
            r = compare.loc[m]
            assert col == pct(r.gain) + " / " + pct(r.dd), (col, tag, m)
    for row in table("EVIDENCE", "| 账户 | 头三笔净对数占比"):
        k = names[row[0]]
        if "+" in k:
            tab = frame("duo_drop")
            r = tab[tab.tag.eq(k) & tab.top.eq(3) & tab.rule.eq("dates")].iloc[0]
            share = r.share
        else:
            tab = frame("removed")
            r = tab[
                tab.tag.eq(k) & tab.top.eq(3) & tab.rule.eq("day") & tab.group.eq("all")
            ].iloc[0]
            share = r.fixed_share
        assert row[1:] == [
            pct(share) + "%",
            pct(r.gain, True) + "%",
            pct(r.dd) + "%",
            f"{r.sharpe:.3f}",
        ], row
    for row, k in zip(
        table("CORRELATION", "| 方案 | 胜率 |"),
        (
            "S",
            "FaultEdge",
            "Without_FaultAbsolute",
            "FaultAbsolute",
            "WalkAbsolute",
            "Without_WalkAbsolute",
            "WalkEdge",
            "Without_WalkEdge",
        ),
        strict=True,
    ):
        r = h[h.tag.eq(k) & h.year.eq(0)].iloc[0]
        assert row[1:] == [
            pct(r.win) + "%",
            pct(r.gain, True) + "%",
            pct(r.dd) + "%",
            f"{r.sharpe:.3f}",
            str(int(r.extra)),
            str(int(r.multi)),
        ], row
    for k in ("cor_annual", "cor_pair"):
        r = frame(k)
        assert (r.n >= r.w).all() and not r.duplicated(
            ["origin", "tag", "mode", "year"]
        ).any()
    x = frame("cor_grid")
    assert int(x.outages.sum()) == 6271862
    counts = x[x.valid.eq(1) & x.edge.gt(0)].groupby("window").size().to_dict()
    assert counts == {"Reg": 342}


def check_report():
    from .reserve import render as render_reserve

    for folder in ("results", "extra", "correlation"):
        manifest(folder)
    verify_metrics()
    key_tables()
    assert (ROOT / "ANNUAL.md").read_text(encoding="utf-8") == render()
    assert (ROOT / "RESERVE.md").read_text(encoding="utf-8") == render_reserve()
    for file in ROOT.glob("*.md"):
        for value in re.findall(r"\]\(([^)]+)\)", file.read_text(encoding="utf-8")):
            if not value.startswith(("https://", "http://", "#")):
                assert (ROOT / value.split("#")[0]).is_file(), (file, value)
    for name in (
        "README",
        "METHOD",
        "EVIDENCE",
        "ANNUAL",
        "REPRODUCE",
        "HIGHS",
        "CORRELATION",
        "RESERVE",
    ):
        assert "A21337_VALIDATION.md" in (ROOT / (name + ".md")).read_text(
            encoding="utf-8"
        )
    print("资金、原有记录、年度复利、补充仓归因、历史留现及文档一致。")
