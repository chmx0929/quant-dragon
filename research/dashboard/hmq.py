"""H01 只读取下一分钟撮合后的单仓流水，按原始价格和逐日除权参考价恢复收盘估值。"""

from config.fees import SLIPPAGE, round_trip_pct

from .model import Book, close, drawdown, load_json, local_cache, trade

RAW = "data/backtest/cache/marketx_raw_20220104_20261211.pkl"
BASE = "artifacts/hmq_execution_1212.json"
VOLUME = "reports/optimization_20261212/hmq/volume_band.json"
NEXT = "artifacts/optimization_20261212/hmq/next_open.json"
TAIL = "artifacts/further_20261212/hmq.json"
DOC = "docs/STRATEGY_HUIMAQIANG_V1.md"
WHY = {
    "stop": "止损",
    "target": "止盈",
    "time": "到期",
    "next_open": "次日开盘",
    "open": "未平仓",
}


STRESS = {
    "gross": ("不扣费用", "不扣费用"),
    "double_slippage": ("双倍滑点", "每笔 10 万元 · 滑点按两倍计"),
    "drop_best_three": ("去最佳三笔", "每笔 10 万元估费 · 事后去最佳三笔"),
}


def fee_fraction(code, scenario):
    if scenario == "gross":
        return 0.0
    return round_trip_pct(100_000, code) / 100 + (
        2 * SLIPPAGE if scenario == "double_slippage" else 0.0
    )


def stress_trades(trades, scenario):
    """逐笔重定价，去极值的原试验仅删除三笔，不补入其他候选。"""
    if scenario not in STRESS:
        raise ValueError(scenario)
    if any(not t["exit_date"] for t in trades):
        raise ValueError("H01 原压力试验只覆盖已结交易，存在未结时需要单独核对")
    if scenario == "drop_best_three":
        best = sorted(range(len(trades)), key=lambda i: trades[i]["ret"], reverse=True)[
            :3
        ]
        return [t for i, t in enumerate(trades) if i not in best]
    return [
        dict(
            t,
            ret=100
            * (t["exit_px"] / t["basis"] * (1 - fee_fraction(t["code"], scenario)) - 1),
        )
        for t in trades
    ]


def mark(trades, days, raw, scenario="full"):
    """平仓日沿用归档净收益，往返成本在卖出时一次计入，未卖时按收盘毛市值。

    不由最终卖价向前插值。只有当日及此前报价参与当日盯市，停牌沿用上一估值。
    """
    entries = {t["entry_date"]: t for t in trades}
    if len(entries) != len(trades):
        raise ValueError("H01 同日多笔买入")
    if not entries.keys() <= set(days):
        raise ValueError("H01 入场日未覆盖")
    settled, daily, realized = 1.0, [], []
    holding = None
    basis = last = 0.0
    for d in days:
        if d in entries:
            if holding:
                raise ValueError("H01 未释放仓位")
            holding = entries[d]
            basis = holding["entry"]
            last = 0.0
        value = settled
        if holding:
            code = holding["code"]
            quote = raw[d].get(code)
            if quote:
                if last:
                    basis *= quote["pre_close"] / last
                last = quote["close"]
            if not last or min(last, basis) <= 0:
                raise ValueError(f"H01 估价缺失 {d} {code}")
            value = settled * last / basis
            if d == holding["exit_date"]:
                if not quote:
                    raise ValueError("H01 卖出日无日线")
                close(basis, holding["basis"], f"H01 {code} {d} 除权成本", 1e-8)
                ret = (
                    holding["exit_px"] / basis * (1 - fee_fraction(code, scenario)) - 1
                ) * 100
                close(ret, holding["ret"], f"H01 {code} {d} 收益", 1e-8)
                settled *= 1 + ret / 100
                value, holding = settled, None
        daily.append(value)
        realized.append(settled)
    if holding and holding["exit_date"]:
        raise ValueError("H01 卖出日未覆盖")
    return daily, realized


def add(book: Book):
    base, volume, nxt, tail = map(load_json, (BASE, VOLUME, NEXT, TAIL))
    variants = [
        (
            "base",
            "H01 原规则",
            BASE,
            base["variants"]["baseline"],
            "纸面观察",
            "原缩量",
            "",
        ),
        (
            "limit",
            "排除跌停信号",
            BASE,
            base["variants"]["avoid_limit_down"],
            "探索",
            "原缩量",
            "14:50 高于跌停价",
        ),
        (
            "early",
            "缩短回调窗口",
            BASE,
            base["variants"]["early_pullback"],
            "探索",
            "原缩量",
            "仅回调 2–4 日",
        ),
        (
            "moderate",
            "温和缩量",
            VOLUME,
            volume["arms"]["moderate"],
            "未通过",
            "温和缩量",
            "",
        ),
    ]
    for key, label in [("baseline", "原缩量"), ("moderate", "温和缩量")]:
        variants.extend(
            [
                (
                    "open-" + key,
                    label + " · 次日退出",
                    NEXT,
                    nxt["arms"][key]["next_open"],
                    "探索",
                    label,
                    "",
                ),
                (
                    "rise-" + key,
                    label + " · 尾盘回升",
                    TAIL,
                    tail["groups"][key]["arms"]["trial"],
                    "探索",
                    label,
                    "14:50 收盘 > 14:30 收盘",
                ),
            ]
        )
    raw = local_cache(RAW)
    days = book.dates(*base["range"])
    for key, title, source, case, status, volume_name, added in variants:
        full, fills = case["full"], case["trades"]
        daily, realized = mark(fills, days, raw)
        close(drawdown(realized), -full["realized_mdd_pct"], title)
        close((realized[-1] - 1) * 100, full["net_pct"], title)
        rows = [
            trade(
                t["code"],
                t["entry_date"],
                t["exit_date"],
                t.get("ret"),
                f"首板后 {t['k']} 日",
                t["entry_date"],
                WHY[t["reason"]],
                t["entry"],
                t.get("exit_px"),
                f"首板 {t['board_date']} · 14:50 观察价 {t['signal_price']:g}",
                time="14:51",
                sold=t.get("exit_time", ""),
            )
            for t in fills
        ]
        moderate = volume_name == "温和缩量"
        rules = {
            "首板": "10:30 前首封含整点，未开板",
            "换手与板块": "5%–15% · 板块涨停 ≥3 家",
            "回调窗口": "2–4 个交易日" if key == "early" else "2–5 个交易日",
            "成交额比": "大于 1/3 且不高于 2/3" if moderate else "不高于首板日的 1/3",
            "入场": "14:50 观察，14:51 开盘尝试",
            "买价限制": "不超过信号价的 101%",
            "退出": "次日起可卖开盘"
            if key.startswith("open-")
            else "止盈 8% · 止损 5% · 10 日到期",
            "仓位": "单仓 · 同一首板只做一次",
        }
        if added:
            rules["附加筛选"] = added
        doc = {
            VOLUME: "research/huimaqiang/VOLUME_BAND_20261212.md",
            NEXT: "artifacts/optimization_20261212/RESULTS.md",
            TAIL: "artifacts/further_20261212/RESULTS.md",
        }.get(source)
        expected = dict(
            n=full["closed"],
            win=full["win_pct"],
            mean=full["mean_pct"],
            open=full["open"],
        )
        if not full["open"]:
            expected["total"] = full["net_pct"]
        parent = book.profile(
            "hmq-" + key,
            "hmq",
            title,
            family=volume_name,
            status=status,
            dates=days,
            nav=daily,
            rows=rows,
            realized=realized,
            expected=expected,
            rules=rules,
            cost="每笔按 10 万元估费，卖出时扣往返费用",
            files=[
                source,
                DOC,
                doc,
                "research/huimaqiang/huimaqiang_portfolio.py",
                RAW,
            ],
            price="原始成交价 · 逐日除权参考价调整持仓成本",
            note="行业映射为静态近似，涨跌停按规则估计。收盘曲线由原始日线补算，卖出时核对每笔成本和收益。原报告只在平仓点计算回撤。",
        )

        ref = volume["arms"]["baseline"] if key == "base" else case
        if (
            key == "base"
            and [
                {k: v for k, v in t.items() if k != "amount_ratio"}
                for t in ref["trades"]
            ]
            != fills
        ):
            raise ValueError("H01 两份原规则逐笔交易不同")
        for scenario, (suffix, cost) in STRESS.items():
            if not ref.get(scenario):
                continue
            test = ref[scenario]
            orders = stress_trades(fills, scenario)
            daily, realized = mark(orders, days, raw, scenario)
            close(drawdown(realized), -test["realized_mdd_pct"], title + " " + suffix)
            by_enter = {t["entry_date"]: t for t in orders}
            tested = []
            for row in rows:
                if row[2] in by_enter:
                    row = row.copy()
                    row[4] = by_enter[row[2]]["ret"]
                    tested.append(row)
            remove = scenario == "drop_best_three"
            book.profile(
                parent["id"] + "-" + scenario,
                "hmq",
                title + " · " + suffix,
                family="压力 · " + suffix,
                status="事后诊断" if remove else "压力测试",
                rules={**rules, "压力假设": suffix},
                cost=cost,
                price=parent["price"],
                note=(
                    "事后移除收益最高三笔，相应时段保留现金，未重新选股。"
                    if remove
                    else "沿用基准的选股、买卖时点和成交价，只改变计费。"
                )
                + parent["note"],
                dates=days,
                nav=daily,
                realized=realized,
                rows=tested,
                files=[*parent["files"], VOLUME, "research/huimaqiang/volume_band.py"],
                expected=dict(
                    n=test["closed"],
                    win=test["win_pct"],
                    mean=test["mean_pct"],
                    total=test["net_pct"],
                    open=test["open"],
                ),
            )
