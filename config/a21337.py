"""A21337 限价 v4。单仓上限为模型净值的一半，次晨按当日参考价换算委托。"""

from dataclasses import dataclass, asdict
import hashlib
import json

RULE_PROFILE = "a21337_limit_v4"
ALGO = "A21337"
STATUS = "active"
EFFECTIVE = "20261218"
PREVIOUS_DAY = "20261217"
VERSION = "limit_v4"
# 2026-12-17 盘后一次性首跑：在 v3 已封存的 17 日原始数据上按 v4 重算，
# 独立封存为 limit_v4/plan_20261217.json，作为 18 日唯一承接计划。
# 该常量不属于策略参数 PARAMETERS，不改变参数指纹。
FIRST_RUN = "20261217"
# 两份历史 v4 计划早于完整漏斗字段。兼容范围按内容锁定，不放宽后续收盘的校验。
FIRST_RUN_SHA = "8972fbb708027334d669cc04599494a177cc3f6b73ab0faa856d9e03f96386b8"
FIRST_RUN_FUNNEL_SHA = (
    "f2df092caaa6cdbb67921bf7bee8b53878840bda70f4814bb2a1c525c5909d85"
)
FIRST_REGULAR_SHA = "498b4d3afab019b1960dba36947fb5025ca1d4fd5cf44f144e725dff305a4cef"
# 保留原 v3 版本指纹材料。17 日行情及晨核仍按原件核对，原 v3 计划仅供审计。
HANDOFF_SHA = "68c1f71e11e62f2b55ae652abb064c89ceacc9c1782312292b29a60c3b860114"
HANDOFF_INPUT_SHA = "cf497d1d4e324fe526ea9306dde16735c84bd80d14fe3c81d2897012a0ade20b"
HANDOFF_MORNING_SHA = "9b45d149cb469b6486ceab9b51471cd8a448c3a4cdb5367a04e65a479a9772d4"
V3_PROFILE = "a21337_limit_v3"
V3_VERSION = "limit_v3"
V3_FINGERPRINT = "81cfd6ee071b992a"
ORIGIN = "20261216"
MOMENTUM_MIN = 5.0
WINDOW = 12
REDUCED_BP = 2500
ROLLING_EPS = 1e-11
CONCEPTS = 323
LISTED_MIN_DAYS = 60
UNLOCK_DAYS = 30
# 40 日窗口前预留 55 个交易日，长停牌时仍要从最后真实成交价计算复牌收益。
HISTORY_DAYS = 96
# 均线乖离以百分点计。贴线误差不能随预热长度改变 50% 分支。
MA_ZERO_TOL = 1e-10
BREADTH_SPLIT = 0.50
SENTIMENT_MIN = 70
LIMIT_UP_MIN = 80
AMOUNT_RATIO = 1.10
ADVANCE_MIN = 0.50
SINGLE_POSITION = True
# 只在收盘已空仓时生成订单。未成交余额、竞价价格改善留在现金，不递补。
BUDGET_BP = 5000
OFFER = (0, 0, 0, 0)
MORNING_STOP = "092300"
CAPITAL_SHA = "4dc2e6207754a7cb8d46a9a403e433789188fb7b7fa8e2ddc0c1b1e1f9629984"


def exit_terms(leg):
    """购买计划一经确定，持有天数和收盘回撤条件随仓位保留。"""
    return [leg.hold, leg.trail, 0, 0]


SEEDS = {
    "prior": "5a6b9bd20db4cf34eb3747b2e4a57aaed87b58940b5d62155697c848545dbcf7",
    "risk": "c7aede5c0e8dd3f2849fde4b376542b5a862f854631081d8def8c51fc79e0653",
    "labels": "8831f67d5a0555cdf8ab40ce1f8d1d8666d80ede0fce44acf379d17ec3ef03be",
}
# 仅对 20261216 已发布的 v1 空仓计划开放一次按日期读取的交接。
ORIGIN_SHA = "55f03e05ed1bec4f3cec0905820c08f6b9040355dfd1742973db971e9f74fc3f"

# 次日收盘需要的历史行情索引，在交接当晚之后留存。旧计划的决策依据仍只认原件。
ORIGIN_INPUT_SHA = "185c76b9c9542c223ef61683b517e4e9f5b581011ed086b5709b10e933954637"


@dataclass(frozen=True)
class Branch:
    name: str
    buy: int
    market: int
    cap: int
    sell: int
    hold: int
    trail: int
    min_gain: float
    min_location: float
    min_amount: float
    max_prev: float


LEADER = Branch("高相关领涨", 2903, 33, -50, 136, 6, 0, 3.0, 0.65, 0.7, 12.0)
BREAKOUT = Branch("平台突破", 1277, 11, 0, 226, 4, 3, 3.5, 0.65, 2.0, 10.0)
BRANCHES = {leg.buy: leg for leg in (LEADER, BREAKOUT)}
PARAMETERS = dict(
    version=RULE_PROFILE,
    base=V3_FINGERPRINT,
    bridge=[PREVIOUS_DAY, HANDOFF_SHA, HANDOFF_INPUT_SHA, HANDOFF_MORNING_SHA],
    capital=[BUDGET_BP, REDUCED_BP, CAPITAL_SHA],
    sizing=["branch-closed-stock-compound", WINDOW, ROLLING_EPS, "full-until-complete"],
    veto=[LEADER.buy, "adjusted-close-vs-prior-5-mean-pct", MOMENTUM_MIN, "top-only"],
    clock=["preopen", MORNING_STOP, "session"],
    account="flat-only-reserve-at-bid",
    entry="strictly-below-branch-cap-through-only",
    settlement="verified-auction-or-worst-in-range",
    sell=["floor-strict-through-tplus1", *OFFER],
    effective=EFFECTIVE,
    split=BREADTH_SPLIT,
    market=[SENTIMENT_MIN, LIMIT_UP_MIN, AMOUNT_RATIO, ADVANCE_MIN, MA_ZERO_TOL],
    branches=[asdict(v) for v in BRANCHES.values()],
    graph=dict(
        history=HISTORY_DAYS,
        window=40,
        paired=32,
        recent=20,
        paired_recent=16,
        neighbors=12,
        minimum=0.30,
        triangle=0.35,
    ),
    risk=[
        LISTED_MIN_DAYS,
        UNLOCK_DAYS,
        SEEDS["risk"],
        SEEDS["prior"],
        "verified-notices-v3",
        "issuer-union",
        "two-pass-float-pages",
    ],
    quote_policy="historical-anchor-official-bands-only",
)
FINGERPRINT = hashlib.sha256(
    json.dumps(PARAMETERS, sort_keys=True).encode()
).hexdigest()[:16]


def version(day):
    return VERSION if day >= EFFECTIVE else V3_VERSION


def profile(day):
    return RULE_PROFILE if day >= EFFECTIVE else V3_PROFILE


def fingerprint(day):
    return FINGERPRINT if day >= EFFECTIVE else V3_FINGERPRINT


def cap(day, leg):
    """原件复算保留 v3 的零折让。新计划的晨核只能沿用下单时确定的折让。"""
    return leg.cap if day >= EFFECTIVE else 0


def price_text(cap_bp):
    if cap_bp == 0:
        return "官方参考价减 0.01 元"
    return f"严格低于官方参考价的 {(10000 + cap_bp) / 100:.2f}% 的最高整分价"
