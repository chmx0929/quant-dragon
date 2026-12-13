"""博主与外部规则的补充样本。只取数值及日期，不嵌入博主身份、原文或账户数据。"""

from statistics import fmean, median

from research.cross_platform.weibo_kol_portfolio import above_ma20
from .events import BLOG, weibo_row
from .hmq import RAW
from .model import ROOT, Book, close, load_json, local_cache, rel, trade

FACTORS = "data/adj/adj_factor.pkl"
KOL_NOTE = "docs/WEIBO_KOL_RADAR_V1.md"
CROSS = "docs/CROSS_PLATFORM_RADAR_V1.md"
ZH = "docs/ZHIHU_DISTILL_V1.md"
EXTERNAL = "docs/EXTERNAL_RULES_VALIDATION_20261210.md"


def old_ma(book):
    raw = local_cache(RAW)
    factors = local_cache(FACTORS)
    days = book.dates("20220104", "20261211")
    ix = {d: i for i, d in enumerate(days)}
    approximation = BLOG + "/approximation.json"
    official = BLOG + "/events.json"
    events = load_json(approximation)
    if events != load_json(official):
        raise ValueError("两套价格边界对照出现差异，需要分组展示")
    selected = [
        e
        for e in events
        if e["rule"] == "open"
        and above_ma20(raw, factors, e["code"], days, ix[e["entry"]])
    ]
    rows = [weibo_row(t) for t in selected if t["status"] in ("closed", "pending")]
    for keep, n, dates, win, avg in [
        (False, 252, 104, 41.67, -0.583),
        (True, 112, 18, 49.11, 0.690),
    ]:
        sub = [r for r in rows if r[3] and (r[2] >= "20261001") == keep]
        if any(r[2] < "20261001" <= r[3] for r in sub):
            raise ValueError("MA20 试验跨切点，应按原版清除")
        close(len(sub), n)
        close(len({r[2] for r in sub}), dates)
        close(fmean(r[4] > 0 for r in sub) * 100, win, "MA20 胜率", 0.0051)
        close(fmean(r[4] for r in sub), avg, "MA20 笔均", 0.00051)
    book.profile(
        "weibo-ma20",
        "blog",
        "微博 · 前收盘高于 MA20",
        family="微博文字",
        mode="event",
        status="未通过",
        sample=[days[0], days[-1]],
        rows=rows,
        cost="按每笔 10 万元估算往返费及滑点",
        rules={
            "样本": "个人账号历史文字提及",
            "均线": "前一收盘高于含该日的 20 日均线",
            "缺价": "20 日不全则跳过",
            "入场": "下一交易日开盘",
            "退出": "再下一交易日可卖开盘",
            "分界": "2026-10-01",
        },
        note="与原文档的两个分段交叉核对。旧试验按 10% 估算涨跌停，和补齐官方价格边界后的整份事件表一致。该条件未启用。",
        files=[
            approximation,
            official,
            KOL_NOTE,
            "research/cross_platform/weibo_kol_portfolio.py",
            RAW,
            FACTORS,
        ],
        price="按原始开盘价，持有收益按因子比值换算",
    )


def external_diagnostic(book):
    path = "reports/tail_yin_events.json"
    ix = dict(zip(book.days, book.days[1:]))
    reasons = {"stop": "止损", "target": "止盈", "time": "次日收盘"}
    rows = [
        trade(
            e["c"],
            e["d"],
            ix[e["d"]],
            e["ret"],
            "历史尾阴",
            e["d"],
            reasons[e["reason"]],
            e["entry"],
        )
        for e in load_json(path)
    ]
    book.profile(
        "zh-tail-yin",
        "blog",
        "知乎尾阴 · 收盘代理",
        mode="event",
        family="外部规则",
        cost="原档往返 0.36908%",
        archive=True,
        status="历史偏差",
        sample=(min(t[2] for t in rows), max(t[3] for t in rows)),
        rows=rows,
        price="旧行情收盘价代理 · 原表未单列卖价",
        rules={
            "信号": "当日完整收盘后才可知",
            "买入假设": "直接按当日收盘价",
            "退出": "次日止盈 1% 或止损 3%，否则收盘",
            "同时触及": "先止损",
        },
        note="存在同收盘前视，未核对历史 ST 和涨跌停可成交性。只复查历史事件，不能替代 H01。区间取第一笔入场至末笔退出。",
        files=[path, "research/cross_platform/tail_yin.py", EXTERNAL],
        expected={"n": 1328, "win": 49.6, "mean": -0.66},
        tol=0.051,
    )

    def numbers(doc, labels, fields):
        # 只读现有文档中的指定行。列数或表头发生变化时终止，避免错位。
        out = []
        text = (ROOT / doc).read_text("utf-8-sig")
        for label in labels:
            matches = [
                s for s in text.splitlines() if s.startswith("| " + label + " |")
            ]
            if len(matches) != 1:
                raise ValueError(f"请核对 {doc} 表格 {label}")
            tokens = matches[0].strip("|").split("|")[1:]
            if len(tokens) != fields:
                raise ValueError(label)
            out.append(
                [label]
                + [
                    float(
                        s.replace("**", "").replace("−", "-").replace("%", "").strip()
                    )
                    for s in tokens
                ]
            )
        return out

    book.table(
        "weak-strong",
        "blog",
        "弱转强 · 昨日触板未封",
        [
            "今日高开",
            "事件数",
            "封板率%",
            "当日均值%",
            "当日胜率%",
            "T+1 均值%",
            "T+1 胜率%",
        ],
        numbers(CROSS, ["0%~5%", "1%~5%", "1%~4%", "2%~5%"], 6),
        "原档开盘分组有重叠，当日收盘收益仅作观察，不能按 T+0 成交理解。未通过。",
        [CROSS, "research/cross_platform/weak_to_strong.py"],
    )
    book.table(
        "gate-20",
        "blog",
        "P01 冻结交易 · 大盘均线分组",
        ["条件", "笔数", "平均%", "中位数%", "胜率%"],
        numbers(
            CROSS,
            [
                "冻结 P01 交易（毛收益口径）",
                "上证 > MA20",
                "上证 < MA20",
                "上证 > MA60",
                "上证 < MA60",
            ],
            4,
        ),
        "按入场前一天收盘分组，含事后成分。只看原路径的毛收益，未重跑资金账户。",
        [CROSS],
    )
    book.table(
        "zh-auction",
        "blog",
        "知乎竞价 · P01 冻结交易分组",
        ["分组", "笔数", "均值%", "胜率%"],
        numbers(
            ZH, ["全部", "竞价低开 gap<0", "竞价高开 3%~5%", "竞价高开 5%~9.5%"], 3
        ),
        "原分组只展示部分区间，含事后成分。未重算选股或账户，不能据此采用竞价门槛。",
        [ZH, "research/zhihu_distill/auction_p01.py"],
    )
    # 炸板反包原研究只保留文档的四项指标，核对原文，避免重新运行依赖动态缓存的旧脚本。
    reverse = numbers(CROSS, ["事件数", "平均", "中位数", "胜率"], 1)
    book.table(
        "zh-patterns",
        "blog",
        "外部规则 · 尾阴和炸板反包",
        ["规则", "事件数", "均值%", "中位数%", "胜率%"],
        [
            ["炸板反包", *[r[1] for r in reverse]],
            [
                "尾阴收盘代理",
                len(rows),
                fmean(t[4] for t in rows),
                median(t[4] for t in rows),
                fmean(t[4] > 0 for t in rows) * 100,
            ],
        ],
        "炸板反包按原报告的事件级结果。尾阴以完整收盘数据按同一收盘价入场，含前视。两组均未通过。",
        [CROSS, EXTERNAL, "research/cross_platform/reverse_pack.py", path],
        ids=[None, "zh-tail-yin"],
    )


def old_weibo(book):
    rows = []
    for name in (
        "analysis2",
        "verified_recalc",
        "verified_recalc2",
        "verified_recalc3",
    ):
        path = f"artifacts/weibo_kol/{name}.json"
        doc = load_json(path)
        book.evidence.add(rel(path))
        for key, label in (("all", "全部"), ("personal", "个人"), ("media", "媒体")):
            sample = doc[key]
            rows.append(
                [
                    name,
                    label,
                    *[
                        sample.get(k)
                        for k in ("n", "win", "mean", "median", "win_net", "mean_net")
                    ],
                ]
            )
    book.table(
        "weibo-historical",
        "blog",
        "微博旧抽样 · 历史分母",
        [
            "旧版",
            "分组",
            "样本",
            "原表胜率%",
            "原表均值%",
            "原表中位数%",
            "另列净胜率%",
            "另列净均值%",
        ],
        rows,
        "选池、人物识别、收益时点和费用沿用当时档案。只取三类汇总，不展示原帖、身份或胜率排名。与现行台账、校正后的开盘试验分开。",
        [KOL_NOTE, "research/cross_platform/weibo_verified_recalc3.py"],
    )


def add(book: Book):
    old_ma(book)
    external_diagnostic(book)
    old_weibo(book)
