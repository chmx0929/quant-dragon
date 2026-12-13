"""分开维护盘中主题、博主事件与已有明确定义的等权日组合。"""

from __future__ import annotations

from collections import defaultdict
from statistics import fmean

from config.fees import round_trip_pct
from research.contest.bili_2026 import first_board_test, upA_title_backtest
from research.blogger.blogger_common import full_code

from .model import Book, close, load_json, local_cache, trade

BASE = "research/theme_intraday/backtest_v7_corrected.json"
TOUCH = "reports/optimization_20261212/theme/touch_vwap.json"
FRONT = "artifacts/optimization_20261212/theme/front_limit_at_touch.json"
FROM_ABOVE = "artifacts/further_20261212/theme.json"
BLOG = "artifacts/optimization_20261212/blogger"
FRESH = "artifacts/further_20261212/blogger.json"
BILI = "research/contest/bili_2026"
MARKET = "data/backtest/cache/marketx_20220104_20261211.pkl"
LIMITS = "data/limit/limit_list.pkl"
OLD = "artifacts/optimization_20261212/RESULTS.md"
NEW = "artifacts/further_20261212/RESULTS.md"


def event_stats(s):
    return {
        "n": s["n"],
        "mean": s.get("mean", s.get("mean_pct")),
        "win": s.get("win", s.get("win_pct")),
    }


def theme_trade(t):
    if (
        t["entry_time"] <= t["signal_time"]
        or t["exit_date"]
        and t["exit_date"] <= t["date"]
    ):
        raise ValueError("V7 成交早于信号或同日卖出")
    return trade(
        t["code"],
        t["date"],
        t["exit_date"],
        t["ret"] * 100 if t["ret"] is not None else None,
        t["theme"],
        t["date"],
        "开盘退出" if not t.get("delayed_days") else "递延退出",
        t["entry"],
        t["exit_price"],
        f"{t['role']} · 前排 {t['front']} {t['front_time']} · 信号 {t['signal_time']}",
        time=t["entry_time"],
        sold="09:30" if t["exit_date"] else "",
    )


def themes(book):
    base, floor, front, above = map(load_json, (BASE, TOUCH, FRONT, FROM_ABOVE))
    sources = {
        "observed": ("已观测", "真实成员只有 18 个可用日，样本很小。"),
        "correlation": (
            "相关性代理",
            "按价格相关性构造代理股票池，不能当作当日真实概念名单。",
        ),
        "static": ("静态回填", "历史沿用了事后成分，存在前视偏差，只供偏差对照。"),
    }
    for group, (label, note) in sources.items():
        tests = [
            (
                "touch",
                "回踩",
                BASE,
                base,
                "首次回踩",
                base["variants"][group + "|touch"],
                None,
            ),
            (
                "confirm",
                "回踩后确认",
                BASE,
                base,
                "3 分钟内重新走强",
                base["variants"][group + "|confirm"],
                None,
            ),
            (
                "floor",
                "均价下限",
                TOUCH,
                floor,
                "信号收盘 ≥ VWAP",
                floor["groups"][group]["vwap_floor"],
                "research/theme_intraday/OPTIMIZATION_VWAP.md",
            ),
            (
                "front",
                "前排仍封板",
                FRONT,
                front,
                "回踩时触发股仍收于涨停",
                front["groups"][group]["at_limit"],
                OLD,
            ),
            (
                "above",
                "从上方回落",
                FROM_ABOVE,
                above,
                "前一分钟收于均价带上方",
                above["groups"][group]["arms"]["trial"]["full"],
                NEW,
            ),
        ]
        for key, title, path, data, signal, summary, doc in tests:
            selected = [
                t
                for t in data["details"]
                if t["membership"] == group
                and (t["strategy"] == key if path == BASE else t["accepted"])
            ]
            if len({(t["code"], t["date"]) for t in selected}) != len(selected):
                raise ValueError("V7 同一口径内同股同日重复")
            book.profile(
                f"theme-{group}-{key}",
                "theme",
                label + " · " + title,
                mode="event",
                family=label,
                status={"static": "历史偏差", "correlation": "代理研究"}.get(
                    group, "小样本"
                ),
                rows=[theme_trade(t) for t in selected],
                expected=event_stats(summary),
                tol=0.0051,
                sample=[base["from"], base["through"]],
                cost=f"往返 {base['cost']:.2%} · 逐笔扣费",
                price="分钟原价 · 跨日按因子换算",
                rules={
                    "事件口径": "V7 修正版 · " + label,
                    "触发": "09:30–10:30 前排触板收盘",
                    "对象": "同主题的其他中军或弹性股",
                    "回踩": "10:00 起 ≤ VWAP × 1.005",
                    "条件": signal,
                    "买入": "下一分钟开盘 · 最晚 11:30",
                    "卖出": "次日起可卖开盘",
                    "去重": "组内同股同日首个成交",
                },
                note=note + "组间可能重叠。以入场日归属事件，未构建资金账户。",
                files=[path, "research/theme_intraday/BACKTEST_V7.md", doc, BASE],
                archive=group == "static",
            )


def weibo_row(t):
    return trade(
        t["code"],
        t["entry"],
        t["exit"],
        t.get("net_pct"),
        f"{t['mentions']} 次提及",
        "",
        "递延退出" if t["deferred"] else "开盘退出" if t["exit"] else "期末持仓",
        t["buy"],
        t.get("sell"),
        f"参考价 {t['reference']:g} · 递延 {len(t['deferred'])} 日",
        t.get("mark_pct"),
        "09:46" if t["rule"] in ("confirm", "wait") else "09:30",
        "09:30" if t["exit"] else "",
    )


def weibo(book):
    report = load_json(BLOG + "/summary.json")
    events, fresh = load_json(BLOG + "/events.json"), load_json(FRESH)
    choices = {
        "open": ("次日开盘", "发帖后首个交易日开盘"),
        "low": ("低开才买", "开盘严格低于参考价"),
        "wait": ("延时入场", "09:47 结束的分钟开盘"),
        "confirm": ("延时确认", "09:45 高于开盘价与 VWAP"),
        "fresh": ("5 日新提及", "过去 5 个交易日无重复"),
        "matched": ("去预热对照", "剔除缺完整前史的开盘组"),
    }
    for key, (label, trigger) in choices.items():
        special = key in ("fresh", "matched")
        if special:
            data = [
                t
                for t in fresh["details"]
                if t["accepted"] or (key == "matched" and t["cause"] != "warmup")
            ]
            summary = (
                fresh["arms"]["trial"]
                if key == "fresh"
                else fresh["matched_start"]["arms"]["base"]
            )["full"]
        else:
            data = [t for t in events if t["rule"] == key]
            summary = report["official"]["periods"]["all"][key]
        fills = [t for t in data if t["status"] in ("closed", "pending")]
        book.profile(
            "weibo-" + key,
            "blog",
            "微博 · " + label,
            family="微博文字",
            mode="event",
            status="旧样本",
            rows=[weibo_row(t) for t in fills],
            expected=event_stats(summary),
            sample=[report["start"], report["end"]],
            files=[
                FRESH if special else BLOG + "/events.json",
                BLOG + "/summary.json",
                NEW if special else OLD,
                "research/blogger/README.md",
            ],
            cost="按每笔 10 万元估算往返费及滑点",
            price="原始报价 · 复权因子比值计算收益",
            rules={
                "样本": "历史文字提及",
                "边界": "补齐后官方价格上下限",
                "入场条件": trigger,
                "买入": "09:46 分钟开盘" if key in ("wait", "confirm") else "开盘尝试",
                "退出": "次日可卖开盘，受阻顺延",
                "候选事件": len(data),
                "未成交或剔除": len(data) - len(fills),
            },
            note="研究对象为旧文字提及，不能代表当前博主追踪台账。仅统计已结事件，留仓单列。"
            + (
                "09:45 观察后留出一分钟，按 09:47 结束的分钟开盘入场。"
                if key in ("wait", "confirm")
                else ""
            ),
        )


def basket(book, key, label, by_day, days, rules, files, expected, note):
    """仅对应来源明确按入场日同股去重、等权并逐日连乘的两类标题研究。"""
    rows, events, settled, dates = [], [], [], []
    value = 1.0
    for d in sorted(by_day):
        data = by_day[d]
        idx = days.index(d)
        exit_ = days[idx + 1]
        r = fmean(t[4] for t in data)
        rows.append(
            trade(
                "等权组合",
                d,
                exit_,
                r,
                f"{len(data)} 只",
                reason="次日开盘",
                info="、".join(t[0] for t in data),
                time="09:30",
                sold="09:30",
            )
        )
        events.extend(data)
        value *= 1 + r / 100
        settled.append(value)
        dates.append(exit_)
    prefix = "bili-" + key
    params = dict(
        cost="每股按 10 万元名义交易额估费",
        files=files,
        rules=rules,
        note=note + "跳过高开 ≥9.5% 或缺价样本，未模拟跌停无法卖出。",
        status="教学近似",
        price="前复权开盘价",
        family="B 站观察",
    )
    book.profile(
        prefix,
        "blog",
        label + " · 日组合",
        mode="settled",
        rows=rows,
        dates=[rows[0][2], *dates],
        nav=[1.0, *settled],
        expected=expected,
        tol=0.051,
        unit="日组合",
        **params,
    )
    book.profile(
        prefix + "-events",
        "blog",
        label + " · 个股事件",
        mode="event",
        rows=events,
        sample=[rows[0][2], dates[-1]],
        **params,
    )


def bili(book):
    # 视频归档中另有更新前的旧输出。直接调用无副作用的修正版计算函数，固定行情截止日。
    market = local_cache(MARKET)
    days = sorted(market)
    meta = "artifacts/bili_contest/meta_" + upA_title_backtest.AUTHORS["A"] + ".json"
    data = upA_title_backtest.backtest(load_json(meta), market, book.master)
    by_day = defaultdict(dict)
    for v in data["rows"]:
        d = v["entry"]
        end = days[days.index(d) + 1]
        values = []
        for c in v["codes"]:
            buy, sell = market[d][c]["open"], market[end][c]["open"]
            ret = (sell / buy - 1) * 100 - round_trip_pct(100_000, c)
            by_day[d][c] = trade(
                c,
                d,
                end,
                ret,
                "标题观察",
                v["date"],
                "次日开盘",
                buy,
                sell,
                time="09:30",
                sold="09:30",
            )
            values.append(ret)
        close(fmean(values), v["ret"], "标题等权")
    book.evidence.add(meta)
    ref = data["portfolio"]
    basket(
        book,
        "a",
        "UP A 标题观察",
        {d: list(v.values()) for d, v in by_day.items()},
        days,
        {
            "信号": "公开标题含观察标记",
            "股票池": "历史名称匹配 · 主板非 ST",
            "发布时间": "上海时间",
            "可评视频": data["eval"],
            "买卖": "次日开盘至再下一开盘",
        },
        [BILI + "/UP_A_TITLE_BACKTEST.md", BILI + "/upA_title_backtest.py", MARKET],
        dict(n=ref["days"], win=ref["win"], total=ref["cum"], dd=-ref["mdd"]),
        "标题是观察名单。同一入场日同股去重等权，日组合按退出日结算。",
    )
    source = first_board_test.daily_returns(market, local_cache(LIMITS), book.master)
    groups = {
        "all": ("首板", lambda r: True),
        "two": (
            "首板开板 ≤2 次",
            lambda r: r.get("open_times") is not None and r["open_times"] <= 2,
        ),
        "zero": ("首板未开板", lambda r: r.get("open_times") == 0),
        "amt": ("首板成交 ≥5 亿", lambda r: float(r.get("amount") or 0) >= 5e8),
    }
    for key, (label, test) in groups.items():
        groups_by_day = defaultdict(list)
        for d, values in source.items():
            i = days.index(d)
            signal, end = days[i - 1], days[i + 1]
            for item, ret in values:
                if test(item):
                    c = full_code(item["ts_code"])
                    groups_by_day[d].append(
                        trade(
                            c,
                            d,
                            end,
                            ret,
                            "教学首板",
                            signal,
                            "次日开盘",
                            market[d][c]["open"],
                            market[end][c]["open"],
                            time="09:30",
                            sold="09:30",
                        )
                    )
        basket(
            book,
            "b-" + key,
            "UP B " + label,
            groups_by_day,
            days,
            {
                "首板": "涨停表连板次数为 1",
                "条件": label,
                "样本": "2026 年 10 月起",
                "买卖": "次日开盘至再下一开盘",
                "组合": "同日各股等权",
            },
            [BILI + "/FINAL_RESULT.md", BILI + "/first_board_test.py", MARKET, LIMITS],
            dict(total=-48.97, n=45, win=31.1, dd=49.12) if key == "all" else {},
            "这是教学规则的量化近似，未还原博主个人交易。日组合按退出日结算。",
        )
    file = BILI + "/strategy/bili_method_v1.json"
    result = load_json(file)
    fills = [
        trade(
            t["code"],
            days[days.index(t["entry"]) + 1],
            t["exit"],
            t["ret"],
            "教学日线",
            t["entry"],
            "退出",
            time="09:30",
        )
        for t in result["trades"]
    ]
    book.profile(
        "bili-v1",
        "blog",
        "BiliMethod V1 日线",
        status="历史偏差",
        family="B 站观察",
        mode="event",
        archive=True,
        sample=[result["start"], result["end"]],
        rows=fills,
        files=[file, BILI + "/STRATEGY_METHOD_V1.md"],
        cost="每笔扣 0.36908 个百分点",
        price="原档仅提供逐笔收益，未单列成交价格",
        rules={
            "策略": "20 日涨幅前五",
            "信号": "原表 entry 字段",
            "买入": "信号后首个交易日开盘",
        },
        note="使用末日名单和静态名称。原曲线与强制平仓的截止口径不一致，仅展示已知逐笔收益。",
    )


def add(book: Book):
    themes(book)
    weibo(book)
    bili(book)
