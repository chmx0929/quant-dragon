"""P01 分清统一费率、现金逐手和旧档。由项目净值函数重建收盘曲线。"""

from __future__ import annotations

from config.fees import report_roundtrip_pct
from scripts.v7_nav import build_nav

from .model import Book, close, digest, load_json, local_cache, trade

MAIN = "reports/credibility_20261212"
FURTHER = "artifacts/further_20261212/p01"
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
TIMING = "docs/P01_TIMING.md"
PAPER = "docs/V7_STRATEGY.md"
HISTORY = "含事后成分或历史预热差异，只供审计旧研究，不能当作现行可交易收益。"
CAUTION = "2026 年参与选参。开盘满足条件即全额成交，未叠加实盘账户停机。"
EXIT = {
    "stock_dump": "放量下跌",
    "stock_break_ma5": "跌破 MA5",
    "sector_lost_bull_5_20_60": "板块多头失守",
    "stock_lost_bull_5_10_20": "个股多头失守",
    "max_hold": "期限",
    "trail_give": "高点回撤",
    "first_red": "首日浮亏",
    "sector_drop": "板块下跌",
    "market_break": "大盘破位",
    "sector_weak": "板块转弱",
    "stock_drop": "个股下跌",
    "sector_dump": "板块放量跌",
}


def reason(t):
    return " / ".join(EXIT.get(k, k) for k in t.get("exit_rules", [])) or t.get(
        "why", ""
    )


def ledger(report, days, fee):
    """价格来自内核的同一复权基准。避免从三位小数的毛收益倒算净收益。"""
    previous = dict(zip(days[1:], days[:-1]))
    rows = []
    for t in report["trades"] + report.get("open_positions", []):
        p = t["entry_px"]
        sold = t.get("x")
        factor = 1 - fee / 100
        net = (t["exit_px"] / p * factor - 1) * 100 if sold else None
        mark = None if sold else (t["mark_px"] / p * factor**0.5 - 1) * 100
        info = "卖出信号 " + t["exit_signal_date"] if t.get("exit_signal_date") else ""
        rows.append(
            trade(
                t["c"],
                t["d"],
                sold,
                net,
                t.get("sector"),
                previous.get(t["d"]),
                reason(t),
                p,
                t.get("exit_px"),
                info,
                mark,
                "09:30",
                t.get("exit_time", "") if sold else "",
            )
        )
    return rows


def metrics(x):
    return {
        key: x[k]
        for key, k in (("total", "net"), ("n", "n"), ("win", "win"), ("dd", "dd"))
        if k in x
    }


def rules(rotation, test="", cutoff=True):
    out = {
        "规则": "p01_net · 沪深主板非 ST",
        "成分": "逐日行业 · 概念及 ETF 截至 20:00" if cutoff else "按日已观测成分",
        "开仓": "允许同开盘换仓" if rotation else "收盘空仓才发买单",
        "市场": "涨停 ≥50 家 · 情绪 ≥40",
        "个股": "放量上穿 MA7 · 涨幅 >6%",
        "排序": "板块优先，再取板内涨幅最低",
        "成交": "次日开盘 · 高开 ≥9.5% 放弃",
        "卖点": "趋势失守等 · 回撤 5% · 满 3 日",
    }
    if test:
        out["试验变更"] = test
    if "3%" in test and "高开" in test:
        out["成交"] = "次日开盘 · 高开 ≥3% 放弃"
    return out


def cash_profile(book, name, prefix, original, double, test, doc):
    key = name + "_cash" + ("_double_slip" if double else "")
    file = f"{prefix}/{key}.json"
    data = load_json(file)
    orig = {
        (t["d"], t["c"]): t for t in original["trades"] + original["open_positions"]
    }
    rows = []
    for t in data["book"]:
        ref = orig[t["buy"], t["code"]]
        if t.get("sell") != ref.get("x"):
            raise ValueError("现金账户卖出日不符")
        rows.append(
            trade(
                t["code"],
                t["buy"],
                t.get("sell"),
                t.get("net_pct"),
                ref["sector"],
                t["signal"],
                reason(ref),
                t["open"],
                t.get("exit_open"),
                f"{t['shares']} 股 · 预留上限 {t['budget_cap']:g} · 余款 ¥{t['cash']:,.2f}",
                time="09:30",
                sold="09:30" if t.get("sell") else "",
            )
        )
    close(data["extra_slip"], 0.0015 if double else 0)
    title = "涨幅上限 · 4 万元" if test else "标准 · 4 万元"
    book.profile(
        "p01-" + key,
        "p01",
        title + (" · 双倍滑点" if double else ""),
        family="现金逐手",
        status="压力测试" if double else "探索" if test else "资金复核",
        cost="逐笔最低佣金 · 单边滑点 " + ("0.30%" if double else "0.15%"),
        note="事前按预算限价预留 100 股整数手，含余款。单笔按下单前账户现金计。"
        "跨分红按复权比值折算，原始成交价之比可能与净收益不同。" + CAUTION,
        rules={**rules(False, test), "初始资金": f"{data['initial']:,.0f} 元"},
        rows=rows,
        dates=list(data["equity"]),
        nav=[v / data["initial"] for v in data["equity"].values()],
        files=[
            file,
            f"{prefix}/{name}.json",
            doc,
            TIMING,
            "research/rebuild/p01_timing.py",
        ],
        expected=dict(
            total=data["net_pct"],
            n=data["trades"],
            win=data["win_pct"],
            dd=data["dd_pct"],
            open=data["open"],
        ),
        price="原始开盘价 · 单笔按账户收益计",
    )


def add(book: Book):
    market = local_cache(CACHE)
    references = load_json(FURTHER + "/comparison.json")
    experiments = [
        ("standard", "标准时点回放", MAIN, "summary", TIMING, "标准回放", "", False),
        ("rotation", "同开盘换仓", MAIN, "summary", TIMING, "撮合对照", "", True),
        (
            "no_limit",
            "信号涨幅封顶",
            FURTHER,
            "comparison",
            "artifacts/further_20261212/README.md",
            "探索",
            "信号日涨幅 ≤9.5%",
            False,
        ),
        (
            "no_limit_rotation",
            "涨幅封顶 · 同开盘换仓",
            FURTHER,
            "comparison",
            "artifacts/further_20261212/README.md",
            "探索",
            "信号日涨幅 ≤9.5%",
            True,
        ),
        (
            "upper_quartile",
            "收在日内上四分位",
            "reports/optimization_20261212/p01",
            "summary",
            "docs/OPTIMIZATION_20261212.md",
            "未通过",
            "收盘位置 ≥75%",
            True,
        ),
        (
            "index_ma7",
            "指数均线开仓过滤",
            "artifacts/optimization_20261212/p01",
            "summary",
            "artifacts/optimization_20261212/RESULTS.md",
            "探索",
            "上证收盘 ≥ 此前 MA7",
            True,
        ),
        (
            "first_red",
            "首日浮亏退出",
            "artifacts/optimization_20261212/p01",
            "summary",
            "artifacts/optimization_20261212/RESULTS.md",
            "探索",
            "买入日收盘浮亏追加卖点",
            True,
        ),
        (
            "gap3",
            "高开 3% 放弃",
            "reports/audit_20261212",
            "summary",
            "overview.md",
            "探索",
            "高开 ≥3% 放弃",
            True,
        ),
        (
            "tail0",
            "尾盘涨幅 ≤0%",
            "reports/audit_20261212",
            "summary",
            "overview.md",
            "探索",
            "尾盘 30 分钟涨幅 ≤0%",
            True,
        ),
    ]
    sha = digest(CACHE)
    for name, label, prefix, key, doc, status, test, rotation in experiments:
        file = f"{prefix}/{name}.json"
        source = f"{prefix}/{key}.json"
        report, summary = load_json(file), load_json(source)
        case = summary.get("cases", summary)[name]
        meta = report["meta"]
        if meta["prehistory"]["base_sha256"]["market"] != sha:
            raise ValueError(f"{file} 行情缓存指纹变更")
        if prefix in (MAIN, FURTHER) and (
            meta["observation_cutoff"] != "20:00:00"
            or (meta["rotation"] == "wait_for_cash") == rotation
        ):
            raise ValueError(f"{name} 时点或换仓口径变更")
        for double in [False, True] if name in references else [False]:
            fee = report_roundtrip_pct(report) + (0.30 if double else 0)
            curve = build_nav(
                report["trades"],
                market,
                start=meta["start"],
                end=meta["end"],
                cost_pct=fee,
                open_positions=report["open_positions"],
                curve_decimals=None,
            )
            expected = case["double_slip"] if double else case["periods"]["full"]
            book.profile(
                "p01-" + name + ("-double" if double else ""),
                "p01",
                label + (" · 双倍滑点" if double else ""),
                family="滑点压力"
                if double
                else "同开盘换仓"
                if rotation
                else "收盘空仓",
                status="压力测试" if double else status,
                cost=f"往返 {fee:.5f}% · 两边等比分摊",
                rules=rules(rotation, test, prefix in (MAIN, FURTHER)),
                note=(
                    "假设卖出释放的资金能立即按同一开盘价买入。"
                    if rotation
                    else "不预支次日的卖出款。"
                )
                + ("保留原成交，单边额外扣 0.15 个百分点。" if double else "")
                + CAUTION,
                files=[file, source, doc, PAPER, TIMING, "scripts/v7_nav.py", CACHE],
                dates=curve["days"],
                nav=curve["net_nav"],
                rows=ledger(report, curve["days"], fee),
                expected=metrics(expected),
                price="前复权成交价 · 信号日取买入前一交易日",
            )
        if name in ("standard", "no_limit"):
            for double in (False, True):
                cash_profile(book, name, prefix, report, double, test, doc)
    add_legacy(book, market)
    from .history import historical_v7

    historical_v7(book, market)


def add_legacy(book, market):
    """只对能用独立日净值摘要核对的旧档恢复曲线。其他 V7 扫描留在参数表。"""

    def archive(suffix, title, file, summary, expected, doc, rule, fee=None):
        result = load_json(file)
        if fee is None:
            fee = report_roundtrip_pct(result)
        curve = build_nav(
            result["trades"],
            market,
            start="20220104",
            end="20261204",
            open_positions=result.get("open_positions", []),
            cost_pct=fee,
            curve_decimals=None,
        )
        book.profile(
            "v7-" + suffix,
            "p01",
            title,
            family="历史审计",
            status="历史偏差",
            dates=curve["days"],
            nav=curve["net_nav"],
            rows=ledger(result, curve["days"], fee),
            cost=f"往返 {fee:.5f}%",
            rules=rule,
            note=HISTORY,
            files=[file, summary, doc, TIMING, CACHE],
            expected=expected,
            tol=0.0051,
            price="复权成交价 · 历史规则",
            archive=True,
        )

    frozen = MAIN + "/legacy_native.json"
    # v7_nav.json 是可覆盖工作文件，冻结档仅按 P01_TIMING 中的数值核对。
    archive(
        "frozen",
        "旧版冻结 · 事后名单",
        frozen,
        None,
        dict(n=156, total=8221.63, win=46.79, dd=36.18),
        TIMING,
        {
            "规则": "p01_net 冻结复现",
            "名单": "含事后成分",
            "预热": "旧版",
            "用途": "历史偏差对照",
        },
    )
    pit = "reports/v7_pit_history"
    summary = pit + "/summary.json"
    labels = {
        "end_industries": "期末行业",
        "daily_industries": "逐日行业",
        "end_proxies": "期末代理",
        "observed_all": "全已观测",
    }
    for key, case in load_json(summary)["results"].items():
        archive(
            "pit-" + key,
            "成分审计 · " + labels[key],
            f"{pit}/{key}.json",
            summary,
            dict(total=case["net"], dd=case["dd"], n=case["closed"], win=case["win"]),
            "docs/PIT_IMPACT_20261211.md",
            {"成员组": labels[key], "历史预热": "无 2021 年前置行情"},
        )
    folder = "reports/v7_ma_joint"
    summary = folder + "/summary.json"
    labels = {
        "time_selected": "分期选择",
        "unrestricted_net": "放宽约束",
        "full_net": "全期净收益",
        "full_win": "全期胜率",
        "full_double": "双指标",
    }
    fee = report_roundtrip_pct(load_json(frozen))
    for key, case in load_json(summary)["selected"].items():
        file = f"{folder}/{key}.json"
        archive(
            "ma-" + key,
            "均线联合 · " + labels[key],
            file,
            summary,
            metrics(load_json(file)["periods"]["full"]),
            "docs/V7_MA_ABLATION_20261207.md",
            {"买入组合": case["buy"], "卖出组合": case["sell"]},
            fee,
        )
