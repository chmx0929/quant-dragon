"""补充 QuantBox 旧评分模型与短持归档。与 P01、插件账户位置及实时名单隔离。"""

from __future__ import annotations

from hashlib import sha256
import json

from .events import MARKET
from .model import OUT, ROOT, SSE, Book, digest, load_json, local_cache, rel, trade

PANEL = "data/plugin/quantbox_scheme_backtest.json"
NEWS = "data/plugin/quantbox_news_backtest.json"
SHORT = "reports/short-horizon-20261009.json"
META = "data/backtest/cache/pit_stock_meta.pkl"
SOURCES = [
    MARKET,
    META,
    SSE,
    "data/backtest/cache/fina_ext_panel.pkl",
    "data/backtest/cache/pe_panel.pkl",
    "scripts/backtest_schemes.py",
    "quant/backtest/short_horizon.py",
    "config/strategy.py",
    "config/fees.py",
    "quant/screen/masters.py",
    "quant/screen/pit_fund.py",
]
NAMES = {
    "low_absorb": "低吸",
    "chase": "追涨",
    "limit_board": "涨停代理",
    "masters_value": "价值",
    "masters_trend": "趋势",
    "masters_emotion": "情绪",
    "news": "新闻",
}


def replay_models(book):
    """内容指纹随规则、行情或财报变化。旧面板快照保持原样。"""
    from scripts.backtest_schemes import replay

    key = sha256("".join(digest(p) for p in SOURCES).encode()).hexdigest()
    output = OUT / "models" / f"quantbox-{key[:16]}.json"
    if not output.exists():
        raw = local_cache(MARKET)
        if max(raw) != "20261211":
            raise ValueError("QuantBox 离线回放必须使用锁定的 20261211 行情")
        original, details = replay(
            raw,
            local_cache(META)["stocks"],
            book.sse,
            ROOT.joinpath(MARKET).name,
            require_fund=True,
        )
        record = dict(sha256=key, summary=original, accounts=details)
        output.parent.mkdir(parents=True, exist_ok=True)
        tmp = output.with_suffix(".part")
        tmp.write_text(
            json.dumps(record, ensure_ascii=False, allow_nan=False), encoding="utf-8"
        )
        tmp.replace(output)
    obj = load_json(output)
    if obj["sha256"] != key:
        raise ValueError("QuantBox 缓存身份错误")
    book.links(SOURCES)
    return rel(output), obj


def account(book, code, label, family, paths, data, note):
    cfg = data["config"]
    fills = []
    for t in data["trades"]:
        fills.append(
            trade(
                t["code"],
                t["entry_date"],
                t["exit_date"],
                t["ret"] * 100,
                t["theme"] if t["theme"] != t["code"] else family,
                t["signal_date"],
                "持有到期" if t["hold_days"] == cfg["hold_days"] else "递延卖出",
                t["entry_price"],
                t["exit_price"],
                f"持有 {t['hold_days']} 日",
                time="09:30",
                sold="09:30",
            )
        )
    for t in data["open_positions"]:
        fills.append(
            trade(
                t["code"],
                data["dates"][data["dates"].index(t["signal_date"]) + 1],
                "",
                None,
                family,
                t["signal_date"],
                "期末估值",
                t["entry_price"],
                mark=100 * (t["shares"] * t["mark"] / t["cost"] - 1),
            )
        )
    return book.profile(
        code,
        "archive",
        label,
        family=family,
        status="历史偏差",
        archive=True,
        dates=data["dates"],
        nav=[q / cfg["capital"] for q in data["equity_curve"]],
        rows=fills,
        files=paths,
        cost="按笔扣费"
        + (
            f" · 每边再扣 {cfg['extra_slippage_bps']:g} bps"
            if cfg["extra_slippage_bps"]
            else ""
        ),
        price="旧引擎行情价 · 公司行动用昨收桥接",
        note=note,
        rules={
            "仓数": cfg["max_positions"],
            "本金": f"{cfg['capital']:,.0f} 元",
            "开仓": "下一交易日开盘",
            "退出": f"持有 {cfg['hold_days']} 日后开盘",
            "成交额容量": f"{cfg['capacity']:.1%}",
        },
        expected=dict(
            total=data["return_pct"],
            n=data["n_trades"],
            win=data["win_pct"],
            dd=data["max_drawdown_pct"],
            mean=data["mean_trade_pct"],
            open=data["unresolved_positions"],
        ),
        tol=0.0051,
    )


def add(book: Book):
    report = load_json(SHORT)
    for key, groups in [("results", ("train", "test")), ("stress", ("test",))]:
        for case in report[key]:
            h = case["hold_days"]
            for period in groups:
                name = (
                    "加费压力"
                    if key == "stress"
                    else "训练期"
                    if period == "train"
                    else "留出期"
                )
                account(
                    book,
                    f"short-{key}-{h}-{period}",
                    f"题材低吸 · {h} 日 · {name}",
                    "低吸短持",
                    [SHORT, "scripts/backtest_short_horizon.py"],
                    case[period],
                    "两段均独立启动。使用静态题材名单，历史 ST 和退市覆盖不足，保留幸存者偏差。",
                )
    output, snap = replay_models(book)
    for scheme, result in snap["accounts"].items():
        account(
            book,
            "quantbox-" + scheme,
            "QuantBox · " + NAMES[scheme],
            "QuantBox",
            [output, "scripts/backtest_schemes.py", "quant/backtest/short_horizon.py"],
            result,
            "原面板日线模型，使用固定行情重新回放。名称和行业为静态元数据，涨停按涨幅近似。"
            "财报按公告日对齐。首个信号日和原 11 月汇总可能不同。",
        )
    lines, ids = [], []
    for key, data in [("原面板", load_json(PANEL)), ("固定快照复算", snap["summary"])]:
        for scheme, r in data["schemes"].items():
            if not r["ok"]:
                continue
            lines.append(
                [
                    key,
                    NAMES[scheme],
                    *data["period"],
                    *[
                        r.get(k)
                        for k in (
                            "n_trades",
                            "win_pct",
                            "mean_trade_pct",
                            "total_pct",
                            "mdd_pct",
                            "top1_ic",
                        )
                    ],
                ]
            )
            ids.append("quantbox-" + scheme if key == "固定快照复算" else None)
    news = load_json(NEWS)
    lines.append(
        [
            "原短窗",
            "新闻",
            *news["period"],
            *[
                news.get(k)
                for k in (
                    "n_trades",
                    "win_pct",
                    "mean_trade_pct",
                    "total_pct",
                    "mdd_pct",
                    "top1_ic",
                )
            ],
        ]
    )
    book.table(
        "quantbox",
        "archive",
        "QuantBox · 六个评分方案和新闻短窗",
        [
            "来源",
            "方案",
            "数据起日",
            "数据止日",
            "笔数",
            "胜率%",
            "笔均%",
            "累计%",
            "原表回撤%",
            "IC",
        ],
        lines,
        "账户从首个信号日开始。原表回撤保留负号。名称与行业含静态偏差。新闻只有短窗口，不能用于全期比较。",
        [PANEL, NEWS, output, "scripts/backtest_schemes.py"],
        ids=ids + [None],
    )
