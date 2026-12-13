"""多角色盘中事件、分类替换账户和执行压力。所有表均来自离线逐笔或日净值。"""

from .model import ROOT, load_json, read_csv, number
from .events import theme_trade, event_stats
from .role_lab import LAB, MIX, NAMES, NOTES, lookup, register

SUB = MIX + "/replacement/followup"
FREE = MIX + "/replacement/reconstructed"


def substitute(book, quotes):
    refs = lookup(SUB + "/slices.csv")
    for source, name in NAMES.items():
        for slots in (1, 3):
            for method, label, lo in (
                ("linked", "同群走弱退出", 5.5),
                ("entry", "原卖点", 5.5),
                ("strict", "同群走弱退出", 6),
            ):
                key = f"{method}-{source}-{slots}-100-open"
                yield register(
                    book,
                    quotes,
                    SUB,
                    refs[key, "full"],
                    f"{slots} 仓 · 同群涨 1% · {lo:g}% 突破 · {label} · {name}",
                    "P01 替换原概念门",
                    "事后筛选",
                    {
                        "同群": name
                        + "，观察信号前 1～120 日。剔除本股后同群均涨至少 1%。",
                        "买入": f"{lo:g}% < 涨幅 ≤ 9.5%，开盘涨幅 < 3%，保留逐日行业及排序。",
                        "退出": "保留回撤与到期，弹性或小弟走弱取代普通卖点。"
                        if method != "entry"
                        else "沿用 P01 卖点。",
                        "仓位": f"最多 {slots} 仓，按现金和已知空位排队。",
                    },
                    "所有市场状态都要求同群上涨，去除原概念门。行业表仍是补采记录。原始成员可得性和实盘成交均有限制。",
                    [
                        SUB + "/slices.csv",
                        SUB + "/minutes.csv",
                        MIX + "/replacement/comparison.csv",
                    ],
                )
    refs = lookup(FREE + "/accounts.csv")
    for source, name in NAMES.items():
        for sell, title in (
            ("weak", "同群走弱"),
            ("ma", "群组均线"),
            ("original", "个股规则"),
        ):
            key = f"unclassified-{source}-550-300-profile-p01-{sell}"
            yield register(
                book,
                quotes,
                FREE,
                refs[key, "full"],
                f"重建群组 · {title} · {name}",
                "P01 替换行业与概念",
                "事后筛选",
                {
                    "同群": name
                    + "，同群替代原行业，移除原概念门。波段、同行和低点均以信号当时为限。",
                    "条件": "剔除本股，重算 250 日内低点、趋势、量能、上证多头联动及前五日排序。",
                    "买入": "5.5% < 涨幅 ≤ 9.5%，开盘涨幅 < 3%，单仓。",
                    "卖出": title + "，保留回撤和到期。",
                },
                "同群要求导致部分候选失去资格。价格联动不用分类名，主题代理仍有目录偏差。仅作行业替换对照。",
                [FREE + "/accounts.csv", FREE + "/proof.json"],
            )


def execution_table(book):
    paths = [MIX + "/execution/comparison.csv", SUB + "/minutes.csv"]
    data = []
    for i, path in enumerate(paths):
        for row in read_csv(path):
            if row["scale"] != "1.0" or row["slots"] == "2":
                continue
            kind = dict(
                p01="标准 P01",
                linked="5.5% 联动",
                entry="只改买点",
                strict="6% 联动",
                loose="5% 联动",
            )[row["method"]]
            if i:
                kind = "同群涨 1% · " + kind
            clock = row["minute"]
            when = "开盘" if clock == "open" else clock[:2] + ":" + clock[2:]
            data.append(
                [
                    kind,
                    "无"
                    if row["method"] in ("p01", "entry") and i == 0
                    else NAMES[row["source"]],
                    int(row["slots"]),
                    when,
                    "基准" if number(row["cost"]) < 0.5 else "双倍滑点",
                    *[
                        number(row[k])
                        for k in ("closed", "win", "total", "dd", "missed", "delayed")
                    ],
                ]
            )
    book.table(
        "role-minutes",
        "p01",
        "联动组合 · 交易时间压力",
        [
            "条件",
            "角色库",
            "仓数",
            "分钟末标签",
            "费率",
            "平仓",
            "净胜率%",
            "累计%",
            "回撤%",
            "买单受阻",
            "延迟次数",
        ],
        data,
        "开盘为日线原价，其余取该分钟第一笔价格代理。09:36 对应开盘约 5 分钟后。买单开盘和执行价均须通过放弃线。无有效成交不模拟成交。每一行重放整个账户。",
        [*paths, NOTES[0]],
    )


def minute_events(book):
    path = LAB + "/display/minute.json"
    if not (ROOT / path).is_file():
        return
    item = load_json(path)
    if item["role_rules"] != "rotation-v3":
        raise ValueError("分钟多角色版本不符")
    for mode, label in (
        ("correlation", "价格代理"),
        ("observed", "实录成员"),
        ("static", "静态回填"),
    ):
        for code, suffix in (("touch", "回踩"), ("confirm", "回踩再确认")):
            records = [
                d
                for d in item["details"]
                if d["membership"] == mode and d["strategy"] == code
            ]
            if len({(t["code"], t["date"]) for t in records}) != len(records) or any(
                t["confirmed"] >= t["date"] for t in records
            ):
                raise ValueError("盘中多角色事件的时点或唯一性异常")
            book.profile(
                f"multirole-{mode}-{code}",
                "theme",
                "多角色 · " + label + " · " + suffix,
                mode="event",
                family="多角色 · " + label,
                status="偏差对照" if mode == "static" else "研究复核",
                rows=[theme_trade(t) for t in records],
                expected=event_stats(item["variants"][mode + "|" + code]),
                tol=0.0051,
                sample=[item["from"], item["through"]],
                cost=f"往返 {item['cost']:.2%} · 逐笔扣费",
                price="原价分钟 · 两端因子换算",
                rules={
                    "角色": "同一轮的所有角色都保留，按代码归并。",
                    "触发": "前排触板后，其他中军或弹性股 " + suffix,
                    "买入": "下一分钟开盘，最晚 11:30。组内同股同日去重。",
                    "卖出": "下个可卖交易日开盘。",
                },
                note={
                    "observed": "实际成员留存时间短。",
                    "correlation": "相关性仅为成分代理。",
                    "static": "含事后成分。",
                }[mode]
                + "逐笔样本重叠，不能作为账户累计收益。V7 单角色旧结果单列。",
                files=[path, "research/theme_intraday/BACKTEST_V7.md"],
                archive=mode == "static",
            )


def focused_tables(book):
    """局部探索与多次比较单列，避免把不同网格的买点 25 当成同一个阈值。"""
    import pandas as pd
    from research.concept_roles.rotation.rules import LABEL
    from research.p01.roles import labels

    def outcomes(row):
        n = int(number(row["full_closed"]))
        return [
            n,
            100 * number(row["full_win"]) if n else None,
            *[
                100 * number(row[c])
                for c in (
                    "full_total",
                    "full_dd",
                    "train_total",
                    "screen_total",
                    "review_total",
                    "short_total",
                )
            ],
        ]

    columns = [
        "全期已结",
        "胜率%",
        "累计%",
        "回撤%",
        "开发%",
        "2025%",
        "2026%",
        "47 日%",
    ]
    path = MIX + "/frontier/local.parquet"
    local = pd.read_parquet(ROOT / path)
    if (
        len(local) != 13_104
        or local.duplicated(["source", "low", "high", "gap", "sell"]).any()
    ):
        raise ValueError("局部网格行数或唯一性错误")
    book.table(
        "role-local",
        "p01",
        "原排序 · 5.5% 附近买卖点",
        [
            "角色库",
            "涨幅大于%",
            "涨幅不超过%",
            "开盘低于%",
            "卖点",
            *columns,
            "去最佳三笔%",
            "双倍滑点%",
        ],
        [
            [
                NAMES[r.source],
                r.low,
                r.high,
                r.gap / 100,
                labels.SELLS[r.sell],
                *outcomes(r._asdict()),
                100 * r.full_drop3,
                100 * r.stress_total,
            ]
            for r in local.itertuples(index=False)
        ],
        "标准 P01 门，信号前 1～120 日同群，单仓。选价格联动、5.5、9.5、3 和跟随弱替代普通卖点，可复查首页单仓。分段空仓重启，均为事后筛选。",
        [path, NOTES[0]],
    )
    path = LAB + "/diagnostics/axes.csv"
    cases = {
        "base": "基础",
        "safety": "风险过滤",
        "locked": "冻结项",
        "coverage": "覆盖对照",
    }
    rows = []
    for r in read_csv(path):
        case, source = r["case"].split("-")
        rows.append(
            [
                cases[case],
                NAMES[source],
                LABEL[r["axis"]],
                r["term"],
                "原值" if r["original"] == "True" else "替换值",
                *outcomes(r),
            ]
        )
    book.table(
        "role-axes",
        "core",
        "独立角色 · 每次只换一个参数",
        ["参照", "角色库", "维度", "条件", "参数", *columns],
        rows,
        "每次仅改变指定维度。原值会在不同维度重复。各分段从空仓重启，不能将不同列拼接为一个连续账户。",
        [path, NOTES[1]],
    )
    path = MIX + "/selection_risk/summary.csv"
    extended = ADDON + "/selection.csv"
    families = {
        "pooled": "交叉与局部合并",
        "local": "两库局部",
        "local-peer": "价格局部",
        "local-theme": "主题局部",
        "expanded": "含 5.5% 附加交叉",
        "extension": "仅 5.5% 附加交叉",
        "grid": "全部交叉",
        "standard": "标准门交叉",
        "no_concept": "去概念门交叉",
        "market": "主板替代分类交叉",
    }
    book.table(
        "role-risk",
        "p01",
        "中心化分块重抽 · 选参风险",
        [
            "搜索范围",
            "对照",
            "块长",
            "参数行",
            "重抽数",
            "单条达标%",
            "搜索后达标%",
            "达到表内最高%",
            "单条对数差",
            "本表最高对数差",
            "最高行",
        ],
        [
            [
                families[r["family"]],
                {"P01": "原 P01", "same_buy": "各自恢复原卖点"}[r["base"]],
                int(r["block"]),
                int(r["rows"]),
                int(r["trials"]),
                *[
                    100 * int(r[c]) / int(r["trials"])
                    for c in ("candidate_hits", "against_probe", "against_peak")
                ],
                number(r["observed_log"]),
                number(r["peak_log"]),
                r["winner"],
            ]
            for r in [*read_csv(path), *read_csv(extended)]
        ],
        "单条指固定 5.5% 价格联动单仓。对日收益差去均值，同步重抽连续交易日。达标指重抽差值不低于单条实际对数收益差。搜索后取每次该范围最大值。频率不能解释为未来亏损概率。",
        [path, extended, NOTES[0]],
    )


def opportunity_tables(book):
    """交易机会层面相同入场配对和同日对照。不得据此换算账户复利。"""
    from research.p01.roles import labels

    path = MIX + "/opportunity/paired.csv"
    buy = {"p01": "原 P01", "limit": "5.5% 限涨限开"}
    scope = {"filled": "原卖点账户买到", "first": "每天首名", "all": "全部能买"}
    stage = {"full": "全期", "train": "2022–2024", "screen": "2025", "review": "2026"}
    book.table(
        "role-opportunity",
        "p01",
        "固定候选 · 每天的首名与全部机会",
        [
            "买点",
            "机会",
            "角色库",
            "入场期",
            "卖点对照",
            "卖点",
            "入场日数",
            "配对",
            "未结",
            "对照胜率%",
            "净胜率%",
            "对照笔均%",
            "笔均%",
            "笔均差pp",
            "按日均差pp",
            "2.5分位pp",
            "97.5分位pp",
            "提前",
            "提前者均差pp",
            "推迟",
            "推迟者均差pp",
            "改善",
            "恶化",
        ],
        [
            [
                buy[r["rule"]],
                scope[r["scope"]],
                NAMES[r["source"]],
                stage[r["stage"]],
                labels.SELLS[int(r["base"])],
                labels.SELLS[int(r["sell"])],
                *[
                    number(r[k])
                    for k in (
                        "days",
                        "pairs",
                        "unfinished",
                        "base_win",
                        "win",
                        "base_mean",
                        "mean",
                        "delta",
                        "daily",
                        "lo",
                        "hi",
                        "earlier",
                        "early_mean",
                        "later",
                        "late_mean",
                        "better",
                        "worse",
                    )
                ],
            ]
            for r in read_csv(path)
        ],
        "收盘先排序，开盘受阻不递补。每天首名、全部能买均忽略资金是否占用。按入场日分段并跟踪退出，按日先取均值再计算差值。全期用 20 日块重抽给出分位数，未校正选参。pp 为百分点。",
        [path, NOTES[0]],
    )
    path = MIX + "/opportunity/same_day.csv"
    groups = {
        "core": "核心 vs 普通成员",
        "sealed": "龙头封 vs 未封",
        "not_weak": "跟随未弱 vs 弱",
        "positive": "同群均涨至少1% vs 不足",
    }
    book.table(
        "role-sameday",
        "p01",
        "信号日同时可比 · 选股信息",
        [
            "买点",
            "角色库",
            "分组",
            "卖点",
            "同日可比天数",
            "前组笔数",
            "后组笔数",
            "前组均值%",
            "后组均值%",
            "按日均差pp",
            "2.5分位pp",
            "97.5分位pp",
        ],
        [
            [
                buy[r["rule"]],
                NAMES[r["source"]],
                groups[r["group"]],
                labels.SELLS[int(r["sell"])],
                *[
                    number(r[k])
                    for k in (
                        "days",
                        "yes",
                        "no",
                        "yes_mean",
                        "no_mean",
                        "daily",
                        "lo",
                        "hi",
                    )
                ],
            ]
            for r in read_csv(path)
        ],
        "只比较同日两组都有可成交样本的情况。每日每组等权、对日期等权。按日均差为前组减后组，pp 为百分点。属于事后诊断，不能按次日能否成交倒选股票。",
        [path, NOTES[0]],
    )


ADDON = MIX + "/conditioned"
CASES = ADDON + "/evidence"


def extra_accounts(book, quotes):
    """同一 5.5% 买点下角色过滤、排序以及两者联动，注明全期事后筛选。"""
    from .role_lab import STAGES

    refs = lookup(CASES + "/accounts.csv")
    for source, group in NAMES.items():
        for pool, gate, title in (
            (0, 4, "避跟随弱"),
            (12, 0, "同群强优先"),
            (12, 4, "同群强优先并避跟随弱"),
        ):
            for sell, label in ((19, "跟随弱替代"), (0, "原卖点")):
                for size in (1, 3):
                    key = f"cond-{source}-{pool}-{gate}-{sell}-{size}"
                    stages = STAGES if gate and sell else ("full",)
                    for stage in stages:
                        yield register(
                            book,
                            quotes,
                            CASES,
                            refs[key, stage],
                            f"{size} 仓 · {title} · {label} · {group}",
                            "P01 限涨后再加角色",
                            "事后筛选",
                            {
                                "买点": "5.5% < 信号日涨幅 ≤ 9.5%，成交开盘涨幅 < 3%。",
                                "同群": group
                                + "，信号前 1～120 日锁定一轮，剔除本股。",
                                "候选": "当日同群至少四只、六成上涨且均涨至少 1% 时提前，同档保留原顺序。"
                                if pool
                                else "P01 原排序",
                                "入场附加": "信号日同群弹性或小弟有一组弱则剔除。"
                                if gate
                                else "不另筛选",
                                "走弱": "该组至少两只可观察，至少六成下跌，等权平均涨幅 ≤ −1%。缺少同伴时不触发。",
                                "卖点": "走弱替换普通卖点，保留回撤及到期。"
                                if sell
                                else "原 P01 卖点",
                                "仓位": f"{size} 仓，收盘已占用的名额不提前释放。",
                            },
                            ("价格联动单仓 12/4/19，本地配置从 2026-12-14 收盘起生效，平台部署另查。此处为研究回放，2026 年参与选参，未叠加实盘账户停机。"
                             if key == "cond-peer-12-4-19-1" else
                             "交叉表结果已知后再做的对照。两库均未找到同时提升主例胜率和收益且不增加回撤的同一组参数。仅作研究。"),
                            [
                                CASES + "/accounts.csv",
                                CASES + "/changes.csv",
                                CASES + "/minutes.csv",
                                ADDON + "/cross.csv",
                                "research/p01/roles/CONDITIONAL.md",
                            ],
                            stage,
                        )


def extra_tables(book):
    import pandas as pd
    from research.p01.roles import conditioned, labels

    files = [ADDON + "/" + src + ".parquet" for src in NAMES]
    rows = []
    for path, name in zip(files, NAMES.values(), strict=True):
        frame = pd.read_parquet(ROOT / path)
        if len(frame) != 14784 or frame.duplicated(["pool", "gate", "sell"]).any():
            raise ValueError("5.5% 附加条件列缺失或重复")
        rows.extend(
            [
                [
                    name,
                    f"{r.pool} {labels.POOLS[r.pool]}",
                    f"{r.gate} {conditioned.NAMES[r.gate]}",
                    f"{r.sell} {labels.SELLS[r.sell]}",
                    int(r.full_closed),
                    r.full_win * 100 if r.full_closed else None,
                    *[
                        n * 100
                        for n in [
                            r.full_total,
                            r.full_dd,
                            r.full_drop3,
                            r.train_total,
                            r.screen_total,
                            r.review_total,
                            r.short_total,
                            r.stress_total,
                        ]
                    ],
                ]
                for r in frame.itertuples(index=False)
            ]
        )
    book.table(
        "role-extra",
        "p01",
        "5.5% 附加角色 · 候选、入场与退出",
        [
            "角色库",
            "候选",
            "附加条件",
            "卖点",
            "已结",
            "净胜率%",
            "累计%",
            "回撤%",
            "去最佳三笔%",
            "开发%",
            "2025%",
            "2026%",
            "47 日%",
            "双倍滑点%",
        ],
        rows,
        "固定标准门、5.5% < 涨幅 ≤ 9.5%、开盘涨幅 < 3%。0、0、19 为主例。0、4、19 只再避跟随弱，12、4、19 再加同群强优先。附加条件编号与完整联动网格的买点含义有区别。事后探索，分段重启。",
        [*files, ADDON + "/checks.json", "research/p01/roles/CONDITIONAL.md", NOTES[2]],
    )
    path = CASES + "/minutes.csv"
    book.table(
        "role-extra-time",
        "p01",
        "5.5% 附加角色 · 交易时间压力",
        [
            "角色库",
            "强优先",
            "避跟随弱",
            "卖点",
            "仓数",
            "分钟末标签",
            "平仓",
            "净胜率%",
            "累计%",
            "回撤%",
            "买单受阻",
            "延迟次数",
        ],
        [
            [
                NAMES[r["source"]],
                "是" if r["pool"] == "12" else "否",
                "是" if r["gate"] == "4" else "否",
                labels.SELLS[int(r["sell"])],
                int(r["slots"]),
                "开盘"
                if r["minute"] == "open"
                else r["minute"][:2] + ":" + r["minute"][2:],
                *[
                    number(r[c])
                    for c in ("closed", "win", "total", "dd", "missed", "delayed")
                ],
            ]
            for r in read_csv(path)
        ],
        "延迟买卖，从指定分钟首价尝试成交。09:36 对应开盘约五分钟后。开盘和执行时都须满足放弃线。往返 0.36908%。",
        [path, NOTES[0]],
    )
