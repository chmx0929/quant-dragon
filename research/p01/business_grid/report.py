"""从已独立核验的结果构建项目内离线比较页。界面和数据嵌入单文件。"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from research.p01.roles.conditioned import NAMES

from . import (
    by_strategy as ds,
    champions,
    design,
    full_cross as fc,
    halt,
    search,
    summarize,
)
from .attribution import CORE
from .settings import OUT, COST, check, require

HERE = Path(__file__).parent
VARIANTS = {
    "online": "线上分类",
    "joint_fin": "财报主方案",
    "joint": "文本对照",
    "joint_fin_main": "只收主营收入",
    "joint_fin_two": "至少 2 名同概念同伴",
    "joint_fin_four": "至少 4 名同概念同伴",
    "joint_fin_peer": "同伴也有财报证据",
    "joint_fin_both": "财报再加公司文本",
    "joint_fin_role": "候选须有明确价格角色",
    "joint_fin_strict": "每日都需概念多头",
    "joint_fin_bull": "概念多头和低点",
    "joint_fin_fast": "短概念窗口",
    "joint_fin_slow": "长概念窗口",
    "joint_fin_250": "要求满 250 日",
    "joint_fin_vol": "指数自身成交量",
    "joint_fin_share05": "主营阈值 5%",
    "joint_fin_share20": "主营阈值 20%",
    "joint_fin_inside": "仅同概念成员判断强弱",
    "joint_fin_confirmed": "强弱仅看有财报的同伴",
    "joint_fin_inside_strong": "同概念群必须强",
    "joint_fin_confirmed_strong": "有财报的同概念群必须强",
    "joint_main": "文本只收主营",
    "joint_top2": "文本至少两概念通过",
    "joint_lead": "文本龙头另需价格角色",
}
for value in halt.ACTIVE:
    if value not in VARIANTS and value.startswith("joint_"):
        VARIANTS[value] = "文本 · " + VARIANTS[value.replace("joint_", "joint_fin_", 1)]
require(set(VARIANTS) == set(halt.ACTIVE), "缺少模式名")
CHOICES = {
    "fixed": "沿用线上参数",
    "train": "前段选参",
    "balanced": "均衡选参",
    "full": "全期最高",
    "risk": "限制回撤",
    "dominant": "三项达标",
}
METRICS = [
    "equity",
    "dd",
    "n",
    "w",
    "win",
    "drop3",
    "orders",
    "exposure",
    "missed",
    "delayed",
    "outstanding",
]


def frame(path, cols=None):
    data = pd.read_csv(path)
    return data if cols is None else data[cols]


def rows(data):
    return json.loads(
        data.to_json(orient="records", force_ascii=False, double_precision=10)
    )


def read(name, cols=None):
    return frame(OUT / (name + ".csv"), cols)


def group(name):
    return json.loads((OUT / (name + ".json")).read_bytes())


def orders(root, mode, choice):
    own = root / mode / choice / mode
    if mode == "online":
        q = frame(
            OUT / "online_orders.csv" if choice == "fixed" else own / "trades.csv"
        )
        keys = {
            "signal": "信号日",
            "code": "股票代码",
            "name": "信号日简称",
            "theme": "锁定行业",
            "entry": "买入日",
            "purchase": "买价",
            "exit_signal": "卖出信号",
            "exit": "卖出日",
            "sale": "卖价",
            "net": "净收益率",
            "status": "订单状态",
            "wave": "锁定波段",
            "strong": "同群强",
        }
        q = q[list(keys)].rename(columns=keys)
    else:
        q = frame(
            OUT / f"evidence_{mode}.csv" if choice == "fixed" else own / "evidence.csv"
        )
    return rows(q)


def cases(stage):
    root = champions.ROOT / stage
    table = frame(root / "parameters.csv")
    outcomes = frame(root / "transfer.csv")
    selection = {}
    b, s = design.grid("strategy")
    bi = np.flatnonzero((b == design.BUY0).all(axis=1))
    si = np.flatnonzero((s == design.SELL0).all(axis=1))
    require(len(bi) == len(si) == 1, "默认坐标未唯一命中")
    fixed = summarize.describe(
        pd.DataFrame([dict(stock_id=fc.DEFAULT, buy_id=bi.item(), sell_id=si.item())]),
        b,
        s,
    )
    keep = [*summarize.DIMS, *design.BUY_COLS, *design.SELL_COLS]
    base = read("stop_fixed").query("book=='base'").set_index("mode")
    nav = read("fixed_paths")
    for name in CHOICES:
        one = {}
        for mode in CORE:
            loc = root / mode / name / mode
            if name == "fixed":
                perf = read(mode + "_periods")
                paths = nav[mode].to_numpy()
                params = fixed
                summary = base.loc[[mode]]
            else:
                params = table[(table.choice == name) & (table.source == mode)]
                if params.empty:
                    continue
                summary = outcomes[
                    (outcomes.choice == name)
                    & (outcomes.source == mode)
                    & (outcomes["mode"] == mode)
                ]
                perf = frame(loc / "periods.csv")
                ticks = frame(loc / "nav.csv")
                require(nav.day.equals(ticks.day), "交易日未对齐")
                paths = ticks.nav.to_numpy()
            trans = orders(root, mode, name)
            require(
                len(paths) == 1192
                and len(summary) == 1
                and len(params) == 1
                and abs(paths[-1] - summary.equity.item()) < 1e-9
                and sum(o["净收益率"] is not None for o in trans) == summary.n.item(),
                "净值或订单不闭合",
            )
            one[mode] = dict(
                params=rows(params[keep])[0],
                nav=paths.round(9).tolist(),
                metrics={p["period"]: p for p in rows(perf[["period", *METRICS]])},
                stop=rows(
                    summary[
                        [
                            "stop_day",
                            "flat_day",
                            "limited_equity",
                            "limited_n",
                            "limited_dd",
                        ]
                    ]
                )[0],
                orders=trans,
            )
        if one:
            selection[name] = one
    return nav.day.tolist(), selection


def taxonomy():
    d = read("concept_audit")
    finance = pd.read_parquet(OUT / "financial_evidence.parquet")
    coverage = finance.groupby("k").code.nunique()
    kept = read("concepts")[["k", "name", "first", "last", "days", "seen_from"]].copy()
    kept["covered"] = kept.k.map(coverage).fillna(0).astype(int)
    d = d.merge(kept.drop(columns="k"), on="name", how="left", validate="one_to_one")
    require(
        len(d) == 388
        and (d.action == "保留").sum() == 323
        and (d.covered > 0).sum() == 186,
        "概念口径不符",
    )
    return rows(d)


def summaries(stage):
    q = read("stop_fixed")
    limits = read("capacity")
    execution = read("execution")
    library = group("dimensions")
    library["attached"] = NAMES
    library["sell"][23] = "普通卖点加参数化止盈止损"
    library["sell"][39] = "只查回撤与到期"
    active = "cross" if stage == "cross" else "grid"
    totals = []
    for m in CORE:
        if active == "cross":
            d = json.loads((ds.LAYERS / m / "summary.json").read_bytes())
            require(d["stocks"] == len(fc.STOCKS), "交叉未跑完")
            totals.append(
                dict(
                    mode=m,
                    nominal=d["total"],
                    evaluated=d["evaluated"],
                    dominant=d["counts"][0],
                    better=d["counts"][2],
                )
            )
        else:
            d = json.loads(
                (search.GRID / f"strategy_base_{m}" / "done.json").read_bytes()
            )
            totals.append(
                dict(
                    mode=m,
                    nominal=d["count"],
                    evaluated=d["evaluated"],
                    dominant=d["dominant"],
                    better=d["better"],
                )
            )
    return dict(
        variants=rows(
            q[
                [
                    "book",
                    "mode",
                    "equity",
                    "n",
                    "win",
                    "dd",
                    "stop_day",
                    "limited_equity",
                    "limited_n",
                ]
            ]
        ),
        capacity=rows(limits[(limits.model == "lot") & (limits.initial == 1.0e6)]),
        execution=rows(execution),
        cost=COST,
        axes=library,
        totals=totals,
        paired=rows(read("paired_totals")),
        matched=rows(read("attribution")),
        bridge=rows(read("joint_fin_account_bridge")),
        local=rows(
            read(f"evaluation/{stage}/local").query(
                "scope=='adjacent' and source==mode"
            )
        ),
        transfer=rows(
            read(f"evaluation/{stage}/transfer")[
                ["source", "mode", "choice", "equity", "dd", "win", "n", "later", "r26"]
            ]
        ),
        stages=rows(read("stages")),
        taxonomy=taxonomy(),
        fiscal=group("financial_coverage"),
        boot=rows(read("bootstrap")),
        risk=rows(read("risk_view/fixed")),
        walk=rows(
            pd.concat(
                [
                    read(f"walk/{name}/summary")
                    for name in ("standard", "announced", "prior")
                ]
            )
        ),
        robustness=rows(read(f"stability/{stage}/family_comparison")),
        multiple=rows(read(f"stability/{stage}/block_max")),
    )


def additions():
    """专项采用独立参数编号。尚未全部完成的扫描不读取分块结果。"""
    from . import proof_axes as ax, technical_forms

    fixed = read("proof_axes/fixed")
    require(
        len(fixed) == len(ax.definitions()) and fixed.slug.is_unique, "缺失业务条件"
    )
    fields = [
        *ax.KEYS,
        "slug",
        "equity",
        "dd",
        "n",
        "win",
        "leaders",
        "later",
        "r26",
        "limited_equity",
        "stop_day",
    ]
    suite = {}
    files = {
        "proof_axes/fixed.csv": "480 种业务判断",
        "integrated/orders.csv": "主营原文补证逐笔",
        "integrated/cpu_winners.csv": "补证买卖网格",
        "recent_signals.csv": "有成员凭证的近期信号",
        "technical/equality.csv": "突破形态对照",
        "technical/sampling.csv": "日线复算抽查",
    }
    for name, label, detail in (
        ("historical", "旧日线卖点", "historical_exits/winners.csv"),
        ("technical", "买入形态", "technical/best.csv"),
        ("internal", "规则内部阈值", "internal/winners.csv"),
    ):
        path = f"extra_transfer/{name}/transfer.csv"
        if not (OUT / path).exists():
            continue
        transfer = frame(OUT / path)
        spec = frame(OUT / detail)
        require(
            set(transfer.source) == set(transfer.target) == set(spec["mode"]),
            "专项迁移不全",
        )
        suite[name] = dict(title=label, data=rows(transfer), parameters=rows(spec))
        files[path] = label + "参数互换"
        files[detail] = label + "寻参结果"
    configurations = []
    if (ax.ROOT / "winners.csv").exists():
        states = read("proof_axes/winners")
        require(
            set(states[states.choice == "full"].slug) == set(fixed.slug),
            "业务寻参汇总不全",
        )
        states["win"] = states.w / states.n.replace(0, np.nan)
        configurations = rows(
            states[
                [f for f in fields if f != "leaders"] + ["choice", "buy_id", "sell_id"]
            ]
        )
        files["proof_axes/winners.csv"] = "业务条件重选参数"
        files["proof_axes/totals.csv"] = "业务条件网格核验"
    fused = read("integrated/fixed").assign(choice="fixed")
    periods = read("integrated/periods").set_index("period")
    fused["train"] = periods.loc["train", "equity"]
    fused["screen"] = periods.loc["through25", "equity"]
    all_fused = [fused, read("integrated/cpu_winners")]
    if (OUT / "integrated/gpu_winners.csv").exists():
        all_fused.append(read("integrated/gpu_winners").assign(expanded=True))
        files["integrated/gpu_winners.csv"] = "补证含个股条件"
    paths = []
    for scenario in ("standard", "announced", "prior", "cross_joint_fin"):
        filename = f"carry/{scenario}/summary.csv"
        if (OUT / filename).is_file():
            paths.append(frame(OUT / filename).assign(scenario=scenario))
            files[filename] = (
                "跨年持仓 · "
                + {
                    "standard": "原历史",
                    "announced": "当日公告",
                    "prior": "更早公告",
                    "cross_joint_fin": "含个股条件",
                }[scenario]
            )
    if (OUT / "paired_cross/joint_fin/totals.csv").is_file():
        paired = rows(read("paired_cross/joint_fin/totals"))
        files["paired_cross/joint_fin/strategies.csv"] = "含个股条件逐策略配对"
        files["paired_cross/joint_fin/totals.csv"] = "含个股条件全部配对"
    else:
        paired = []
    recent = read("recent_signals")
    return dict(
        carry=rows(pd.concat(paths, ignore_index=True)),
        pairedAll=paired,
        proofAxes=rows(fixed[fields]),
        proofChoice=configurations,
        fused=rows(pd.concat(all_fused, ignore_index=True)),
        suite=suite,
        formNames=technical_forms.LABELS,
        extraLinks=files,
        recent=rows(recent),
    )


def render(stage):
    check()
    dates, tracks = cases(stage)
    data = dict(
        days=dates,
        stage=stage,
        tracks=tracks,
        names=VARIANTS,
        choices=CHOICES,
        **summaries(stage),
        **additions(),
    )
    js = json.dumps(
        data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).replace("<", r"\u003C")
    template = (HERE / "view.html").read_text(encoding="utf8")
    rendered = (
        template.replace("/*SKIN*/", (HERE / "view.css").read_text(encoding="utf8"))
        .replace(
            "/*APP*/",
            (HERE / "view.js")
            .read_text(encoding="utf8")
            .replace("/*EXTRAS*/", (HERE / "appendix.js").read_text(encoding="utf8")),
        )
        .replace("/*DATA*/", js)
    )
    file = OUT / ("index.html" if stage == "cross" else "fixed.html")
    temp = file.with_suffix(".tmp")
    temp.write_text(rendered, encoding="utf8")
    temp.replace(file)
    print(file, file.stat().st_size, flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("stage", choices=("grid", "cross"))
    render(cli.parse_args().stage)


if __name__ == "__main__":
    main()
