"""仅把暂停时已完成的独立账本汇成阶段读物。无行情请求、选股、委托或新回测。"""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "artifacts/p01_business_replacement_20261215"
BASE = OUT / "discovery/reviewed/gross/strict/guarded"
HISTORY = BASE / "relearn/tapes/decisions/witness/history"
ANCHORS = HISTORY / "anchors/accounts"
AUDIT = ANCHORS / "audit/base"
YEAR = range(2022, 2027)
NAMES = {
    "online": "线上 P01",
    "recent_priority": "仅替换分类",
    "A21774": "X66_1_0",
    "A21337": "A21337",
}
WINDOW_END = "20261204"
FILES = [
    (BASE / "fixed", "accounts.parquet", "orders.parquet", "controls.csv", ["online"]),
    (
        BASE / "historical_groups",
        "daily.parquet",
        "orders.parquet",
        "comparison.csv",
        ["recent_priority"],
    ),
    (
        AUDIT,
        "daily.parquet",
        "all.parquet",
        ANCHORS / "source/base/base/performance.csv",
        ["A21774", "A21337"],
    ),
]


def check(condition, why):
    if not condition:
        raise ValueError(why)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def numbers(daily, orders):
    """退出日确认胜负。未平仓只通过已有日净值计入收益和回撤。"""
    closed = orders[orders.exit.ne("")]
    fills = orders[orders.entry.ne("")]
    check(daily.day.is_monotonic_increasing and daily.day.is_unique, "账本日期错序")
    check(
        daily.day.iloc[-1] == WINDOW_END and np.isclose(daily.nav.iloc[0], 1),
        "区间边界不符",
    )
    check(
        (fills.signal < fills.entry).all() and (closed.entry < closed.exit).all(),
        "次日买入或 T+1 错误",
    )
    check(
        len(fills) == daily.buys.sum() and len(closed) == daily.sells.sum(),
        "资金账和逐笔账不符",
    )
    check(0 < len(closed) and closed.net.notna().all(), "平仓记录不完整")
    n = len(closed)
    w = int(closed.net.gt(1e-12).sum())
    nav = daily.nav
    return dict(
        n=n,
        w=w,
        win=w / n,
        equity=float(nav.iloc[-1]),
        dd=float((1 - nav / nav.cummax()).max()),
    )


def sources():
    reports = []
    traces = []
    books = []
    paths = [
        AUDIT / "citations.csv",
        AUDIT / "sources.json",
        OUT / "concept_audit.csv",
        OUT / "concepts.csv",
    ]
    # 从独立账本重建报表，绝不从尚未合并的 GPU 分片读取候选。
    for folder, dn, tn, sn, methods in FILES:
        src = [folder / k for k in [dn, tn, sn]]
        paths.extend(src)
        subset = [("algo", "in", methods)]
        d = pd.read_parquet(src[0], filters=subset)
        t = pd.read_parquet(src[1], filters=subset)
        capture = pd.read_csv(src[2])
        for a in methods:
            for year in YEAR:
                nav = d[(d.algo == a) & (d.begin == year)].copy().reset_index(drop=True)
                tx = t[(t.algo == a) & (t.begin == year)].copy().reset_index(drop=True)
                stats = numbers(nav, tx)
                rec = capture[(capture.algo == a) & (capture.begin == year)]
                check(
                    len(rec) == 1
                    and all(
                        np.isclose(val, rec.iloc[0][key], atol=1e-10, rtol=1e-10)
                        for key, val in stats.items()
                    ),
                    f"指标差异 {a} {year}",
                )
                reports.append(
                    dict(
                        id=a,
                        name=NAMES[a],
                        start=year,
                        through=WINDOW_END,
                        plans=len(tx),
                        **stats,
                    )
                )
                traces.append(nav[["day", "nav", "algo", "begin"]])
                books.append(
                    tx[
                        [
                            "begin",
                            "algo",
                            "signal",
                            "code",
                            "concept",
                            "entry",
                            "exit_signal",
                            "exit",
                            "reason",
                            "net",
                            "verified",
                            "clear",
                            "sale_id",
                            "buy",
                            "sell",
                        ]
                    ]
                )
    overview = pd.DataFrame(reports)
    daily = pd.concat(traces, ignore_index=True)
    orders = pd.concat(books, ignore_index=True)
    check(
        digest(paths[0]) == json.loads(paths[1].read_bytes())["sha"], "证据引用已变化"
    )
    ev = pd.read_csv(
        paths[0],
        dtype={"signal": str, "actual_date": str, "period": str},
        keep_default_na=False,
    )
    check(
        (ev.signal > ev.actual_date).all() and ev[ev.verified].amount_confirmed.all(),
        "财报证据日期或金额无效",
    )
    orders = orders.merge(
        ev[
            [
                "signal",
                "code",
                "concept",
                "actual_date",
                "confirmed",
                "peer1",
                "peer2",
                "item",
                "ratio",
                "link",
            ]
        ],
        on=["signal", "code", "concept"],
        how="left",
        validate="many_to_one",
    )
    # 同群优先时，年报链接仅供复查。它并不表示报告直接支持该概念。
    orders["basis"] = np.select(
        [
            orders.algo.eq("online"),
            orders.verified & orders.clear,
            orders.verified,
            orders.clear,
        ],
        ["原分类", "财报及强同群", "财报及同群", "强同群优先"],
        default="待核",
    )
    orders.loc[
        ~orders.algo.isin(["A21774", "A21337"]),
        ["actual_date", "confirmed", "peer1", "peer2", "item", "ratio", "link"],
    ] = None
    orders.loc[~orders.verified, ["item", "ratio"]] = None
    orders.loc[orders.algo.eq("online"), "concept"] = ""
    orders.loc[orders.entry.eq(""), "reason"] = "未成交"
    orders.loc[orders.entry.ne("") & orders.exit.eq(""), "reason"] = "期末持有"
    orders.loc[orders.entry.eq(""), "buy"] = np.nan
    orders.loc[orders.exit.eq(""), "sell"] = np.nan
    orders.loc[~orders.verified, "link"] = None
    check(
        orders[orders.algo.isin(["A21774", "A21337"]) & orders.entry.ne("")]
        .confirmed.notna()
        .all(),
        "缺少同群确认",
    )
    return overview, daily, orders, paths


ORDER_LABELS = {
    "begin": "年初起点",
    "algo": "策略",
    "signal": "收盘信号",
    "code": "证券代码",
    "concept": "锁定概念",
    "entry": "实际买入",
    "exit_signal": "退出信号",
    "exit": "实际卖出",
    "reason": "退出或状态",
    "net": "单笔收益率_小数",
    "buy": "回放买价",
    "sell": "回放卖价",
    "basis": "归属依据",
    "confirmed": "波段确认日",
    "peer1": "同群一",
    "peer2": "同群二",
    "actual_date": "核查报告披露日",
    "item": "直接收入分项",
    "ratio": "直接收入占比_小数",
    "link": "直接证据链接",
}


def assemble(overview, daily, orders):
    payload = {}
    for year in YEAR:
        lines = daily[daily.begin == year].pivot(
            index="day", columns="algo", values="nav"
        )[list(NAMES)]
        check(not lines.isna().any().any(), "策略日期不齐")
        data = (
            overview[overview.start == year]
            .set_index("id")
            .loc[list(NAMES)]
            .reset_index()
        )
        tx = orders.loc[
            orders.begin.eq(year),
            [
                "algo",
                "signal",
                "code",
                "concept",
                "entry",
                "exit",
                "reason",
                "net",
                "basis",
            ],
        ]
        payload[year] = dict(
            days=list(lines.index),
            curves=lines.to_numpy().T.round(9).tolist(),
            metrics=data.to_dict("records"),
            tx=json.loads(
                tx.to_json(orient="values", force_ascii=False, double_precision=9)
            ),
        )
    return payload


def main():
    report, daily, orders, paths = sources()
    template = Path(__file__).with_name("stage_report.html")
    payload = json.dumps(
        assemble(report, daily, orders),
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    html = template.read_text(encoding="utf-8").replace(
        "__PHASE_DATA__", payload.replace("<", r"\u003c")
    )
    out = OUT / "stage"
    out.mkdir(exist_ok=True, parents=True)
    (out / "index.html").write_text(html, encoding="utf-8")
    short = report.copy()
    short["equity"] = short.equity - 1
    short.rename(
        columns=dict(
            id="编号",
            name="方案",
            start="年初起点",
            through="截止日",
            plans="拟单",
            n="平仓",
            w="盈利",
            win="胜率_小数",
            equity="累计收益率_小数",
            dd="最大回撤_小数",
        )
    ).to_csv(out / "summary.csv", encoding="utf-8-sig", index=False)
    daily.rename(
        columns=dict(day="收盘日", algo="策略", begin="年初起点", nav="复投净值")
    ).to_csv(out / "daily.csv", encoding="utf-8-sig", index=False)
    orders[list(ORDER_LABELS)].rename(columns=ORDER_LABELS).to_csv(
        out / "orders.csv", encoding="utf-8-sig", index=False
    )
    info = dict(
        through=WINDOW_END,
        status="暂停",
        inputs={str(p.relative_to(OUT).as_posix()): digest(p) for p in paths},
        report={p.name: digest(p) for p in [Path(__file__), template]},
        files={
            p: digest(out / p)
            for p in ("index.html", "summary.csv", "daily.csv", "orders.csv")
        },
    )
    (out / "manifest.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(out, len(report), len(daily), len(orders))


if __name__ == "__main__":
    main()
