"""旧模型与历史参数回放。汇总表没有逐笔时不推算分段胜率。"""

from __future__ import annotations

from hashlib import sha256
import json
import math
from pathlib import Path

from config.fees import report_roundtrip_pct
from scripts.v7_nav import build_nav

from .model import ROOT, Book, close, load_json, rel, trade
from .p01 import CACHE, HISTORY, ledger, metrics, reason as exit_description

GRIDS = {
    "main_path_grid_curves": "主路径 · 逐档组合",
    "main_path_grid_fullsrc": "主路径 · 完整来源",
    "main_path_grid_news_curves": "主路径 · 新闻合并",
    "main_path_horizon_grid": "主路径 · 持有期",
    "pos_sweep_fullsrc_curves": "主路径 · 仓数",
    "portfolio_20240101_20260929": "旧选股组合",
}
UNVERIFIED = "历史实验，样本范围、选参和交易假设与现行策略不同。原档无逐笔明细，胜率和笔数仅提供全窗口数值。"
FAMILIES = {
    "v7_ma_joint": "V7 均线联合",
    "v7_frontier": "V7 边界搜索",
    "v7_alignment": "V7 排列试验",
    "v7_hold_trail": "V7 期限与回撤",
    "v7_factorial": "V7 买卖风控组合",
    "v7_sector_comparison": "V7 行业映射",
    "v7_pit_history": "V7 成分时点",
    "v7_forward_validation": "V7 分期验证",
    "_sweep_tmp": "V7 参数扫描",
    "attr_gates": "市场门槛",
    "attr_gate_relax": "板块门槛",
    "attr_seal": "封板时间",
    "attr_hot_ladder": "梯队热度",
    "attr_dragon": "板块龙头",
    "attr_dragon_up": "龙头涨停",
    "attr_dominant2": "主导板块",
    "attr_down_abn": "异常下跌",
    "_lab": "旧实验",
    "_lab_closesell": "收盘卖出实验",
    "p01_opt": "P01 排序试验",
    "_audit_runs": "旧规则审计",
    "_evo": "分支演进",
    "hold_grid": "旧持有网格",
    "archive": "历史版本",
}


def grid_profiles(book: Book):
    seen, rows, links = {}, [], []
    for key, label in GRIDS.items():
        file = "data/backtest/" + key + ".json"
        v = load_json(file)
        days, variants = v["dates"], v.get("grid", v.get("results"))
        for i, x in enumerate(variants):
            cfg, info = x.get("cfg", x), x.get("metrics", x)
            name = x.get("label") or x["name"]
            p, n, cap = cfg.get("plan_per_theme"), cfg["max_pos"], cfg.get("per_theme")
            suffix = f"{n} 仓 · 每题 {p} 候选" if p else f"{n} 仓"
            title = f"{label} · {name} · {suffix}"
            values = x["equity_curve"]
            nav = [float(q) / values[0] for q in values]
            src = cfg.get("source") or label
            fingerprint = json.dumps(
                [
                    name,
                    p,
                    n,
                    cap,
                    days,
                    nav,
                    info["n_trades"],
                    info["trade_mean_pct"],
                    info.get("trade_win_pct", info.get("trade_win_rate_pct")),
                    v["window"].get("cost"),
                ],
                sort_keys=True,
            )
            cost = v["window"].get("cost", {}).get("round_trip_pct")
            # 同一组合的完全相同序列按同一条曲线展示，索引仍保留每个来源与原始序号。
            profile = seen.get(fingerprint)
            if profile is None:
                rules = {
                    "档案": label,
                    "标签": name,
                    "仓数上限": n,
                    "每题仓数": cap,
                    "同题候选": p or "原规则",
                    "原表序号": i + 1,
                }
                profile = book.profile(
                    "grid-" + key + "-" + str(i),
                    "archive",
                    title,
                    family=label,
                    archive=True,
                    status="历史汇总",
                    nav=nav,
                    dates=days,
                    rows=[],
                    files=[file],
                    cost=f"往返 {cost:g}%"
                    if cost is not None
                    else "按原表成本模型 · 未单列费率",
                    rules=rules,
                    note=UNVERIFIED,
                    aggregate=True,
                    expected={
                        "total": info["total_return_pct"],
                        "dd": info["max_drawdown_pct"],
                    },
                    tol=0.011,
                )
                profile["metrics"].update(
                    n=info["n_trades"],
                    open=None,
                    win=info.get("trade_win_pct", info.get("trade_win_rate_pct")),
                    mean=info.get("trade_mean_pct"),
                )
                seen[fingerprint] = profile
            elif file not in profile["files"]:
                profile["files"].extend(book.links([file]))
            rows.append(
                [
                    label,
                    i + 1,
                    name,
                    src,
                    n,
                    cap,
                    p,
                    info["n_trades"],
                    profile["metrics"]["win"],
                    info["trade_mean_pct"],
                    info["total_return_pct"],
                    info["max_drawdown_pct"],
                ]
            )
            links.append(profile["id"])
    book.table(
        "legacy-grid",
        "archive",
        "旧主路径与组合 · 有日净值",
        [
            "报告",
            "原序号",
            "方案",
            "来源",
            "最多仓",
            "每题仓数",
            "每题候选",
            "笔数",
            "原表胜率%",
            "笔均%",
            "累计%",
            "原表回撤%",
        ],
        rows,
        "原表行逐条保留。相同参数与曲线复用一个详情页。旧报告精度可能使图中回撤相差 0.01 个百分点。",
        ["data/backtest/" + key + ".json" for key in GRIDS],
        ids=links,
    )


def historical_paths():
    # 根目录严格限定已知的回测命名空间，不读取推送、实盘、博主或采集数据。
    reports = ROOT / "reports"
    for p in sorted(reports.glob("*.json")):
        if p.name.startswith(("_", "v7_", "intraday_stop_")) and not any(
            token in p.stem
            for token in (
                "funnel",
                "pick",
                "live",
                "push",
                "reconcile",
                "shadow",
                "nav",
            )
        ):
            yield p
    for root in [reports, ROOT / "artifacts"]:
        for d in sorted(root.iterdir()):
            if d.name not in FAMILIES or not d.is_dir():
                continue
            for p in sorted(d.rglob("*.json")):
                if p.stat().st_size < 2400 or p.stat().st_size > 2_500_000:
                    continue
                if any(folder in p.parts for folder in ("lots", "opening_matches")):
                    continue
                yield p


def historical_v7(book: Book, market):
    """历史 V7 日净值仅恢复能核对同价基、精确买卖价、单仓及费用的版本。"""
    rows, sources, ids = [], [], []
    curve_map = {}
    processed = {p["files"][0]: p for p in book.profiles}
    for file in historical_paths():
        source = rel(file)
        try:
            result = load_json(file)
        except (ValueError, UnicodeError) as error:
            book.issues.append([source, str(error)[:90]])
            continue
        if not isinstance(result, dict):
            continue
        fills = result.get("trades")
        if not isinstance(fills, list) or not fills or not isinstance(fills[0], dict):
            continue
        if not {"c", "x", "d", "ret"} <= fills[0].keys():
            continue
        if not all(
            isinstance(t.get("d"), str)
            and t["d"] <= "20261231"
            and t["x"] <= "20261231"
            for t in fills
        ):
            continue
        path = Path(source)
        root = path.parts[1]
        label = FAMILIES.get(root, "V7 早期试验")
        meta = result.get("meta") or {}
        cfg = meta.get("params", {})
        closed = result.get("n", len(fills))
        fee = report_roundtrip_pct(result)
        exact = result.get("cost_all_in_pct_exact") is not None
        start, end = meta.get("start"), meta.get("end")
        summary = result.get("periods", {}).get("full", {})
        if summary and root == "v7_factorial":
            start, end = "20220104", "20261204"
            fee = report_roundtrip_pct(load_json_fixed())
            exact = True
        profile = processed.get(source)
        reason = "仅有原表或缺精确价格、费用、日历"
        if (
            not profile
            and (start, end) == ("20220104", "20261204")
            and exact
            and not result.get("half_allocation")
        ):
            profile, reason = build_if_aligned(
                book,
                curve_map,
                file,
                label,
                cfg,
                result,
                market,
                fee,
                summary,
            )
        source_metrics = (profile or {}).get("metrics", {})
        if profile:
            trace_label = "净值回放"
        else:
            # 原档有逐笔毛收益，但没有足够信息恢复同口径账户。仅展示单笔分布和明细。
            profile = gross_events(book, file, label, result, start, end, reason)
            trace_label = "毛事件 · " + reason
        rows.append(
            [
                label,
                file.stem,
                start,
                end,
                closed,
                result.get("win"),
                result.get("cum"),
                fee,
                result.get("net_cum"),
                source_metrics.get("win"),
                source_metrics.get("total"),
                source_metrics.get("dd"),
                trace_label,
                source,
            ]
        )
        ids.append(profile["id"] if profile else None)
        sources.append(source)
    book.table(
        "v7-archive",
        "p01",
        "V7 与 P01 · 历史回放清单",
        [
            "系列",
            "档案",
            "起日",
            "止日",
            "笔数",
            "原表毛胜率%",
            "原表毛累计%",
            "往返费%",
            "原表净累计%",
            "逐笔净胜率%",
            "盯市净累计%",
            "日净回撤%",
            "详情",
            "来源",
        ],
        rows,
        "含过时参数、静态成分和重复审计。毛收益和净收益分列。完整价基匹配的单仓记录开放净值曲线，其余仅展示毛收益事件，标作期末的估值不计入已结。空白为未披露。",
        ids=ids,
        sources=book.links(sources),
    )


def archive_title(file, label):
    path = Path(rel(file))
    suffix = " / ".join(p for p in path.parts[2:-1] if p != "details")
    if suffix:
        return f"{label} · {suffix} · {file.stem}"
    return f"{label} · {file.stem}"


def gross_events(book, file, label, result, start, end, why):
    """历史原表中的 ret 已是百分数。期末估值即使被原脚本计作退出，也只保留浮动收益。"""
    trades = result["trades"]
    n = len(trades)
    close(n, result.get("n", n), "历史方案交易行数")
    if "win" in result:
        close(
            sum(t["ret"] > 0 for t in trades) * 100 / n,
            result["win"],
            "历史毛胜率",
            0.051,
        )
    rows = []
    marks = 0
    for t in trades:
        marked = t.get("why") == "期末"
        if marked:
            marks += 1
        elif t["x"] <= t["d"]:
            raise ValueError(f"历史退出日期有误 {file}")
        rows.append(
            trade(
                t["c"],
                t["d"],
                None if marked else t["x"],
                None if marked else t["ret"],
                t.get("sector"),
                reason="期末估值" if marked else exit_description(t),
                buy=t.get("entry_px"),
                sell=None if marked else t.get("exit_px"),
                mark=t["ret"] if marked else None,
            )
        )
    for t in result.get("open_positions", []):
        rows.append(
            trade(
                t["c"],
                t["d"],
                None,
                None,
                t.get("sector"),
                reason="原档未结",
                buy=t.get("entry_px"),
            )
        )
    note = (
        HISTORY
        + "按原档毛收益展示已结事件，忽略费用和仓位权重。"
        + why
        + "，不构建账户。"
    )
    if marks:
        note += f"原表把 {marks} 条期末估值列入交易，已剔出已结分母。"
    if not start or not end:
        start = min(t["d"] for t in trades)
        end = max(t["x"] for t in trades)
        note += "原档未列回测边界，窗口取首笔入场至最后记录日。"
    family = "毛事件 · " + label
    path = rel(file)
    return book.profile(
        "gross-" + sha256(path.encode()).hexdigest()[:15],
        "archive",
        archive_title(file, label) + " · 毛事件",
        family=family,
        mode="event",
        status="历史偏差",
        archive=True,
        cost="原表毛收益 · 未扣费用",
        price="沿用旧档报价，价基未完整核对",
        sample=[start, end],
        rules={
            "档案": file.stem,
            "原档交易行数": n,
            "期末估值行": marks,
            "观察单位": "每条已结事件等权",
            "费用": "未扣除",
        },
        note=note,
        files=[file],
        rows=rows,
        expected={"n": n - marks},
    )


def load_json_fixed():
    # 组合网格的原档独立记录了全期净值，重建时还须与其全期数字交叉核对。
    return load_json("reports/credibility_20261212/legacy_native.json")


def build_if_aligned(book, curve_map, file, label, cfg, result, market, fee, summary):
    fills, opened = result["trades"], result.get("open_positions", [])
    if cfg.get("max_pos", 1) != 1 or any(t.get("weight", 1) != 1 for t in fills):
        return None, "仓位模型不同"
    if not all("entry_px" in t and t.get("exit_px") is not None for t in fills):
        return None, "无精确退出价"
    for t in [*fills, *opened]:
        rec = market.get(t["d"], {}).get(t["c"], {})
        if not math.isclose(t["entry_px"], rec.get("open") or 0, abs_tol=1e-6):
            return None, "买价与日线价基不符"
        if "x" in t:
            quote = market.get(t["x"], {}).get(t["c"], {})
            if not math.isclose(t["exit_px"], quote.get("open") or 0, abs_tol=1e-6):
                return None, "非开盘卖出或价基不符"
    fingerprint = sha256(
        json.dumps([fills, opened, fee], sort_keys=True).encode()
    ).hexdigest()
    if fingerprint in curve_map:
        profile = curve_map[fingerprint]
        if rel(file) not in profile["files"]:
            profile["files"].extend(book.links([file]))
        return profile, ""
    curve = build_nav(
        fills,
        market,
        start="20220104",
        end="20261204",
        open_positions=opened,
        cost_pct=fee,
        curve_decimals=None,
    )
    rules = {"原档": file.stem, "研究系列": label, "成交": "单仓 · 开盘价"}
    for key, desc in (
        ("min_limit_up", "涨停家数"),
        ("pct_b", "突破涨幅%"),
        ("vol_b", "成交额倍数"),
        ("min_amt", "最低成交额"),
        ("tail30_max", "尾盘上限%"),
        ("sent_min", "情绪下限"),
    ):
        if key in cfg:
            rules[desc] = cfg[key]
    if summary and abs(curve["net_cum_pct"] - summary["net"]) > 0.006:
        return None, "原表资金口径不同"
    profile = book.profile(
        "archive-" + fingerprint[:15],
        "archive",
        archive_title(file, label),
        family=label,
        archive=True,
        status="历史偏差",
        rules=rules,
        dates=curve["days"],
        nav=curve["net_nav"],
        cost=f"往返 {fee:.5f}%",
        rows=ledger(result, curve["days"], fee),
        expected=metrics(summary),
        files=[file, CACHE],
        note=HISTORY + "同一逐笔路径只保留一张图，重复来源见原档链接。",
        price="复权价 · 同价基逐笔核对",
        tol=0.0051,
    )
    curve_map[fingerprint] = profile
    return profile, ""
