"""只列已知时点及保守压力，不能按历史标题推断当前公司是否在查。"""

from . import extended as ext
from .materials import MAIN, begin, link_table, named, pack, pick, ratio, read, st
from .publication import SELECTED

KEYS = (*MAIN, SELECTED[0], SELECTED[1], "P_10_25_75", "P_10_50_75", "P_10_Q_GK_even")


def report():
    d = read("results", "source")

    def case(scope="clean", est="archive", mode="matched"):
        return pick(d, scope=scope, source=est, mode=mode).set_index(
            "tag", verify_integrity=True
        )

    flags = read("alerts", "source")
    a = flags[flags.case + flags.review + flags.unlock > 0]
    t = read("opening", "source")
    v = t.groupby("direct").agg(
        total=("day", "size"),
        price=("same", "sum"),
        volume=("matched", "sum"),
        flat=("flat", "sum"),
    )
    x = read("checks", "source")
    assert len(t) == 330 and len(a) == 15 and x.bounds.sum() == 424
    groups = [case(k) for k in ("clean", "case", "review", "title", "wide")]
    conservative = [case("wide", mode=k) for k in ("direct", "joint", "late")]
    strict = [case("clean", k) for k in ("volume", "flat", "none")]
    all_off = case("clean", "none", "fiveKnown")
    severe = case("wide", "none", "fiveKnown")
    weak = t[t.matched == 0]
    ticket = ext.gather("orders", KEYS)
    hits = (
        ticket[ticket.opening]
        .merge(weak[["day", "symbol"]], on=["day", "symbol"])
        .groupby("tag")
        .size()
    )
    return pack(
        [
            begin("本机行情、公告与开盘证据复核"),
            "以下只是同一项目内的多份缓存，不一定来自相互独立的数据商。冻结的历史候选和当时的风险门保持不变。对额外风险按拟买日拒绝下单，对成交仅收紧估计。实际披露时分、申报成功、唯一案号与队列均无法从这些字段完整还原。所有双值为累计收益 / 收盘最大回撤。",
            "## 134 个信号日",
            "从 95 个重点账户的计划反查到 134 个首名日、128 只股票，与两种市场门的完整首名并集一致。所有证券代码符合沪深主板范围。旧风险缓存包含解禁日历和监管标题，另读两份可用的 2024 年起公告标题缓存。按各档日期截止，不把后续处罚或结案回填。只有日期没有发布时间的条目，压力试验连拟买当日也视为已收。严格说这会过度拦截，不能把改善部分视为可实现收益。",
            "解禁按收盘已公告，T 后至拟买日 D 后 30 个自然日，晨间按已公告、D 至 D 后 30 日复核。共有 0 条结构化解禁命中。青岛食品的相关上市流通在 2025-03-07，拟买日 2025-03-17。友升股份的相关记录在 2026-03-23，拟买日 2026-05-11。桐昆股份近期命中回购注销相关标题。标题筛选比结构化日期宽。另有 6 只曾出现立案、事先告知等标题，12 只是把需复核标题也纳入后的总数。部分为子公司、个人或其他部门事项。标题不证明仍在查或已结案。",
            "下面仅展示用于拒买压力的汇总，列中的数字为历史标题条数，可能包含同一事项的不同公告。最近限售按 60 个自然日，已知最近流通日是拟买前已见的结构化记录。零表示未查到。[全表](source/alerts.csv)。",
            link_table(
                [
                    "信号日",
                    "拟买日",
                    "代码",
                    "立案类",
                    "复核类",
                    "近期限售类",
                    "最近流通日",
                ],
                [
                    [r.signal, r.buy, r.symbol, r.case, r.review, r.unlock, r.prior]
                    for r in a.itertuples()
                ],
            ),
            "### 只取消当日新买，不回写既有交易",
            "先对 6 个、12 个、3 个及并集 15 个日期分别拒绝买入。首名统计不变，当天不递补，可能改变下一次持仓与资金。如果当日正式系统需要在基础池先排除再排序，新的首名未知。这一试验不能恢复那条路径。结构化日期命中数为零，结果与未附加否决相同。",
            named(
                KEYS,
                ["原账", "立案类 6 日", "含复核 12 日", "限售标题 3 日", "并集 15 日"],
                lambda k: [ratio(row.loc[k]) for row in groups],
            ),
            "## 第一批 95 个标签的交易时点旁证",
            "涉及 462 个不同的证券及委托日组合。封存 ST 标志均为零，价格边界与 10% 按分取整相符。本机停牌表未检出当日停牌。独立缓存的复权因子 462 条、涨跌停价 424 条、日线前收开高低收 50 条与归档相符。余下 38 个价格边界及 412 个日线组合没有第二份同类缓存可核，不据此提高成交可信度。[逐日检查](source/checks.csv)。",
            "正式[开盘核验](../../online/a21337/prints.py)读取 [Tushare 当日集合竞价](https://tushare.pro/document/2?doc_id=369)的价格、量和额。该接口可用历史始于 2025-01-16。另存的 [开盘数据](https://tushare.pro/document/2?doc_id=353)有开高低收、量、额及均价。单独核对记录不能认定两种接口完全等价。早期代理始终保留代理身份，后期直接一栏也仅表示冻结样本有匹配标记，未从历史成交回报逐单确认。",
            "采用开盘估价的委托按同一天同股去重。量额通过要求开盘价差不超过 0.0051 元，量与额为正，额除以量与开盘价的偏差不超过 0.011 元和开盘价千分之一的较大者。再严一层需开高低收相同。原有证据只会被撤回。未通过时估价仍受委托价和日内边界约束。[开盘明细](source/opening.csv)。",
            link_table(
                ["原档口径", "证券日", "开盘价相符", "量额通过", "且单价"],
                [
                    [
                        ("直接标记" if i else "历史代理"),
                        r.total,
                        r.price,
                        r.volume,
                        r.flat,
                    ]
                    for i, r in v.iterrows()
                ],
            ),
            "未通过上列量额检查的 9 个证券日为 "
            + "、".join(f"{r.day} {r.symbol}" for r in weak.itertuples())
            + "。源接口不同，只按收紧估价处理。涉及单数按账户、批次计。全撤按当日可达不利价，五根另要求至少 5 根分钟穿价，缺证则不成交。此项保留既有订单，并不禁止所有盘中成交。",
            named(
                KEYS,
                ["涉及单数", "主估价", "另验量额", "再限单价", "全撤", "全撤并五根"],
                lambda k: [
                    int(hits.get(k, 0)),
                    ratio(groups[0].loc[k]),
                    *[ratio(q.loc[k]) for q in strict],
                    ratio(all_off.loc[k]),
                ],
            ),
            "## 标题全拦与成交压力同时发生",
            "在 15 个日期一律不买，再分别叠加撤代理、联合压力或晚卖。最后一列同时撤去所有开盘改善并要求 5 根穿价，与单纯晚卖分开。此处三值为累计收益 / 最大回撤 / 夏普。缺少先前调查原件、不同实体未必属于同一事项，因此仅用作不利或有利的边界检查。",
            named(
                KEYS,
                ["并集加撤代理", "并集加联合", "并集加晚卖", "并集加全撤及五根"],
                lambda k: [*[st(z.loc[k]) for z in conservative], st(severe.loc[k])],
            ),
            "## 扩展到所有逐日归档标签",
            "初始 95 个重点标签外，再对 30 个分批和 12 个顺序标签做逐项核对。这 137 个标签涉及 34,062 条委托、492 个不同的证券日。其余主要参数探索也保留逐日账。全 940 个标签合计 245,588 条委托，合并为 820 个证券日。包含重复入围，不能当作独立成交样本。以下包括原 95 个标签。",
            full(),
            "开盘有量价旁证但成交量与金额的比值未达到另一套接口判据时，不据此直接否定原竞价记录。新增的 42 个标签与原 95 个的主估价、全部撤去开盘改善、从严核对和宽否决均能按相同规则复算。以下双值为收益 / 回撤。详情见[全部 137 个标签](universecheck/evidence.csv)。",
            new_checks(),
            "本次截取的[首批数据](local_evidence.json)、[七个新增日](extra_evidence.json)、[其余 351 个证券日](other_evidence.json)和[核验逻辑](universecheck.py)只用于离线研究。可按[复算说明](REPRODUCE.md)重查本机未更新的缓存。未重置 2026-12-16 风险起点，未补造历史晨核或更改人工复核清单。",
        ]
    )


def full():
    q = read("checks", "universecheck")
    a = read("coverage", "universecheck")
    assert q.orders.sum() == 245588 and q.reported.sum() == 34062 and len(q) == 820
    assert (
        q.halt.sum() == q.st.sum() == 0 and q.bounds.sum() == 739 and q.ohlc.sum() == 87
    )
    assert q.factor.notna().all()
    return (
        "所有委托日封存 ST 标记和本机停牌记录均未命中，820 个复权因子、739 对涨跌停价、87 条完整日线有第二份本机缓存对齐。全部委托的限价边界均符合 10% 幅度按分取整。其余 81 对上下限、733 条完整日线未能交叉核验。[逐证券日核对](universecheck/checks.csv)与[开盘明细](universecheck/openings.csv)。\n\n"
        + link_table(
            ["样本", "开盘估值", "证券日", "另有量额匹配", "再加四价相同"],
            [
                [
                    dict(original="初始 95", full="重点 137", archive="所有 940")[
                        r.scope
                    ],
                    "直接" if r.direct else "早期代理",
                    r.count,
                    r.volume,
                    r.flat,
                ]
                for r in a.itertuples()
            ],
        )
    )


def new_checks():
    data = read("evidence", "universecheck")
    targets = (
        "v4",
        "Four_H_Kpair",
        "Four_H_G50",
        "Q_KK_even",
        "P_5_50_75",
        "P_all_walk_Q_KK_even",
        "J_KK_part50",
        "J_KK_part75",
        "J_KK_split_family",
        "J_GK_part50",
        "L_KK_all_walk",
        "L_KK_seven_walk",
        "L_KK_shared_walk",
    )
    conditions = (
        ("archive", "wide"),
        ("volume", "clean"),
        ("flat", "clean"),
        ("none", "clean"),
        ("none", "wide"),
    )
    groups = [
        pick(data, source=k, scope=scope).set_index("tag", verify_integrity=True)
        for k, scope in conditions
    ]
    return named(
        targets,
        ["15 日宽拦", "量额通过", "再加四价一致", "撤开盘", "宽拦撤开盘及已知五根"],
        lambda k: [ratio(y.loc[k]) for y in groups],
    )
