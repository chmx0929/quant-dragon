"""历史参数表。保留来源的持仓、费用、分段和统计单位，不按名称强行合并。"""

from __future__ import annotations

from collections import defaultdict
import re
import math
import statistics

from research.subjective.corelab.common import DICT

from .accounts import AXES, CORE, PERIODS, SOURCES, STAGE, TAGS
from .events import BASE, BLOG, FRESH, FRONT, FROM_ABOVE, TOUCH
from .history import grid_profiles
from .hmq import BASE as H01, NEXT, TAIL, VOLUME
from .model import ROOT, Book, load_json, read_csv
from .p01 import HISTORY

HEADINGS = {
    "source": "来源",
    "strategy": "方案",
    "dimension": "维度",
    "value": "选项编号",
    "label": "取值",
    "default": "原设定",
    "period": "区间",
    "year": "年份",
    "total": "累计%",
    "cagr": "年化%",
    "dd": "回撤%",
    "closed": "已结",
    "n": "笔数",
    "wins": "盈利笔数",
    "entry_days": "入场日数",
    "positive_years": "正收益年数",
    "worst_year": "最差年度%",
    "ex_best": "去最佳后%",
    "open": "未结",
    "open_wins": "未结浮盈数",
    "exposure": "平均仓位%",
    "win": "胜率%",
    "blocked_buys": "买入受阻",
    "blocked_sells": "卖出受阻",
    "avg_hold": "平均持有日",
    "mean_trade": "笔均%",
    "policy": "退出策略",
    "mean_days": "平均天数",
    "all_win": "含未结胜率%",
    "variant": "变化",
    "lag": "延迟日数",
    "fills": "成交数",
    "same": "相同",
    "removed": "移除",
    "added": "新增",
    "exit_on_sector": "板块退出数",
    "buy": "买点",
    "sell": "卖点",
    "net": "净累计%",
    "scenario": "情景",
    "qualified": "通过",
    "profile": "规则",
    "change": "变化项",
    "risk_index": "风控号",
    "center": "中心值",
    "scope": "范围",
    "all_wins": "含未结盈利数",
    "realized": "已实现%",
    "unrealized": "浮动%",
    "writeoffs": "核销",
    "model": "模型",
    "full_n": "全期笔数",
    "full_net": "全期净累计%",
    "full_win": "全期胜率%",
    "full_dd": "全期回撤%",
    "net_pct": "净累计%",
    "entry": "入场",
    "exit": "退出",
    "day": "信号日",
    "rank": "名次",
    "role": "角色",
    "max_day": "最好单日%",
    "min_day": "最差单日%",
}
NUMERIC = re.compile(r"^[+-]?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$")


def cast(v):
    if v is None or v == "":
        return None
    if isinstance(v, str) and NUMERIC.match(v) and len(v) < 36:
        if len(v) == 8 and v.startswith("20") and "." not in v:
            return v
        f = float(v)
        if not math.isfinite(f):
            return None
        return int(f) if f.is_integer() else round(f, 7)
    return v


def csv_table(
    book,
    key,
    group,
    title,
    file,
    note,
    *,
    core=False,
    preferred=(),
    doc=None,
    labels=None,
):
    records = read_csv(file)
    sort = [k for k in preferred if k in records[0]]
    fields = sort + [k for k in records[0] if k not in sort]
    rows = []
    for t in records:
        if core:
            for k, terms in (
                ("strategy", TAGS),
                ("source", SOURCES),
                ("dimension", AXES),
                ("period", PERIODS),
            ):
                if k in t:
                    t[k] = terms.get(t[k], t[k])
            if key == "joint_summary":
                t["day"] = "周" + "一二三四五"[int(t["day"]) - 1]
            if key == "friday_sessions":
                t["weekday"] = "周" + "一二三四五"[int(t["weekday"]) - 1]
            if key in ("directions", "walk"):
                for k in AXES:
                    if k in t and DICT[k]:
                        t[k] = DICT[k][int(float(t[k]))]
        rows.append([cast(t[k]) for k in fields])
    cols = [(labels or {}).get(k, HEADINGS.get(k, k)) for k in fields]
    if core and key in ("directions", "walk"):
        cols = [AXES.get(k, c) for k, c in zip(fields, cols)]
    extra = {}
    if key in ("single_axis", "wave_neighbors", "wait_accounts"):
        extra["facets"] = {
            s: fields.index(s)
            for s in ["source", "strategy", "period", "dimension"]
            if s in fields
        }
    book.table(key, group, title, cols, rows, note, [file, doc], **extra)


def core_tables(book):
    source = CORE + "/组合参数与分年表现.csv"
    csv_table(
        book,
        "qualified",
        "core",
        "历史筛选 · 组合与分年表现",
        source,
        "通过历史门槛的子集，均含事后选择。两行业独立回放。各年重启与连续持仓的自然年表现不同。",
        preferred=[
            "历史综合名次",
            "研究范围",
            "申万二级全期胜率%",
            "申万二级全期累计%",
            "申万二级全期最大回撤%",
            "申万二级全期已结笔数",
            "细分行业全期已结笔数",
            "细分行业全期胜率%",
            "细分行业全期累计%",
            "细分行业全期最大回撤%",
            *AXES.values(),
        ],
        doc="research/subjective/CORE_RESULTS.md",
    )
    core_diagnostics(book)
    for key, title, note in [
        (
            "single_axis",
            "单维度替换",
            "只改变一项条件。指定方案、来源、区间后查看邻近取值。",
        ),
        ("wave_neighbors", "等待下一轮 · 邻近参数", "下一轮扩展方案的单参数变化。"),
        ("directions", "仓数与持有条件", "联合改变仓数和退出规则。"),
        (
            "wait_accounts",
            "等待板块再起 · 退出比较",
            "各组按新的退出规则独立重建资金账户。",
        ),
        ("annual_reset", "逐年空仓重启", "每年从空仓重新开始，跨年不承接旧仓。"),
        ("membership_delay", "行业名单延迟", "成分延迟后重新选择参照持仓。"),
        ("stress", "冻结方案压力测试", "按原研究给定的成交和持仓冲击重放。"),
        ("consistent_stress", "跨年方案压力测试", "使用原研究的压力情景。"),
        ("event_variants", "板块行情识别敏感性", "变化行情识别参数，再跑原账户。"),
        (
            "control_summary",
            "非核心与随机票对照",
            "对照相同入场条件下，股票池或排序的变化。",
        ),
        ("walk", "逐期滚动验证", "按当时以前的结果滚动选择。"),
        ("bracket", "止盈止损与期限邻域", "改变止盈、止损、持有上限及买入条件。"),
        ("neighborhood", "信号参数邻域", "原规则附近的连续阈值。"),
        ("open_stress", "开盘成交压力", "开盘成交约束下的账户敏感性。"),
    ]:
        labels = {
            "event_variants": {
                "n": "板块窗口日",
                "rise": "涨幅下限%",
                "edge": "领先市场百分点",
                "spacing": "确认间隔日",
                "claims": "角色记录",
                "center": "原设定",
            },
            "control_summary": CONTROL,
            "single_axis": {"default": "原设定"},
        }
        preferred = (
            (
                "source",
                "strategy",
                "period",
                "dimension",
                "label",
                "default",
                "closed",
                "win",
                "total",
                "dd",
                "open",
            )
            if key in ("single_axis", "wave_neighbors")
            else ()
        )
        csv_table(
            book,
            key,
            "core",
            title,
            CORE + "/" + key + ".csv",
            note + " 使用原报告单位。复核期已参与历史研究。",
            core=True,
            doc="research/subjective/CORE_METHOD.md",
            labels=labels.get(key),
            preferred=preferred,
        )


CONTROL = {
    "actual": "原账户%",
    "runner": "首位替代股%",
    "market": "市场对照%",
    "noncore": "非核心对照%",
    "random_median": "随机累计中位数%",
    "p05": "随机累计P5%",
    "p95": "随机累计P95%",
    "pct_below": "随机弱于原方案%",
    "random_win": "随机胜率中位数%",
    "random_trades": "随机笔数中位数",
}


def core_diagnostics(book):
    """保留原交互看板的星期对照、参数分布，补充开盘、因子和等待行情的独立诊断。"""
    method = "research/subjective/CORE_METHOD.md"

    def report(key, title, note, labels, preferred=()):
        csv_table(
            book,
            key,
            "core",
            title,
            CORE + "/" + key + ".csv",
            note,
            core=True,
            preferred=preferred,
            doc=method,
            labels=labels,
        )

    pairs = [("sw_", "申万"), ("fine_", "细分")]
    by_source = {
        k + t: label + u
        for k, label in pairs
        for t, u in {
            "median": "累计中位数%",
            "p10": "累计P10%",
            "p90": "累计P90%",
            "win": "胜率中位数%",
            "dd": "回撤中位数%",
            "closed": "已结中位数",
            "total": "累计中位数%",
            "2026_total": "2026 重启累计中位数%",
            "short_total": "47 日重启累计中位数%",
        }.items()
    }
    report(
        "joint_summary",
        "弹性股持有 1 日 · 信号星期对照",
        "每个星期分别计算 59,049 组参数。两源均正且胜率不低于 55% 的组合单列，收益和胜率为中位数。星期指收盘信号日。",
        {
            **by_source,
            "count": "组合数",
            "positive": "两源均正",
            "positive_and_win55": "两源均正且胜率均 ≥55% 的组合数",
        },
    )
    report(
        "dimensions",
        "主搜索 · 11 维参数分布",
        "前六项基于完整基础网格，后五项基于入围的 96 个选股条件。中位数只看两源各已结至少 75 笔的组合，历史达标数按原门槛计算。",
        {
            **by_source,
            "n": "组合数",
            "option": "编号",
            "liquid": "两源各 ≥75 笔",
            "pass_all": "历史达标数",
            "both_positive": "两源均正",
            "both_recent": "两源2026均正",
            "return_p90": "较低累计P90%",
        },
        (
            "dimension",
            "label",
            "n",
            "liquid",
            "pass_all",
            "sw_total",
            "sw_win",
            "fine_total",
            "fine_win",
        ),
    )
    report(
        "friday_split",
        "周五短持 · 盘中与隔夜收益",
        "按真实成交日拆分，两段包含现金，按复利相接。周一是买入日，节假日可能顺延。",
        {
            "days": "入场日数",
            "profitable_days": "盈利日数",
            "monday": "周一买入笔数",
            "in_day": "日内累计%",
            "overnight": "隔夜累计%",
        },
    )
    report(
        "friday_sessions",
        "周五短持 · 按入场日分解",
        "从前日账户收盘权益，经入场当日收盘到下一开盘。包含现金，逐日分解与净值一致。",
        {
            "entry": "买入日",
            "exit": "卖出日",
            "weekday": "买入星期",
            "in_day": "日内%",
            "overnight": "隔夜%",
        },
    )
    report(
        "factor_summary",
        "复权因子与昨收桥接核对",
        "对比两种价格处理下的账户结果。差异列为百分点，交易重合度按原表。",
        {
            "original": "原累计%",
            "reference": "参考累计%",
            "diff_pp": "差异百分点",
            "crossed": "持有期跨异常因子记录",
        },
    )
    report(
        "wave_stress",
        "等待下一轮 · 压力测试",
        "合表历史首名的成交压力试验，含事后选择。",
        {},
    )
    report(
        "wait_summary",
        "同一买点等待下一轮 · 事件分组",
        "各入场独立跟踪，收益统计含期末估值。按之后是否触发新行情分组仅供事后诊断，不能用作入场过滤。",
        {
            "n": "入场笔数",
            "hit": "板块触发",
            "avg": "笔均%",
            "median": "中位数%",
            "positive": "正收益占比%",
            "above10": "至少10%占比%",
            "above20": "至少20%占比%",
            "draw20": "收盘曾亏20%占比%",
            "days": "平均持有日",
        },
    )
    report(
        "wait_entries",
        "同一买点等待下一轮 · 逐笔跟踪",
        "固定入场的独立事件。含期末未结浮动，成交可重叠。板块再次触发的信息只用于退出和分组。",
        {
            "entry": "入场日",
            "code": "股票",
            "group": "板块编号",
            "confirm": "再确认日",
            "triggered": "是否触发",
            "asof": "退出或估值日",
            "reason": "原因",
            "held": "持有日",
            "ret": "含估值收益%",
            "worst_close": "最差收盘%",
            "best_close": "最佳收盘%",
            "sector_change": "板块变化%",
        },
    )
    report(
        "placebo_summary",
        "非核心与随机对照 · 补充组",
        "周二低吸与周五短持的随机对照。每个来源和窗口单独统计。",
        CONTROL,
    )
    report(
        "matched_intervals",
        "同业配对 · 日期分块区间",
        "入场日分块抽样，差值以百分点计。",
        {
            "matched_fills": "配对成交",
            "days": "日期数",
            "mean_pp": "平均百分点",
            "median_pp": "中位百分点",
            "p025": "P2.5 百分点",
            "p975": "P97.5 百分点",
            "trials": "抽样次数",
        },
    )
    report(
        "transfer",
        "跨市场范围对照",
        "按原研究替换股票范围，保留原始分组标签。",
        {"universe": "股票范围"},
    )
    report(
        "weekly",
        "周五短持 · 个股参数压力",
        "固定板块定义后变化个股和入场阈值。绝对涨幅为小数，开盘上限基点以 10000 为 100%。",
        {
            "vol": "波动率窗口日",
            "amount_days": "平均成交额窗口日",
            "amount_ratio": "成交额比上限",
            "move": "5 日绝对涨幅上限",
            "sse_ma": "上证均线日",
            "cap_bp": "开盘上限基点",
            "center": "原设定",
        },
    )
    report(
        "controls",
        "非核心与随机票对照 · 分次结果",
        "原研究每次随机对照的完整账户汇总。模型和轮次沿用原名。",
        {"trial": "轮次", "rows": "候选记录数"},
    )


def p01_tables(book):
    cases = [p for p in book.profiles if p["group"] == "p01"]
    book.table(
        "p01-cases",
        "p01",
        "P01 · 时点、换仓与费用对照",
        [
            "方案",
            "类别",
            "状态",
            "已结",
            "胜率%",
            "累计%",
            "最大回撤%",
            "笔均%",
            "期末未结",
            "费用",
            "开仓",
            "附加条件",
            "说明",
        ],
        [
            [
                p["title"],
                p["family"],
                p["status"],
                *[p["metrics"][k] for k in ("n", "win", "total", "dd", "mean", "open")],
                p["cost"],
                p["rules"].get("开仓"),
                p["rules"].get("试验变更"),
                p["note"],
            ]
            for p in cases
        ],
        "各行可查看对应回放。历史审计包含事后成分，不能当作标准口径。按手计算与费率近似需分开看。",
        ["docs/P01_TIMING.md", "docs/V7_STRATEGY.md"],
        ids=[p["id"] for p in cases],
        sources=[p["files"][0] for p in cases],
    )
    library = load_json("docs/STRATEGY_LIBRARY.json")
    book.table(
        "library",
        "p01",
        "策略与实验档案",
        library["header"],
        library["rows"],
        "原始档案含规则组件和历史版本，应用状态以配置和当前说明为准。156 笔冻结档含事后成分。",
        ["docs/STRATEGY_LIBRARY.json", "docs/P01_TIMING.md"],
    )
    for key, title, file in [
        ("pareto", "组合前沿 · 中文参数", "factorial/pareto_parameters"),
        ("extended", "扩展网格 · 分期", "factorial/extended_core/pareto_periods"),
        ("auction", "集合竞价与成交情景", "auction_execution/ranked_profiles"),
        ("capital", "竞价资金参与率", "auction_execution/p01_capital_participation"),
        ("ablation", "规则移除与替换", "factorial/ablation"),
        ("ablation_pairs", "规则移除 · 配对检验", "factorial/ablation_pairs"),
        ("moving", "均线多头邻域", "factorial/neighborhood/stock_bull"),
        ("family-exits", "买入类型与退出", "factorial/families/baseline_exits"),
        ("capacity", "资金容量", "factorial/capacity/periods"),
        ("sensitivity", "板块映射敏感性", "factorial/sector_sensitivity/periods"),
    ]:
        csv_table(
            book,
            key,
            "p01",
            title,
            "reports/v7_" + file + ".csv",
            HISTORY,
            preferred=[
                "scenario",
                "rank",
                "profile",
                "qualified",
                "full_n",
                "full_win",
                "full_net",
                "full_dd",
            ]
            if key == "auction"
            else (),
        )
    for key, title, path in [
        ("v7-front", "边界网格 · 含回撤", "frontier"),
        ("v7-align", "买点排列", "alignment/entry"),
        ("v7-exit", "卖点排列", "alignment/exit"),
    ]:
        f = f"reports/v7_{path}/results.json"
        windows = ["full", "train", "2025", "2026"]
        columns = ["参数 ID"] + [
            h + k
            for h in ["全期", "训练", "2025", "2026"]
            for k in ["笔数", "胜率%", "净累计%", "回撤%"]
        ]
        rows = [
            [name] + [r[w].get(k) for w in windows for k in ("n", "win", "net", "dd")]
            for name, r in load_json(f)["results"].items()
        ]
        book.table(key, "p01", title, columns, rows, HISTORY, [f])
    files, rows = [], []
    for d in ["core", "families", "extended_core", "extended_families"]:
        f = f"reports/v7_factorial/{d}/summary.json"
        files.append(f)
        v = load_json(f)
        for n, s in v["selected"].items():
            r = s.get("risk", {})
            rows.append(
                [
                    d,
                    v["unique_pairs"],
                    n,
                    s["full"]["n"],
                    s["full"]["win"],
                    s["full"]["net"],
                    s["2025"]["net"],
                    s["2026"]["net"],
                    s["buy"],
                    s["sell"],
                    *(
                        r.get(k)
                        for k in ("stop_loss", "take_profit", "trail_give", "max_hold")
                    ),
                ]
            )
    book.table(
        "factorial",
        "p01",
        "买点 × 卖点 × 风控 · 入选组合",
        [
            "网格",
            "原网格组合数",
            "选取条件",
            "已结",
            "净胜率%",
            "净累计%",
            "2025 净累计%",
            "2026 净累计%",
            "买点",
            "卖点",
            "止损%",
            "止盈%",
            "回撤%",
            "期限",
        ],
        rows,
        HISTORY + "这些超大网格只纳入原报告入选行，组合数为各自网格的规模。",
        files,
    )
    path = "reports/v7_sector_comparison/comparison.json"
    rows = [
        [
            k,
            v["net_cum_pct"],
            v["mdd_net_nav_pct"],
            v["closed_net_win_pct"],
            *v["net_by_year_pct"].values(),
        ]
        for k, v in load_json(path)["results"].items()
    ]
    book.table(
        "sw-legacy",
        "p01",
        "行业分类与 ETF 口径",
        [
            "口径",
            "净累计%",
            "净回撤%",
            "净胜率%",
            "2022%",
            "2023%",
            "2024%",
            "2025%",
            "2026%",
        ],
        rows,
        HISTORY,
        [path],
    )


def breakdowns(book):
    # H01 的原表压力测试按平仓序列计算，不混用补算的收盘回撤。
    execution, band, nxt, tail = map(load_json, (H01, VOLUME, NEXT, TAIL))
    rows, ids = [], []
    cases = {
        "base": band["arms"]["baseline"],
        "moderate": band["arms"]["moderate"],
        "limit": execution["variants"]["avoid_limit_down"],
        "early": execution["variants"]["early_pullback"],
    }
    for key in ("baseline", "moderate"):
        cases["open-" + key] = nxt["arms"][key]["next_open"]
        cases["rise-" + key] = tail["groups"][key]["arms"]["trial"]
    index = {p["id"]: p for p in book.profiles}
    for code, data in cases.items():
        p = index["hmq-" + code]
        for key, label in [
            ("full", "全期"),
            ("before", "截至 2024"),
            ("after", "2025 起"),
            ("gross", "不扣费用"),
            ("double_slippage", "双倍滑点"),
            ("drop_best_three", "去最佳三笔"),
        ]:
            if key not in data:
                continue
            v = data[key]
            rows.append(
                [
                    p["title"],
                    label,
                    v["closed"],
                    v["open"],
                    v["win_pct"],
                    v["mean_pct"],
                    v["net_pct"],
                    -v["realized_mdd_pct"],
                ]
            )
            target = p["id"] + "-" + key
            ids.append(target if target in index else p["id"])
    book.table(
        "hmq-check",
        "hmq",
        "H01 分段、费用与极值",
        ["方案", "口径", "平仓", "未结", "胜率%", "笔均%", "累计%", "平仓点回撤%"],
        rows,
        "原报告只按平仓点计回撤。去最佳三笔不重新选股。分段行链接基准全期，三类压力行链接各自独立结果。",
        [H01, VOLUME, NEXT, TAIL],
        ids=ids,
    )
    for group, name, split in (
        ("theme", "V7 事件", "20250101"),
        ("blog", "微博文字", "20261001"),
    ):
        rows, ids = [], []
        for p in book.profiles:
            if (
                p["group"] != group
                or group == "blog"
                and not p["id"].startswith("weibo-")
            ):
                continue
            for label, keep in [
                ("全期", lambda d: True),
                ("前段", lambda d: d < split),
                ("后段", lambda d: d >= split),
            ]:
                items = [r for r in p["rows"] if keep(r[2])]
                days, vals = defaultdict(list), []
                for r in items:
                    if r[3]:
                        days[r[2]].append(r[4])
                        vals.append(r[4])
                by_day = [statistics.fmean(v) for v in days.values()]
                n = len(vals)
                avg = statistics.fmean
                rows.append(
                    [
                        p["title"],
                        label,
                        n,
                        len(items) - n,
                        len(by_day),
                        100 * sum(v > 0 for v in vals) / n if n else None,
                        avg(vals) if n else None,
                        avg(by_day) if n else None,
                        avg(sorted(by_day)[:-1]) if len(by_day) > 1 else None,
                        avg(by_day) - 0.20 if n else None,
                    ]
                )
                ids.append(p["id"])
        files = (
            [BASE, TOUCH, FROM_ABOVE, FRONT]
            if group == "theme"
            else [
                BLOG + "/events.json",
                FRESH,
                BLOG + "/approximation.json",
                "research/cross_platform/weibo_kol_portfolio.py",
            ]
        )
        book.table(
            group + "-periods",
            group,
            name + " · 分段与集中度",
            [
                "方案",
                "分段",
                "已结",
                "未结",
                "入场日",
                "胜率%",
                "笔均%",
                "日等权%",
                "去最佳日%",
                "加费后日均%",
            ],
            rows,
            f"入场日自 {split} 起为后段。按有已结交易的入场日等权，去最佳日和每笔加费 0.2 个百分点分别计算。"
            "组间事件重叠，不能累加。打开方案查看全期。",
            files,
            ids=ids,
        )
    rows, ids = [], []
    for family in ("D01", "D02"):
        for stage, label in STAGE.items():
            report = load_json(f"artifacts/discovery/{family}/{stage}/result.json")
            for code, v in report["period"].items():
                rows.append(
                    [
                        family,
                        code,
                        {
                            "develop": "2022–2024 开发",
                            "select": "2025 筛选",
                            "verify": "2026 复核",
                        }[stage],
                        v["n"],
                        v["win_pct"],
                        v["mean_net_pct"],
                        v["net_pct"],
                        v["drawdown_pct"],
                        v["score"],
                    ]
                )
                ids.append(f"{family.lower()}-{stage}-{code}")
    book.table(
        "discovery",
        "discovery",
        "D01 与 D02 · 分段选择",
        ["方向", "方案", "分段", "已结", "胜率%", "笔均%", "净累计%", "回撤%", "评分"],
        rows,
        "按原阶段报告只列该段成绩。点击方案查看从 2022 年起连续持仓的账户。未入围的候选未继续试跑。",
        ["artifacts/discovery/REPORT.md", "research/discovery/README.md"],
        ids=ids,
    )


def topical(book):
    source = "research/theme_intraday/core_pool_corrected.json"
    records = load_json(source)["results"]
    book.table(
        "pool",
        "theme",
        "盘中核心池 · 静态回填诊断",
        ["方法", "段数", "核心票%", "全体%", "差值百分点", "跑赢比例%"],
        [
            [k, r["n"], r["core"], r["all"], r["excess_pp"], r["outperform_pct"]]
            for k, r in records.items()
        ],
        "含静态事后名单。仅用来检查核心池与板块同期的差别，非交易回报。",
        [source],
    )
    source = "research/anan_distill/results.json"
    book.table(
        "anan",
        "blog",
        "公开规则 · 阿楠负对照",
        [
            "规则",
            "期数",
            "平均股数",
            "期均收益%",
            "期均基准%",
            "期均超额%",
            "跑赢比例%",
            "t 值",
            "p 值",
        ],
        [
            [
                t[k]
                for k in (
                    "name",
                    "n_periods",
                    "avg_names",
                    "mean_ret_pct",
                    "mean_bench_pct",
                    "mean_excess_pct",
                    "hit",
                    "t",
                    "p",
                )
            ]
            for t in load_json(source)["strategies"]
        ],
        "发布后规则的量化近似，命中率按跑赢基准的期数统计。仅检验规则，不能推断本人账户。",
        [source, "research/anan_distill/README.md"],
    )
    # 教学规则新版只在文档中保存重算汇总，旧版 JSON 条件不同，不得混用。
    source = "distillation/reports/legacy/UP_DISTILL_V1.md"
    rows = []
    for line in (ROOT / source).read_text("utf8").splitlines():
        parts = [x.strip() for x in line.strip("|").split("|")]
        if len(parts) == 4 and all(len(x.split("/")) == 3 for x in parts[1:]):
            for horizon, item in zip((3, 5, 10), parts[1:]):
                n, mean, win = [
                    x.strip().rstrip("%").replace("−", "-") for x in item.split("/")
                ]
                if n.isdigit():
                    rows.append([parts[0], horizon, int(n), float(mean), float(win)])
    book.table(
        "up-teach",
        "blog",
        "UP 教学规则 · U1 至 U4",
        ["规则", "持有日", "样本", "笔均%", "胜率%"],
        rows,
        "主板非 ST · 教学形态的日线近似。取最新规则文档的复核表。",
        [source, "research/up_distill/screen_titles.py"],
    )
    source = "reports/ql_title_index_summary.json"
    book.table(
        "ql-index",
        "blog",
        "标题情绪与次日上证",
        ["标签", "样本", "开盘至收盘均值%", "上涨比例%"],
        [
            [k, v["n"], *[v["next_open_to_close"][i] for i in ("mean", "win")]]
            for k, v in load_json(source)["labels"].items()
        ],
        "标题标签存在事后分类，仅观察次日上证指数。",
        [source, "distillation/reports/legacy/QL_DISTILL_V1.md"],
    )
    source = "artifacts/magic_formula_backtest.json"
    book.table(
        "magic",
        "archive",
        "神奇公式 · 年度调仓",
        ["调仓起日", "财报期", "只数", "持有期收益%", "期末净值"],
        [
            [r[k] for k in ("rebalance", "period", "n", "ret", "equity")]
            for r in load_json(source)["rows"]
        ],
        "Top 30 等权。收盘买卖，未扣成本。调仓日是区间开始时间。",
        [source, "research/magic_formula/README.md"],
    )
    source = "research/factor_lab/backtest.json"
    book.table(
        "factors",
        "archive",
        "因子实验 · 五分组与多空",
        [
            "因子",
            "期数",
            "IC 均值",
            "ICIR",
            "多空累计%",
            "最高组均值%",
            "最低组均值%",
            "等权均值%",
        ],
        [
            [
                r["factor"],
                r["periods"],
                r["ic_mean"],
                r["icir"],
                r["ls"].get("cum_pct"),
                r["avg_top_pct"],
                r["avg_bottom_pct"],
                r["avg_universe_pct"],
            ]
            for r in load_json(source)["factors"]
        ],
        "因子分组及多空组合属于研究诊断，交易限制与可投组合不同。",
        [source, "research/factor_lab/report.md"],
    )
    files = sorted((ROOT / "artifacts").glob("institutional_results*.json"))
    rows = []
    for f in files:
        for r in load_json(f)["reports"]:
            rows.append(
                [
                    f.stem.removeprefix("institutional_results").strip("_") or "初始",
                    *[
                        r.get(k)
                        for k in (
                            "name",
                            "n",
                            "win",
                            "mean",
                            "total",
                            "mdd",
                            "unresolved",
                        )
                    ],
                ]
            )
    book.table(
        "institution",
        "archive",
        "机构因子与模型",
        ["模型组", "方案", "笔数", "胜率%", "笔均%", "累计%", "回撤%", "未结"],
        rows,
        "特征组和时间隔离方式各异。原实验的统计口径不能代表 P01。",
        [*files, "research/institutional/README.md"],
    )


def add(book: Book):
    core_tables(book)
    p01_tables(book)
    breakdowns(book)
    topical(book)
    grid_profiles(book)
