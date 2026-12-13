"""固定入场与随机对照。仅显示补充试验，不按结果切换线上参数。"""

from .model import read_csv, number
from .role_lab import NAMES, SELLS, NOTES
from .role_diagnostics import ADDON, CASES


def variant(p, g):
    return {
        ("0", "0"): "原排序",
        ("0", "4"): "原排序并避弱",
        ("12", "0"): "同群强优先",
        ("12", "4"): "同群强优先并避弱",
    }[p, g]


def add(book):
    def register(key, file, title, columns, extract, note):
        path = CASES + "/" + file + ".csv"
        book.table(
            "role-" + key,
            "p01",
            title,
            columns,
            [extract(r) for r in read_csv(path)],
            note,
            [path, NOTES[2]],
        )

    def fields(r, names):
        return [number(r[key]) for key in names.split()]

    def plan(r):
        return [NAMES[r["source"]], variant(r["pool"], r["gate"])]

    register(
        "decisions",
        "decisions",
        "信号日候选 · 两个单仓的排序和拟单",
        [
            "角色库",
            "信号日",
            "原名次",
            "证券",
            "信号涨幅%",
            "确认日",
            "行情编号",
            "弹性有效",
            "弹性下跌",
            "弹性均涨%",
            "小弟有效",
            "小弟下跌",
            "小弟均涨%",
            "跟随弱",
            "同群有效",
            "同群上涨",
            "同群均涨%",
            "同群强",
            "0 / 4 / 19",
            "12 / 4 / 19",
            "次日",
            "事后开盘可买",
        ],
        lambda r: [
            NAMES[r["source"]],
            r["signal"],
            int(r["rank"]),
            r["code"],
            number(r["signal_pct"]),
            r["confirmed"] or None,
            int(r["wave"]) if int(r["wave"]) >= 0 else None,
            *fields(
                r, "flex_n flex_down flex_avg followers_n followers_down followers_avg"
            ),
            "是" if r["weak"] == "True" else "否",
            *fields(r, "n up average"),
            "是" if r["strong"] == "True" else "否",
            r["action_0"],
            r["action_12"],
            r["next_day"],
            "是" if r["eligible_open"] == "True" else "否",
        ],
        "两套单仓各自先避弱。0 按原序，12 先强后其余。日期可用八位数字搜索。只在收盘空仓时拟买首选。末列仅为事后价格与资格核对，不能参与排序或递补。缺少同伴不触发弱。",
    )
    diffs = ["天数", "改善", "恶化", "平均差（百分点）", "区间下沿", "区间上沿"]
    methods = {**SELLS, 39: "仅回撤及到期"}
    scopes = {"all": "所有信号日", "changed": "首选改变", "both": "首选改变且均可买"}
    register(
        "decision",
        "decision",
        "同一天选股 · 改变首选的效果",
        ["角色库", "新规则", "对照", "相同卖点", "日期范围", *diffs],
        lambda r: [
            *plan(r),
            variant(r["ref_pool"], r["ref_gate"]),
            methods[int(r["sell"])],
            scopes[r["scope"]],
            *fields(r, "days higher lower daily lo hi"),
        ],
        "按 5.5% 条件固定 188 个信号日，无名额与资金约束。每晚先锁定首选。无订单或开盘受阻记 0，不递补。平均差按新规则减对照计，按信号日重抽 20 日块。区间未校正筛选。不能连乘。",
    )
    register(
        "fixed",
        "fixed",
        "固定避弱或优先账户的买入 · 仅换卖点",
        [
            "角色库",
            "入场",
            "用谁的买入",
            "与哪个卖点比",
            "替换后净胜率%",
            "对照净胜率%",
            *diffs,
        ],
        lambda r: [
            *plan(r),
            methods[int(r["held_by"])],
            methods[int(r["against"])],
            *fields(r, "win19 win_ref days higher lower daily lo hi"),
        ],
        "固定单仓实际买入。将普通卖点替换为跟随弱后，分别减去每个对照的单笔净收益。都保留回撤与到期。按信号日重抽 20 日块。日期改变会影响后续开仓，需另看完整账户。",
    )

    def mask(r):
        _, source, pool, gate, _, size = r["case"].split("-")
        return [
            NAMES[source],
            variant(pool, gate),
            int(size),
            {"weak": "分年与原名次打乱避弱", "strong": "同一天打乱强股优先"}[r["key"]],
            *fields(r, "total trials median q025 q975 at_least all_three"),
        ]

    register(
        "shuffle",
        "gate_placebo",
        "买点检验 · 打乱同样多的排除或优先标记",
        [
            "角色库",
            "原条件",
            "仓数",
            "随机方式",
            "实际累计%",
            "次数",
            "随机中位%",
            "随机下沿%",
            "随机上沿%",
            "累计不低的次数",
            "三项不差的次数",
        ],
        mask,
        "卖点始终用真实同行。只在有足够同伴时置换。避弱按信号年份和原名次第 1、第 2、其余分层。优先按日期在避弱后置换。随机区间取 2.5% 至 97.5% 分位。三项指累计、胜率和回撤。",
    )
    register(
        "search",
        "search",
        "附加角色 · 各候选实际优势与搜索机会",
        [
            "角色库",
            "附加入场",
            "参照",
            "范围",
            "行数",
            "块长",
            "重抽数",
            "实际对数差",
            "单独达到",
            "范围内达到",
            "范围内达到占比%",
        ],
        lambda r: [
            *plan(r),
            {"P01": "标准 P01", "same_buy": "各自恢复原卖点"}[r["base"]],
            {"extension": "仅附加条件表", "expanded": "交叉、局部与附加"}[r["family"]],
            *fields(r, "rows block trials observed_log candidate_hits against_probe"),
            100 * int(r["against_probe"]) / int(r["trials"]),
        ],
        "单仓对参照的全期对数收益差。各条路径分别去均值，共用同一份日期重抽。统计单独看此候选或范围内最大值达到该门槛的次数。未包含所有人工试验，不代表实盘盈亏概率。",
    )
    axes = {
        "observed": "原条件",
        "buy_only": "只改避弱",
        "sell_only": "只改退出",
        "both": "同时改两端",
        "minimum": "最少人数",
        "down": "下跌比例",
        "fall": "均跌幅",
        "expiry": "天数 / 回撤%",
        "exception": "情绪与普通卖点",
    }
    kinds = {
        "original": "弹性或小弟",
        "leader": "龙头",
        "anchor": "中军",
        "flex": "弹性",
        "followers": "小弟",
        "all": "同群全体",
        "union": "弹性小弟合并去重",
        "noncore": "普通成员",
        "any_core": "核心去重",
        "market": "主板全体",
        "both": "弹性和小弟都弱",
        "never": "不使用走弱",
    }

    def rule(r):
        axis, v = r["axis"], r["value"]
        if axis == "exception":
            return {"1": "继续用普通卖点", "2": "取消情绪豁免", "3": "弱势退出也豁免"}[
                v
            ]
        if axis in ("down", "fall"):
            return f"{float(v) * 100:g}%"
        return kinds.get(v, v)

    register(
        "dependence",
        "dependence",
        "买前避弱与持有遇弱卖 · 更换同伴和退出参数",
        [
            "角色库",
            "原排序方案",
            "仓数",
            "改变项目",
            "设定",
            "平仓",
            "盈利",
            "净胜率%",
            "累计%",
            "回撤%",
        ],
        lambda r: [
            NAMES[r["source"]],
            variant(r["pool"], "4"),
            int(r["slots"]),
            axes[r["axis"]],
            rule(r),
            *fields(r, "closed wins win total dd"),
        ],
        "其余条件固定。以 5.5% 避弱方案为基准。更换比较对象仍要求至少两位同伴、六成下跌且等权均跌至少 1%。最少人数、下跌比例和均跌幅同时影响入场与退出。只作敏感性复查。",
    )

    register(
        "switches",
        "switches",
        "从 P01 到两个避弱单仓 · 逐项开关",
        [
            "角色库",
            "信号涨幅严格下界%",
            "信号涨幅上界",
            "开盘排除线%",
            "同群强优先",
            "买前避弱",
            "退出规则",
            "平仓",
            "盈利",
            "净胜率%",
            "累计%",
            "回撤%",
            "开关组合编号",
        ],
        lambda r: [
            NAMES[r["source"]],
            number(r["low"]),
            "9.5%" if r["high"] else "P01 原上限",
            number(r["gap"]),
            "是" if r["pool"] == "12" else "否",
            "是" if r["gate"] == "4" else "否",
            methods[int(r["sell"])],
            *fields(r, "closed wins win total dd mask"),
        ],
        "7 项开关各有两档，每库 128 个账户。0 为标准 P01，56 只避弱和替换普通卖点，63 再改三项价格条件，127 再加同群强优先。排序与入场在当晚决定，开盘只执行限价。用于归因。",
    )
    register(
        "effects",
        "effects",
        "各项改动平均贡献 · 从标准 P01 到避弱单仓",
        [
            "角色库",
            "目标",
            "改动",
            "对数差贡献",
            "对数差占比%",
            "净胜率提升（百分点）",
            "回撤减少（百分点）",
            "单独加入对数差",
            "最后加入对数差",
            "2022贡献",
            "2023贡献",
            "2024贡献",
            "2025贡献",
            "2026贡献",
        ],
        lambda r: [
            *plan(r),
            r["label"],
            *fields(
                r,
                "log_diff share win_points dd_points first_log last_log y2022 y2023 y2024 y2025 y2026",
            ),
        ],
        "同库同目标内，对每项改动取所有加入顺序的平均边际差。按日净值的自然对数分解复利。贡献相加为相对标准 P01 的对数差。占比不等于净利润分配，未校正参数选择。正值表示改善。",
    )


def original(book, quotes):
    from .role_lab import STAGES, lookup, register

    folder = ADDON + "/original"
    refs = lookup(folder + "/accounts.csv")
    for source, desc in NAMES.items():
        for pool in (0, 12):
            for sell, label in [
                (0, "原卖点"),
                (8, "原卖点加跟随弱"),
                (39, "仅回撤和到期"),
                (19, "跟随弱替代"),
            ]:
                key = f"orig-{source}-{pool}-4-{sell}"
                for stage in STAGES:
                    yield register(
                        book,
                        quotes,
                        folder,
                        refs[key, stage],
                        f"原价格条件 · {variant(str(pool), '4')} · {label} · {desc}",
                        "保留 P01 价格条件",
                        "补充探索",
                        {
                            "价格条件": "标准 P01，信号涨幅严格高于 6%，开盘涨幅低于 9.5%。",
                            "收盘过滤": "避开弹性或小弟走弱。剔除本股，每组至少两只，至少六成下跌且等权平均涨幅 ≤ −1%。",
                            "候选": "同群至少四只有效，六成上涨且均涨至少 1% 的优先，同档原序。"
                            if pool
                            else "原 P01 顺序。",
                            "卖点": label + "，保留回撤和到期。",
                            "同行": desc + "，信号前 1～120 个交易日。",
                        },
                        "沿用原 P01 的涨幅和开盘边界，单仓次日开盘尝试成交。其余 5.5% 固定买点组另查。行业为按历史日期补采，历史试验未上线。",
                        [
                            folder + "/accounts.csv",
                            folder + "/checks.json",
                            folder + "/evidence/paired.csv",
                            CASES + "/switches.csv",
                        ],
                        stage,
                    )
